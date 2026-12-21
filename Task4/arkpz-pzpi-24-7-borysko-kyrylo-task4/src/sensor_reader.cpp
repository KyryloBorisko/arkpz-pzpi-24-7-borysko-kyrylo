#include "sensor_reader.h"

#include <Arduino.h>
#include "device_config.h"

namespace pasture {

static_assert((1 << config::kAdcBits) - 1 == kAdcMaximum, "ADC resolution and conversion must agree");

void SensorReader::begin() {
  pinMode(config::kSoilPin, INPUT);
  pinMode(config::kWaterPin, INPUT);
  analogReadResolution(config::kAdcBits);
  analogSetPinAttenuation(config::kSoilPin, ADC_11db);
  analogSetPinAttenuation(config::kWaterPin, ADC_11db);
  dht_.setup(config::kDhtPin, DHTesp::DHT22);
}

SensorSample SensorReader::read() {
  const uint32_t sampledAt = millis();
  const TempAndHumidity data = dht_.getTempAndHumidity();
  const DHTesp::DHT_ERROR_t status = dht_.getStatus();
  const bool sensorOk = status == DHTesp::ERROR_NONE;
  return {sampledAt,
          temperatureReading(data.temperature, sensorOk),
          percentageFromAdc(Metric::SoilMoisture, analogRead(config::kSoilPin)),
          percentageFromAdc(Metric::WaterLevel, analogRead(config::kWaterPin)),
          static_cast<uint8_t>(status), dht_.getStatusString()};
}

}  // namespace pasture
