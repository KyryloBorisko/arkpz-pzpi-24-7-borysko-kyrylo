#include <Arduino.h>
#include "device_config.h"
#include "sensor_reader.h"
#include "settings_store.h"
#include "serial_commands.h"
#include "sample_schedule.h"
#include "telemetry_storage.h"
#include "esp_network.h"
#include "esp_ble.h"

namespace {
pasture::SensorReader sensors;
pasture::NvsSettingsStore settingsStore;
pasture::SerialCommands commands(settingsStore);
pasture::CommandInput commandInput;
pasture::SampleSchedule schedule(0);
uint32_t sampleCount = 0;
bool manualSample = false;
pasture::Identity identity;
pasture::NvsIdentityStore identityStore;
pasture::LittleFsQueueFiles queueFiles;
pasture::TelemetryQueue telemetryQueue(queueFiles);
pasture::BootTimeSource timeSource;
std::string bootId;
uint64_t sequence = 0;
pasture::NetworkCredentials networkCredentials;
pasture::NvsNetworkStore networkStore;
pasture::EspCertificateValidator certificateValidator;
pasture::NetworkCommands networkCommands(networkCredentials, networkStore, certificateValidator);
pasture::EspNetwork network;
pasture::EspBle ble;

void capture(const pasture::Reading& reading, uint64_t tick) {
  if (!reading.valid() || !identity.valid()) return;
  if (sequence > uint64_t(INT64_MAX)) { Serial.println("Вичерпано sample_seq; потрібний restart."); return; }
  pasture::TelemetryRecord row;
  if (!pasture::captureRecord(reading, identity, bootId, sequence++, tick, pasture::randomUuid(), row)) {
    Serial.println("Запис телеметрії відхилено."); return;
  }
  if (timeSource.resolve(row.boot, row.tickMs, row.measuredAt, row.timeQuality) && !pasture::signRecord(row, identity)) {
    Serial.println("Помилка підпису; запис не додано."); return;
  }
  if (!telemetryQueue.append(row)) Serial.println(telemetryQueue.error.c_str());
}

pasture::DeviceStatus deviceStatus(uint32_t now) {
  pasture::DeviceStatus status;
  status.uptimeMs = now;
  status.samples = sampleCount;
  status.sensorReady = schedule.ready(now);
  return status;
}

void printReading(const pasture::Reading& reading) {
  Serial.print(pasture::metricCode(reading.metric));
  if (reading.valid()) {
    Serial.print(" value=");
    Serial.print(reading.value, 2);
    Serial.print(" unit=");
    Serial.print(pasture::metricUnit(reading.metric));
    Serial.println(" status=valid");
  } else {
    Serial.print(" value=unavailable status=invalid error=");
    Serial.println(pasture::errorCode(reading.error));
  }
}
}  // namespace

void setup() {
  Serial.begin(pasture::config::kSerialBaud);
  sensors.begin();
  schedule = pasture::SampleSchedule(millis());
  commands.begin();
  bootId = pasture::randomUuid();
  if (!identityStore.load(identity)) Serial.println("Ідентичність NVS непридатна; автоматичного перезапису немає.");
  if (!queueFiles.begin()) Serial.println("LittleFS недоступне; неформатовані/пошкоджені дані не стираються.");
  if (!telemetryQueue.restore()) Serial.println(telemetryQueue.error.c_str());
  if (!networkStore.load(networkCredentials)) Serial.println("Мережевий NVS непридатний; credentials не перезаписано.");
  if (!network.begin()) Serial.println("Не вдалося запустити фоновий HTTPS; буфер зберігається.");
  Serial.printf("DHT22: GPIO%u, model=DHT22\n", static_cast<unsigned>(pasture::config::kDhtPin));
  Serial.println("Pasture Monitor: збір, Ed25519, LittleFS, Wi-Fi/SNTP та перевірений HTTPS.");
  Serial.println("Телеметрія: identity FARM_UUID STATION_UUID DEPLOYMENT_UUID; sign-key HEX_SEED; utc UNIX_SECONDS");
  Serial.println("Діагностика: telemetry-info; buffer-info; buffer-peek. Реальні ключі не вводити у публічний Wokwi.");
  Serial.println(commands.execute("status", deviceStatus(millis())).text.c_str());
  Serial.println("Введіть help. Команди доступні також під час прогріву датчика.");
}

