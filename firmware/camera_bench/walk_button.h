#pragma once

#include <cstdint>

class WalkButton {
 public:
  // A new gesture requires a stable release, including after power-on.
  bool update(bool pressed, uint32_t nowMs);

 private:
  bool initialized_ = false;
  bool armed_ = false;
  bool raw_ = false;
  bool stable_ = false;
  uint32_t changedAt_ = 0;
  uint32_t pressedAt_ = 0;
};
