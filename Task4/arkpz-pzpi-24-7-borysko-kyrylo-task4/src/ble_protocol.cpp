#include "ble_protocol.h"
#include <ArduinoJson.h>
#include <algorithm>
namespace pasture {
namespace {
uint16_t u16(const uint8_t* p) { return uint16_t(p[0]) | uint16_t(p[1]) << 8; }
uint32_t u32(const uint8_t* p) { return uint32_t(u16(p)) | uint32_t(u16(p + 2)) << 16; }
void put(std::vector<uint8_t>& bytes, unsigned offset, uint32_t value, unsigned size) {
  for (unsigned n = 0; n < size; ++n) bytes[offset + n] = uint8_t(value >> (8 * n));
}
}
std::vector<uint8_t> bleError(BleStatus status) {
  std::vector<uint8_t> bytes(kBleHeaderSize, 0); bytes[0] = 1; bytes[1] = uint8_t(status); return bytes;
}
bool BleTelemetry::open(const BleStation& station, uint64_t now, uint32_t nonce) {
  if (!uuidValid(station.farm) || !uuidValid(station.station) || !uuidValid(station.boot) ||
      !nonce || now > UINT64_MAX - kBleWindowMs) return false;
  close(); station_ = station; active_ = true; deadline_ = now + kBleWindowMs; nonce_ = nonce;
  return true;
}
bool BleTelemetry::isOpen(uint64_t now) const { return active_ && now < deadline_; }
void BleTelemetry::close() {
  active_ = false; snapshot_ = false; ids_.clear(); document_.clear(); offset_ = 0; status_ = BleStatus::Closed;
}
std::vector<uint8_t> BleTelemetry::information(uint64_t now, const BleSecurity& security, const TelemetryQueue& queue) const {
  if (!isOpen(now) || !security.allowed() || !queue.readable()) return {};
  std::vector<uint8_t> info(20, 0); info[0] = 1; info[1] = snapshot_ ? 1 : 0;
  info[2] = uint8_t(queue.size() - queue.pending()); info[3] = uint8_t(queue.pending());
  const auto hex = station_.station;
  unsigned out = 4;
  for (size_t i = 0; i < hex.size();) {
    if (hex[i] == '-') { ++i; continue; }
    const auto nibble = [](char c) -> uint8_t { return c <= '9' ? c - '0' : c - 'a' + 10; };
    info[out++] = uint8_t(nibble(hex[i]) * 16 + nibble(hex[i + 1])); i += 2;
  }
  return info;
}
BleStatus BleTelemetry::command(const std::vector<uint8_t>& bytes, uint64_t now, const BleSecurity& security, const TelemetryQueue& queue) {
  if (!isOpen(now)) return BleStatus::Closed;
  if (!security.allowed()) return BleStatus::Denied;
  status_ = BleStatus::InvalidCommand;
  if (bytes.empty() || bytes.size() > 8) return status_;
  if (bytes[0] == 1 && bytes.size() == 1) {
    if (!queue.readable()) return status_ = BleStatus::StorageError;
    ids_ = queue.readyIds(); snapshot_ = true; offset_ = 0;
    if (++nonce_ == 0) ++nonce_;
    JsonDocument d;
    d["protocol"] = "pasture-ble-v1"; d["farm_id"] = station_.farm; d["station_id"] = station_.station;
    d["boot_id"] = station_.boot; d["snapshot_id"] = std::to_string(nonce_);
    d["ready"] = ids_.size(); d["pending"] = queue.pending(); d["page_limit"] = kBlePageLimit;
    serializeJson(d, document_); status_ = BleStatus::Ok; return status_;
  }
  if (!snapshot_) return status_ = BleStatus::NoSnapshot;
  if ((bytes[0] == 2 && bytes.size() == 8) || (bytes[0] == 3 && bytes.size() == 7)) {
    if (u32(&bytes[1]) != nonce_) return status_ = BleStatus::NoSnapshot;
    const uint16_t index = u16(&bytes[5]);
    if (bytes[0] == 3) {
      if (index > document_.size()) return status_ = BleStatus::InvalidOffset;
      offset_ = index; return status_ = BleStatus::Ok;
    }
    const unsigned count = bytes[7];
    if (!count || count > kBlePageLimit || index > ids_.size()) return status_;
    JsonDocument d; d["farm_id"] = station_.farm; d["station_id"] = station_.station;
    d["snapshot_id"] = std::to_string(nonce_); d["page_start"] = index;
    const unsigned end = std::min<unsigned>(index + count, ids_.size());
    if (end < ids_.size()) d["next_index"] = end; else d["next_index"] = nullptr;
    JsonArray items = d["items"].to<JsonArray>();
    for (unsigned n = index; n < end; ++n) {
      TelemetryRecord row; JsonDocument wire;
      if (!queue.getReady(ids_[n], row)) {
        snapshot_ = false; ids_.clear(); document_.clear(); offset_ = 0;
        return status_ = BleStatus::SnapshotChanged;
      }
      if (row.farm != station_.farm || row.station != station_.station || deserializeJson(wire, wireRecord(row)))
        return status_ = BleStatus::StorageError;
      items.add(wire["item"].as<JsonObjectConst>());
    }
    std::string text; serializeJson(d, text);
    if (text.size() > 8192) return status_ = BleStatus::StorageError;
    document_ = text; offset_ = 0; return status_ = BleStatus::Ok;
  }
  return status_;
}
std::vector<uint8_t> BleTelemetry::frame(uint16_t mtu, uint64_t now, const BleSecurity& security) const {
  if (!isOpen(now)) return bleError(BleStatus::Closed);
  if (!security.allowed()) return bleError(BleStatus::Denied);
  if (mtu < 23 || mtu > 517) return bleError(BleStatus::InvalidCommand);
  auto bytes = bleError(status_);
  if (status_ != BleStatus::Ok) return bytes;
  const size_t capacity = std::min<unsigned>(mtu - 3, kBleFrameLimit) - kBleHeaderSize;
  const size_t count = std::min(capacity, document_.size() - offset_);
  put(bytes, 2, nonce_, 4); put(bytes, 6, offset_, 2); put(bytes, 8, document_.size(), 2); put(bytes, 10, count, 2);
  bytes.insert(bytes.end(), document_.begin() + offset_, document_.begin() + offset_ + count);
  return bytes;
}
}  // namespace pasture
