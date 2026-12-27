// Використовує ті самі фіксовані записи й підписи, що й тест Task4.
#define main task4_ble_test_main
#include "test_main.cpp"
#undef main

#include <iostream>

int main() {
  JsonDocument output;
  auto cases = output.to<JsonArray>();
  for (const unsigned mtu : {23, 64, 247, 517}) {
    Fixture fixture;
    auto vector = cases.add<JsonObject>();
    vector["mtu"] = mtu;
    const auto info = fixture.ble.information(1, secure, fixture.queue);
    vector["information"] = hexBytes(info.data(), info.size());
    if (fixture.ble.command({1}, 1, secure, fixture.queue) != BleStatus::Ok) return 1;
    const auto snapshot = nonce(fixture.ble.frame(mtu, 1, secure));
    auto capture = [&](const char* key) {
      auto frames = vector[key].to<JsonArray>();
      const unsigned length = u16(fixture.ble.frame(mtu, 1, secure), 8);
      for (unsigned offset = 0; offset < length;) {
        if (offset && fixture.ble.command(command(3, snapshot, offset), 1, secure, fixture.queue) != BleStatus::Ok) return false;
        const auto frame = fixture.ble.frame(mtu, 1, secure);
        const unsigned count = u16(frame, 10);
        if (!count) return false;
        frames.add(hexBytes(frame.data(), frame.size()));
        offset += count;
      }
      return true;
    };
    if (!capture("manifest")) return 2;
    if (fixture.ble.command(command(2, snapshot, 0, 2), 1, secure, fixture.queue) != BleStatus::Ok) return 3;
    if (!capture("page")) return 4;
  }
  std::string text;
  serializeJson(output, text);
  std::cout << text << '\n';
}

