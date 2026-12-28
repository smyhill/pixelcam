from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from PIL import Image

from gallery.pixel_post import email_request, message_context
from gallery.resend import EmailOutcomeUnknown, EmailRejected, send_email


class Command(BaseCommand):
    help = "Check the Pixel Post email configuration or explicitly send one synthetic test email."

    def add_arguments(self, parser):
        parser.add_argument("--to", help="The consenting test recipient's email address.")
        parser.add_argument("--send", action="store_true", help="Send one real test email.")

    def handle(self, *, to, send, **options):
        sender = settings.PIXELCAM_EMAIL_FROM
        key = settings.PIXELCAM_RESEND_API_KEY
        if not key or not sender:
            raise CommandError("Set PIXELCAM_RESEND_API_KEY and PIXELCAM_EMAIL_FROM first.")
        try:
            validate_email(sender)
            if send:
                validate_email(to or "")
        except ValidationError as error:
            raise CommandError("Use a single valid sender and recipient address.") from error
        if not send:
            self.stdout.write("Sender settings are present. No email was sent.")
            return

        album = SimpleNamespace(title="Pixel Post sender test")
        context = message_context(album, settings.PUBLIC_BASE_URL)
        context.update(
            subject="PixelCam sender test",
            email_intro="This is a one-time Pixel Post test.",
            email_link_text="Open PixelCam",
            email_text=f"This is a one-time Pixel Post test.\n\nOpen PixelCam\n{settings.PUBLIC_BASE_URL}",
        )
        with BytesIO() as cover:
            Image.new("RGB", (160, 90), "#2f5542").save(cover, "JPEG")
            payload = email_request(sender, to, context, cover.getvalue())
        try:
            provider_id = send_email(key, payload, idempotency_key=f"pixelcam-email-test/{uuid4()}")
        except EmailRejected as error:
            raise CommandError("Resend rejected the test. Check the verified domain and sending key.") from error
        except EmailOutcomeUnknown as error:
            raise CommandError("Delivery is uncertain. Check Resend before retrying.") from error
        self.stdout.write(f"Resend accepted the test email. Message ID {provider_id}. Check the recipient inbox.")
