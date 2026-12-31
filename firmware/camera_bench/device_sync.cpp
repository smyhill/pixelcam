#include "device_sync.h"

#include <Arduino.h>

#if __has_include("sync_config.local.h")
#include "sync_config.local.h"

#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <SD_MMC.h>
#include <StreamString.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <esp_netif_sntp.h>
#include <esp_random.h>
#include <mbedtls/sha256.h>
#include <sys/time.h>

#include <cinttypes>
#include <memory>

#include "offline_session.h"

namespace {
constexpr size_t kMaxJpegBytes = 3 * 1024 * 1024;
constexpr size_t kMaxTelemetryBytes = 512 * 1024;
constexpr uint32_t kNetworkWaitMs = 12000;
// Each distinct provider gets time for the SDK's randomized startup and a reply.
constexpr uint32_t kClockSourceWaitMs = 8000;
constexpr const char *kClockSources[] = {"time.cloudflare.com", "time.apple.com", "pool.ntp.org"};
constexpr uint32_t kHttpTimeoutMs = 15000;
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
bool clockSyncAttempted = false;

struct UploadRetry {
  String session;
  const char *stage = nullptr;
  int code = 0;
};

UploadRetry lastUploadRetry;

bool homeWiFiConnected() {
  return WiFi.getMode() == WIFI_STA && WiFi.isConnected() && WiFi.SSID() == kSyncSsid;
}

void joinHomeWiFi() {
  clockSyncAttempted = false;
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(false);
  WiFi.setSleep(false);
  WiFi.begin(kSyncSsid, kSyncPassword);
}

void synchronizeNetworkClock() {
  const uint32_t started = millis();
  for (const char *source : kClockSources) {
    if (!WiFi.isConnected()) {
      break;
    }
    const esp_sntp_config_t config = ESP_NETIF_SNTP_DEFAULT_CONFIG(source);
    const esp_err_t initialized = esp_netif_sntp_init(&config);
    if (initialized != ESP_OK) {
      Serial.printf("SYNC could not start clock sync: %s\n", esp_err_to_name(initialized));
      break;
    }
    const esp_err_t result = esp_netif_sntp_sync_wait(pdMS_TO_TICKS(kClockSourceWaitMs));
    esp_netif_sntp_deinit();
    timeval utc{};
    if (result == ESP_OK && gettimeofday(&utc, nullptr) == 0 && utc.tv_sec >= kEarliestValidClock &&
        deviceCaptureClock().anchor(captureUptimeMs(), static_cast<uint64_t>(utc.tv_sec) * 1000 + utc.tv_usec / 1000)) {
      Serial.printf("SYNC clock ready after %" PRIu32 " ms via %s\n", millis() - started, source);
      return;
    }
    Serial.printf("SYNC clock unavailable from %s; trying the next source\n", source);
  }
  Serial.println("SYNC could not synchronize the clock");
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
  const bool needsClock = time(nullptr) < kEarliestValidClock ||
                          (acquireCaptureTime && !deviceCaptureClock().synchronized());
  if (needsClock && !clockSyncAttempted) {
    clockSyncAttempted = true;
    synchronizeNetworkClock();
  }
  return WiFi.isConnected() && time(nullptr) >= kEarliestValidClock &&
         (!acquireCaptureTime || deviceCaptureClock().synchronized());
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

bool validSyncMarker(const String &path, const char *id) {
  File file = SD_MMC.open(path, FILE_READ);
  uint8_t receipt[37];
  return file && file.size() == sizeof(receipt) &&
         file.read(receipt, sizeof(receipt)) == sizeof(receipt) &&
         memcmp(receipt, id, 36) == 0 && receipt[36] == '\n';
}

bool saveSyncMarker(const String &path, const char *id) {
  if (validSyncMarker(path, id)) {
    return true;
  }
  const String temporary = path + ".tmp";
  File file = SD_MMC.open(temporary, FILE_WRITE);
  if (!file) {
    return false;
  }
  const size_t written = file.printf("%s\n", id);
  file.flush();
  file.close();
  if (written != 37 || !validSyncMarker(temporary, id)) {
    return false;
  }
  if (SD_MMC.exists(path) && !SD_MMC.remove(path)) {
    return false;
  }
  return SD_MMC.rename(temporary, path);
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
    if (validSyncMarker(folder + "/sync.done", id.c_str())) {
      continue;
    }
    JsonDocument manifest;
    if (!readJson(folder + "/manifest.json", manifest) || manifest["status"] != "complete" ||
        manifest["session_id"] != id || (manifest["auto_sync"] != true && manifest["test_walk"] != true)) {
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
  SyncTransport(const char *sessionId, bool simulateDrop)
      : sessionId_(sessionId), dropTelemetry_(simulateDrop), dropPhoto_(simulateDrop) {
    client_.setCACert(kSyncCertificate);
    client_.setHandshakeTimeout(kHttpTimeoutMs / 1000);
    http_.setConnectTimeout(kHttpTimeoutMs);
    http_.setTimeout(kHttpTimeoutMs);
  }

  bool request(const char *stage, const char *method, const String &path, const String &contentType,
               uint8_t *data, size_t size, const char *expectedStatus,
               const char *digest = nullptr, JsonDocument *rejection = nullptr, bool requireTestWalk = false) {
    for (uint8_t attempt = 0; attempt < kRequestAttempts; ++attempt) {
      if (attempt) {
        const uint32_t backoff = kInitialBackoffMs << (attempt - 1);
        Serial.printf("SYNC retry %s %s (%u/%u)\n", method, path.c_str(),
                      attempt + 1, kRequestAttempts);
        delay(backoff + esp_random() % 150);
      }
      if (!homeWiFiConnected()) {
        client_.stop();
      }
      if (!connectNetwork()) {
        rememberRetry(stage, -100);
        continue;
      }
      http_.setReuse(true);
      if (!http_.begin(client_, String(kSyncOrigin) + path)) {
        rememberRetry(stage, -1);
        return false;
      }
      http_.addHeader("Authorization", String("Bearer ") + kSyncToken);
      http_.addHeader("Content-Type", contentType);
      if (digest) {
        http_.addHeader("X-Content-SHA256", digest);
      }
      if (lastUploadRetry.session == sessionId_) {
        http_.addHeader("X-PixelCam-Retry", lastUploadRetry.session + ':' + lastUploadRetry.stage + ':' +
                                               String(lastUploadRetry.code));
      }
      if (http_.connected()) {
        Serial.println("SYNC reusing HTTPS connection");
      }
      const uint32_t started = millis();
      int status = http_.sendRequest(method, data, size);
      const bool rejected = rejection && (status == 404 || status == 409);
      StreamString response;
      if (status == 200 || status == 201 || rejected) {
        // Reuse only after HTTPClient has consumed the whole response body.
        const int received = http_.writeToStream(&response);
        if (received < 0) {
          status = received;
        }
      } else {
        http_.setReuse(false);
      }
      http_.end();
      Serial.printf("SYNC %s %s HTTP %d\n", method, path.c_str(), status);
      if (status < 0) {
        rememberRetry(stage, status);
        Serial.printf("SYNC transport %s after %" PRIu32 " ms (Wi-Fi connected=%s, RSSI=%ld dBm)\n",
                      HTTPClient::errorToString(status).c_str(), millis() - started,
                      WiFi.isConnected() ? "yes" : "no", static_cast<long>(WiFi.RSSI()));
        client_.stop();
        continue;
      }
      if (rejected) {
        if (deserializeJson(*rejection, static_cast<const String &>(response))) {
          rememberRetry(stage, -101);
          rejection->clear();
          client_.stop();
          continue;
        }
        acknowledgeRetry();
        return false;
      }
      if (status == 200 || status == 201) {
        JsonDocument result;
        if (deserializeJson(result, static_cast<const String &>(response))) {
          rememberRetry(stage, -101);
          client_.stop();
          continue;  // The acknowledgement may have been cut short.
        }
        if (result["status"] != expectedStatus) {
          return false;
        }
        if (requireTestWalk && (!result["test_walk"].is<bool>() || !result["test_walk"].as<bool>())) {
          Serial.println("SYNC server did not confirm private test mode; files remain on microSD");
          return false;
        }
        acknowledgeRetry();
        if (!consumeTestDrop(path)) {
          return true;
        }
        // The server accepted this upload. Deliberately discard the acknowledgement
        // and turn off only this station, so the next attempt must reconnect and retry.
        client_.stop();
        if (!WiFi.mode(WIFI_OFF) || WiFi.getMode() != WIFI_OFF) {
          Serial.println("SYNC TEST could not disconnect the Freenove");
          return false;
        }
        rememberRetry(stage, -102);
        Serial.printf("SYNC TEST Wi-Fi dropped after %s %s\n", method, path.c_str());
      } else if (status < 500 && status != 408 && status != 429) {
        return false;
      } else {
        rememberRetry(stage, status);
      }
    }
    return false;
  }

 private:
  void rememberRetry(const char *stage, int code) {
    lastUploadRetry = {sessionId_, stage, code};
  }

  void acknowledgeRetry() {
    if (lastUploadRetry.session == sessionId_) {
      lastUploadRetry.session = "";
    }
  }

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

  const char *sessionId_;
  bool dropTelemetry_;
  bool dropPhoto_;
  WiFiClientSecure client_;
  HTTPClient http_;
};

bool postJson(SyncTransport &transport, const String &path, const JsonDocument &doc,
              const char *expectedStatus, JsonDocument *rejection = nullptr, bool requireTestWalk = false) {
  String payload;
  serializeJson(doc, payload);
  const char *stage = strcmp(expectedStatus, "registered") == 0 ? "registration" : "completion";
  return transport.request(stage, "POST", path, "application/json",
                           reinterpret_cast<uint8_t *>(payload.begin()),
                           payload.length(), expectedStatus, nullptr, rejection, requireTestWalk);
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
  return transport.request("photo", "POST", "/api/v1/captures/",
                           String("multipart/form-data; boundary=") + boundary,
                           body.get(), length, "stored");
}

struct TelemetryUpload {
  std::unique_ptr<uint8_t, decltype(&free)> bytes{nullptr, free};
  size_t size = 0;
  char digest[65]{};
};

bool prepareTelemetry(const String &folder, JsonDocument &manifest, TelemetryUpload &upload) {
  if (manifest["heart_rate_telemetry"].isNull()) {
    return true;
  }
  JsonObject telemetry = manifest["heart_rate_telemetry"].as<JsonObject>();
  if (!telemetry || telemetry["file"] != "heart-rate.csv" ||
      !telemetry["row_count"].is<unsigned long>() || telemetry["row_count"].as<unsigned long>() == 0) {
    return false;
  }
  File file = SD_MMC.open(folder + "/heart-rate.csv", FILE_READ);
  if (!file || !file.size() || file.size() > kMaxTelemetryBytes) {
    return false;
  }
  upload.size = file.size();
  upload.bytes.reset(static_cast<uint8_t *>(ps_malloc(upload.size)));
  if (!upload.bytes || file.read(upload.bytes.get(), upload.size) != upload.size ||
      !sha256Hex(upload.bytes.get(), upload.size, upload.digest)) {
    return false;
  }
  telemetry["sha256"] = String(upload.digest);
  manifest["telemetry_expected"] = true;
  return true;
}

bool uploadTelemetry(SyncTransport &transport, const String &sessionPath, TelemetryUpload &upload) {
  const bool sent = !upload.bytes || transport.request("telemetry", "PUT", sessionPath + "/telemetry/", "text/csv",
                                                       upload.bytes.get(), upload.size, "stored", upload.digest);
  upload.bytes.reset();
  if (!sent) {
    Serial.println("ERROR could not sync the session telemetry");
  }
  return sent;
}

bool repairPhotos(SyncTransport &transport, const String &folder, JsonArrayConst expected,
                  const JsonDocument &rejection, uint64_t inferredStartMs) {
  JsonArrayConst missing = rejection["missing_photo_ids"].as<JsonArrayConst>();
  JsonArrayConst invalid = rejection["invalid_photo_ids"].as<JsonArrayConst>();
  JsonArrayConst extra = rejection["extra_photo_ids"].as<JsonArrayConst>();
  if (missing.isNull() || invalid.isNull() || extra.isNull() || extra.size() ||
      !(missing.size() || invalid.size())) {
    return false;
  }
  Serial.printf("SYNC resuming %u missing or invalid photos\n",
                static_cast<unsigned int>(missing.size() + invalid.size()));
  for (JsonArrayConst list : {missing, invalid}) {
    for (const char *id : list) {
      bool onManifest = false;
      for (JsonVariantConst photo : expected) {
        if (photo == id) {
          onManifest = true;
          break;
        }
      }
      if (!onManifest || !uploadPhoto(transport, folder, id, inferredStartMs)) {
        return false;
      }
    }
  }
  return true;
}

bool resumeSession(SyncTransport &transport, const String &folder, const String &sessionPath,
                   const JsonDocument &manifest, uint64_t inferredStartMs, TelemetryUpload &telemetry,
                   JsonDocument &rejection) {
  const String completePath = sessionPath + "/complete/";
  if (rejection["error"] == "photo_set_conflict") {
    if (!repairPhotos(transport, folder, manifest["expected_photo_ids"].as<JsonArrayConst>(),
                      rejection, inferredStartMs)) {
      return false;
    }
    rejection.clear();
    if (postJson(transport, completePath, manifest, "complete", &rejection)) {
      return true;
    }
  }
  return telemetry.bytes && (rejection["error"] == "telemetry_missing" ||
                             rejection["error"] == "telemetry_manifest_conflict") &&
         uploadTelemetry(transport, sessionPath, telemetry) &&
         postJson(transport, completePath, manifest, "complete");
}

bool transferSession(SyncTransport &transport, const String &folder, const char *id,
                     JsonDocument &manifest, uint64_t inferredStartMs, bool resume) {
  if (inferredStartMs && (!manifest["duration_ms"].is<uint32_t>() ||
      !setCaptureTimestamp(manifest, "started_at", inferredStartMs) ||
      !setCaptureTimestamp(manifest, "ended_at", inferredStartMs + manifest["duration_ms"].as<uint32_t>()))) {
    return false;
  }
  TelemetryUpload telemetry;
  if (!prepareTelemetry(folder, manifest, telemetry)) {
    Serial.println("ERROR could not prepare the session telemetry");
    return false;
  }
  const String sessionPath = String("/api/v1/sessions/") + id;
  const String completePath = sessionPath + "/complete/";
  const bool testWalk = manifest["test_walk"] == true;
  JsonDocument registration;
  registration["session_id"] = id;
  registration["started_at"] = manifest["started_at"];
  registration["firmware_version"] = "bench-sync-v1";
  // Optional snapshot. Never block a walk upload on a missing capacity reading.
  const uint64_t totalBytes = SD_MMC.totalBytes();
  const uint64_t usedBytes = SD_MMC.usedBytes();
  if (usedBytes > 0 && usedBytes <= totalBytes) {
    registration["health"]["sd_total_bytes"] = totalBytes;
    registration["health"]["sd_free_bytes"] = totalBytes - usedBytes;
    const int32_t signal = WiFi.RSSI();
    if (signal >= -127 && signal < 0) {
      registration["health"]["wifi_dbm"] = signal;
    }
  }
  if (testWalk) {
    // Reconfirm privacy on every attempt, including resume, before sending any files.
    registration["test_walk"] = true;
    if (!postJson(transport, "/api/v1/sessions/", registration, "registered", nullptr, true)) {
      return false;
    }
  }
  if (resume) {
    // Completion is idempotent and checks every expected file against server storage.
    // Try it first so a lost acknowledgement cannot force a second full upload.
    Serial.println("SYNC checking completion before resending");
    JsonDocument rejection;
    if (postJson(transport, completePath, manifest, "complete", &rejection)) {
      return true;
    }
    if (rejection["error"] != "session_not_found") {
      return resumeSession(transport, folder, sessionPath, manifest, inferredStartMs, telemetry, rejection);
    }
  }
  if ((!testWalk && !postJson(transport, "/api/v1/sessions/", registration, "registered")) ||
      !uploadTelemetry(transport, sessionPath, telemetry)) {
    return false;
  }
  for (JsonVariantConst photo : manifest["expected_photo_ids"].as<JsonArrayConst>()) {
    if (!uploadPhoto(transport, folder, photo.as<const char *>(), inferredStartMs)) {
      return false;
    }
  }
  return postJson(transport, completePath, manifest, "complete");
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
      (!manifest["test_walk"].isNull() && !manifest["test_walk"].is<bool>()) ||
      !manifest["expected_photo_ids"].is<JsonArray>() ||
      manifest["expected_photo_ids"].size() != manifest["expected_photo_count"].as<size_t>()) {
    Serial.println("ERROR sync requires a completed on-card manifest");
    return false;
  }

  WiFi.persistent(false);
  const String pending = folder + "/sync.pending";
  const String receipt = folder + "/sync.done";
  const bool resume = !simulateDrop && (validSyncMarker(pending, sessionId) || validSyncMarker(receipt, sessionId));
  bool transferred;
  {
    SyncTransport transport(sessionId, simulateDrop);
    uint64_t inferredStartMs = 0;
    transferred = resolveCaptureTime(folder, manifest, inferredStartMs) &&
                  saveSyncMarker(pending, sessionId) &&
                  transferSession(transport, folder, sessionId, manifest, inferredStartMs, resume);
  }
  WiFi.mode(WIFI_OFF);
  if (!transferred) {
    return false;
  }
  if (!saveSyncMarker(receipt, sessionId)) {
    Serial.println("SYNC server acknowledged completion but could not save the microSD receipt");
    return false;
  }
  SD_MMC.remove(pending);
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
