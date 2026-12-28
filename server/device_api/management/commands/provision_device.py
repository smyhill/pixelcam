from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from uuid import uuid4

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from device_api.models import Device


class Command(BaseCommand):
    help = "Create a local device and store its credential in ignored data/."

    def add_arguments(self, parser):
        parser.add_argument("name")
        parser.add_argument("filename", help="A new token filename inside data/.")

    def handle(self, *args, **options):
        name = options["name"].strip()
        filename = options["filename"]
        if not 1 <= len(name) <= 120 or Path(filename).name != filename:
            raise CommandError("Enter a device name and a plain filename.")
        device_id = uuid4()
        token = f"{device_id.hex}.{token_urlsafe(32)}"
        destination = settings.DATA_DIR / filename
        with transaction.atomic():
            Device.objects.create(
                id=device_id, name=name, token_digest=sha256(token.encode()).hexdigest()
            )
            try:
                with destination.open("x", encoding="ascii") as output:
                    output.write(token + "\n")
            except OSError as error:
                raise CommandError("Device token could not be created in data/.") from error
        self.stdout.write(self.style.SUCCESS(f"Provisioned {name}. Token saved in data/{filename}."))
