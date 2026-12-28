"""Validation and display preparation for the Freenove's on-card CSV."""

import csv
from dataclasses import dataclass
from io import StringIO

MAX_TELEMETRY_BYTES = 512 * 1024
MAX_TELEMETRY_ROWS = 10_000
COLUMNS = (
    "offset_ms", "source", "event", "heart_rate_bpm", "simulated_heart_rate_bpm",
    "contact", "sample_age_ms", "simulation_at_ms", "usable", "triggered",
)
POLAR_EVENTS = {
    "sample", "gap", "session_start", "connected", "disconnected",
    "connection_failed", "measurement_gap",
}


@dataclass(frozen=True)
class Reading:
    offset_ms: int
    event: str
    clock_ms: int
    bpm: int | None
    usable: bool
    triggered: bool


def quantity(value, maximum=2**32 - 1, *, optional=False):
    if optional and value == "":
        return None
    if not value or len(value) > 10 or not value.isdecimal():
        raise ValueError("Invalid telemetry number")
    number = int(value)
    if number > maximum:
        raise ValueError("Telemetry number out of range")
    return number


def parse_telemetry(raw):
    if not raw.endswith(b"\n") or len(raw) > MAX_TELEMETRY_BYTES:
        raise ValueError("Missing or oversized telemetry")
    reader = csv.reader(StringIO(raw.decode("ascii"), newline=""), strict=True)
    if next(reader, None) != list(COLUMNS):
        raise ValueError("Invalid telemetry header")

    readings = []
    source = None
    for row in reader:
        if len(row) != len(COLUMNS) or len(readings) >= MAX_TELEMETRY_ROWS:
            raise ValueError("Invalid telemetry row count or column count")
        offset, row_source, event, heart_rate, simulated, contact, age, simulated_at, usable, triggered = row
        if source is None:
            source = row_source
        if (row_source != source or source not in {"simulated", "polar"}
                or contact not in {"", "yes", "no", "unknown"}
                or usable not in {"0", "1"} or triggered not in {"0", "1"}):
            raise ValueError("Invalid telemetry source or flags")
        offset_ms = quantity(offset)
        if readings and readings[-1].offset_ms > offset_ms:
            raise ValueError("Telemetry offsets must be ordered")
        age_ms = quantity(age, optional=True)

        if source == "simulated":
            if heart_rate or age or event not in {"sample", "gap"}:
                raise ValueError("Invalid simulated reading")
            bpm = quantity(simulated, 300, optional=True)
            clock_ms = quantity(simulated_at)
            if readings and clock_ms <= readings[-1].clock_ms:
                raise ValueError("Simulated timestamps must increase")
        else:
            if simulated or simulated_at or event not in POLAR_EVENTS:
                raise ValueError("Invalid Polar reading")
            bpm = quantity(heart_rate, 65535, optional=True)
            clock_ms = offset_ms
            if event == "sample" and age_ms is None:
                raise ValueError("Polar samples require their age")

        if (event == "sample") != (bpm is not None):
            raise ValueError("BPM is required for samples only")
        if usable == "1" and (
            not bpm or bpm > 300 or contact == "no" or (age_ms is not None and age_ms > 3000)
        ):
            raise ValueError("Invalid usable sample")
        if triggered == "1" and usable != "1":
            raise ValueError("A trigger requires a usable sample")
        readings.append(Reading(offset_ms, event, clock_ms, bpm, usable == "1", triggered == "1"))
    if not readings:
        raise ValueError("No telemetry rows")
    return source, readings


def chart_data(source, readings):
    values = [reading.bpm for reading in readings if reading.usable]
    points = [
        [reading.clock_ms, reading.bpm if reading.usable else None, reading.triggered]
        for reading in readings
        if reading.event in {"sample", "gap", "disconnected", "measurement_gap", "connection_failed"}
    ]
    return {
        "source": source,
        "row_count": len(readings),
        "minimum": min(values, default=None),
        "maximum": max(values, default=None),
        "triggers": sum(reading.triggered for reading in readings),
        "points": points,
    }
