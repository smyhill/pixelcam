from datetime import timedelta
from hashlib import sha256
import re
from secrets import token_urlsafe

from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .forms import DeliveryPreferencesForm
from .models import DeliveryPreferences, ViewerInvite
from .outbox import update_delivery_preferences
from .permissions import is_owner


def invite_digest(token):
    return sha256(token.encode("ascii")).hexdigest()


@never_cache
@login_required
@require_http_methods(["GET", "HEAD", "POST"])
def invite_viewer(request):
    if not is_owner(request.user):
        raise PermissionDenied
    invite_url = None
    if request.method == "POST":
        token = token_urlsafe(32)
        ViewerInvite.objects.create(
            token_digest=invite_digest(token), expires_at=timezone.now() + timedelta(days=7),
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
                available = ViewerInvite.objects.filter(
                    token_digest=invite_digest(token), expires_at__gt=timezone.now(), used_at__isnull=True,
                )
                if not available.exists():
                    invite_error = True
                elif all((account.is_valid(), delivery.is_valid())):
                    if available.update(used_at=timezone.now()):
                        user = account.save()
                        update_delivery_preferences(user, delivery.destinations())
                    else:
                        invite_error = True
            if user is not None:
                login(request, user, backend="django.contrib.auth.backends.ModelBackend")
                return redirect("albums")
    return render(request, "gallery/join.html", {
        "account_form": account, "delivery_form": delivery,
        "invite_error": invite_error, "invite_code": token if valid_format and not invite_error else "",
    })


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
