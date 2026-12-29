from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.dateparse import parse_datetime


PHOTO_TRIGGERS = {"manual": "Manual capture", "hr": "Heart-rate burst", "synthetic_hr": "Simulated heart-rate burst"}
DEFAULT_ALBUM_TITLE = "Untitled session"
TEST_WALK_TITLE = "Test walk"


class Album(models.Model):
    id = models.UUIDField(primary_key=True, editable=False)
    title = models.CharField(max_length=120, default=DEFAULT_ALBUM_TITLE)
    walk_note = models.TextField(max_length=1000, blank=True, default="", db_default="")
    duration_ms = models.PositiveIntegerField()
    imported_at = models.DateTimeField(auto_now_add=True)
    published = models.BooleanField(default=False)
    test_walk = models.BooleanField(default=False, db_default=False, editable=False)
    share_telemetry_chart = models.BooleanField(default=False)
    share_telemetry_csv = models.BooleanField(default=False)
    ready = models.BooleanField(default=True)
    cover_photo = models.ForeignKey("Photo", on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="+", editable=False)

    class Meta:
        ordering = ["-imported_at", "id"]
        constraints = [models.CheckConstraint(
            condition=models.Q(test_walk=False) | models.Q(published=False), name="test_walk_stays_private",
        )]

    def __str__(self):
        return self.title

    @property
    def photo_directory(self):
        return settings.PRIVATE_PHOTOS / str(self.pk)

    @property
    def duration_seconds(self):
        return self.duration_ms / 1000

    @property
    def capture_time(self):
        transfer = getattr(self, "transfer", None)
        if transfer and transfer.started_at:
            return transfer.started_at
        photos = getattr(self, "visible_photo_list", None)
        if photos is None:
            photos = self.photos.all()
        return min((stamp for photo in photos if (stamp := photo.captured_at)), default=None)

    @property
    def display_cover(self):
        if self.cover_photo and self.cover_photo.album_id == self.pk and not self.cover_photo.is_hidden:
            return self.cover_photo
        if hasattr(self, "visible_photo_list"):
            return next(iter(self.visible_photo_list), None)
        return self.photos.filter(is_hidden=False).first()


class Photo(models.Model):
    id = models.UUIDField(primary_key=True, editable=False)
    album = models.ForeignKey(Album, on_delete=models.CASCADE, related_name="photos")
    event_id = models.UUIDField()
    offset_ms = models.PositiveIntegerField()
    burst_index = models.PositiveIntegerField()
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    byte_count = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    device_metadata = models.JSONField(null=True)
    is_favorite = models.BooleanField(default=False)
    is_hidden = models.BooleanField(default=False)

    class Meta:
        ordering = ["offset_ms", "burst_index", "id"]

    @property
    def filename(self):
        return f"{self.pk}.jpg"

    @property
    def file_path(self):
        return self.album.photo_directory / self.filename

    @property
    def offset_seconds(self):
        return self.offset_ms / 1000

    @property
    def captured_at(self):
        metadata = self.device_metadata if isinstance(self.device_metadata, dict) else {}
        timestamp = metadata.get("captured_at")
        try:
            captured_at = parse_datetime(timestamp) if isinstance(timestamp, str) else None
        except (ValueError, OverflowError):
            return None
        return captured_at if captured_at and timezone.is_aware(captured_at) else None

    @property
    def capture_details(self):
        metadata = self.device_metadata if isinstance(self.device_metadata, dict) else {}
        source = metadata.get("trigger_source")
        simulated = source == "synthetic_hr"
        prefix = "simulated_" if simulated else ""
        rate = metadata.get(prefix + "heart_rate_bpm")
        baseline = metadata.get(prefix + "baseline_bpm")
        measured = source in ("hr", "synthetic_hr")
        return {
            "captured_at": self.captured_at,
            "trigger": PHOTO_TRIGGERS.get(source) if isinstance(source, str) else None,
            "simulated": simulated,
            "bpm": rate if measured and type(rate) is int and 0 < rate <= 300 else None,
            "baseline": baseline if measured and type(baseline) is int and 0 < baseline <= 300 else None,
        }


