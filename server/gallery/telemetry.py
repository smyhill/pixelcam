"""Validation and display preparation for the Freenove's on-card CSV."""

from bisect import bisect_left
from collections import Counter, defaultdict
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


def burst_photos(source, triggers, photos):
    """Find the first accessible frame of each unambiguous capture event."""
    event_frames = {}
    trigger_source = "synthetic_hr" if source == "simulated" else "hr"
    for photo in photos:
        metadata = photo.device_metadata
        if isinstance(metadata, dict) and metadata.get("trigger_source") == trigger_source:
            event_frames.setdefault(photo.event_id, photo)

    if source == "simulated":
        by_clock = defaultdict(list)
        for photo in event_frames.values():
            clock = photo.device_metadata.get("simulation_at_ms")
            if type(clock) is int:
                by_clock[clock].append(photo.pk)
        matches = []
        for trigger in triggers:
            candidates = by_clock.get(trigger.clock_ms, ())
            matches.append(candidates[0] if len(candidates) == 1 else None)
        return matches

    # Live photos lack a virtual trigger clock. The board records the trigger
    # before taking its frames, so match within the interval before the next trigger.
    frames = sorted(event_frames.values(), key=lambda photo: photo.offset_ms)
    offsets = [photo.offset_ms for photo in frames]
    times = [trigger.offset_ms for trigger in triggers]
    counts = Counter(times)
    bounds = [bisect_left(offsets, time) for time in times] + [len(offsets)]
    return [frames[start].pk if end == start + 1 and counts[time] == 1 else None
            for time, start, end in zip(times, bounds, bounds[1:])]


def chart_data(source, readings, photos):
    values = [reading.bpm for reading in readings if reading.usable]
    plotted = [reading for reading in readings
               if reading.event in {"sample", "gap", "disconnected", "measurement_gap", "connection_failed"}]
    points = [[reading.clock_ms, reading.bpm if reading.usable else None, reading.triggered] for reading in plotted]
    triggers = [(index, reading) for index, reading in enumerate(plotted) if reading.triggered]
    photo_ids = burst_photos(source, [reading for _, reading in triggers], photos) if triggers else []
    bursts = [{"point": index, "seconds": reading.clock_ms / 1000, "photo_id": photo_id}
              for (index, reading), photo_id in zip(triggers, photo_ids)]
    return {
        "source": source,
        "row_count": len(readings),
        "minimum": min(values, default=None),
        "maximum": max(values, default=None),
        "bursts": bursts,
        "has_gaps": any(bpm is None for _, bpm, _ in points),
        "points": points,
    }
