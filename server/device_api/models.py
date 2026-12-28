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


class Transfer(models.Model):
    album = models.OneToOneField(Album, on_delete=models.CASCADE, primary_key=True)
    device = models.ForeignKey(Device, on_delete=models.PROTECT)
    firmware_version = models.CharField(max_length=64)
    started_at = models.DateTimeField(null=True)
    completion = models.JSONField(null=True)
    last_activity_at = models.DateTimeField(null=True)

    def record_activity(self):
        if self.completion is None:
            self.last_activity_at = timezone.now()
            self.save(update_fields=["last_activity_at"])