void loop() {
  // Ліміт байтів за ітерацію не дозволяє потоку Serial витіснити вимірювання.
  for (unsigned processed = 0; processed < 64 && Serial.available(); ++processed) {
    std::string line;
    bool rejected = false;
    if (!commandInput.push(static_cast<char>(Serial.read()), line, rejected)) continue;
    std::string bleReply;
    if (!rejected && ble.command(line, pasture::monotonicMs(), identity, bootId, telemetryQueue, bleReply)) {
      commands.rejectInput(); Serial.println(bleReply.c_str()); continue;
    }
    std::string networkReply;
    if (!rejected && (line == "send" || line == "network-info" || networkCommands.execute(line, networkReply))) {
      commands.rejectInput();
      if (line == "send") { network.requestSend(); Serial.println("Надсилання заплановано; backoff залишається чинним."); }
      else if (line == "network-info") {
        Serial.println(network.status().c_str());
        Serial.printf("Токен: %s; CA: %s\n", networkCredentials.token.empty() ? "відсутній" : "налаштовано", networkCredentials.caPem.empty() ? "відсутній" : "налаштовано");
      } else Serial.println(networkReply.c_str());
      continue;
    }
    pasture::TelemetryCommands telemetryCommands(identity, identityStore, telemetryQueue, timeSource, bootId);
    std::string telemetryReply;
    if (!rejected && telemetryCommands.execute(line, pasture::monotonicMs(), telemetryReply)) {
      // Будь-яка інша команда також скасовує підтвердження reset-config.
      commands.rejectInput();
      Serial.println(telemetryReply.c_str());
      continue;
    }
    const pasture::CommandReply reply = rejected ? commands.rejectInput() : commands.execute(line, deviceStatus(millis()));
    if (!reply.text.empty()) Serial.println(reply.text.c_str());
    if (line == "status") Serial.println(network.status().c_str());
    if (line == "help") Serial.println("identity FARM_UUID STATION_UUID DEPLOYMENT_UUID | sign-key HEX_SEED | utc UNIX_SECONDS | telemetry-info | buffer-info | buffer-peek");
    if (line == "help") Serial.println("send | network-info | station-token TOKEN | tls-ca-begin | tls-ca-add BASE64_FRAGMENT | tls-ca-save");
    if (line == "help") Serial.println("ble-open | ble-info | ble-close (локальне вікно 120 с, захищене спарювання)");
    if (reply.action == pasture::CommandAction::Sample) manualSample = true;
    if (reply.action == pasture::CommandAction::Restart) {
      Serial.flush();
      ESP.restart();
      return;
    }
  }
  const uint32_t now = millis();
  if (schedule.ready(now) && (manualSample || schedule.due(now, commands.settings().sampleIntervalMs))) {
    manualSample = false;
    const pasture::SensorSample sample = sensors.read();
    const uint64_t tick = pasture::monotonicMs();
    schedule.mark(millis());  // Мінімум DHT22 відраховується після завершення читання.
    ++sampleCount;
    Serial.printf("\nЗразок uptime_ms=%lu (не UTC)\n", static_cast<unsigned long>(sample.uptimeMs));
    printReading(sample.temperature);
    if (!sample.temperature.valid()) {
      Serial.printf("DHT22: GPIO%u driver_status=%u (%s)\n",
                    static_cast<unsigned>(pasture::config::kDhtPin),
                    static_cast<unsigned>(sample.dhtStatus), sample.dhtStatusText);
    }
    printReading(sample.soil);
    printReading(sample.water);
    capture(sample.temperature, tick);
    capture(sample.soil, tick);
    capture(sample.water, tick);
    if (!identity.valid()) Serial.println("Телеметрію не накопичено: налаштуйте ідентифікатори та ключ.");
  }
  network.poll(commands.settings(), networkCredentials, identity, bootId, timeSource, telemetryQueue);
  ble.poll(pasture::monotonicMs(), telemetryQueue);
  yield();  // Віддати керування; очікування інтервалу не блокує обробку Serial.
}
