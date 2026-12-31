from datetime import timezone as utc
import csv
from functools import wraps
from hashlib import file_digest, sha256
from hmac import compare_digest
import json
from math import isfinite
import os
import re
from tempfile import NamedTemporaryFile
from uuid import UUID

from django.core.cache import cache
from django.core.exceptions import BadRequest, RequestDataTooBig
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt
from PIL import Image

from gallery.capture_dates import suggested_walk_title
from gallery.models import Album, DEFAULT_ALBUM_TITLE, Photo, SessionTelemetry, TEST_WALK_TITLE
from gallery.outbox import queue_owner_review
from gallery.storage import MAX_JPEG_BYTES, jpeg_dimensions, sync_directory
from gallery.telemetry import MAX_TELEMETRY_BYTES, MAX_TELEMETRY_ROWS, parse_telemetry

from .models import Device, Transfer

JSON_LIMIT = 512 * 1024
UPLOAD_LIMIT = MAX_JPEG_BYTES + 16 * 1024
TOKEN_PATTERN = re.compile(r"([0-9a-f]{32})\.[A-Za-z0-9_-]{43}\Z")
DIGEST_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
RETRY_HEADER = re.compile(r"([0-9a-f-]{36}):([a-z]{1,12}):(-?[0-9]{1,3})\Z")


class ApiError(Exception):
    def __init__(self, code, status, **details):
        self.code, self.status, self.details = code, status, details


def bounded_rate(key, limit):
    cache.add(key, 0, 60)
    try:
        limited = cache.incr(key) > limit
    except ValueError:
        cache.add(key, 1, 60)
        limited = False
    if limited:
        raise ApiError("rate_limited", 429)


def authenticate(request):
    authorization = request.headers.get("Authorization", "")
    token = authorization.removeprefix("Bearer ")
    match = TOKEN_PATTERN.fullmatch(token) if authorization.startswith("Bearer ") else None
    if match:
        device = Device.objects.filter(pk=UUID(hex=match[1]), enabled=True).first()
        if device and compare_digest(device.token_digest, sha256(token.encode("ascii")).hexdigest()):
            bounded_rate(f"device:{device.pk}", 600)
            seen_at = timezone.now()
            Device.objects.filter(pk=device.pk).filter(
                Q(last_seen_at__isnull=True) | Q(last_seen_at__lt=seen_at),
            ).update(last_seen_at=seen_at)
            return device
    bounded_rate(f"device-auth:{request.META.get('REMOTE_ADDR')}", 30)
    raise ApiError("unauthorized", 401)


def retry_report(request):
    match = RETRY_HEADER.fullmatch(request.headers.get("X-PixelCam-Retry", ""))
    if not match:
        return None
    session, stage, raw_code = match.groups()
    code = int(raw_code)
    if stage not in Transfer.Stage.values or not (
        -102 <= code <= -100 or -11 <= code <= -1 or code in (408, 429) or 500 <= code <= 599
    ):
        return None
    try:
        return uuid_field(session), stage, code, timezone.now()
    except ValueError:
        return None


def record_retry(device, report):
    session, stage, code, received_at = report
    return Transfer.objects.filter(pk=session, device=device).filter(
        Q(last_retry_at__isnull=True) | Q(last_retry_at__lt=received_at),
    ).update(retry_stage=stage, retry_code=code, last_retry_at=received_at)


def endpoint(content_type, limit, *, method="POST"):
    def decorate(view):
        @csrf_exempt
        @wraps(view)
        def checked(request, *args, **kwargs):
            try:
                if not request.is_secure():
                    raise ApiError("https_required", 403)
                if request.method != method:
                    raise ApiError("method_not_allowed", 405)
                device = authenticate(request)
                if request.content_type != content_type:
                    raise ApiError("unsupported_content_type", 415)
                try:
                    length = int(request.META.get("CONTENT_LENGTH", ""))
                except ValueError as error:
                    raise ApiError("content_length_required", 411) from error
                if not 0 < length <= limit:
                    raise ApiError("request_size_invalid", 413)
                report = retry_report(request)
                recorded = report and record_retry(device, report)
                response, status = view(request, device, *args, **kwargs)
                if report and not recorded and status == 201:
                    # A successful registration can create the transfer named in the report.
                    record_retry(device, report)
            except ApiError as error:
                response, status = {"error": error.code, **error.details}, error.status
            except RequestDataTooBig:
                response, status = {"error": "request_size_invalid"}, 413
            except (BadRequest, KeyError, TypeError, ValueError, OverflowError):
                response, status = {"error": "invalid_payload"}, 400
            except OSError:
                response, status = {"error": "storage_error"}, 503
            result = JsonResponse(response, status=status)
            result["Cache-Control"] = "no-store"
            if status == 401:
                result["WWW-Authenticate"] = "Bearer"
            if status == 405:
                result["Allow"] = method
            return result

        return checked

    return decorate


