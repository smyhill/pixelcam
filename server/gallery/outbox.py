from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from .models import Album, DeliveryPreferences, PixelPostDryRun
from .permissions import is_owner
from .pixel_post import (
    email_opt_out_token, email_preview, email_request, message_context, owner_review_text, preview_jpeg, viewer_text,
)
from .resend import EmailOutcomeUnknown, EmailRejected, send_email
from .textbelt import SMSOutcomeUnknown, SMSRejected, send_text


CHANNEL_FIELDS = {
    PixelPostDryRun.Channel.EMAIL: "email",
    PixelPostDryRun.Channel.VIEWER_SMS: "phone",
}
Status = PixelPostDryRun.Status
MANUAL_RETRY = (Status.NEEDS_COVER, Status.FAILED)
CANCELLABLE = (Status.QUEUED, Status.RUNNING, *MANUAL_RETRY)
RETRY_DELAYS = (2, 4)
MAX_ATTEMPTS = len(RETRY_DELAYS) + 1
LEASE_DURATION = timedelta(seconds=30)


def cancel_pending_jobs(jobs):
    jobs.filter(status__in=CANCELLABLE, sms_started_at__isnull=True, email_started_at__isnull=True).update(
        status=Status.CANCELLED, claim_token=None, lease_expires_at=None,
    )


def queue_owner_review(album):
    if album.test_walk:
        return
    owner = get_user_model().objects.filter(pk=settings.PIXELCAM_OWNER_USER_ID).first()
    if owner is not None and is_owner(owner):
        album.pixel_post_dry_runs.get_or_create(
            viewer=owner, channel=PixelPostDryRun.Channel.REVIEW_SMS,
            defaults={"live_sms": bool(settings.PIXELCAM_TEXTBELT_KEY and settings.PIXELCAM_OWNER_REVIEW_PHONE)},
        )


def _new_publication_deliveries(album):
    existing = set(album.pixel_post_dry_runs.filter(channel__in=CHANNEL_FIELDS).exclude(
        status=Status.CANCELLED,
    ).values_list("viewer_id", "channel"))
    preferences = DeliveryPreferences.objects.filter(user__is_active=True, user__is_staff=False)
    for preference in preferences:
        for channel, field in CHANNEL_FIELDS.items():
            if not getattr(preference, field) or (preference.user_id, channel) in existing:
                continue
            if channel == PixelPostDryRun.Channel.VIEWER_SMS:
                if preference.phone_consented_at:
                    yield preference.user_id, channel, _can_send_sms(preference)
            else:
                yield preference.user_id, channel, _can_send_email(preference)


def publication_notification_counts(album, cover):
    counts = dict.fromkeys(CHANNEL_FIELDS, 0)
    if cover is not None:
        for _, channel, live in _new_publication_deliveries(album):
            counts[channel] += live
    return counts[PixelPostDryRun.Channel.EMAIL], counts[PixelPostDryRun.Channel.VIEWER_SMS]


@transaction.atomic
def set_album_publication(album_id, published, *, telemetry_sharing=None, notify_viewers=True):
    album = Album.objects.select_for_update().get(pk=album_id, ready=True)
    if published and album.test_walk:
        raise ValidationError("Test walks stay private.")
    if album.published == published:
        return
    album.published = published
    update_fields = ["published"]
    if published and telemetry_sharing is not None:
        album.share_telemetry_chart, album.share_telemetry_csv = telemetry_sharing
        update_fields += ["share_telemetry_chart", "share_telemetry_csv"]
    album.save(update_fields=update_fields)
    if not published or not notify_viewers:
        cancel_pending_jobs(album.pixel_post_dry_runs)
        return

    cancel_pending_jobs(album.pixel_post_dry_runs.filter(channel=PixelPostDryRun.Channel.REVIEW_SMS))
    photo = album.display_cover
    if photo is None:
        return
    for viewer_id, channel, live in _new_publication_deliveries(album):
        is_text = channel == PixelPostDryRun.Channel.VIEWER_SMS
        cover = None if is_text else photo
        live_sms, live_email = is_text and live, not is_text and live
        job, _ = album.pixel_post_dry_runs.get_or_create(
            viewer_id=viewer_id, channel=channel,
            defaults={"photo": cover, "live_sms": live_sms, "live_email": live_email},
        )
        if job.status == Status.CANCELLED:
            job.photo = cover
            job.live_sms = live_sms
            job.live_email = live_email
            job.status = Status.QUEUED
            job.queued_at = timezone.now()
            job.next_attempt_at = job.queued_at
            job.attempts = 0
            job.save(update_fields=[
                "photo", "live_sms", "live_email", "status", "queued_at", "next_attempt_at", "attempts",
            ])


