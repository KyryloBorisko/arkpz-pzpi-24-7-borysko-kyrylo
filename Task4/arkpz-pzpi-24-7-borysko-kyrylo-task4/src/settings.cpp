#include "settings.h"

#include <limits>

namespace pasture {
namespace {
bool digit(char c) { return c >= '0' && c <= '9'; }
bool alpha(char c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z'); }
bool controls(const std::string& value) {
  for (unsigned char c : value) if (c < 32 || c == 127) return true;
  return false;
}
bool serverValid(const std::string& url) {
  if (url.empty()) return true;  // Ще не налаштовано.
  if (url.size() > 192 || url.compare(0, 8, "https://") != 0) return false;
  for (unsigned char c : url)
    if (c <= 32 || c >= 127 || c == '@' || c == '?' || c == '#' || c == '\\' || c == '"') return false;
  const size_t end = url.find('/', 8);
  const std::string authority = url.substr(8, end == std::string::npos ? end : end - 8);
  const size_t colon = authority.find(':');
  const std::string host = authority.substr(0, colon);
  if (host.empty()) return false;
  size_t start = 0;
  while (start < host.size()) {
    const size_t dot = host.find('.', start);
    const size_t length = (dot == std::string::npos ? host.size() : dot) - start;
    if (!length || length > 63 || host[start] == '-' || host[start + length - 1] == '-') return false;
    for (size_t i = start; i < start + length; ++i)
      if (!alpha(host[i]) && !digit(host[i]) && host[i] != '-') return false;
    if (dot == std::string::npos) break;
    start = dot + 1;
    if (start == host.size()) return false;
  }
  if (colon != std::string::npos) {
    uint32_t port = 0;
    if (!parseSeconds(authority.substr(colon + 1), port) || port < 1 || port > 65535) return false;
  }
  return true;
}
void put32(std::vector<uint8_t>& bytes, uint32_t value) {
  for (unsigned i = 0; i < 4; ++i) bytes.push_back(static_cast<uint8_t>(value >> (8 * i)));
}
uint32_t get32(const uint8_t* bytes) {
  uint32_t value = 0;
  for (unsigned i = 0; i < 4; ++i) value |= static_cast<uint32_t>(bytes[i]) << (8 * i);
  return value;
}
}  // namespace

bool operator==(const Settings& a, const Settings& b) {
  return a.wifiSsid == b.wifiSsid && a.wifiPassword == b.wifiPassword && a.serverUrl == b.serverUrl &&
         a.sampleIntervalMs == b.sampleIntervalMs && a.sendIntervalMs == b.sendIntervalMs;
}

bool parseSeconds(const std::string& text, uint32_t& seconds) {
  if (text.empty()) return false;
  uint32_t candidate = 0;
  for (char c : text) {
    if (!digit(c)) return false;
    const uint32_t d = static_cast<uint32_t>(c - '0');
    if (candidate > (std::numeric_limits<uint32_t>::max() - d) / 10) return false;
    candidate = candidate * 10 + d;
  }
  seconds = candidate;
  return true;
}

const char* validateSettings(const Settings& s) {
  if (s.wifiSsid.size() > 32 || controls(s.wifiSsid)) return "SSID: до 32 байтів, без керувальних символів.";
  if (!s.wifiPassword.empty()) {
    if (s.wifiSsid.empty() || s.wifiPassword.size() < 8 || s.wifiPassword.size() > 63)
      return "Пароль: 8–63 ASCII-символи та непорожній SSID; для відкритої мережі — порожній пароль.";
    for (unsigned char c : s.wifiPassword)
      if (c < 32 || c > 126) return "Пароль має містити лише друковані ASCII-символи.";
  }
  if (!serverValid(s.serverUrl)) return "Сервер: https://host[:port][/path], до 192 байтів, без credentials/query/fragment.";
  if (s.sampleIntervalMs < kMinSampleSeconds * 1000 || s.sampleIntervalMs > kMaxSampleSeconds * 1000 ||
      s.sampleIntervalMs % 1000) return "Інтервал вимірювань: ціле число 2–3600 секунд.";
  if (s.sendIntervalMs < s.sampleIntervalMs || s.sendIntervalMs > kMaxSendSeconds * 1000 ||
      s.sendIntervalMs % 1000) return "Інтервал відправлення: не менше інтервалу вимірювань, до 86400 секунд.";
  return nullptr;
}

std::vector<uint8_t> encodeSettings(const Settings& s) {
  if (validateSettings(s)) return {};
  // Версія + довжини: незалежно від padding/ABI C++ та завершальних NUL.
  std::vector<uint8_t> bytes = {'P', 'M', '4', 'C', 1};
  put32(bytes, s.sampleIntervalMs);
  put32(bytes, s.sendIntervalMs);
  bytes.push_back(static_cast<uint8_t>(s.wifiSsid.size()));
  bytes.push_back(static_cast<uint8_t>(s.wifiPassword.size()));
  bytes.push_back(static_cast<uint8_t>(s.serverUrl.size()));
  for (const auto* value : {&s.wifiSsid, &s.wifiPassword, &s.serverUrl})
    bytes.insert(bytes.end(), value->begin(), value->end());
  return bytes;
}

bool decodeSettings(const uint8_t* bytes, size_t length, Settings& target) {
  if (!bytes || length < 16 || length > kMaxSettingsBytes || bytes[0] != 'P' || bytes[1] != 'M' ||
      bytes[2] != '4' || bytes[3] != 'C' || bytes[4] != 1) return false;
  if (length != static_cast<size_t>(16 + bytes[13] + bytes[14] + bytes[15])) return false;
  Settings candidate;
  candidate.sampleIntervalMs = get32(bytes + 5);
  candidate.sendIntervalMs = get32(bytes + 9);
  size_t offset = 16;
  candidate.wifiSsid.assign(reinterpret_cast<const char*>(bytes + offset), bytes[13]); offset += bytes[13];
  candidate.wifiPassword.assign(reinterpret_cast<const char*>(bytes + offset), bytes[14]); offset += bytes[14];
  candidate.serverUrl.assign(reinterpret_cast<const char*>(bytes + offset), bytes[15]);
  if (validateSettings(candidate)) return false;
  target = candidate;
  return true;
}
}  // namespace pasture
