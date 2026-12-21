#pragma once

#include <cstdint>
#include "device_config.h"

namespace pasture {
// Лише годинник/планування: без delay, I/O або підміни часу вимірювання.
class SampleSchedule {
 public:
  explicit SampleSchedule(uint32_t startedAt) : startedAt_(startedAt) {}
  bool ready(uint32_t now) const {
    return sampled_ ? static_cast<uint32_t>(now - lastAt_) >= 2000
                    : static_cast<uint32_t>(now - startedAt_) >= config::kSensorWarmupMs;
  }
  bool due(uint32_t now, uint32_t intervalMs) const {
    return ready(now) && (!sampled_ || static_cast<uint32_t>(now - lastAt_) >= intervalMs);
  }
  void mark(uint32_t now) { lastAt_ = now; sampled_ = true; }

 private:
  uint32_t startedAt_;
  uint32_t lastAt_ = 0;
  bool sampled_ = false;
};
}  // namespace pasture
