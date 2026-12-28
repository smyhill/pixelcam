"""Stream a private gallery snapshot and restore it into a new directory."""

from contextlib import closing
from hashlib import file_digest, sha256
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tarfile
from tempfile import TemporaryDirectory
from uuid import UUID

from django.conf import settings
from django.db import connection

from .storage import MAX_JPEG_BYTES
from .telemetry import MAX_TELEMETRY_BYTES


COPY_BLOCK = 256 * 1024
DATABASE = "gallery.sqlite3"
MANIFEST = "backup.json"


def media_records(database):
    for album_id, photo_id, size, digest in database.execute(
        "SELECT album_id, id, byte_count, sha256 FROM gallery_photo ORDER BY album_id, id"
    ):
        yield f"photos/{UUID(album_id)}/{UUID(photo_id)}.jpg", size, MAX_JPEG_BYTES, digest
    for album_id, digest in database.execute("SELECT album_id, sha256 FROM gallery_sessiontelemetry ORDER BY album_id"):
        yield f"telemetry/{UUID(album_id)}.csv", None, MAX_TELEMETRY_BYTES, digest


def checked_media_size(actual, expected, limit):
    if not 0 < actual <= limit or (expected is not None and actual != expected):
        raise ValueError("A media file size does not match the gallery database.")
    return actual


def snapshot(destination):
    if connection.vendor != "sqlite":
        raise ValueError("PixelCam backups require SQLite.")
    connection.ensure_connection()
    with closing(sqlite3.connect(destination)) as backup:
        connection.connection.backup(backup, pages=128)
        backup.execute("PRAGMA journal_mode=DELETE")
        backup.execute("DELETE FROM django_session")
        backup.commit()
        backup.execute("VACUUM")


def tar_member(name, source, size):
    header = tarfile.TarInfo(name)
    header.size = size
    header.mode = 0o600
    yield header.tobuf(format=tarfile.USTAR_FORMAT)
    remaining = size
    while remaining:
        block = source.read(min(COPY_BLOCK, remaining))
        if not block:
            raise OSError("A backup file changed size during export.")
        yield block
        remaining -= len(block)
    padding = (-size) % tarfile.BLOCKSIZE
    if padding:
        yield bytes(padding)


class GalleryExport:
    def __init__(self, owner_id):
        self.temporary = TemporaryDirectory(prefix="pixelcam-export-")
        self.database = Path(self.temporary.name) / DATABASE
        try:
            snapshot(self.database)
            with self.database.open("rb") as source:
                self.manifest = json.dumps({
                    "version": 1, "owner_id": owner_id, "database_sha256": file_digest(source, "sha256").hexdigest(),
                }).encode("ascii")
            self.files = [(DATABASE, self.database, self.database.stat().st_size)]
            with closing(sqlite3.connect(f"{self.database.as_uri()}?mode=ro", uri=True)) as backup:
                for name, expected, limit, _ in media_records(backup):
                    kind, relative = name.split("/", 1)
                    root = settings.PRIVATE_PHOTOS if kind == "photos" else settings.PRIVATE_TELEMETRY
                    path = root / relative
                    size = checked_media_size(path.stat().st_size, expected, limit)
                    self.files.append((name, path, size))
        except BaseException:
            self.close()
            raise

    def __iter__(self):
        yield from tar_member(MANIFEST, BytesIO(self.manifest), len(self.manifest))
        for name, path, size in self.files:
            with path.open("rb") as source:
                yield from tar_member(name, source, size)
        yield bytes(2 * tarfile.BLOCKSIZE)

    def close(self):
        self.temporary.cleanup()


def checked_member(archive, member, name):
    if member is None or member.name != name or member.type != tarfile.REGTYPE:
        raise ValueError(f"Expected the regular archive member {name}.")
    return archive.extractfile(member)


def restore_file(source, destination, expected_digest):
    digest = sha256()
    with os.fdopen(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
        while block := source.read(COPY_BLOCK):
            output.write(block)
            digest.update(block)
    if digest.hexdigest() != expected_digest:
        raise ValueError(f"Checksum mismatch for {destination.name}.")


def restore_backup(archive_path, destination):
    destination.mkdir(mode=0o700)
    try:
        if archive_path.stat().st_size > shutil.disk_usage(destination).free:
            raise ValueError("There is not enough free space to restore this archive.")
        with tarfile.open(archive_path, "r|") as archive:
            manifest_file = checked_member(archive, archive.next(), MANIFEST)
            manifest = json.loads(manifest_file.read(1025))
            if not isinstance(manifest, dict) or manifest.get("version") != 1 or manifest_file.read(1):
                raise ValueError("Unsupported PixelCam backup manifest.")
            owner_id = manifest.get("owner_id")
            if type(owner_id) is not int or owner_id <= 0:
                raise ValueError("Invalid owner ID in the backup.")
            staged_database = destination / ".restoring.sqlite3"
            database_file = checked_member(archive, archive.next(), DATABASE)
            restore_file(database_file, staged_database, manifest.get("database_sha256"))
            with closing(sqlite3.connect(f"{staged_database.as_uri()}?mode=ro", uri=True)) as backup:
                if backup.execute("PRAGMA quick_check").fetchall() != [("ok",)] or backup.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("The backup database failed its integrity checks.")
                if not backup.execute(
                    "SELECT 1 FROM auth_user WHERE id=? AND is_active AND is_staff AND is_superuser", (owner_id,),
                ).fetchone():
                    raise ValueError("The backup does not contain the active owner account.")
                for name, expected, limit, digest in media_records(backup):
                    member = archive.next()
                    source = checked_member(archive, member, name)
                    checked_media_size(member.size, expected, limit)
                    path = destination / name
                    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    restore_file(source, path, digest)
            if archive.next() is not None:
                raise ValueError("The backup contains unexpected extra files.")
        (destination / ".owner-user-id").write_text(f"{owner_id}\n", encoding="ascii")
        staged_database.rename(destination / DATABASE)
    except BaseException:
        shutil.rmtree(destination)
        raise
