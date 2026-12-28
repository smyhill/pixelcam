#include "device_sync.h"

#include <Arduino.h>

#if __has_include("sync_config.local.h")
#include "sync_config.local.h"

#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <SD_MMC.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <esp_random.h>
#include <esp_sntp.h>
#include <mbedtls/sha256.h>
#include <sys/time.h>

#include <cinttypes>
#include <memory>

#include "offline_session.h"

namespace {
constexpr size_t kMaxJpegBytes = 3 * 1024 * 1024;
constexpr size_t kMaxTelemetryBytes = 512 * 1024;
constexpr uint32_t kNetworkWaitMs = 12000;
// lwIP can wait 15 seconds for a nonresponsive server after a startup delay of up to 5 seconds.
constexpr uint32_t kClockWaitMs = 27000;
constexpr uint32_t kHttpTimeoutMs = 8000;
constexpr uint8_t kRequestAttempts = 4;
constexpr uint32_t kInitialBackoffMs = 300;
constexpr time_t kEarliestValidClock = kEarliestCaptureUnixMs / 1000;
constexpr char kSessions[] = "/pixelcam/sessions";
constexpr uint32_t kAutoStartMs = 1500;
constexpr uint32_t kAutoJoinWindowMs = 8000;
constexpr uint32_t kFirstAutoRetryMs = 8000;
constexpr uint32_t kMaxAutoRetryMs = 60000;

struct AutomaticSync {
  String lastAttempted;
  String pending;
  uint32_t due = 0;
  uint32_t retryMs = kFirstAutoRetryMs;
  bool discover = true;
  bool joining = false;
};

AutomaticSync automaticSync;
bool clockSyncStarted = false;

bool homeWiFiConnected() {
  return WiFi.getMode() == WIFI_STA && WiFi.isConnected() && WiFi.SSID() == kSyncSsid;
}

void joinHomeWiFi() {
  clockSyncStarted = false;
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(false);
  WiFi.begin(kSyncSsid, kSyncPassword);
}

bool connectNetwork(bool acquireCaptureTime = false) {
  if (!homeWiFiConnected()) {
    Serial.println("SYNC joining Wi-Fi");
    joinHomeWiFi();
    if (WiFi.waitForConnectResult(kNetworkWaitMs) != WL_CONNECTED) {
      Serial.println("SYNC Wi-Fi connection unavailable");
      return false;
    }
    Serial.println("SYNC Wi-Fi connected");
  }
  if (time(nullptr) >= kEarliestValidClock &&
      (!acquireCaptureTime || deviceCaptureClock().synchronized())) {
    return true;
  }
  if (!clockSyncStarted) {
    configTime(0, 0, "pool.ntp.org", "time.apple.com");
    clockSyncStarted = true;
  }
  const uint32_t started = millis();
  while (millis() - started < kClockWaitMs && WiFi.isConnected()) {
    if (sntp_get_sync_status() == SNTP_SYNC_STATUS_COMPLETED) {
      timeval utc{};
      if (gettimeofday(&utc, nullptr) == 0 && utc.tv_sec >= kEarliestValidClock &&
          deviceCaptureClock().anchor(captureUptimeMs(), static_cast<uint64_t>(utc.tv_sec) * 1000 + utc.tv_usec / 1000)) {
        Serial.printf("SYNC clock ready after %" PRIu32 " ms\n", millis() - started);
        return true;
      }
    }
    delay(100);
  }
  if (time(nullptr) < kEarliestValidClock) {
    Serial.println("SYNC could not set the TLS clock");
    return false;
  }
  return true;
}

bool validId(const char *id) {
  if (!id || strlen(id) != 36) {
    return false;
  }
  for (size_t i = 0; i < 36; ++i) {
    const char ch = id[i];
    if (i == 8 || i == 13 || i == 18 || i == 23) {
      if (ch != '-') return false;
    } else if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) {
      return false;
    }
  }
  return true;
}

bool readJson(const String &path, JsonDocument &document) {
  File file = SD_MMC.open(path, FILE_READ);
  return file && !deserializeJson(document, file);
}

