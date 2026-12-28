#pragma once

#include <cstdint>

constexpr uint64_t kEarliestCaptureUnixMs = 1735689600000;  // 2025-01-01 UTC.
constexpr uint64_t kLatestCaptureUnixMs = 253402300799999;  // Last millisecond in 9999.
constexpr unsigned int kCaptureTimestampSize = 25;

class CaptureClock {
 public:
  bool anchor(uint64_t uptimeMs, uint64_t unixMs);
  bool synchronized() const { return unixMs_ != 0; }
  uint64_t unixMsAt(uint64_t uptimeMs) const;

 private:
  uint64_t uptimeMs_ = 0;
  uint64_t unixMs_ = 0;
};

bool formatCaptureTimestamp(uint64_t unixMs, char (&timestamp)[kCaptureTimestampSize]);
