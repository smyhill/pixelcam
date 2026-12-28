#include "heart_rate_measurement.h"

bool parseHeartRateMeasurement(const uint8_t *packet, size_t length,
                               HeartRateMeasurement &measurement) {
  if (!packet || length < 2) {
    return false;
  }
  const uint8_t flags = packet[0];
  const bool wideBpm = flags & 0x01;
  const size_t minimum = 1 + (wideBpm ? 2 : 1) + ((flags & 0x08) ? 2 : 0);
  if (length < minimum) {
    return false;
  }
  const size_t rrBytes = length - minimum;
  if ((flags & 0x10) ? rrBytes == 0 || rrBytes % 2 != 0 : rrBytes != 0) {
    return false;
  }

  measurement.bpm = packet[1];
  if (wideBpm) {
    measurement.bpm |= static_cast<uint16_t>(packet[2]) << 8;
  }
  measurement.contact = HeartRateContact::unknown;
  if (flags & 0x04) {
    measurement.contact = (flags & 0x02) ? HeartRateContact::detected : HeartRateContact::absent;
  }
  return true;
}