bool readCaptureTime(const String &path, uint64_t &unixMs) {
  JsonDocument stored;
  if (!readJson(path, stored) || !stored["started_at_unix_ms"].is<uint64_t>()) {
    return false;
  }
  unixMs = stored["started_at_unix_ms"].as<uint64_t>();
  return !unixMs || (unixMs >= kEarliestCaptureUnixMs && unixMs <= kLatestCaptureUnixMs);
}

bool resolveCaptureTime(const String &folder, const JsonDocument &manifest, uint64_t &unixMs) {
  if (!manifest["started_at"].isNull()) {
    return true;
  }
  const String path = folder + "/capture-time.json";
  if (SD_MMC.exists(path)) {
    return readCaptureTime(path, unixMs);
  }
  const uint64_t uptimeMs = manifest["start_uptime_ms"].as<uint64_t>();
  if (manifest["boot_id"] != captureBootId() || !manifest["start_uptime_ms"].is<uint64_t>() ||
      uptimeMs > captureUptimeMs()) {
    return true;
  }
  if (!deviceCaptureClock().synchronized() && !connectNetwork(true)) {
    return false;
  }
  unixMs = deviceCaptureClock().unixMsAt(uptimeMs);

  // Persist the answer, including unknown, before sending immutable metadata.
  const String temporary = folder + "/capture-time.tmp";
  File file = SD_MMC.open(temporary, FILE_WRITE);
  if (!file) {
    return false;
  }
  JsonDocument resolution;
  resolution["started_at_unix_ms"] = unixMs;
  const size_t written = serializeJson(resolution, file);
  file.flush();
  const bool saved = !file.getWriteError() && written == measureJson(resolution);
  file.close();
  uint64_t verified = 0;
  return saved && readCaptureTime(temporary, verified) && verified == unixMs && SD_MMC.rename(temporary, path);
}

bool setCaptureTimestamp(JsonDocument &document, const char *field, uint64_t unixMs) {
  char timestamp[kCaptureTimestampSize];
  if (!formatCaptureTimestamp(unixMs, timestamp)) {
    return false;
  }
  document[field] = String(timestamp);
  return true;
}

String sessionFolder(const char *id) {
  return String(kSessions) + "/" + id;
}

bool validReceipt(const String &path, const char *id) {
  File file = SD_MMC.open(path, FILE_READ);
  uint8_t receipt[37];
  return file && file.size() == sizeof(receipt) &&
         file.read(receipt, sizeof(receipt)) == sizeof(receipt) &&
         memcmp(receipt, id, 36) == 0 && receipt[36] == '\n';
}

bool saveReceipt(const String &folder, const char *id) {
  const String receipt = folder + "/sync.done";
  if (validReceipt(receipt, id)) {
    return true;
  }
  const String temporary = folder + "/sync.tmp";
  File file = SD_MMC.open(temporary, FILE_WRITE);
  if (!file) {
    return false;
  }
  const size_t written = file.printf("%s\n", id);
  file.flush();
  file.close();
  if (written != 37 || !validReceipt(temporary, id)) {
    return false;
  }
  if (SD_MMC.exists(receipt) && !SD_MMC.remove(receipt)) {
    return false;
  }
  return SD_MMC.rename(temporary, receipt);
}

String nextQueuedSession(const String &after) {
  File sessions = SD_MMC.open(kSessions);
  if (!sessions || !sessions.isDirectory()) {
    return {};
  }
  String first, next;
  for (File entry = sessions.openNextFile(); entry; entry = sessions.openNextFile()) {
    if (!entry.isDirectory() || !validId(entry.name())) {
      continue;
    }
    const String id(entry.name());
    const String folder = sessionFolder(id.c_str());
    if (validReceipt(folder + "/sync.done", id.c_str())) {
      continue;
    }
    JsonDocument manifest;
    if (!readJson(folder + "/manifest.json", manifest) || manifest["status"] != "complete" ||
        manifest["session_id"] != id || manifest["auto_sync"] != true) {
      continue;
    }
    if (first.isEmpty() || id < first) {
      first = id;
    }
    if (id > after && (next.isEmpty() || id < next)) {
      next = id;
    }
  }
  // A session that could not upload must not prevent trying other queued sessions.
  return next.isEmpty() ? first : next;
}

