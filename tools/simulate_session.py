#!/usr/bin/env python3
"""Exercise the PixelCam ingest API with generated JPEGs and manual events."""

import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json
import os
import ssl
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener
from uuid import uuid4

from PIL import Image, ImageDraw


class RejectRedirects(HTTPRedirectHandler):
    # Preserve the designated origin for the device bearer token.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def send(opener, url, token, payload, content_type, expected_status, *, retry=None):
    headers = {"Authorization": f"Bearer {token}", "Content-Type": content_type}
    if retry is not None:
        headers["X-PixelCam-Retry"] = retry
    request = Request(
        url,
        data=payload,
        headers=headers,
        method="POST",
    )
    try:
        with opener.open(request, timeout=10) as response:
            status = response.status
            body = response.read()
    except HTTPError as error:
        status = error.code
        with error:
            body = error.read()
    if status != expected_status:
        raise ValueError(
            f"{urlsplit(url).path} returned {status}, expected {expected_status}"
        )
    return json.loads(body)


def generated_jpeg(index):
    backgrounds = ("#324e46", "#79594a", "#4c546f")
    image = Image.new("RGB", (800, 600), backgrounds[index])
    draw = ImageDraw.Draw(image)
    draw.ellipse((100 + 100 * index, 120, 440 + 100 * index, 460), fill="#ece1c1")
    draw.text((24, 24), f"PixelCam synthetic fixture {index + 1}", fill="white")
    with BytesIO() as output:
        image.save(output, "JPEG", quality=85)
        return output.getvalue()


def multipart(metadata, photo):
    boundary = uuid4().hex
    header = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="metadata"\r\n\r\n'
        f"{json.dumps(metadata)}\r\n"
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="photo"; filename="synthetic.jpg"\r\n'
        "Content-Type: image/jpeg\r\n\r\n"
    ).encode()
    tail = f"\r\n--{boundary}--\r\n".encode()
    return header + photo + tail, f"multipart/form-data; boundary={boundary}"


def simulate(base_url, token, ca_file=None, *, test_walk=False):
    opener = build_opener(
        RejectRedirects(), HTTPSHandler(context=ssl.create_default_context(cafile=ca_file))
    )

    def post_json(path, body, status, *, retry=None):
        return send(
            opener, base_url + path, token, json.dumps(body).encode(),
            "application/json", status, retry=retry,
        )

    def upload_photo(photo, status):
        body, content_type = photo
        return send(
            opener, base_url + "/api/v1/captures/", token, body, content_type, status
        )

    session_id = str(uuid4())
    event_id = str(uuid4())
    photo_ids = [str(uuid4()) for _ in range(3)]
    started = datetime.now(timezone.utc)
    registration = {
        "session_id": session_id, "started_at": started.isoformat(), "firmware_version": "simulator",
    }
    if test_walk:
        registration["test_walk"] = True
    confirmation = post_json("/api/v1/sessions/", registration, 201)
    if test_walk and confirmation.get("test_walk") is not True:
        raise ValueError("Server did not confirm private test mode. No photos uploaded.")
    photos = []
    for index, photo_id in enumerate(photo_ids):
        jpeg = generated_jpeg(index)
        offset_ms = 500 * index
        metadata = {
            "session_id": session_id,
            "event_id": event_id,
            "photo_id": photo_id,
            "heart_rate_bpm": None,
            "baseline_bpm": None,
            "trigger_source": "manual",
            "offset_ms": offset_ms,
            "captured_at": (started + timedelta(milliseconds=offset_ms)).isoformat(),
            "burst_index": index,
            "motion_rms": None,
            "sha256": sha256(jpeg).hexdigest(),
        }
        photos.append(multipart(metadata, jpeg))

    complete_path = f"/api/v1/sessions/{session_id}/complete/"
    manifest = {
        "ended_at": (started + timedelta(seconds=3)).isoformat(),
        "duration_ms": 3000,
        "expected_photo_ids": photo_ids,
        "expected_photo_count": len(photo_ids),
        "telemetry_expected": False,
    }
    if test_walk:
        manifest["test_walk"] = True
    print(f"Synthetic session {session_id}", flush=True)
    upload_photo(photos[0], 201)
    upload_photo(photos[0], 200)
    post_json(complete_path, manifest, 409, retry=f"{session_id}:photo:-5" if test_walk else None)
    for photo in photos[1:]:
        upload_photo(photo, 201)
    post_json(complete_path, manifest, 200)
    post_json(complete_path, manifest, 200)
    return session_id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--ca-file", help="Trust the development API certificate for this run.")
    parser.add_argument("--test-walk", action="store_true", help="Use private test mode and report a simulated retry.")
    args = parser.parse_args()
    url = urlsplit(args.base_url)
    if (
        not url.hostname or url.username is not None or url.query or url.fragment
        or url.path not in ("", "/")
        or url.scheme != "https"
    ):
        parser.error("Use an HTTPS origin")
    token = os.environ.get("PIXELCAM_DEVICE_TOKEN")
    if not token:
        parser.error("Set PIXELCAM_DEVICE_TOKEN")
    try:
        session_id = simulate(args.base_url.rstrip("/"), token, args.ca_file, test_walk=args.test_walk)
    except (URLError, OSError, ValueError) as error:
        print(f"Simulation failed: {error}", file=sys.stderr)
        return 1
    print(f"Verified retry and completion responses for {session_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
