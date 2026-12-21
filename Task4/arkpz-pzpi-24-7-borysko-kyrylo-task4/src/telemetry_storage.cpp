#include "telemetry_storage.h"
#include <Arduino.h>
#include <Preferences.h>
#include <LittleFS.h>
#include <esp_partition.h>
#include <esp_system.h>
#include <esp_timer.h>
#include <cerrno>
#include <cstdio>

namespace pasture {
namespace {
String slotPath(unsigned slot) { char path[20]; snprintf(path, sizeof(path), "/r%02u.json", slot); return String(path); }
// Форматування дозволене лише для повністю стертої нової партиції, не за будь-якої помилки mount.
bool erasedPartition() {
  const esp_partition_t* p = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_SPIFFS, "spiffs");
  if (!p || p->size < 128 * 1024) return false;
  uint8_t bytes[256];
  for (size_t offset = 0; offset < p->size; offset += sizeof(bytes)) {
    if (esp_partition_read(p, offset, bytes, sizeof(bytes)) != ESP_OK) return false;
    for (uint8_t b : bytes) if (b != 0xff) return false;
  }
  return true;
}
}
bool NvsIdentityStore::load(Identity& i) {
  Preferences p; if (!p.begin("pasture4id", false)) return false;
  const size_t size = p.getBytesLength("identity");
  if (!size) { p.end(); return true; }
  if (size > 512) { p.end(); return false; }
  std::string text(size, '\0'); const bool read = p.getBytes("identity", &text[0], size) == size; p.end();
  return read && decodeIdentity(text, i);
}
bool NvsIdentityStore::save(const Identity& i) {
  const auto text = encodeIdentity(i); Identity checked;
  if (!decodeIdentity(text, checked)) return false;
  Preferences p; if (!p.begin("pasture4id", false)) return false;
  const bool ok = p.putBytes("identity", text.data(), text.size()) == text.size(); p.end(); return ok;
}
bool LittleFsQueueFiles::begin() {
  mounted_ = LittleFS.begin(false, "/littlefs", 8, "spiffs");
  if (!mounted_ && erasedPartition()) {
    Serial.println("Нова порожня партиція: ініціалізація LittleFS.");
    if (LittleFS.format()) mounted_ = LittleFS.begin(false, "/littlefs", 8, "spiffs");
  }
  return mounted_;
}
FileRead LittleFsQueueFiles::read(unsigned slot, std::string& text) {
  if (!mounted_) return FileRead::Error;
  // ENOENT відрізняється від відмови читання: I/O-помилка не означає вільний слот.
  const String path = String("/littlefs") + slotPath(slot);
  FILE* file = std::fopen(path.c_str(), "rb");
  if (!file) return errno == ENOENT ? FileRead::Missing : FileRead::Error;
  char bytes[2049]; const size_t count = std::fread(bytes, 1, sizeof(bytes), file);
  const bool ok = count && count <= 2048 && !std::ferror(file);
  std::fclose(file); if (ok) text.assign(bytes, count);
  return ok ? FileRead::Ok : FileRead::Error;
}
bool LittleFsQueueFiles::replace(unsigned slot, const std::string& text) {
  if (!mounted_ || slot >= kQueueCapacity || text.empty() || text.size() > 2048) return false;
  const auto path = slotPath(slot); const auto temporary = path + ".tmp";
  File file = LittleFS.open(temporary, "w"); if (!file) return false;
  const bool ok = file.write(reinterpret_cast<const uint8_t*>(text.data()), text.size()) == text.size();
  file.flush(); const bool failed = file.getWriteError(); file.close();
  // LittleFS rename замінює ціль атомарно; старий файл не видаляється перед rename.
  return ok && !failed && LittleFS.rename(temporary, path);
}
bool LittleFsQueueFiles::remove(unsigned slot) { return mounted_ && LittleFS.remove(slotPath(slot)); }
std::string randomUuid() {
  uint8_t bytes[16]; esp_fill_random(bytes, sizeof(bytes)); bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
  auto hex = hexBytes(bytes, sizeof(bytes));
  return hex.substr(0, 8) + "-" + hex.substr(8, 4) + "-" + hex.substr(12, 4) + "-" + hex.substr(16, 4) + "-" + hex.substr(20);
}
uint64_t monotonicMs() { return static_cast<uint64_t>(esp_timer_get_time()) / 1000; }
}  // namespace pasture
