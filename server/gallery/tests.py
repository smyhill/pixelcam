from contextlib import closing
from datetime import datetime, timedelta, timezone as utc
from email import policy
from email.parser import BytesParser
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFilter

from device_api.models import Device, Transfer

from .models import Album, DeliveryPreferences, Photo, PixelPostDryRun, SessionTelemetry
from .telemetry import COLUMNS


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

    def test_card_import_preserves_private_test_mode(self):
        owner = get_user_model().objects.create_superuser("owner")
        self.manifest["test_walk"] = True
        self.write_manifest()
        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk, PIXELCAM_TEXTBELT_KEY="mock-key",
                           PIXELCAM_OWNER_REVIEW_PHONE="+12025550124"):
            self.assertIn("Imported", self.import_fixture())
            self.assertIn("Already imported", self.import_fixture())
            self.assertFalse(PixelPostDryRun.objects.exists())
        album = Album.objects.get()
        self.assertTrue(album.test_walk)
        self.assertEqual(album.title, "Test walk")
        self.manifest.pop("test_walk")
        self.write_manifest()
        with self.assertRaisesMessage(CommandError, "already has different metadata"):
            self.import_fixture()

    def test_card_import_recovers_capture_time_from_saved_clock_resolution(self):
        started = datetime(2026, 11, 21, 22, 15, tzinfo=utc.utc)
        (self.source / "capture-time.json").write_text(json.dumps({
            "started_at_unix_ms": int(started.timestamp() * 1000),
        }))
        self.import_fixture()
        self.assertIn("Already imported", self.import_fixture())
        self.assertEqual(Photo.objects.get().captured_at, started + timedelta(milliseconds=10))
        self.assertEqual(Album.objects.get().title, "Saturday evening walk")

    def test_capture_month_filter_uses_journal_time_and_viewer_access(self):
        self.import_fixture(title="Late November walk")
        photo = Photo.objects.get()
        Photo.objects.filter(pk=photo.pk).update(device_metadata={"captured_at": "2026-12-01T01:15:00Z"})
        Album.objects.filter(pk=photo.album_id).update(published=True)
        Album.objects.create(id=uuid4(), title="Undated walk", duration_ms=300, published=True)
        Album.objects.create(id=uuid4(), title="Private walk draft", duration_ms=300)
        self.client.force_login(get_user_model().objects.create_user("viewer"))
        home = reverse("albums")
        november = self.client.get(home, {"month": "2026-11"})
        self.assertContains(november, "Late November walk")
        self.assertContains(november, "Nov 30, 2026")
        self.assertNotContains(november, "Undated walk")
        undated = self.client.get(home, {"month": "unknown"})
        self.assertContains(undated, "Undated walk")
        self.assertContains(undated, "Imported")
        self.assertNotContains(undated, "Late November walk")
        self.assertNotContains(undated, "Private walk draft")

    def test_smart_picks_are_private_advice_and_refresh_when_hidden(self):
        self.import_fixture()
        album = Album.objects.get()
        original = Photo.objects.get()
        original.is_hidden = True
        original.save()
        sharp = Image.new("L", (96, 64), 64)
        draw = ImageDraw.Draw(sharp)
        for x in range(4, 96, 8):
            draw.rectangle((x, 0, x + 3, 63), fill=192)
        frames = [sharp, sharp.point(lambda i: i + 2), sharp.filter(ImageFilter.GaussianBlur(5)),
                  Image.new("L", sharp.size, 5), Image.new("L", sharp.size, 250), None]
        for i, image in enumerate(frames, 1):
            photo = Photo.objects.create(id=uuid4(), album=album, event_id=original.event_id, offset_ms=i,
                                         burst_index=i, width=96, height=64, byte_count=1, sha256="0" * 64)
            if image:
                image.save(photo.file_path, "JPEG")
        owner = get_user_model().objects.create_superuser("owner")
        url = reverse("album", args=[album.pk])
        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk):
            self.client.force_login(owner)
            page = self.client.get(url)
            self.assertContains(page, "Burst pick", count=1)
            for hint in ("Too dark", "Too bright", "Similar frame", "Soft or low detail", "Couldn’t read photo"):
                self.assertContains(page, hint)
            self.assertFalse(album.photos.filter(is_favorite=True).exists())
            self.assertEqual(album.photos.filter(is_hidden=True).count(), 1)
            picked = next(photo for photo in page.context["photos"] if getattr(photo, "burst_pick", False))
            self.assertIn(picked.burst_index, [1, 2])
            response = self.client.post(reverse("photo_review", args=[album.pk, picked.pk]),
                                        {"view": "viewer", "action": "hide"}, HTTP_ACCEPT="application/json")
            self.assertEqual(response.json()["photos"].count("Burst pick"), 1)
            self.client.force_login(get_user_model().objects.create_superuser("staff"))
            self.assertNotContains(self.client.get(url), "Burst pick")
            album.published = True
            album.save()
            self.client.force_login(owner)
            self.assertNotContains(self.client.get(url), "Burst pick")

    def test_cover_suggestion_ranks_visible_frames_without_changing_the_cover(self):
        self.import_fixture(title="Cover review fixture")
        album = Album.objects.get(pk=self.session_id)
        original_cover = Photo.objects.get(album=album)
        album.cover_photo = original_cover
        album.save(update_fields=["cover_photo"])

        def detail_image(dark, light):
            image = Image.new("L", (96, 64), dark)
            draw = ImageDraw.Draw(image)
            for x in range(4, 96, 8):
                draw.rectangle((x, 0, x + 3, 63), fill=light)
            return image

        sharp = detail_image(64, 192)
        frames = [
            (sharp, True), (sharp.filter(ImageFilter.GaussianBlur(4)), False),
            (detail_image(247, 255), False), (sharp, False),
        ]
        for index, (image, hidden) in enumerate(frames):
            photo = Photo.objects.create(
                id=uuid4(), album=album, event_id=uuid4(), offset_ms=20 + index, burst_index=0,
                width=96, height=64, byte_count=1, sha256="0" * 64, is_hidden=hidden,
            )
            image.save(photo.file_path, "JPEG")
        sharp_visible = photo
        owner = get_user_model().objects.create_superuser("owner")
        viewer = get_user_model().objects.create_user("viewer")
        album_url = reverse("album", args=[album.pk])
        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk):
            self.client.force_login(owner)
            page = self.client.get(album_url, {"cover": "suggest"})
            self.assertEqual(page.context["cover_suggestion"], sharp_visible)
            self.assertContains(page, "Use as cover")
            album.refresh_from_db()
            self.assertEqual(album.cover_photo, original_cover)

            action = reverse("photo_review", args=[album.pk, sharp_visible.pk])
            self.assertRedirects(self.client.post(action, {"action": "cover", "view": "viewer"}),
                                 f"{album_url}#photo-{sharp_visible.pk}")
            album.refresh_from_db()
            self.assertEqual(album.cover_photo, sharp_visible)
            album.published = True
            album.save(update_fields=["published"])
            self.client.force_login(viewer)
            shared = self.client.get(album_url, {"cover": "suggest"})
            self.assertNotContains(shared, "Suggested cover")
            self.assertIsNone(shared.context["cover_suggestion"])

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

    def test_import_queues_one_review_and_publishing_cancels_it(self):
        owner = get_user_model().objects.create_superuser("owner")
        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk):
            self.import_fixture()
            self.import_fixture()
            job = PixelPostDryRun.objects.get()
            self.assertEqual(job.channel, PixelPostDryRun.Channel.REVIEW_SMS)
            self.assertEqual(job.status, PixelPostDryRun.Status.QUEUED)

            self.client.force_login(owner)
            url = reverse("album_publication", args=[self.session_id])
            self.assertEqual(self.client.post(url, {"action": "publish"}).status_code, 302)
            job.refresh_from_db()
            self.assertEqual(job.status, PixelPostDryRun.Status.CANCELLED)

    def test_ready_to_review_lists_only_ready_drafts_for_the_owner(self):
        self.import_fixture(title="Older walk draft")
        older = Album.objects.get(pk=self.session_id)
        recent = Album.objects.create(id=uuid4(), title="Newest walk draft", duration_ms=1000)
        empty = Album.objects.create(id=uuid4(), title="Photo-free draft", duration_ms=1000)
        Album.objects.create(id=uuid4(), title="Still syncing", duration_ms=1000, ready=False)
        published = Album.objects.create(id=uuid4(), title="Published walk", duration_ms=1000, published=True)
        now = timezone.now()
        Album.objects.filter(pk=recent.pk).update(imported_at=now)
        Album.objects.filter(pk=older.pk).update(imported_at=now - timedelta(minutes=1))
        Album.objects.filter(pk=empty.pk).update(imported_at=now - timedelta(minutes=2))
        Photo.objects.bulk_create([
            Photo(id=uuid4(), album=recent, event_id=uuid4(), offset_ms=100, burst_index=0,
                  width=40, height=30, byte_count=25, sha256="0" * 64, is_hidden=is_hidden)
            for is_hidden in (False, True, True)
        ])
        cover = recent.photos.get(is_hidden=False)
        users = get_user_model().objects
        owner = users.create_superuser("owner")
        home = reverse("albums")
        album = reverse("album", args=[recent.pk])
        review = album + "?review=1"

        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk):
            self.assertRedirects(self.client.get(home), f"/accounts/login/?next={home}")
            for user in (users.create_user("viewer"), users.create_superuser("other-admin")):
                with self.subTest(user=user.username):
                    self.client.force_login(user)
                    page = self.client.get(home)
                    self.assertNotContains(page, "Ready to Review")
                    self.assertNotContains(page, review)
                    self.assertEqual(self.client.get(review).status_code, 403)

            self.client.force_login(owner)
            page = self.client.get(home)
            self.assertContains(page, "Ready to Review")
            self.assertNotContains(page, "Private test walks")
            self.assertQuerySetEqual(page.context["drafts"], [recent, older, empty])
            self.assertQuerySetEqual(page.context["albums"], [published])
            self.assertContains(page, "1 visible · 2 hidden")
            self.assertContains(page, f'class="review-queue-details" href="{album}"')
            self.assertContains(page, f'href="{album}?photo={cover.pk}"')
            self.assertContains(page, f'href="{reverse("album", args=[empty.pk])}"')
            self.assertNotContains(page, "Still syncing")
            self.assertContains(self.client.get(review), "data-open-on-load")
            self.assertNotContains(self.client.get(album), "data-open-on-load")
            self.assertContains(self.client.get(f"{album}?photo={cover.pk}"), f'data-open-photo="photo-{cover.pk}"')

            publish = reverse("album_publication", args=[recent.pk])
            self.assertRedirects(self.client.post(publish, {"action": "publish"}), album)
            self.assertNotContains(self.client.get(home), review)
            self.assertNotContains(self.client.get(review), "data-open-on-load")

    def test_private_test_walks_have_a_separate_owner_only_list(self):
        users = get_user_model().objects
        owner = users.create_superuser("owner")
        home = reverse("albums")
        self.import_fixture(title="Camera bench")
        walk = Album.objects.get(pk=self.session_id)
        walk.test_walk = True
        walk.save(update_fields=["test_walk"])
        cover = walk.photos.get()
        newer = Album.objects.create(id=uuid4(), title="Strap check", duration_ms=500, test_walk=True)
        Album.objects.filter(pk=walk.pk).update(imported_at=timezone.now() - timedelta(minutes=1))
        Album.objects.create(id=uuid4(), title="Pending test", duration_ms=500, test_walk=True, ready=False)

        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk):
            for user in (users.create_user("viewer"), users.create_superuser("other-admin")):
                self.client.force_login(user)
                page = self.client.get(home)
                self.assertNotContains(page, "Private test walks")
                self.assertNotContains(page, walk.title)
                self.assertNotContains(page, str(cover.pk))

            self.client.force_login(owner)
            page = self.client.get(home)
            self.assertContains(page, "No drafts to review.")
            self.assertContains(page, "Private test walks (2)")
            self.assertNotContains(page, "Pending test")
            self.assertEqual(page.context["test_walks"], [newer, walk])
            self.assertContains(page, f'href="{reverse("album", args=[walk.pk])}?photo={cover.pk}"')

            draft = Album.objects.create(id=uuid4(), title="Park walk", duration_ms=500)
            page = self.client.get(home)
            self.assertEqual(page.context["drafts"], [draft])
            self.assertEqual(page.context["test_walks"], [newer, walk])
            self.assertContains(page, f"<h3>{walk.title}</h3>", count=1)

    def test_album_dates_use_recorded_times_or_a_labeled_import_date(self):
        self.import_fixture()
        photo = Photo.objects.get()
        self.client.force_login(get_user_model().objects.create_user("reviewer", is_staff=True))
        album_url = reverse("album", args=[photo.album_id])
        albums_url = reverse("albums")
        imported_at = datetime(2026, 12, 27, 20, tzinfo=utc.utc)
        Album.objects.filter(pk=photo.album_id).update(imported_at=imported_at)
        for url in (album_url, albums_url):
            page = self.client.get(url)
            self.assertContains(page, 'Imported <time datetime="2026-12-27T20:00:00+00:00">Dec 27, 2026</time>')
            self.assertNotContains(page, "Capture date unavailable")

        photo.device_metadata = {"captured_at": "2026-11-20T17:45:00+00:00"}
        photo.save(update_fields=["device_metadata"])
        self.assertContains(self.client.get(album_url), 'Captured <time datetime="2026-11-20T17:45:00+00:00">Nov 20, 2026</time>')

        device = Device.objects.create(name="Fixture camera", token_digest="0" * 64)
        Transfer.objects.create(album=photo.album, device=device, firmware_version="test",
                                started_at=datetime(2026, 11, 19, 18, tzinfo=utc.utc))
        for url in (album_url, albums_url):
            self.assertContains(self.client.get(url), 'Captured <time datetime="2026-11-19T18:00:00+00:00">Nov 19, 2026</time>')

        Transfer.objects.all().delete()
        photo.device_metadata = {"captured_at": "2026-11-20T17:45:00"}
        photo.save(update_fields=["device_metadata"])
        self.assertContains(self.client.get(album_url), 'Imported <time datetime="2026-12-27T20:00:00+00:00">Dec 27, 2026</time>')

    def test_published_album_sharing_uses_the_canonical_link_and_still_requires_sign_in(self):
        self.import_fixture()
        first = Photo.objects.get()
        hidden = Photo.objects.create(id=uuid4(), album=first.album, event_id=first.event_id, offset_ms=50,
                                      burst_index=1, width=40, height=30, byte_count=10, sha256="0" * 64, is_hidden=True)
        users = get_user_model().objects
        viewer = users.create_user("viewer")
        owner = users.create_superuser("owner")
        album_url = reverse("album", args=[self.session_id])
        photo_url = f"{album_url}?photo={first.pk}"
        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk, INVITE_BASE_URL="https://pixelcam.test"):
            self.assertRedirects(self.client.get(album_url), f"/accounts/login/?next={album_url}")
            self.client.force_login(owner)
            self.assertNotContains(self.client.get(album_url), "Share album")
            self.client.force_login(viewer)
            self.assertEqual(self.client.get(photo_url).status_code, 404)
            Album.objects.filter(pk=self.session_id).update(published=True)
            page = self.client.get(album_url)
            self.assertContains(page, "Share album")
            self.assertContains(page, f'value="https://pixelcam.test{album_url}"')
            self.assertContains(page, f'href="{reverse("invite_viewer")}"')
            self.assertNotContains(page, "data-open-photo")
            self.assertContains(self.client.get(photo_url), f'data-open-photo="photo-{first.pk}"')
            self.assertNotContains(self.client.get(f"{album_url}?photo={hidden.pk}"), "data-open-photo")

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

    def test_favorites_filter_preserves_album_access_and_review_navigation(self):
        self.import_fixture()
        favorite = Photo.objects.get()
        favorite.is_favorite = True
        favorite.save(update_fields=["is_favorite"])
        other = Photo.objects.create(
            id=uuid4(), album=favorite.album, event_id=favorite.event_id, offset_ms=100, burst_index=1,
            width=40, height=30, byte_count=favorite.byte_count, sha256=favorite.sha256,
        )
        users = get_user_model().objects
        viewer = Client()
        viewer.force_login(users.create_user("family"))
        album_url = reverse("album", args=[self.session_id])
        favorites_url = f"{album_url}?photos=favorites"
        review = reverse("photo_review", args=[self.session_id, favorite.pk])
        self.assertEqual(viewer.get(favorites_url).status_code, 404)
        Album.objects.filter(pk=self.session_id).update(published=True)
        page = viewer.get(favorites_url)
        self.assertContains(page, f'id="photo-{favorite.pk}"')
        self.assertNotContains(page, f'id="photo-{other.pk}"')
        self.assertContains(page, 'aria-current="true">Favorites')
        self.assertContains(viewer.get(album_url), f'id="photo-{other.pk}"')
        self.assertEqual(viewer.post(review, {"action": "unfavorite", "photos": "favorites"}).status_code, 403)

        self.client.force_login(users.create_superuser("owner"))
        self.assertRedirects(self.client.post(review, {"action": "cover", "photos": "favorites"}),
                             f"{favorites_url}#photo-{favorite.pk}")
        self.assertRedirects(self.client.post(review, {"action": "unfavorite", "photos": "favorites"}),
                             f"{favorites_url}#album-photos")
        self.assertContains(self.client.get(favorites_url), "This album has no favorites yet.")

    def test_hidden_photo_stays_private_across_gallery_assets_and_publication(self):
        self.import_fixture()
        hidden = Photo.objects.get()
        hidden.is_favorite = True
        hidden.save(update_fields=["is_favorite"])
        visible = Photo.objects.create(
            id=uuid4(), album=hidden.album, event_id=hidden.event_id, offset_ms=100, burst_index=1,
            width=40, height=30, byte_count=hidden.byte_count, sha256=hidden.sha256,
        )
        Image.new("RGB", (40, 30), "red").save(visible.file_path, "JPEG")
        Album.objects.filter(pk=self.session_id).update(cover_photo=hidden)

        users = get_user_model().objects
        owner = users.create_superuser("owner")
        viewer = users.create_user("family")
        DeliveryPreferences.objects.create(user=viewer, email="family@example.invalid")
        staff = Client()
        staff.force_login(users.create_superuser("other-admin"))
        member = Client()
        member.force_login(viewer)
        self.client.force_login(owner)

        album_url = reverse("album", args=[self.session_id])
        publish = reverse("album_publication", args=[self.session_id])
        review = reverse("photo_review", args=[self.session_id, hidden.pk])
        original = reverse("photo", args=[hidden.pk])
        download = reverse("download", args=[hidden.pk])
        target = f"{album_url}#photo-{hidden.pk}"
        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk):
            self.assertContains(self.client.get(album_url), "data-viewer-visibility")
            self.assertNotContains(staff.get(album_url), "data-viewer-visibility")
            self.assertNotContains(staff.get(album_url), 'value="hide"')
            self.assertEqual(member.post(review, {"action": "hide"}).status_code, 403)
            self.assertEqual(staff.post(review, {"action": "hide"}).status_code, 403)
            self.assertRedirects(self.client.post(review, {"action": "hide"}), target)
            self.assertRedirects(self.client.post(review, {"action": "hide"}), target)
            self.assertIsNone(Album.objects.get(pk=self.session_id).cover_photo_id)
            self.assertEqual(self.client.post(review, {"action": "cover"}).status_code, 400)
            self.assertContains(self.client.get(album_url), "Hidden from viewers")
            self.assertContains(self.client.get(album_url), "Restore photo")
            with closing(self.client.get(download)) as response:
                self.assertEqual(b"".join(response.streaming_content), self.image.read_bytes())
            self.assertEqual(staff.get(original).status_code, 404)
            self.assertEqual(staff.post(review, {"action": "show"}).status_code, 404)
            self.assertEqual(member.post(review, {"action": "show"}).status_code, 403)
            self.assertNotContains(staff.get(album_url), "Restore photo")
            self.assertRedirects(self.client.post(publish, {"action": "publish"}), album_url)

            self.assertNotContains(member.get(album_url), str(hidden.pk))
            self.assertNotContains(member.get(album_url), "data-viewer-visibility")
            self.assertNotContains(member.get(f"{album_url}?photos=favorites"), str(hidden.pk))
            self.assertNotContains(member.get(reverse("albums")), str(hidden.pk))
            self.assertContains(member.get(album_url), '<span id="album-photo-count">1 photo</span>', html=True)
            self.assertEqual(member.get(original).status_code, 404)
            self.assertEqual(member.get(download).status_code, 404)
            self.assertEqual(PixelPostDryRun.objects.get(channel="email").photo_id, visible.pk)
            cover = reverse("pixel_post_cover", args=[self.session_id])
            with Image.open(BytesIO(self.client.get(cover).content)) as cover_image:
                self.assertGreater(cover_image.getpixel((0, 0))[0], 200)

            self.assertEqual(self.client.post(review, {"action": "show"}).status_code, 400)
            self.assertRedirects(self.client.post(publish, {"action": "unpublish"}), album_url)
            self.assertRedirects(self.client.post(review, {"action": "show"}), target)
            hidden.refresh_from_db()
            self.assertFalse(hidden.is_hidden)
            self.assertTrue(hidden.is_favorite)
            self.assertRedirects(self.client.post(publish, {"action": "publish"}), album_url)
            self.assertContains(member.get(f"{album_url}?photos=favorites"), str(hidden.pk))

    def test_viewer_review_returns_the_updated_gallery_with_existing_permissions(self):
        self.import_fixture()
        users = get_user_model().objects
        owner = users.create_superuser("owner")
        review = reverse("photo_review", args=[self.session_id, self.photo_id])
        album_url = reverse("album", args=[self.session_id])
        self.client.force_login(owner)

        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk):
            owner_page = self.client.get(album_url)
            self.assertContains(owner_page, "data-viewer-favorite")
            self.assertContains(owner_page, "data-viewer-visibility")
            protected = Client(enforce_csrf_checks=True)
            protected.force_login(owner)
            protected.get(album_url)
            headers = {"Accept": "application/json"}
            self.assertEqual(protected.post(review, {"action": "favorite"}, headers=headers).status_code, 403)
            headers["X-CSRFToken"] = protected.cookies["csrftoken"].value
            favorited = protected.post(review, {"action": "favorite"}, headers=headers).json()
            self.assertIn('value="unfavorite"', favorited["photos"])
            hidden = protected.post(review, {"action": "hide"}, headers=headers).json()
            self.assertIn('value="show"', hidden["photos"])
            self.assertIn("0 photos · 1 hidden", hidden["count"])
            removed = protected.post(review, {"action": "unfavorite", "photos": "favorites"}, headers=headers).json()
            self.assertIn("This album has no favorites yet.", removed["photos"])
            self.assertNotIn(str(self.photo_id), removed["photos"])

            Album.objects.filter(pk=self.session_id).update(published=True)
            self.assertNotContains(self.client.get(album_url), "data-viewer-favorite")
            self.assertEqual(protected.post(review, {"action": "show"}, headers=headers).status_code, 400)
            viewer = Client()
            viewer.force_login(users.create_user("viewer"))
            self.assertEqual(viewer.post(review, {"action": "favorite"}, headers=headers).status_code, 403)

    def test_photo_library_and_thumbnails_follow_album_permissions(self):
        self.import_fixture(title="Published walk")
        original = Photo.objects.get()
        Album.objects.filter(pk=original.album_id).update(published=True, share_telemetry_chart=True)
        original.device_metadata = {
            "captured_at": "2026-12-12T16:30:00+00:00", "trigger_source": "hr",
            "heart_rate_bpm": 108, "baseline_bpm": 80, "device_secret": "do-not-render",
        }
        original.save(update_fields=["device_metadata"])
        Image.new("RGB", (640, 480), "green").save(original.file_path, "JPEG")

        def photo_for(album, *, hidden=False, metadata=None):
            return Photo.objects.create(id=uuid4(), album=album, event_id=uuid4(), offset_ms=100,
                                        burst_index=0, width=40, height=30, byte_count=100,
                                        sha256="0" * 64, is_hidden=hidden, device_metadata=metadata)

        second = photo_for(Album.objects.create(id=uuid4(), title="Another walk", duration_ms=200,
                                                published=True, share_telemetry_chart=True),
                           metadata={"trigger_source": "synthetic_hr", "simulated_heart_rate_bpm": 112,
                                     "simulated_baseline_bpm": 78, "captured_at": None})
        hidden = photo_for(original.album, hidden=True)
        private = photo_for(Album.objects.create(id=uuid4(), title="Private draft", duration_ms=200))
        unfinished = photo_for(Album.objects.create(id=uuid4(), title="Incomplete", duration_ms=200, ready=False))
        users = get_user_model().objects
        owner = users.create_superuser("owner")
        viewer = users.create_user("viewer")
        library = reverse("photo_library")
        thumbnail = reverse("photo_thumbnail", args=[original.pk])
        self.assertRedirects(self.client.get(library), f"/accounts/login/?next={library}")
        self.assertRedirects(self.client.get(thumbnail), f"/accounts/login/?next={thumbnail}")

        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk):
            self.client.force_login(viewer)
            page = self.client.get(library)
            self.assertContains(page, str(original.pk))
            self.assertContains(page, str(second.pk))
            self.assertContains(page, "108 BPM")
            self.assertContains(page, "Simulated heart rate")
            self.assertContains(page, "112 BPM")
            self.assertContains(page, '<dt>Captured</dt>')
            self.assertContains(page, '<dt>Imported</dt>')
            self.assertNotContains(page, "do-not-render")
            self.assertEqual(page.content.count(b'photo-open'), 2)
            for photo in (hidden, private, unfinished):
                self.assertNotContains(page, str(photo.pk))
                path = reverse("photo_thumbnail", args=[photo.pk])
                self.assertEqual(self.client.get(path).status_code, 404)
            image = self.client.get(thumbnail)
            self.assertEqual(image["Content-Type"], "image/jpeg")
            self.assertIn("no-store", image["Cache-Control"])
            with Image.open(BytesIO(image.content)) as opened:
                self.assertEqual(opened.size, (384, 288))

            self.client.force_login(owner)
            owner_page = self.client.get(library)
            self.assertContains(owner_page, str(private.pk))
            self.assertContains(owner_page, str(hidden.pk))
            self.assertNotContains(owner_page, str(unfinished.pk))

    def test_photo_library_review_updates_only_the_selected_draft_photo(self):
        self.import_fixture(title="First draft")
        first = Photo.objects.get()
        other_draft = Album.objects.create(id=uuid4(), title="Second draft", duration_ms=100)
        published = Album.objects.create(id=uuid4(), title="Published walk", duration_ms=100, published=True)
        others = [Photo.objects.create(id=uuid4(), album=album, event_id=uuid4(), offset_ms=75,
                                       burst_index=0, width=40, height=30, byte_count=10, sha256="0" * 64)
                  for album in (other_draft, published)]
        users = get_user_model().objects
        owner = users.create_superuser("owner")
        staff = users.create_user("staff", is_staff=True)
        other_admin = users.create_superuser("other-admin")
        viewer = users.create_user("viewer")
        library = reverse("photo_library")
        review = reverse("photo_review", args=[other_draft.pk, others[0].pk])
        published_review = reverse("photo_review", args=[published.pk, others[1].pk])
        headers = {"Accept": "application/json"}

        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk):
            for user in (viewer, staff, other_admin):
                with self.subTest(user=user.username):
                    self.client.force_login(user)
                    page = self.client.get(library)
                    self.assertNotContains(page, "data-viewer-favorite")
                    self.assertNotContains(page, "data-viewer-visibility")
                    for action in ("favorite", "hide", "show", "cover"):
                        response = self.client.post(review, {"view": "library", "action": action}, headers=headers)
                        self.assertEqual(response.status_code, 403)

            owner_client = Client(enforce_csrf_checks=True)
            owner_client.force_login(owner)
            page = owner_client.get(library)
            self.assertContains(page, "data-viewer-favorite")
            self.assertContains(page, "data-viewer-visibility")
            self.assertContains(page, review)
            self.assertNotContains(page, published_review)
            favorite_data = {"view": "library", "action": "favorite"}
            self.assertEqual(owner_client.post(review, favorite_data, headers=headers).status_code, 403)
            headers["X-CSRFToken"] = owner_client.cookies["csrftoken"].value
            self.assertEqual(owner_client.post(published_review, favorite_data, headers=headers).status_code, 400)
            favorite = owner_client.post(review, favorite_data, headers=headers).json()
            self.assertIn('data-favorite value="unfavorite"', favorite["tile"])
            self.assertNotIn(str(first.pk), favorite["tile"])
            self.assertNotIn(str(others[1].pk), favorite["tile"])
            cover = owner_client.post(review, {"view": "library", "action": "cover"}, headers=headers).json()
            self.assertEqual(cover["cover_url"], reverse("photo", args=[others[0].pk]))
            self.assertIn("data-cover-photo", cover["tile"])
            hidden = owner_client.post(review, {"view": "library", "action": "hide"}, headers=headers).json()
            self.assertIn('data-visibility value="show"', hidden["tile"])
            self.assertIn('library-visibility">Hidden', hidden["tile"])
            self.assertIsNone(hidden["cover_url"])
            self.assertContains(owner_client.get(reverse("album", args=[other_draft.pk])), "Hidden from viewers")
            restored = owner_client.post(review, {"view": "library", "action": "show"}, headers=headers).json()
            self.assertIn('data-visibility value="hide"', restored["tile"])
            self.assertIn('data-favorite value="unfavorite"', restored["tile"])
            first.refresh_from_db()
            self.assertFalse(first.is_favorite)
            self.assertFalse(first.is_hidden)

    def test_bursts_stay_grouped_and_the_owner_can_choose_a_visible_cover_in_the_viewer(self):
        self.import_fixture()
        first = Photo.objects.get()

        def frame(event, offset, index=0, **flags):
            return Photo.objects.create(id=uuid4(), album=first.album, event_id=event, offset_ms=offset,
                                        burst_index=index, width=40, height=30, byte_count=100,
                                        sha256="0" * 64, **flags)

        single = frame(uuid4(), 20)
        second = frame(first.event_id, 30, 1, is_favorite=True)
        another = frame(uuid4(), 50)
        hidden = frame(another.event_id, 60, 1, is_hidden=True)
        last = frame(another.event_id, 70, 2)
        users = get_user_model().objects
        owner = users.create_superuser("owner")
        reviewer = users.create_superuser("non-owner")
        viewer = users.create_user("viewer")
        album = reverse("album", args=[self.session_id])
        review = reverse("photo_review", args=[self.session_id, last.pk])
        cover = {"view": "viewer", "action": "cover"}
        headers = {"Accept": "application/json"}

        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk):
            self.client.force_login(reviewer)
            self.assertNotContains(self.client.get(album), "data-viewer-cover")
            self.assertEqual(self.client.post(review, cover).status_code, 403)

            self.client.force_login(owner)
            page = self.client.get(album)
            groups = page.context["photo_groups"]
            self.assertEqual([(group["burst"], group["photos"]) for group in groups],
                             [(1, [first, second]), (None, [single]), (2, [another, hidden, last])])
            self.assertContains(page, "data-viewer-cover")
            favorites = self.client.get(f"{album}?photos=favorites")
            self.assertEqual(favorites.context["photo_groups"], [{"burst": 1, "photos": [second]}])
            hidden_review = reverse("photo_review", args=[self.session_id, hidden.pk])
            self.assertEqual(self.client.post(hidden_review, cover, headers=headers).status_code, 400)
            result = self.client.post(review, cover, headers=headers).json()
            self.assertIn("data-cover-photo", result["photos"])
            self.assertIn('data-photo-burst="2"', result["photos"])
            first.album.refresh_from_db()
            self.assertEqual(first.album.cover_photo_id, last.pk)

            publish = reverse("album_publication", args=[self.session_id])
            self.assertRedirects(self.client.post(publish, {"action": "publish"}), album)
            self.assertEqual(self.client.post(review, cover).status_code, 400)
            self.client.force_login(viewer)
            shared = self.client.get(album)
            self.assertNotContains(shared, "data-viewer-cover")
            self.assertNotContains(shared, str(hidden.pk))
            self.assertEqual(shared.context["photo_groups"][-1]["photos"], [another, last])
            self.assertContains(self.client.get(reverse("albums")), reverse("photo", args=[last.pk]))

    def test_photo_library_pages_newest_album_first(self):
        older = Album.objects.create(id=uuid4(), title="Older walk", duration_ms=100, published=True)
        newer = Album.objects.create(id=uuid4(), title="Newer walk", duration_ms=100, published=True)
        Photo.objects.bulk_create([
            Photo(id=uuid4(), album=older if offset == 0 else newer, event_id=uuid4(), offset_ms=offset,
                  burst_index=0, width=2, height=2, byte_count=10, sha256="0" * 64)
            for offset in range(74)
        ])
        viewer = get_user_model().objects.create_user("viewer")
        self.client.force_login(viewer)
        library = reverse("photo_library")
        first = self.client.get(library)
        self.assertContains(first, "Older photos")
        self.assertNotContains(first, "Older walk")
        self.assertEqual(first.context["photos"][0].offset_ms, 73)
        self.assertEqual(len(first.context["photos"]), 72)
        second = self.client.get(library, {"page": "2"})
        self.assertContains(second, "Older walk")
        self.assertContains(second, "Newer photos")
        self.assertEqual(len(second.context["photos"]), 2)

    def test_publish_and_return_to_draft_control_viewer_access(self):
        self.import_fixture()
        photo = Photo.objects.get()
        telemetry = SessionTelemetry(album=photo.album, row_count=1, last_offset_ms=100, sha256="0" * 64)
        telemetry.file_path.write_bytes(b"simulated\n")
        telemetry.save()

        users = get_user_model().objects
        owner = users.create_superuser("owner")
        owner_setting = self.settings(PIXELCAM_OWNER_USER_ID=owner.pk)
        owner_setting.enable()
        self.addCleanup(owner_setting.disable)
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
        self.assertContains(self.client.get(album), "Publish preview")
        self.assertEqual(self.client.get(publish).status_code, 405)
        self.assertEqual(self.client.post(publish, {"action": "other"}).status_code, 400)
        staging = Album.objects.create(id=uuid4(), duration_ms=0, ready=False)
        staging_url = reverse("album_publication", args=[staging.pk])
        self.assertEqual(self.client.post(staging_url, {"action": "publish"}).status_code, 404)
        protected = Client(enforce_csrf_checks=True)
        protected.force_login(owner)
        for url in (publish, review):
            self.assertEqual(protected.post(url, {"action": "publish"}).status_code, 403)
        self.assertRedirects(self.client.post(publish, {"action": "publish", "share_telemetry_csv": "on"}), album)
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

    def test_simulated_burst_links_and_chart_and_csv_sharing_are_independent(self):
        self.import_fixture()
        manual = Photo.objects.get()
        Album.objects.filter(pk=manual.album_id).update(duration_ms=1200)
        first_event = uuid4()
        first_frames = [Photo.objects.create(
            id=uuid4(), album=manual.album, event_id=first_event, offset_ms=300 + index * 40,
            burst_index=index, width=40, height=30, byte_count=10, sha256="0" * 64, is_hidden=(index == 0),
            device_metadata={"trigger_source": "synthetic_hr", "simulation_at_ms": 34000,
                             "simulated_heart_rate_bpm": 112, "simulated_baseline_bpm": 76},
        ) for index in range(2)]
        hidden_burst = Photo.objects.create(
            id=uuid4(), album=manual.album, event_id=uuid4(), offset_ms=720, burst_index=0,
            width=40, height=30, byte_count=10, sha256="0" * 64, is_hidden=True,
            device_metadata={"trigger_source": "synthetic_hr", "simulation_at_ms": 59000},
        )
        raw = (",".join(COLUMNS) + "\n"
               "20,simulated,sample,,76,yes,,1000,1,0\n"
               "200,simulated,gap,,,no,,31000,0,0\n"
               "290,simulated,sample,,112,yes,,34000,1,1\n"
               "700,simulated,sample,,114,yes,,59000,1,1\n"
               "900,simulated,sample,,118,yes,,81000,1,1\n").encode()
        trace = SessionTelemetry.objects.create(album=manual.album, row_count=5, last_offset_ms=900, sha256="0" * 64)
        trace.file_path.write_bytes(raw)

        users = get_user_model().objects
        owner = users.create_superuser("owner")
        viewer, staff = Client(), Client()
        viewer.force_login(users.create_user("viewer"))
        staff.force_login(users.create_superuser("other-admin"))
        self.client.force_login(owner)
        album_url = reverse("album", args=[self.session_id])
        publish_url = reverse("album_publication", args=[self.session_id])
        csv_url = reverse("telemetry", args=[self.session_id])
        photos_url = reverse("photo_library")

        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk):
            draft = self.client.get(album_url)
            self.assertContains(draft, f'href="#photo-{first_frames[0].pk}"')
            self.assertContains(draft, f'href="#photo-{hidden_burst.pk}"')
            self.assertContains(draft, "View burst photos at 34 s")
            self.assertContains(draft, "Gaps indicate missing or unusable readings.")
            self.assertContains(draft, "No photos available", count=1)
            self.assertContains(self.client.get(f"{album_url}?photos=favorites"),
                                f'href="{album_url}#photo-{first_frames[0].pk}"')
            preview = self.client.get(reverse("publication_preview", args=[self.session_id]))
            self.assertContains(preview, 'name="share_telemetry_chart"')
            self.assertContains(preview, 'name="share_telemetry_csv"')
            self.assertNotContains(preview, 'name="share_telemetry_chart" checked')
            self.assertNotContains(preview, 'name="share_telemetry_csv" checked')
            self.assertEqual(staff.post(publish_url, {"action": "publish", "share_telemetry_csv": "on"}).status_code, 403)

            for chart, download in [(False, False), (True, False), (False, True), (True, True)]:
                with self.subTest(chart=chart, download=download):
                    form = {"action": "publish"}
                    if chart:
                        form["share_telemetry_chart"] = "on"
                    if download:
                        form["share_telemetry_csv"] = "on"
                    self.assertRedirects(self.client.post(publish_url, form), album_url)
                    shared = viewer.get(album_url)
                    if chart:
                        self.assertContains(shared, 'id="telemetry-points"')
                        self.assertContains(shared, f'href="#photo-{first_frames[1].pk}"')
                        self.assertContains(shared, "No photos available", count=2)
                        self.assertContains(viewer.get(photos_url), "112 BPM")
                    else:
                        self.assertNotContains(shared, 'id="telemetry-points"')
                        self.assertNotContains(shared, "112 BPM")
                        self.assertNotContains(viewer.get(photos_url), "112 BPM")
                    self.assertNotContains(shared, str(first_frames[0].pk))
                    self.assertNotContains(shared, str(hidden_burst.pk))
                    self.assertNotContains(shared, "Heart-rate sharing")
                    if download:
                        self.assertContains(shared, f'href="{csv_url}"')
                        with closing(viewer.get(csv_url)) as response:
                            self.assertEqual(response.status_code, 200)
                            self.assertEqual(b"".join(response.streaming_content), raw)
                    else:
                        self.assertNotContains(shared, f'href="{csv_url}"')
                        self.assertEqual(viewer.get(csv_url).status_code, 404)
                        self.assertEqual(viewer.head(csv_url).status_code, 404)
                    owner_page = self.client.get(album_url)
                    self.assertContains(owner_page, 'id="telemetry-points"')
                    self.assertContains(owner_page, f'href="{csv_url}"')
                    self.assertRedirects(self.client.post(publish_url, {"action": "unpublish"}), album_url)
                    self.assertEqual(viewer.get(csv_url).status_code, 404)

    def test_only_configured_owner_can_publish_or_use_django_admin(self):
        self.import_fixture()
        users = get_user_model().objects
        owner = users.create_superuser("owner")
        other_staff = users.create_user("staff", is_staff=True)
        other_superuser = users.create_superuser("another-admin")
        album_url = reverse("album", args=[self.session_id])
        publish = reverse("album_publication", args=[self.session_id])
        admin_change = reverse("admin:gallery_album_change", args=[self.session_id])

        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk):
            for user in (other_staff, other_superuser):
                with self.subTest(username=user.username):
                    self.client.force_login(user)
                    self.assertNotContains(self.client.get(album_url), "Publish preview")
                    self.assertEqual(self.client.get(reverse("publication_preview", args=[self.session_id])).status_code,
                                     403)
                    self.assertEqual(self.client.post(publish, {"action": "publish"}).status_code, 403)
                    self.assertEqual(self.client.post(publish, {"action": "unpublish"}).status_code, 403)
                    response = self.client.post(admin_change, {"published": "on"})
                    self.assertRedirects(response, f"/admin/login/?next={admin_change}",
                                         fetch_redirect_response=False)
            self.client.force_login(owner)
            self.assertContains(self.client.get(album_url), "Publish preview")
            self.assertEqual(self.client.get(admin_change).status_code, 200)

        with self.settings(PIXELCAM_OWNER_USER_ID=None):
            self.assertEqual(self.client.post(publish, {"action": "publish"}).status_code, 403)
        self.assertFalse(Album.objects.get(pk=self.session_id).published)

    def test_pixel_post_previews_use_the_selected_cover_and_private_album_link(self):
        self.import_fixture(title="Evening & <park>")
        first = Photo.objects.get()
        cover = Photo.objects.create(
            id=uuid4(), album=first.album, event_id=first.event_id, offset_ms=100, burst_index=1,
            width=1300, height=650, byte_count=first.byte_count, sha256=first.sha256,
        )
        exif = Image.Exif()
        exif[0x010E] = "Original image description"
        Image.new("RGB", (1300, 650), "red").save(cover.file_path, "JPEG", exif=exif)
        Album.objects.filter(pk=self.session_id).update(cover_photo=cover)
        owner = get_user_model().objects.create_user("owner", is_staff=True)
        self.client.force_login(owner)
        album_url = reverse("album", args=[self.session_id])
        preview = reverse("pixel_post", args=[self.session_id])
        image_url = reverse("pixel_post_cover", args=[self.session_id])
        email_url = reverse("pixel_post_email", args=[self.session_id])
        self.assertContains(self.client.get(album_url), "Preview Pixel Post")
        page = self.client.get(preview)
        self.assertContains(page, "Email is in preview.")
        self.assertContains(page, "Texts are in preview.")
        self.assertContains(page, "after you publish the draft")
        self.assertContains(page, "Evening &amp; &lt;park&gt;")
        self.assertContains(page, '<p class="mail-subject">Pixel went for a walk!</p>', html=True)
        self.assertContains(page, "PixelCam: Pixel went for a walk!")
        self.assertContains(page, "Reply STOP to opt out.")
        self.assertContains(page, "Come see what Pixel saw along the way.")
        self.assertContains(page, f'src="{image_url}"', count=1)
        self.assertContains(page, f'href="http://testserver{album_url}"', count=2)
        self.assertContains(page, "Download email preview")

        asset = self.client.get(image_url)
        self.assertEqual(asset["Content-Type"], "image/jpeg")
        with Image.open(BytesIO(asset.content)) as image:
            image.load()
            self.assertEqual(image.size, (1200, 600))
            self.assertEqual(image.getpixel((0, 0)), (254, 0, 0))
            self.assertFalse(image.getexif())

        response = self.client.get(email_url)
        self.assertEqual(response["Content-Type"], "message/rfc822")
        self.assertTrue(response["Content-Disposition"].startswith("attachment;"))
        message = BytesParser(policy=policy.default).parsebytes(response.content)
        self.assertEqual(str(message["Subject"]), "Pixel went for a walk!")
        self.assertIsNone(message["To"])
        plain_text = message.get_body(("plain",)).get_content()
        self.assertIn("Come see what Pixel saw along the way.", plain_text)
        self.assertIn(f"http://testserver{album_url}", plain_text)
        inline, = message.get_payload()[1].iter_attachments()
        self.assertEqual(inline.get_content_type(), "image/jpeg")
        self.assertEqual(inline.get_content_disposition(), "inline")
        self.assertEqual(inline.get_content(), asset.content)
        content_id = inline["Content-ID"].strip("<>")
        html = message.get_body(("html",)).get_content()
        self.assertIn("Come see what Pixel saw along the way.", html)
        self.assertIn(f"cid:{content_id}", html)
        self.assertEqual(mail.outbox, [])

    def test_pixel_post_access_and_unavailable_cover(self):
        self.import_fixture()
        Album.objects.filter(pk=self.session_id).update(published=True)
        photo = Photo.objects.get()
        photo.file_path.write_bytes(b"invalid JPEG")
        preview, cover, email = (reverse(name, args=[self.session_id]) for name in (
            "pixel_post", "pixel_post_cover", "pixel_post_email",
        ))
        for url in (preview, cover, email):
            self.assertRedirects(self.client.get(url), f"/accounts/login/?next={url}")
        users = get_user_model().objects
        self.client.force_login(users.create_user("viewer"))
        for url in (preview, cover, email):
            self.assertEqual(self.client.get(url).status_code, 403)
        self.assertNotContains(self.client.get(reverse("album", args=[self.session_id])),
                               "Preview Pixel Post")

        self.client.force_login(users.create_user("owner", is_staff=True))
        self.assertContains(self.client.get(preview), "PixelCam: Pixel went for a walk!")
        self.assertEqual(self.client.get(cover).status_code, 404)
        response = self.client.get(email)
        message = BytesParser(policy=policy.default).parsebytes(response.content)
        self.assertNotIn("cid:", message.get_body(("html",)).get_content())
        self.assertEqual(self.client.post(preview).status_code, 405)
        self.assertEqual(mail.outbox, [])