class SessionTelemetry(models.Model):
    album = models.OneToOneField(Album, on_delete=models.CASCADE, primary_key=True, related_name="telemetry")
    sha256 = models.CharField(max_length=64)
    row_count = models.PositiveIntegerField()
    last_offset_ms = models.PositiveBigIntegerField()

    @property
    def file_path(self):
        return settings.PRIVATE_TELEMETRY / f"{self.pk}.csv"


class ViewerInvite(models.Model):
    class Decision(models.TextChoices):
        APPROVED = "approved", "Approved"
        DECLINED = "declined", "Declined"

    token_digest = models.CharField(primary_key=True, max_length=64, editable=False)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True)
    cancelled_at = models.DateTimeField(null=True)
    invited_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
                                   related_name="issued_viewer_invites")
    requested_account = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
                                            related_name="viewer_signup_invite")
    decision = models.CharField(max_length=8, choices=Decision.choices, blank=True, default="")


class DeliveryPreferences(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    email = models.EmailField(blank=True)
    email_verified_at = models.DateTimeField(null=True, editable=False)
    phone = models.CharField(max_length=16, blank=True)
    phone_consented_at = models.DateTimeField(null=True, editable=False)
    phone_verified_at = models.DateTimeField(null=True, editable=False)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["phone"], condition=models.Q(phone_verified_at__isnull=False),
            name="unique_verified_pixel_post_phone",
        )]


class PixelPostDryRun(models.Model):
    class Channel(models.TextChoices):
        EMAIL = "email", "Email"
        MMS = "mms", "MMS (previous preview)"
        REVIEW_SMS = "sms", "Owner review SMS"
        VIEWER_SMS = "text", "Viewer SMS"

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Processing"
        COMPLETE = "complete", "Dry run complete"
        CANCELLED = "cancelled", "Cancelled"
        NEEDS_COVER = "needs_cover", "Needs a readable cover"
        FAILED = "failed", "Dry run failed"
        ACCEPTED = "accepted", "Accepted by Textbelt"
        REJECTED = "rejected", "Textbelt declined the text"
        UNCERTAIN = "uncertain", "Text delivery uncertain"
        LIMIT = "limit", "Daily text limit reached"
        EMAIL_ACCEPTED = "mail_accept", "Accepted by Resend"
        EMAIL_REJECTED = "mail_reject", "Resend declined the email"
        EMAIL_UNCERTAIN = "mail_unknown", "Email delivery uncertain"
        EMAIL_LIMIT = "mail_limit", "Daily email limit reached"

    album = models.ForeignKey(Album, on_delete=models.CASCADE, related_name="pixel_post_dry_runs")
    viewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    photo = models.ForeignKey(Photo, on_delete=models.SET_NULL, null=True)
    channel = models.CharField(max_length=5, choices=Channel.choices)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.QUEUED)
    queued_at = models.DateTimeField(default=timezone.now)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    attempts = models.PositiveSmallIntegerField(default=0)
    claim_token = models.UUIDField(null=True)
    lease_expires_at = models.DateTimeField(null=True)
    payload_bytes = models.PositiveIntegerField(null=True)
    live_sms = models.BooleanField(default=False)
    live_email = models.BooleanField(default=False, db_default=False)
    sms_started_at = models.DateTimeField(null=True, db_index=True)
    email_started_at = models.DateTimeField(null=True, db_index=True)
    provider_id = models.CharField(max_length=36, blank=True)

    @property
    def live_delivery(self):
        return self.live_sms or self.live_email

    @property
    def status_label(self):
        if self.status == self.Status.QUEUED and self.attempts:
            return "Waiting to retry"
        return self.get_status_display()

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=("album", "viewer", "channel"), name="unique_pixel_post_dry_run",
        )]
        indexes = [
            models.Index(fields=("status", "next_attempt_at"), name="pixel_post_due_idx"),
            models.Index(fields=("status", "lease_expires_at"), name="pixel_post_lease_idx"),
        ]