void advanceAutomaticSync(bool transferred) {
  automaticSync.lastAttempted = automaticSync.pending;
  automaticSync.pending = "";
  automaticSync.joining = false;
  automaticSync.discover = true;
  if (transferred) {
    automaticSync.retryMs = kFirstAutoRetryMs;
    automaticSync.due = millis() + kAutoStartMs;
  } else {
    automaticSync.due = millis() + automaticSync.retryMs;
    automaticSync.retryMs = min(automaticSync.retryMs * 2, kMaxAutoRetryMs);
  }
}

class SyncTransport {
 public:
  explicit SyncTransport(bool simulateDrop)
      : dropTelemetry_(simulateDrop), dropPhoto_(simulateDrop) {}

  bool request(const char *method, const String &path, const String &contentType,
               uint8_t *data, size_t size, const char *expectedStatus,
               const char *digest = nullptr) {
    for (uint8_t attempt = 0; attempt < kRequestAttempts; ++attempt) {
      if (attempt) {
        const uint32_t backoff = kInitialBackoffMs << (attempt - 1);
        Serial.printf("SYNC retry %s %s (%u/%u)\n", method, path.c_str(),
                      attempt + 1, kRequestAttempts);
        delay(backoff + esp_random() % 150);
      }
      if (!connectNetwork()) {
        continue;
      }
      WiFiClientSecure client;
      client.setCACert(kSyncCertificate);
      client.setHandshakeTimeout(kHttpTimeoutMs / 1000);
      HTTPClient http;
      http.setConnectTimeout(kHttpTimeoutMs);
      http.setTimeout(kHttpTimeoutMs);
      http.setReuse(false);
      if (!http.begin(client, String(kSyncOrigin) + path)) {
        return false;
      }
      http.addHeader("Authorization", String("Bearer ") + kSyncToken);
      http.addHeader("Content-Type", contentType);
      if (digest) {
        http.addHeader("X-Content-SHA256", digest);
      }
      const int status = http.sendRequest(method, data, size);
      String response;
      if (status == 200 || status == 201) {
        response = http.getString();
      }
      http.end();
      Serial.printf("SYNC %s %s HTTP %d\n", method, path.c_str(), status);
      if (status == 200 || status == 201) {
        JsonDocument result;
        if (deserializeJson(result, response)) {
          continue;  // The acknowledgement may have been cut short.
        }
        if (result["status"] != expectedStatus) {
          return false;
        }
        if (!consumeTestDrop(path)) {
          return true;
        }
        // The server accepted this upload. Deliberately discard the acknowledgement
        // and turn off only this station, so the next attempt must reconnect and retry.
        if (!WiFi.mode(WIFI_OFF) || WiFi.getMode() != WIFI_OFF) {
          Serial.println("SYNC TEST could not disconnect the Freenove");
          return false;
        }
        Serial.printf("SYNC TEST Wi-Fi dropped after %s %s\n", method, path.c_str());
      } else if (status >= 0 && status < 500 && status != 408 && status != 429) {
        return false;
      }
    }
    return false;
  }

 private:
  bool consumeTestDrop(const String &path) {
    if (dropTelemetry_ && path.endsWith("/telemetry/")) {
      dropTelemetry_ = false;
      return true;
    }
    if (dropPhoto_ && path == "/api/v1/captures/") {
      dropPhoto_ = false;
      return true;
    }
    return false;
  }

  bool dropTelemetry_;
  bool dropPhoto_;
};

bool postJson(SyncTransport &transport, const String &path, const JsonDocument &doc,
              const char *expectedStatus) {
  String payload;
  serializeJson(doc, payload);
  return transport.request("POST", path, "application/json",
                           reinterpret_cast<uint8_t *>(payload.begin()),
                           payload.length(), expectedStatus);
}

bool sha256Hex(const uint8_t *data, size_t size, char (&digest)[65]) {
  uint8_t bytes[32];
  if (mbedtls_sha256(data, size, bytes, 0) != 0) {
    return false;
  }
  for (size_t index = 0; index < sizeof(bytes); ++index) {
    snprintf(digest + index * 2, 3, "%02x", bytes[index]);
  }
  return true;
}

