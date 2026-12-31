from contextlib import closing
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from .album_download import build_album_zip
from .models import Album, Photo, SessionTelemetry


class AlbumDownloadTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        users = get_user_model().objects
        self.owner = users.create_superuser("owner")
        self.viewer = users.create_user("viewer")
        settings = self.settings(PIXELCAM_OWNER_USER_ID=self.owner.pk, PRIVATE_PHOTOS=root / "photos",
                                 PRIVATE_TELEMETRY=root / "telemetry")
        settings.enable()
        self.addCleanup(settings.disable)
        self.album = Album.objects.create(id=uuid4(), title="Saturday park walk", duration_ms=2000,
                                          published=True, share_telemetry_csv=True)
        self.album.photo_directory.mkdir(parents=True)
        self.visible = self.make_photo("green", offset=0)
        self.favorite = self.make_photo("blue", offset=700, is_favorite=True)
        self.hidden = self.make_photo("red", offset=1400, is_favorite=True, is_hidden=True)
        telemetry = SessionTelemetry.objects.create(album=self.album, row_count=1,
                                                    last_offset_ms=0, sha256="0" * 64)
        telemetry.file_path.parent.mkdir()
        telemetry.file_path.write_bytes(b"offset_ms,heart_rate_bpm\n0,80\n")
        self.url = reverse("album_download", args=[self.album.pk])
        self.favorites_url = self.url + "?photos=favorites"
        self.album_url = reverse("album", args=[self.album.pk])

    def make_photo(self, color, *, offset, **flags):
        jpeg = BytesIO()
        Image.new("RGB", (40, 30), color).save(jpeg, "JPEG")
        raw = jpeg.getvalue()
        photo = Photo.objects.create(id=uuid4(), album=self.album, event_id=uuid4(), offset_ms=offset,
                                     burst_index=0, width=40, height=30, byte_count=len(raw),
                                     sha256=sha256(raw).hexdigest(), **flags)
        photo.file_path.write_bytes(raw)
        return photo

    def assert_zip(self, url, filename, photos):
        with closing(self.client.get(url)) as response:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["Content-Type"], "application/zip")
            self.assertEqual(response.headers["Content-Disposition"], f'attachment; filename="{filename}"')
            self.assertIn("no-store", response.headers["Cache-Control"])
            payload = b"".join(response.streaming_content)
        with ZipFile(BytesIO(payload)) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.namelist(), [photo.filename for photo in photos])
            for photo in photos:
                self.assertEqual(archive.read(photo.filename), photo.file_path.read_bytes())

    def test_viewer_can_export_visible_originals_or_favorites_without_telemetry(self):
        self.client.force_login(self.viewer)
        page = self.client.get(self.album_url)
        self.assertContains(page, f'href="{self.url}"')
        self.assertContains(page, f'href="{self.favorites_url}"')
        self.assert_zip(self.url, "saturday-park-walk.zip", [self.visible, self.favorite])
        self.assert_zip(self.favorites_url, "saturday-park-walk-favorites.zip", [self.favorite])

    def test_download_permission_and_hidden_exclusion_also_apply_to_drafts(self):
        self.assertRedirects(self.client.get(self.url), f"/accounts/login/?next={self.url}")
        Album.objects.filter(pk=self.album.pk).update(published=False)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.get(self.favorites_url).status_code, 404)
        self.client.force_login(self.owner)
        self.assert_zip(self.url, "saturday-park-walk.zip", [self.visible, self.favorite])
        self.assert_zip(self.favorites_url, "saturday-park-walk-favorites.zip", [self.favorite])
        Album.objects.filter(pk=self.album.pk).update(ready=False)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_empty_selection_and_missing_original_return_errors(self):
        self.client.force_login(self.owner)
        Photo.objects.filter(pk=self.favorite.pk).update(is_favorite=False)
        self.assertNotContains(self.client.get(self.album_url), f'href="{self.favorites_url}"')
        self.assertEqual(self.client.get(self.favorites_url).status_code, 404)
        self.assertEqual(self.client.get(self.url + "?photos=hidden").status_code, 400)
        self.favorite.file_path.unlink()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("Content-Disposition", response.headers)
        Photo.objects.filter(album=self.album).update(is_hidden=True)
        self.assertNotContains(self.client.get(self.album_url), f'href="{self.url}"')
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_visibility_change_during_export_discards_the_staged_archive(self):
        self.client.force_login(self.viewer)
        archives = []

        def build_and_hide(photos):
            archive = build_album_zip(photos)
            archives.append(archive)
            Photo.objects.filter(pk=self.favorite.pk).update(is_hidden=True)
            return archive

        with patch("gallery.views.build_album_zip", side_effect=build_and_hide):
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 409)
        self.assertNotIn("Content-Disposition", response.headers)
        self.assertTrue(archives[0].closed)

    def test_highlights_are_published_visible_favorites_for_every_role(self):
        url = reverse("highlights")
        archive = reverse("highlights_download")
        for target in [url, archive]:
            self.assertEqual(self.client.get(target).status_code, 302)
        self.album = Album.objects.create(id=uuid4(), title="Another walk", duration_ms=500, published=True)
        self.album.photo_directory.mkdir()
        second = self.make_photo("yellow", offset=0, is_favorite=True)
        for flags in ({"test_walk": True}, {"ready": False, "published": True}, {}):
            self.album = Album.objects.create(id=uuid4(), title="Private walk", duration_ms=500, **flags)
            self.album.photo_directory.mkdir()
            self.make_photo("pink", offset=0, is_favorite=True)
        for user in [self.owner, self.viewer, get_user_model().objects.create_superuser("other")]:
            self.client.force_login(user)
            page = self.client.get(url)
            self.assertContains(page, "2 favorites from 2 walks")
            self.assertContains(page, "Play slideshow")
            self.assertNotContains(page, "Private walk")
            self.assertNotContains(page, str(self.hidden.pk))
            self.assertNotContains(page, str(self.visible.pk))
            self.assertEqual(page.context["photos"], [second, self.favorite])
            self.assert_zip(archive, "pixel-highlights.zip", [second, self.favorite])
        Album.objects.update(published=False)
        self.assertContains(self.client.get(url), "Favorites from published walks will appear here")
        self.assertEqual(self.client.get(archive).status_code, 404)

    def test_highlights_recheck_visibility_before_sending_zip(self):
        self.client.force_login(self.viewer)

        def hide_while_building(photos):
            archive = build_album_zip(photos)
            Photo.objects.filter(pk=self.favorite.pk).update(is_hidden=True)
            return archive

        with patch("gallery.views.build_album_zip", side_effect=hide_while_building):
            self.assertEqual(self.client.get(reverse("highlights_download")).status_code, 409)
