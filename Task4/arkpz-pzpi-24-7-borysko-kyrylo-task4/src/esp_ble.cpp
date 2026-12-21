#include "esp_ble.h"
#include "telemetry_storage.h"
#include <Arduino.h>
#include <NimBLEDevice.h>
#include <esp_system.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <cstring>

namespace pasture {
namespace {
struct Control {
  uint8_t bytes[8]; uint8_t size;
  uint16_t peer; uint32_t epoch;
};
// Callbacks не торкаються LittleFS/TelemetryQueue. Лише короткі копії кешу та RTOS-черга.
struct Runtime {
  portMUX_TYPE mutex = portMUX_INITIALIZER_UNLOCKED;
  bool initialized = false, active = false, authenticated = false, busy = false;
  uint64_t deadline = 0;
  uint32_t epoch = 0, passkey = 0;
  uint16_t peer = BLE_HS_CONN_HANDLE_NONE, mtu = 23;
  uint8_t information[20]{}, data[kBleFrameLimit]{};
  uint16_t dataSize = kBleHeaderSize;
  QueueHandle_t commands = nullptr;
  NimBLEServer* server = nullptr;
  NimBLECharacteristic* info = nullptr;
  NimBLECharacteristic* control = nullptr;
  NimBLECharacteristic* output = nullptr;
} runtime;
const BleSecurity secure{true, true, 16};
void cacheData(const std::vector<uint8_t>& bytes) {
  portENTER_CRITICAL(&runtime.mutex);
  runtime.dataSize = bytes.size(); std::memcpy(runtime.data, bytes.data(), bytes.size());
  portEXIT_CRITICAL(&runtime.mutex);
}
bool permitted(const NimBLEConnInfo& peer) {
  const uint64_t now = monotonicMs();
  portENTER_CRITICAL(&runtime.mutex);
  const bool allowed = runtime.active && now < runtime.deadline && runtime.peer == peer.getConnHandle();
  portEXIT_CRITICAL(&runtime.mutex);
  return allowed && peer.isEncrypted() && peer.isAuthenticated() && peer.getSecKeySize() == 16;
}
class ServerCallbacks : public NimBLEServerCallbacks {
  void onConnect(NimBLEServer* server, NimBLEConnInfo& peer) override {
    portENTER_CRITICAL(&runtime.mutex);
    const bool allowed = runtime.active && monotonicMs() < runtime.deadline && runtime.peer == BLE_HS_CONN_HANDLE_NONE;
    if (allowed) { runtime.peer = peer.getConnHandle(); runtime.authenticated = false; runtime.mtu = 23; }
    portEXIT_CRITICAL(&runtime.mutex);
    if (!allowed) { server->disconnect(peer.getConnHandle()); return; }
    NimBLEDevice::startSecurity(peer.getConnHandle());
  }
  void onDisconnect(NimBLEServer*, NimBLEConnInfo& peer, int) override {
    portENTER_CRITICAL(&runtime.mutex);
    if (runtime.peer == peer.getConnHandle()) { runtime.active = false; runtime.authenticated = false; runtime.peer = BLE_HS_CONN_HANDLE_NONE; }
    portEXIT_CRITICAL(&runtime.mutex);
  }
  uint32_t onPassKeyDisplay() override {
    portENTER_CRITICAL(&runtime.mutex); const auto passkey = runtime.passkey; portEXIT_CRITICAL(&runtime.mutex);
    return passkey; // Вже показано тільки на локальний Serial у відповідь на ble-open.
  }
  void onConfirmPassKey(NimBLEConnInfo& peer, uint32_t) override {
    // DisplayOnly не має автоматично погоджувати Numeric Comparison/Just Works.
    NimBLEDevice::injectConfirmPasskey(peer, false);
  }
  void onAuthenticationComplete(NimBLEConnInfo& peer) override {
    const bool allowed = permitted(peer);
    portENTER_CRITICAL(&runtime.mutex);
    if (runtime.peer == peer.getConnHandle()) { runtime.authenticated = allowed; if (!allowed) runtime.active = false; }
    portEXIT_CRITICAL(&runtime.mutex);
    if (!allowed) NimBLEDevice::getServer()->disconnect(peer.getConnHandle());
  }
  void onMTUChange(uint16_t mtu, NimBLEConnInfo& peer) override {
    portENTER_CRITICAL(&runtime.mutex);
    if (runtime.peer == peer.getConnHandle()) runtime.mtu = mtu;
    portEXIT_CRITICAL(&runtime.mutex);
  }
} serverCallbacks;
class CharacteristicCallbacks : public NimBLECharacteristicCallbacks {
  void onRead(NimBLECharacteristic* characteristic, NimBLEConnInfo& peer) override {
    const bool allowed = permitted(peer);
    uint8_t value[kBleFrameLimit]{}; size_t size = 20;
    if (characteristic == runtime.info) {
      if (allowed) { portENTER_CRITICAL(&runtime.mutex); std::memcpy(value, runtime.information, 20); portEXIT_CRITICAL(&runtime.mutex); }
    } else if (allowed) {
      portENTER_CRITICAL(&runtime.mutex); size = runtime.dataSize; std::memcpy(value, runtime.data, size); portEXIT_CRITICAL(&runtime.mutex);
    } else { size = kBleHeaderSize; value[0] = 1; value[1] = uint8_t(BleStatus::Denied); }
    characteristic->setValue(value, size);
  }
  void onWrite(NimBLECharacteristic* characteristic, NimBLEConnInfo& peer) override {
    if (!permitted(peer)) return;
    const auto value = characteristic->getValue();
    if (!value.size() || value.size() > 8) { cacheData(bleError(BleStatus::InvalidCommand)); return; }
    Control job{}; job.size = value.size(); job.peer = peer.getConnHandle(); std::memcpy(job.bytes, value.data(), value.size());
    portENTER_CRITICAL(&runtime.mutex);
    const bool busy = runtime.busy; job.epoch = runtime.epoch;
    if (!busy) runtime.busy = true;
    portEXIT_CRITICAL(&runtime.mutex);
    if (busy) return; // Клієнт має дочитати попередній відгук; не накопичуємо команди.
    cacheData(bleError(BleStatus::Busy));
    if (xQueueSend(runtime.commands, &job, 0) != pdTRUE) {
      portENTER_CRITICAL(&runtime.mutex); runtime.busy = false; portEXIT_CRITICAL(&runtime.mutex);
    }
  }
} characteristicCallbacks;
bool failedInitialization() {
  NimBLEDevice::deinit(true);
  if (runtime.commands) vQueueDelete(runtime.commands);
  runtime.commands = nullptr; runtime.server = nullptr;
  runtime.info = runtime.control = runtime.output = nullptr;
  return false;
}
bool initialize() {
  if (runtime.initialized) return true;
  // Сире Arduino-складання без цих налаштувань не знижує рівень захисту: BLE не відкриється.
#if MYNEWT_VAL_BLE_SM_SC_ONLY != 1 || MYNEWT_VAL_BLE_SM_LEGACY != 0
  return false;
#endif
  // Лінива ініціалізація: на старті Wokwi/ESP32 BLE вимкнено.
  if (!NimBLEDevice::init("Pasture Monitor")) return failedInitialization();
  runtime.server = NimBLEDevice::createServer(); if (!runtime.server) return failedInitialization();
  runtime.server->setCallbacks(&serverCallbacks, false); runtime.server->advertiseOnDisconnect(false);
  NimBLEDevice::setSecurityAuth(false, true, true); // Без постійних bonds; MITM, підтримка SC.
  NimBLEDevice::setSecurityIOCap(BLE_HS_IO_DISPLAY_ONLY); NimBLEDevice::setMTU(247);
  auto* service = runtime.server->createService(kBleService); if (!service) return failedInitialization();
  const uint32_t read = NIMBLE_PROPERTY::READ | NIMBLE_PROPERTY::READ_ENC | NIMBLE_PROPERTY::READ_AUTHEN;
  runtime.info = service->createCharacteristic(kBleInformation, read, 20);
  runtime.control = service->createCharacteristic(kBleControl,
    NIMBLE_PROPERTY::WRITE | NIMBLE_PROPERTY::WRITE_ENC | NIMBLE_PROPERTY::WRITE_AUTHEN, 8);
  runtime.output = service->createCharacteristic(kBleData, read, kBleFrameLimit);
  if (!runtime.info || !runtime.control || !runtime.output) return failedInitialization();
  for (auto* characteristic : {runtime.info, runtime.control, runtime.output}) characteristic->setCallbacks(&characteristicCallbacks);
  if (!service->start()) return failedInitialization();
  runtime.commands = xQueueCreate(1, sizeof(Control)); if (!runtime.commands) return failedInitialization();
  auto* advertising = NimBLEDevice::getAdvertising();
  advertising->addServiceUUID(kBleService); advertising->enableScanResponse(true); advertising->setName("Pasture Monitor");
  runtime.initialized = true; return true;
}
}
void EspBle::close() {
  protocol_.close(); opened_ = false;
  portENTER_CRITICAL(&runtime.mutex);
  const auto peer = runtime.peer;
  runtime.active = false; runtime.authenticated = false; runtime.busy = false; runtime.peer = BLE_HS_CONN_HANDLE_NONE;
  std::memset(runtime.information, 0, sizeof(runtime.information));
  portEXIT_CRITICAL(&runtime.mutex);
  cacheData(bleError(BleStatus::Closed));
  if (runtime.initialized) {
    NimBLEDevice::getAdvertising()->stop(); xQueueReset(runtime.commands);
    if (peer != BLE_HS_CONN_HANDLE_NONE) runtime.server->disconnect(peer);
  }
}
bool EspBle::command(const std::string& line, uint64_t now, const Identity& identity,
                     const std::string& boot, const TelemetryQueue& queue, std::string& reply) {
  if (line != "ble-open" && line != "ble-close" && line != "ble-info") return false;
  if (line == "ble-close") { close(); reply = "BLE закрито; вимірювання не вилучено."; return true; }
  if (line == "ble-info") { reply = protocol_.isOpen(now) ? "BLE: локальне вікно відкрите, потрібне захищене спарювання." : "BLE: закрито."; return true; }
  if (!identity.valid() || !queue.readable()) { reply = "BLE: потрібна налаштована станція та придатне сховище."; return true; }
  if (protocol_.isOpen(now)) { reply = "BLE вже відкрите; спочатку ble-close."; return true; }
  if (!initialize()) { close(); reply = "BLE недоступне; перевірка радіозв'язку потребує справжнього ESP32."; return true; }
  const uint32_t nonce = esp_random() | 1;
  // Час lazy init не віднімається від 120-секундного вікна.
  now = monotonicMs();
  if (!protocol_.open({identity.farm, identity.station, boot}, now, nonce)) { reply = "BLE: некоректна ідентичність."; return true; }
  opened_ = true;
  const uint32_t passkey = esp_random() % 1000000;
  NimBLEDevice::setSecurityPasskey(passkey);
  portENTER_CRITICAL(&runtime.mutex);
  runtime.active = true; runtime.authenticated = false; runtime.deadline = now + kBleWindowMs;
  runtime.epoch = nonce; runtime.passkey = passkey; runtime.peer = BLE_HS_CONN_HANDLE_NONE; runtime.mtu = 23;
  portEXIT_CRITICAL(&runtime.mutex);
  const auto info = protocol_.information(now, secure, queue);
  portENTER_CRITICAL(&runtime.mutex); std::memcpy(runtime.information, info.data(), info.size()); portEXIT_CRITICAL(&runtime.mutex);
  cacheData(bleError(BleStatus::NoSnapshot));
  if (!NimBLEDevice::getAdvertising()->start(kBleWindowMs)) { close(); reply = "BLE: не вдалося розпочати advertising."; return true; }
  char text[180]; std::snprintf(text, sizeof(text), "BLE відкрите на 120 с. Одноразовий код спарювання: %06lu. Введіть його на телефоні; не публікуйте.", static_cast<unsigned long>(passkey));
  reply = text; return true;
}
void EspBle::poll(uint64_t now, const TelemetryQueue& queue) {
  portENTER_CRITICAL(&runtime.mutex);
  const bool active = runtime.active, authenticated = runtime.authenticated;
  const auto peer = runtime.peer; const auto epoch = runtime.epoch; const auto mtu = runtime.mtu;
  portEXIT_CRITICAL(&runtime.mutex);
  if (opened_ && (!active || !protocol_.isOpen(now))) { close(); Serial.println("BLE-вікно закрито; дані збережено."); return; }
  if (!active) return;
  if (authenticated && now >= nextInformation_) {
    const auto info = protocol_.information(now, secure, queue);
    if (info.size() == 20) { portENTER_CRITICAL(&runtime.mutex); std::memcpy(runtime.information, info.data(), 20); portEXIT_CRITICAL(&runtime.mutex); }
    nextInformation_ = now + 100;
  }
  Control job{};
  if (xQueueReceive(runtime.commands, &job, 0) == pdTRUE) {
    if (authenticated && job.peer == peer && job.epoch == epoch) {
      protocol_.command(std::vector<uint8_t>(job.bytes, job.bytes + job.size), now, secure, queue);
      cacheData(protocol_.frame(mtu, now, secure));
    } else cacheData(bleError(BleStatus::Denied));
    portENTER_CRITICAL(&runtime.mutex); runtime.busy = false; portEXIT_CRITICAL(&runtime.mutex);
  }
}
}  // namespace pasture
