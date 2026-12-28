from contextlib import closing
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from .models import Album, Photo


class GalleryImportTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        parent = Path(temporary.name)
        self.private = parent / "private"
        settings = self.settings(PRIVATE_PHOTOS=self.private)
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
