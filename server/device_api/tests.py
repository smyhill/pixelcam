from contextlib import closing
from datetime import datetime, timedelta, timezone as utc
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from gallery.models import Album, DeliveryPreferences, Photo, PixelPostDryRun, SessionTelemetry
from gallery.outbox import process_next_job
from gallery.telemetry import COLUMNS

from .models import Device, Transfer


class DeviceApiTests(TestCase):
    def setUp(self):
        cache.clear()
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        settings = self.settings(
            PRIVATE_PHOTOS=Path(temporary.name) / "photos",
            PRIVATE_TELEMETRY=Path(temporary.name) / "telemetry",
        )
        settings.enable()
        self.addCleanup(settings.disable)
        self.owner_token = self.token_for("Freenove")
        self.other_token = self.token_for("other")
        self.session_id = uuid4()
        self.photo_id = uuid4()
        self.complete_path = f"/api/v1/sessions/{self.session_id}/complete/"
        self.registration = {
            "session_id": str(self.session_id), "started_at": None, "firmware_version": "test"
        }
        self.manifest = {
            "ended_at": None, "duration_ms": 100, "telemetry_expected": False,
            "expected_photo_ids": [str(self.photo_id)], "expected_photo_count": 1,
        }
        buffer = BytesIO()
        Image.new("RGB", (40, 30), color="green").save(buffer, "JPEG")
        self.jpeg = buffer.getvalue()
        self.metadata = {
            "session_id": str(self.session_id), "photo_id": str(self.photo_id),
            "event_id": str(uuid4()), "offset_ms": 30, "burst_index": 0,
            "trigger_source": "manual", "sha256": sha256(self.jpeg).hexdigest(),
        }

    def token_for(self, name):
        identifier = uuid4()
        token = f"{identifier.hex}.{token_urlsafe(32)}"
        Device.objects.create(id=identifier, name=name, token_digest=sha256(token.encode()).hexdigest())
        return token

    def post_json(self, path, data, token=None, secure=True, retry=None):
        headers = {"Authorization": f"Bearer {token or self.owner_token}"}
        if retry is not None:
            headers["X-PixelCam-Retry"] = retry
        return self.client.post(
            path, data, content_type="application/json", secure=secure,
            headers=headers,
        )

    def register(self, token=None, secure=True):
        return self.post_json("/api/v1/sessions/", self.registration, token=token, secure=secure)

    def upload(self, raw=None, metadata=None, token=None):
        return self.client.post(
            "/api/v1/captures/", secure=True,
            data={"photo": SimpleUploadedFile("ignored-name.jpg", raw or self.jpeg),
                  "metadata": json.dumps(metadata or self.metadata)},
            headers={"Authorization": f"Bearer {token or self.owner_token}"},
        )

    def test_retry_completion_and_gallery_visibility(self):
        self.assertEqual(self.register().status_code, 201)
        self.assertEqual(self.register().status_code, 200)
        self.assertEqual(self.register(secure=False).status_code, 403)
        self.assertEqual(self.register(token="bad").status_code, 401)
        self.assertEqual(self.register(token=self.other_token).status_code, 404)
        incomplete = self.post_json(self.complete_path, self.manifest)
        self.assertEqual(incomplete.status_code, 409)
        self.assertEqual(incomplete.json()["missing_photo_ids"], [str(self.photo_id)])
        self.assertEqual(self.upload(token=self.other_token).status_code, 404)
        self.assertEqual(self.upload().status_code, 201)
        self.assertEqual(self.upload().status_code, 200)
        self.assertEqual(self.upload(metadata={**self.metadata, "offset_ms": 31}).status_code, 409)

        user = get_user_model().objects.create_user("owner", is_staff=True)
        self.client.force_login(user)
        album = reverse("album", args=[self.session_id])
        original = reverse("photo", args=[self.photo_id])
        self.assertEqual(self.client.get(album).status_code, 404)
        self.assertEqual(self.client.get(original).status_code, 404)
        self.assertEqual(self.post_json(self.complete_path, self.manifest).status_code, 200)
        self.assertEqual(self.post_json(self.complete_path, self.manifest).status_code, 200)
        self.assertEqual(
            self.post_json(self.complete_path, {**self.manifest, "duration_ms": 101}).status_code,
            409,
        )
        self.assertEqual(self.upload(metadata={**self.metadata, "photo_id": str(uuid4())}).status_code, 409)
        self.assertContains(self.client.get(album), "Draft")
        self.assertTrue(Album.objects.get().ready)
        self.assertFalse(Album.objects.get().published)
        self.assertEqual(Photo.objects.get().file_path.read_bytes(), self.jpeg)

    def test_short_offline_walk_keeps_capture_dates_through_sync_retries(self):
        # The board acquired its first clock at home, eight seconds after this walk started.
        started = datetime(2026, 11, 21, 22, 15, tzinfo=utc.utc)
        self.registration["started_at"] = started.isoformat()
        self.assertEqual(self.register().status_code, 201)
        self.assertEqual(self.register().status_code, 200)
        photo_ids = []
        for index, offset in enumerate((100, 800, 1500)):
            photo_id = str(uuid4())
            photo_ids.append(photo_id)
            captured = started + timedelta(milliseconds=offset)
            metadata = {
                **self.metadata, "photo_id": photo_id, "offset_ms": offset, "burst_index": index,
                "trigger_source": "synthetic_hr", "captured_at": captured.isoformat(),
                "simulated_heart_rate_bpm": 111, "simulated_baseline_bpm": 75, "simulation_at_ms": 36000,
            }
            self.assertEqual(self.upload(metadata=metadata).status_code, 201)
            self.assertEqual(self.upload(metadata=metadata).status_code, 200)
            self.assertEqual(Photo.objects.get(pk=photo_id).captured_at, captured)
        manifest = {
            **self.manifest, "ended_at": (started + timedelta(seconds=3)).isoformat(), "duration_ms": 3000,
            "expected_photo_count": 3, "expected_photo_ids": photo_ids,
        }
        for _ in range(2):
            self.assertEqual(self.post_json(self.complete_path, manifest).status_code, 200)
        self.assertEqual(Album.objects.get().capture_time, started)
        self.assertEqual(Transfer.objects.get().completion["ended_at"], manifest["ended_at"])
        self.assertEqual(Photo.objects.count(), 3)

    def test_resume_upload_uses_completion_to_find_only_missing_parts(self):
        self.assertEqual(self.register().status_code, 201)
        self.assertEqual(self.upload().status_code, 201)
        second_photo = str(uuid4())
        raw = (",".join(COLUMNS) + "\n10,simulated,sample,,75,yes,,0,1,0\n").encode()
        digest = sha256(raw).hexdigest()
        manifest = {
            **self.manifest, "expected_photo_ids": [str(self.photo_id), second_photo],
            "expected_photo_count": 2, "telemetry_expected": True,
            "heart_rate_telemetry": {"row_count": 1, "sha256": digest},
        }
        pending = self.post_json(self.complete_path, manifest)
        self.assertEqual(pending.status_code, 409)
        self.assertEqual(pending.json(), {
            "error": "photo_set_conflict", "missing_photo_ids": [second_photo],
            "extra_photo_ids": [], "invalid_photo_ids": [],
        })
        self.assertEqual(self.upload(metadata={**self.metadata, "photo_id": second_photo}).status_code, 201)
        self.assertEqual(self.post_json(self.complete_path, manifest).json()["error"], "telemetry_missing")
        uploaded = self.client.put(
            f"/api/v1/sessions/{self.session_id}/telemetry/", raw, content_type="text/csv",
            secure=True, headers={"Authorization": f"Bearer {self.owner_token}", "X-Content-SHA256": digest},
        )
        self.assertEqual(uploaded.status_code, 201)
        self.assertEqual(self.post_json(self.complete_path, manifest).status_code, 200)
        self.assertEqual(self.post_json(self.complete_path, manifest).status_code, 200)
        self.assertEqual(Photo.objects.count(), 2)
        self.assertEqual(SessionTelemetry.objects.count(), 1)

    def test_dated_device_walk_suggests_a_name_and_retry_preserves_renames(self):
        self.registration["started_at"] = "2026-11-21T23:30:00Z"
        self.assertEqual(self.register().status_code, 201)
        self.assertEqual(self.upload().status_code, 201)
        self.assertEqual(self.post_json(self.complete_path, self.manifest).status_code, 200)
        album = Album.objects.get(pk=self.session_id)
        self.assertEqual(album.title, "Saturday evening walk")
        album.title = "Walk past the park"
        album.save(update_fields=["title"])
        self.assertEqual(self.post_json(self.complete_path, self.manifest).status_code, 200)
        album.refresh_from_db()
        self.assertEqual(album.title, "Walk past the park")

    def test_camera_health_tracks_registration_retries_and_isolates_devices(self):
        owner = get_user_model().objects.create_superuser("owner")
        self.client.force_login(owner)
        url = reverse("sync_status")
        self.registration["firmware_version"] = "bench-sync-v1"
        health = {"sd_total_bytes": 32 * 1024**3, "sd_free_bytes": 100 * 1024**2, "wifi_dbm": -65}
        self.registration["health"] = health
        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk):
            self.assertEqual(self.register().status_code, 201)
            page = self.client.get(url)
            self.assertContains(page, "Camera health")
            self.assertContains(page, "bench-sync-v1", count=1)
            self.assertContains(page, "Low space", count=1)
            self.assertContains(page, "-65 dBm", count=1)
            self.assertEqual(page.context["devices"][0].pending, 1)
            self.assertIsNone(page.context["devices"][0].last_success)
            self.assertEqual(self.register(token=self.other_token).status_code, 404)
            self.assertIsNone(Device.objects.get(name="other").health_at)
            health["sd_free_bytes"] = 12 * 1024**3
            health.pop("wifi_dbm")
            self.assertEqual(self.register().status_code, 200)
            self.assertEqual(Transfer.objects.count(), 1)
            page = self.client.get(url)
            self.assertNotContains(page, "Low space")
            self.assertNotContains(page, "-65 dBm")
            self.assertContains(page, "12.0\xa0GB free of 32.0\xa0GB")
            self.assertEqual(self.upload().status_code, 201)
            self.assertEqual(self.post_json(self.complete_path, self.manifest).status_code, 200)
            camera = self.client.get(url).context["devices"][0]
            self.assertEqual(camera.pending, 0)
            self.assertEqual(camera.last_success, Transfer.objects.get().last_activity_at)

    def test_invalid_health_cannot_overwrite_last_snapshot(self):
        valid = {"sd_total_bytes": 100, "sd_free_bytes": 0, "wifi_dbm": -70}
        self.registration["health"] = valid
        self.assertEqual(self.register().status_code, 201)
        for field, value in [("sd_total_bytes", 0), ("sd_free_bytes", 101), ("sd_free_bytes", True),
                             ("wifi_dbm", 1), ("wifi_dbm", -128), ("sd_total_bytes", 2**64)]:
            self.registration["health"] = {**valid, field: value}
            self.assertEqual(self.register().status_code, 400)
        del self.registration["health"]
        self.assertEqual(self.register().status_code, 200)
        device = Device.objects.get(name="Freenove")
        self.assertEqual(device.sd_free_bytes, 0)
        self.assertEqual(device.wifi_dbm, -70)
        self.assertTrue(device.low_storage)

    def test_owner_sync_status_follows_upload_pause_resume_and_completion(self):
        owner = get_user_model().objects.create_superuser("owner")
        self.client.force_login(owner)
        status_url = reverse("sync_status")
        album_url = reverse("album", args=[self.session_id])
        device = Device.objects.get(name="Freenove")

        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk):
            self.assertEqual(self.register(token="bad").status_code, 401)
            device.refresh_from_db()
            self.assertIsNone(device.last_seen_at)
            empty = self.client.get(status_url)
            self.assertContains(empty, "No check-in recorded yet.")
            self.assertContains(empty, "No walks have started uploading yet.")

            self.assertEqual(self.register().status_code, 201)
            device.refresh_from_db()
            self.assertIsNotNone(device.last_seen_at)
            uploading = self.client.get(status_url)
            self.assertContains(uploading, "Last check-in")
            self.assertContains(uploading, "Uploading")
            self.assertContains(uploading, "0 photos received")
            self.assertNotContains(uploading, album_url)
            self.assertIn("no-store", uploading["Cache-Control"])

            stale_at = timezone.now() - timedelta(minutes=6)
            Transfer.objects.filter(pk=self.session_id).update(last_activity_at=stale_at)
            Device.objects.filter(pk=device.pk).update(last_seen_at=stale_at)
            self.assertContains(self.client.get(status_url), "Waiting to resume")
            self.assertEqual(self.register().status_code, 200)
            self.assertEqual(self.upload().status_code, 201)
            self.assertEqual(self.upload().status_code, 200)
            resumed = self.client.get(status_url)
            self.assertContains(resumed, "Uploading")
            self.assertContains(resumed, "1 photo received")
            self.assertNotContains(resumed, "Waiting to resume")
            device.refresh_from_db()
            self.assertGreater(device.last_seen_at, stale_at)

            self.assertEqual(self.post_json(self.complete_path, self.manifest).status_code, 200)
            completed_at = Transfer.objects.get(pk=self.session_id).last_activity_at
            self.assertEqual(self.post_json(self.complete_path, self.manifest).status_code, 200)
            self.assertEqual(Transfer.objects.get(pk=self.session_id).last_activity_at, completed_at)
            done = self.client.get(status_url)
            self.assertContains(done, ">Complete</span>")
            self.assertContains(done, f'href="{album_url}"')
            self.assertContains(done, "1 photo received")
            self.assertNotContains(done, "Uploading")

            Transfer.objects.filter(pk=self.session_id).update(last_activity_at=None)
            self.assertContains(self.client.get(status_url), ">Complete</span>")

    def test_sync_status_page_and_navigation_are_owner_only(self):
        status_url = reverse("sync_status")
        home = reverse("albums")
        users = get_user_model().objects
        owner = users.create_superuser("owner")
        self.assertRedirects(self.client.get(status_url), f"/accounts/login/?next={status_url}")
        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk):
            for user in (users.create_user("viewer"), users.create_superuser("other-admin")):
                with self.subTest(user=user.username):
                    self.client.force_login(user)
                    self.assertNotContains(self.client.get(home), f'href="{status_url}"')
                    self.assertEqual(self.client.get(status_url).status_code, 403)

            self.client.force_login(owner)
            self.assertContains(self.client.get(home), f'href="{status_url}"')

    def test_sync_diagnostics_show_retry_and_progress_without_changing_idempotency(self):
        owner = get_user_model().objects.create_superuser("owner")
        self.client.force_login(owner)
        path = reverse("sync_status")

        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk):
            registration = self.post_json("/api/v1/sessions/", self.registration,
                                          retry=f"{self.session_id}:registration:503")
            self.assertEqual(registration.status_code, 201)
            transfer = Transfer.objects.get(pk=self.session_id)
            self.assertEqual(transfer.progress_stage, Transfer.Stage.REGISTRATION)
            self.assertEqual(transfer.retry_code, 503)
            self.assertLessEqual(transfer.last_retry_at, transfer.last_progress_at)

            photo_retry = f"{self.session_id}:photo:-5"
            self.assertEqual(self.post_json(self.complete_path, self.manifest, retry=photo_retry,
                                            token=self.other_token).status_code, 404)
            self.assertEqual(self.post_json(self.complete_path, self.manifest,
                                            retry=f"{self.session_id}:photo:999").status_code, 409)
            transfer.refresh_from_db()
            self.assertEqual(transfer.retry_code, 503)

            self.assertEqual(self.post_json(self.complete_path, self.manifest, retry=photo_retry).status_code, 409)
            waiting = self.client.get(path)
            self.assertContains(waiting, "Waiting to retry")
            self.assertContains(waiting, "Last progress · Session registration")
            self.assertContains(waiting, "Last retry · Photo upload · Connection dropped")

            self.assertEqual(self.upload().status_code, 201)
            transfer.refresh_from_db()
            progress = transfer.last_progress_at
            self.assertEqual(transfer.progress_stage, Transfer.Stage.PHOTO)
            self.assertEqual(self.upload().status_code, 200)
            transfer.refresh_from_db()
            self.assertEqual(transfer.last_progress_at, progress)
            self.assertContains(self.client.get(path), "Last progress · Photo upload")
            self.assertNotContains(self.client.get(path), "Waiting to retry")

            self.assertEqual(self.post_json(self.complete_path, self.manifest).status_code, 200)
            self.assertEqual(self.post_json(self.complete_path, self.manifest,
                                            retry=f"{self.session_id}:completion:-11").status_code, 200)
            done = self.client.get(path)
            self.assertContains(done, ">Complete</span>")
            self.assertContains(done, "Last retry · Finalizing walk · Response timed out")

    def test_corrupt_upload_and_missing_file_on_retry(self):
        self.assertEqual(self.register().status_code, 201)
        invalid = b"not a jpeg"
        self.assertEqual(self.upload(raw=invalid).json()["error"], "digest_mismatch")
        error = self.upload(raw=invalid, metadata={**self.metadata, "sha256": sha256(invalid).hexdigest()})
        self.assertEqual(error.json()["error"], "invalid_jpeg")
        self.assertFalse(Photo.objects.exists())
        self.assertEqual(self.upload().status_code, 201)
        Photo.objects.get().file_path.unlink()
        self.assertEqual(self.post_json(self.complete_path, self.manifest).status_code, 409)
        self.assertEqual(self.upload().status_code, 200)
        self.assertEqual(self.post_json(self.complete_path, self.manifest).status_code, 200)

    def test_test_walk_sync_keeps_media_private_and_queues_no_notifications(self):
        users = get_user_model().objects
        owner = users.create_superuser("owner")
        viewer = users.create_user("viewer")
        other_staff = users.create_superuser("other-admin")
        now = timezone.now()
        DeliveryPreferences.objects.create(
            user=viewer, email="test@example.invalid", email_verified_at=now, phone="+12025550123",
            phone_consented_at=now, phone_verified_at=now,
        )
        registration_path = "/api/v1/sessions/"
        registration = {**self.registration, "test_walk": True}
        telemetry = (",".join(COLUMNS) + "\n10,simulated,sample,,75,yes,,0,1,0\n").encode()
        digest = sha256(telemetry).hexdigest()
        manifest = {**self.manifest, "test_walk": True, "telemetry_expected": True,
                    "heart_rate_telemetry": {"row_count": 1, "sha256": digest}}
        album_url = reverse("album", args=[self.session_id])
        media_url = reverse("photo", args=[self.photo_id])
        telemetry_url = reverse("telemetry", args=[self.session_id])
        publication = reverse("album_publication", args=[self.session_id])

        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk, PIXELCAM_TEXTBELT_KEY="mock-key",
                           PIXELCAM_OWNER_REVIEW_PHONE="+12025550124", PIXELCAM_EMAIL_ENABLED=True,
                           PIXELCAM_RESEND_API_KEY="mock-key", PIXELCAM_EMAIL_FROM="pixelcam@example.invalid"):
            self.assertEqual(self.post_json(registration_path, {**registration, "test_walk": 1}).status_code, 400)
            for result in (201, 200):
                response = self.post_json(registration_path, registration)
                self.assertEqual(response.status_code, result)
                self.assertIs(response.json()["test_walk"], True)
            self.assertEqual(self.register().json()["error"], "session_conflict")
            self.assertEqual(self.upload().status_code, 201)
            self.assertEqual(self.upload().status_code, 200)
            response = self.client.put(f"/api/v1/sessions/{self.session_id}/telemetry/", telemetry,
                                       secure=True, content_type="text/csv", headers={
                                           "Authorization": f"Bearer {self.owner_token}", "X-Content-SHA256": digest,
                                       })
            self.assertEqual(response.status_code, 201)
            self.assertEqual(self.post_json(self.complete_path, self.manifest).json()["error"], "test_walk_conflict")
            for _ in range(2):
                self.assertEqual(self.post_json(self.complete_path, manifest).status_code, 200)
            album = Album.objects.get(pk=self.session_id)
            self.assertTrue(album.test_walk)
            self.assertFalse(album.published)
            self.assertEqual(album.title, "Test walk")
            self.assertEqual(album.photos.get().file_path.read_bytes(), self.jpeg)
            self.assertEqual(album.telemetry.file_path.read_bytes(), telemetry)

            for user in (viewer, other_staff):
                self.client.force_login(user)
                for url in (album_url, media_url, telemetry_url):
                    self.assertEqual(self.client.get(url).status_code, 404)
            self.client.force_login(owner)
            page = self.client.get(album_url)
            self.assertContains(page, "Private test")
            self.assertNotContains(page, "Publish preview")
            self.assertEqual(self.client.get(reverse("publication_preview", args=[self.session_id])).status_code, 404)
            self.assertEqual(self.client.post(publication, {"action": "publish"}).status_code, 400)
            self.assertContains(self.client.get(reverse("sync_status")), "Private test")
            self.assertFalse(PixelPostDryRun.objects.exists())
            with patch("gallery.outbox.send_text") as text, patch("gallery.outbox.send_email") as email:
                self.assertFalse(process_next_job("https://pixelcam.example.test", include_live_sms=True,
                                                  include_live_email=True))
                text.assert_not_called()
                email.assert_not_called()

    def test_completed_session_queues_one_private_owner_review_text(self):
        users = get_user_model().objects
        owner = users.create_superuser("owner")
        viewer = users.create_user("viewer")
        origin = "https://pixelcam.example.test"
        preview = reverse("pixel_post", args=[self.session_id])
        review_url = origin + reverse("album", args=[self.session_id])

        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk, PUBLIC_BASE_URL=origin):
            self.assertEqual(self.register().status_code, 201)
            self.assertEqual(self.upload().status_code, 201)
            self.assertFalse(PixelPostDryRun.objects.exists())
            for _ in range(2):
                self.assertEqual(self.post_json(self.complete_path, self.manifest).status_code, 200)

            job = PixelPostDryRun.objects.get()
            self.assertEqual(job.channel, PixelPostDryRun.Channel.REVIEW_SMS)
            self.assertEqual(job.viewer, owner)
            self.assertTrue(process_next_job(origin))
            job.refresh_from_db()
            self.assertEqual(job.status, PixelPostDryRun.Status.COMPLETE)
            self.assertGreater(job.payload_bytes, len(review_url))

            self.client.force_login(viewer)
            self.assertEqual(self.client.get(preview).status_code, 403)
            self.client.force_login(owner)
            self.assertContains(self.client.get(preview), review_url)

    def test_synthetic_capture_keeps_simulated_values_separate(self):
        self.assertEqual(self.register().status_code, 201)
        metadata = {
            **self.metadata,
            "trigger_source": "synthetic_hr",
            "simulated_heart_rate_bpm": 105,
            "simulated_baseline_bpm": 75,
            "simulation_at_ms": 34000,
        }
        self.assertEqual(self.upload(metadata={**metadata, "heart_rate_bpm": 105}).status_code, 400)
        self.assertEqual(self.upload(metadata=metadata).status_code, 201)
        self.assertEqual(self.post_json(self.complete_path, self.manifest).status_code, 200)
        self.assertEqual(self.upload(metadata=metadata).status_code, 200)
        photo = Photo.objects.get()
        self.assertEqual(photo.album.title, "Simulated heart-rate test")
        self.assertFalse(photo.album.published)
        self.assertIsNone(photo.device_metadata["heart_rate_bpm"])
        self.assertEqual(photo.device_metadata["simulated_heart_rate_bpm"], 105)

    def test_telemetry_upload_is_validated_and_gated_with_the_album(self):
        self.assertEqual(self.register().status_code, 201)
        self.assertEqual(self.upload().status_code, 201)
        raw = (",".join(COLUMNS) + "\n"
               "10,simulated,sample,,75,yes,,0,1,0\n"
               "20,simulated,gap,,,no,,1000,0,0\n"
               "35,simulated,sample,,109,yes,,2000,1,1\n").encode()
        digest = sha256(raw).hexdigest()
        manifest = {**self.manifest, "telemetry_expected": True,
                    "heart_rate_telemetry": {"row_count": 3, "sha256": digest}}
        path = f"/api/v1/sessions/{self.session_id}/telemetry/"

        def put(content, *, token=None):
            return self.client.put(path, content, content_type="text/csv", secure=True, headers={
                "Authorization": f"Bearer {token or self.owner_token}",
                "X-Content-SHA256": sha256(content).hexdigest(),
            })

        self.assertEqual(self.post_json(self.complete_path, manifest).json()["error"], "telemetry_missing")
        self.assertEqual(put(raw, token=self.other_token).status_code, 404)
        self.assertEqual(put(raw.replace(b"sample,,75", b"sample,75,75")).json()["error"], "invalid_telemetry")
        self.assertEqual(put(raw).status_code, 201)
        self.assertEqual(put(raw).status_code, 200)
        self.assertEqual(put(raw.replace(b",109,", b",110,")).status_code, 409)
        self.assertEqual(self.post_json(self.complete_path, self.manifest).status_code, 409)
        self.assertEqual(self.post_json(self.complete_path, manifest).status_code, 200)
        self.assertEqual(self.post_json(self.complete_path, manifest).status_code, 200)
        self.assertEqual(put(raw).status_code, 200)
        self.assertEqual(SessionTelemetry.objects.get().file_path.read_bytes(), raw)

        download = reverse("telemetry", args=[self.session_id])
        self.assertRedirects(self.client.get(download), f"/accounts/login/?next={download}")
        self.client.force_login(get_user_model().objects.create_user("family"))
        self.assertEqual(self.client.get(download).status_code, 404)
        self.client.force_login(get_user_model().objects.create_user("owner", is_staff=True))
        self.assertContains(self.client.get(reverse("album", args=[self.session_id])), "Simulated heart rate")
        with closing(self.client.get(download)) as response:
            self.assertEqual(response.status_code, 200)
            self.assertIn("no-store", response["Cache-Control"])
            self.assertEqual(b"".join(response.streaming_content), raw)
