import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction
from django.utils.dateparse import parse_datetime
from PIL import Image

from gallery.capture_dates import suggested_walk_title
from gallery.models import Album, Photo, TEST_WALK_TITLE
from gallery.outbox import queue_owner_review
from gallery.storage import MAX_JPEG_BYTES, jpeg_dimensions, sync_directory

PHOTO_FIELDS = ("id", "event_id", "offset_ms", "burst_index", "width", "height", "byte_count", "sha256")


def read_limited(path, limit):
    with path.open("rb") as source:
        payload = source.read(limit + 1)
    if len(payload) > limit:
        raise ValueError(f"{path.name} exceeds the size limit")
    return payload


def read_json(path):
    value = json.loads(read_limited(path, 1024 * 1024))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return value


def file_id(value):
    if not isinstance(value, str):
        raise ValueError("Expected a UUID string")
    parsed = UUID(value)
    if str(parsed) != value:
        raise ValueError("Expected a canonical UUID")
    return parsed


def integer(value, label, upper=2**32 - 1):
    if type(value) is not int or not 0 <= value <= upper:
        raise ValueError(f"Invalid {label}")
    return value


def parse_capture_time(value):
    if value is None:
        return None
    parsed = parse_datetime(value) if isinstance(value, str) else None
    if parsed is None or parsed.utcoffset() is None:
        raise ValueError("Invalid capture timestamp")
    return parsed.astimezone(timezone.utc)


def session_start(directory, manifest):
    started = parse_capture_time(manifest.get("started_at"))
    resolution = directory / "capture-time.json"
    if started is None and resolution.is_file():
        milliseconds = integer(read_json(resolution)["started_at_unix_ms"], "capture time", 253402300799999)
        if milliseconds:
            started = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=milliseconds)
    return started


def stage_photo(source, staging, album, photo_id, started):
    metadata = read_json(source / f"{photo_id}.json")
    if file_id(metadata["photo_id"]) != photo_id or file_id(metadata["session_id"]) != album.pk:
        raise ValueError(f"Photo or session ID differs in {photo_id}.json")
    if metadata["trigger_source"] != "manual":
        raise ValueError("This importer supports manual bench sessions")
    offset = integer(metadata["offset_ms"], "offset_ms", album.duration_ms)
    captured = parse_capture_time(metadata.get("captured_at"))
    if captured is None and started is not None:
        captured = started + timedelta(milliseconds=offset)
    burst_index = integer(metadata["burst_index"], "burst_index", 2)
    raw = read_limited(source / f"{photo_id}.jpg", MAX_JPEG_BYTES)
    width, height = jpeg_dimensions(raw)
    if (metadata["bytes"], metadata["width"], metadata["height"]) != (len(raw), width, height):
        raise ValueError(f"Size or dimensions differ for {photo_id}")

    photo = Photo(
        id=photo_id, album=album, event_id=file_id(metadata["event_id"]),
        offset_ms=offset, burst_index=burst_index, width=width, height=height,
        byte_count=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
        device_metadata={"captured_at": captured.isoformat()} if captured else None,
    )
    with (staging / photo.filename).open("xb") as destination:
        destination.write(raw)
        destination.flush()
        os.fsync(destination.fileno())
    return photo


def validate_private_files(directory, photos):
    names = {photo.filename for photo in photos}
    if {file.name for file in directory.iterdir()} != names:
        raise ValueError("Local photo directory differs from this session")
    for photo in photos:
        raw = read_limited(directory / photo.filename, MAX_JPEG_BYTES)
        if hashlib.sha256(raw).hexdigest() != photo.sha256:
            raise ValueError(f"Local image differs for {photo.pk}")


def install_album(album, photos, staging):
    target = album.photo_directory
    # The SQLite IMMEDIATE transaction serializes competing installs of an ID.
    with transaction.atomic():
        existing = Album.objects.filter(pk=album.pk).first()
        if existing is not None:
            stored = set(existing.photos.values_list(*PHOTO_FIELDS))
            expected = {tuple(getattr(photo, field) for field in PHOTO_FIELDS) for photo in photos}
            if (existing.duration_ms, existing.test_walk) != (album.duration_ms, album.test_walk) or stored != expected:
                raise ValueError("An album with this ID already has different metadata")
        if target.exists():
            validate_private_files(target, photos)
        else:
            sync_directory(staging)
            staging.rename(target)
            sync_directory(target.parent)
        if existing is None:
            album.save(force_insert=True)
            Photo.objects.bulk_create(photos)
            if photos:
                queue_owner_review(album)
        return existing is None


def import_session(directory, *, title=None):
    manifest = read_json(directory / "manifest.json")
    if type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1:
        raise ValueError("Expected a schema-version 1 session")
    if manifest.get("status") != "complete":
        raise ValueError("Expected a completed schema-version 1 session")
    if manifest.get("telemetry_expected") is not False:
        raise ValueError("This importer supports sessions without telemetry")
    test_walk = manifest.get("test_walk", False)
    if type(test_walk) is not bool:
        raise ValueError("Invalid test walk flag")
    values = manifest["expected_photo_ids"]
    if not isinstance(values, list):
        raise ValueError("expected_photo_ids must be an array")
    photo_ids = [file_id(value) for value in values]
    count = integer(manifest["expected_photo_count"], "expected_photo_count")
    if len(photo_ids) != count or len(set(photo_ids)) != count:
        raise ValueError("Manifest photo count or uniqueness check failed")
    source = directory / "photos"
    expected = {f"{photo_id}.{extension}" for photo_id in photo_ids for extension in ("jpg", "json")}
    if {file.name for file in source.iterdir() if file.suffix in {".jpg", ".json"}} != expected:
        raise ValueError("Photo files or metadata do not match the manifest")

    album = Album(
        id=file_id(manifest["session_id"]),
        duration_ms=integer(manifest["duration_ms"], "duration_ms"),
        test_walk=test_walk,
    )
    if title is not None:
        album.title = Album._meta.get_field("title").clean(title.strip(), album)
    settings.PRIVATE_PHOTOS.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".import-", dir=settings.PRIVATE_PHOTOS) as temporary:
        staging = Path(temporary)
        started = session_start(directory, manifest)
        photos = [stage_photo(source, staging, album, photo_id, started) for photo_id in photo_ids]
        if title is None:
            captured = started or min((stamp for photo in photos if (stamp := photo.captured_at)), default=None)
            album.title = TEST_WALK_TITLE if test_walk else suggested_walk_title(captured) or album.title
        created = install_album(album, photos, staging)
    return album.pk, count, created


class Command(BaseCommand):
    help = "Import a completed microSD session into the private local gallery."

    def add_arguments(self, parser):
        parser.add_argument("directory", type=Path)
        parser.add_argument("--title", help="Set the activity title on first import.")

    def handle(self, *args, **options):
        try:
            album_id, count, created = import_session(options["directory"], title=options["title"])
        except (OSError, ValueError, TypeError, KeyError, Image.DecompressionBombError,
                IntegrityError, ValidationError) as error:
            raise CommandError(f"Session import failed: {error}") from error
        action = "Imported" if created else "Already imported"
        self.stdout.write(self.style.SUCCESS(f"{action} {album_id} with {count} photos."))
