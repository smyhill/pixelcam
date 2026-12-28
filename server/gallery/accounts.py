from datetime import timedelta
from hashlib import sha256
import re
from secrets import token_urlsafe

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import SESSION_KEY, get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.contrib.sessions.models import Session
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from .forms import DeliveryPreferencesForm
from .models import DeliveryPreferences, PixelPostDryRun, ViewerInvite
from .outbox import cancel_pending_jobs, update_delivery_preferences, verify_delivery_phone
from .permissions import is_owner
from .pixel_post import EMAIL_OPT_OUT_SALT


def invite_digest(token):
    return sha256(token.encode("ascii")).hexdigest()


def unused_viewer_invites():
    return ViewerInvite.objects.filter(expires_at__gt=timezone.now(), used_at__isnull=True, cancelled_at__isnull=True)


def active_viewers():
    return get_user_model().objects.filter(is_active=True, is_staff=False, is_superuser=False)


@never_cache
@login_required
@require_http_methods(["GET", "HEAD", "POST"])
def invite_viewer(request):
    invite_url = None
    if request.method == "POST":
        token = token_urlsafe(32)
        ViewerInvite.objects.create(
            token_digest=invite_digest(token), expires_at=timezone.now() + timedelta(days=7),
            invited_by=request.user,
        )
        # URL fragments stay out of HTTP requests and access logs.
        join_path = reverse("join_gallery")
        join_url = (settings.INVITE_BASE_URL + join_path if settings.INVITE_BASE_URL
                    else request.build_absolute_uri(join_path))
        invite_url = f"{join_url}#{token}"
    return render(request, "gallery/invite.html", {"invite_url": invite_url})


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def join_gallery(request):
    if request.user.is_authenticated:
        return render(request, "gallery/join.html")

    submitted = request.POST if request.method == "POST" else None
    if submitted is None and request.GET.get("requested") == "1":
        return render(request, "gallery/join.html", {"approval_requested": True})
    account = UserCreationForm(submitted, prefix="account")
    delivery = DeliveryPreferencesForm(submitted, prefix="delivery")
    token = request.POST.get("invite", "").strip()
    valid_format = re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
    invite_error = False
    if submitted is not None:
        if not valid_format:
            invite_error = True
        else:
            user = None
            with transaction.atomic():
                invite = unused_viewer_invites().select_for_update().filter(
                    token_digest=invite_digest(token),
                ).first()
                if invite is None:
                    invite_error = True
                elif all((account.is_valid(), delivery.is_valid())):
                    user = account.save(commit=False)
                    user.is_active = False
                    user.save()
                    update_delivery_preferences(user, delivery.destinations())
                    invite.used_at = timezone.now()
                    invite.requested_account = user
                    invite.save(update_fields=["used_at", "requested_account"])
            if user is not None:
                return redirect(reverse("join_gallery") + "?requested=1")
    return render(request, "gallery/join.html", {
        "account_form": account, "delivery_form": delivery,
        "invite_error": invite_error, "invite_code": token if valid_format and not invite_error else "",
    })


@never_cache
@login_required
@require_safe
def manage_viewers(request):
    if not is_owner(request.user):
        raise PermissionDenied
    viewers = active_viewers().select_related("deliverypreferences").only(
        "username", "deliverypreferences__phone", "deliverypreferences__phone_consented_at",
        "deliverypreferences__phone_verified_at", "deliverypreferences__email",
        "deliverypreferences__email_verified_at",
    ).order_by("username", "pk")
    invites = unused_viewer_invites().select_related("invited_by").only(
        "invited_by__username", "expires_at",
    ).order_by("-expires_at", "pk")
    return render(request, "gallery/manage_viewers.html", {
        "viewers": Paginator(viewers, 25).get_page(request.GET.get("viewers_page")),
        "invites": Paginator(invites, 25).get_page(request.GET.get("invites_page")),
    })


@never_cache
@login_required
@require_POST
@transaction.atomic
def verify_viewer_phone(request, account_id):
    if not is_owner(request.user):
        raise PermissionDenied
    viewer = get_object_or_404(active_viewers().select_for_update(), pk=account_id)
    try:
        verify_delivery_phone(DeliveryPreferences.objects.filter(user=viewer), expected_phone=request.POST.get("phone", ""))
    except DeliveryPreferences.DoesNotExist:
        messages.error(request, "The viewer needs to opt in to texts first.")
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        messages.success(request, "Phone verified for future Pixel Post texts.")
    return redirect("manage_viewers")


@never_cache
@login_required
@require_POST
@transaction.atomic
def verify_viewer_email(request, account_id):
    if not is_owner(request.user):
        raise PermissionDenied
    viewer = get_object_or_404(active_viewers().select_for_update(), pk=account_id)
    preference = DeliveryPreferences.objects.select_for_update().filter(user=viewer).first()
    if not preference or not preference.email:
        messages.error(request, "The viewer needs to opt in to email first.")
    elif request.POST.get("email") != preference.email:
        messages.error(request, "The address changed. Confirm the current email before verifying it.")
    else:
        if not preference.email_verified_at:
            preference.email_verified_at = timezone.now()
            preference.save(update_fields=["email_verified_at"])
        messages.success(request, "Address verified for future Pixel Post emails.")
    return redirect("manage_viewers")


