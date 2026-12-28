import json
from urllib.error import HTTPError
from urllib.request import Request, build_opener
from uuid import UUID

from .textbelt import RejectRedirects


class EmailRejected(Exception):
    pass


class EmailOutcomeUnknown(Exception):
    pass


def send_email(key, payload, *, idempotency_key):
    request = Request("https://api.resend.com/emails", data=payload, headers={
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Idempotency-Key": idempotency_key,
        "User-Agent": "PixelCam",
    })
    try:
        with build_opener(RejectRedirects()).open(request, timeout=8) as response:
            result = json.loads(response.read(4096))
    except HTTPError as error:
        error.close()
        if error.code in (400, 401, 403, 404, 405, 413, 422, 429):
            raise EmailRejected from error
        raise EmailOutcomeUnknown from error
    except (OSError, ValueError) as error:
        raise EmailOutcomeUnknown from error
    try:
        return str(UUID(result["id"]))
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise EmailOutcomeUnknown from error
