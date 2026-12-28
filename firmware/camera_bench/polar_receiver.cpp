#include "polar_receiver.h"

#include <Arduino.h>
#include <NimBLEDevice.h>
#include <Preferences.h>

#include <atomic>
#include <cctype>
#include <strings.h>

namespace {
constexpr char kPreferences[] = "pixelcam-hr";
constexpr char kTargetKey[] = "polar-id";
constexpr uint32_t kScanMs = 2000;
constexpr uint32_t kReconnectMs = 600;
constexpr uint32_t kConnectMs = 3500;
constexpr size_t kNoticeCapacity = 16;

String targetId;
QueueHandle_t notices = nullptr;
std::atomic<bool> requested{false};
std::atomic<bool> busy{false};

void pushNotice(PolarNoticeType type, HeartRateMeasurement measurement = {}) {
  const PolarNotice notice{type, millis(), measurement};
  if (xQueueSend(notices, &notice, 0) != pdTRUE) {
    xQueueReset(notices);
    const PolarNotice gap{PolarNoticeType::queueGap, notice.atMs};
    xQueueSend(notices, &gap, 0);
    xQueueSend(notices, &notice, 0);
  }
}

void onMeasurement(NimBLERemoteCharacteristic *, uint8_t *data, size_t length, bool) {
  if (!requested) {
    return;
  }
  HeartRateMeasurement measurement;
  if (parseHeartRateMeasurement(data, length, measurement)) {
    pushNotice(PolarNoticeType::sample, measurement);
  } else {
    pushNotice(PolarNoticeType::invalidPacket);
  }
}

class TargetScan : public NimBLEScanCallbacks {
 public:
  explicit TargetScan(std::string name) : name_(std::move(name)) {}

  void onResult(const NimBLEAdvertisedDevice *device) override {
    if (!found && device->isConnectable() &&
        strcasecmp(device->getName().c_str(), name_.c_str()) == 0) {
      address = device->getAddress();
      found = true;
    }
  }

  std::atomic<bool> found{false};
  NimBLEAddress address;

 private:
  std::string name_;
};

void subscribeToTarget(const NimBLEAddress &address) {
  NimBLEClient *client = NimBLEDevice::createClient();
  if (!client) {
    pushNotice(PolarNoticeType::connectionFailed);
    return;
  }
  client->setConnectTimeout(kConnectMs);
  client->setConnectRetries(0);
  NimBLERemoteCharacteristic *measurement = nullptr;
  if (client->connect(address) && requested) {
    NimBLERemoteService *service = client->getService(NimBLEUUID(uint16_t{0x180D}));
    if (service && requested) {
      measurement = service->getCharacteristic(NimBLEUUID(uint16_t{0x2A37}));
    }
  }
  // Wait for the descriptor write response so NimBLE can pair when the H10 requires encryption.
  if (requested && measurement && measurement->canNotify() &&
      measurement->subscribe(true, onMeasurement, true)) {
    pushNotice(PolarNoticeType::connected);
    while (requested && client->isConnected()) {
      vTaskDelay(pdMS_TO_TICKS(100));
    }
    pushNotice(PolarNoticeType::disconnected);
  } else if (requested) {
    pushNotice(PolarNoticeType::connectionFailed);
  }
  NimBLEDevice::deleteClient(client);
}

void receivePolar(void *) {
  if (NimBLEDevice::init("")) {
    NimBLEDevice::setSecurityAuth(true, false, true);
    NimBLEScan *scan = NimBLEDevice::getScan();
    TargetScan match(std::string("Polar H10 ") + targetId.c_str());
    scan->setActiveScan(true);
    scan->setMaxResults(0);
    scan->setScanCallbacks(&match);
    pushNotice(PolarNoticeType::scanning);
    while (requested) {
      match.found = false;
      scan->getResults(kScanMs, false);
      if (requested && match.found) {
        subscribeToTarget(match.address);
      }
      if (requested) {
        vTaskDelay(pdMS_TO_TICKS(kReconnectMs));
      }
    }
    NimBLEDevice::deinit(true);
  } else {
    pushNotice(PolarNoticeType::connectionFailed);
  }
  requested = false;
  pushNotice(PolarNoticeType::stopped);
  busy = false;
  vTaskDelete(nullptr);
}
}  // namespace

void loadPolarTarget() {
  Preferences preferences;
  if (preferences.begin(kPreferences, false) && preferences.isKey(kTargetKey)) {
    targetId = preferences.getString(kTargetKey);
  }
}

bool configurePolarTarget(const char *id) {
  if (busy) {
    return false;
  }
  String candidate(id);
  if (candidate != "-") {
    if (candidate.length() < 6 || candidate.length() > 8) {
      return false;
    }
    for (char ch : candidate) {
      if (!std::isxdigit(static_cast<unsigned char>(ch))) {
        return false;
      }
    }
    candidate.toUpperCase();
  }
  Preferences preferences;
  if (!preferences.begin(kPreferences, false)) {
    return false;
  }
  if (candidate == "-") {
    if (preferences.isKey(kTargetKey) && !preferences.remove(kTargetKey)) {
      return false;
    }
    targetId = "";
    return true;
  }
  if (preferences.putString(kTargetKey, candidate) != candidate.length()) {
    return false;
  }
  targetId = candidate;
  return true;
}

bool polarTargetConfigured() {
  return !targetId.isEmpty();
}

bool startPolarReceiver() {
  if (busy || !polarTargetConfigured()) {
    return false;
  }
  if (!notices) {
    notices = xQueueCreate(kNoticeCapacity, sizeof(PolarNotice));
    if (!notices) {
      return false;
    }
  }
  xQueueReset(notices);
  requested = true;
  busy = true;
  if (xTaskCreate(receivePolar, "polar-h10", 6144, nullptr, 1, nullptr) != pdPASS) {
    requested = false;
    busy = false;
    return false;
  }
  return true;
}

void stopPolarReceiver() {
  requested = false;
}

bool polarReceiverBusy() {
  return busy;
}

bool readPolarNotice(PolarNotice &notice) {
  return notices && xQueueReceive(notices, &notice, 0) == pdTRUE;
}
