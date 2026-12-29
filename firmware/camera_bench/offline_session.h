#pragma once

#include <Arduino.h>
#include <optional>

#include "capture_clock.h"
#include "heart_rate_detector.h"

constexpr size_t kUuidSize = 37;
constexpr size_t kSessionPathSize = 112;

struct CaptureEvent {
  char id[kUuidSize]{};
  const HeartRateTrigger *heartRate = nullptr;
  bool simulated = false;
};

struct HeartRateTelemetry {
  const char *event;
  const char *contact = "";
  bool simulated = false;
  std::optional<uint16_t> bpm;
  std::optional<uint32_t> sampleAgeMs;
  std::optional<uint32_t> simulationAtMs;
  bool usable = false;
  bool triggered = false;
};

void makeUuid(char (&id)[kUuidSize]);
const char *captureBootId();
uint64_t captureUptimeMs();
CaptureClock &deviceCaptureClock();

class OfflineSession {
 public:
  bool recover();
  bool start(bool autoSync = false, bool testWalk = false);
  bool end();
  bool active() const { return id_[0] != '\0'; }
  bool autoSyncRequested() const { return autoSync_; }
  const char *lastCompleted() const { return lastCompleted_; }
  bool faulted() const { return faulted_; }
  void markFault() { faulted_ = true; }
  void printStatus() const;
  bool recordTelemetry(const HeartRateTelemetry &row);
  bool readTelemetry(const char *id, Stream &output) const;
  uint32_t offsetMs() const { return static_cast<uint32_t>(captureUptimeMs() - startedUptimeMs_); }
  void photoPath(const char *id, const char *extension, char (&path)[kSessionPathSize]) const;
  bool recordPhoto(const char *id, const CaptureEvent &event, unsigned int burstIndex,
                   uint32_t offset, size_t width, size_t height, size_t bytes);

 private:
  char id_[kUuidSize]{};
  char lastCompleted_[kUuidSize]{};
  uint64_t startedUptimeMs_ = 0;
  uint64_t startedUnixMs_ = 0;
  unsigned long photoCount_ = 0;
  unsigned long telemetryCount_ = 0;
  size_t telemetryBytes_ = 0;
  bool faulted_ = false;
  bool autoSync_ = false;
  bool testWalk_ = false;
};