@transaction.atomic
def update_delivery_preferences(user, destinations):
    preferences, _ = DeliveryPreferences.objects.select_for_update().get_or_create(user=user)
    changed = [channel for channel, field in CHANNEL_FIELDS.items()
               if getattr(preferences, field) != destinations[field]]
    if changed:
        cancel_pending_jobs(PixelPostDryRun.objects.filter(viewer=user, channel__in=changed))
    if preferences.phone != destinations["phone"]:
        preferences.phone_consented_at = None
        preferences.phone_verified_at = None
    if preferences.email != destinations["email"]:
        preferences.email_verified_at = None
    preferences.email = destinations["email"]
    preferences.phone = destinations["phone"]
    if preferences.phone and preferences.phone_consented_at is None:
        preferences.phone_consented_at = timezone.now()
    preferences.save(update_fields=["email", "email_verified_at", "phone", "phone_consented_at", "phone_verified_at"])


def verify_delivery_phone(preferences, *, expected_phone=None):
    number_in_use = "This number is already verified for another account."
    try:
        with transaction.atomic():
            preference = preferences.select_for_update().get()
            if not preference.phone or not preference.phone_consented_at:
                raise ValidationError("The viewer needs to opt in to texts first.")
            if expected_phone is not None and preference.phone != expected_phone:
                raise ValidationError("The phone number changed. Confirm the current number before verifying it.")
            if preference.phone_verified_at:
                return
            verified = DeliveryPreferences.objects.filter(phone=preference.phone, phone_verified_at__isnull=False)
            if verified.exists():
                raise ValidationError(number_in_use)
            preference.phone_verified_at = timezone.now()
            preference.save(update_fields=["phone_verified_at"])
    except IntegrityError as error:
        raise ValidationError(number_in_use) from error


def _can_send_email(preference):
    return bool(settings.PIXELCAM_EMAIL_ENABLED and settings.PIXELCAM_RESEND_API_KEY
                and settings.PIXELCAM_EMAIL_FROM and preference.email_verified_at)


def _can_send_sms(preference):
    return bool(settings.PIXELCAM_TEXTBELT_KEY and preference.phone_verified_at)


def _eligible(job):
    if not job.album.ready or job.album.test_walk:
        return False
    if job.channel == PixelPostDryRun.Channel.REVIEW_SMS:
        return not job.album.published and is_owner(job.viewer) and (
            not job.live_sms or (settings.PIXELCAM_TEXTBELT_KEY and settings.PIXELCAM_OWNER_REVIEW_PHONE))
    preference = getattr(job.viewer, "deliverypreferences", None)
    if not (job.album.published and job.viewer.is_active and not job.viewer.is_staff and preference):
        return False
    if job.channel == PixelPostDryRun.Channel.VIEWER_SMS:
        return bool(preference.phone and preference.phone_consented_at and (
            not job.live_sms or _can_send_sms(preference)))
    return (job.channel == PixelPostDryRun.Channel.EMAIL and bool(preference.email)
            and (not job.live_email or _can_send_email(preference))
            and (job.photo is None or not job.photo.is_hidden))


