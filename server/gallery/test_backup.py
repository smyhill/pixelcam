from contextlib import closing
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import Client, TransactionTestCase
from django.urls import reverse
from PIL import Image

from .backup import restore_backup
from .models import Album, Photo, SessionTelemetry
from .telemetry import COLUMNS


class BackupTests(TransactionTestCase):
    def test_owner_export_restores_private_gallery_without_live_sessions(self):
        users = get_user_model().objects
        owner = users.create_superuser("owner")
        viewer = users.create_user("viewer")
        other_admin = users.create_superuser("other-admin")
        page, download = reverse("backups"), reverse("download_backup")
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.settings(PIXELCAM_OWNER_USER_ID=owner.pk, PRIVATE_PHOTOS=root / "photos",
                               PRIVATE_TELEMETRY=root / "telemetry"):
                album = Album.objects.create(id=uuid4(), title="Private review", duration_ms=1000)
                Album.objects.create(id=uuid4(), title="Shared walk", duration_ms=1000, published=True)
                buffer = BytesIO()
                Image.new("RGB", (40, 30), "green").save(buffer, "JPEG")
                jpeg = buffer.getvalue()
                photo = Photo.objects.create(
                    id=uuid4(), album=album, event_id=uuid4(), offset_ms=5, burst_index=0,
                    width=40, height=30, byte_count=len(jpeg), sha256=sha256(jpeg).hexdigest(), is_hidden=True,
                )
                photo.file_path.parent.mkdir(parents=True)
                photo.file_path.write_bytes(jpeg)
                csv = (",".join(COLUMNS) + "\n10,simulated,sample,,75,yes,,0,1,0\n").encode()
                telemetry = SessionTelemetry.objects.create(album=album, sha256=sha256(csv).hexdigest(), row_count=1,
                                                            last_offset_ms=10)
                telemetry.file_path.parent.mkdir()
                telemetry.file_path.write_bytes(csv)

                self.assertRedirects(self.client.get(page), f"/accounts/login/?next={page}")
                for user in (viewer, other_admin):
                    self.client.force_login(user)
                    self.assertEqual(self.client.get(page).status_code, 403)
                    self.assertEqual(self.client.post(download).status_code, 403)

                protected = Client(enforce_csrf_checks=True)
                protected.force_login(owner)
                self.assertContains(protected.get(page), "Download backup")
                self.assertEqual(protected.post(download).status_code, 403)
                headers = {"X-CSRFToken": protected.cookies["csrftoken"].value}
                archive = root / "backup.tar"
                with closing(protected.post(download, headers=headers)) as response:
                    self.assertEqual(response.status_code, 200)
                    self.assertIn("no-store", response["Cache-Control"])
                    with archive.open("wb") as output:
                        output.writelines(response.streaming_content)

                restored = root / "restored"
                restore_backup(archive, restored)
                self.assertEqual((restored / "photos" / str(album.pk) / photo.filename).read_bytes(), jpeg)
                self.assertEqual((restored / "telemetry" / telemetry.file_path.name).read_bytes(), csv)
                self.assertEqual((restored / ".owner-user-id").read_text().strip(), str(owner.pk))
                with closing(sqlite3.connect(restored / "gallery.sqlite3")) as database:
                    self.assertEqual(database.execute("SELECT COUNT(*) FROM django_session").fetchone(), (0,))
                    self.assertEqual(database.execute("SELECT is_hidden FROM gallery_photo").fetchone(), (1,))
                    self.assertEqual(database.execute("SELECT published FROM gallery_album ORDER BY title").fetchall(), [(0,), (1,)])

                with self.assertRaises(FileExistsError):
                    restore_backup(archive, restored)
                self.assertTrue((restored / "gallery.sqlite3").exists())
                photo.file_path.write_bytes(b"\0" * len(jpeg))
                corrupt = root / "corrupt.tar"
                with closing(protected.post(download, headers=headers)) as response:
                    with corrupt.open("wb") as output:
                        output.writelines(response.streaming_content)
                rejected = root / "rejected"
                with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
                    restore_backup(corrupt, rejected)
                self.assertFalse(rejected.exists())
