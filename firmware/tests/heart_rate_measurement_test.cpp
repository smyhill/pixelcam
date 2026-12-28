#include "../camera_bench/heart_rate_measurement.h"

#include <cassert>

int main() {
  HeartRateMeasurement sample;
  const uint8_t hr8[] = {0x16, 72, 0x55, 0x03};
  assert(parseHeartRateMeasurement(hr8, sizeof(hr8), sample));
  assert(sample.bpm == 72 && sample.contact == HeartRateContact::detected);

  const uint8_t hr16[] = {0x1f, 0x2c, 0x01, 0x20, 0x00, 0x00, 0x03, 0x00, 0x04};
  assert(parseHeartRateMeasurement(hr16, sizeof(hr16), sample));
  assert(sample.bpm == 300 && sample.contact == HeartRateContact::detected);

  const uint8_t noContact[] = {0x04, 76};
  assert(parseHeartRateMeasurement(noContact, sizeof(noContact), sample));
  assert(sample.bpm == 76 && sample.contact == HeartRateContact::absent);

  const uint8_t unknown[] = {0x02, 80};
  assert(parseHeartRateMeasurement(unknown, sizeof(unknown), sample));
  assert(sample.bpm == 80 && sample.contact == HeartRateContact::unknown);

  const uint8_t partialRr[] = {0x10, 80, 0x00};
  const uint8_t noEnergy[] = {0x08, 80};
  const uint8_t extra[] = {0x00, 80, 0x00};
  assert(!parseHeartRateMeasurement(partialRr, sizeof(partialRr), sample));
  assert(!parseHeartRateMeasurement(noEnergy, sizeof(noEnergy), sample));
  assert(!parseHeartRateMeasurement(extra, sizeof(extra), sample));
  assert(!parseHeartRateMeasurement(hr16, 2, sample));
  assert(!parseHeartRateMeasurement(nullptr, 0, sample));
}
