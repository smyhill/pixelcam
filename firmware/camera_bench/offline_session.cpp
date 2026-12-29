#include "offline_session.h"

#include <SD_MMC.h>
#include <esp_random.h>
#include <esp_timer.h>
#include <inttypes.h>

namespace {
constexpr char kSessions[] = "/pixelcam/sessions";
constexpr char kTelemetryFile[] = "heart-rate.csv";
constexpr char kTelemetryHeader[] =
    "offset_ms,source,event,heart_rate_bpm,simulated_heart_rate_bpm,contact,"
    "sample_age_ms,simulation_at_ms,usable,triggered\n";

struct SessionTiming {
  uint64_t startedUptimeMs;
  uint64_t startedUnixMs;
  uint32_t durationMs;
};

void telemetryPath(const char *id, char (&path)[kSessionPathSize]) {
  snprintf(path, sizeof(path), "%s/%.36s/%s", kSessions, id, kTelemetryFile);
}

void formatNumber(std::optional<uint32_t> number, char (&text)[11]) {
  if (number) {
    snprintf(text, sizeof(text), "%" PRIu32, *number);
  } else {
    text[0] = '\0';
  }
}

bool validUuid(const char *id, size_t len) {
  if (len != kUuidSize - 1) {
    return false;
  }
  for (size_t i = 0; i < len; ++i) {
    const char ch = id[i];
    if (i == 8 || i == 13 || i == 18 || i == 23) {
      if (ch != '-') {
        return false;
      }
    } else if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) {
      return false;
    }
  }
  return true;
}

bool publish(File &file, const char *temporary, const char *destination, size_t expected) {
  file.flush();
  const bool written = !file.getWriteError() && expected > 0;
  file.close();
  File check = SD_MMC.open(temporary, FILE_READ);
  const bool verified = check && check.size() == expected;
  check.close();
  return written && verified && !SD_MMC.exists(destination) &&
         SD_MMC.rename(temporary, destination);
}

template <typename... Args>
bool append(File &file, size_t &written, const char *format, Args... args) {
  char line[448];
  const int length = snprintf(line, sizeof(line), format, args...);
  if (length < 0 || static_cast<size_t>(length) >= sizeof(line) ||
      file.write(reinterpret_cast<const uint8_t *>(line), length) != static_cast<size_t>(length)) {
    return false;
  }
  written += length;
  return true;
}

bool appendTimestamp(File &file, size_t &written, const char *field, uint64_t unixMs) {
  char timestamp[kCaptureTimestampSize];
  if (formatCaptureTimestamp(unixMs, timestamp)) {
    return append(file, written, ",\"%s\":\"%s\"", field, timestamp);
  }
  return append(file, written, ",\"%s\":null", field);
}

bool writeManifest(const char *directory, const char *id, const char *status,
                   const SessionTiming *timing, bool complete, unsigned long photoCount,
                   unsigned long telemetryCount = 0, bool autoSync = false, bool testWalk = false) {
  char temporary[kSessionPathSize];
  char destination[kSessionPathSize];
  snprintf(temporary, sizeof(temporary), "%s/manifest.tmp", directory);
  snprintf(destination, sizeof(destination), "%s/manifest.json", directory);
  File file = SD_MMC.open(temporary, FILE_WRITE);
  if (!file) {
    return false;
  }
  size_t written = 0;
  const uint64_t startedUnixMs = timing ? timing->startedUnixMs : 0;
  if (!append(file, written, "{\"schema_version\":1,\"session_id\":\"%s\",\"status\":\"%s\"", id, status) ||
      !appendTimestamp(file, written, "started_at", startedUnixMs) ||
      !appendTimestamp(file, written, "ended_at", startedUnixMs ? startedUnixMs + timing->durationMs : 0)) {
    return false;
  }
  if (timing ? !append(file, written, ",\"duration_ms\":%" PRIu32
                       ",\"boot_id\":\"%s\",\"start_uptime_ms\":%" PRIu64,
                       timing->durationMs, captureBootId(), timing->startedUptimeMs)
             : !append(file, written, ",\"duration_ms\":null")) {
    return false;
  }
  char telemetry[kSessionPathSize];
  telemetryPath(id, telemetry);
  if (SD_MMC.exists(telemetry)) {
    char count[16] = "null";
    if (complete) {
      snprintf(count, sizeof(count), "%lu", telemetryCount);
    }
    if (!append(file, written, ",\"heart_rate_telemetry\":{\"file\":\"%s\",\"row_count\":%s}",
                kTelemetryFile, count)) {
      return false;
    }
  }
  if (complete) {
    // Older firmware must not pick up a private test walk for automatic sync.
    if (autoSync && !testWalk && !append(file, written, ",\"auto_sync\":true")) {
      return false;
    }
    if (testWalk && !append(file, written, ",\"test_walk\":true")) {
      return false;
    }
    if (!append(file, written, ",\"expected_photo_count\":%lu,\"expected_photo_ids\":[",
                photoCount)) {
      return false;
    }
    char photosPath[kSessionPathSize];
    snprintf(photosPath, sizeof(photosPath), "%s/photos", directory);
    File photos = SD_MMC.open(photosPath);
    if (!photos || !photos.isDirectory()) {
      return false;
    }
    unsigned long counted = 0;
    for (File entry = photos.openNextFile(); entry; entry = photos.openNextFile()) {
      const char *name = entry.name();
      constexpr size_t idLength = kUuidSize - 1;
      if (entry.isDirectory() || strlen(name) != idLength + 5 ||
          strcmp(name + idLength, ".json") != 0 || !validUuid(name, idLength)) {
        continue;
      }
      char jpegPath[kSessionPathSize];
      snprintf(jpegPath, sizeof(jpegPath), "%s/%.36s/photos/%.*s.jpg", kSessions, id,
               static_cast<int>(idLength), name);
      if (!SD_MMC.exists(jpegPath) ||
          !append(file, written, "%s\"%.*s\"", counted ? "," : "",
                  static_cast<int>(idLength), name)) {
        return false;
      }
      ++counted;
    }
    if (counted != photoCount || !append(file, written, "],\"telemetry_expected\":false")) {
      return false;
    }
  }
  return append(file, written, "}\n") && publish(file, temporary, destination, written);
}
}  // namespace