bool uploadPhoto(SyncTransport &transport, const String &folder, const char *id, uint64_t inferredStartMs) {
  if (!validId(id)) {
    return false;
  }
  const String base = folder + "/photos/" + id;
  JsonDocument metadata;
  if (!readJson(base + ".json", metadata)) {
    return false;
  }
  if (inferredStartMs && (!metadata["offset_ms"].is<uint32_t>() ||
      !setCaptureTimestamp(metadata, "captured_at", inferredStartMs + metadata["offset_ms"].as<uint32_t>()))) {
    return false;
  }
  File file = SD_MMC.open(base + ".jpg", FILE_READ);
  if (!file || file.size() == 0 || file.size() > kMaxJpegBytes) {
    return false;
  }

  // Hash the original bytes before constructing the multipart request.
  const size_t jpegSize = file.size();
  std::unique_ptr<uint8_t, decltype(&free)> jpeg(
      static_cast<uint8_t *>(ps_malloc(jpegSize)), free);
  if (!jpeg || file.read(jpeg.get(), jpegSize) != jpegSize) {
    return false;
  }
  file.close();

  char digest[65];
  if (!sha256Hex(jpeg.get(), jpegSize, digest)) {
    return false;
  }
  metadata["sha256"] = digest;

  constexpr char boundary[] = "PixelCam-Device-Upload-v1-7cfe24";
  String metadataJson;
  serializeJson(metadata, metadataJson);
  String header = String("--") + boundary +
                  "\r\nContent-Disposition: form-data; name=\"metadata\"\r\n\r\n";
  header += metadataJson;
  header += String("\r\n--") + boundary +
            "\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"image.jpg\""
            "\r\nContent-Type: image/jpeg\r\n\r\n";
  const String footer = String("\r\n--") + boundary + "--\r\n";
  const size_t length = header.length() + jpegSize + footer.length();
  std::unique_ptr<uint8_t, decltype(&free)> body(
      static_cast<uint8_t *>(ps_malloc(length)), free);
  if (!body) {
    return false;
  }
  memcpy(body.get(), header.c_str(), header.length());
  memcpy(body.get() + header.length(), jpeg.get(), jpegSize);
  memcpy(body.get() + header.length() + jpegSize, footer.c_str(), footer.length());
  jpeg.reset();
  return transport.request("POST", "/api/v1/captures/",
                           String("multipart/form-data; boundary=") + boundary,
                           body.get(), length, "stored");
}

bool uploadTelemetry(SyncTransport &transport, const String &folder, const String &sessionPath,
                     JsonDocument &manifest) {
  JsonObject telemetry = manifest["heart_rate_telemetry"].as<JsonObject>();
  if (!telemetry || telemetry["file"] != "heart-rate.csv" ||
      !telemetry["row_count"].is<unsigned long>() || telemetry["row_count"].as<unsigned long>() == 0) {
    return false;
  }
  File file = SD_MMC.open(folder + "/heart-rate.csv", FILE_READ);
  if (!file || !file.size() || file.size() > kMaxTelemetryBytes) {
    return false;
  }
  const size_t length = file.size();
  std::unique_ptr<uint8_t, decltype(&free)> body(static_cast<uint8_t *>(ps_malloc(length)), free);
  char digest[65];
  if (!body || file.read(body.get(), length) != length || !sha256Hex(body.get(), length, digest)) {
    return false;
  }
  file.close();
  if (!transport.request("PUT", sessionPath + "/telemetry/", "text/csv",
                         body.get(), length, "stored", digest)) {
    return false;
  }
  telemetry["sha256"] = String(digest);
  manifest["telemetry_expected"] = true;
  return true;
}

