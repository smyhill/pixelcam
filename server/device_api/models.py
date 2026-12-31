import uuid

from django.db import models
from django.utils import timezone

from gallery.models import Album


class Device(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    token_digest = models.CharField(max_length=64)
    enabled = models.BooleanField(default=True)
    last_seen_at = models.DateTimeField(null=True)

    health_at = models.DateTimeField(null=True)
    sd_total_bytes = models.PositiveBigIntegerField(null=True)
    sd_free_bytes = models.PositiveBigIntegerField(null=True)
    wifi_dbm = models.SmallIntegerField(null=True)

    @property
    def low_storage(self):
        return self.sd_free_bytes is not None and self.sd_free_bytes < 256 * 1024**2


class Transfer(models.Model):
    class Stage(models.TextChoices):
        REGISTRATION = "registration", "Session registration"
        PHOTO = "photo", "Photo upload"
        TELEMETRY = "telemetry", "Telemetry upload"
        COMPLETION = "completion", "Finalizing walk"

    album = models.OneToOneField(Album, on_delete=models.CASCADE, primary_key=True)
    device = models.ForeignKey(Device, on_delete=models.PROTECT)
    firmware_version = models.CharField(max_length=64)
    started_at = models.DateTimeField(null=True)
    completion = models.JSONField(null=True)
    last_activity_at = models.DateTimeField(null=True)
    progress_stage = models.CharField(max_length=12, choices=Stage.choices, blank=True, db_default="")
    last_progress_at = models.DateTimeField(null=True)
    retry_stage = models.CharField(max_length=12, choices=Stage.choices, blank=True, db_default="")
    retry_code = models.SmallIntegerField(null=True)
    last_retry_at = models.DateTimeField(null=True)

    def record_activity(self, progress=None):
        if self.completion is None:
            self.last_activity_at = timezone.now()
            fields = ["last_activity_at"]
            if progress:
                self.progress_stage = progress
                self.last_progress_at = self.last_activity_at
                fields += ["progress_stage", "last_progress_at"]
            self.save(update_fields=fields)

    @property
    def retry_reason(self):
        reasons = {
            -100: "Wi-Fi or network clock unavailable",
            -101: "Incomplete server acknowledgement",
            -102: "Test connection drop",
            -11: "Response timed out",
            -5: "Connection dropped",
            -1: "Connection could not be opened",
            408: "Server request timed out",
            429: "Server asked the device to slow down",
        }
        if self.retry_code in reasons:
            return reasons[self.retry_code]
        if self.retry_code is not None and self.retry_code >= 500:
            return f"Server error (HTTP {self.retry_code})"
        return "Network transport error"
