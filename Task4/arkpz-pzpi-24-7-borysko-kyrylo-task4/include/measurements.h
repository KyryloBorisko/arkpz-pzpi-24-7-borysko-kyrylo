#pragma once

namespace pasture {

enum class Metric { AirTemperature, SoilMoisture, WaterLevel };
enum class ReadingError { None, SensorFailure, NonFinite, OutOfRange, InvalidAdc, InvalidMetric };

// Некоректне значення — NaN усередині модуля; публікувати його як число заборонено.
struct Reading {
  Metric metric;
  float value;
  ReadingError error;
  bool valid() const { return error == ReadingError::None; }
};

constexpr int kAdcMaximum = 4095;
const char* metricCode(Metric metric);
const char* metricUnit(Metric metric);
const char* errorCode(ReadingError error);
Reading invalidReading(Metric metric, ReadingError error);
Reading validateValue(Metric metric, float value);
Reading percentageFromAdc(Metric metric, int raw);
Reading temperatureReading(float value, bool sensorOk);

}  // namespace pasture
