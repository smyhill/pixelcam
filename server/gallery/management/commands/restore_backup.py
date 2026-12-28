from pathlib import Path
import sqlite3
import tarfile

from django.core.management.base import BaseCommand, CommandError

from gallery.backup import restore_backup


class Command(BaseCommand):
    help = "Restore a PixelCam backup into a new local data directory."

    def add_arguments(self, parser):
        parser.add_argument("archive", type=Path)
        parser.add_argument("destination", type=Path)

    def handle(self, *args, **options):
        destination = options["destination"].expanduser().absolute()
        try:
            restore_backup(options["archive"].expanduser(), destination)
        except FileExistsError as error:
            raise CommandError("The restore destination must be a new directory.") from error
        except (OSError, ValueError, sqlite3.Error, tarfile.TarError) as error:
            raise CommandError(f"Backup restore failed: {error}") from error
        self.stdout.write(self.style.SUCCESS(f"Restored the gallery to {destination}."))
