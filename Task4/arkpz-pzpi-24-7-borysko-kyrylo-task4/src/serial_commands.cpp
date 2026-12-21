#include "serial_commands.h"

#include <utility>

namespace pasture {
namespace {
bool space(char c) { return c == ' ' || c == '\t'; }
bool tokenize(const std::string& line, std::vector<std::string>& tokens) {
  size_t i = 0;
  while (i < line.size()) {
    while (i < line.size() && space(line[i])) ++i;
    if (i == line.size()) break;
    if (tokens.size() == 3) return false;
    std::string token;
    const bool quoted = line[i] == '"';
    if (quoted) ++i;
    bool closed = !quoted;
    while (i < line.size()) {
      char c = line[i++];
      if (quoted && c == '"') { closed = true; break; }
      if (!quoted && space(c)) break;
      if (!quoted && c == '"') return false;
      if (quoted && c == '\\') {
        if (i == line.size() || (line[i] != '\\' && line[i] != '"')) return false;
        c = line[i++];
      }
      if (static_cast<unsigned char>(c) < 32 || c == 127) return false;
      token += c;
    }
    if (!closed || (quoted && i < line.size() && !space(line[i]))) return false;
    tokens.push_back(std::move(token));
  }
  return true;
}
const char* loadText(LoadResult state) {
  switch (state) {
    case LoadResult::Loaded: return "налаштування завантажено";
    case LoadResult::Missing: return "типові значення, запис ще відсутній";
    case LoadResult::Invalid: return "запис непридатний, діють типові значення";
    case LoadResult::Unavailable: return "сховище недоступне, діють типові значення";
  }
  return "стан невідомий";
}
}  // namespace

bool CommandInput::push(char c, std::string& line, bool& rejected) {
  if (c == '\r' || c == '\n') {
    if (length_ == 0 && !rejected_) return false;
    rejected = rejected_;
    line.assign(rejected_ ? "" : bytes_.data(), rejected_ ? 0 : length_);
    bytes_.fill(0); length_ = 0; rejected_ = false;
    return true;
  }
  if (rejected_) return false;  // Відкинути всю завелику/непридатну команду, не виконувати суфікс.
  if (c == '\b' || c == 127) {
    if (length_) bytes_[--length_] = 0;
    return false;
  }
  if ((static_cast<unsigned char>(c) < 32 && c != '\t') || length_ == bytes_.size()) {
    bytes_.fill(0); length_ = 0; rejected_ = true; return false;
  }
  bytes_[length_++] = c;
  return false;
}

LoadResult SerialCommands::begin() {
  resetPending_ = false;
  Settings candidate;
  loadResult_ = store_.load(candidate);
  if (loadResult_ == LoadResult::Loaded && validateSettings(candidate)) loadResult_ = LoadResult::Invalid;
  settings_ = loadResult_ == LoadResult::Loaded ? candidate : Settings{};
  return loadResult_;
}

CommandReply SerialCommands::persist(const Settings& candidate, bool force) {
  if (const char* error = validateSettings(candidate)) return {error};
  if (!force && candidate == settings_) return {"Без змін."};
  if (!store_.save(candidate)) return {"Помилка NVS: налаштування не змінено."};
  settings_ = candidate;
  loadResult_ = LoadResult::Loaded;
  return {"Налаштування збережено."};
}

CommandReply SerialCommands::rejectInput() {
  resetPending_ = false;
  return {"Команду відхилено: до 384 байтів, без керувальних символів."};
}

CommandReply SerialCommands::execute(const std::string& line, const DeviceStatus& status) {
  std::vector<std::string> tokens;
  if (line.size() > kMaxCommandBytes || !tokenize(line, tokens)) {
    resetPending_ = false;
    return {"Некоректна команда або лапки. Введіть help."};
  }
  if (tokens.empty()) return {""};
  const std::string& command = tokens[0];
  const bool confirm = resetPending_ && static_cast<uint32_t>(status.uptimeMs - resetAt_) <= 30000;
  resetPending_ = false;  // Підтвердження має бути наступною непорожньою командою.
  if (command == "reset-config") {
    if (tokens.size() == 1) {
      resetPending_ = true; resetAt_ = status.uptimeMs;
      return {"Для скидання введіть наступною командою reset-config CONFIRM протягом 30 с."};
    }
    if (tokens.size() != 2 || tokens[1] != "CONFIRM" || !confirm) return {"Скидання не підтверджено або час вичерпано."};
    return persist(Settings{}, true);
  }
  if (command == "help" && tokens.size() == 1) return {
    "help | status | config | wifi \"SSID\" \"PASSWORD\" | server \"https://host[/path]\"\n"
    "interval <2..3600 с> | send-interval <вимірювання..86400 с> | sample | restart\n"
    "reset-config → reset-config CONFIRM (30 с). Для відкритої мережі пароль \"\".\n"
    "Команди не повторюються виводом; не вводьте реальні секрети в публічний Wokwi."};
  if (command == "config" && tokens.size() == 1) return {
    "SSID: " + (settings_.wifiSsid.empty() ? "не задано" : settings_.wifiSsid) +
    "\nПароль Wi-Fi: " + (settings_.wifiPassword.empty() ? "не задано" : "задано (приховано)") +
    "\nСервер: " + (settings_.serverUrl.empty() ? "не задано" : settings_.serverUrl) +
    "\nВимірювання, с: " + std::to_string(settings_.sampleIntervalMs / 1000) +
    "\nВідправлення, с: " + std::to_string(settings_.sendIntervalMs / 1000)};
  if (command == "status" && tokens.size() == 1) return {
    "Час роботи, мс: " + std::to_string(status.uptimeMs) + "\nЗразків: " + std::to_string(status.samples) +
    "\nDHT22 GPIO" + std::to_string(config::kDhtPin) + (status.sensorReady ? ": готовий до читання" : ": очікування безпечного інтервалу") +
    "\nNVS: " + loadText(loadResult_)};
  if (command == "sample" && tokens.size() == 1) return {"Вимірювання заплановано з урахуванням інтервалу DHT22.", CommandAction::Sample};
  if (command == "restart" && tokens.size() == 1) return {"Перезавантаження ESP32…", CommandAction::Restart};
  Settings candidate = settings_;
  if (command == "wifi" && tokens.size() == 3) {
    candidate.wifiSsid = tokens[1]; candidate.wifiPassword = tokens[2];
    return persist(candidate);
  }
  if (command == "server" && tokens.size() == 2) {
    candidate.serverUrl = tokens[1]; return persist(candidate);
  }
  if ((command == "interval" || command == "send-interval") && tokens.size() == 2) {
    uint32_t seconds = 0;
    if (!parseSeconds(tokens[1], seconds) || seconds > kMaxSendSeconds) return {"Інтервал має бути допустимим цілим числом секунд."};
    if (command == "interval") candidate.sampleIntervalMs = seconds * 1000;
    else candidate.sendIntervalMs = seconds * 1000;
    return persist(candidate);
  }
  return {"Невідома команда або кількість аргументів. Введіть help."};
}
}  // namespace pasture
