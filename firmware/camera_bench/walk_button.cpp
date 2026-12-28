#include "walk_button.h"

namespace {
constexpr uint32_t kDebounceMs = 35;
constexpr uint32_t kWalkHoldMs = 900;
}  // namespace

bool WalkButton::update(bool pressed, uint32_t nowMs) {
  if (!initialized_) {
    initialized_ = true;
    raw_ = stable_ = pressed;
    changedAt_ = nowMs;
  } else if (raw_ != pressed) {
    raw_ = pressed;
    changedAt_ = nowMs;
  }
  if (nowMs - changedAt_ < kDebounceMs) {
    return false;
  }
  if (stable_ == raw_) {
    if (!stable_) {
      armed_ = true;
    }
    return false;
  }
  stable_ = raw_;
  if (stable_) {
    pressedAt_ = nowMs;
    return false;
  }
  const bool trigger = armed_ && nowMs - pressedAt_ >= kWalkHoldMs;
  armed_ = true;
  return trigger;
}
