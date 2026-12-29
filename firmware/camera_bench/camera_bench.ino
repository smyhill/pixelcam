#include <Arduino.h>
#include <SD_MMC.h>
#include <esp_camera.h>
#include <esp32-hal-rgb-led.h>
#include <img_converters.h>
#include <inttypes.h>

#include "offline_session.h"
#include "device_sync.h"
#include "polar_receiver.h"
#include "walk_button.h"

namespace {
constexpr char kPhotoDirectory[] = "/pixelcam";
constexpr int kSdClockPin = 39;
constexpr int kSdCommandPin = 38;
constexpr int kSdDataPin = 40;
constexpr uint32_t kBurstIntervalMs = 500;
constexpr uint32_t kTelemetryIntervalMs = 1000;
constexpr uint32_t kHeartRateFreshMs = 3000;
constexpr uint32_t kPolarBenchMs = 20000;
constexpr uint32_t kPowerBankIdleMs = 10 * 1000UL;
constexpr int kStatusLedPin = 48;
constexpr int kWalkButtonPin = 0;
constexpr char kButtonSimulationArm[] = "/pixelcam/button-sim.arm";
constexpr char kButtonSimulationTmp[] = "/pixelcam/button-sim.tmp";
constexpr char kButtonSimulationMarker[] = "simulated\n";
constexpr unsigned int kSimulationSeconds = 54;
constexpr uint32_t kSimulationIntervalMs = 25;
constexpr char kPowerBankArm[] = "/pixelcam/power-bank.arm";
constexpr char kPowerBankRunning[] = "/pixelcam/power-bank.running";
constexpr char kPowerBankDone[] = "/pixelcam/power-bank.done";

bool cameraReady = false;
bool nativeJpeg = true;
bool cardReady = false;
bool cardMounted = false;
bool sessionStorageReady = false;
bool polarSession = false;
bool polarBench = false;
unsigned long photoNumber = 0;
OfflineSession session;
HeartRateDetector heartRate;
std::optional<PolarNotice> latestPolarSample;
uint32_t lastPolarTelemetryTick = 0;
WalkButton walkButton;
bool buttonWalk = false;
bool buttonSimulation = false;
unsigned int nextSimulatedSecond = 0;
uint32_t nextSimulatedSampleAt = 0;
char buttonPendingSync[kUuidSize]{};

bool initCamera() {
  if (!psramFound()) {
    Serial.println("ERROR OPI PSRAM unavailable");
    return false;
  }

  camera_config_t config{};
  config.pin_pwdn = -1;
  config.pin_reset = -1;
  config.pin_xclk = 15;
  config.pin_sccb_sda = 4;
  config.pin_sccb_scl = 5;
  config.pin_d0 = 11;
  config.pin_d1 = 9;
  config.pin_d2 = 8;
  config.pin_d3 = 10;
  config.pin_d4 = 12;
  config.pin_d5 = 18;
  config.pin_d6 = 17;
  config.pin_d7 = 16;
  config.pin_vsync = 6;
  config.pin_href = 7;
  config.pin_pclk = 13;
  config.ledc_timer = LEDC_TIMER_0;
  config.ledc_channel = LEDC_CHANNEL_0;
  config.xclk_freq_hz = 10000000;
  config.pixel_format = PIXFORMAT_JPEG;
  config.frame_size = FRAMESIZE_SVGA;
  config.jpeg_quality = 12;
  config.fb_location = CAMERA_FB_IN_PSRAM;
  config.fb_count = 1;
  config.grab_mode = CAMERA_GRAB_WHEN_EMPTY;

  esp_err_t result = esp_camera_init(&config);
  if (result == ESP_ERR_NOT_SUPPORTED) {
    // Some sensors shipped with this kit output RGB565 but cannot encode JPEG.
    config.pixel_format = PIXFORMAT_RGB565;
    config.frame_size = FRAMESIZE_VGA;
    result = esp_camera_init(&config);
    nativeJpeg = false;
  }
  if (result != ESP_OK) {
    Serial.printf("ERROR camera init: %s (0x%x)\n", esp_err_to_name(result), result);
    return false;
  }

  sensor_t *sensor = esp_camera_sensor_get();
  if (!sensor) {
    Serial.println("ERROR camera sensor unavailable");
    return false;
  }
  if (sensor->id.PID == OV2640_PID) {
    sensor->set_hmirror(sensor, 1);
    sensor->set_vflip(sensor, 1);
  }
  return true;
}

bool mountCard() {
  if (!SD_MMC.setPins(kSdClockPin, kSdCommandPin, kSdDataPin) ||
      !SD_MMC.begin("/sdcard", true, false)) {
    Serial.println("ERROR microSD mount failed; check card and FAT32");
    return false;
  }
  cardMounted = true;
  if (SD_MMC.cardType() == CARD_NONE) {
    Serial.println("ERROR no microSD detected");
    return false;
  }

  if (!SD_MMC.mkdir(kPhotoDirectory)) {
    File folder = SD_MMC.open(kPhotoDirectory);
    if (!folder || !folder.isDirectory()) {
      Serial.println("ERROR cannot create /pixelcam directory");
      return false;
    }
  }
  return true;
}

bool saveJpeg(const uint8_t *data, size_t size, size_t width, size_t height,
              const CaptureEvent *event, unsigned int burstIndex, uint32_t offset) {
  char destination[kSessionPathSize];
  char temporary[kSessionPathSize];
  char id[kUuidSize];
  if (event) {
    do {
      makeUuid(id);
      session.photoPath(id, "jpg", destination);
      session.photoPath(id, "tmp", temporary);
    } while (SD_MMC.exists(destination) || SD_MMC.exists(temporary));
  } else {
    do {
      ++photoNumber;
      snprintf(destination, sizeof(destination), "%s/img%06lu.jpg", kPhotoDirectory, photoNumber);
      snprintf(temporary, sizeof(temporary), "%s/img%06lu.tmp", kPhotoDirectory, photoNumber);
    } while (SD_MMC.exists(destination) || SD_MMC.exists(temporary));
  }

  const uint32_t started = millis();
  File file = SD_MMC.open(temporary, FILE_WRITE);
  if (!file) {
    Serial.println("ERROR cannot open temporary image");
    return false;
  }
  const size_t written = file.write(data, size);
  file.flush();
  file.close();

  File saved = SD_MMC.open(temporary, FILE_READ);
  const bool complete = saved && saved.size() == size;
  saved.close();
  if (written != size || !complete || !SD_MMC.rename(temporary, destination)) {
    Serial.printf("ERROR image write failed (%u/%u bytes); check free space and card\n",
                  written, size);
    SD_MMC.remove(temporary);
    return false;
  }
  if (event && !session.recordPhoto(id, *event, burstIndex, offset, width, height, size)) {
    Serial.println("ERROR JPEG saved but photo metadata write failed");
    return false;
  }
  Serial.printf("SAVED %s %ux%u bytes=%u write_ms=%lu\n", destination, width, height,
                size, static_cast<unsigned long>(millis() - started));
  return true;
}

bool encodeAndSave(camera_fb_t *frame, const CaptureEvent *event, unsigned int burstIndex,
                   uint32_t offset) {
  uint8_t *encoded = nullptr;
  const uint8_t *data = frame->buf;
  size_t size = frame->len;
  if (frame->format != PIXFORMAT_JPEG) {
    const uint32_t started = millis();
    if (!frame2jpg(frame, 85, &encoded, &size)) {
      Serial.println("ERROR JPEG encoding failed");
      return false;
    }
    data = encoded;
    Serial.printf("JPEG encode_ms=%lu\n", static_cast<unsigned long>(millis() - started));
  }

  const bool complete = size >= 4 && data[0] == 0xff && data[1] == 0xd8 &&
                        data[size - 2] == 0xff && data[size - 1] == 0xd9;
  bool saved = false;
  if (complete) {
    saved = saveJpeg(data, size, frame->width, frame->height, event, burstIndex, offset);
  } else {
    Serial.println("ERROR incomplete JPEG frame");
  }
  free(encoded);
  return saved;
}

bool captureFrame(const CaptureEvent *event, unsigned int burstIndex) {
  const uint32_t started = millis();
  // Discard the queued frame so the saved image follows the command.
  camera_fb_t *previous = esp_camera_fb_get();
  if (previous) {
    esp_camera_fb_return(previous);
  }
  camera_fb_t *frame = esp_camera_fb_get();
  if (!frame) {
    Serial.println("ERROR camera returned no frame");
    return false;
  }

  Serial.printf("FRAME at_ms=%lu capture_ms=%lu free_psram_bytes=%" PRIu32 "\n",
                static_cast<unsigned long>(millis()),
                static_cast<unsigned long>(millis() - started), ESP.getFreePsram());
  const uint32_t offset = event ? session.offsetMs() : 0;
  const bool saved = encodeAndSave(frame, event, burstIndex, offset);
  esp_camera_fb_return(frame);
  return saved;
}

void capture(unsigned int count, const HeartRateTrigger *trigger = nullptr, bool simulated = false) {
  if (polarBench) {
    Serial.println("ERROR the Polar bench check records telemetry only");
    return;
  }
  if (!cameraReady || !cardReady) {
    Serial.println("ERROR capture unavailable; check board/card and reset");
    return;
  }
  if (session.faulted() && session.active()) {
    Serial.println("ERROR session has a capture fault; end it to preserve the partial session");
    return;
  }
  CaptureEvent event;
  const CaptureEvent *sessionEvent = nullptr;
  if (session.active()) {
    makeUuid(event.id);
    event.heartRate = trigger;
    event.simulated = simulated;
    sessionEvent = &event;
  }
  const uint32_t started = millis();
  for (unsigned int index = 0; index < count; ++index) {
    const uint32_t due = index * kBurstIntervalMs;
    while (millis() - started < due) {
      delay(1);
    }
    if (!captureFrame(sessionEvent, index)) {
      if (sessionEvent) {
        session.markFault();
      }
      return;
    }
  }
}

bool saveTelemetry(const HeartRateTelemetry &row) {
  if (!session.active() || session.faulted()) {
    return false;
  }
  if (!session.recordTelemetry(row)) {
    session.markFault();
    Serial.println("ERROR could not write heart-rate telemetry to microSD");
    return false;
  }
  return true;
}

bool recordSimulatedHeartRate(uint32_t atMs, uint16_t bpm, char contact) {
  const HeartRateDecision result = heartRate.sample(atMs, bpm, contact != 'n');
  if (!result.accepted) {
    Serial.println("ERROR synthetic heart-rate timestamps must increase");
    return false;
  }
  HeartRateTelemetry row{bpm ? "sample" : "gap"};
  row.contact = contact == 'y' ? "yes" : contact == 'n' ? "no" : "unknown";
  row.simulated = true;
  row.simulationAtMs = atMs;
  if (bpm) {
    row.bpm = bpm;
  }
  row.usable = bpm && contact != 'n';
  row.triggered = result.trigger.bpm != 0;
  if (!saveTelemetry(row)) {
    return false;
  }
  if (result.trigger.bpm) {
    Serial.printf("SYNTHETIC HR trigger bpm=%u baseline=%u at_ms=%" PRIu32 "\n",
                  result.trigger.bpm, result.trigger.baseline, result.trigger.atMs);
    capture(3, &result.trigger, true);
  }
  return !session.faulted();
}

void simulateHeartRate(const String &input) {
  uint32_t atMs;
  unsigned int bpm;
  char contact;
  char extra;
  if (!session.active() || polarSession || buttonSimulation ||
      sscanf(input.c_str(), "%" SCNu32 " %u %c %c", &atMs, &bpm, &contact, &extra) != 3 ||
      bpm > 300 || (contact != 'y' && contact != 'n' && contact != 'u')) {
    Serial.println("ERROR synthetic HR requires a bench session and h <time_ms> <bpm> <y|n|u>");
    return;
  }
  if (recordSimulatedHeartRate(atMs, bpm, contact)) {
    Serial.printf("SYNTHETIC HR sample at_ms=%" PRIu32 "\n", atMs);
  }
}

bool startSession(bool usePolar, bool autoSync, bool bench = false, bool testWalk = false) {
  if (usePolar && !polarTargetConfigured()) {
    Serial.println("ERROR configure the Polar H10 sensor ID with p before starting a live session");
    return false;
  }
  if (!cameraReady || !cardReady || !sessionStorageReady || polarReceiverBusy() || session.active()) {
    Serial.println("ERROR cannot start session; check camera/card or end the current session");
    return false;
  }
  pauseAutomaticSync();
  if (!session.start(autoSync, testWalk)) {
    Serial.println("ERROR could not start the on-card session");
    return false;
  }
  heartRate = HeartRateDetector{};
  polarSession = usePolar;
  latestPolarSample.reset();
  lastPolarTelemetryTick = millis();
  if (usePolar && (!saveTelemetry({"session_start"}) || !startPolarReceiver())) {
    polarSession = false;
    session.markFault();
    session.end();
    Serial.println("ERROR could not start the Polar H10 receiver");
    return false;
  }
  polarBench = bench;
  return true;
}

void endSession() {
  const bool autoSync = session.autoSyncRequested();
  if (!session.end()) {
    Serial.println("ERROR cannot finalize session; check status and card");
    if (buttonWalk) {
      rgbLedWrite(kStatusLedPin, 24, 0, 0);
    }
    return;
  }
  if (polarSession) {
    polarSession = false;
    stopPolarReceiver();
  }
  polarBench = false;
  if (autoSync && !session.faulted()) {
    notifyAutomaticSync();
  }
  if (buttonWalk) {
    if (session.faulted()) {
      rgbLedWrite(kStatusLedPin, 24, 0, 0);
    } else {
      memcpy(buttonPendingSync, session.lastCompleted(), sizeof(buttonPendingSync));
      rgbLedWrite(kStatusLedPin, 24, 12, 0);
    }
  }
  buttonWalk = false;
  buttonSimulation = false;
}

bool buttonSimulationArmed() {
  File marker = SD_MMC.open(kButtonSimulationArm, FILE_READ);
  char contents[sizeof(kButtonSimulationMarker) - 1];
  return marker && marker.size() == sizeof(contents) &&
         marker.read(reinterpret_cast<uint8_t *>(contents), sizeof(contents)) == sizeof(contents) &&
         memcmp(contents, kButtonSimulationMarker, sizeof(contents)) == 0;
}

void armButtonSimulation() {
  if (!cardReady || !sessionStorageReady || session.active()) {
    Serial.println("ERROR arm button simulation with the card mounted and no active session");
    return;
  }
  if (buttonSimulationArmed()) {
    Serial.println("BUTTON simulated walk armed");
    return;
  }
  File marker = SD_MMC.open(kButtonSimulationTmp, FILE_WRITE);
  if (!marker || marker.print(kButtonSimulationMarker) != sizeof(kButtonSimulationMarker) - 1) {
    Serial.println("ERROR could not arm the button simulation");
    return;
  }
  marker.flush();
  marker.close();
  if ((SD_MMC.exists(kButtonSimulationArm) && !SD_MMC.remove(kButtonSimulationArm)) ||
      !SD_MMC.rename(kButtonSimulationTmp, kButtonSimulationArm) || !buttonSimulationArmed()) {
    Serial.println("ERROR could not save the button simulation marker");
    return;
  }
  Serial.println("BUTTON simulated walk armed");
}

void handleWalkButton() {
  if (!walkButton.update(digitalRead(kWalkButtonPin) == LOW, millis())) {
    return;
  }
  if (session.active()) {
    if (buttonSimulation && nextSimulatedSecond < kSimulationSeconds && !session.faulted()) {
      return;
    }
    endSession();
    return;
  }

  const bool simulate = cardReady && buttonSimulationArmed();
  if (simulate && (!cameraReady || !sessionStorageReady || polarReceiverBusy() ||
                   !SD_MMC.remove(kButtonSimulationArm))) {
    Serial.println("ERROR could not start the armed button simulation");
    rgbLedWrite(kStatusLedPin, 24, 0, 0);
    return;
  }
  if (!startSession(!simulate, true)) {
    rgbLedWrite(kStatusLedPin, 24, 0, 0);
    return;
  }
  buttonWalk = true;
  buttonSimulation = simulate;
  buttonPendingSync[0] = '\0';
  nextSimulatedSecond = 0;
  nextSimulatedSampleAt = millis();
  rgbLedWrite(kStatusLedPin, 0, 0, 24);
}

void runButtonSimulation() {
  if (!buttonSimulation || !session.active() || session.faulted() ||
      nextSimulatedSecond >= kSimulationSeconds ||
      static_cast<int32_t>(millis() - nextSimulatedSampleAt) < 0) {
    return;
  }
  constexpr uint16_t baseline[] = {72, 75, 80, 78};
  const unsigned int second = nextSimulatedSecond++;
  const uint16_t bpm = second < 31 ? baseline[second % 4] : 111;
  if (!recordSimulatedHeartRate(second * 1000UL, bpm, second == 31 ? 'n' : 'y')) {
    rgbLedWrite(kStatusLedPin, 24, 0, 0);
    return;
  }
  nextSimulatedSampleAt = millis() + kSimulationIntervalMs;
  if (nextSimulatedSecond == kSimulationSeconds) {
    rgbLedWrite(kStatusLedPin, 18, 0, 24);
    Serial.println("BUTTON simulation ready to end");
  }
}

const char *contactLabel(HeartRateContact contact) {
  switch (contact) {
    case HeartRateContact::absent:
      return "no";
    case HeartRateContact::detected:
      return "yes";
    case HeartRateContact::unknown:
      return "unknown";
  }
  return "unknown";
}

void polarTelemetryEvent(const char *event) {
  if (polarSession && session.active()) {
    saveTelemetry({event});
  }
}

void logPolarGap() {
  const uint32_t now = millis();
  if (!polarSession || !session.active() ||
      now - lastPolarTelemetryTick < kTelemetryIntervalMs) {
    return;
  }
  lastPolarTelemetryTick = now;
  HeartRateTelemetry row{"gap"};
  if (latestPolarSample) {
    row.sampleAgeMs = now - latestPolarSample->atMs;
    const HeartRateMeasurement &reading = latestPolarSample->measurement;
    if (*row.sampleAgeMs <= kHeartRateFreshMs && reading.bpm > 0 && reading.bpm <= 300 &&
        reading.contact != HeartRateContact::absent) {
      return;
    }
    row.contact = contactLabel(reading.contact);
  }
  saveTelemetry(row);
}

void handlePolarNotice(const PolarNotice &notice) {
  switch (notice.type) {
    case PolarNoticeType::scanning:
      Serial.println("POLAR scanning for configured H10");
      break;
    case PolarNoticeType::connected:
      Serial.println("POLAR subscribed to Heart Rate Measurement");
      polarTelemetryEvent("connected");
      break;
    case PolarNoticeType::disconnected:
      Serial.println("POLAR disconnected");
      heartRate.breakContinuity();
      latestPolarSample.reset();
      polarTelemetryEvent("disconnected");
      break;
    case PolarNoticeType::connectionFailed:
      Serial.println("POLAR connection or subscription failed; will retry while recording");
      heartRate.breakContinuity();
      latestPolarSample.reset();
      polarTelemetryEvent("connection_failed");
      break;
    case PolarNoticeType::invalidPacket:
    case PolarNoticeType::queueGap:
      Serial.println("POLAR measurement gap");
      heartRate.breakContinuity();
      latestPolarSample.reset();
      polarTelemetryEvent("measurement_gap");
      break;
    case PolarNoticeType::stopped:
      Serial.println("POLAR receiver stopped");
      break;
    case PolarNoticeType::sample: {
      if (!polarSession || !session.active()) {
        break;
      }
      latestPolarSample = notice;
      const HeartRateMeasurement &reading = notice.measurement;
      const uint32_t age = millis() - notice.atMs;
      const bool usable = age <= kHeartRateFreshMs && reading.bpm > 0 && reading.bpm <= 300 &&
                          reading.contact != HeartRateContact::absent;
      const char *contact = contactLabel(reading.contact);
      Serial.printf("POLAR sample bpm=%u contact=%s at_ms=%" PRIu32 "\n",
                    reading.bpm, contact, notice.atMs);
      const HeartRateDecision decision = polarBench ? HeartRateDecision{} :
          heartRate.sample(notice.atMs, reading.bpm, usable);
      HeartRateTelemetry row{"sample"};
      row.bpm = reading.bpm;
      row.contact = contact;
      row.sampleAgeMs = age;
      row.usable = usable;
      row.triggered = decision.trigger.bpm != 0;
      if (!saveTelemetry(row)) {
        break;
      }
      if (decision.trigger.bpm) {
        Serial.printf("POLAR trigger bpm=%u baseline=%u\n",
                      decision.trigger.bpm, decision.trigger.baseline);
        capture(3, &decision.trigger);
      }
      break;
    }
  }
}

void unmountCard() {
  if (cardMounted) {
    SD_MMC.end();
    cardMounted = false;
    cardReady = false;
  }
  Serial.println("SD unmounted; disconnect power before removing");
}

bool recordPowerBankCapture(const char *stage) {
  if (!captureFrame(nullptr, 0)) {
    return false;
  }
  File log = SD_MMC.open(kPowerBankRunning, FILE_APPEND);
  if (!log) {
    return false;
  }
  char line[80];
  const int length = snprintf(line, sizeof(line), "%s uptime_ms=%lu file=img%06lu.jpg\n",
                              stage, static_cast<unsigned long>(millis()), photoNumber);
  const size_t written = log.print(line);
  log.flush();
  const bool success = length > 0 && written == static_cast<size_t>(length) &&
                       !log.getWriteError();
  log.close();
  return success;
}

bool runPowerBankTest() {
  if (!cameraReady || SD_MMC.exists(kPowerBankRunning) || SD_MMC.exists(kPowerBankDone) ||
      !SD_MMC.rename(kPowerBankArm, kPowerBankRunning)) {
    return false;
  }
  rgbLedWrite(kStatusLedPin, 0, 0, 16);
  if (!recordPowerBankCapture("before")) {
    return false;
  }
  rgbLedWrite(kStatusLedPin, 0, 0, 0);
  delay(kPowerBankIdleMs);
  return recordPowerBankCapture("after") && SD_MMC.rename(kPowerBankRunning, kPowerBankDone);
}

void printStatus() {
  Serial.printf("PIXELCAM bench chip=%s revision=%u flash_bytes=%" PRIu32
                " psram_bytes=%" PRIu32 " camera=%s sd=%s\n",
                ESP.getChipModel(), ESP.getChipRevision(), ESP.getFlashChipSize(),
                ESP.getPsramSize(), cameraReady ? "ready" : "unavailable",
                cardReady ? "ready" : "unavailable");
  if (cameraReady) {
    sensor_t *sensor = esp_camera_sensor_get();
    const camera_sensor_info_t *info = esp_camera_sensor_get_info(&sensor->id);
    Serial.printf("CAMERA name=%s pid=0x%04x version=0x%02x input=%s\n",
                  info ? info->name : "unknown", sensor->id.PID, sensor->id.VER,
                  nativeJpeg ? "JPEG" : "RGB565");
  }
  if (cardReady) {
    Serial.printf("SD type=%u size_bytes=%llu\n", SD_MMC.cardType(), SD_MMC.cardSize());
  }
  session.printStatus();
  Serial.printf("POLAR configured=%s receiver=%s\n", polarTargetConfigured() ? "yes" : "no",
                polarReceiverBusy() ? "running" : "idle");
  Serial.println("Commands: s local bench, a auto-sync bench, x private test walk, r Polar walk, v 20-second Polar bench, z arm button simulation, p Polar ID, e end, c capture, b burst, h synthetic HR, t telemetry, y manual sync, u unmount, ? status");
}
}  // namespace

