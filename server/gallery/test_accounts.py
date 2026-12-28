from datetime import timedelta
import re

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import DeliveryPreferences, ViewerInvite


class ViewerInvitationTests(TestCase):
    def setUp(self):
        self.users = get_user_model().objects
        self.owner = self.users.create_superuser("owner")
        owner_setting = self.settings(PIXELCAM_OWNER_USER_ID=self.owner.pk)
        owner_setting.enable()
        self.addCleanup(owner_setting.disable)
        self.invites = reverse("invite_viewer")
        self.join = reverse("join_gallery")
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
        self.assertRedirects(self.client.post(self.join, self.signup(
            token, email_enabled="on", email="viewer@example.invalid",
            sms_enabled="on", phone="+1 (202) 555-0123",
        )), reverse("albums"))
        viewer = self.users.get(username="new-viewer")
        self.assertFalse(viewer.is_staff)
        self.assertFalse(viewer.is_superuser)
        self.assertEqual(self.client.session["_auth_user_id"], str(viewer.pk))
        self.assertEqual(viewer.deliverypreferences.email, "viewer@example.invalid")
        self.assertEqual(viewer.deliverypreferences.phone, "+12025550123")
        self.assertIsNotNone(viewer.deliverypreferences.phone_consented_at)
        self.assertIsNone(viewer.deliverypreferences.phone_verified_at)
        self.assertIsNotNone(ViewerInvite.objects.get().used_at)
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
        self.assertRedirects(self.client.post(self.join, self.signup(token)), reverse("albums"))
        self.assertTrue(DeliveryPreferences.objects.filter(email="", phone="").exists())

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
