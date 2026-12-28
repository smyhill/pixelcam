from contextlib import closing
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TestCase
from django.urls import reverse
from PIL import Image

from .models import Album, Photo, SessionTelemetry


class GalleryImportTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        parent = Path(temporary.name)
        self.private = parent / "private"
        settings = self.settings(PRIVATE_PHOTOS=self.private, PRIVATE_TELEMETRY=self.private)
        settings.enable()
        self.addCleanup(settings.disable)
        self.session_id = uuid4()
        self.photo_id = uuid4()
        self.source = parent / str(self.session_id)
        photos = self.source / "photos"
        photos.mkdir(parents=True)
        self.image = photos / f"{self.photo_id}.jpg"
        Image.new("RGB", (40, 30), "green").save(self.image, "JPEG")
        self.manifest = {
            "schema_version": 1, "status": "complete", "session_id": str(self.session_id),
            "duration_ms": 250, "expected_photo_count": 1, "telemetry_expected": False,
            "expected_photo_ids": [str(self.photo_id)],
        }
        self.write_manifest()
        (photos / f"{self.photo_id}.json").write_text(json.dumps({
            "photo_id": str(self.photo_id), "session_id": str(self.session_id),
            "event_id": str(uuid4()), "offset_ms": 10, "burst_index": 0,
            "trigger_source": "manual", "width": 40, "height": 30,
            "bytes": self.image.stat().st_size,
        }))

    def write_manifest(self):
        (self.source / "manifest.json").write_text(json.dumps(self.manifest))

    def import_fixture(self, **options):
        output = StringIO()
        call_command("import_session", str(self.source), stdout=output, **options)
        return output.getvalue()

    def test_import_and_retry_preserve_one_draft_and_original_bytes(self):
        self.assertIn("Imported", self.import_fixture(title="Bench test"))
        self.assertIn("Already imported", self.import_fixture())
        self.assertEqual(Album.objects.count(), 1)
        photo = Photo.objects.get()
        self.assertFalse(photo.album.published)
        self.assertEqual(photo.album.title, "Bench test")
        self.assertEqual(photo.file_path.read_bytes(), self.image.read_bytes())

    def test_owner_can_rename_an_album_and_retry_keeps_the_title(self):
        self.import_fixture(title="Bench test")
        album = reverse("album", args=[self.session_id])
        users = get_user_model().objects
        self.client.force_login(users.create_user("owner", is_staff=True))
        self.assertContains(self.client.get(album), "Rename album")
        self.assertContains(self.client.post(album, {"title": "  "}), "This field is required.")
        self.assertEqual(Album.objects.get().title, "Bench test")
        self.assertRedirects(self.client.post(album, {"title": "  Saturday evening walk  "}), album)
        self.assertContains(self.client.get(album), "<h1>Saturday evening walk</h1>", html=True)
        self.assertContains(self.client.get(reverse("albums")), "<h2>Saturday evening walk</h2>", html=True)
        self.assertIn("Already imported", self.import_fixture(title="Bench test"))
        self.assertEqual(Album.objects.get().title, "Saturday evening walk")

        Album.objects.filter(pk=self.session_id).update(published=True)
        self.client.force_login(users.create_user("family"))
        self.assertNotContains(self.client.get(album), "Rename album")
        self.assertEqual(self.client.post(album, {"title": "Changed"}).status_code, 403)
        self.assertEqual(Album.objects.get().title, "Saturday evening walk")

    def test_interrupted_and_corrupt_sessions_are_rejected(self):
        self.manifest["status"] = "interrupted"
        self.write_manifest()
        with self.assertRaises(CommandError):
            self.import_fixture()
        self.manifest["status"] = "complete"
        self.write_manifest()
        self.image.write_bytes(b"broken")
        with self.assertRaises(CommandError):
            self.import_fixture()
        self.assertFalse(Album.objects.exists())
        self.assertEqual(list(self.private.iterdir()), [])

    def test_draft_and_original_require_authorized_access(self):
        self.import_fixture()
        album = reverse("album", args=[self.session_id])
        original = reverse("photo", args=[self.photo_id])
        download = reverse("download", args=[self.photo_id])
        for url in (album, original, download):
            self.assertRedirects(self.client.get(url), f"/accounts/login/?next={url}")

        users = get_user_model().objects
        member = users.create_user("family")
        owner = users.create_user("owner", is_staff=True)
        self.client.force_login(member)
        for url in (album, original, download):
            self.assertEqual(self.client.get(url).status_code, 404)

        self.client.force_login(owner)
        self.assertContains(self.client.get(album), original)
        with closing(self.client.get(download)) as response:
            self.assertEqual(response.status_code, 200)
            self.assertIn("no-store", response["Cache-Control"])
            self.assertTrue(response["Content-Disposition"].startswith("attachment;"))
            self.assertEqual(b"".join(response.streaming_content), self.image.read_bytes())

        Album.objects.filter(pk=self.session_id).update(published=True)
        self.client.force_login(member)
        self.assertContains(self.client.get(album), original)

    def test_owner_can_review_photos_and_change_the_album_cover(self):
        self.import_fixture()
        first = Photo.objects.get()
        second = Photo.objects.create(
            id=uuid4(), album=first.album, event_id=first.event_id, offset_ms=100, burst_index=1,
            width=40, height=30, byte_count=first.byte_count, sha256=first.sha256,
        )
        other_album = Album.objects.create(id=uuid4(), duration_ms=250)
        album_url = reverse("album", args=[self.session_id])
        index_url = reverse("albums")
        review = reverse("photo_review", args=[self.session_id, second.pk])
        first_file = reverse("photo", args=[first.pk])
        second_file = reverse("photo", args=[second.pk])
        owner = get_user_model().objects.create_user("owner", is_staff=True)
        self.client.force_login(owner)

        self.assertContains(self.client.get(index_url), first_file)
        self.assertNotContains(self.client.get(index_url), second_file)
        self.assertEqual(self.client.get(review).status_code, 405)
        target = f"{album_url}#photo-{second.pk}"
        for _ in range(2):
            self.assertRedirects(self.client.post(review, {"action": "favorite"}), target)
        second.refresh_from_db()
        self.assertTrue(second.is_favorite)
        self.assertContains(self.client.get(album_url), 'aria-pressed="true"', count=1)
        self.assertRedirects(self.client.post(review, {"action": "cover"}), target)
        self.assertContains(self.client.get(index_url), second_file)
        self.assertNotContains(self.client.get(index_url), first_file)
        self.assertContains(self.client.get(album_url), "Cover photo", count=1)

        wrong_album = reverse("photo_review", args=[other_album.pk, second.pk])
        self.assertEqual(self.client.post(wrong_album, {"action": "cover"}).status_code, 404)
        other_album.refresh_from_db()
        self.assertIsNone(other_album.cover_photo_id)
        self.assertRedirects(self.client.post(review, {"action": "unfavorite"}), target)
        second.refresh_from_db()
        self.assertFalse(second.is_favorite)
        second.delete()
        self.assertContains(self.client.get(index_url), first_file)

    def test_publish_and_return_to_draft_control_viewer_access(self):
        self.import_fixture()
        photo = Photo.objects.get()
        telemetry = SessionTelemetry(album=photo.album, row_count=1, last_offset_ms=100, sha256="0" * 64)
        telemetry.file_path.write_bytes(b"simulated\n")
        telemetry.save()

        users = get_user_model().objects
        owner = users.create_user("owner", is_staff=True)
        member = users.create_user("family")
        album = reverse("album", args=[photo.album_id])
        original = reverse("photo", args=[photo.pk])
        telemetry = reverse("telemetry", args=[photo.album_id])
        publish = reverse("album_publication", args=[photo.album_id])
        review = reverse("photo_review", args=[photo.album_id, photo.pk])
        viewer = Client()
        viewer.force_login(member)
        for url in (album, original, telemetry):
            self.assertEqual(viewer.get(url).status_code, 404)
        self.assertEqual(viewer.post(publish, {"action": "publish"}).status_code, 403)

        self.client.force_login(owner)
        self.assertContains(self.client.get(album), "Publish album")
        self.assertEqual(self.client.get(publish).status_code, 405)
        self.assertEqual(self.client.post(publish, {"action": "other"}).status_code, 400)
        staging = Album.objects.create(id=uuid4(), duration_ms=0, ready=False)
        staging_url = reverse("album_publication", args=[staging.pk])
        self.assertEqual(self.client.post(staging_url, {"action": "publish"}).status_code, 404)
        protected = Client(enforce_csrf_checks=True)
        protected.force_login(owner)
        for url in (publish, review):
            self.assertEqual(protected.post(url, {"action": "publish"}).status_code, 403)
        self.assertRedirects(self.client.post(publish, {"action": "publish"}), album)
        self.assertContains(self.client.get(album), "Return to draft")
        self.assertNotContains(viewer.get(album), "Return to draft")
        self.assertNotContains(viewer.get(album), "Set as cover")
        self.assertEqual(viewer.post(review, {"action": "favorite"}).status_code, 403)
        self.assertEqual(viewer.post(publish, {"action": "unpublish"}).status_code, 403)
        anonymous = Client()
        for url in (album, original, telemetry):
            self.assertRedirects(anonymous.get(url), f"/accounts/login/?next={url}")
        for url in (original, telemetry):
            with closing(viewer.get(url)) as response:
                self.assertEqual(response.status_code, 200)
                self.assertIn("no-store", response["Cache-Control"])

        self.assertRedirects(self.client.post(publish, {"action": "unpublish"}), album)
        for url in (album, original, telemetry):
            self.assertEqual(viewer.get(url).status_code, 404)
