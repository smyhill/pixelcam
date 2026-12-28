"""Settings for the private gallery behind Render's HTTPS proxy."""

from datetime import timedelta
import re
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from settings import *


DATA_DIR = Path(os.environ.get("DATA_DIR", "/var/data"))
PRIVATE_PHOTOS = DATA_DIR / "photos"
PRIVATE_TELEMETRY = DATA_DIR / "telemetry"
DATABASES = {"default": {**DATABASES["default"], "NAME": DATA_DIR / "gallery.sqlite3"}}
STATIC_ROOT = Path(os.environ.get("DJANGO_STATIC_ROOT", Path(__file__).with_name("staticfiles")))
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
WHITENOISE_USE_FINDERS = False

render_host = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "").strip()
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", f"https://{render_host}").strip().rstrip("/")
origin = urlsplit(PUBLIC_BASE_URL)
if origin.scheme != "https" or not origin.hostname or any(
    (origin.path, origin.query, origin.fragment, origin.username, origin.password),
):
    raise ImproperlyConfigured("PUBLIC_BASE_URL must be an HTTPS origin.")
INVITE_BASE_URL = PUBLIC_BASE_URL


def _env_list(name):
    return [value.strip() for value in os.environ.get(name, "").split(",") if value.strip()]


ALLOWED_HOSTS = list(dict.fromkeys(filter(None, (origin.hostname, render_host, *_env_list("DJANGO_ALLOWED_HOSTS")))))
CSRF_TRUSTED_ORIGINS = list(dict.fromkeys((PUBLIC_BASE_URL, *_env_list("CSRF_TRUSTED_ORIGINS"))))
if render_host and f"https://{render_host}" not in CSRF_TRUSTED_ORIGINS:
    CSRF_TRUSTED_ORIGINS.append(f"https://{render_host}")

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True
SECURE_REDIRECT_EXEMPT = [r"^healthz$"]
SECURE_HSTS_SECONDS = 86400
SESSION_COOKIE_SECURE = True
# An existing session should work when opening a Pixel Post link from a message.
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = True
EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"
PIXELCAM_RESEND_API_KEY = os.environ.get("PIXELCAM_RESEND_API_KEY", "").strip()
PIXELCAM_EMAIL_FROM = os.environ.get("PIXELCAM_EMAIL_FROM", "").strip()
PIXELCAM_EMAIL_ENABLED = os.environ.get("PIXELCAM_EMAIL_ENABLED") == "1"
if PIXELCAM_EMAIL_ENABLED:
    try:
        validate_email(PIXELCAM_EMAIL_FROM)
    except ValidationError as error:
        raise ImproperlyConfigured("Set PIXELCAM_EMAIL_FROM to the verified sender address.") from error
    if not PIXELCAM_RESEND_API_KEY:
        raise ImproperlyConfigured("Live Pixel Post email needs a Resend sending key.")

if os.environ.get("PIXELCAM_TEXTBELT_ENABLED") == "1":
    PIXELCAM_TEXTBELT_KEY = os.environ.get("PIXELCAM_TEXTBELT_KEY", "").strip()
    if not PIXELCAM_TEXTBELT_KEY or PIXELCAM_TEXTBELT_KEY == "textbelt" or PIXELCAM_TEXTBELT_KEY.endswith("_test"):
        raise ImproperlyConfigured("Live Pixel Post SMS needs an activated Textbelt key.")
    PIXELCAM_OWNER_REVIEW_PHONE = os.environ.get("PIXELCAM_OWNER_REVIEW_PHONE", "").strip()
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", PIXELCAM_OWNER_REVIEW_PHONE):
        raise ImproperlyConfigured("Set the verified owner review phone in international format.")

INSTALLED_APPS = [*INSTALLED_APPS, "axes"]
MIDDLEWARE = [*MIDDLEWARE, "axes.middleware.AxesMiddleware"]
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]
# Keep the limit independent of client IP headers and shared proxy addresses.
AXES_LOCKOUT_PARAMETERS = ["username"]
AXES_FAILURE_LIMIT = 8
AXES_COOLOFF_TIME = timedelta(minutes=15)
AXES_RESET_ON_SUCCESS = True
AXES_HTTP_RESPONSE_CODE = 429
