from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone


def journal_context(request):
    return {"journal_time_zone": settings.PIXELCAM_JOURNAL_TIME_ZONE}


def journal_time(stamp):
    return timezone.localtime(stamp, ZoneInfo(settings.PIXELCAM_JOURNAL_TIME_ZONE))


def suggested_walk_title(stamp):
    if stamp is None:
        return None
    local = journal_time(stamp)
    if 5 <= local.hour < 12:
        period = "morning"
    elif 12 <= local.hour < 17:
        period = "afternoon"
    elif 17 <= local.hour < 22:
        period = "evening"
    else:
        period = "night"
    return f"{local:%A} {period} walk"
