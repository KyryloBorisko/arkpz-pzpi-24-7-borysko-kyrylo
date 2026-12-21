#pragma once
#include "ble_protocol.h"
namespace pasture {
class EspBle {
 public:
  bool command(const std::string& line, uint64_t now, const Identity& identity,
               const std::string& boot, const TelemetryQueue& queue, std::string& reply);
  void poll(uint64_t now, const TelemetryQueue& queue);
 private:
  BleTelemetry protocol_;
  uint64_t nextInformation_ = 0;
  bool opened_ = false;
  void close();
};
}  // namespace pasture
