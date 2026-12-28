from email import policy
from email.message import EmailMessage
from io import BytesIO

from django.template.loader import render_to_string
from PIL import Image, ImageOps

from .storage import MAX_JPEG_BYTES, MAX_PIXELS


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
    cover_id = "pixel-post-cover@pixelcam.invalid"
    html = render_to_string("gallery/pixel_post_email.html", {
        **context, "cover_url": f"cid:{cover_id}" if jpeg else None,
    })
    message = EmailMessage(policy=policy.SMTP)
    message["From"] = "PixelCam <preview@pixelcam.invalid>"
    message["Subject"] = context["subject"]
    message.set_content(context["email_text"])
    message.add_alternative(html, subtype="html")
    if jpeg:
        message.get_body(preferencelist=("html",)).add_related(
            jpeg, maintype="image", subtype="jpeg", cid=f"<{cover_id}>",
            filename="pixel-post-cover.jpg", disposition="inline",
        )
    return message.as_bytes()
