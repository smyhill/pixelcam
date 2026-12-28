from base64 import b64encode
from email import policy
from email.message import EmailMessage
from io import BytesIO
import json

from django.core import signing
from django.template.loader import render_to_string
from django.urls import reverse
from PIL import Image, ImageOps

from .storage import MAX_JPEG_BYTES, MAX_PIXELS

EMAIL_OPT_OUT_SALT = "pixelcam.pixel-post.email-opt-out"
COVER_ID = "pixel-post-cover@pixelcam.invalid"


def owner_review_text(album_url):
    return f"PixelCam: A new album is ready to review.\n{album_url}\nReply STOP to opt out."


def viewer_text(album_url):
    return f"PixelCam: Pixel went for a walk!\n{album_url}\nReply STOP to opt out."


def message_context(album, album_url):
    subject = "Pixel went for a walk!"
    email_intro = "Come see what Pixel saw along the way."
    email_link_text = "See the walk photos"
    return {
        "album": album,
        "album_url": album_url,
        "album_title": " ".join(album.title.split()),
        "subject": subject,
        "email_intro": email_intro,
        "email_link_text": email_link_text,
        "email_text": f"{email_intro}\n\n{email_link_text}\n{album_url}",
    }


def preview_jpeg(photo, *, retry_io=False, max_size=(1200, 1200)):
    if photo is None:
        return None
    try:
        with photo.file_path.open("rb") as source:
            raw = source.read(MAX_JPEG_BYTES + 1)
    except FileNotFoundError:
        return None
    except OSError:
        if retry_io:
            raise
        return None
    try:
        if len(raw) > MAX_JPEG_BYTES:
            return None
        with Image.open(BytesIO(raw), formats=["JPEG"]) as original:
            if original.width * original.height > MAX_PIXELS:
                return None
            image = ImageOps.exif_transpose(original).convert("RGB")
            image.thumbnail(max_size, Image.Resampling.LANCZOS)
            output = BytesIO()
            image.save(output, "JPEG", quality=85, optimize=True)
            return output.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def email_preview(context, jpeg):
    html = render_to_string("gallery/pixel_post_email.html", {
        **context, "cover_url": f"cid:{COVER_ID}" if jpeg else None,
    })
    message = EmailMessage(policy=policy.SMTP)
    message["From"] = "PixelCam <preview@pixelcam.invalid>"
    message["Subject"] = context["subject"]
    message.set_content(context["email_text"])
    message.add_alternative(html, subtype="html")
    if jpeg:
        message.get_body(preferencelist=("html",)).add_related(
            jpeg, maintype="image", subtype="jpeg", cid=f"<{COVER_ID}>",
            filename="pixel-post-cover.jpg", disposition="inline",
        )
    return message.as_bytes()


def email_opt_out_token(preference):
    return signing.dumps([preference.user_id, preference.email_verified_at.isoformat()], salt=EMAIL_OPT_OUT_SALT)


def email_request(sender, recipient, context, jpeg, *, opt_out=None):
    text = context["email_text"]
    headers = {}
    unsubscribe_url = None
    if opt_out:
        base_url, token = opt_out
        unsubscribe_url = base_url + reverse("unsubscribe_pixel_post", args=[token])
        text += f"\n\nUnsubscribe from Pixel Post emails\n{unsubscribe_url}"
        one_click = base_url + reverse("unsubscribe_pixel_post_one_click", args=[token])
        headers = {"List-Unsubscribe": f"<{one_click}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}
    payload = {
        "from": f"PixelCam <{sender}>", "to": [recipient], "subject": context["subject"],
        "text": text, "headers": headers,
        "html": render_to_string("gallery/pixel_post_email.html", {
            **context, "cover_url": f"cid:{COVER_ID}" if jpeg else None, "unsubscribe_url": unsubscribe_url,
        }),
    }
    if jpeg:
        payload["attachments"] = [{
            "filename": "pixel-post-cover.jpg", "content": b64encode(jpeg).decode("ascii"),
            "content_id": COVER_ID,
        }]
    return json.dumps(payload).encode()