void makeUuid(char (&id)[kUuidSize]) {
  uint8_t bytes[16];
  esp_fill_random(bytes, sizeof(bytes));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  constexpr char hex[] = "0123456789abcdef";
  char *out = id;
  for (size_t index = 0; index < sizeof(bytes); ++index) {
    if (index == 4 || index == 6 || index == 8 || index == 10) {
      *out++ = '-';
    }
    *out++ = hex[bytes[index] >> 4];
    *out++ = hex[bytes[index] & 0x0f];
  }
  *out = '\0';
}

const char *captureBootId() {
  static char id[kUuidSize]{};
  if (!id[0]) {
    makeUuid(id);
  }
  return id;
}

uint64_t captureUptimeMs() {
  return esp_timer_get_time() / 1000;
}

CaptureClock &deviceCaptureClock() {
  static CaptureClock clock;
  return clock;
}

bool OfflineSession::recover() {
  if (!SD_MMC.exists(kSessions) && !SD_MMC.mkdir(kSessions)) {
    return false;
  }
  File root = SD_MMC.open(kSessions);
  if (!root || !root.isDirectory()) {
    return false;
  }
  for (File entry = root.openNextFile(); entry; entry = root.openNextFile()) {
    const char *id = entry.name();
    if (!entry.isDirectory() || !validUuid(id, strlen(id))) {
      continue;
    }
    char directory[kSessionPathSize];
    char destination[kSessionPathSize];
    snprintf(directory, sizeof(directory), "%s/%s", kSessions, id);
    snprintf(destination, sizeof(destination), "%s/%s/manifest.json", kSessions, id);
    if (SD_MMC.exists(destination)) {
      continue;
    }
    if (!writeManifest(directory, id, "interrupted", nullptr, false, 0)) {
      return false;
    }
    Serial.printf("SESSION recovered %s as interrupted\n", id);
  }
  return true;
}

bool OfflineSession::start(bool autoSync, bool testWalk) {
  if (active()) {
    return false;
  }
  char id[kUuidSize];
  char directory[kSessionPathSize];
  do {
    makeUuid(id);
    snprintf(directory, sizeof(directory), "%s/%s", kSessions, id);
  } while (SD_MMC.exists(directory));
  if (!SD_MMC.mkdir(directory)) {
    return false;
  }
  char photos[kSessionPathSize];
  snprintf(photos, sizeof(photos), "%s/%s/photos", kSessions, id);
  if (!SD_MMC.mkdir(photos)) {
    return false;
  }
  // A UUID directory without a finalized manifest is treated as interrupted on reboot.
  memcpy(id_, id, sizeof(id_));
  startedUptimeMs_ = captureUptimeMs();
  startedUnixMs_ = deviceCaptureClock().unixMsAt(startedUptimeMs_);
  photoCount_ = 0;
  telemetryCount_ = 0;
  telemetryBytes_ = 0;
  faulted_ = false;
  autoSync_ = autoSync;
  testWalk_ = testWalk;
  Serial.printf("SESSION started %s\n", id_);
  if (testWalk_) {
    Serial.println("SESSION private test walk; notifications disabled");
  }
  return true;
}

bool OfflineSession::end() {
  if (!active()) {
    return false;
  }
  char directory[kSessionPathSize];
  snprintf(directory, sizeof(directory), "%s/%s", kSessions, id_);
  const SessionTiming timing{startedUptimeMs_, startedUnixMs_, offsetMs()};
  if (telemetryCount_) {
    char path[kSessionPathSize];
    telemetryPath(id_, path);
    File telemetry = SD_MMC.open(path, FILE_READ);
    if (!telemetry || telemetry.size() != telemetryBytes_) {
      Serial.println("ERROR heart-rate telemetry is missing or incomplete");
      markFault();
    }
  }
  const char *status = faulted_ ? "interrupted" : "complete";
  if (!writeManifest(directory, id_, status, &timing, !faulted_, photoCount_,
                     telemetryCount_, autoSync_, testWalk_)) {
    return false;
  }
  Serial.printf("SESSION %s %s photos=%lu\n", status, id_, photoCount_);
  if (!faulted_) {
    memcpy(lastCompleted_, id_, sizeof(lastCompleted_));
  }
  id_[0] = '\0';
  return true;
}

