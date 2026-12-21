#pragma once

#include <array>
#include <string>
#include "settings.h"

namespace pasture {
constexpr size_t kMaxCommandBytes = 384;
enum class CommandAction { None, Sample, Restart };
struct CommandReply {
  std::string text;
  CommandAction action = CommandAction::None;
  CommandReply(std::string message, CommandAction requested = CommandAction::None)
      : text(message), action(requested) {}
};
struct DeviceStatus {
  uint32_t uptimeMs = 0;
  uint32_t samples = 0;
  bool sensorReady = false;
};

class CommandInput {
 public:
  bool push(char c, std::string& line, bool& rejected);
 private:
  std::array<char, kMaxCommandBytes> bytes_{};
  size_t length_ = 0;
  bool rejected_ = false;
};

class SerialCommands {
 public:
  explicit SerialCommands(SettingsStore& store) : store_(store) {}
  LoadResult begin();
  const Settings& settings() const { return settings_; }
  CommandReply execute(const std::string& line, const DeviceStatus& status);
  CommandReply rejectInput();
 private:
  CommandReply persist(const Settings& candidate, bool force = false);
  SettingsStore& store_;
  Settings settings_;
  LoadResult loadResult_ = LoadResult::Missing;
  bool resetPending_ = false;
  uint32_t resetAt_ = 0;
};
}  // namespace pasture
