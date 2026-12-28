#include "../camera_bench/capture_clock.h"

#include <cassert>
#include <cstring>

int main() {
  CaptureClock boot;
  assert(!boot.synchronized());
  assert(boot.unixMsAt(4500) == 0);
  assert(!boot.anchor(7500, 0));

  // A 3-second walk ends before the first synchronization in the same boot.
  const uint64_t homeUnixMs = kEarliestCaptureUnixMs + 12000;
  assert(boot.anchor(10500, homeUnixMs));
  const uint64_t walkStart = boot.unixMsAt(2500);
  assert(walkStart == kEarliestCaptureUnixMs + 4000);
  assert(boot.unixMsAt(5500) == walkStart + 3000);
  assert(boot.unixMsAt(11000) == homeUnixMs + 500);
  char timestamp[kCaptureTimestampSize];
  assert(formatCaptureTimestamp(walkStart + 700, timestamp));
  assert(strcmp(timestamp, "2025-01-01T00:00:04.700Z") == 0);

  CaptureClock rebooted;
  assert(rebooted.unixMsAt(2500) == 0);
  assert(!formatCaptureTimestamp(0, timestamp));
  assert(!formatCaptureTimestamp(kLatestCaptureUnixMs + 1, timestamp));
  assert(boot.anchor(7500, kEarliestCaptureUnixMs));
  assert(boot.unixMsAt(7499) == 0);
}
