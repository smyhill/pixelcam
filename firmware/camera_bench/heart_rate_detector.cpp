#include "heart_rate_detector.h"

#include <algorithm>

namespace {
constexpr uint32_t kBaselineWindowMs = 60000;
constexpr uint32_t kBaselineIntervalMs = 1000;
constexpr size_t kWarmupSamples = 31;  // At least 30 seconds between the first and last samples.
constexpr uint32_t kFreshGapMs = 3000;
constexpr uint32_t kSustainMs = 2000;
constexpr uint32_t kCooldownMs = 15000;

template <size_t Size>
uint16_t median(std::array<uint16_t, Size> values, size_t count) {
  std::sort(values.begin(), values.begin() + count);
  return static_cast<uint16_t>((values[(count - 1) / 2] + values[count / 2]) / 2);
}
}  // namespace

bool HeartRateDetector::risesAbove(uint16_t bpm, uint16_t baseline) const {
  return bpm >= static_cast<uint32_t>(baseline) + sensitivity_.minimumBpm &&
         100U * bpm >= (100U + sensitivity_.minimumPercent) * baseline;
}

void HeartRateDetector::expireBaseline(uint32_t atMs) {
  while (count_ && atMs - baseline_[first_].atMs > kBaselineWindowMs) {
    first_ = (first_ + 1) % baseline_.size();
    --count_;
  }
}

void HeartRateDetector::addBaseline(uint32_t atMs, uint16_t bpm) {
  if (count_ == baseline_.size() ||
      (count_ && atMs - baseline_[(first_ + count_ - 1) % baseline_.size()].atMs
                     < kBaselineIntervalMs)) {
    return;
  }
  baseline_[(first_ + count_) % baseline_.size()] = {atMs, bpm};
  ++count_;
}

uint16_t HeartRateDetector::baselineMedian() const {
  std::array<uint16_t, 61> readings{};
  for (size_t i = 0; i < count_; ++i) {
    readings[i] = baseline_[(first_ + i) % baseline_.size()].bpm;
  }
  return count_ ? median(readings, count_) : 0;
}

void HeartRateDetector::breakContinuity() {
  recentCount_ = 0;
  recentNext_ = 0;
  trackingRise_ = false;
}

HeartRateDecision HeartRateDetector::sample(uint32_t atMs, uint16_t bpm, bool contact) {
  if (seenSample_ && atMs <= lastAt_) {
    return {};
  }
  seenSample_ = true;
  lastAt_ = atMs;
  expireBaseline(atMs);
  HeartRateDecision decision{true, {}};

  if (!contact || bpm == 0 || atMs - lastValidAt_ > kFreshGapMs) {
    breakContinuity();
  }
  if (!contact || bpm == 0) {
    return decision;
  }

  lastValidAt_ = atMs;
  recent_[recentNext_] = bpm;
  recentNext_ = (recentNext_ + 1) % recent_.size();
  recentCount_ = std::min(recentCount_ + 1, recent_.size());
  const uint16_t smoothed = median(recent_, recentCount_);

  if (latched_.bpm) {
    if (atMs - latched_.atMs >= kCooldownMs &&
        100U * smoothed <= 115U * latched_.baseline) {
      latched_ = {};
    }
    return decision;
  }

  const uint16_t baseline = baselineMedian();
  const bool high = baseline && risesAbove(smoothed, baseline);
  if (count_ >= kWarmupSamples && recentCount_ == recent_.size() && high) {
    if (!trackingRise_) {
      trackingRise_ = true;
      riseAt_ = atMs;
    } else if (atMs - riseAt_ >= kSustainMs) {
      latched_ = {smoothed, baseline, atMs};
      decision.trigger = latched_;
      trackingRise_ = false;
    }
  } else {
    trackingRise_ = false;
    if (!high && (count_ < 3 || !risesAbove(bpm, baseline))) {
      addBaseline(atMs, bpm);
    }
  }
  return decision;
}
