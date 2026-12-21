#pragma once
#include "telemetry.h"
namespace pasture {
constexpr const char* kBleService = "c8b10000-6d2f-4e89-9bd4-42ac3551a501";
constexpr const char* kBleInformation = "c8b10001-6d2f-4e89-9bd4-42ac3551a501";
constexpr const char* kBleControl = "c8b10002-6d2f-4e89-9bd4-42ac3551a501";
constexpr const char* kBleData = "c8b10003-6d2f-4e89-9bd4-42ac3551a501";
constexpr unsigned kBleWindowMs = 120000, kBlePageLimit = 6, kBleFrameLimit = 200, kBleHeaderSize = 12;
enum class BleStatus : uint8_t {
  Ok = 0, Denied = 1, InvalidCommand = 2, NoSnapshot = 3,
  SnapshotChanged = 4, InvalidOffset = 5, StorageError = 6, Closed = 7, Busy = 8
};
struct BleSecurity {
  bool encrypted = false, authenticated = false;
  unsigned keyBytes = 0;
  BleSecurity(bool enc = false, bool auth = false, unsigned size = 0) : encrypted(enc), authenticated(auth), keyBytes(size) {}
  bool allowed() const { return encrypted && authenticated && keyBytes == 16; }
};
// Лише явний білий список. Тут немає Identity.seed, Wi-Fi password чи station token.
struct BleStation { std::string farm, station, boot; };
std::vector<uint8_t> bleError(BleStatus status);
class BleTelemetry {
 public:
  bool open(const BleStation& station, uint64_t now, uint32_t nonce);
  bool isOpen(uint64_t now) const;
  void close();
  std::vector<uint8_t> information(uint64_t now, const BleSecurity& security, const TelemetryQueue& queue) const;
  BleStatus command(const std::vector<uint8_t>& bytes, uint64_t now, const BleSecurity& security, const TelemetryQueue& queue);
  std::vector<uint8_t> frame(uint16_t mtu, uint64_t now, const BleSecurity& security) const;
 private:
  BleStation station_;
  bool active_ = false, snapshot_ = false;
  uint64_t deadline_ = 0;
  uint32_t nonce_ = 0;
  uint16_t offset_ = 0;
  BleStatus status_ = BleStatus::NoSnapshot;
  std::vector<std::string> ids_;
  std::string document_;
};
}  // namespace pasture
