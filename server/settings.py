"""Settings for the loopback-only development gallery."""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

DATA_DIR = Path(os.environ.get("PIXELCAM_DATA_DIR", Path(__file__).resolve().parents[1] / "data")).resolve()
PRIVATE_PHOTOS = DATA_DIR / "photos"
PRIVATE_TELEMETRY = DATA_DIR / "telemetry"
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    raise ImproperlyConfigured("Run Django commands through ./tools/gallery.")
owner_user_id = os.environ.get("PIXELCAM_OWNER_USER_ID")
try:
    PIXELCAM_OWNER_USER_ID = int(owner_user_id) if owner_user_id else None
except ValueError as error:
    raise ImproperlyConfigured("PIXELCAM_OWNER_USER_ID must be a user ID.") from error

DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "[::1]"]
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "http://127.0.0.1:8000")
INVITE_BASE_URL = None
PIXELCAM_TEXTBELT_KEY = ""
PIXELCAM_OWNER_REVIEW_PHONE = ""
PIXELCAM_SMS_DAILY_LIMIT = 20
PIXELCAM_EMAIL_ENABLED = False
PIXELCAM_RESEND_API_KEY = ""
PIXELCAM_EMAIL_FROM = ""
PIXELCAM_EMAIL_DAILY_LIMIT = 20
ROOT_URLCONF = "urls"
INSTALLED_APPS = [
    "admin_config.OwnerAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "gallery",
    "device_api",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "APP_DIRS": True,
    "OPTIONS": {
        "context_processors": [
            "django.template.context_processors.request",
            "django.contrib.auth.context_processors.auth",
            "django.contrib.messages.context_processors.messages",
            "gallery.permissions.owner_context",
            "gallery.capture_dates.journal_context",
        ],
    },
}]
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "gallery.sqlite3",
        "OPTIONS": {"timeout": 10, "transaction_mode": "IMMEDIATE"},
    },
}
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{validator}"}
    for validator in (
        "UserAttributeSimilarityValidator",
        "MinimumLengthValidator",
        "CommonPasswordValidator",
        "NumericPasswordValidator",
    )
]
USE_TZ = True
TIME_ZONE = "UTC"
PIXELCAM_JOURNAL_TIME_ZONE = os.environ.get("PIXELCAM_JOURNAL_TIME_ZONE", "America/New_York")
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
STATIC_URL = "/static/"
STATIC_ROOT = DATA_DIR / "static"
WHITENOISE_USE_FINDERS = True
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "albums"
LOGOUT_REDIRECT_URL = "login"
SESSION_COOKIE_SAMESITE = "Strict"
