#include <unity.h>
#include <limits>
#include "settings.h"
#include "serial_commands.h"
#include "sample_schedule.h"

using namespace pasture;
void setUp() {}
void tearDown() {}

namespace {
// Лише синтетичні значення, не credentials робочого стенда.
const char* kPassword = "test-only-password";
struct MemoryStore : SettingsStore {
  std::vector<uint8_t> bytes;
  bool fail = false;
  bool unavailable = false;
  int writes = 0;
  LoadResult load(Settings& target) override {
    if (unavailable) return LoadResult::Unavailable;
    if (bytes.empty()) return LoadResult::Missing;
    return decodeSettings(bytes.data(), bytes.size(), target) ? LoadResult::Loaded : LoadResult::Invalid;
  }
  bool save(const Settings& settings) override {
    ++writes;
    if (fail) return false;
    bytes = encodeSettings(settings);
    return !bytes.empty();
  }
};
DeviceStatus at(uint32_t value) { DeviceStatus s; s.uptimeMs = value; return s; }
void hidden(const std::string& text) { TEST_ASSERT_TRUE(text.find(kPassword) == std::string::npos); }
}

void defaults_are_safe_and_valid() {
  Settings s;
  TEST_ASSERT_NULL(validateSettings(s));
  TEST_ASSERT_EQUAL_UINT32(5000, s.sampleIntervalMs);
  TEST_ASSERT_EQUAL_UINT32(60000, s.sendIntervalMs);
  TEST_ASSERT_TRUE(s.wifiPassword.empty() && s.serverUrl.empty());
}
void ssid_byte_bounds_and_controls() {
  Settings s; s.wifiSsid.assign(32, 'a'); TEST_ASSERT_NULL(validateSettings(s));
  s.wifiSsid += 'a'; TEST_ASSERT_NOT_NULL(validateSettings(s));
  s.wifiSsid = "bad\nssid"; TEST_ASSERT_NOT_NULL(validateSettings(s));
}
void password_open_and_length_bounds() {
  Settings s; s.wifiSsid = "demo";
  for (size_t length : {0u, 8u, 63u}) { s.wifiPassword.assign(length, 'a'); TEST_ASSERT_NULL(validateSettings(s)); }
  for (size_t length : {7u, 64u}) { s.wifiPassword.assign(length, 'a'); TEST_ASSERT_NOT_NULL(validateSettings(s)); }
  s.wifiPassword = "bad\npassword"; TEST_ASSERT_NOT_NULL(validateSettings(s));
  s.wifiPassword = "test-pass"; s.wifiSsid.clear(); TEST_ASSERT_NOT_NULL(validateSettings(s));
}
void server_url_validation() {
  Settings s;
  for (const char* value : {"", "https://example.invalid", "https://example.invalid:8443/api/v1", "https://127.0.0.1:443/"}) {
    s.serverUrl = value; TEST_ASSERT_NULL(validateSettings(s));
  }
  for (const char* value : {"http://example.invalid", "https://", "https://user:secret@host", "https://host?q=secret",
       "https://host/#x", "https://a..b", "https://-host", "https://host.", "https://host:0", "https://host:65536",
       "https://host:abc", "https://host:443:9", "https://host/ space", "https://host\\path"}) {
    s.serverUrl = value; TEST_ASSERT_NOT_NULL(validateSettings(s));
  }
  s.serverUrl = "https://host/" + std::string(192, 'a'); TEST_ASSERT_NOT_NULL(validateSettings(s));
}
void interval_bounds_and_consistency() {
  Settings s;
  s.sampleIntervalMs = 2000; s.sendIntervalMs = 2000; TEST_ASSERT_NULL(validateSettings(s));
  s.sampleIntervalMs = 3600000; s.sendIntervalMs = 86400000; TEST_ASSERT_NULL(validateSettings(s));
  s.sampleIntervalMs = 3600001; TEST_ASSERT_NOT_NULL(validateSettings(s));
  s.sampleIntervalMs = 1999; TEST_ASSERT_NOT_NULL(validateSettings(s));
  s = Settings{}; s.sendIntervalMs = 86401000; TEST_ASSERT_NOT_NULL(validateSettings(s));
  s.sendIntervalMs = 4000; TEST_ASSERT_NOT_NULL(validateSettings(s));
  s.sendIntervalMs = 5001; TEST_ASSERT_NOT_NULL(validateSettings(s));
}
void number_parser_rejects_overflow_and_non_integer() {
  uint32_t value = 123;
  for (const char* input : {"", "-2", "+2", "2.0", "2s", "4294967296", "9999999999999999999999"}) {
    TEST_ASSERT_FALSE(parseSeconds(input, value)); TEST_ASSERT_EQUAL_UINT32(123, value);
  }
  TEST_ASSERT_TRUE(parseSeconds("4294967295", value)); TEST_ASSERT_EQUAL_UINT32(UINT32_MAX, value);
}
void codec_roundtrip_and_all_truncations() {
  Settings s; s.wifiSsid = "Навчальна мережа"; s.wifiPassword = kPassword; s.serverUrl = "https://example.invalid/api/v1";
  const auto bytes = encodeSettings(s);
  Settings restored; TEST_ASSERT_TRUE(decodeSettings(bytes.data(), bytes.size(), restored)); TEST_ASSERT_TRUE(s == restored);
  for (size_t length = 0; length < bytes.size(); ++length) {
    Settings untouched; const Settings before = untouched;
    TEST_ASSERT_FALSE(decodeSettings(bytes.data(), length, untouched)); TEST_ASSERT_TRUE(before == untouched);
  }
}
void codec_maximum_size_and_invalid_record() {
  Settings s; s.wifiSsid.assign(32, 's'); s.wifiPassword.assign(63, 'p'); s.serverUrl = "https://a/" + std::string(182, 'a');
  const auto bytes = encodeSettings(s); TEST_ASSERT_EQUAL_UINT32(kMaxSettingsBytes, bytes.size());
  Settings restored; TEST_ASSERT_TRUE(decodeSettings(bytes.data(), bytes.size(), restored));
  for (unsigned offset : {0u, 4u, 13u, 5u}) {
    auto bad = bytes; bad[offset] = 0;
    const Settings before = restored;
    TEST_ASSERT_FALSE(decodeSettings(bad.data(), bad.size(), restored)); TEST_ASSERT_TRUE(before == restored);
  }
  auto extra = bytes; extra.push_back(0); TEST_ASSERT_FALSE(decodeSettings(extra.data(), extra.size(), restored));
  s.sampleIntervalMs = 1; TEST_ASSERT_TRUE(encodeSettings(s).empty());
}
void initial_load_handles_missing_invalid_and_unavailable() {
  MemoryStore store; SerialCommands commands(store);
  TEST_ASSERT_EQUAL_INT(static_cast<int>(LoadResult::Missing), static_cast<int>(commands.begin()));
  store.bytes = {1,2,3}; TEST_ASSERT_EQUAL_INT(static_cast<int>(LoadResult::Invalid), static_cast<int>(commands.begin()));
  TEST_ASSERT_TRUE(commands.settings() == Settings{});
  store.unavailable = true; TEST_ASSERT_EQUAL_INT(static_cast<int>(LoadResult::Unavailable), static_cast<int>(commands.begin()));
}
void help_status_and_config_do_not_write() {
  MemoryStore store; SerialCommands commands(store); commands.begin();
  for (const char* name : {"help", "status", "config"}) {
    const auto reply = commands.execute(name, at(10)); TEST_ASSERT_FALSE(reply.text.empty()); hidden(reply.text);
  }
  TEST_ASSERT_EQUAL_INT(0, store.writes);
}
void wifi_quotes_and_secret_redaction() {
  MemoryStore store; SerialCommands commands(store); commands.begin();
  hidden(commands.execute(std::string("wifi \"My Farm\" \"") + kPassword + "\"", at(0)).text);
  TEST_ASSERT_EQUAL_STRING("My Farm", commands.settings().wifiSsid.c_str());
  TEST_ASSERT_EQUAL_STRING(kPassword, commands.settings().wifiPassword.c_str());
  hidden(commands.execute("config", at(0)).text); hidden(commands.execute("status", at(0)).text);
  hidden(commands.execute(std::string("unknown ") + kPassword, at(0)).text);
  hidden(commands.execute(std::string("wifi \"bad\" \"") + kPassword, at(0)).text);
}
void wifi_open_network_and_clear() {
  MemoryStore store; SerialCommands commands(store); commands.begin();
  commands.execute("wifi \"Wokwi-GUEST\" \"\"", at(0));
  TEST_ASSERT_EQUAL_STRING("Wokwi-GUEST", commands.settings().wifiSsid.c_str());
  TEST_ASSERT_TRUE(commands.settings().wifiPassword.empty());
  commands.execute("wifi \"\" \"\"", at(0)); TEST_ASSERT_TRUE(commands.settings().wifiSsid.empty());
}
void quoted_escapes_are_preserved() {
  MemoryStore store; SerialCommands commands(store); commands.begin();
  commands.execute("wifi \"Farm \\\"A\\\"\" \"pass\\\\word\"", at(0));
  TEST_ASSERT_EQUAL_STRING("Farm \"A\"", commands.settings().wifiSsid.c_str());
  TEST_ASSERT_EQUAL_STRING("pass\\word", commands.settings().wifiPassword.c_str());
}
void invalid_commands_leave_ram_and_store_unchanged() {
  MemoryStore store; SerialCommands commands(store); commands.begin();
  const Settings before = commands.settings();
  for (const char* input : {"wifi", "wifi one", "wifi a short", "wifi a b extra", "status extra", "restart now",
       "config extra", "sample extra", "server http://host", "server https://host:99999", "interval 0", "interval 1",
       "interval 3601", "interval -2", "interval 999999999999999", "send-interval 4", "send-interval 86401", "unknown"}) {
    TEST_ASSERT_EQUAL_INT(static_cast<int>(CommandAction::None), static_cast<int>(commands.execute(input, at(0)).action));
    TEST_ASSERT_TRUE(before == commands.settings()); TEST_ASSERT_EQUAL_INT(0, store.writes);
  }
}
void setting_changes_and_second_boot_restore() {
  MemoryStore store; SerialCommands first(store); first.begin();
  first.execute(std::string("wifi demo ") + kPassword, at(0));
  first.execute("server https://example.invalid/api/v1", at(0));
  first.execute("interval 3", at(0)); first.execute("send-interval 30", at(0));
  TEST_ASSERT_EQUAL_INT(static_cast<int>(CommandAction::Restart), static_cast<int>(first.execute("restart", at(0)).action));
  SerialCommands rebooted(store); rebooted.begin(); TEST_ASSERT_TRUE(first.settings() == rebooted.settings());
  TEST_ASSERT_EQUAL_UINT32(3000, rebooted.settings().sampleIntervalMs);
  TEST_ASSERT_EQUAL_UINT32(30000, rebooted.settings().sendIntervalMs);
}
void failed_save_preserves_previous_state() {
  MemoryStore store; SerialCommands commands(store); commands.begin(); commands.execute("interval 3", at(0));
  const Settings before = commands.settings(); const auto disk = store.bytes; store.fail = true;
  TEST_ASSERT_TRUE(commands.execute("interval 4", at(0)).text.find("NVS") != std::string::npos);
  TEST_ASSERT_TRUE(before == commands.settings()); TEST_ASSERT_TRUE(disk == store.bytes);
}
void unchanged_setting_does_not_wear_nvs() {
  MemoryStore store; SerialCommands commands(store); commands.begin();
  commands.execute("interval 5", at(0)); TEST_ASSERT_EQUAL_INT(0, store.writes);
  commands.execute("interval 3", at(0)); commands.execute("interval 3", at(0)); TEST_ASSERT_EQUAL_INT(1, store.writes);
}
void reset_requires_two_commands_and_expires() {
  MemoryStore store; SerialCommands commands(store); commands.begin(); commands.execute("interval 3", at(0));
  commands.execute("reset-config CONFIRM", at(0)); TEST_ASSERT_EQUAL_UINT32(3000, commands.settings().sampleIntervalMs);
  commands.execute("reset-config", at(10)); commands.execute("reset-config CONFIRM", at(30011));
  TEST_ASSERT_EQUAL_UINT32(3000, commands.settings().sampleIntervalMs);
  commands.execute("reset-config", at(31000)); commands.execute("reset-config CONFIRM", at(61000));
  TEST_ASSERT_TRUE(commands.settings() == Settings{});
}
void confirmed_reset_clears_config_and_persists_defaults() {
  MemoryStore store; SerialCommands commands(store); commands.begin(); commands.execute(std::string("wifi demo ") + kPassword, at(0));
  commands.execute("reset-config", at(20)); commands.execute("reset-config CONFIRM", at(21));
  TEST_ASSERT_TRUE(commands.settings() == Settings{});
  SerialCommands rebooted(store); rebooted.begin(); TEST_ASSERT_TRUE(rebooted.settings() == Settings{});
}
void reset_is_cancelled_by_other_or_rejected_input() {
  MemoryStore store; SerialCommands commands(store); commands.begin(); commands.execute("interval 3", at(0));
  for (const char* other : {"status", "unknown", "wifi \"bad"}) {
    commands.execute("reset-config", at(0)); commands.execute(other, at(1)); commands.execute("reset-config CONFIRM", at(2));
    TEST_ASSERT_EQUAL_UINT32(3000, commands.settings().sampleIntervalMs);
  }
  commands.execute("reset-config", at(0)); commands.rejectInput(); commands.execute("reset-config CONFIRM", at(2));
  TEST_ASSERT_EQUAL_UINT32(3000, commands.settings().sampleIntervalMs);
}
void reset_storage_failure_and_clock_wrap() {
  MemoryStore store; SerialCommands commands(store); commands.begin(); commands.execute("interval 3", at(0));
  store.fail = true; commands.execute("reset-config", at(0)); commands.execute("reset-config CONFIRM", at(1));
  TEST_ASSERT_EQUAL_UINT32(3000, commands.settings().sampleIntervalMs);
  store.fail = false; commands.execute("reset-config", at(UINT32_MAX - 10)); commands.execute("reset-config CONFIRM", at(10));
  TEST_ASSERT_TRUE(commands.settings() == Settings{});
}
void actions_do_not_write_settings() {
  MemoryStore store; SerialCommands commands(store); commands.begin();
  TEST_ASSERT_EQUAL_INT(static_cast<int>(CommandAction::Sample), static_cast<int>(commands.execute("sample", at(0)).action));
  TEST_ASSERT_EQUAL_INT(static_cast<int>(CommandAction::Restart), static_cast<int>(commands.execute("restart", at(0)).action));
  TEST_ASSERT_EQUAL_INT(0, store.writes);
}
void command_input_crlf_backspace_and_no_echo() {
  CommandInput input; std::string line; bool bad = false; int frames = 0;
  for (char c : std::string("config\r\nhelpX\b\n")) {
    if (input.push(c, line, bad)) {
      TEST_ASSERT_FALSE(bad); TEST_ASSERT_EQUAL_STRING(frames == 0 ? "config" : "help", line.c_str()); ++frames;
    }
  }
  TEST_ASSERT_EQUAL_INT(2, frames);
}
void oversize_or_control_input_discards_entire_line() {
  for (bool control : {false, true}) {
    CommandInput input; std::string line; bool bad = false;
    const std::string data = control ? std::string("wifi a ")+char(0)+"restart\n" : std::string(kMaxCommandBytes+1,'x')+"restart\n";
    for (char c : data) if (input.push(c, line, bad)) { TEST_ASSERT_TRUE(bad); TEST_ASSERT_TRUE(line.empty()); }
    for (char c : std::string("help\n")) if (input.push(c, line, bad)) { TEST_ASSERT_FALSE(bad); TEST_ASSERT_EQUAL_STRING("help", line.c_str()); }
  }
}
void command_line_boundary_is_explicit() {
  CommandInput input; std::string line; bool bad = false;
  for (size_t i = 0; i < kMaxCommandBytes; ++i) TEST_ASSERT_FALSE(input.push('a', line, bad));
  TEST_ASSERT_TRUE(input.push('\n', line, bad)); TEST_ASSERT_FALSE(bad); TEST_ASSERT_EQUAL_UINT32(kMaxCommandBytes,line.size());
}
void scheduler_waits_without_blocking_and_respects_minimum() {
  SampleSchedule s(100);
  TEST_ASSERT_FALSE(s.ready(2599)); TEST_ASSERT_TRUE(s.due(2600,5000));
  s.mark(2600); TEST_ASSERT_FALSE(s.ready(4599)); TEST_ASSERT_TRUE(s.ready(4600));
  TEST_ASSERT_FALSE(s.due(7599,5000)); TEST_ASSERT_TRUE(s.due(7600,5000));
  TEST_ASSERT_TRUE(s.due(5600,3000));
}
void scheduler_handles_millis_wraparound() {
  SampleSchedule s(UINT32_MAX-1000);
  TEST_ASSERT_FALSE(s.ready(1000)); TEST_ASSERT_TRUE(s.ready(1500));
  s.mark(UINT32_MAX-1000); TEST_ASSERT_TRUE(s.due(4000,5000)); TEST_ASSERT_FALSE(s.ready(500));
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(defaults_are_safe_and_valid);
  RUN_TEST(ssid_byte_bounds_and_controls);
  RUN_TEST(password_open_and_length_bounds);
  RUN_TEST(server_url_validation);
  RUN_TEST(interval_bounds_and_consistency);
  RUN_TEST(number_parser_rejects_overflow_and_non_integer);
  RUN_TEST(codec_roundtrip_and_all_truncations);
  RUN_TEST(codec_maximum_size_and_invalid_record);
  RUN_TEST(initial_load_handles_missing_invalid_and_unavailable);
  RUN_TEST(help_status_and_config_do_not_write);
  RUN_TEST(wifi_quotes_and_secret_redaction);
  RUN_TEST(wifi_open_network_and_clear);
  RUN_TEST(quoted_escapes_are_preserved);
  RUN_TEST(invalid_commands_leave_ram_and_store_unchanged);
  RUN_TEST(setting_changes_and_second_boot_restore);
  RUN_TEST(failed_save_preserves_previous_state);
  RUN_TEST(unchanged_setting_does_not_wear_nvs);
  RUN_TEST(reset_requires_two_commands_and_expires);
  RUN_TEST(confirmed_reset_clears_config_and_persists_defaults);
  RUN_TEST(reset_is_cancelled_by_other_or_rejected_input);
  RUN_TEST(reset_storage_failure_and_clock_wrap);
  RUN_TEST(actions_do_not_write_settings);
  RUN_TEST(command_input_crlf_backspace_and_no_echo);
  RUN_TEST(oversize_or_control_input_discards_entire_line);
  RUN_TEST(command_line_boundary_is_explicit);
  RUN_TEST(scheduler_waits_without_blocking_and_respects_minimum);
  RUN_TEST(scheduler_handles_millis_wraparound);
  return UNITY_END();
}
