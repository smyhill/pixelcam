#!/usr/bin/env python3
"""Replay a synthetic resting trace and rise on the Freenove over USB serial."""

import argparse
import csv
from io import StringIO
import os
from pathlib import Path
import re
from statistics import median
import sys
from time import monotonic

from serial import Serial, SerialException


def open_board(port_path):
    port = Serial(port=None, baudrate=115200, timeout=0.25, write_timeout=2)
    port.port = port_path
    port.dtr = False
    port.rts = False
    port.open()
    return port


def write_private_csv(path, payload):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(path, "xb", opener=lambda path, flags: os.open(path, flags, 0o600)) as output:
        output.write(payload)


def baseline_from_csv(path):
    with path.open(newline="", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    if not rows or any(row.get("source") != "simulated" for row in rows):
        raise ValueError("Expected a CSV from log_heart_rate.py --simulate.")
    readings = [
        int(row["bpm"]) for row in rows
        if row["event"] == "notification" and row["contact"] != "no"
        and 0 < int(row["bpm"]) <= 300
    ]
    if len(readings) < 3:
        raise ValueError("The CSV needs at least three valid simulated readings.")
    return readings


class Replay:
    def __init__(self, port):
        self.port = port
        self.triggers = 0
        self.photos = 0
        self.sync_events = []

    def expect(self, pattern, timeout=10):
        until = monotonic() + timeout
        while monotonic() < until:
            line = self.port.readline().decode("utf-8", errors="replace").strip()
            if not line:
                continue
            if line.startswith("ERROR"):
                raise ValueError(line)
            if line.startswith("SYNTHETIC HR trigger"):
                self.triggers += 1
                print(line, flush=True)
            elif line.startswith("SAVED "):
                self.photos += 1
                print(line, flush=True)
            elif line.startswith(("SYNC ", "AUTO SYNC ")):
                self.sync_events.append(line)
                print(line, flush=True)
            match = re.fullmatch(pattern, line)
            if match:
                return match
        raise TimeoutError(f"Freenove did not report {pattern}.")

    def send(self, text, response, timeout=10):
        self.port.write((text + "\n").encode("ascii"))
        self.port.flush()
        return self.expect(response, timeout)

    def sample(self, second, bpm, contact="y"):
        at_ms = second * 1000
        self.send(f"h {at_ms} {bpm} {contact}", f"SYNTHETIC HR sample at_ms={at_ms}")

    def read_telemetry(self, session_id):
        header = self.send(f"t {session_id}", rf"TELEMETRY BEGIN {session_id} bytes=(\d+)")
        size = int(header[1])
        output = bytearray()
        deadline = monotonic() + max(10, size / 4000)
        while len(output) < size and monotonic() < deadline:
            output.extend(self.port.read(min(256, size - len(output))))
        if len(output) != size:
            raise TimeoutError("The telemetry download did not finish.")
        self.expect(rf"TELEMETRY END {session_id}")
        return bytes(output)

    def run(self, readings, sync, telemetry_output=None, drop_test=False, auto_sync=False):
        rest = int(median(readings))
        spike = min(300, max(rest + 20, (145 * rest + 99) // 100))
        if spike < rest + 15 or 100 * spike < 130 * rest:
            raise ValueError("The simulated baseline is too high for this rise fixture.")
        self.send("?", r"SESSION idle")
        start = "a" if auto_sync else "s"
        session_id = self.send(start, r"SESSION started ([a-f0-9-]{36})")[1]
        print(f"Session {session_id}: replaying simulated baseline then {spike} BPM.", flush=True)

        for second in range(31):
            self.sample(second, readings[second % len(readings)])
        self.sample(31, spike, contact="n")
        if self.triggers or self.photos:
            raise ValueError("The board triggered during baseline or lost contact.")
        for second in range(32, 54):
            self.sample(second, spike)
        if (self.triggers, self.photos) != (1, 3):
            raise ValueError(f"Expected one trigger and three photos; got {self.triggers} and {self.photos}.")
        self.send("e", rf"SESSION complete {session_id} photos=3")
        print("Verified one three-photo burst with no repeat during sustained high BPM.", flush=True)
        if telemetry_output is not None:
            payload = self.read_telemetry(session_id)
            rows = list(csv.DictReader(StringIO(payload.decode("ascii"))))
            if ([int(row["simulation_at_ms"]) for row in rows] != list(range(0, 54000, 1000))
                    or any(row["source"] != "simulated" or row["heart_rate_bpm"] for row in rows)
                    or rows[31]["usable"] != "0"
                    or sum(row["triggered"] == "1" for row in rows) != 1):
                raise ValueError("Card telemetry differs from the simulated trace.")
            write_private_csv(telemetry_output, payload)
            print(f"Verified {len(rows)} on-card telemetry rows: {telemetry_output}", flush=True)
        if auto_sync:
            self.expect(rf"AUTO SYNC complete {session_id}", timeout=100)
            print("Verified automatic upload after ending the simulated walk.", flush=True)
        if sync:
            command = "y!" if drop_test else "y"
            self.send(f"{command} {session_id}", rf"SYNC complete {session_id}", timeout=90)
            if drop_test:
                telemetry = f"/api/v1/sessions/{session_id}/telemetry/"
                expected = {
                    f"SYNC TEST Wi-Fi dropped after PUT {telemetry}",
                    "SYNC TEST Wi-Fi dropped after POST /api/v1/captures/",
                    f"SYNC PUT {telemetry} HTTP 200",
                    "SYNC POST /api/v1/captures/ HTTP 200",
                }
                if not expected.issubset(self.sync_events) or self.sync_events.count("SYNC Wi-Fi connected") < 3:
                    raise ValueError("The device did not reconnect and retry both uploads.")
                print("Verified automatic Wi-Fi reconnect and idempotent telemetry and photo retries.", flush=True)
            print("Synced the synthetic test session to the private local gallery.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path, help="CSV produced by log_heart_rate.py --simulate.")
    parser.add_argument("--port", required=True, help="The Freenove's verified USB serial port.")
    sync_mode = parser.add_mutually_exclusive_group()
    sync_mode.add_argument("--sync", action="store_true", help="Request a manual sync.")
    sync_mode.add_argument("--auto-sync", action="store_true", help="End a queued walk without sending y.")
    parser.add_argument("--drop-test", action="store_true", help="Force Wi-Fi drops during bench sync.")
    parser.add_argument("--telemetry-output", type=Path, help="Read back the card CSV to a new local file.")
    args = parser.parse_args()
    if args.drop_test and not args.sync:
        parser.error("--drop-test requires --sync")
    try:
        readings = baseline_from_csv(args.csv)
        with open_board(args.port) as port:
            Replay(port).run(readings, args.sync, args.telemetry_output, args.drop_test, args.auto_sync)
    except (OSError, ValueError, KeyError, SerialException) as error:
        print(f"Replay failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
