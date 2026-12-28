#!/usr/bin/env python3
"""Log Polar H10 Heart Rate Service notifications or play a simulated trace."""

import argparse
import asyncio
from contextlib import suppress
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
from time import monotonic

from bleak import BleakClient, BleakScanner
from bleak.exc import BleakError

HEART_RATE_SERVICE = "0000180d-0000-1000-8000-00805f9b34fb"
HEART_RATE_MEASUREMENT = "00002a37-0000-1000-8000-00805f9b34fb"
MAX_SAMPLE_AGE = 3.0
FIELDS = (
    "timestamp_utc", "monotonic_s", "elapsed_s", "source", "event", "bpm",
    "contact", "rr_ms", "sample_age_s", "fresh", "advertisement_rssi_dbm", "note",
)
DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "heart-rate"


@dataclass(frozen=True)
class Measurement:
    bpm: int
    contact: bool | None
    rr_ms: tuple[float, ...]


def parse_measurement(packet):
    if not packet:
        raise ValueError("missing flags")
    flags = packet[0]
    rate_size = 2 if flags & 0x01 else 1
    rate_end = 1 + rate_size
    optional_start = rate_end + (2 if flags & 0x08 else 0)
    if len(packet) < optional_start:
        raise ValueError("truncated heart rate or energy field")

    bpm = int.from_bytes(packet[1:rate_end], "little")
    contact = bool(flags & 0x02) if flags & 0x04 else None
    rr = packet[optional_start:]
    if flags & 0x10:
        if not rr or len(rr) % 2:
            raise ValueError("missing or partial RR interval")
    elif rr:
        raise ValueError("unexpected bytes after heart rate measurement")
    return Measurement(
        bpm, contact,
        tuple(int.from_bytes(rr[i:i + 2], "little") * 1000 / 1024
              for i in range(0, len(rr), 2)),
    )


class HeartRateLog:
    def __init__(self, output, source, clock=monotonic):
        self.output = output
        self.writer = csv.DictWriter(output, fieldnames=FIELDS)
        self.writer.writeheader()
        self.source = source
        self.clock = clock
        self.start = clock()
        self.connected = False
        self.latest = None
        self.notifications = 0
        self.malformed = 0
        self.disconnects = 0
        self.snapshots = 0
        self.fresh_snapshots = 0

    def write(self, event, *, now=None, **fields):
        if now is None:
            now = self.clock()
        self.writer.writerow({
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "monotonic_s": f"{now:.6f}",
            "elapsed_s": f"{now - self.start:.3f}",
            "source": self.source,
            "event": event,
            **fields,
        })
        self.output.flush()

    def connect(self):
        self.connected = True
        self.latest = None
        self.write("connected")

    def disconnect(self):
        if self.connected:
            self.connected = False
            self.disconnects += 1
            self.write("disconnected")

    def notification(self, packet):
        if not self.connected:
            return
        now = self.clock()
        try:
            measurement = parse_measurement(packet)
        except ValueError as error:
            self.malformed += 1
            self.write("malformed", now=now, note=str(error))
            return
        self.latest = (now, measurement)
        self.notifications += 1
        self.write(
            "notification", now=now, bpm=measurement.bpm,
            contact=contact_label(measurement.contact),
            rr_ms="|".join(f"{value:.3f}" for value in measurement.rr_ms),
            sample_age_s="0.000",
        )

    def snapshot(self):
        now = self.clock()
        last_at, measurement = self.latest if self.latest else (None, None)
        age = now - last_at if last_at is not None else None
        fresh = (
            self.connected and age is not None and age <= MAX_SAMPLE_AGE
            and measurement.bpm > 0 and measurement.contact is not False
        )
        self.snapshots += 1
        self.fresh_snapshots += int(fresh)
        self.write(
            "snapshot", now=now,
            bpm=measurement.bpm if fresh else "",
            contact=contact_label(measurement.contact) if measurement and self.connected else "",
            sample_age_s=f"{age:.3f}" if age is not None else "",
            fresh="yes" if fresh else "no",
        )


def contact_label(contact):
    return {True: "yes", False: "no", None: "unknown"}[contact]


def is_h10(device, advertisement):
    name = advertisement.local_name or device.name or ""
    return name.casefold().startswith("polar h10")


async def scan_h10(seconds):
    advertisements = await BleakScanner.discover(timeout=seconds, return_adv=True)
    return [(device, adv) for device, adv in advertisements.values() if is_h10(device, adv)]


