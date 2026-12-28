from datetime import timedelta
from uuid import uuid4

from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from .models import Album, DeliveryPreferences, PixelPostDryRun
from .pixel_post import email_preview, message_context, preview_jpeg


CHANNEL_FIELDS = {
    PixelPostDryRun.Channel.EMAIL: "email",
    PixelPostDryRun.Channel.MMS: "phone",
}
Status = PixelPostDryRun.Status
MANUAL_RETRY = (Status.NEEDS_COVER, Status.FAILED)
CANCELLABLE = (Status.QUEUED, Status.RUNNING, *MANUAL_RETRY)
RETRY_DELAYS = (2, 4)
MAX_ATTEMPTS = len(RETRY_DELAYS) + 1
LEASE_DURATION = timedelta(seconds=30)


def _cancel_jobs(jobs):
    jobs.filter(status__in=CANCELLABLE).update(
        status=Status.CANCELLED, claim_token=None, lease_expires_at=None,
    )


@transaction.atomic
def set_album_publication(album_id, published):
    album = Album.objects.select_for_update().get(pk=album_id, ready=True)
    if album.published == published:
        return
    album.published = published
    album.save(update_fields=["published"])
    if not published:
        _cancel_jobs(album.pixel_post_dry_runs)
        return

    photo = album.display_cover
    if photo is None:
        return
    preferences = DeliveryPreferences.objects.filter(user__is_active=True, user__is_staff=False)
    for preference in preferences:
        for channel, field in CHANNEL_FIELDS.items():
            if not getattr(preference, field):
                continue
            job, _ = album.pixel_post_dry_runs.get_or_create(
                viewer_id=preference.user_id, channel=channel, defaults={"photo": photo},
            )
            if job.status == Status.CANCELLED:
                job.photo = photo
                job.status = Status.QUEUED
                job.queued_at = timezone.now()
                job.next_attempt_at = job.queued_at
                job.attempts = 0
                job.save(update_fields=["photo", "status", "queued_at", "next_attempt_at", "attempts"])


@transaction.atomic
def update_delivery_preferences(user, destinations):
    preferences, _ = DeliveryPreferences.objects.select_for_update().get_or_create(user=user)
    changed = [channel for channel, field in CHANNEL_FIELDS.items()
               if getattr(preferences, field) != destinations[field]]
    if changed:
        _cancel_jobs(PixelPostDryRun.objects.filter(viewer=user, channel__in=changed))
    preferences.email = destinations["email"]
    preferences.phone = destinations["phone"]
    preferences.save(update_fields=["email", "phone"])


def _eligible(job):
    preference = getattr(job.viewer, "deliverypreferences", None)
    return (job.album.ready and job.album.published and job.viewer.is_active and not job.viewer.is_staff
            and preference is not None and bool(getattr(preference, CHANNEL_FIELDS[job.channel])))


def _save_result(job, status, payload_bytes=None, retry_after=0):
    job.status = status
    job.payload_bytes = payload_bytes
    job.claim_token = None
    job.lease_expires_at = None
    job.next_attempt_at = timezone.now() + timedelta(seconds=retry_after)
    job.save(update_fields=["status", "payload_bytes", "claim_token", "lease_expires_at", "next_attempt_at"])


@transaction.atomic
def _claim_job(due, job_id):
    job = due.select_for_update().select_related(
        "album", "viewer__deliverypreferences", "photo",
    ).filter(pk=job_id).first()
    if job is None:
        return None
    if not _eligible(job):
        _save_result(job, Status.CANCELLED)
    elif job.attempts >= MAX_ATTEMPTS:
        _save_result(job, Status.FAILED)
    else:
        job.status = Status.RUNNING
        job.attempts += 1
        job.claim_token = uuid4()
        job.lease_expires_at = timezone.now() + LEASE_DURATION
        job.save(update_fields=["status", "attempts", "claim_token", "lease_expires_at"])
    return job


@transaction.atomic
def _finish_job(claimed, status, payload_bytes, retry_after):
    job = PixelPostDryRun.objects.select_for_update().select_related(
        "album", "viewer__deliverypreferences",
    ).filter(pk=claimed.pk, status=Status.RUNNING, claim_token=claimed.claim_token).first()
    if job is None:
        return
    if not _eligible(job):
        _save_result(job, Status.CANCELLED)
    else:
        _save_result(job, status, payload_bytes, retry_after)


def _render_job(job, base_url):
    album_url = base_url.rstrip("/") + reverse("album", args=[job.album_id])
    context = message_context(job.album, album_url)
    jpeg = preview_jpeg(job.photo, retry_io=True)
    if job.channel == PixelPostDryRun.Channel.EMAIL:
        return Status.COMPLETE, len(email_preview(context, jpeg))
    if jpeg is None:
        return Status.NEEDS_COVER, None
    mms_text = f"{context['mms_caption']}\n{album_url}".encode()
    return Status.COMPLETE, len(mms_text) + len(jpeg)


def process_next_dry_run(base_url, *, album_id=None):
    now = timezone.now()
    due = PixelPostDryRun.objects.filter(
        Q(status=Status.QUEUED, next_attempt_at__lte=now) | Q(status=Status.RUNNING, lease_expires_at__lte=now),
    )
    if album_id is not None:
        due = due.filter(album_id=album_id)
    job_id = due.order_by("queued_at", "pk").values_list("pk", flat=True).first()
    if job_id is None:
        return False
    job = _claim_job(due, job_id)
    if job is None:
        return False
    if job.status != Status.RUNNING:
        return True

    retry_after = 0
    try:
        status, payload_bytes = _render_job(job, base_url)
    except OSError:
        payload_bytes = None
        if job.attempts < MAX_ATTEMPTS:
            status = Status.QUEUED
            retry_after = RETRY_DELAYS[job.attempts - 1]
        else:
            status = Status.FAILED
    _finish_job(job, status, payload_bytes, retry_after)
    return True


def run_album_dry_runs(album_id, base_url):
    with transaction.atomic():
        album = Album.objects.select_for_update().get(pk=album_id, ready=True, published=True)
        album.pixel_post_dry_runs.filter(status__in=MANUAL_RETRY).update(
            status=Status.QUEUED, attempts=0, next_attempt_at=timezone.now(),
        )
    while process_next_dry_run(base_url, album_id=album_id):
        pass