bool OfflineSession::recordTelemetry(const HeartRateTelemetry &row) {
  if (!active() || faulted_) {
    return false;
  }
  char path[kSessionPathSize];
  telemetryPath(id_, path);
  File file = SD_MMC.open(path, FILE_APPEND);
  if (!file || file.size() != telemetryBytes_) {
    return false;
  }
  size_t written = 0;
  if (!telemetryBytes_ && !append(file, written, "%s", kTelemetryHeader)) {
    return false;
  }
  char bpm[11], age[11], simulatedAt[11];
  formatNumber(row.bpm, bpm);
  formatNumber(row.sampleAgeMs, age);
  formatNumber(row.simulationAtMs, simulatedAt);
  const bool saved = append(
      file, written, "%" PRIu32 ",%s,%s,%s,%s,%s,%s,%s,%u,%u\n",
      offsetMs(), row.simulated ? "simulated" : "polar", row.event,
      row.simulated ? "" : bpm, row.simulated ? bpm : "", row.contact, age, simulatedAt,
      static_cast<unsigned int>(row.usable), static_cast<unsigned int>(row.triggered));
  file.flush();
  const bool flushed = !file.getWriteError();
  file.close();
  if (!saved || !flushed) {
    return false;
  }
  telemetryBytes_ += written;
  ++telemetryCount_;
  return true;
}

bool OfflineSession::readTelemetry(const char *id, Stream &output) const {
  if (active() || !validUuid(id, strlen(id))) {
    return false;
  }
  char path[kSessionPathSize];
  telemetryPath(id, path);
  File file = SD_MMC.open(path, FILE_READ);
  if (!file || file.isDirectory()) {
    return false;
  }
  size_t remaining = file.size();
  output.printf("TELEMETRY BEGIN %s bytes=%zu\n", id, remaining);
  uint8_t buffer[256];
  while (remaining) {
    const size_t read = file.read(buffer, min(remaining, sizeof(buffer)));
    if (!read || read > remaining || output.write(buffer, read) != read) {
      output.println();
      return false;
    }
    remaining -= read;
  }
  output.printf("\nTELEMETRY END %s\n", id);
  return true;
}

void OfflineSession::printStatus() const {
  if (active()) {
    Serial.printf("SESSION recording %s photos=%lu fault=%s\n",
                  id_, photoCount_, faulted_ ? "yes" : "no");
  } else {
    Serial.println("SESSION idle");
  }
}

void OfflineSession::photoPath(const char *id, const char *extension,
                               char (&path)[kSessionPathSize]) const {
  snprintf(path, sizeof(path), "%s/%s/photos/%s.%s", kSessions, id_, id, extension);
}

bool OfflineSession::recordPhoto(const char *id, const CaptureEvent &event, unsigned int burstIndex,
                                 uint32_t offset, size_t width, size_t height, size_t bytes) {
  char temporary[kSessionPathSize];
  char destination[kSessionPathSize];
  photoPath(id, "meta.tmp", temporary);
  photoPath(id, "json", destination);
  File file = SD_MMC.open(temporary, FILE_WRITE);
  if (!file) {
    return false;
  }
  size_t written = 0;
  const char *source = "manual";
  if (event.heartRate) {
    source = event.simulated ? "synthetic_hr" : "hr";
  }
  if (!append(file, written,
      "{\"session_id\":\"%s\",\"event_id\":\"%s\",\"photo_id\":\"%s\","
      "\"trigger_source\":\"%s\",\"offset_ms\":%" PRIu32 ",\"burst_index\":%u,"
      "\"width\":%zu,\"height\":%zu,\"bytes\":%zu",
      id_, event.id, id, source, offset, burstIndex, width, height, bytes) ||
      !appendTimestamp(file, written, "captured_at", startedUnixMs_ ? startedUnixMs_ + offset : 0)) {
    return false;
  }
  if (event.heartRate && !event.simulated) {
    if (!append(file, written, ",\"heart_rate_bpm\":%u,\"baseline_bpm\":%u",
                event.heartRate->bpm, event.heartRate->baseline)) {
      return false;
    }
  } else if (!append(file, written, ",\"heart_rate_bpm\":null,\"baseline_bpm\":null")) {
    return false;
  }
  if (event.heartRate && event.simulated && !append(file, written,
      ",\"simulated_heart_rate_bpm\":%u,\"simulated_baseline_bpm\":%u,"
      "\"simulation_at_ms\":%" PRIu32,
      event.heartRate->bpm, event.heartRate->baseline, event.heartRate->atMs)) {
    return false;
  }
  if (!append(file, written, "}\n") ||
      !publish(file, temporary, destination, written)) {
    return false;
  }
  ++photoCount_;
  return true;
}