def object_from_json(raw):
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError
    return payload


def uuid_field(value):
    parsed = UUID(value) if isinstance(value, str) else None
    if parsed is None or str(parsed) != value:
        raise ValueError
    return parsed


def integer(value, maximum=2**32 - 1):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError
    return value


def timestamp(value):
    if value is None:
        return None
    parsed = parse_datetime(value) if isinstance(value, str) else None
    if parsed is None or parsed.utcoffset() is None:
        raise ValueError
    return parsed.astimezone(utc.utc)


def optional_number(value, minimum, maximum):
    if value is None:
        return None
    if type(value) not in (int, float) or not isfinite(value) or not minimum <= value <= maximum:
        raise ValueError
    return value


def owned_transfer(device, session_id):
    transfer = Transfer.objects.select_related("album").filter(pk=session_id, device=device).first()
    if transfer is None:
        raise ApiError("session_not_found", 404)
    return transfer


def record_health(device, body):
    # Snapshots may change on retries and are independent of session identity.
    if "health" not in body:
        return
    health = body["health"]
    if not isinstance(health, dict):
        raise ValueError
    total = integer(health["sd_total_bytes"], 2**63 - 1)
    free = integer(health["sd_free_bytes"], total)
    signal = health.get("wifi_dbm")
    if not total or (signal is not None and (type(signal) is not int or not -127 <= signal <= -1)):
        raise ValueError
    Device.objects.filter(pk=device.pk).update(
        health_at=timezone.now(), sd_total_bytes=total, sd_free_bytes=free, wifi_dbm=signal,
    )


@endpoint("application/json", JSON_LIMIT)
def register_session(request, device):
    body = object_from_json(request.body)
    session_id = uuid_field(body["session_id"])
    started_at = timestamp(body["started_at"])
    firmware = body["firmware_version"]
    test_walk = body.get("test_walk", False)
    if not isinstance(firmware, str) or not 1 <= len(firmware) <= 64 or type(test_walk) is not bool:
        raise ValueError
    reply = {"status": "registered", "session_id": str(session_id)}
    if test_walk:
        reply["test_walk"] = True
    with transaction.atomic():
        transfer = Transfer.objects.select_related("album").filter(pk=session_id).first()
        if transfer is not None:
            if transfer.device_id != device.pk:
                raise ApiError("session_not_found", 404)
            if (transfer.started_at, transfer.firmware_version, transfer.album.test_walk) != (
                started_at, firmware, test_walk,
            ):
                raise ApiError("session_conflict", 409)
            record_health(device, body)
            transfer.record_activity()
            return reply, 200
        if Album.objects.filter(pk=session_id).exists():
            raise ApiError("session_conflict", 409)
        record_health(device, body)
        album = Album.objects.create(id=session_id, duration_ms=0, ready=False, test_walk=test_walk,
                                     title=TEST_WALK_TITLE if test_walk else DEFAULT_ALBUM_TITLE)
        accepted_at = timezone.now()
        Transfer.objects.create(
            album=album, device=device, started_at=started_at, firmware_version=firmware,
            last_activity_at=accepted_at, last_progress_at=accepted_at, progress_stage=Transfer.Stage.REGISTRATION,
        )
    return reply, 201


