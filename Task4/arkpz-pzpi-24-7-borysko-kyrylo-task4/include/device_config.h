#pragma once

#include <cstdint>

namespace pasture {
namespace config {
constexpr uint8_t kDhtPin = 15;  // DHTesp: GPIO4/5 мають відому проблему читання DHT22.
constexpr uint8_t kSoilPin = 34;   // ADC1_CH6, сумісний із майбутнім Wi-Fi.
constexpr uint8_t kWaterPin = 35;  // ADC1_CH7; ці GPIO працюють лише як входи.
constexpr uint8_t kAdcBits = 12;
constexpr uint32_t kSampleIntervalMs = 5000;
constexpr uint32_t kSensorWarmupMs = 2500;  // DHT22: не частіше ніж раз на 2 с.
constexpr unsigned long kSerialBaud = 115200;
}  // namespace config
}  // namespace pasture
