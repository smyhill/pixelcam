#!/usr/bin/env python3
"""Compare photo burst thresholds on a recorded trace without using the camera."""

import argparse
import csv
from decimal import Decimal, InvalidOperation
from html import escape
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server.gallery.telemetry import COLUMNS, parse_telemetry  # noqa: E402

MAX_TRACE_BYTES = 2 * 1024 * 1024
DEFAULT_PROFILES = [("More sensitive", 10, 20), ("Less sensitive", 20, 40)]


def demo_trace():
    rows = [",".join(COLUMNS)]
    for second in range(141):
        bpm = 80
        if 34 <= second <= 40:
            bpm = 100
        elif 80 <= second <= 86:
            bpm = 108
        elif 126 <= second <= 132:
            bpm = 120
        contact = not 56 <= second <= 60
        if not contact:
            bpm = 150
        rows.append(f"{second * 1000},simulated,sample,,{bpm},{'yes' if contact else 'no'},,{second * 1000},{int(contact)},0")
    return ("\n".join(rows) + "\n").encode("ascii")


def read_logger_trace(text):
    reader = csv.DictReader(StringIO(text, newline=""), strict=True)
    required = {"elapsed_s", "source", "event", "bpm", "contact"}
    if not required.issubset(reader.fieldnames or ()):
        raise ValueError("Expected a Freenove telemetry CSV or a PixelCam Mac logger CSV.")
    commands = []
    source = None
    end = 0
    for row in reader:
        source = source or row["source"]
        if source not in {"simulated", "bluetooth"} or row["source"] != source:
            raise ValueError("The logger CSV must use a single recorded source.")
        elapsed_ms = Decimal(row["elapsed_s"]) * 1000
        if not elapsed_ms.is_finite() or not 0 <= elapsed_ms <= 2**32 - 1:
            raise ValueError("Invalid elapsed time in the logger CSV.")
        at = int(elapsed_ms)
        if end > at:
            raise ValueError("Logger timestamps must be ordered.")
        end = at
        if row["event"] == "notification":
            bpm = int(row["bpm"])
            usable = 0 < bpm <= 300 and row["contact"] in {"yes", "unknown"}
            commands.append(f"s {at} {bpm if usable else 0} {int(usable)}")
        elif row["event"] in {"disconnected", "connection_error", "malformed"}:
            commands.append("b")
    if not any(command.startswith("s ") for command in commands):
        raise ValueError("The logger CSV contains no notifications.")
    label = "Mac simulated trace" if source == "simulated" else "Mac Polar log"
    return label, commands, end, None


def trace_data(raw):
    text = raw.decode("ascii") if raw.startswith(b"offset_ms,") else raw.decode("utf-8-sig")
    if not text.startswith("offset_ms,"):
        return read_logger_trace(text)
    source, readings = parse_telemetry(text.encode("ascii"))
    commands = []
    for reading in readings:
        if reading.event == "sample" or (source == "simulated" and reading.event == "gap"):
            commands.append(f"s {reading.clock_ms} {reading.bpm or 0} {int(reading.usable)}")
        elif reading.event in {"disconnected", "connection_failed", "measurement_gap"}:
            commands.append("b")
    if not any(command.startswith("s ") for command in commands):
        raise ValueError("The Freenove CSV contains no samples.")
    label = "Freenove simulated trace" if source == "simulated" else "Freenove Polar telemetry"
    return label, commands, readings[-1].clock_ms, [reading.clock_ms for reading in readings if reading.triggered]


def replay(commands, profiles):
    compiler = ["c++"]
    if sys.platform == "darwin":
        sdk = Path(subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip())
        sdk_headers = sdk / "usr/include/c++/v1"
        compiler = ["xcrun", "clang++"]
        if sdk_headers.is_dir():
            compiler += ["-isystem", str(sdk_headers)]
    with TemporaryDirectory(prefix="pixelcam-replay-") as temporary:
        runner = Path(temporary) / "report-runner"
        subprocess.run([
            *compiler, "-std=c++17", "-O2", str(ROOT / "tools/heart_rate_report_runner.cpp"),
            str(ROOT / "firmware/camera_bench/heart_rate_detector.cpp"), "-o", str(runner),
        ], check=True)
        payload = "\n".join(commands) + "\n"
        for label, *thresholds in [("Current firmware",), *profiles]:
            result = subprocess.run([str(runner), *map(str, thresholds)], input=payload,
                                    capture_output=True, text=True, check=True)
            limits, *triggers = [tuple(map(int, line.split())) for line in result.stdout.splitlines()]
            yield label, limits, triggers


