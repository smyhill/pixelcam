from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import Client, TestCase
from django.urls import reverse
from PIL import Image

from .models import Album, DeliveryPreferences, Photo, PixelPostDryRun


class PixelPostOutboxTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.users = get_user_model().objects
        owner = self.users.create_superuser("owner")
        settings = self.settings(PRIVATE_PHOTOS=Path(temp.name), PIXELCAM_OWNER_USER_ID=owner.pk)
        settings.enable()
        self.addCleanup(settings.disable)
        self.client.force_login(owner)
        self.album = Album.objects.create(id=uuid4(), duration_ms=250)
        self.album.photo_directory.mkdir()
        photo_id = uuid4()
        self.image = self.album.photo_directory / f"{photo_id}.jpg"
        Image.new("RGB", (40, 30), "green").save(self.image)
        raw = self.image.read_bytes()
        Photo.objects.create(
            id=photo_id, album=self.album, event_id=uuid4(), offset_ms=10, burst_index=0,
            width=40, height=30, byte_count=len(raw), sha256=sha256(raw).hexdigest(),
        )
        self.publication = reverse("album_publication", args=[self.album.pk])
        self.preview = reverse("pixel_post", args=[self.album.pk])
        self.run = reverse("run_pixel_post", args=[self.album.pk])

    def subscribe(self, username, *, email="", phone="", **account_fields):
        viewer = self.users.create_user(username, **account_fields)
        DeliveryPreferences.objects.create(user=viewer, email=email, phone=phone)
        return viewer

    def test_publish_queues_each_opted_in_channel_only_once_and_runs_locally(self):
        both = self.subscribe("both", email="both@example.invalid", phone="+12025550123")
        email = self.subscribe("email", email="email@example.invalid")
        mms = self.subscribe("mms", phone="+12025550124")
        self.subscribe("neither")
        self.subscribe("inactive", email="inactive@example.invalid", is_active=False)
        staff = self.subscribe("staff", email="staff@example.invalid", is_staff=True)
        self.users.create_user("no-preferences")
        for _ in range(2):
            self.assertEqual(self.client.post(self.publication, {"action": "publish"}).status_code, 302)

        expected = {(both.pk, "email"), (both.pk, "mms"), (email.pk, "email"), (mms.pk, "mms")}
        self.assertEqual(set(PixelPostDryRun.objects.values_list("viewer_id", "channel")), expected)
        self.assertEqual(PixelPostDryRun.objects.filter(status="queued").count(), 4)
        preview = self.client.get(self.preview)
        self.assertContains(preview, "Dry-run outbox")
        self.assertContains(preview, "Process outbox")
        self.assertNotContains(preview, "both@example.invalid")
        self.assertNotContains(preview, "+12025550123")
        other = Client()
        other.force_login(staff)
        self.assertNotContains(other.get(self.preview), "Dry-run outbox")
        self.assertEqual(other.post(self.run).status_code, 403)
        self.assertEqual(self.client.get(self.run).status_code, 405)

        for _ in range(2):
            self.assertRedirects(self.client.post(self.run), self.preview)
        self.assertEqual(PixelPostDryRun.objects.filter(status="complete", payload_bytes__gt=0).count(), 4)
        self.assertContains(self.client.get(self.preview), "Dry run complete", count=4)
        self.assertEqual(mail.outbox, [])

    def test_preference_changes_and_returning_to_draft_cancel_pending_jobs(self):
        viewer = self.subscribe("viewer", email="viewer@example.invalid", phone="+12025550123")
        other = self.subscribe("other", email="other@example.invalid")
        self.client.post(self.publication, {"action": "publish"})
        original_ids = set(PixelPostDryRun.objects.values_list("pk", flat=True))

        viewer_client = Client()
        viewer_client.force_login(viewer)
        viewer_client.post(reverse("delivery_preferences"), {
            "email_enabled": "on", "email": "changed@example.invalid",
        })
        self.assertEqual(PixelPostDryRun.objects.filter(viewer=viewer, status="cancelled").count(), 2)
        self.assertEqual(PixelPostDryRun.objects.get(viewer=other).status, "queued")

        self.client.post(self.publication, {"action": "unpublish"})
        self.assertEqual(self.client.post(self.run).status_code, 404)
        self.assertEqual(PixelPostDryRun.objects.filter(status="cancelled").count(), 3)
        self.client.post(self.publication, {"action": "publish"})
        self.assertEqual(set(PixelPostDryRun.objects.values_list("pk", flat=True)), original_ids)
        self.assertEqual(PixelPostDryRun.objects.filter(status="queued").count(), 2)
        self.assertEqual(PixelPostDryRun.objects.get(channel="mms").status, "cancelled")

    def test_missing_cover_blocks_mms_but_email_dry_run_can_complete(self):
        self.subscribe("both", email="both@example.invalid", phone="+12025550123")
        self.client.post(self.publication, {"action": "publish"})
        original = self.image.read_bytes()
        self.image.unlink()
        self.client.post(self.run)
        self.assertEqual(PixelPostDryRun.objects.get(channel="email").status, "complete")
        self.assertEqual(PixelPostDryRun.objects.get(channel="mms").status, "needs_cover")
        self.image.write_bytes(original)
        self.client.post(self.run)
        self.assertEqual(PixelPostDryRun.objects.get(channel="mms").status, "complete")
        self.assertEqual(mail.outbox, [])

    def test_admin_publication_queues_jobs_and_empty_albums_do_not(self):
        self.subscribe("email", email="email@example.invalid")
        change = reverse("admin:gallery_album_change", args=[self.album.pk])
        response = self.client.post(change, {"title": "Admin publish", "published": "on", "_save": "Save"})
        self.assertEqual(response.status_code, 302)
        self.album.refresh_from_db()
        self.assertTrue(self.album.published)
        self.assertEqual(self.album.title, "Admin publish")
        self.assertEqual(PixelPostDryRun.objects.get().album_id, self.album.pk)

        empty = Album.objects.create(id=uuid4(), duration_ms=0)
        empty_publication = reverse("album_publication", args=[empty.pk])
        self.assertEqual(self.client.post(empty_publication, {"action": "publish"}).status_code, 302)
        self.assertFalse(empty.pixel_post_dry_runs.exists())

    def test_queue_failure_rolls_back_publication(self):
        self.subscribe("viewer", email="viewer@example.invalid", phone="+12025550123")
        save = PixelPostDryRun.save

        def fail_second_channel(job, *args, **kwargs):
            if job.channel == PixelPostDryRun.Channel.MMS:
                raise RuntimeError("queue failure")
            return save(job, *args, **kwargs)

        with patch.object(PixelPostDryRun, "save", autospec=True, side_effect=fail_second_channel):
            with self.assertRaisesMessage(RuntimeError, "queue failure"):
                self.client.post(self.publication, {"action": "publish"})
        self.album.refresh_from_db()
        self.assertFalse(self.album.published)
        self.assertFalse(PixelPostDryRun.objects.exists())
