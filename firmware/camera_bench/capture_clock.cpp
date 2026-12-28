#include "capture_clock.h"

#include <cstdio>
#include <ctime>

bool CaptureClock::anchor(uint64_t uptimeMs, uint64_t unixMs) {
  if (unixMs < kEarliestCaptureUnixMs || unixMs > kLatestCaptureUnixMs) {
    return false;
  }
  uptimeMs_ = uptimeMs;
  unixMs_ = unixMs;
  return true;
}

uint64_t CaptureClock::unixMsAt(uint64_t uptimeMs) const {
  if (!synchronized()) {
    return 0;
  }
  if (uptimeMs < uptimeMs_) {
    const uint64_t elapsed = uptimeMs_ - uptimeMs;
    return elapsed <= unixMs_ - kEarliestCaptureUnixMs ? unixMs_ - elapsed : 0;
  }
  const uint64_t elapsed = uptimeMs - uptimeMs_;
  return elapsed <= kLatestCaptureUnixMs - unixMs_ ? unixMs_ + elapsed : 0;
}

bool formatCaptureTimestamp(uint64_t unixMs, char (&timestamp)[kCaptureTimestampSize]) {
  if (unixMs < kEarliestCaptureUnixMs || unixMs > kLatestCaptureUnixMs) {
    return false;
  }
  const time_t seconds = static_cast<time_t>(unixMs / 1000);
  tm utc{};
  if (!gmtime_r(&seconds, &utc) || strftime(timestamp, sizeof(timestamp), "%Y-%m-%dT%H:%M:%S", &utc) != 19) {
    return false;
  }
  snprintf(timestamp + 19, sizeof(timestamp) - 19, ".%03uZ", static_cast<unsigned int>(unixMs % 1000));
  return true;
}
