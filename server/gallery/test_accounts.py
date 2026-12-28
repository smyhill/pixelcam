from contextlib import closing
from datetime import timedelta
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core import mail
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from .accounts import invite_digest
from .models import Album, DeliveryPreferences, Photo, PixelPostDryRun, ViewerInvite


class ViewerInvitationTests(TestCase):
    def setUp(self):
        self.users = get_user_model().objects
        self.owner = self.users.create_superuser("owner")
        owner_setting = self.settings(PIXELCAM_OWNER_USER_ID=self.owner.pk)
        owner_setting.enable()
        self.addCleanup(owner_setting.disable)
        self.invites = reverse("invite_viewer")
        self.join = reverse("join_gallery")
        self.requests = reverse("viewer_requests")
        self.preferences = reverse("delivery_preferences")

    def invite_token(self, sender=None):
        client = Client()
        client.force_login(sender or self.owner)
        response = client.post(self.invites)
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        return re.search(r'id="invite-link"[^>]+#([A-Za-z0-9_-]{43})', response.content.decode())[1]

    def signup(self, token, username="new-viewer", **delivery):
        return {
            "invite": token,
            "account-username": username,
            "account-password1": "a-safe-example-phrase-45",
            "account-password2": "a-safe-example-phrase-45",
            **{f"delivery-{key}": value for key, value in delivery.items()},
        }

    def test_viewer_invitation_creates_one_viewer_and_saves_both_choices(self):
        sender = self.users.create_user("inviting-viewer")
        token = self.invite_token(sender)
        self.assertFalse(ViewerInvite.objects.filter(pk=token).exists())
        submitted = self.client.post(self.join, self.signup(
            token, email_enabled="on", email="viewer@example.invalid",
            sms_enabled="on", phone="+1 (202) 555-0123",
        ))
        self.assertRedirects(submitted, self.join + "?requested=1")
        self.assertContains(self.client.get(submitted.url), "Account request submitted")
        viewer = self.users.get(username="new-viewer")
        self.assertFalse(viewer.is_active)
        self.assertFalse(viewer.is_staff)
        self.assertFalse(viewer.is_superuser)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(viewer.deliverypreferences.email, "viewer@example.invalid")
        self.assertEqual(viewer.deliverypreferences.phone, "+12025550123")
        self.assertIsNotNone(viewer.deliverypreferences.phone_consented_at)
        self.assertIsNone(viewer.deliverypreferences.phone_verified_at)
        invite = ViewerInvite.objects.get()
        self.assertIsNotNone(invite.used_at)
        self.assertEqual(invite.invited_by, sender)
        self.assertEqual(invite.requested_account, viewer)
        self.assertContains(Client().post(self.join, self.signup(token, "second-viewer")),
                            "invalid, expired, or already used")
        self.assertFalse(self.users.filter(username="second-viewer").exists())
        self.assertEqual(mail.outbox, [])

    def test_invitation_rejects_expired_links_and_keeps_valid_link_after_form_error(self):
        expired = self.invite_token()
        ViewerInvite.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertContains(self.client.post(self.join, self.signup(expired)), "invalid, expired, or already used")
        self.assertContains(self.client.post(self.join, self.signup("")), "invalid, expired, or already used")
        token = self.invite_token()
        response = self.client.post(self.join, self.signup(token, sms_enabled="on", phone="123"))
        self.assertContains(response, "Enter a mobile number with its country code")
        self.assertFalse(self.users.filter(username="new-viewer").exists())
        self.assertEqual(ViewerInvite.objects.filter(used_at__isnull=True).count(), 2)
        self.assertRedirects(self.client.post(self.join, self.signup(token)), self.join + "?requested=1")
        self.assertTrue(DeliveryPreferences.objects.filter(email="", phone="").exists())

    def test_approval_unlocks_sign_in_and_published_media_only_for_the_requested_viewer(self):
        sender = self.users.create_user("inviting-viewer")
        token = self.invite_token(sender)
        submitted = self.signup(token)
        self.client.post(self.join, submitted)
        applicant = self.users.get(username=submitted["account-username"])
        credentials = {"username": applicant.username, "password": submitted["account-password1"]}
        decide = reverse("review_viewer_request", args=[applicant.pk])

        with TemporaryDirectory() as media, self.settings(PRIVATE_PHOTOS=Path(media)):
            album = Album.objects.create(id=uuid4(), title="Published fixture", duration_ms=50, published=True)
            draft = Album.objects.create(id=uuid4(), duration_ms=50)
            photo = Photo.objects.create(id=uuid4(), album=album, event_id=uuid4(), offset_ms=10,
                                         burst_index=0, width=24, height=24, byte_count=1, sha256="0" * 64)
            album.photo_directory.mkdir()
            Image.new("RGB", (24, 24), "green").save(photo.file_path)
            album_url = reverse("album", args=[album.pk])
            original = reverse("photo", args=[photo.pk])
            thumb = reverse("photo_thumbnail", args=[photo.pk])

            self.assertFalse(self.client.login(**credentials))
            for url in (album_url, original, thumb):
                self.assertRedirects(self.client.get(url), f"/accounts/login/?next={url}", fetch_redirect_response=False)

            owner = Client(enforce_csrf_checks=True)
            owner.force_login(self.owner)
            queue = owner.get(self.requests)
            self.assertContains(queue, "new-viewer")
            self.assertContains(queue, "Invited by inviting-viewer")
            self.assertEqual(owner.post(decide, {"decision": "approved"}).status_code, 403)
            self.assertRedirects(owner.post(decide, {"decision": "approved"},
                                            headers={"X-CSRFToken": owner.cookies["csrftoken"].value}), self.requests)
            self.assertNotContains(owner.get(self.requests), "new-viewer")
            self.assertEqual(ViewerInvite.objects.get(requested_account=applicant).decision, "approved")

            self.assertTrue(self.client.login(**credentials))
            self.assertContains(self.client.get(album_url), "Published fixture")
            with closing(self.client.get(original)) as response:
                self.assertEqual(response.status_code, 200)
                self.assertEqual(b"".join(response.streaming_content), photo.file_path.read_bytes())
            self.assertEqual(self.client.get(thumb).status_code, 200)
            self.assertEqual(self.client.get(reverse("album", args=[draft.pk])).status_code, 404)
        self.assertEqual(mail.outbox, [])

    def test_only_bound_owner_can_review_and_declined_accounts_stay_inactive(self):
        self.client.post(self.join, self.signup(self.invite_token()))
        applicant = self.users.get(username="new-viewer")
        decide = reverse("review_viewer_request", args=[applicant.pk])
        self.assertRedirects(self.client.get(self.requests), f"/accounts/login/?next={self.requests}")
        for other in (self.users.create_user("viewer"), self.users.create_superuser("other-admin")):
            self.client.force_login(other)
            self.assertNotContains(self.client.get(reverse("albums")), f'href="{self.requests}"')
            self.assertEqual(self.client.get(self.requests).status_code, 403)
            self.assertEqual(self.client.post(decide, {"decision": "approved"}).status_code, 403)
        applicant.refresh_from_db()
        self.assertFalse(applicant.is_active)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(decide).status_code, 405)
        self.assertRedirects(self.client.post(decide, {"decision": "declined"}), self.requests)
        self.assertEqual(self.client.post(decide, {"decision": "approved"}).status_code, 404)
        self.assertNotContains(self.client.get(self.requests), "new-viewer")
        applicant.refresh_from_db()
        self.assertFalse(applicant.is_active)
        self.assertEqual(ViewerInvite.objects.get(requested_account=applicant).decision, "declined")

    def test_revoking_viewer_access_clears_sessions_and_unsent_notifications(self):
        viewer = self.users.create_user("existing-viewer", password="fictional-account-passphrase-57")
        other = self.users.create_user("unaffected-viewer")
        album = Album.objects.create(id=uuid4(), duration_ms=100, published=True)
        photo = Photo.objects.create(id=uuid4(), album=album, event_id=uuid4(), offset_ms=10,
                                     burst_index=0, width=24, height=24, byte_count=1, sha256="0" * 64)
        queued = PixelPostDryRun.objects.create(album=album, viewer=viewer, channel="email")
        accepted = PixelPostDryRun.objects.create(album=album, viewer=viewer, channel="text", status="accepted",
                                                  provider_id="42", sms_started_at=timezone.now())
        browsers = [Client(), Client()]
        paths = (reverse("album", args=[album.pk]), reverse("album_download", args=[album.pk]),
                 reverse("photo", args=[photo.pk]))
        sessions = []
        for browser in browsers:
            browser.force_login(viewer)
            self.assertEqual(browser.get(paths[0]).status_code, 200)
            sessions.append(browser.session.session_key)
        unaffected = Client()
        unaffected.force_login(other)
        unaffected_session = unaffected.session.session_key

        manager = Client(enforce_csrf_checks=True)
        manager.force_login(self.owner)
        page = reverse("manage_viewers")
        revoke = reverse("revoke_viewer", args=[viewer.pk])
        self.assertContains(manager.get(page), "Revoke access for existing-viewer")
        self.assertEqual(manager.get(revoke).status_code, 405)
        self.assertEqual(manager.post(revoke).status_code, 403)
        self.assertRedirects(manager.post(revoke, headers={"X-CSRFToken": manager.cookies["csrftoken"].value}), page)
        self.assertNotContains(manager.get(page), "Revoke access for existing-viewer")
        self.assertFalse(self.users.get(pk=viewer.pk).is_active)
        self.assertFalse(Session.objects.filter(pk__in=sessions).exists())
        self.assertTrue(Session.objects.filter(pk=unaffected_session).exists())
        for browser in browsers:
            for path in paths:
                self.assertRedirects(browser.get(path), f"/accounts/login/?next={path}", fetch_redirect_response=False)
        self.assertFalse(Client().login(username=viewer.username, password="fictional-account-passphrase-57"))
        queued.refresh_from_db()
        accepted.refresh_from_db()
        self.assertEqual(queued.status, "cancelled")
        self.assertEqual((accepted.status, accepted.provider_id), ("accepted", "42"))
        self.assertEqual(mail.outbox, [])

    def test_cancel_unused_invite_blocks_signup_and_leaves_other_links_available(self):
        inviter = self.users.create_user("inviter")
        cancel_token = self.invite_token(inviter)
        other_token = self.invite_token(inviter)
        consumed_token = self.invite_token(inviter)
        self.client.post(self.join, self.signup(consumed_token, "pending-viewer"))
        target = invite_digest(cancel_token)
        cancel = reverse("cancel_viewer_invite")
        page = reverse("manage_viewers")

        manager = Client(enforce_csrf_checks=True)
        manager.force_login(self.owner)
        panel = manager.get(page)
        self.assertContains(panel, "Invited by inviter")
        self.assertContains(panel, target)
        self.assertNotContains(panel, cancel_token)
        self.assertNotContains(panel, invite_digest(consumed_token))
        self.assertEqual(manager.post(cancel, {"invite": target}).status_code, 403)
        csrf = {"X-CSRFToken": manager.cookies["csrftoken"].value}
        self.assertEqual(manager.post(cancel, {"invite": invite_digest(consumed_token)}, headers=csrf).status_code, 404)
        self.assertRedirects(manager.post(cancel, {"invite": target}, headers=csrf), page)
        self.assertNotContains(manager.get(page), target)
        self.assertIsNotNone(ViewerInvite.objects.get(pk=target).cancelled_at)
        self.assertContains(self.client.post(self.join, self.signup(cancel_token)), "invalid, expired, or already used")
        self.assertFalse(self.users.filter(username="new-viewer").exists())
        self.assertRedirects(self.client.post(self.join, self.signup(other_token)), self.join + "?requested=1")
        self.assertFalse(self.users.get(username="pending-viewer").is_active)

    def test_only_the_bound_owner_can_manage_viewers_and_invites(self):
        viewer = self.users.create_user("viewer")
        token = self.invite_token(viewer)
        draft = self.users.create_user("inactive", is_active=False)
        staff = self.users.create_user("staff", is_staff=True)
        other_admin = self.users.create_superuser("other-admin")
        pages = reverse("manage_viewers")
        cancel = reverse("cancel_viewer_invite")
        revoke = reverse("revoke_viewer", args=[viewer.pk])
        digest = invite_digest(token)
        self.assertRedirects(self.client.get(pages), f"/accounts/login/?next={pages}")
        for account in (viewer, staff, other_admin):
            with self.subTest(account=account.username):
                self.client.force_login(account)
                self.assertEqual(self.client.get(pages).status_code, 403)
                self.assertEqual(self.client.post(cancel, {"invite": digest}).status_code, 403)
                self.assertEqual(self.client.post(revoke).status_code, 403)

        self.client.force_login(self.owner)
        for account in (self.owner, draft, staff, other_admin):
            self.assertEqual(self.client.post(reverse("revoke_viewer", args=[account.pk])).status_code, 404)
        self.assertTrue(self.users.get(pk=viewer.pk).is_active)
        self.assertIsNone(ViewerInvite.objects.get(pk=digest).cancelled_at)

    def test_manage_viewers_verifies_only_the_number_the_owner_confirmed(self):
        viewer = self.users.create_user("text-viewer")
        original = "+12025550123"
        current = "+12025550124"
        preference = DeliveryPreferences.objects.create(user=viewer, phone=original, phone_consented_at=timezone.now())
        page = reverse("manage_viewers")
        verify = reverse("verify_viewer_phone", args=[viewer.pk])
        sender = Client()
        sender.force_login(viewer)
        self.assertEqual(sender.post(verify, {"phone": original}).status_code, 403)
        self.assertNotContains(sender.get(reverse("albums")), original)

        manager = Client(enforce_csrf_checks=True)
        manager.force_login(self.owner)
        before = manager.get(page)
        self.assertContains(before, original)
        self.assertContains(before, "Awaiting verification")
        self.assertContains(before, "Verify number for text-viewer")
        self.assertEqual(manager.get(verify).status_code, 405)
        self.assertEqual(manager.post(verify, {"phone": original}).status_code, 403)
        csrf = {"X-CSRFToken": manager.cookies["csrftoken"].value}

        sender.post(self.preferences, {"sms_enabled": "on", "phone": current})
        stale = manager.post(verify, {"phone": original}, headers=csrf, follow=True)
        self.assertContains(stale, "The phone number changed.")
        preference.refresh_from_db()
        self.assertIsNone(preference.phone_verified_at)
        success = manager.post(verify, {"phone": current}, headers=csrf, follow=True)
        self.assertContains(success, "Phone verified for future Pixel Post texts.")
        self.assertContains(success, "Texts opted in · Verified")
        self.assertNotContains(success, "Verify number for text-viewer")
        self.assertFalse(PixelPostDryRun.objects.exists())
        preference.refresh_from_db()
        self.assertIsNotNone(preference.phone_verified_at)

        album = Album.objects.create(id=uuid4(), duration_ms=100)
        Photo.objects.create(id=uuid4(), album=album, event_id=uuid4(), offset_ms=10,
                             burst_index=0, width=24, height=24, byte_count=1, sha256="0" * 64)
        publish = reverse("album_publication", args=[album.pk])
        with self.settings(PIXELCAM_TEXTBELT_KEY="mock-configured-key"):
            self.assertEqual(manager.post(publish, {"action": "publish"}, headers=csrf).status_code, 302)
        job = PixelPostDryRun.objects.get(album=album, viewer=viewer)
        self.assertTrue(job.live_sms)
        self.assertEqual(job.channel, PixelPostDryRun.Channel.VIEWER_SMS)
        self.assertEqual(job.status, PixelPostDryRun.Status.QUEUED)
        self.assertEqual(mail.outbox, [])

    def test_phone_verification_rejects_duplicates_missing_consent_and_inactive_viewers(self):
        number = "+12025550123"
        now = timezone.now()
        verified = self.users.create_user("already-verified")
        duplicate = self.users.create_user("duplicate-number")
        legacy = self.users.create_user("no-consent")
        inactive = self.users.create_user("inactive-opt-in", is_active=False)
        DeliveryPreferences.objects.create(user=verified, phone=number, phone_consented_at=now, phone_verified_at=now)
        for viewer, consent in ((duplicate, now), (legacy, None), (inactive, now)):
            DeliveryPreferences.objects.create(user=viewer, phone=number, phone_consented_at=consent)

        self.client.force_login(self.owner)
        panel = self.client.get(reverse("manage_viewers"))
        self.assertContains(panel, "Texts opted in · Verified")
        self.assertNotContains(panel, "inactive-opt-in")
        self.assertNotContains(panel, "Verify number for no-consent")
        for viewer, error in ((duplicate, "already verified for another account"), (legacy, "opt in to texts first")):
            path = reverse("verify_viewer_phone", args=[viewer.pk])
            outcome = self.client.post(path, {"phone": number}, follow=True)
            self.assertContains(outcome, error)
            self.assertIsNone(DeliveryPreferences.objects.get(user=viewer).phone_verified_at)
        inactive_path = reverse("verify_viewer_phone", args=[inactive.pk])
        self.assertEqual(self.client.post(inactive_path, {"phone": number}).status_code, 404)

    def test_viewers_can_change_their_own_preferences(self):
        viewer = self.users.create_user("viewer")
        another = DeliveryPreferences.objects.create(user=self.owner, email="owner@example.invalid")
        self.assertRedirects(self.client.get(self.preferences), f"/accounts/login/?next={self.preferences}")
        self.client.force_login(viewer)
        self.assertContains(self.client.post(self.preferences, {"email_enabled": "on"}),
                            "Enter an email address for Pixel Post")
        self.assertRedirects(self.client.post(self.preferences, {
            "email_enabled": "on", "email": "viewer@example.invalid", "phone": "+12025550123",
        }), self.preferences + "?saved=1")
        self.assertEqual(viewer.deliverypreferences.email, "viewer@example.invalid")
        self.assertEqual(viewer.deliverypreferences.phone, "")
        self.assertRedirects(self.client.post(self.preferences, {
            "email": "viewer@example.invalid", "sms_enabled": "on", "phone": "+12025550123",
        }), self.preferences + "?saved=1")
        viewer.deliverypreferences.refresh_from_db()
        self.assertEqual(viewer.deliverypreferences.email, "")
        self.assertEqual(viewer.deliverypreferences.phone, "+12025550123")
        another.refresh_from_db()
        self.assertEqual(another.email, "owner@example.invalid")
        self.assertEqual(mail.outbox, [])

    def test_invite_page_is_available_to_every_signed_in_role(self):
        viewer = self.users.create_user("viewer")
        staff = self.users.create_user("staff", is_staff=True)
        other_superuser = self.users.create_superuser("another-admin")
        for user in (viewer, staff, other_superuser, self.owner):
            with self.subTest(username=user.username):
                self.client.force_login(user)
                self.assertContains(self.client.get(reverse("albums")), f'href="{self.invites}"')
                self.assertContains(self.client.get(self.invites), "Create invite link")
        self.assertFalse(ViewerInvite.objects.exists())

    def test_creating_an_invite_requires_a_signed_in_session_and_csrf(self):
        login_url = f"/accounts/login/?next={self.invites}"
        self.assertRedirects(self.client.get(self.invites), login_url)
        self.assertRedirects(self.client.post(self.invites), login_url)
        protected = Client(enforce_csrf_checks=True)
        protected.force_login(self.users.create_user("viewer"))
        protected.get(self.invites)
        self.assertEqual(protected.post(self.invites).status_code, 403)
        self.assertFalse(ViewerInvite.objects.exists())
        response = protected.post(self.invites, headers={"X-CSRFToken": protected.cookies["csrftoken"].value})
        self.assertContains(response, "Copy link")
        self.assertEqual(ViewerInvite.objects.count(), 1)
