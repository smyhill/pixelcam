from datetime import timedelta
from secrets import token_urlsafe
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from gallery.accounts import invite_digest
from gallery.models import Album, Photo, SessionTelemetry, ViewerInvite


@override_settings(ALLOWED_HOSTS=["pixelcam.example.test"])
class HostedGalleryTests(TestCase):
    def setUp(self):
        self.browser = Client(HTTP_HOST="pixelcam.example.test", HTTP_X_FORWARDED_PROTO="https")

    def test_health_has_no_private_data_and_gallery_requires_https(self):
        probe = Client(HTTP_HOST="pixelcam.example.test")
        health = probe.get(reverse("health"))
        self.assertEqual(health.content, b"ok\n")
        self.assertIn("no-store", health["Cache-Control"])
        self.assertRedirects(probe.get("/"), "https://pixelcam.example.test/", status_code=301,
                             fetch_redirect_response=False)
        self.assertEqual(probe.get(reverse("health"), HTTP_HOST="other.example.test").status_code, 400)
        styles = self.browser.get(reverse("login"))
        self.assertContains(styles, "/static/gallery/journal.")

    def test_published_media_still_requires_sign_in_and_device_api_rejects_anonymous_requests(self):
        album = Album.objects.create(id=uuid4(), duration_ms=50, published=True)
        photo = Photo.objects.create(id=uuid4(), album=album, event_id=uuid4(), offset_ms=0,
                                     burst_index=0, width=1, height=1, byte_count=20, sha256="0" * 64)
        SessionTelemetry.objects.create(album=album, sha256="0" * 64, row_count=1, last_offset_ms=0)
        for name, pk in (("album", album.pk), ("photo", photo.pk), ("telemetry", album.pk)):
            path = reverse(name, args=[pk])
            self.assertRedirects(self.browser.get(path), f"/accounts/login/?next={path}",
                                 fetch_redirect_response=False)
        response = self.browser.post("/api/v1/sessions/", {}, content_type="application/json")
        self.assertEqual(response.status_code, 401)

    @override_settings(AXES_FAILURE_LIMIT=2)
    def test_hosted_login_is_throttled_by_account(self):
        url = reverse("login")
        for _ in range(2):
            response = self.browser.post(url, {"username": "fixture-viewer", "password": "incorrect"})
        self.assertEqual(response.status_code, 429)
        response = self.browser.post(url, {"username": "another-fixture-viewer", "password": "incorrect"})
        self.assertEqual(response.status_code, 200)

    def test_invited_viewer_gets_a_secure_session_only_after_approval(self):
        users = get_user_model().objects
        owner = users.create_superuser("fixture-owner")
        token = token_urlsafe(32)
        ViewerInvite.objects.create(token_digest=invite_digest(token),
                                   expires_at=timezone.now() + timedelta(days=1))
        join = reverse("join_gallery")
        response = self.browser.post(join, {
            "invite": token,
            "account-username": "fixture-viewer",
            "account-password1": "fictional-account-password-41",
            "account-password2": "fictional-account-password-41",
        })
        self.assertRedirects(response, join + "?requested=1", fetch_redirect_response=False)
        self.assertNotIn("sessionid", response.cookies)
        viewer = users.get(username="fixture-viewer")
        self.assertFalse(viewer.is_active)
        self.assertFalse(viewer.is_staff)
        login = reverse("login")
        credentials = {"username": viewer.username, "password": "fictional-account-password-41"}
        self.assertEqual(self.browser.post(login, credentials).status_code, 200)
        self.assertNotIn("_auth_user_id", self.browser.session)
        approver = Client(HTTP_HOST="pixelcam.example.test", HTTP_X_FORWARDED_PROTO="https")
        approver.force_login(owner, backend="django.contrib.auth.backends.ModelBackend")
        with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk):
            decision = reverse("review_viewer_request", args=[viewer.pk])
            self.assertEqual(approver.post(decision, {"decision": "approved"}).status_code, 302)
        response = self.browser.post(login, credentials)
        self.assertRedirects(response, reverse("albums"), fetch_redirect_response=False)
        self.assertTrue(response.cookies["sessionid"]["secure"])
        self.assertTrue(response.cookies["sessionid"]["httponly"])

    @override_settings(ALLOWED_HOSTS=["pixelcam-preview.onrender.com"])
    def test_viewer_invites_use_the_custom_domain_from_the_render_hostname(self):
        viewer = get_user_model().objects.create_user("fixture-viewer")
        render_browser = Client(HTTP_HOST="pixelcam-preview.onrender.com", HTTP_X_FORWARDED_PROTO="https")
        render_browser.force_login(viewer)
        with self.settings(INVITE_BASE_URL="https://pixelcam.myhill.net"):
            response = render_browser.post(reverse("invite_viewer"))
        self.assertContains(response, 'value="https://pixelcam.myhill.net/join/#')
        self.assertNotContains(response, "pixelcam-preview.onrender.com/join/")
