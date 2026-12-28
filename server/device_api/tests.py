from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from gallery.models import Album, Photo, PixelPostDryRun, SessionTelemetry
from gallery.outbox import process_next_dry_run
from gallery.telemetry import COLUMNS

from .models import Device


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

    def post_json(self, path, data, token=None, secure=True):
        return self.client.post(
            path, data, content_type="application/json", secure=secure,
            headers={"Authorization": f"Bearer {token or self.owner_token}"},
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
            self.assertTrue(process_next_dry_run(origin))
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
