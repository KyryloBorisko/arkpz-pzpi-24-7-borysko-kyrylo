#include "measurements.h"

#include <cmath>
#include <limits>

namespace pasture {

const char* metricCode(Metric metric) {
  switch (metric) {
    case Metric::AirTemperature: return "air_temperature_c";
    case Metric::SoilMoisture: return "soil_moisture_pct";
    case Metric::WaterLevel: return "water_level_pct";
  }
  return "unknown_metric";
}

const char* metricUnit(Metric metric) {
  return metric == Metric::AirTemperature ? "Cel" : "%";
}

const char* errorCode(ReadingError error) {
  switch (error) {
    case ReadingError::None: return "ok";
    case ReadingError::SensorFailure: return "sensor_failure";
    case ReadingError::NonFinite: return "non_finite";
    case ReadingError::OutOfRange: return "out_of_range";
    case ReadingError::InvalidAdc: return "invalid_adc";
    case ReadingError::InvalidMetric: return "invalid_metric";
  }
  return "unknown_error";
}

Reading invalidReading(Metric metric, ReadingError error) {
  return {metric, std::numeric_limits<float>::quiet_NaN(), error};
}

Reading validateValue(Metric metric, float value) {
  if (!std::isfinite(value)) return invalidReading(metric, ReadingError::NonFinite);
  float low = 0.0f;
  float high = 100.0f;
  switch (metric) {
    case Metric::AirTemperature:
      // Вужчі межі саме DHT22, ніж технічний контракт Backend (-80..100 °C).
      low = -40.0f;
      high = 80.0f;
      break;
    case Metric::SoilMoisture:
    case Metric::WaterLevel:
      break;
    default:
      return invalidReading(metric, ReadingError::InvalidMetric);
  }
  if (value < low || value > high) return invalidReading(metric, ReadingError::OutOfRange);
  return {metric, value, ReadingError::None};
}

Reading percentageFromAdc(Metric metric, int raw) {
  if (metric != Metric::SoilMoisture && metric != Metric::WaterLevel)
    return invalidReading(metric, ReadingError::InvalidMetric);
  if (raw < 0 || raw > kAdcMaximum) return invalidReading(metric, ReadingError::InvalidAdc);
  // Лінійна модель потенціометра, а не калібрування фізичного датчика.
  return validateValue(metric, static_cast<float>(raw) * 100.0f / kAdcMaximum);
}

Reading temperatureReading(float value, bool sensorOk) {
  if (!sensorOk) return invalidReading(Metric::AirTemperature, ReadingError::SensorFailure);
  return validateValue(Metric::AirTemperature, value);
}

}  // namespace pasture
