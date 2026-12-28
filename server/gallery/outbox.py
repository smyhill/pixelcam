from django.db import transaction
from django.utils import timezone

from .models import Album, DeliveryPreferences, PixelPostDryRun
from .pixel_post import email_preview, message_context, preview_jpeg


CHANNEL_FIELDS = {
    PixelPostDryRun.Channel.EMAIL: "email",
    PixelPostDryRun.Channel.MMS: "phone",
}
PENDING = (PixelPostDryRun.Status.QUEUED, PixelPostDryRun.Status.NEEDS_COVER)


@transaction.atomic
def set_album_publication(album_id, published):
    album = Album.objects.select_for_update().get(pk=album_id, ready=True)
    if album.published == published:
        return
    album.published = published
    album.save(update_fields=["published"])
    if not published:
        album.pixel_post_dry_runs.filter(status__in=PENDING).update(status=PixelPostDryRun.Status.CANCELLED)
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
            if job.status == PixelPostDryRun.Status.CANCELLED:
                job.photo = photo
                job.status = PixelPostDryRun.Status.QUEUED
                job.queued_at = timezone.now()
                job.save(update_fields=["photo", "status", "queued_at"])


@transaction.atomic
def update_delivery_preferences(user, destinations):
    preferences, _ = DeliveryPreferences.objects.select_for_update().get_or_create(user=user)
    changed = [channel for channel, field in CHANNEL_FIELDS.items()
               if getattr(preferences, field) != destinations[field]]
    if changed:
        PixelPostDryRun.objects.filter(viewer=user, status__in=PENDING, channel__in=changed).update(
            status=PixelPostDryRun.Status.CANCELLED,
        )
    preferences.email = destinations["email"]
    preferences.phone = destinations["phone"]
    preferences.save(update_fields=["email", "phone"])


@transaction.atomic
def run_album_dry_runs(album_id, album_url):
    album = Album.objects.select_for_update().get(pk=album_id, ready=True, published=True)
    jobs = album.pixel_post_dry_runs.filter(status__in=PENDING).select_related(
        "viewer__deliverypreferences", "photo",
    )
    context = message_context(album, album_url)
    mms_text = f"{context['mms_caption']}\n{album_url}".encode()
    covers = {}
    for job in jobs:
        preference = getattr(job.viewer, "deliverypreferences", None)
        if (not job.viewer.is_active or job.viewer.is_staff or preference is None
                or not getattr(preference, CHANNEL_FIELDS[job.channel])):
            job.status = PixelPostDryRun.Status.CANCELLED
        else:
            if job.photo_id not in covers:
                covers[job.photo_id] = preview_jpeg(job.photo)
            jpeg = covers[job.photo_id]
            if job.channel == PixelPostDryRun.Channel.EMAIL:
                job.payload_bytes = len(email_preview(context, jpeg))
                job.status = PixelPostDryRun.Status.COMPLETE
            elif jpeg:
                job.payload_bytes = len(mms_text) + len(jpeg)
                job.status = PixelPostDryRun.Status.COMPLETE
            else:
                job.status = PixelPostDryRun.Status.NEEDS_COVER
        job.save(update_fields=["status", "payload_bytes"])
