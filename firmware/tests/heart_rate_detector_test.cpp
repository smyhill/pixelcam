#include "../camera_bench/heart_rate_detector.h"

#include <cassert>

namespace {
constexpr uint16_t kRest = 74;
constexpr uint16_t kRise = 108;

HeartRateDecision sample(HeartRateDetector &detector, uint32_t second,
                         uint16_t bpm, bool contact = true) {
  return detector.sample(second * 1000, bpm, contact);
}

void warmUp(HeartRateDetector &detector) {
  for (uint32_t second = 0; second <= 30; ++second) {
    const auto result = sample(detector, second, kRest);
    assert(result.accepted && !result.trigger.bpm);
  }
}

void testRiseAndRearming() {
  HeartRateDetector detector;
  warmUp(detector);
  assert(!sample(detector, 30, kRest).accepted);
  for (uint32_t second = 31; second < 34; ++second) {
    assert(!sample(detector, second, kRise).trigger.bpm);
  }
  const auto first = sample(detector, 34, kRise).trigger;
  assert(first.bpm == kRise && first.baseline == kRest && first.atMs == 34000);
  for (uint32_t second = 35; second <= 52; ++second) {
    assert(!sample(detector, second, kRise).trigger.bpm);
  }
  assert(!sample(detector, 53, kRest).trigger.bpm);
  assert(!sample(detector, 54, kRest).trigger.bpm);
  for (uint32_t second = 55; second < 58; ++second) {
    assert(!sample(detector, second, kRise).trigger.bpm);
  }
  assert(sample(detector, 58, kRise).trigger.bpm == kRise);
}

void testInsufficientWarmup() {
  HeartRateDetector detector;
  for (uint32_t second = 0; second < 20; ++second) {
    assert(!sample(detector, second, kRest).trigger.bpm);
  }
  for (uint32_t second = 20; second < 28; ++second) {
    assert(!sample(detector, second, kRise).trigger.bpm);
  }
}

void testMissingContactAndStaleSamples() {
  HeartRateDetector detector;
  warmUp(detector);
  assert(!sample(detector, 31, kRise).trigger.bpm);
  assert(!sample(detector, 32, kRise).trigger.bpm);
  assert(!sample(detector, 33, kRise, false).trigger.bpm);
  for (uint32_t second = 34; second <= 36; ++second) {
    assert(!sample(detector, second, kRise).trigger.bpm);
  }
  for (uint32_t second = 40; second < 44; ++second) {
    assert(!sample(detector, second, kRise).trigger.bpm);
  }
  assert(sample(detector, 44, kRise).trigger.bpm == kRise);
}
}  // namespace

int main() {
  testRiseAndRearming();
  testInsufficientWarmup();
  testMissingContactAndStaleSamples();
}
