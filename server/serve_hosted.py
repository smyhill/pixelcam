"""Start and supervise both processes sharing the hosted SQLite database."""

from contextlib import closing
import os
import signal
import sqlite3
import subprocess
import sys
from threading import Event
from time import monotonic

from django.conf import settings


def stop_children(children):
    for child in children:
        if child.poll() is None:
            child.terminate()
    deadline = monotonic() + 20
    for child in children:
        try:
            child.wait(timeout=max(0, deadline - monotonic()))
        except subprocess.TimeoutExpired:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()


def main():
    os.umask(0o077)
    data_dir = settings.DATA_DIR
    if not data_dir.is_absolute() or not data_dir.is_dir():
        raise SystemExit("The persistent data directory must exist before PixelCam starts.")
    with closing(sqlite3.connect(settings.DATABASES["default"]["NAME"])) as connection:
        journal_mode, = connection.execute("PRAGMA journal_mode=WAL").fetchone()
        if journal_mode != "wal":
            raise SystemExit("PixelCam requires WAL mode on the persistent SQLite disk.")

    stopping = Event()

    def request_stop(*_):
        stopping.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    manage = [sys.executable, "server/manage.py"]
    subprocess.run([*manage, "migrate", "--noinput"], check=True)
    if stopping.is_set():
        return 0

    bind_host = os.environ.get("PIXELCAM_BIND_HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "10000"))
    web = [sys.executable, "-m", "gunicorn", "--chdir", "server", "--bind", f"{bind_host}:{port}",
           "--workers", "1", "--threads", "4", "--graceful-timeout", "15", "--no-control-socket",
           "wsgi:application"]
    commands = {"gallery": web, "Pixel Post worker": [*manage, "run_pixel_post_worker"]}
    children = {}
    try:
        for name, command in commands.items():
            children[name] = subprocess.Popen(command, start_new_session=True)
        while not stopping.is_set():
            for name, child in children.items():
                if child.poll() is not None:
                    print(f"PixelCam {name} exited unexpectedly ({child.returncode}).", file=sys.stderr)
                    return 1
            stopping.wait(0.2)
        return 0
    finally:
        stop_children(children.values())


if __name__ == "__main__":
    sys.exit(main())
