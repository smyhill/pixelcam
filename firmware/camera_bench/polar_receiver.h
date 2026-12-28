#pragma once

#include "heart_rate_measurement.h"

enum class PolarNoticeType : uint8_t {
  scanning, connected, disconnected, sample, invalidPacket, queueGap, connectionFailed, stopped
};

struct PolarNotice {
  PolarNoticeType type;
  uint32_t atMs;
  HeartRateMeasurement measurement{};
};

void loadPolarTarget();
bool configurePolarTarget(const char *id);
bool polarTargetConfigured();
bool startPolarReceiver();
void stopPolarReceiver();
bool polarReceiverBusy();
bool readPolarNotice(PolarNotice &notice);
