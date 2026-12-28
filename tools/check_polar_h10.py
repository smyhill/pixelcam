#!/usr/bin/env python3
"""Check a worn Polar H10 on the Freenove and read back its on-card CSV over USB."""

import argparse
import csv
from pathlib import Path
import re
import sys

from replay_heart_rate import Replay, open_board, write_private_csv

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "server"))
from gallery.telemetry import parse_telemetry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, help="Verified Freenove USB serial port.")
    parser.add_argument("--sensor-id", required=True, help="Hexadecimal ID printed on the H10.")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-fA-F]{6,8}", args.sensor_id):
        parser.error("Use the six- to eight-character hexadecimal H10 ID.")

    try:
        with open_board(args.port) as port:
            board = Replay(port)
            board.send("?", r"SESSION idle")
            board.expect(r"Commands: .*v 20-second Polar bench.*")
            board.send(f"p {args.sensor_id}", r"POLAR target saved")
            session_id = board.send("v", r"SESSION started ([a-f0-9-]{36})")[1]
            board.expect(rf"SESSION complete {session_id} photos=0", timeout=26)
            payload = board.read_telemetry(session_id)

        source, readings = parse_telemetry(payload)
        output = PROJECT / "data" / "heart-rate" / f"polar-bench-{session_id}.csv"
        write_private_csv(output, payload)
        usable = sum(row.usable for row in readings)
        gaps = sum(row.event in {"gap", "disconnected", "measurement_gap", "connection_failed"}
                   for row in readings)
        print(f"On-card CSV verified locally: {usable} usable samples, {gaps} gap or connection events.")
        if source != "polar" or any(row.triggered for row in readings):
            raise ValueError("Expected live Polar telemetry with no photo triggers.")
        if usable < 5 or not any(row.event == "connected" for row in readings):
            raise ValueError("The strap did not sustain a readable Bluetooth connection. The trace was kept locally.")
    except (OSError, ValueError, csv.Error) as error:
        print(f"Polar bench check failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
