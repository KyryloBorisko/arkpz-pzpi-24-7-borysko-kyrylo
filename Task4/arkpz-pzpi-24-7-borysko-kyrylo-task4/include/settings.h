#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>
#include "device_config.h"

namespace pasture {
constexpr uint32_t kMinSampleSeconds = 2;
constexpr uint32_t kMaxSampleSeconds = 3600;
constexpr uint32_t kMaxSendSeconds = 86400;
constexpr size_t kMaxSettingsBytes = 303;

struct Settings {
  std::string wifiSsid;
  std::string wifiPassword;
  std::string serverUrl;
  uint32_t sampleIntervalMs = config::kSampleIntervalMs;
  uint32_t sendIntervalMs = 60000;
};

bool operator==(const Settings& a, const Settings& b);
// nullptr означає успіх; помилки — сталі повідомлення без введених секретів.
const char* validateSettings(const Settings& settings);
bool parseSeconds(const std::string& text, uint32_t& seconds);
std::vector<uint8_t> encodeSettings(const Settings& settings);
bool decodeSettings(const uint8_t* bytes, size_t length, Settings& target);

enum class LoadResult { Loaded, Missing, Invalid, Unavailable };
class SettingsStore {
 public:
  virtual ~SettingsStore() = default;
  virtual LoadResult load(Settings& target) = 0;
  virtual bool save(const Settings& settings) = 0;
};
}  // namespace pasture
