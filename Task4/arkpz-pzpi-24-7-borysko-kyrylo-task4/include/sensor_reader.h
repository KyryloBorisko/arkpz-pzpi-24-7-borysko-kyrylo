#pragma once

#include <cstdint>
#include <DHTesp.h>
#include "measurements.h"

namespace pasture {

struct SensorSample {
  uint32_t uptimeMs;  // Локальна діагностика, НЕ measured_at і не UTC.
  Reading temperature;
  Reading soil;
  Reading water;
  uint8_t dhtStatus;
  const char* dhtStatusText;  // Статичний текст драйвера, без повторного читання датчика.
};

class SensorReader {
 public:
  void begin();
  SensorSample read();

 private:
  DHTesp dht_;
};

}  // namespace pasture
