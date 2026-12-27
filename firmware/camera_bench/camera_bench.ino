#include <Arduino.h>
#include <SD_MMC.h>
#include <esp_camera.h>
#include <inttypes.h>

namespace {
constexpr char kPhotoDirectory[] = "/pixelcam";
constexpr int kSdClockPin = 39;
constexpr int kSdCommandPin = 38;
constexpr int kSdDataPin = 40;
constexpr uint32_t kBurstIntervalMs = 500;

bool cameraReady = false;
bool cardReady = false;
bool cardMounted = false;
unsigned long photoNumber = 0;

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

  const esp_err_t result = esp_camera_init(&config);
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

bool saveFrame(const camera_fb_t &frame) {
  char destination[48];
  char temporary[48];
  do {
    ++photoNumber;
    snprintf(destination, sizeof(destination), "%s/img%06lu.jpg", kPhotoDirectory, photoNumber);
    snprintf(temporary, sizeof(temporary), "%s/img%06lu.tmp", kPhotoDirectory, photoNumber);
  } while (SD_MMC.exists(destination) || SD_MMC.exists(temporary));

  const uint32_t started = millis();
  File file = SD_MMC.open(temporary, FILE_WRITE);
  if (!file) {
    Serial.println("ERROR cannot open temporary image");
    return false;
  }
  const size_t written = file.write(frame.buf, frame.len);
  file.flush();
  file.close();

  File saved = SD_MMC.open(temporary, FILE_READ);
  const bool complete = saved && saved.size() == frame.len;
  saved.close();
  if (written != frame.len || !complete || !SD_MMC.rename(temporary, destination)) {
    Serial.printf("ERROR image write failed (%u/%u bytes); check free space and card\n",
                  written, frame.len);
    SD_MMC.remove(temporary);
    return false;
  }
  Serial.printf("SAVED %s %ux%u bytes=%u write_ms=%lu\n", destination, frame.width,
                frame.height, frame.len, static_cast<unsigned long>(millis() - started));
  return true;
}

bool captureFrame() {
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
  const bool jpeg = frame->format == PIXFORMAT_JPEG && frame->len >= 4 &&
                    frame->buf[0] == 0xff && frame->buf[1] == 0xd8 &&
                    frame->buf[frame->len - 2] == 0xff && frame->buf[frame->len - 1] == 0xd9;
  bool saved = false;
  if (jpeg) {
    saved = saveFrame(*frame);
  } else {
    Serial.println("ERROR incomplete or non-JPEG frame");
  }
  esp_camera_fb_return(frame);
  return saved;
}

void capture(unsigned int count) {
  if (!cameraReady || !cardReady) {
    Serial.println("ERROR capture unavailable; check board/card and reset");
    return;
  }
  const uint32_t started = millis();
  for (unsigned int index = 0; index < count; ++index) {
    const uint32_t due = index * kBurstIntervalMs;
    while (millis() - started < due) {
      delay(1);
    }
    if (!captureFrame()) {
      return;
    }
  }
}

void printStatus() {
  Serial.printf("PIXELCAM bench chip=%s revision=%u flash_bytes=%" PRIu32
                " psram_bytes=%" PRIu32 " camera=%s sd=%s\n",
                ESP.getChipModel(), ESP.getChipRevision(), ESP.getFlashChipSize(),
                ESP.getPsramSize(), cameraReady ? "ready" : "unavailable",
                cardReady ? "ready" : "unavailable");
  if (cameraReady) {
    const sensor_t *sensor = esp_camera_sensor_get();
    Serial.printf("CAMERA pid=0x%04x version=0x%02x\n", sensor->id.PID, sensor->id.VER);
  }
  if (cardReady) {
    Serial.printf("SD type=%u size_bytes=%llu\n", SD_MMC.cardType(), SD_MMC.cardSize());
  }
  Serial.println("Commands: c capture, b 3-frame burst, u unmount microSD, ? status");
}
}  // namespace

void setup() {
  Serial.begin(115200);
  delay(750);
  Serial.println();
  cameraReady = initCamera();
  cardReady = mountCard();
  printStatus();
}

void loop() {
  if (!Serial.available()) {
    delay(10);
    return;
  }
  switch (Serial.read()) {
    case 'c':
      capture(1);
      break;
    case 'b':
      capture(3);
      break;
    case 'u':
      if (cardMounted) {
        SD_MMC.end();
        cardMounted = false;
        cardReady = false;
      }
      Serial.println("SD unmounted; disconnect power before removing");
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
