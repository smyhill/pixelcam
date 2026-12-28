#pragma once

#include <cstddef>
#include <cstdint>

enum class HeartRateContact : uint8_t { unknown, detected, absent };

struct HeartRateMeasurement {
  uint16_t bpm = 0;
  HeartRateContact contact = HeartRateContact::unknown;
};

bool parseHeartRateMeasurement(const uint8_t *packet, size_t length,
                               HeartRateMeasurement &measurement);
