import signal
from threading import Event

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import OperationalError

from gallery.outbox import process_next_job


class Command(BaseCommand):
    help = "Process the Pixel Post outbox."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Drain available jobs and exit.")
        parser.add_argument("--poll-interval", type=int, default=2, help="Seconds to wait between idle polls.")

    def handle(self, *, once, poll_interval, **options):
        if poll_interval < 1:
            raise CommandError("The poll interval must be at least one second.")
        if once:
            count = 0
            while process_next_job(settings.PUBLIC_BASE_URL, include_live_sms=True, include_live_email=True):
                count += 1
            self.stdout.write(f"Processed {count} outbox entries.")
            return

        stop = Event()

        def request_stop(*_):
            stop.set()

        signals = (signal.SIGINT, signal.SIGTERM)
        previous = {sig: signal.signal(sig, request_stop) for sig in signals}
        self.stdout.write("Pixel Post worker started.")
        self.stdout.flush()
        try:
            while not stop.is_set():
                try:
                    if process_next_job(settings.PUBLIC_BASE_URL, include_live_sms=True, include_live_email=True):
                        continue
                except OperationalError:
                    self.stderr.write("Pixel Post could not access SQLite. The worker will retry.")
                stop.wait(poll_interval)
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)
            self.stdout.write("Pixel Post worker stopped.")
