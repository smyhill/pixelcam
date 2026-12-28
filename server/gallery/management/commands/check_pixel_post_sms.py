import os
import re
from urllib.parse import urlsplit
from uuid import UUID

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.urls import reverse

from gallery.pixel_post import owner_review_text
from gallery.textbelt import SMSOutcomeUnknown, SMSRejected, check_text


class Command(BaseCommand):
    help = "Check the Textbelt key and owner SMS payload in provider test mode."

    def handle(self, **options):
        key = os.environ.get("PIXELCAM_TEXTBELT_KEY", "").strip()
        if not key or key == "textbelt" or key.endswith("_test"):
            raise CommandError("Set PIXELCAM_TEXTBELT_KEY to the account key.")
        phone = os.environ.get("PIXELCAM_OWNER_REVIEW_PHONE", "").strip()
        if not re.fullmatch(r"\+[1-9][0-9]{7,14}", phone):
            raise CommandError("Set PIXELCAM_OWNER_REVIEW_PHONE in international format.")
        origin = settings.PUBLIC_BASE_URL.rstrip("/")
        if urlsplit(origin).scheme != "https":
            raise CommandError("Set PUBLIC_BASE_URL to the hosted HTTPS gallery.")
        fixture_path = reverse("album", args=[UUID(int=0)])
        try:
            credits = check_text(key, phone, owner_review_text(origin + fixture_path))
        except SMSRejected:
            raise CommandError("Textbelt declined the test request. Check your key and account settings.") from None
        except SMSOutcomeUnknown:
            raise CommandError("Textbelt did not return a usable test response.") from None
        self.stdout.write(f"Textbelt test passed. Credits remaining: {credits}. No SMS sent.")