void setup() {
  Serial.begin(115200);
  pinMode(kWalkButtonPin, INPUT_PULLUP);
  delay(750);
  Serial.println();
  loadPolarTarget();
  cameraReady = initCamera();
  cardReady = mountCard();
  sessionStorageReady = cardReady && session.recover();
  if (cameraReady && sessionStorageReady) {
    rgbLedWrite(kStatusLedPin, 8, 8, 8);
  } else {
    rgbLedWrite(kStatusLedPin, 24, 0, 0);
  }
  if (cardReady && !sessionStorageReady) {
    Serial.println("ERROR session storage recovery failed");
  }
  printStatus();
  if (cardReady && SD_MMC.exists(kPowerBankArm)) {
    const bool passed = runPowerBankTest();
    unmountCard();
    rgbLedWrite(kStatusLedPin, passed ? 0 : 24, passed ? 24 : 0, 0);
    Serial.println(passed ? "POWER BANK test complete" : "ERROR power bank test failed");
  }
}

void loop() {
  handleWalkButton();
  runButtonSimulation();
  PolarNotice notice;
  if (readPolarNotice(notice)) {
    handlePolarNotice(notice);
  }
  logPolarGap();
  if (polarBench && polarSession && (session.faulted() || session.offsetMs() >= kPolarBenchMs)) {
    polarSession = false;
    stopPolarReceiver();
    endSession();
  }
  if (!Serial.available()) {
    if (cardReady && sessionStorageReady && !session.active() && !polarReceiverBusy()) {
      const char *synced = pollAutomaticSync();
      if (synced && strcmp(synced, buttonPendingSync) == 0) {
        buttonPendingSync[0] = '\0';
        rgbLedWrite(kStatusLedPin, 0, 24, 0);
      }
    }
    delay(10);
    return;
  }
  switch (Serial.read()) {
    case 'y': {
      String id = Serial.readStringUntil('\n');
      id.trim();
      const bool simulateDrop = id.startsWith("!");
      if (simulateDrop) {
        id.remove(0, 1);
        id.trim();
      }
      if (session.active() || !cardReady) {
        Serial.println("ERROR sync requires a mounted card and an ended session");
      } else if (polarReceiverBusy()) {
        Serial.println("ERROR wait for the Polar receiver to stop before syncing");
      } else {
        pauseAutomaticSync();
        if (!syncCompletedSession(id.isEmpty() ? session.lastCompleted() : id.c_str(),
                                  simulateDrop)) {
          Serial.println("ERROR sync incomplete; all session files remain on microSD");
        }
      }
      break;
    }
    case 's':
      startSession(false, false);
      break;
    case 'a':
      startSession(false, true);
      break;
    case 'x':
      startSession(false, true, false, true);
      break;
    case 'r':
      startSession(true, true);
      break;
    case 'v':
      startSession(true, false, true);
      break;
    case 'z':
      armButtonSimulation();
      break;
    case 'p': {
      String id = Serial.readStringUntil('\n');
      id.trim();
      if (session.active() || !configurePolarTarget(id.c_str())) {
        Serial.println("ERROR set p <Polar sensor ID> or p - while idle");
      } else {
        Serial.println(polarTargetConfigured() ? "POLAR target saved" : "POLAR target cleared");
      }
      break;
    }
    case 'h':
      simulateHeartRate(Serial.readStringUntil('\n'));
      break;
    case 't': {
      String id = Serial.readStringUntil('\n');
      id.trim();
      if (!cardReady || !session.readTelemetry(id.isEmpty() ? session.lastCompleted() : id.c_str(), Serial)) {
        Serial.println("ERROR no readable telemetry for that session");
      }
      break;
    }
    case 'e':
      endSession();
      break;
    case 'c':
      capture(1);
      break;
    case 'b':
      capture(3);
      break;
    case 'u':
      if (session.active()) {
        Serial.println("ERROR end the session before unmounting");
      } else {
        pauseAutomaticSync();
        unmountCard();
      }
      break;
    case '?':
      printStatus();
      break;
    case '\r':
    case '\n':
      break;
    default:
      Serial.println("Unknown command; use ?");
  }
}
