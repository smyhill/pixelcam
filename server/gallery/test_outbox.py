from base64 import b64decode
from contextlib import closing
from datetime import timedelta
from hashlib import sha256
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from .models import Album, DeliveryPreferences, Photo, PixelPostDryRun, SessionTelemetry
from .outbox import (
    MAX_ATTEMPTS, RETRY_DELAYS, _claim_job, _finish_job, process_next_job, queue_owner_review,
    update_delivery_preferences,
)
from .pixel_post import COVER_ID, email_opt_out_token
from .resend import EmailOutcomeUnknown, EmailRejected, send_email
from .telemetry import COLUMNS
from .textbelt import SMSOutcomeUnknown, send_text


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
        update_delivery_preferences(viewer, {"email": email, "phone": phone})
        return viewer

    @override_settings(PIXELCAM_EMAIL_ENABLED=True, PIXELCAM_RESEND_API_KEY="mock-key",
                       PIXELCAM_EMAIL_FROM="pixelcam@example.invalid", PIXELCAM_TEXTBELT_KEY="mock-key")
    def test_publication_preview_matches_new_live_deliveries(self):
        both = self.subscribe("both", email="both@example.invalid", phone="+12025550123")
        previously_notified = self.subscribe("notified", email="notified@example.invalid")
        inactive = self.subscribe("inactive", email="inactive@example.invalid", is_active=False)
        staff = self.subscribe("staff", email="staff@example.invalid", is_staff=True)
        self.subscribe("unverified", email="unverified@example.invalid", phone="+12025550124")
        DeliveryPreferences.objects.filter(user__in=(both, previously_notified, inactive, staff)).update(
            email_verified_at=timezone.now(),
        )
        DeliveryPreferences.objects.filter(user=both).update(phone_verified_at=timezone.now())
        cover = self.album.photos.get()
        self.album.cover_photo = cover
        self.album.save(update_fields=["cover_photo"])
        hidden = Photo.objects.create(
            id=uuid4(), album=self.album, event_id=uuid4(), offset_ms=20, burst_index=0,
            width=40, height=30, byte_count=cover.byte_count, sha256=cover.sha256, is_hidden=True,
        )
        PixelPostDryRun.objects.create(album=self.album, viewer=previously_notified, channel="email",
                                      status=PixelPostDryRun.Status.EMAIL_ACCEPTED, live_email=True)
        cancelled = PixelPostDryRun.objects.create(album=self.album, viewer=both, channel="text",
                                                  status=PixelPostDryRun.Status.CANCELLED)
        url = reverse("publication_preview", args=[self.album.pk])
        album_url = reverse("album", args=[self.album.pk])
        self.assertContains(self.client.get(album_url), f'href="{url}"')
        self.assertRedirects(Client().get(url), f'{reverse("login")}?next={url}')
        viewer = Client()
        viewer.force_login(both)
        self.assertEqual(viewer.get(url).status_code, 403)
        self.assertEqual(viewer.post(self.publication, {"action": "publish_quietly"}).status_code, 403)

        preview = self.client.get(url)
        self.assertContains(preview, reverse("photo_thumbnail", args=[cover.pk]))
        self.assertNotContains(preview, str(hidden.pk))
        self.assertContains(preview, "1 visible · 1 hidden")
        self.assertContains(preview, "Publish and notify")
        self.assertContains(preview, "Publish quietly")
        self.assertNotContains(preview, "both@example.invalid")
        self.assertIn("no-store", preview["Cache-Control"])
        self.assertEqual((preview.context["email_count"], preview.context["text_count"]), (1, 1))
        with self.settings(PIXELCAM_EMAIL_ENABLED=False, PIXELCAM_TEXTBELT_KEY=""):
            paused = self.client.get(url)
            self.assertEqual((paused.context["email_count"], paused.context["text_count"]), (0, 0))
        self.assertEqual(PixelPostDryRun.objects.count(), 2)
        self.album.refresh_from_db()
        self.assertFalse(self.album.published)

        with patch("gallery.outbox.send_email") as send_email, patch("gallery.outbox.send_text") as send_text:
            self.assertRedirects(self.client.post(self.publication, {"action": "publish"}), album_url)
            send_email.assert_not_called()
            send_text.assert_not_called()
        email = PixelPostDryRun.objects.get(viewer=both, channel="email")
        self.assertTrue(email.live_email)
        self.assertEqual(email.photo_id, cover.pk)
        cancelled.refresh_from_db()
        self.assertTrue(cancelled.live_sms)
        self.assertEqual(cancelled.status, PixelPostDryRun.Status.QUEUED)
        pending = PixelPostDryRun.objects.filter(status="queued")
        self.assertEqual(pending.filter(live_email=True).count(), preview.context["email_count"])
        self.assertEqual(pending.filter(live_sms=True).count(), preview.context["text_count"])
        self.assertEqual(self.client.get(url).status_code, 404)

    @override_settings(PIXELCAM_EMAIL_ENABLED=True, PIXELCAM_RESEND_API_KEY="mock-key",
                       PIXELCAM_EMAIL_FROM="pixelcam@example.invalid", PIXELCAM_TEXTBELT_KEY="mock-key",
                       PIXELCAM_OWNER_REVIEW_PHONE="+12025550124")
    def test_publish_quietly_shares_selected_media_and_skips_all_messages(self):
        viewer = self.subscribe("viewer", email="viewer@example.invalid", phone="+12025550123")
        DeliveryPreferences.objects.filter(user=viewer).update(email_verified_at=timezone.now(),
                                                               phone_verified_at=timezone.now())
        queue_owner_review(self.album)
        telemetry_payload = (",".join(COLUMNS) + "\n10,simulated,sample,,75,yes,,0,1,0\n").encode()
        trace = SessionTelemetry(album=self.album, row_count=1, last_offset_ms=10,
                                 sha256=sha256(telemetry_payload).hexdigest())
        album_url = reverse("album", args=[self.album.pk])
        preview_url = reverse("publication_preview", args=[self.album.pk])
        trace_url = reverse("telemetry", args=[self.album.pk])
        photo_url = reverse("photo", args=[self.album.photos.get().pk])
        family = Client()
        family.force_login(viewer)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.users.get(username="owner"))
        form = {"action": "publish_quietly", "share_telemetry_csv": "on"}

        with self.settings(PRIVATE_TELEMETRY=self.album.photo_directory):
            trace.file_path.write_bytes(telemetry_payload)
            trace.save()
            preview = self.client.get(preview_url)
            self.assertContains(preview, "Heart-rate sharing")
            self.assertEqual((preview.context["email_count"], preview.context["text_count"]), (1, 1))
            self.assertEqual(csrf_client.post(self.publication, form).status_code, 403)
            self.assertRedirects(self.client.post(self.publication, form), album_url)
            self.assertRedirects(self.client.post(self.publication, {"action": "publish"}), album_url)
            self.assertNotContains(family.get(album_url), 'id="telemetry-points"')
            self.album.refresh_from_db()
            self.assertFalse(self.album.share_telemetry_chart)
            self.assertTrue(self.album.share_telemetry_csv)
            for path, payload in ((photo_url, self.image.read_bytes()), (trace_url, telemetry_payload)):
                with closing(family.get(path)) as response:
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(b"".join(response.streaming_content), payload)

        job = PixelPostDryRun.objects.get(album=self.album)
        self.assertEqual((job.channel, job.status, job.attempts), ("sms", "cancelled", 0))
        with patch("gallery.outbox.send_email") as send_email, patch("gallery.outbox.send_text") as send_text:
            self.assertFalse(process_next_job("https://pixelcam.example.test", include_live_email=True,
                                              include_live_sms=True))
            send_email.assert_not_called()
            send_text.assert_not_called()

    @override_settings(PIXELCAM_TEXTBELT_KEY="", PIXELCAM_OWNER_REVIEW_PHONE="")
    def test_delivery_history_shows_draft_and_viewer_notifications(self):
        viewer = self.subscribe("viewer", email="viewer@example.invalid", phone="+12025550123")
        draft = Album.objects.create(id=uuid4(), title="Synthetic draft walk", duration_ms=300)
        queue_owner_review(draft)
        self.assertEqual(self.client.post(self.publication, {"action": "publish"}).status_code, 302)
        history = reverse("pixel_post_history")
        self.assertContains(self.client.get(self.preview), f'href="{history}"', count=2)
        queued = self.client.get(history)
        self.assertContains(queued, 'data-status="queued"', count=3)
        self.assertContains(queued, "Email runs in preview.")
        self.assertContains(queued, "Texts run in preview.")
        self.assertContains(queued, "Synthetic draft walk")
        self.assertContains(queued, "Owner review SMS")
        self.assertContains(queued, "Viewer SMS")
        self.assertContains(queued, f'href="{reverse("album", args=[draft.pk])}"')

        with patch("gallery.outbox.send_text") as send:
            call_command("run_pixel_post_worker", once=True, stdout=StringIO())
            previous_walk = Album.objects.create(id=uuid4(), title="Earlier synthetic walk", duration_ms=200,
                                                 published=True)
            uncertain = PixelPostDryRun.objects.create(
                album=previous_walk, viewer=viewer, channel=PixelPostDryRun.Channel.VIEWER_SMS,
                status=PixelPostDryRun.Status.UNCERTAIN, live_sms=True, sms_started_at=timezone.now(), attempts=1,
            )
            complete = self.client.get(history)
            self.assertContains(complete, "Dry run complete", count=3)
            self.assertContains(complete, "Text delivery uncertain")
            self.assertEqual(complete.context["jobs"][0].pk, uncertain.pk)
            self.assertEqual(complete.context["jobs"][-1].album_id, draft.pk)
            self.assertNotContains(complete, "viewer@example.invalid")
            self.assertNotContains(complete, "+12025550123")
            self.assertEqual(self.client.post(history).status_code, 405)
            uncertain.refresh_from_db()
            self.assertEqual(uncertain.status, PixelPostDryRun.Status.UNCERTAIN)
            self.assertEqual(uncertain.attempts, 1)
            send.assert_not_called()
        self.assertEqual(mail.outbox, [])

    @override_settings(PIXELCAM_EMAIL_ENABLED=False, PIXELCAM_RESEND_API_KEY="mock-key",
                       PIXELCAM_EMAIL_FROM="pixelcam@example.invalid")
    def test_verified_viewer_email_stays_preview_when_automatic_email_is_off(self):
        viewer = self.subscribe("viewer", email="viewer@example.invalid")
        verify = reverse("verify_viewer_email", args=[viewer.pk])
        self.client.post(verify, {"email": "viewer@example.invalid"})
        self.assertIsNotNone(DeliveryPreferences.objects.get(user=viewer).email_verified_at)
        self.client.post(self.publication, {"action": "publish"})
        job = PixelPostDryRun.objects.get(viewer=viewer)
        self.assertFalse(job.live_email)

        with self.settings(PIXELCAM_EMAIL_ENABLED=True), patch("gallery.outbox.send_email") as send:
            call_command("run_pixel_post_worker", once=True, stdout=StringIO())
            send.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, PixelPostDryRun.Status.COMPLETE)
        self.assertIsNone(job.email_started_at)

    @override_settings(PIXELCAM_EMAIL_ENABLED=True, PIXELCAM_RESEND_API_KEY="mock-key",
                       PIXELCAM_EMAIL_FROM="pixelcam@example.invalid")
    def test_live_worker_requires_verification_and_sends_one_private_album_email(self):
        viewer = self.subscribe("viewer", email="viewer@example.invalid")
        unverified = self.subscribe("unverified", email="unverified@example.invalid")
        verify = reverse("verify_viewer_email", args=[viewer.pk])
        visitor = Client()
        visitor.force_login(viewer)
        self.assertEqual(visitor.post(verify, {"email": "viewer@example.invalid"}).status_code, 403)
        self.client.post(verify, {"email": "old@example.invalid"})
        self.assertIsNone(DeliveryPreferences.objects.get(user=viewer).email_verified_at)
        self.client.post(verify, {"email": "viewer@example.invalid"})
        self.client.post(self.publication, {"action": "publish"})
        self.assertFalse(PixelPostDryRun.objects.get(viewer=unverified).live_email)

        provider_id = str(uuid4())
        with patch("gallery.outbox.send_email", return_value=provider_id) as send:
            self.client.post(self.run)
            send.assert_not_called()
            call_command("run_pixel_post_worker", once=True, stdout=StringIO())
            call_command("run_pixel_post_worker", once=True, stdout=StringIO())
            send.assert_called_once()
        payload = json.loads(send.call_args.args[1])
        self.assertEqual(payload["from"], "PixelCam <pixelcam@example.invalid>")
        self.assertEqual(payload["to"], ["viewer@example.invalid"])
        self.assertIn(reverse("album", args=[self.album.pk]), payload["text"])
        self.assertEqual(payload["headers"]["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")
        attachment, = payload["attachments"]
        self.assertEqual(attachment["content_id"], COVER_ID)
        with Image.open(BytesIO(b64decode(attachment["content"]))) as cover:
            self.assertEqual(cover.size, (40, 30))
            self.assertEqual(cover.format, "JPEG")
        job = PixelPostDryRun.objects.get(viewer=viewer)
        self.assertEqual(job.status, PixelPostDryRun.Status.EMAIL_ACCEPTED)
        self.assertEqual(job.provider_id, provider_id)
        self.assertIsNotNone(job.email_started_at)

    @override_settings(PIXELCAM_EMAIL_ENABLED=True, PIXELCAM_RESEND_API_KEY="mock-key",
                       PIXELCAM_EMAIL_FROM="pixelcam@example.invalid", PIXELCAM_TEXTBELT_KEY="")
    def test_email_unsubscribe_cancels_pending_job_and_old_link_cannot_revoke_new_opt_in(self):
        viewer = self.subscribe("viewer", email="viewer@example.invalid", phone="+12025550123")
        verify = reverse("verify_viewer_email", args=[viewer.pk])
        self.client.post(verify, {"email": "viewer@example.invalid"})
        preference = DeliveryPreferences.objects.get(user=viewer)
        token = email_opt_out_token(preference)
        one_click = reverse("unsubscribe_pixel_post_one_click", args=[token])
        self.client.post(self.publication, {"action": "publish"})

        anonymous = Client(enforce_csrf_checks=True)
        self.assertEqual(anonymous.get(reverse("unsubscribe_pixel_post", args=[token])).status_code, 200)
        self.assertEqual(anonymous.get(one_click).status_code, 405)
        self.assertEqual(anonymous.post(one_click, {}).status_code, 400)
        preference.refresh_from_db()
        self.assertEqual(preference.email, "viewer@example.invalid")
        self.assertEqual(anonymous.post(one_click, {"List-Unsubscribe": "One-Click"}).status_code, 204)
        preference.refresh_from_db()
        self.assertEqual(preference.email, "")
        self.assertEqual(preference.phone, "+12025550123")
        self.assertIsNone(preference.email_verified_at)
        self.assertEqual(PixelPostDryRun.objects.get(viewer=viewer, channel="email").status, "cancelled")
        self.assertEqual(PixelPostDryRun.objects.get(viewer=viewer, channel="text").status, "queued")
        update_delivery_preferences(viewer, {"email": "new@example.invalid", "phone": preference.phone})
        self.client.post(verify, {"email": "new@example.invalid"})
        self.assertEqual(anonymous.post(one_click, {"List-Unsubscribe": "One-Click"}).status_code, 204)
        preference.refresh_from_db()
        self.assertEqual(preference.email, "new@example.invalid")

    @override_settings(PIXELCAM_EMAIL_ENABLED=True, PIXELCAM_RESEND_API_KEY="mock-key",
                       PIXELCAM_EMAIL_FROM="pixelcam@example.invalid")
    def test_ambiguous_email_is_never_resent(self):
        viewer = self.subscribe("viewer", email="viewer@example.invalid")
        self.client.post(reverse("verify_viewer_email", args=[viewer.pk]), {"email": "viewer@example.invalid"})
        self.client.post(self.publication, {"action": "publish"})

        with patch("gallery.outbox.send_email", side_effect=EmailOutcomeUnknown) as send:
            call_command("run_pixel_post_worker", once=True, stdout=StringIO())
            call_command("run_pixel_post_worker", once=True, stdout=StringIO())
            send.assert_called_once()
        job = PixelPostDryRun.objects.get(viewer=viewer)
        self.assertEqual(job.status, PixelPostDryRun.Status.EMAIL_UNCERTAIN)
        self.assertIsNotNone(job.email_started_at)

    @override_settings(PIXELCAM_EMAIL_ENABLED=True, PIXELCAM_RESEND_API_KEY="mock-key",
                       PIXELCAM_EMAIL_FROM="pixelcam@example.invalid")
    def test_switching_automatic_email_off_stops_an_already_queued_job(self):
        viewer = self.subscribe("viewer", email="viewer@example.invalid")
        self.client.post(reverse("verify_viewer_email", args=[viewer.pk]), {"email": "viewer@example.invalid"})
        self.client.post(self.publication, {"action": "publish"})

        with self.settings(PIXELCAM_EMAIL_ENABLED=False), patch("gallery.outbox.send_email") as send:
            call_command("run_pixel_post_worker", once=True, stdout=StringIO())
            send.assert_not_called()
        job = PixelPostDryRun.objects.get(viewer=viewer)
        self.assertEqual(job.status, PixelPostDryRun.Status.CANCELLED)
        self.assertIsNone(job.email_started_at)

    def test_resend_adapter_validates_acceptance_and_distinguishes_provider_errors(self):
        with patch("gallery.resend.build_opener") as opener:
            request = opener.return_value.open
            provider_id = str(uuid4())
            request.return_value.__enter__.return_value = BytesIO(json.dumps({"id": provider_id}).encode())
            self.assertEqual(send_email("mock-key", b"{}", idempotency_key="synthetic/1"), provider_id)
            sent = request.call_args.args[0]
            self.assertEqual(sent.full_url, "https://api.resend.com/emails")
            self.assertEqual(sent.get_method(), "POST")
            self.assertEqual(sent.get_header("Idempotency-key"), "synthetic/1")
            for status, outcome in ((403, EmailRejected), (503, EmailOutcomeUnknown)):
                with self.subTest(status=status):
                    request.side_effect = HTTPError(sent.full_url, status, "synthetic error", {}, BytesIO())
                    with self.assertRaises(outcome):
                        send_email("mock-key", b"{}", idempotency_key="synthetic/1")

    @override_settings(PIXELCAM_EMAIL_ENABLED=False, PIXELCAM_RESEND_API_KEY="mock-key",
                       PIXELCAM_EMAIL_FROM="pixelcam@example.invalid")
    def test_sender_test_requires_explicit_send_and_uses_synthetic_content(self):
        command = "send_pixel_post_test_email"
        with patch(f"gallery.management.commands.{command}.send_email", return_value=str(uuid4())) as send:
            call_command(command, stdout=StringIO())
            send.assert_not_called()
            call_command(command, "--send", "--to", "test@example.invalid", stdout=StringIO())
            send.assert_called_once()
        payload = json.loads(send.call_args.args[1])
        self.assertEqual(payload["to"], ["test@example.invalid"])
        self.assertEqual(payload["subject"], "PixelCam sender test")
        self.assertEqual(len(payload["attachments"]), 1)
        self.assertFalse(PixelPostDryRun.objects.exists())

    def test_delivery_history_requires_the_bound_owner(self):
        history = reverse("pixel_post_history")
        empty = self.client.get(history)
        self.assertContains(empty, "No Pixel Post notifications yet.")
        self.assertIn("no-store", empty.headers["Cache-Control"])

        visitor = Client()
        self.assertRedirects(visitor.get(history), f'{reverse("login")}?next={history}')
        for account in (self.users.create_user("viewer"), self.users.create_superuser("other-admin")):
            with self.subTest(account=account.username):
                visitor.force_login(account)
                self.assertEqual(visitor.get(history).status_code, 403)
                self.assertNotContains(visitor.get(reverse("albums")), f'href="{history}"')

    def test_publish_queues_each_opted_in_channel_only_once_and_runs_locally(self):
        both = self.subscribe("both", email="both@example.invalid", phone="+12025550123")
        email = self.subscribe("email", email="email@example.invalid")
        sms = self.subscribe("sms", phone="+12025550124")
        self.subscribe("neither")
        self.subscribe("inactive", email="inactive@example.invalid", is_active=False)
        staff = self.subscribe("staff", email="staff@example.invalid", is_staff=True)
        self.users.create_user("no-preferences")
        for _ in range(2):
            self.assertEqual(self.client.post(self.publication, {"action": "publish"}).status_code, 302)

        expected = {(both.pk, "email"), (both.pk, "text"), (email.pk, "email"), (sms.pk, "text")}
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
        self.assertEqual(PixelPostDryRun.objects.get(channel="text").status, "cancelled")

    def test_missing_cover_allows_link_only_text_and_email_dry_runs(self):
        self.subscribe("both", email="both@example.invalid", phone="+12025550123")
        self.client.post(self.publication, {"action": "publish"})
        self.image.unlink()
        self.client.post(self.run)
        self.assertEqual(PixelPostDryRun.objects.get(channel="email").status, "complete")
        self.assertEqual(PixelPostDryRun.objects.get(channel="text").status, "complete")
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
            if job.channel == PixelPostDryRun.Channel.VIEWER_SMS:
                raise RuntimeError("queue failure")
            return save(job, *args, **kwargs)

        with patch.object(PixelPostDryRun, "save", autospec=True, side_effect=fail_second_channel):
            with self.assertRaisesMessage(RuntimeError, "queue failure"):
                self.client.post(self.publication, {"action": "publish"})
        self.album.refresh_from_db()
        self.assertFalse(self.album.published)
        self.assertFalse(PixelPostDryRun.objects.exists())

    def test_worker_command_finishes_jobs_without_replaying_completed_jobs(self):
        self.subscribe("viewer", email="viewer@example.invalid", phone="+12025550123")
        self.client.post(self.publication, {"action": "publish"})
        output = StringIO()
        call_command("run_pixel_post_worker", once=True, stdout=output)
        self.assertIn("Processed 2 outbox entries", output.getvalue())
        self.assertEqual(PixelPostDryRun.objects.filter(status="complete", attempts=1).count(), 2)
        output = StringIO()
        call_command("run_pixel_post_worker", once=True, stdout=output)
        self.assertIn("Processed 0 outbox entries", output.getvalue())
        self.assertEqual(mail.outbox, [])

    def test_worker_backs_off_and_retries_transient_failures(self):
        self.subscribe("viewer", email="viewer@example.invalid")
        self.client.post(self.publication, {"action": "publish"})
        url = "http://127.0.0.1:8000"
        now = timezone.now()
        with patch("gallery.outbox.timezone.now", return_value=now), patch(
            "gallery.outbox._render_job", side_effect=OSError("temporary read failure"),
        ):
            self.assertTrue(process_next_job(url))
            self.assertFalse(process_next_job(url))
        job = PixelPostDryRun.objects.get()
        self.assertEqual(job.status, "queued")
        self.assertEqual(job.attempts, 1)
        self.assertEqual(job.next_attempt_at, now + timedelta(seconds=RETRY_DELAYS[0]))
        with patch("gallery.outbox.timezone.now", return_value=job.next_attempt_at):
            self.assertTrue(process_next_job(url))
        job.refresh_from_db()
        self.assertEqual(job.status, "complete")
        self.assertEqual(job.attempts, 2)

    def test_worker_stops_automatic_retries_after_the_attempt_limit(self):
        self.subscribe("viewer", email="viewer@example.invalid")
        self.client.post(self.publication, {"action": "publish"})
        url = "http://127.0.0.1:8000"
        with patch("gallery.outbox._render_job", side_effect=OSError("persistent read failure")):
            for _ in range(MAX_ATTEMPTS):
                due_at = PixelPostDryRun.objects.get().next_attempt_at
                with patch("gallery.outbox.timezone.now", return_value=due_at):
                    self.assertTrue(process_next_job(url))
            self.assertFalse(process_next_job(url))
        job = PixelPostDryRun.objects.get()
        self.assertEqual(job.status, "failed")
        self.assertEqual(job.attempts, MAX_ATTEMPTS)
        self.assertIsNone(job.claim_token)
        self.assertRedirects(self.client.post(self.run), self.preview)
        job.refresh_from_db()
        self.assertEqual(job.status, "complete")
        self.assertEqual(job.attempts, 1)

    def test_worker_recovers_expired_claim_and_discards_stale_result(self):
        self.subscribe("viewer", email="viewer@example.invalid")
        self.client.post(self.publication, {"action": "publish"})
        queued = PixelPostDryRun.objects.filter(status="queued")
        stale = _claim_job(queued, queued.get().pk)
        self.assertIsNotNone(stale.claim_token)
        url = "http://127.0.0.1:8000"
        self.assertFalse(process_next_job(url))
        with patch("gallery.outbox.timezone.now", return_value=stale.lease_expires_at):
            self.assertTrue(process_next_job(url))
        _finish_job(stale, PixelPostDryRun.Status.FAILED, None, 0)
        job = PixelPostDryRun.objects.get()
        self.assertEqual(job.status, "complete")
        self.assertEqual(job.attempts, 2)
        self.assertGreater(job.payload_bytes, 0)
        self.assertIsNone(job.lease_expires_at)

    def test_opt_out_during_processing_cannot_be_overwritten(self):
        viewer = self.subscribe("viewer", email="viewer@example.invalid")
        self.client.post(self.publication, {"action": "publish"})

        def opt_out_while_rendering(job, base_url):
            update_delivery_preferences(viewer, {"email": "", "phone": ""})
            return PixelPostDryRun.Status.COMPLETE, 123

        with patch("gallery.outbox._render_job", side_effect=opt_out_while_rendering):
            self.assertTrue(process_next_job("http://127.0.0.1:8000"))
        job = PixelPostDryRun.objects.get()
        self.assertEqual(job.status, "cancelled")
        self.assertIsNone(job.payload_bytes)

    def test_live_viewer_text_requires_consent_and_owner_verification(self):
        number = "+12025550123"
        viewer = self.subscribe("verified", phone=number)
        self.subscribe("unverified", phone="+12025550124")
        legacy = self.users.create_user("legacy")
        DeliveryPreferences.objects.create(user=legacy, phone="+12025550125")
        admin_list = reverse("admin:gallery_deliverypreferences_changelist")
        response = self.client.post(admin_list, {
            "action": "verify_phone", "_selected_action": viewer.deliverypreferences.pk,
        })
        self.assertEqual(response.status_code, 302)
        self.assertIsNotNone(DeliveryPreferences.objects.get(user=viewer).phone_verified_at)

        origin = "https://pixelcam.example.test"
        with self.settings(PIXELCAM_TEXTBELT_KEY="mock-configured-key"), patch(
            "gallery.outbox.send_text", return_value="1234",
        ) as send:
            self.client.post(self.publication, {"action": "publish"})
            self.assertFalse(PixelPostDryRun.objects.filter(viewer=legacy).exists())
            self.assertEqual(PixelPostDryRun.objects.filter(live_sms=True).get().viewer, viewer)
            self.client.post(self.run)
            send.assert_not_called()
            self.assertTrue(process_next_job(origin, include_live_sms=True))
            self.assertFalse(process_next_job(origin, include_live_sms=True))
        message = send.call_args.args[2]
        self.assertEqual(send.call_args.args[:2], ("mock-configured-key", number))
        self.assertIn(origin + reverse("album", args=[self.album.pk]), message)
        self.assertIn("Reply STOP", message)
        self.assertLessEqual(len(message), 160)
        accepted = PixelPostDryRun.objects.get(viewer=viewer)
        self.assertEqual((accepted.status, accepted.provider_id), ("accepted", "1234"))

        update_delivery_preferences(viewer, {"email": "", "phone": "+12025550126"})
        changed = DeliveryPreferences.objects.get(user=viewer)
        self.assertIsNone(changed.phone_verified_at)
        self.assertIsNotNone(changed.phone_consented_at)

    def test_ambiguous_owner_alert_is_never_replayed(self):
        number = "+12025550123"
        origin = "https://pixelcam.example.test"
        with self.settings(PIXELCAM_TEXTBELT_KEY="mock-configured-key", PIXELCAM_OWNER_REVIEW_PHONE=number), patch(
            "gallery.outbox.send_text", side_effect=SMSOutcomeUnknown,
        ) as send:
            queue_owner_review(self.album)
            queue_owner_review(self.album)
            self.assertTrue(process_next_job(origin, include_live_sms=True))
            self.assertFalse(process_next_job(origin, include_live_sms=True))
        job = PixelPostDryRun.objects.get()
        self.assertEqual(job.status, "uncertain")
        send.assert_called_once()
        self.assertEqual(send.call_args.args[:2], ("mock-configured-key", number))
        self.assertIn(origin + reverse("album", args=[self.album.pk]), send.call_args.args[2])

    def test_expired_live_claim_is_uncertain_without_another_provider_request(self):
        with self.settings(PIXELCAM_TEXTBELT_KEY="mock-configured-key", PIXELCAM_OWNER_REVIEW_PHONE="+12025550123"):
            queue_owner_review(self.album)
            queued = PixelPostDryRun.objects.filter(status="queued")
            interrupted = _claim_job(queued, queued.get().pk)
            with patch("gallery.outbox.timezone.now", return_value=interrupted.lease_expires_at), patch(
                "gallery.outbox.send_text",
            ) as send:
                self.assertTrue(process_next_job("https://pixelcam.example.test", include_live_sms=True))
                send.assert_not_called()
        self.assertEqual(PixelPostDryRun.objects.get().status, "uncertain")

    def test_textbelt_request_uses_https_and_does_not_put_destinations_in_the_url(self):
        with patch("gallery.textbelt.build_opener") as opener:
            open_request = opener.return_value.open
            open_request.return_value.__enter__.return_value.read.return_value = b'{"success":true,"textId":1234}'
            self.assertEqual(send_text("private-key", "+12025550123", "PixelCam test"), "1234")
        request, = open_request.call_args.args
        self.assertEqual(request.full_url, "https://textbelt.com/text")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(parse_qs(request.data.decode()), {
            "key": ["private-key"], "phone": ["+12025550123"],
            "message": ["PixelCam test"], "sender": ["PixelCam"],
        })

    def test_textbelt_preflight_uses_test_mode_and_only_prints_the_balance(self):
        output = StringIO()
        with self.settings(PUBLIC_BASE_URL="https://pixelcam.example.test"), patch.dict(os.environ, {
            "PIXELCAM_TEXTBELT_KEY": "private-key", "PIXELCAM_OWNER_REVIEW_PHONE": "+12025550123",
        }), patch("gallery.textbelt.build_opener") as opener:
            open_request = opener.return_value.open
            response = open_request.return_value.__enter__.return_value
            response.read.return_value = b'{"success":true,"quotaRemaining":50}'
            call_command("check_pixel_post_sms", stdout=output)
        request, = open_request.call_args.args
        form = parse_qs(request.data.decode())
        self.assertEqual(form["key"], ["private-key_test"])
        self.assertEqual(form["phone"], ["+12025550123"])
        self.assertIn("https://pixelcam.example.test/albums/00000000-0000-0000-0000-000000000000/", form["message"][0])
        self.assertEqual(output.getvalue().strip(), "Textbelt test passed. Credits remaining: 50. No SMS sent.")
