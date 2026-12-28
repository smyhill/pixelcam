from types import SimpleNamespace
from uuid import uuid4

from django.test import SimpleTestCase

from .telemetry import Reading, chart_data


class TimelineTests(SimpleTestCase):
    def test_polar_triggers_use_unique_heart_rate_events_within_each_trigger_interval(self):
        def frame(offset, event=None, source="hr"):
            return SimpleNamespace(pk=uuid4(), event_id=event or uuid4(), offset_ms=offset,
                                   device_metadata={"trigger_source": source})

        frames = [frame(510, source="manual"), frame(1020), frame(3200), frame(3400)]
        frames.append(frame(1500, event=frames[1].event_id))
        triggers = [Reading(time, "sample", time, 112, True, True) for time in (500, 1000, 3000, 3000)]
        chart = chart_data("polar", triggers, frames)

        self.assertEqual([burst["point"] for burst in chart["bursts"]], [0, 1, 2, 3])
        self.assertEqual([burst["photo_id"] for burst in chart["bursts"]], [None, frames[1].pk, None, None])
