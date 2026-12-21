#include <unity.h>
#include <cmath>
#include <limits>
#include <initializer_list>
#include "measurements.h"

using namespace pasture;

void setUp() {}
void tearDown() {}

void adc_endpoints_are_percentages() {
  for (Metric metric : {Metric::SoilMoisture, Metric::WaterLevel}) {
    TEST_ASSERT_FLOAT_WITHIN(0.001f, 0.0f, percentageFromAdc(metric, 0).value);
    TEST_ASSERT_FLOAT_WITHIN(0.001f, 100.0f, percentageFromAdc(metric, 4095).value);
    TEST_ASSERT_TRUE(percentageFromAdc(metric, 0).valid());
    TEST_ASSERT_TRUE(percentageFromAdc(metric, 4095).valid());
  }
}
void adc_midpoint_uses_float_division() {
  TEST_ASSERT_FLOAT_WITHIN(0.001f, 50.01221f, percentageFromAdc(Metric::SoilMoisture, 2048).value);
}
void adc_outside_range_is_not_clamped() {
  for (int raw : {-1, 4096}) {
    const Reading r = percentageFromAdc(Metric::WaterLevel, raw);
    TEST_ASSERT_FALSE(r.valid());
    TEST_ASSERT_TRUE(std::isnan(r.value));
    TEST_ASSERT_EQUAL_INT(static_cast<int>(ReadingError::InvalidAdc), static_cast<int>(r.error));
  }
}
void percentages_are_bounded() {
  TEST_ASSERT_FALSE(validateValue(Metric::SoilMoisture, -0.01f).valid());
  TEST_ASSERT_FALSE(validateValue(Metric::WaterLevel, 100.01f).valid());
}
void temperature_boundaries_and_zero_are_valid() {
  for (float value : {-40.0f, 0.0f, 24.5f, 80.0f}) TEST_ASSERT_TRUE(temperatureReading(value, true).valid());
  TEST_ASSERT_FALSE(temperatureReading(-40.1f, true).valid());
  TEST_ASSERT_FALSE(temperatureReading(80.1f, true).valid());
}
void non_finite_values_are_rejected() {
  TEST_ASSERT_FALSE(temperatureReading(std::numeric_limits<float>::quiet_NaN(), true).valid());
  TEST_ASSERT_FALSE(temperatureReading(std::numeric_limits<float>::infinity(), true).valid());
  TEST_ASSERT_FALSE(validateValue(Metric::WaterLevel, -std::numeric_limits<float>::infinity()).valid());
}
void failed_sensor_does_not_return_cached_value() {
  const Reading r = temperatureReading(24.5f, false);
  TEST_ASSERT_FALSE(r.valid());
  TEST_ASSERT_TRUE(std::isnan(r.value));
  TEST_ASSERT_EQUAL_INT(static_cast<int>(ReadingError::SensorFailure), static_cast<int>(r.error));
}
void metric_codes_and_units_match_backend() {
  TEST_ASSERT_EQUAL_STRING("air_temperature_c", metricCode(Metric::AirTemperature));
  TEST_ASSERT_EQUAL_STRING("soil_moisture_pct", metricCode(Metric::SoilMoisture));
  TEST_ASSERT_EQUAL_STRING("water_level_pct", metricCode(Metric::WaterLevel));
  TEST_ASSERT_EQUAL_STRING("Cel", metricUnit(Metric::AirTemperature));
  TEST_ASSERT_EQUAL_STRING("%", metricUnit(Metric::WaterLevel));
  TEST_ASSERT_FALSE(percentageFromAdc(Metric::AirTemperature, 2048).valid());
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(adc_endpoints_are_percentages);
  RUN_TEST(adc_midpoint_uses_float_division);
  RUN_TEST(adc_outside_range_is_not_clamped);
  RUN_TEST(percentages_are_bounded);
  RUN_TEST(temperature_boundaries_and_zero_are_valid);
  RUN_TEST(non_finite_values_are_rejected);
  RUN_TEST(failed_sensor_does_not_return_cached_value);
  RUN_TEST(metric_codes_and_units_match_backend);
  return UNITY_END();
}