def validated_metadata(body):
    captured_at = timestamp(body.get("captured_at"))
    source = body["trigger_source"]
    digest = body["sha256"]
    if source not in ("hr", "manual", "synthetic_hr") or not DIGEST_PATTERN.fullmatch(digest):
        raise ValueError
    heart_rate = body.get("heart_rate_bpm")
    baseline = body.get("baseline_bpm")
    for value in (heart_rate, baseline):
        if value is not None and integer(value, 300) == 0:
            raise ValueError
    if source != "hr" and (heart_rate is not None or baseline is not None):
        raise ValueError
    metadata = {
        "session_id": str(uuid_field(body["session_id"])),
        "photo_id": str(uuid_field(body["photo_id"])),
        "event_id": str(uuid_field(body["event_id"])),
        "trigger_source": source,
        "offset_ms": integer(body["offset_ms"]),
        "burst_index": integer(body["burst_index"], 2),
        "captured_at": captured_at.isoformat() if captured_at else None,
        "heart_rate_bpm": heart_rate,
        "baseline_bpm": baseline,
        "motion_rms": optional_number(body.get("motion_rms"), 0, 1000),
        "sha256": digest,
    }
    if source == "synthetic_hr":
        simulated_hr = integer(body["simulated_heart_rate_bpm"], 300)
        simulated_baseline = integer(body["simulated_baseline_bpm"], 300)
        if not 0 < simulated_baseline < simulated_hr:
            raise ValueError
        metadata.update(
            simulated_heart_rate_bpm=simulated_hr,
            simulated_baseline_bpm=simulated_baseline,
            simulation_at_ms=integer(body["simulation_at_ms"]),
        )
    return metadata


def fingerprint(path):
    try:
        with path.open("rb") as photo:
            return file_digest(photo, "sha256").hexdigest()
    except FileNotFoundError:
        return None


