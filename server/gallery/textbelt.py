import json
import re
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


class SMSOutcomeUnknown(Exception):
    pass


class SMSRejected(Exception):
    pass


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def send_text(key, phone, message):
    body = urlencode({"key": key, "phone": phone, "message": message, "sender": "PixelCam"}).encode()
    request = Request("https://textbelt.com/text", data=body, headers={
        "Content-Type": "application/x-www-form-urlencoded",
    })
    try:
        with build_opener(RejectRedirects()).open(request, timeout=8) as response:
            result = json.loads(response.read(4096))
    except (OSError, ValueError) as error:
        raise SMSOutcomeUnknown from error
    if not isinstance(result, dict):
        raise SMSOutcomeUnknown
    if result.get("success") is False:
        raise SMSRejected
    provider_id = str(result.get("textId", ""))
    if result.get("success") is not True or not re.fullmatch(r"[0-9]{1,32}", provider_id):
        raise SMSOutcomeUnknown
    return provider_id