bool transferSession(SyncTransport &transport, const String &folder, const char *id,
                     JsonDocument &manifest, uint64_t inferredStartMs) {
  if (inferredStartMs && (!manifest["duration_ms"].is<uint32_t>() ||
      !setCaptureTimestamp(manifest, "started_at", inferredStartMs) ||
      !setCaptureTimestamp(manifest, "ended_at", inferredStartMs + manifest["duration_ms"].as<uint32_t>()))) {
    return false;
  }
  JsonDocument registration;
  registration["session_id"] = id;
  registration["started_at"] = manifest["started_at"];
  registration["firmware_version"] = "bench-sync-v1";
  if (!postJson(transport, "/api/v1/sessions/", registration, "registered")) {
    return false;
  }
  const String sessionPath = String("/api/v1/sessions/") + id;
  if (!manifest["heart_rate_telemetry"].isNull() &&
      !uploadTelemetry(transport, folder, sessionPath, manifest)) {
    Serial.println("ERROR could not sync the session telemetry");
    return false;
  }
  for (JsonVariantConst photo : manifest["expected_photo_ids"].as<JsonArrayConst>()) {
    if (!uploadPhoto(transport, folder, photo.as<const char *>(), inferredStartMs)) {
      return false;
    }
  }
  return postJson(transport, sessionPath + "/complete/", manifest, "complete");
}
}  // namespace

bool syncCompletedSession(const char *sessionId, bool simulateDrop) {
  if (!validId(sessionId)) {
    Serial.println("ERROR sync requires y <completed session UUID>");
    return false;
  }
  const String folder = sessionFolder(sessionId);
  JsonDocument manifest;
  if (!readJson(folder + "/manifest.json", manifest) || manifest["status"] != "complete" ||
      manifest["session_id"] != sessionId ||
      !manifest["expected_photo_ids"].is<JsonArray>() ||
      manifest["expected_photo_ids"].size() != manifest["expected_photo_count"].as<size_t>()) {
    Serial.println("ERROR sync requires a completed on-card manifest");
    return false;
  }

  WiFi.persistent(false);
  SyncTransport transport(simulateDrop);
  uint64_t inferredStartMs = 0;
  const bool transferred = resolveCaptureTime(folder, manifest, inferredStartMs) &&
                           transferSession(transport, folder, sessionId, manifest, inferredStartMs);
  WiFi.mode(WIFI_OFF);
  if (!transferred) {
    return false;
  }
  if (!saveReceipt(folder, sessionId)) {
    Serial.println("SYNC server acknowledged completion but could not save the microSD receipt");
    return false;
  }
  Serial.printf("SYNC complete %s\n", sessionId);
  return true;
}

void notifyAutomaticSync() {
  automaticSync.discover = true;
  automaticSync.due = millis() + kAutoStartMs;
}

void pauseAutomaticSync() {
  if (automaticSync.joining) {
    WiFi.mode(WIFI_OFF);
    automaticSync.joining = false;
    notifyAutomaticSync();
  }
}

const char *pollAutomaticSync() {
  if (automaticSync.joining) {
    if (homeWiFiConnected()) {
      Serial.printf("AUTO SYNC uploading %s\n", automaticSync.pending.c_str());
      const bool transferred = syncCompletedSession(automaticSync.pending.c_str());
      Serial.printf("AUTO SYNC %s %s\n", transferred ? "complete" : "deferred",
                    automaticSync.pending.c_str());
      advanceAutomaticSync(transferred);
      return transferred ? automaticSync.lastAttempted.c_str() : nullptr;
    } else if (static_cast<int32_t>(millis() - automaticSync.due) >= 0) {
      WiFi.mode(WIFI_OFF);
      Serial.println("AUTO SYNC waiting for configured Wi-Fi");
      advanceAutomaticSync(false);
    }
    return nullptr;
  }
  if (!automaticSync.discover || static_cast<int32_t>(millis() - automaticSync.due) < 0) {
    return nullptr;
  }
  automaticSync.pending = nextQueuedSession(automaticSync.lastAttempted);
  if (automaticSync.pending.isEmpty()) {
    automaticSync.discover = false;
    return nullptr;
  }
  Serial.printf("AUTO SYNC queued %s; joining configured Wi-Fi\n", automaticSync.pending.c_str());
  joinHomeWiFi();
  automaticSync.joining = true;
  automaticSync.due = millis() + kAutoJoinWindowMs;
  return nullptr;
}

#else
bool syncCompletedSession(const char *, bool) {
  Serial.println("ERROR sync is not provisioned; run tools/configure-sync and reflash");
  return false;
}

void notifyAutomaticSync() {}
const char *pollAutomaticSync() { return nullptr; }
void pauseAutomaticSync() {}
#endif
