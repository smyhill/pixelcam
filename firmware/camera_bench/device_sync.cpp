#include "device_sync.h"

#include <Arduino.h>

#if __has_include("sync_config.local.h")
#include "sync_config.local.h"

#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <SD_MMC.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <mbedtls/sha256.h>

#include <memory>

namespace {
constexpr size_t kMaxJpegBytes = 3 * 1024 * 1024;
constexpr size_t kMaxTelemetryBytes = 512 * 1024;
constexpr uint32_t kNetworkWaitMs = 12000;
constexpr time_t kEarliestValidClock = 1735689600;  // 2025-01-01 UTC.

bool connectNetwork() {
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  WiFi.begin(kSyncSsid, kSyncPassword);
  if (WiFi.waitForConnectResult(kNetworkWaitMs) != WL_CONNECTED) {
    Serial.println("ERROR sync Wi-Fi connection failed");
    return false;
  }
  if (time(nullptr) >= kEarliestValidClock) {
    return true;
  }
  configTime(0, 0, "pool.ntp.org", "time.apple.com");
  const uint32_t started = millis();
  while (time(nullptr) < kEarliestValidClock && millis() - started < kNetworkWaitMs) {
    delay(100);
  }
  if (time(nullptr) < kEarliestValidClock) {
    Serial.println("ERROR sync could not set the TLS clock");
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

bool request(const char *method, const String &path, const String &contentType,
             uint8_t *data, size_t size, const char *expectedStatus, const char *digest = nullptr) {
  for (uint8_t attempt = 0; attempt < 2; ++attempt) {
    WiFiClientSecure client;
    client.setCACert(kSyncCertificate);
    client.setHandshakeTimeout(5);
    HTTPClient http;
    http.setConnectTimeout(4500);
    http.setTimeout(5000);
    if (!http.begin(client, String(kSyncOrigin) + path)) {
      break;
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
    Serial.printf("SYNC %s HTTP %d\n", path.c_str(), status);
    if (status == 200 || status == 201) {
      JsonDocument result;
      return !deserializeJson(result, response) && result["status"] == expectedStatus;
    }
    if (status >= 0 && status < 500 && status != 429) {
      return false;
    }
    if (!attempt) {
      delay(500);
    }
  }
  return false;
}

bool postJson(const String &path, const JsonDocument &doc, const char *expectedStatus) {
  String payload;
  serializeJson(doc, payload);
  return request("POST", path, "application/json",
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

bool uploadPhoto(const String &folder, const char *id) {
  if (!validId(id)) {
    return false;
  }
  const String base = folder + "/photos/" + id;
  JsonDocument metadata;
  if (!readJson(base + ".json", metadata)) {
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
  return request("POST", "/api/v1/captures/", String("multipart/form-data; boundary=") + boundary,
                 body.get(), length, "stored");
}

bool uploadTelemetry(const String &folder, const String &sessionPath, JsonDocument &manifest) {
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
  if (!request("PUT", sessionPath + "/telemetry/", "text/csv", body.get(), length, "stored", digest)) {
    return false;
  }
  telemetry["sha256"] = String(digest);
  manifest["telemetry_expected"] = true;
  return true;
}

bool transferSession(const String &folder, const char *id, JsonDocument &manifest) {
  JsonDocument registration;
  registration["session_id"] = id;
  registration["started_at"] = manifest["started_at"];
  registration["firmware_version"] = "bench-sync-v1";
  if (!postJson("/api/v1/sessions/", registration, "registered")) {
    return false;
  }
  const String sessionPath = String("/api/v1/sessions/") + id;
  if (!manifest["heart_rate_telemetry"].isNull() && !uploadTelemetry(folder, sessionPath, manifest)) {
    Serial.println("ERROR could not sync the session telemetry");
    return false;
  }
  for (JsonVariantConst photo : manifest["expected_photo_ids"].as<JsonArrayConst>()) {
    if (!uploadPhoto(folder, photo.as<const char *>())) {
      return false;
    }
  }
  return postJson(sessionPath + "/complete/", manifest, "complete");
}
}  // namespace

bool syncCompletedSession(const char *sessionId) {
  if (!validId(sessionId)) {
    Serial.println("ERROR sync requires y <completed session UUID>");
    return false;
  }
  const String folder = String("/pixelcam/sessions/") + sessionId;
  JsonDocument manifest;
  if (!readJson(folder + "/manifest.json", manifest) || manifest["status"] != "complete" ||
      manifest["session_id"] != sessionId ||
      !manifest["expected_photo_ids"].is<JsonArray>() ||
      manifest["expected_photo_ids"].size() != manifest["expected_photo_count"].as<size_t>()) {
    Serial.println("ERROR sync requires a completed on-card manifest");
    return false;
  }

  bool transferred = connectNetwork() && transferSession(folder, sessionId, manifest);
  WiFi.mode(WIFI_OFF);
  if (transferred) {
    Serial.printf("SYNC complete %s\n", sessionId);
  }
  return transferred;
}

#else
bool syncCompletedSession(const char *) {
  Serial.println("ERROR sync is not provisioned; run tools/configure-sync and reflash");
  return false;
}
#endif
