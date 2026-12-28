from contextlib import closing
from datetime import timedelta
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from .models import Album, DeliveryPreferences, Photo, ViewerInvite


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
