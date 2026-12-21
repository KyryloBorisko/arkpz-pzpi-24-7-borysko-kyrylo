#include "transmission.h"
#include <ArduinoJson.h>
#include <algorithm>
namespace pasture {
bool prepareBatch(const TelemetryQueue& queue, const Identity& identity, TelemetryBatch& target) {
  if (!identity.valid()) return false;
  TelemetryBatch batch; batch.rows = queue.ready(kSendBatchLimit);
  if (batch.rows.empty()) return false;
  JsonDocument document; document["station_id"] = identity.station;
  JsonArray items = document["items"].to<JsonArray>();
  for (const auto& row : batch.rows) {
    if (row.station != identity.station || row.farm != identity.farm) return false;
    JsonDocument wire;
    const auto text = wireRecord(row); // Перевірка збереженого підпису; без перепідписання.
    if (text.empty() || deserializeJson(wire, text)) return false;
    items.add(wire["item"].as<JsonObjectConst>());
  }
  serializeJson(document, batch.body); target = batch; return true;
}
std::string measurementEndpoint(const std::string& base) {
  Settings settings; settings.serverUrl = base;
  if (base.empty() || validateSettings(settings)) return "";
  std::string url = base;
  while (!url.empty() && url.back() == '/') url.pop_back();
  const auto slash = url.find('/', 8);
  const auto path = slash == std::string::npos ? "" : url.substr(slash);
  if (path.empty()) return url + "/api/v1/iot/measurements:batch";
  if (path == "/api/v1") return url + "/iot/measurements:batch";
  if (path == "/api/v1/iot/measurements:batch") return url;
  return "";
}
ReceiptResult applyReceipt(TelemetryQueue& queue, const TelemetryBatch& batch, int status, const std::string& response) {
  ReceiptResult result;
  result.message = "Підтвердження відхилено; записи збережено.";
  if (status != 200 || batch.rows.empty() || batch.rows.size() > kSendBatchLimit || response.size() > kResponseLimit) return result;
  JsonDocument d;
  if (deserializeJson(d, response) || !d.is<JsonObject>() || d.size() != 4 ||
      !d["accepted"].is<unsigned>() || !d["duplicates"].is<unsigned>() || !d["items"].is<JsonArray>()) return result;
  for (JsonPairConst field : d.as<JsonObjectConst>()) {
    const std::string name = field.key().c_str();
    if (name != "accepted" && name != "duplicates" && name != "ingest_revision" && name != "items") return result;
  }
  const unsigned accepted = d["accepted"].as<unsigned>(), duplicates = d["duplicates"].as<unsigned>();
  JsonArrayConst items = d["items"].as<JsonArrayConst>();
  if (accepted > batch.rows.size() || duplicates > batch.rows.size() ||
      accepted + duplicates != batch.rows.size() || items.size() != batch.rows.size()) return result;
  if (accepted) {
    if (!d["ingest_revision"].is<std::string>()) return result;
    const auto revision = d["ingest_revision"].as<std::string>();
    if (revision.empty() || revision.size() > 19 || revision[0] == '0' ||
        revision.find_first_not_of("0123456789") != std::string::npos ||
        (revision.size() == 19 && revision > "9223372036854775807")) return result;
  } else if (!d["ingest_revision"].isNull()) return result;
  std::vector<std::string> seen; unsigned countedAccepted = 0;
  for (JsonObjectConst item : items) {
    if (item.size() != 2 || !item["id"].is<std::string>() || !item["status"].is<std::string>()) return result;
    const auto id = item["id"].as<std::string>(), state = item["status"].as<std::string>();
    if (state != "accepted" && state != "duplicate") return result;
    if (std::find(seen.begin(), seen.end(), id) != seen.end()) return result;
    bool found = false;
    for (const auto& row : batch.rows) if (row.id == id) found = true;
    if (!found) return result;
    seen.push_back(id); countedAccepted += state == "accepted";
  }
  if (countedAccepted != accepted) return result;
  // Жодне видалення не починається до валідації всієї відповіді.
  result.valid = true; result.accepted = accepted; result.duplicates = duplicates;
  for (const auto& row : batch.rows) {
    if (!queue.acknowledgeConfirmed(row.id, row.signature)) {
      result.message = "Сервер підтвердив пакет; частину локальних файлів не вилучено, можливий безпечний повтор.";
      return result;
    }
    ++result.removed;
  }
  result.message = "Пакет підтверджено; вилучено лише підтверджені UUID."; return result;
}
bool SendSchedule::due(uint64_t now, uint32_t interval) const {
  return now >= retryAt_ && (requested_ || draining_ || now - lastCycle_ >= interval);
}
void SendSchedule::complete(uint64_t now, bool success) {
  requested_ = false; draining_ = true;
  if (success) { failures_ = 0; retryAt_ = now + 250; }
  else {
    failures_ = std::min(failures_ + 1, 7u);
    retryAt_ = now + std::min(uint64_t(5000) << (failures_ - 1), uint64_t(300000));
  }
}
void SendSchedule::empty(uint64_t now) { requested_ = false; draining_ = false; failures_ = 0; lastCycle_ = now; retryAt_ = now; }
bool tokenValid(const std::string& token) {
  if (token.size() < 16 || token.size() > 256) return false;
  for (char c : token) if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
      (c >= '0' && c <= '9') || c == '-' || c == '_' || c == '.')) return false;
  return true;
}
std::string encodeNetwork(const NetworkCredentials& credentials) {
  JsonDocument d; d["format"] = 1; d["token"] = credentials.token; d["ca"] = credentials.caPem;
  std::string text; serializeJson(d, text); return text;
}
bool decodeNetwork(const std::string& text, NetworkCredentials& target) {
  if (text.size() > 8192) return false;
  JsonDocument d;
  if (deserializeJson(d, text) || d["format"].as<int>() != 1 || !d["token"].is<std::string>() || !d["ca"].is<std::string>()) return false;
  NetworkCredentials c; c.token = d["token"].as<std::string>(); c.caPem = d["ca"].as<std::string>();
  if ((!c.token.empty() && !tokenValid(c.token)) || c.caPem.size() > 6000) return false;
  target = c; return true;
}
bool NetworkCommands::execute(const std::string& line, std::string& reply) {
  const auto space = line.find_first_of(" \t");
  const auto name = line.substr(0, space);
  if (name != "station-token" && name != "tls-ca-begin" && name != "tls-ca-add" && name != "tls-ca-save") return false;
  reply = "Некоректні мережеві параметри; секрети не відображаються.";
  if (line.size() > 384) return true;
  for (unsigned char c : line) if (c < 32 || c == 127) return true;
  const auto argument = space == std::string::npos ? "" : line.substr(space + 1);
  if (name == "tls-ca-begin" && argument.empty()) {
    collecting_ = true; staging_.clear(); reply = "Введіть Base64 DER кореневого CA порціями tls-ca-add; потім tls-ca-save."; return true;
  }
  if (name == "tls-ca-add") {
    if (!collecting_ || argument.empty() || argument.size() > 256 ||
        argument.find_first_not_of("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=") != std::string::npos) return true;
    if (staging_.size() + argument.size() > 4096) { staging_.clear(); collecting_ = false; reply = "CA завеликий; почніть введення знову."; return true; }
    staging_ += argument; reply = "Фрагмент CA прийнято."; return true;
  }
  NetworkCredentials next = credentials_;
  if (name == "station-token") { if (!tokenValid(argument)) return true; next.token = argument; }
  else if (name == "tls-ca-save" && argument.empty() && collecting_ && !staging_.empty()) {
    next.caPem = "-----BEGIN CERTIFICATE-----\n";
    for (size_t i = 0; i < staging_.size(); i += 64) next.caPem += staging_.substr(i, 64) + "\n";
    next.caPem += "-----END CERTIFICATE-----\n";
    if (!ca_.valid(next.caPem)) { reply = "CA не пройшов перевірку X.509; чинний CA збережено."; return true; }
  } else return true;
  if (!store_.save(next)) { reply = "Помилка NVS; попередні мережеві параметри збережено."; return true; }
  credentials_ = next;
  if (name == "tls-ca-save") { staging_.clear(); collecting_ = false; }
  reply = "Мережеві параметри збережено; секрети приховано."; return true;
}
}  // namespace pasture