def profile_html(label, limits, triggers, duration):
    bpm, percent = limits
    title = escape(label)
    count = len(triggers)
    marks = "".join(f'<i style="left:{100 * at / max(duration, 1):.3f}%"></i>' for at, _, _ in triggers)
    rows = "".join(f"<tr><td>{at / 1000:.3f} s</td><td>{rate}</td><td>{baseline}</td></tr>"
                   for at, rate, baseline in triggers)
    details = (f'<table aria-label="{title} predicted bursts"><thead><tr><th>Elapsed time</th>'
               f'<th>Smoothed BPM</th><th>Baseline BPM</th></tr></thead><tbody>{rows}</tbody></table>') if rows else ""
    return (f'<section><h2>{title}</h2><p>Rise of at least {bpm} BPM and {percent}% · '
            f'{count} predicted burst{"" if count == 1 else "s"}</p>'
            f'<div class="timeline" aria-hidden="true">{marks}</div>{details}</section>')


def report_html(source, duration, profiles, recorded):
    if recorded is None:
        reference = ""
    else:
        times = ", ".join(f"{at / 1000:.3f} s" for at in recorded)
        reference = f"<p>Bursts recorded in the source CSV: {times or 'None'}.</p>"
    cards = "".join(profile_html(label, limits, triggers, duration) for label, limits, triggers in profiles)
    return f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PixelCam heart-rate replay</title>
<style>
body {{ max-width: 46rem; margin: 2rem auto; padding: 0 1rem; background: #f7f5ee; color: #253229; font: 1rem/1.5 system-ui,sans-serif; }}
h1,h2 {{ margin: 0; font: 500 2.2rem Georgia,serif; }} h2 {{ font-size: 1.45rem; }}
section {{ background: #fffcf6; border: 1px solid #dddcd1; border-radius: .65rem; padding: 1rem; margin: .8rem 0; }}
section p {{ margin: .4rem 0; }} .timeline {{ position: relative; height: 4px; background: #dce4da; margin: 1rem .3rem; }}
.timeline i {{ position: absolute; top: -3px; width: 10px; height: 10px; background: #335a43; border-radius: 50%; transform: translateX(-50%); }}
table {{ width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; text-align: left; }}
th,td {{ padding: .4rem .35rem; border-bottom: 1px solid #dddcd1; }}
</style>
<main>
<h1>Heart-rate replay</h1>
<p>{escape(source)} · {duration / 1000:.3f} seconds elapsed</p>
<p>Markers show where the detector would trigger a photo burst on the same trace. The replay keeps the firmware's warmup, smoothing, sustain time and cooldown.</p>
{reference}{cards}
</main></html>
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("csv", type=Path, nargs="?", help="A Freenove telemetry CSV or Mac logger CSV.")
    source.add_argument("--demo", action="store_true", help="Use a generated trace with known rises and contact loss.")
    parser.add_argument("--profile", action="append", nargs=3, metavar=("NAME", "BPM", "PERCENT"),
                        help="Compare custom thresholds with the current firmware defaults. Repeat for more profiles.")
    parser.add_argument("--output", type=Path, default=ROOT / "data/heart-rate/replay-report.html")
    args = parser.parse_args()
    try:
        if args.demo:
            raw = demo_trace()
        else:
            with args.csv.open("rb") as stream:
                raw = stream.read(MAX_TRACE_BYTES + 1)
            if len(raw) > MAX_TRACE_BYTES:
                raise ValueError("The trace exceeds the 2 MiB replay limit.")
        label, commands, duration, recorded = trace_data(raw)
        if args.demo:
            label, recorded = "Generated test trace", None
        alternatives = [(name, int(bpm), int(percent)) for name, bpm, percent in args.profile] if args.profile else DEFAULT_PROFILES
        if any(not name.strip() or not 1 <= bpm <= 300 or not 1 <= percent <= 100 for name, bpm, percent in alternatives):
            raise ValueError("Profiles need a name, 1–300 BPM, and a 1–100 percent rise.")
        profiles = list(replay(commands, alternatives))
        args.output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(args.output, "x", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)) as output:
            output.write(report_html(label, duration, profiles, recorded))
        for name, _, triggers in profiles:
            times = ", ".join(f"{at / 1000:.3f} s" for at, _, _ in triggers)
            print(f"{name}: {times or 'no predicted bursts'}")
        print(f"Report saved to {args.output}")
    except (OSError, ValueError, TypeError, InvalidOperation, csv.Error, subprocess.CalledProcessError) as error:
        print(f"Replay failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
