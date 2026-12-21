#pragma once
#include "transmission.h"
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
namespace pasture {
class NvsNetworkStore : public NetworkStore {
 public:
  bool load(NetworkCredentials& credentials);
  bool save(const NetworkCredentials& credentials) override;
};
class EspCertificateValidator : public CertificateValidator {
 public:
  bool valid(const std::string& pem) override;
};
class EspNetwork {
 public:
  bool begin();
  void requestSend() { schedule_.request(); }
  void poll(const Settings& settings, const NetworkCredentials& credentials, const Identity& identity,
            const std::string& boot, BootTimeSource& clock, TelemetryQueue& queue);
  std::string status() const;
 private:
  QueueHandle_t jobs_ = nullptr, results_ = nullptr;
  Settings applied_;
  bool configured_ = false, connected_ = false, synced_ = false, sntpStarted_ = false, busy_ = false;
  uint64_t nextWifi_ = 0;
  unsigned wifiFailures_ = 0;
  SendSchedule schedule_;
};
}  // namespace pasture
