// Локальний інтеграційний executable. Не входить до прошивки й не замінює Wi-Fi ESP32.
#ifdef PASTURE_HOST_CLIENT
#include "transmission.h"
#include <ArduinoJson.h>
#include <cerrno>
#include <cstdio>
#include <iostream>
#include <iterator>
#ifdef _WIN32
#include <windows.h>
#endif
using namespace pasture;
namespace {
class Files : public QueueFiles {
 public:
  explicit Files(std::string directory) : directory_(directory) {}
  FileRead read(unsigned slot, std::string& text) override {
    FILE* file = std::fopen(path(slot).c_str(), "rb");
    if (!file) return errno == ENOENT ? FileRead::Missing : FileRead::Error;
    char bytes[2049]; size_t size = std::fread(bytes, 1, sizeof(bytes), file);
    bool ok = size && size <= 2048 && !std::ferror(file); std::fclose(file);
    if (ok) text.assign(bytes, size);
    return ok ? FileRead::Ok : FileRead::Error;
  }
  bool replace(unsigned slot, const std::string& text) override {
    const auto temporary = path(slot) + ".tmp";
    FILE* file = std::fopen(temporary.c_str(), "wb"); if (!file) return false;
    bool ok = std::fwrite(text.data(), 1, text.size(), file) == text.size();
    ok = std::fclose(file) == 0 && ok; if (!ok) return false;
#ifdef _WIN32
    return MoveFileExA(temporary.c_str(), path(slot).c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH);
#else
    return std::rename(temporary.c_str(), path(slot).c_str()) == 0;
#endif
  }
  bool remove(unsigned slot) override { return std::remove(path(slot).c_str()) == 0; }
 private:
  std::string directory_;
  std::string path(unsigned slot) { return directory_ + "/r" + std::to_string(slot) + ".json"; }
};
int fail() { std::cerr << "Local C++ operation rejected; no credentials logged.\n"; return 2; }
}
int main() {
  std::string input; char c;
  while (std::cin.get(c)) { if (input.size() >= 32768) return fail(); input += c; }
  JsonDocument request, result;
  if (deserializeJson(request, input)) return fail();
  const auto root = request["root"].as<std::string>();
  if (root.find(".local/") != 0 || root.find("..") != std::string::npos ||
      root.find_first_not_of(".local/abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") != std::string::npos) return fail();
  Files files(root); TelemetryQueue queue(files); if (!queue.restore()) return fail();
  const auto action = request["action"].as<std::string>();
  if (action == "sample" || action == "prepare" || action == "confirm") {
    Identity identity; identity.farm = request["farm_id"].as<std::string>(); identity.station = request["station_id"].as<std::string>();
    identity.deployment = request["deployment_id"].as<std::string>();
    identity.hasKey = seedFromHex(request["seed"].as<std::string>(), identity.seed);
    if (!identity.valid()) return fail();
    if (action == "sample") {
      const auto boot = request["boot_id"].as<std::string>(); BootTimeSource clock;
      if (!clock.anchor(boot, 1000, request["utc"].as<uint64_t>(), "synced")) return fail();
      if (request["ids"].size() != 3 || request["values"].size() != 3) return fail();
      const Metric metrics[] = {Metric::AirTemperature, Metric::SoilMoisture, Metric::WaterLevel};
      for (unsigned n = 0; n < 3; ++n) {
        TelemetryRecord row;
        if (!captureRecord(validateValue(metrics[n], request["values"][n].as<float>()), identity, boot, n, 1000,
                           request["ids"][n].as<std::string>(), row) ||
            !clock.resolve(boot, 1000, row.measuredAt, row.timeQuality) || !signRecord(row, identity) || !queue.append(row)) return fail();
      }
    } else {
      TelemetryBatch batch;
      if (!prepareBatch(queue, identity, batch)) return fail();
      if (action == "prepare") {
        JsonDocument body; deserializeJson(body, batch.body); result["batch"] = body;
      } else {
        std::string sent, response; serializeJson(request["sent"], sent); serializeJson(request["response"], response);
        if (sent != batch.body) return fail(); // Квитанція прив'язана до незмінного знімка пакета.
        const auto receipt = applyReceipt(queue, batch, request["status"].as<int>(), response);
        result["valid"] = receipt.valid; result["removed"] = receipt.removed;
        result["accepted"] = receipt.accepted; result["duplicates"] = receipt.duplicates;
      }
    }
  } else if (action != "status") return fail();
  result["queued"] = queue.size(); result["pending"] = queue.pending();
  std::string output; serializeJson(result, output); std::cout << output << '\n'; return 0;
}
#endif