def _email_subscription(token):
    try:
        if len(token) > 256:
            raise ValueError
        viewer, version = signing.loads(token, salt=EMAIL_OPT_OUT_SALT)
        if type(viewer) is not int or not isinstance(version, str):
            raise ValueError
        verified_at = parse_datetime(version)
        if not verified_at or timezone.is_naive(verified_at):
            raise ValueError
    except (signing.BadSignature, ValueError, TypeError) as error:
        raise Http404 from error
    return viewer, verified_at


@transaction.atomic
def _unsubscribe_email(viewer, verified_at):
    changed = DeliveryPreferences.objects.filter(user_id=viewer, email_verified_at=verified_at).update(
        email="", email_verified_at=None,
    )
    if changed:
        cancel_pending_jobs(PixelPostDryRun.objects.filter(viewer_id=viewer, channel=PixelPostDryRun.Channel.EMAIL))


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def unsubscribe_pixel_post(request, token):
    subscription = _email_subscription(token)
    if request.method == "POST":
        _unsubscribe_email(*subscription)
    response = render(request, "gallery/unsubscribe_email.html", {"done": request.method == "POST"})
    response["Referrer-Policy"] = "no-referrer"
    return response


@csrf_exempt
@never_cache
@require_POST
def unsubscribe_pixel_post_one_click(request, token):
    if request.POST.get("List-Unsubscribe") != "One-Click":
        return HttpResponseBadRequest("Invalid unsubscribe request.")
    _unsubscribe_email(*_email_subscription(token))
    return HttpResponse(status=204)


@never_cache
@login_required
@require_POST
@transaction.atomic
def revoke_viewer(request, account_id):
    if not is_owner(request.user):
        raise PermissionDenied
    viewer = get_object_or_404(active_viewers().select_for_update(), pk=account_id)
    viewer.is_active = False
    viewer.save(update_fields=["is_active"])
    cancel_pending_jobs(PixelPostDryRun.objects.filter(viewer=viewer))

    # Django's database sessions store the account ID inside their signed payload.
    sessions = Session.objects.filter(expire_date__gt=timezone.now()).only("session_key", "session_data")
    viewer_id = str(viewer.pk)
    revoked = [session.pk for session in sessions.iterator() if session.get_decoded().get(SESSION_KEY) == viewer_id]
    Session.objects.filter(pk__in=revoked).delete()
    messages.success(request, f"Access revoked for {viewer.get_username()}.")
    return redirect("manage_viewers")


@never_cache
@login_required
@require_POST
def cancel_viewer_invite(request):
    if not is_owner(request.user):
        raise PermissionDenied
    digest = request.POST.get("invite", "")
    if not re.fullmatch(r"[0-9a-f]{64}", digest) or not unused_viewer_invites().filter(pk=digest).update(
        cancelled_at=timezone.now(),
    ):
        raise Http404
    messages.success(request, "Invite canceled.")
    return redirect("manage_viewers")


def pending_viewer_invites():
    return ViewerInvite.objects.filter(
        decision="", requested_account__is_active=False,
        requested_account__is_staff=False, requested_account__is_superuser=False,
    )


@never_cache
@login_required
@require_safe
def viewer_requests(request):
    if not is_owner(request.user):
        raise PermissionDenied
    invites = pending_viewer_invites().select_related("requested_account", "invited_by").only(
        "requested_account__username", "invited_by__username", "used_at",
    ).order_by("used_at", "pk")
    return render(request, "gallery/viewer_requests.html", {
        "requests": Paginator(invites, 25).get_page(request.GET.get("page")),
    })


@never_cache
@login_required
@require_POST
@transaction.atomic
def review_viewer_request(request, account_id):
    if not is_owner(request.user):
        raise PermissionDenied
    decision = request.POST.get("decision")
    if decision not in ViewerInvite.Decision.values:
        return HttpResponseBadRequest("Choose whether to approve or decline the request.")
    invite = get_object_or_404(pending_viewer_invites().select_for_update(), requested_account_id=account_id)
    if decision == ViewerInvite.Decision.APPROVED:
        account = invite.requested_account
        account.is_active = True
        account.save(update_fields=["is_active"])
    invite.decision = decision
    invite.save(update_fields=["decision"])
    return redirect("viewer_requests")


@never_cache
@login_required
@require_http_methods(["GET", "HEAD", "POST"])
def delivery_preferences(request):
    if request.method == "POST":
        form = DeliveryPreferencesForm(request.POST)
        if form.is_valid():
            update_delivery_preferences(request.user, form.destinations())
            return redirect(reverse("delivery_preferences") + "?saved=1")
    else:
        preferences = DeliveryPreferences.objects.filter(user=request.user).first()
        email = preferences.email if preferences else ""
        phone = preferences.phone if preferences else ""
        form = DeliveryPreferencesForm(initial={
            "email": email, "email_enabled": bool(email), "phone": phone,
            "sms_enabled": bool(phone and preferences.phone_consented_at),
        })
    return render(request, "gallery/delivery_preferences.html", {
        "delivery_form": form, "saved": request.method != "POST" and request.GET.get("saved") == "1",
    })