async def live_notifications(log, device):
    while True:
        disconnected = asyncio.Event()
        client = BleakClient(
            device, disconnected_callback=lambda _, event=disconnected: event.set(),
            timeout=8, services=[HEART_RATE_SERVICE],
        )
        try:
            async with client:
                log.connect()
                await asyncio.wait_for(
                    client.start_notify(
                        HEART_RATE_MEASUREMENT,
                        lambda _characteristic, packet: log.notification(packet),
                    ),
                    timeout=5,
                )
                await disconnected.wait()
                log.disconnect()
        except (BleakError, TimeoutError) as error:
            log.disconnect()
            log.write("connection_error", note=str(error) or type(error).__name__)
        await asyncio.sleep(1)


async def simulated_notifications(log):
    # GATT payload bytes travel through the same callback and parser as live packets.
    events = (
        (0.1, log.notification, (bytes.fromhex("16 48 55 03"),)),
        (1.1, log.notification, (bytes.fromhex("1f 4b 00 21 00 33 03 20 03"),)),
        (2.1, log.notification, (bytes.fromhex("04 4c"),)),
        (2.5, log.notification, (bytes.fromhex("10 4d 00"),)),
        (6.3, log.disconnect, ()),
        (7.1, log.connect, ()),
        (7.2, log.notification, (bytes.fromhex("10 50 00 03"),)),
        (8.2, log.notification, (bytes.fromhex("10 4e 0e 03"),)),
    )
    loop = asyncio.get_running_loop()
    start = loop.time()
    log.connect()
    for elapsed, action, args in events:
        await asyncio.sleep(max(0, start + elapsed - loop.time()))
        action(*args)


async def record(log, duration, producer):
    loop = asyncio.get_running_loop()
    start = loop.time()
    task = asyncio.create_task(producer)
    try:
        for second in range(1, duration + 1):
            await asyncio.sleep(max(0, start + second - loop.time()))
            if task.done():
                task.result()
            log.snapshot()
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


async def run(args):
    if args.simulate:
        source, selected = "simulated", None
    else:
        entries = await scan_h10(args.scan_seconds)
        if args.scan:
            for device, advertisement in entries:
                name = advertisement.local_name or device.name
                print(f"{device.address}  {name}  {advertisement.rssi} dBm (advertisement)")
            if not entries:
                print("No Polar H10 advertisements found.")
            return 0
        selected = next(
            (entry for entry in entries if entry[0].address.casefold() == args.device.casefold()),
            None,
        )
        if selected is None:
            raise ValueError("Selected Polar H10 was not found. Run --scan with the strap active.")
        source = "bluetooth"

    duration = args.duration or (9 if args.simulate else 15)
    filename = datetime.now(timezone.utc).strftime(f"{source}-%Y%m%dT%H%M%S-%fZ.csv")
    destination = args.output or DATA_DIR / filename
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(destination, "x", encoding="utf-8", newline="",
              opener=lambda path, flags: os.open(path, flags, 0o600)) as output:
        log = HeartRateLog(output, source)
        if args.note:
            log.write("annotation", note=args.note)
        if selected:
            device, advertisement = selected
            log.write("selected", advertisement_rssi_dbm=advertisement.rssi, note=device.address)
            producer = live_notifications(log, device)
        else:
            producer = simulated_notifications(log)
        print(f"Recording {source} data to {destination}", flush=True)
        try:
            await record(log, duration, producer)
        finally:
            log.write("recording_ended")

    print(
        f"{source}: {log.notifications} measurements, {log.malformed} malformed, "
        f"{log.disconnects} disconnects, {log.fresh_snapshots}/{log.snapshots} fresh snapshots"
    )
    if not args.simulate and not log.notifications:
        print("No live heart-rate measurements were received.", file=sys.stderr)
        return 1
    return 0


def positive_int(text):
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("provide a positive integer")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--simulate", action="store_true", help="Replay synthetic BLE packets.")
    mode.add_argument("--scan", action="store_true", help="List nearby Polar H10 advertisements.")
    mode.add_argument("--device", help="Connect to the Polar H10 ID shown by --scan.")
    parser.add_argument("--scan-seconds", type=positive_int, default=4)
    parser.add_argument("--duration", type=positive_int, help="Recording time in seconds.")
    parser.add_argument("--output", type=Path, help="Path to a new CSV file.")
    parser.add_argument("--note", help="Add an activity annotation to the CSV.")
    args = parser.parse_args()
    try:
        return asyncio.run(run(args))
    except (BleakError, OSError, ValueError) as error:
        print(f"Heart-rate logger: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