def store_file(path, raw, digest):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    existing = fingerprint(path)
    if existing is not None:
        if existing != digest:
            raise ApiError("stored_file_conflict", 409)
        sync_directory(path.parent)
        sync_directory(path.parent.parent)
        return
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".upload-", delete=False) as staged:
            temporary = staged.name
            staged.write(raw)
            staged.flush()
            os.fsync(staged.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
        sync_directory(path.parent.parent)
    finally:
        if "temporary" in locals() and os.path.exists(temporary):
            os.unlink(temporary)


@endpoint("multipart/form-data", UPLOAD_LIMIT)
def capture(request, device):
    if len(request.POST.getlist("metadata")) != 1 or len(request.FILES.getlist("photo")) != 1:
        raise ValueError
    metadata = validated_metadata(object_from_json(request.POST["metadata"]))
    session_id = UUID(metadata["session_id"])
    photo_id = UUID(metadata["photo_id"])
    owned_transfer(device, session_id)
    raw = request.FILES["photo"].read(MAX_JPEG_BYTES + 1)
    digest = sha256(raw).hexdigest()
    if digest != metadata["sha256"]:
        raise ApiError("digest_mismatch", 400)
    try:
        width, height = jpeg_dimensions(raw)
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise ApiError("invalid_jpeg", 400) from error
    with transaction.atomic():
        transfer = owned_transfer(device, session_id)
        existing = Photo.objects.filter(pk=photo_id).first()
        if existing:
            if existing.album_id != session_id or existing.device_metadata != metadata:
                raise ApiError("photo_conflict", 409)
            store_file(existing.file_path, raw, digest)
            status = 200
        else:
            if transfer.completion is not None:
                raise ApiError("session_finalized", 409)
            photo = Photo(
                id=photo_id, album=transfer.album, event_id=UUID(metadata["event_id"]),
                offset_ms=metadata["offset_ms"], burst_index=metadata["burst_index"],
                width=width, height=height, byte_count=len(raw), sha256=digest,
                device_metadata=metadata,
            )
            store_file(photo.file_path, raw, digest)
            photo.save(force_insert=True)
            status = 201
        transfer.record_activity(Transfer.Stage.PHOTO if status == 201 else None)
    return {"status": "stored", "photo_id": str(photo_id)}, status


@endpoint("text/csv", MAX_TELEMETRY_BYTES, method="PUT")
def upload_telemetry(request, device, session_id):
    owned_transfer(device, session_id)
    raw = request.body
    digest = sha256(raw).hexdigest()
    if request.headers.get("X-Content-SHA256") != digest:
        raise ApiError("digest_mismatch", 400)
    try:
        _, readings = parse_telemetry(raw)
    except (ValueError, csv.Error) as error:
        raise ApiError("invalid_telemetry", 400) from error
    with transaction.atomic():
        transfer = owned_transfer(device, session_id)
        telemetry = SessionTelemetry.objects.filter(pk=session_id).first()
        if telemetry is not None and telemetry.sha256 != digest:
            raise ApiError("telemetry_conflict", 409)
        if transfer.completion is not None:
            expected = transfer.completion.get("heart_rate_telemetry", {})
            if expected.get("sha256") != digest or expected.get("row_count") != len(readings):
                raise ApiError("session_finalized", 409)
        created = telemetry is None
        if created:
            telemetry = SessionTelemetry(
                album=transfer.album, sha256=digest, row_count=len(readings),
                last_offset_ms=readings[-1].offset_ms,
            )
        store_file(telemetry.file_path, raw, digest)
        if created:
            telemetry.save(force_insert=True)
        transfer.record_activity(Transfer.Stage.TELEMETRY if created else None)
    return {"status": "stored", "row_count": len(readings)}, 201 if created else 200


@endpoint("application/json", JSON_LIMIT)
def complete_session(request, device, session_id):
    body = object_from_json(request.body)
    ended_at = timestamp(body["ended_at"])
    duration = integer(body["duration_ms"])
    values = body["expected_photo_ids"]
    if not isinstance(values, list):
        raise ValueError
    ids = {uuid_field(value) for value in values}
    if len(ids) != len(values) or len(ids) != integer(body["expected_photo_count"]):
        raise ValueError
    telemetry_expected = body["telemetry_expected"]
    test_walk = body.get("test_walk", False)
    if type(telemetry_expected) is not bool or type(test_walk) is not bool:
        raise ValueError
    manifest = {
        "ended_at": ended_at.isoformat() if ended_at else None,
        "duration_ms": duration,
        "expected_photo_ids": sorted(str(value) for value in ids),
        "expected_photo_count": len(ids),
        "telemetry_expected": telemetry_expected,
    }
    if test_walk:
        manifest["test_walk"] = True
    if telemetry_expected:
        metadata = body["heart_rate_telemetry"]
        digest = metadata["sha256"]
        count = integer(metadata["row_count"], MAX_TELEMETRY_ROWS)
        if not count or not DIGEST_PATTERN.fullmatch(digest):
            raise ValueError
        manifest["heart_rate_telemetry"] = {"sha256": digest, "row_count": count}
    with transaction.atomic():
        transfer = owned_transfer(device, session_id)
        if transfer.album.test_walk != test_walk:
            raise ApiError("test_walk_conflict", 409)
        if transfer.completion is not None and transfer.completion != manifest:
            raise ApiError("manifest_conflict", 409)
        if ended_at and transfer.started_at and ended_at < transfer.started_at:
            raise ValueError
        photos = {photo.pk: photo for photo in transfer.album.photos.all()}
        missing = ids - photos.keys()
        extra = photos.keys() - ids
        invalid = {uid for uid in ids & photos.keys()
                   if fingerprint(photos[uid].file_path) != photos[uid].sha256}
        if missing or extra or invalid:
            raise ApiError(
                "photo_set_conflict", 409,
                missing_photo_ids=sorted(map(str, missing)),
                extra_photo_ids=sorted(map(str, extra)),
                invalid_photo_ids=sorted(map(str, invalid)),
            )
        if any(photo.offset_ms > duration for photo in photos.values()):
            raise ValueError
        telemetry = SessionTelemetry.objects.filter(pk=session_id).first()
        if telemetry_expected:
            if telemetry is None:
                raise ApiError("telemetry_missing", 409)
            if (telemetry.sha256 != digest or telemetry.row_count != count
                    or telemetry.last_offset_ms > duration
                    or fingerprint(telemetry.file_path) != digest):
                raise ApiError("telemetry_manifest_conflict", 409)
        elif telemetry is not None:
            raise ApiError("telemetry_not_declared", 409)
        if transfer.completion is None:
            transfer.record_activity(Transfer.Stage.COMPLETION)
            transfer.completion = manifest
            transfer.save(update_fields=["completion"])
            transfer.album.duration_ms = duration
            transfer.album.ready = True
            if not test_walk and any(photo.device_metadata["trigger_source"] == "synthetic_hr"
                                     for photo in photos.values()):
                transfer.album.title = "Simulated heart-rate test"
            elif transfer.album.title == DEFAULT_ALBUM_TITLE:
                captured = transfer.started_at or min(
                    (stamp for photo in photos.values() if (stamp := photo.captured_at)), default=None,
                )
                transfer.album.title = suggested_walk_title(captured) or DEFAULT_ALBUM_TITLE
            transfer.album.save(update_fields=["duration_ms", "ready", "title"])
            if photos:
                queue_owner_review(transfer.album)
    return {"status": "complete", "session_id": str(session_id)}, 200