def _save_result(job, status, payload_bytes=None, retry_after=0, provider_id=""):
    job.status = status
    job.payload_bytes = payload_bytes
    job.claim_token = None
    job.lease_expires_at = None
    job.next_attempt_at = timezone.now() + timedelta(seconds=retry_after)
    job.provider_id = provider_id
    job.save(update_fields=["status", "payload_bytes", "claim_token", "lease_expires_at", "next_attempt_at", "provider_id"])


def _reserve_sms(job, now):
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if PixelPostDryRun.objects.filter(sms_started_at__gte=today).count() >= settings.PIXELCAM_SMS_DAILY_LIMIT:
        _save_result(job, Status.LIMIT)
        return False
    last = PixelPostDryRun.objects.order_by("-sms_started_at").values_list("sms_started_at", flat=True).first()
    if last is not None and last + timedelta(seconds=1) > now:
        _save_result(job, Status.QUEUED, retry_after=1)
        return False
    # Persist the attempt before making the external call so a restart cannot send it twice.
    job.sms_started_at = now
    return True


@transaction.atomic
def _claim_job(due, job_id):
    job = due.select_for_update().select_related(
        "album", "viewer__deliverypreferences", "photo",
    ).filter(pk=job_id).first()
    if job is None:
        return None
    if job.sms_started_at is not None:
        _save_result(job, Status.UNCERTAIN)
    elif job.email_started_at is not None:
        _save_result(job, Status.EMAIL_UNCERTAIN)
    elif not _eligible(job):
        _save_result(job, Status.CANCELLED)
    elif job.attempts >= MAX_ATTEMPTS:
        _save_result(job, Status.FAILED)
    elif not job.live_sms or _reserve_sms(job, timezone.now()):
        job.status = Status.RUNNING
        job.attempts += 1
        job.claim_token = uuid4()
        job.lease_expires_at = timezone.now() + LEASE_DURATION
        job.save(update_fields=["status", "attempts", "claim_token", "lease_expires_at", "sms_started_at"])
    return job


@transaction.atomic
def _finish_job(claimed, status, payload_bytes, retry_after, *, provider_id=""):
    job = PixelPostDryRun.objects.select_for_update().select_related(
        "album", "viewer__deliverypreferences", "photo",
    ).filter(pk=claimed.pk, status=Status.RUNNING, claim_token=claimed.claim_token).first()
    if job is None:
        return
    if not job.live_delivery and not _eligible(job):
        _save_result(job, Status.CANCELLED)
    else:
        _save_result(job, status, payload_bytes, retry_after, provider_id)


def _render_job(job, base_url):
    album_url = base_url.rstrip("/") + reverse("album", args=[job.album_id])
    if job.channel == PixelPostDryRun.Channel.REVIEW_SMS:
        return Status.COMPLETE, len(owner_review_text(album_url).encode())
    if job.channel == PixelPostDryRun.Channel.VIEWER_SMS:
        return Status.COMPLETE, len(viewer_text(album_url).encode())
    context = message_context(job.album, album_url)
    jpeg = preview_jpeg(job.photo, retry_io=True)
    return Status.COMPLETE, len(email_preview(context, jpeg))


@transaction.atomic
def _start_email(claimed):
    job = PixelPostDryRun.objects.select_for_update().select_related(
        "album", "viewer__deliverypreferences", "photo",
    ).filter(pk=claimed.pk, status=Status.RUNNING, claim_token=claimed.claim_token).first()
    if job is None:
        return False
    preference = claimed.viewer.deliverypreferences
    if not _eligible(job) or (
        job.viewer.deliverypreferences.email, job.viewer.deliverypreferences.email_verified_at,
    ) != (preference.email, preference.email_verified_at):
        _save_result(job, Status.CANCELLED)
        return False
    now = timezone.now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if PixelPostDryRun.objects.filter(email_started_at__gte=today).count() >= settings.PIXELCAM_EMAIL_DAILY_LIMIT:
        _save_result(job, Status.EMAIL_LIMIT)
        return False
    if PixelPostDryRun.objects.filter(email_started_at__gt=now - timedelta(seconds=1)).exists():
        job.attempts -= 1
        job.save(update_fields=["attempts"])
        _save_result(job, Status.QUEUED, retry_after=1)
        return False
    job.email_started_at = now
    job.save(update_fields=["email_started_at"])
    return True


