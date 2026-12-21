#include "telemetry.h"
#include <ArduinoJson.h>
#include <Ed25519.h>
#include <sstream>

namespace pasture {
std::string encodeIdentity(const Identity& i) {
  JsonDocument d; d["format"] = 1;
  d["farm"] = i.farm; d["station"] = i.station; d["deployment"] = i.deployment;
  d["seed"] = i.hasKey ? hexBytes(i.seed, 32) : "";
  std::string out; serializeJson(d, out); return out;
}
bool decodeIdentity(const std::string& text, Identity& target) {
  JsonDocument d;
  if (text.size() > 512 || deserializeJson(d, text) || d["format"].as<int>() != 1) return false;
  Identity i; i.farm = d["farm"].as<std::string>(); i.station = d["station"].as<std::string>();
  i.deployment = d["deployment"].as<std::string>();
  const bool empty = i.farm.empty() && i.station.empty() && i.deployment.empty();
  if (!empty && (!uuidValid(i.farm) || !uuidValid(i.station) || !uuidValid(i.deployment))) return false;
  const auto seed = d["seed"].as<std::string>();
  if (!seed.empty()) { if (!seedFromHex(seed, i.seed)) return false; i.hasKey = true; }
  target = i; return true;
}
bool TelemetryCommands::execute(const std::string& line, uint64_t tick, std::string& reply) {
  if (line.size() > 384) { reply = "Команда завелика; секрети не відображаються."; return true; }
  for (unsigned char c : line) {
    if ((c < 32 && c != '\t') || c == 127) { reply = "Керувальні символи заборонено."; return true; }
  }
  std::istringstream input(line); std::string command, arg; input >> command;
  if (command != "identity" && command != "sign-key" && command != "utc" &&
      command != "buffer-info" && command != "buffer-peek" && command != "telemetry-info") return false;
  std::vector<std::string> args;
  while (input >> arg) {
    if (args.size() == 3) { reply = "Забагато аргументів."; return true; }
    args.push_back(arg);
  }
  reply = "Некоректні аргументи; конфігурацію не змінено.";
  if (command == "identity" || command == "sign-key") {
    Identity next = identity_;
    if (command == "identity") {
      if (args.size() != 3) return true;
      next.farm = normalizedUuid(args[0]); next.station = normalizedUuid(args[1]); next.deployment = normalizedUuid(args[2]);
      if (!uuidValid(next.farm) || !uuidValid(next.station) || !uuidValid(next.deployment)) return true;
    } else {
      if (args.size() != 1 || !seedFromHex(args[0], next.seed)) return true;
      next.hasKey = true;
    }
    if (queue_.size()) { reply = "Зміна ідентичності/ключа заборонена, доки буфер не порожній."; return true; }
    if (!queue_.error.empty()) { reply = "Спочатку усуньте помилку сховища; ідентичність збережено."; return true; }
    if (!store_.save(next)) { reply = "Помилка NVS; попередню ідентичність збережено."; return true; }
    identity_ = next; reply = "Ідентичність збережено; секрет не відображається."; return true;
  }
  if (command == "utc") {
    if (args.size() != 1 || args[0].empty() || args[0].size() > 10) return true;
    uint64_t seconds = 0;
    for (char c : args[0]) { if (c < '0' || c > '9') return true; seconds = seconds * 10 + c - '0'; }
    if (!clock_.anchor(boot_, tick, seconds)) return true;
    const bool ok = queue_.finalize(clock_, identity_);
    reply = ok ? "Прив'язку UTC прийнято (estimated); записи цього запуску підписано." : "UTC прийнято; помилка підпису/сховища: " + queue_.error;
    return true;
  }
  if (!args.empty()) return true;
  if (command == "buffer-info") {
    reply = "Буфер: " + std::to_string(queue_.size()) + "/" + std::to_string(kQueueCapacity) +
            "; без UTC=" + std::to_string(queue_.pending()) + "; невідновний час попередніх запусків=" +
            std::to_string(queue_.blocked(boot_)) + "; стан=" + (queue_.error.empty() ? "готовий" : queue_.error);
  } else if (command == "buffer-peek") {
    TelemetryRecord r; reply = queue_.first(r) ? wireRecord(r) : "Підписаних записів немає; без UTC записи не готові до надсилання.";
  } else {
    reply = "boot_id=" + boot_ + "; ідентичність=" + (identity_.valid() ? "готова" : "не налаштована") +
            "; farm_id=" + identity_.farm + "; station_id=" + identity_.station + "; deployment_id=" + identity_.deployment +
            "; ключ=" + (identity_.hasKey ? "налаштовано" : "відсутній");
    if (identity_.hasKey) {
      uint8_t publicKey[32]; Ed25519::derivePublicKey(publicKey, identity_.seed);
      reply += "; public_key_ed25519=" + hexBytes(publicKey, sizeof(publicKey));
    }
  }
  return true;
}
}  // namespace pasture
