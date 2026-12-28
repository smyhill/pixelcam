#pragma once

#include <Arduino.h>

#include "heart_rate_detector.h"

constexpr size_t kUuidSize = 37;
constexpr size_t kSessionPathSize = 112;

struct CaptureEvent {
  char id[kUuidSize]{};
  const HeartRateTrigger *heartRate = nullptr;
  bool simulated = false;
};

void makeUuid(char (&id)[kUuidSize]);

class OfflineSession {
 public:
  bool recover();
  bool start();
  bool end();
  bool active() const { return id_[0] != '\0'; }
  const char *lastCompleted() const { return lastCompleted_; }
  bool faulted() const { return faulted_; }
  void markFault() { faulted_ = true; }
  void printStatus() const;
  uint32_t offsetMs() const { return millis() - startedAt_; }
  void photoPath(const char *id, const char *extension, char (&path)[kSessionPathSize]) const;
  bool recordPhoto(const char *id, const CaptureEvent &event, unsigned int burstIndex,
                   uint32_t offset, size_t width, size_t height, size_t bytes);

 private:
  char id_[kUuidSize]{};
  char lastCompleted_[kUuidSize]{};
  uint32_t startedAt_ = 0;
  unsigned long photoCount_ = 0;
  bool faulted_ = false;
};