def _process_live_email(job, base_url):
    base_url = base_url.rstrip("/")
    preference = job.viewer.deliverypreferences
    context = message_context(job.album, base_url + reverse("album", args=[job.album_id]))
    try:
        jpeg = preview_jpeg(job.photo, retry_io=True)
        payload = email_request(settings.PIXELCAM_EMAIL_FROM, preference.email, context, jpeg,
                                opt_out=(base_url, email_opt_out_token(preference)))
    except OSError:
        _finish_render_failure(job)
        return
    if not _start_email(job):
        return
    provider_id = ""
    try:
        provider_id = send_email(settings.PIXELCAM_RESEND_API_KEY, payload,
                                 idempotency_key=f"pixelcam-email/{job.claim_token}")
    except EmailRejected:
        status = Status.EMAIL_REJECTED
    except EmailOutcomeUnknown:
        status = Status.EMAIL_UNCERTAIN
    else:
        status = Status.EMAIL_ACCEPTED
    _finish_job(job, status, len(payload), 0, provider_id=provider_id)


def _finish_render_failure(job):
    if job.attempts < MAX_ATTEMPTS:
        _finish_job(job, Status.QUEUED, None, RETRY_DELAYS[job.attempts - 1])
    else:
        _finish_job(job, Status.FAILED, None, 0)


def process_next_job(base_url, *, album_id=None, include_live_sms=False, include_live_email=False):
    now = timezone.now()
    due = PixelPostDryRun.objects.filter(
        Q(status=Status.QUEUED, next_attempt_at__lte=now) | Q(status=Status.RUNNING, lease_expires_at__lte=now),
    )
    if album_id is not None:
        due = due.filter(album_id=album_id)
    if not include_live_sms:
        due = due.filter(live_sms=False)
    if not include_live_email:
        due = due.filter(live_email=False)
    job_id = due.order_by("queued_at", "pk").values_list("pk", flat=True).first()
    if job_id is None:
        return False
    job = _claim_job(due, job_id)
    if job is None:
        return False
    if job.status != Status.RUNNING:
        return True

    if job.live_email:
        _process_live_email(job, base_url)
        return True

    if job.live_sms:
        album_url = base_url.rstrip("/") + reverse("album", args=[job.album_id])
        if job.channel == PixelPostDryRun.Channel.REVIEW_SMS:
            destination = settings.PIXELCAM_OWNER_REVIEW_PHONE
            text = owner_review_text(album_url)
        else:
            destination = job.viewer.deliverypreferences.phone
            text = viewer_text(album_url)
        provider_id = ""
        try:
            provider_id = send_text(settings.PIXELCAM_TEXTBELT_KEY, destination, text)
        except SMSRejected:
            status = Status.REJECTED
        except SMSOutcomeUnknown:
            status = Status.UNCERTAIN
        else:
            status = Status.ACCEPTED
        _finish_job(job, status, len(text.encode()), 0, provider_id=provider_id)
        return True

    try:
        status, payload_bytes = _render_job(job, base_url)
    except OSError:
        _finish_render_failure(job)
    else:
        _finish_job(job, status, payload_bytes, 0)
    return True


def run_album_dry_runs(album_id, base_url):
    with transaction.atomic():
        album = Album.objects.select_for_update().get(pk=album_id, ready=True)
        jobs = album.pixel_post_dry_runs.all()
        if not album.published:
            jobs = jobs.filter(channel=PixelPostDryRun.Channel.REVIEW_SMS)
            if not jobs.exists():
                raise Album.DoesNotExist
        jobs.filter(status__in=MANUAL_RETRY, live_email=False, live_sms=False).update(
            status=Status.QUEUED, attempts=0, next_attempt_at=timezone.now(),
        )
    while process_next_job(base_url, album_id=album_id):
        pass
