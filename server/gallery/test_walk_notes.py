from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Album


class WalkNoteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.owner = users.create_superuser("owner")
        cls.staff = users.create_user("staff", is_staff=True)
        cls.viewer = users.create_user("viewer")
        cls.album = Album.objects.create(id=uuid4(), title="Saturday walk", duration_ms=3000)

    def setUp(self):
        self.enterContext(self.settings(PIXELCAM_OWNER_USER_ID=self.owner.pk))
        self.url = reverse("album", args=[self.album.pk])
        self.publication = reverse("album_publication", args=[self.album.pk])

    def save_note(self, note):
        return self.client.post(self.url, {"action": "save_walk_note", "walk_note": note})

    def test_only_owner_edits_draft_and_publication_shares_plain_text(self):
        self.client.force_login(self.owner)
        note = "Pixel met a friend.\nThen we found <b>muddy paws</b>."
        self.assertRedirects(self.save_note(note), self.url + "#walk-note")
        self.assertContains(self.client.get(self.url), "Pixel met a friend.")

        self.client.force_login(self.staff)
        self.assertNotContains(self.client.get(self.url), "Pixel met a friend.")
        self.assertEqual(self.save_note("Staff edit").status_code, 403)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(self.url).status_code, 404)

        self.client.force_login(self.owner)
        self.assertRedirects(self.client.post(self.publication, {"action": "publish"}), self.url)
        self.assertEqual(self.save_note("Published edit").status_code, 400)
        self.client.force_login(self.viewer)
        page = self.client.get(self.url)
        self.assertContains(page, "Pixel met a friend.\nThen we found &lt;b&gt;muddy paws&lt;/b&gt;.")
        self.assertNotContains(page, "Save note")
        self.assertEqual(self.save_note("Viewer edit").status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

        self.client.force_login(self.owner)
        self.assertRedirects(self.client.post(self.publication, {"action": "unpublish"}), self.url)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.album.refresh_from_db()
        self.assertEqual(self.album.walk_note, note)

    def test_too_long_keeps_existing_note_and_blank_clears_it(self):
        self.client.force_login(self.owner)
        self.assertRedirects(self.save_note("Trail was quiet."), self.url + "#walk-note")
        self.assertContains(self.save_note("a" * 1001), "at most 1000 characters")
        self.album.refresh_from_db()
        self.assertEqual(self.album.walk_note, "Trail was quiet.")
        self.assertRedirects(self.save_note("  "), self.url + "#walk-note")
        self.album.refresh_from_db()
        self.assertEqual(self.album.walk_note, "")
        self.client.post(self.publication, {"action": "publish"})
        self.client.force_login(self.viewer)
        self.assertNotContains(self.client.get(self.url), 'id="walk-note"')
