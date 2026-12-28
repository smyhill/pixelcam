import csv
from io import StringIO
import unittest

from log_heart_rate import HeartRateLog, Measurement, parse_measurement


class MeasurementTests(unittest.TestCase):
    def test_uint8_contact_and_rr(self):
        self.assertEqual(
            parse_measurement(bytes.fromhex("16 48 55 03")),
            Measurement(72, True, (833.0078125,)),
        )
        self.assertEqual(parse_measurement(bytes.fromhex("04 4c")), Measurement(76, False, ()))
        self.assertEqual(parse_measurement(bytes.fromhex("00 48")), Measurement(72, None, ()))

    def test_uint16_skips_energy_and_reads_multiple_intervals(self):
        self.assertEqual(
            parse_measurement(bytes.fromhex("1f 2c 01 21 00 00 03 00 04")),
            Measurement(300, True, (750.0, 1000.0)),
        )

    def test_rejects_truncation_and_unexpected_bytes(self):
        for packet in ("", "01 40", "08 48 01", "10 4d", "10 4d 00", "00 48 01"):
            with self.subTest(packet=packet), self.assertRaises(ValueError):
                parse_measurement(bytes.fromhex(packet))


class LoggerTests(unittest.TestCase):
    def test_sample_age_contact_and_disconnect_do_not_reuse_a_reading(self):
        now = 10.0
        output = StringIO()
        log = HeartRateLog(output, "simulated", clock=lambda: now)
        log.connect()
        log.notification(bytes.fromhex("16 48 55 03"))
        now = 13.0
        log.snapshot()
        now = 13.01
        log.snapshot()
        log.notification(bytes.fromhex("04 4c"))
        log.snapshot()
        log.notification(bytes.fromhex("10 4d 00"))
        log.disconnect()
        log.connect()
        log.snapshot()
        log.notification(bytes.fromhex("00 48"))
        log.snapshot()

        rows = list(csv.DictReader(StringIO(output.getvalue())))
        snapshots = [row for row in rows if row["event"] == "snapshot"]
        self.assertEqual([row["fresh"] for row in snapshots], ["yes", "no", "no", "no", "yes"])
        self.assertEqual([row["bpm"] for row in snapshots], ["72", "", "", "", "72"])
        self.assertEqual([row["sample_age_s"] for row in snapshots], ["3.000", "3.010", "0.000", "", "0.000"])
        self.assertEqual(log.disconnects, 1)
        self.assertEqual(log.malformed, 1)
        self.assertEqual(log.notifications, 3)
        self.assertTrue(all(row["source"] == "simulated" for row in rows))


if __name__ == "__main__":
    unittest.main()
