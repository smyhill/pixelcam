#include "../firmware/camera_bench/heart_rate_detector.h"

#include <charconv>
#include <iostream>
#include <string_view>

namespace {
bool threshold(std::string_view input, uint16_t maximum, uint16_t& value) {
  const auto result = std::from_chars(input.data(), input.data() + input.size(), value);
  return result.ec == std::errc{} && result.ptr == input.data() + input.size() &&
         value > 0 && value <= maximum;
}
}  // namespace

int main(int argc, char** argv) {
  HeartRateSensitivity sensitivity;
  if (argc != 1 && (argc != 3 || !threshold(argv[1], 300, sensitivity.minimumBpm) ||
                    !threshold(argv[2], 100, sensitivity.minimumPercent))) {
    return 1;
  }
  HeartRateDetector detector(sensitivity);
  std::cout << sensitivity.minimumBpm << ' ' << sensitivity.minimumPercent << '\n';
  char event;
  while (std::cin >> event) {
    if (event == 'b') {
      detector.breakContinuity();
      continue;
    }
    uint32_t at;
    uint16_t bpm;
    bool usable;
    if (event != 's' || !(std::cin >> at >> bpm >> usable)) {
      return 1;
    }
    const auto trigger = detector.sample(at, bpm, usable).trigger;
    if (trigger.bpm) {
      std::cout << trigger.atMs << ' ' << trigger.bpm << ' ' << trigger.baseline << '\n';
    }
  }
  return std::cin.eof() ? 0 : 1;
}
