from datetime import timedelta
from hashlib import sha256
from io import StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from .models import Album, DeliveryPreferences, Photo, PixelPostDryRun
from .outbox import (
    MAX_ATTEMPTS, RETRY_DELAYS, _claim_job, _finish_job, process_next_job, queue_owner_review,
    update_delivery_preferences,
)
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
        self.assertContains(queued, "Live sending is paused")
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
