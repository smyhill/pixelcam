#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

struct HeartRateTrigger {
  uint16_t bpm;
  uint16_t baseline;
  uint32_t atMs;
};

struct HeartRateDecision {
  bool accepted = false;
  HeartRateTrigger trigger{};
};

struct HeartRateSensitivity {
  uint16_t minimumBpm = 15;
  uint16_t minimumPercent = 30;
};

class HeartRateDetector {
 public:
  explicit HeartRateDetector(HeartRateSensitivity sensitivity = {}) : sensitivity_(sensitivity) {}

  HeartRateDecision sample(uint32_t atMs, uint16_t bpm, bool contact);
  void breakContinuity();

 private:
  struct Sample {
    uint32_t atMs;
    uint16_t bpm;
  };

  void expireBaseline(uint32_t atMs);
  void addBaseline(uint32_t atMs, uint16_t bpm);
  uint16_t baselineMedian() const;
  bool risesAbove(uint16_t bpm, uint16_t baseline) const;

  HeartRateSensitivity sensitivity_;
  std::array<Sample, 61> baseline_{};
  size_t first_ = 0;
  size_t count_ = 0;
  std::array<uint16_t, 3> recent_{};
  size_t recentCount_ = 0;
  size_t recentNext_ = 0;
  bool seenSample_ = false;
  uint32_t lastAt_ = 0;
  uint32_t lastValidAt_ = 0;
  bool trackingRise_ = false;
  uint32_t riseAt_ = 0;
  HeartRateTrigger latched_{};
};
