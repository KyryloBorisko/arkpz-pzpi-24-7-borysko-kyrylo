#include <unity.h>
#include <Ed25519.h>
#include <ArduinoJson.h>
#include <cstdio>
#include <fstream>
#include <limits>
#include <map>
#ifdef _WIN32
#include <windows.h>
#include <direct.h>
#else
#include <sys/stat.h>
#endif
#include "telemetry.h"
using namespace pasture;
void setUp() {}
void tearDown() {}
namespace {
// Опублікований RFC8032 вектор 1. НІКОЛИ не застосовувати як справжній ключ.
const char* seed = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60";
const char* boot = "11111111-1111-4111-8111-111111111111";
const char* otherBoot = "22222222-2222-4222-8222-222222222222";
std::string id(unsigned n) { char text[40]; std::snprintf(text, sizeof(text), "aaaaaaaa-aaaa-4aaa-8aaa-%012u", n); return text; }
Identity identity() {
  Identity i; i.farm = id(100); i.station = id(101); i.deployment = id(102);
  i.hasKey = seedFromHex(seed, i.seed); return i;
}
TelemetryRecord pending(unsigned n = 1) {
  TelemetryRecord r;
  TEST_ASSERT_TRUE(captureRecord(temperatureReading(-12.375, true), identity(), boot, n, 1000, id(n), r)); return r;
}
TelemetryRecord signedRow(unsigned n = 1) {
  auto r = pending(n); r.measuredAt = "2026-12-15T09:00:00.123000Z"; r.timeQuality = "estimated";
  TEST_ASSERT_TRUE(signRecord(r, identity())); return r;
}
struct MemoryFiles : QueueFiles {
  std::map<unsigned, std::string> data;
  bool failWrite = false, failRead = false, failRemove = false;
  FileRead read(unsigned n, std::string& text) override {
    if (failRead) return FileRead::Error;
    if (!data.count(n)) return FileRead::Missing;
    text = data[n]; return FileRead::Ok;
  }
  bool replace(unsigned n, const std::string& text) override {
    if (failWrite) return false; data[n] = text; return true;
  }
  bool remove(unsigned n) override { if (failRemove) return false; return data.erase(n) == 1; }
};
struct DiskFiles : QueueFiles {
  // Ізольований тестовий каталог; не зачіпає LittleFS пристрою чи інші файли.
  std::string path(unsigned n) { return ".local/queue-test-" + std::to_string(n) + ".json"; }
  FileRead read(unsigned n, std::string& text) override {
    FILE* f = std::fopen(path(n).c_str(), "rb"); if (!f) return FileRead::Missing;
    text.clear(); char block[256]; size_t size;
    while ((size = std::fread(block, 1, sizeof(block), f))) text.append(block, size);
    bool ok = !std::ferror(f); std::fclose(f); return ok ? FileRead::Ok : FileRead::Error;
  }
  bool replace(unsigned n, const std::string& text) override {
    const auto temp = path(n) + ".tmp";
    FILE* f = std::fopen(temp.c_str(), "wb"); if (!f) return false;
    bool ok = std::fwrite(text.data(), 1, text.size(), f) == text.size();
    ok = std::fclose(f) == 0 && ok; if (!ok) return false;
#ifdef _WIN32
    return MoveFileExA(temp.c_str(), path(n).c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH);
#else
    return std::rename(temp.c_str(), path(n).c_str()) == 0;
#endif
  }
  bool remove(unsigned n) override { return std::remove(path(n).c_str()) == 0; }
};
void localDir() {
#ifdef _WIN32
  _mkdir(".local");
#else
  mkdir(".local", 0700);
#endif
}
struct IdentityMemory : IdentityStore {
  bool fail = false; std::string saved;
  bool save(const Identity& i) override { if (fail) return false; saved = encodeIdentity(i); return true; }
};
}
void decimal_precision_and_negative_zero() {
  TEST_ASSERT_EQUAL_STRING("0.000", decimalValue(0).c_str());
  TEST_ASSERT_EQUAL_STRING("-0.001", decimalValue(-1).c_str());
  TEST_ASSERT_EQUAL_STRING("100.000", decimalValue(100000).c_str());
  TelemetryRecord r; TEST_ASSERT_TRUE(captureRecord(temperatureReading(-0.0f, true), identity(), boot, 0, 0, id(1), r));
  TEST_ASSERT_EQUAL_INT(0, r.milliValue);
  TEST_ASSERT_TRUE(captureRecord(validateValue(Metric::SoilMoisture, 50.062f), identity(), boot, 0, 0, id(1), r));
  TEST_ASSERT_EQUAL_INT(50062, r.milliValue);
}
void invalid_sensor_never_queued() {
  TelemetryRecord r;
  TEST_ASSERT_FALSE(captureRecord(temperatureReading(20, false), identity(), boot, 0, 1, id(1), r));
  TEST_ASSERT_FALSE(captureRecord(temperatureReading(std::numeric_limits<float>::quiet_NaN(), true), identity(), boot, 0, 1, id(1), r));
  TEST_ASSERT_FALSE(captureRecord(validateValue(Metric::WaterLevel, 101), identity(), boot, 0, 1, id(1), r));
}
void uuid_and_sequence_validation() {
  TEST_ASSERT_TRUE(uuidValid(id(1))); TEST_ASSERT_FALSE(uuidValid("bad"));
  TEST_ASSERT_FALSE(uuidValid("AAAAAAAA-aaaa-4aaa-8aaa-000000000001"));
  TEST_ASSERT_EQUAL_STRING(id(1).c_str(), normalizedUuid("AAAAAAAA-aaaa-4aaa-8aaa-000000000001").c_str());
  TelemetryRecord r;
  TEST_ASSERT_FALSE(captureRecord(temperatureReading(1, true), identity(), boot, uint64_t(INT64_MAX) + 1, 0, id(1), r));
}
void seed_validation_does_not_modify_on_failure() {
  uint8_t bytes[32]{}; TEST_ASSERT_TRUE(seedFromHex(seed, bytes)); const auto before = hexBytes(bytes, 32);
  TEST_ASSERT_FALSE(seedFromHex("abcd", bytes)); TEST_ASSERT_EQUAL_STRING(before.c_str(), hexBytes(bytes, 32).c_str());
}
void rfc8032_empty_message_vector() {
  auto i = identity(); uint8_t pub[32], signature[64]; Ed25519::derivePublicKey(pub, i.seed);
  Ed25519::sign(signature, i.seed, pub, "", 0);
  TEST_ASSERT_EQUAL_STRING("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", hexBytes(pub, 32).c_str());
  TEST_ASSERT_EQUAL_STRING("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b", hexBytes(signature, 64).c_str());
}
void canonical_bytes_are_fixed_sorted_strings() {
  const auto r = signedRow();
  const std::string expected = "pasture-telemetry-v1\n{\"boot_id\":\"11111111-1111-4111-8111-111111111111\",\"deployment_id\":\"aaaaaaaa-aaaa-4aaa-8aaa-000000000102\",\"farm_id\":\"aaaaaaaa-aaaa-4aaa-8aaa-000000000100\",\"id\":\"aaaaaaaa-aaaa-4aaa-8aaa-000000000001\",\"measured_at\":\"2026-12-15T09:00:00.123000Z\",\"metric_code\":\"air_temperature_c\",\"quality\":\"valid\",\"sample_seq\":\"1\",\"station_id\":\"aaaaaaaa-aaaa-4aaa-8aaa-000000000101\",\"time_quality\":\"estimated\",\"value\":\"-12.375\"}";
  TEST_ASSERT_EQUAL_STRING(expected.c_str(), canonicalTelemetry(r).c_str());
}
void signature_tamper_detection_and_immutable_retry() {
  auto r = signedRow(); const auto original = wireRecord(r);
  TEST_ASSERT_TRUE(verifyRecord(r)); TEST_ASSERT_FALSE(signRecord(r, identity()));
  TEST_ASSERT_EQUAL_STRING(original.c_str(), wireRecord(r).c_str());
  r.milliValue++; TEST_ASSERT_FALSE(verifyRecord(r)); TEST_ASSERT_TRUE(wireRecord(r).empty());
}
void all_signed_fields_are_bound() {
  auto r = signedRow(); r.deployment = id(999); TEST_ASSERT_FALSE(verifyRecord(r));
  r = signedRow(); r.farm = id(999); TEST_ASSERT_FALSE(verifyRecord(r));
  r = signedRow(); r.station = id(999); TEST_ASSERT_FALSE(verifyRecord(r));
  r = signedRow(); r.sequence++; TEST_ASSERT_FALSE(verifyRecord(r));
  r = signedRow(); r.timeQuality = "synced"; TEST_ASSERT_FALSE(verifyRecord(r));
  r = signedRow(); r.quality = "suspect"; TEST_ASSERT_FALSE(verifyRecord(r));
}
void serialized_ready_roundtrip() {
  auto r = signedRow(); TelemetryRecord restored;
  TEST_ASSERT_TRUE(decodeRecord(encodeRecord(r), restored));
  TEST_ASSERT_EQUAL_STRING(wireRecord(r).c_str(), wireRecord(restored).c_str());
  TEST_ASSERT_FALSE(decodeRecord("{}", restored)); TEST_ASSERT_FALSE(decodeRecord(std::string(2049, 'x'), restored));
}
void no_uptime_as_utc() {
  BootTimeSource clock; std::string utc, quality;
  TEST_ASSERT_FALSE(clock.resolve(boot, 1000, utc, quality));
  auto r = pending(); TEST_ASSERT_FALSE(signRecord(r, identity())); TEST_ASSERT_TRUE(wireRecord(r).empty());
}
void anchor_recovers_same_boot_and_milliseconds() {
  BootTimeSource clock; std::string utc, quality;
  TEST_ASSERT_TRUE(clock.anchor(boot, 2000, 1797325200));
  TEST_ASSERT_TRUE(clock.resolve(boot, 1123, utc, quality));
  TEST_ASSERT_EQUAL_STRING("2026-12-15T08:59:59.123000Z", utc.c_str());
  TEST_ASSERT_EQUAL_STRING("estimated", quality.c_str());
  TEST_ASSERT_FALSE(clock.resolve(otherBoot, 1123, utc, quality));
  TEST_ASSERT_FALSE(clock.anchor(boot, 1, 1));
  TEST_ASSERT_FALSE(clock.anchor(boot, 1, 2145916800));
}
void time_validation_rejects_invalid_dates() {
  for (const char* t : {"2026-02-30T09:00:00.000000Z", "2026-12-15T24:00:00.000000Z", "2026-12-15T09:00:00Z", "1970-01-01T00:00:00.000000Z"}) {
    auto r = pending(); r.measuredAt = t; r.timeQuality = "estimated"; TEST_ASSERT_FALSE(signRecord(r, identity()));
  }
}
void queue_restores_pending_and_finalizes_once() {
  MemoryFiles files; TelemetryQueue q(files); TEST_ASSERT_TRUE(q.restore()); TEST_ASSERT_TRUE(q.append(pending()));
  TelemetryQueue reboot(files); TEST_ASSERT_TRUE(reboot.restore()); TEST_ASSERT_EQUAL_UINT(1, reboot.pending());
  BootTimeSource clock; TEST_ASSERT_TRUE(clock.anchor(boot, 2000, 1797325200));
  TEST_ASSERT_TRUE(reboot.finalize(clock, identity())); TEST_ASSERT_EQUAL_UINT(0, reboot.pending());
  const auto before = files.data; TEST_ASSERT_TRUE(clock.anchor(boot, 2000, 1797328800));
  TEST_ASSERT_TRUE(reboot.finalize(clock, identity())); TEST_ASSERT_TRUE(before == files.data);
}
void pending_previous_boot_is_retained_and_blocked() {
  MemoryFiles files; TelemetryQueue q(files); TEST_ASSERT_TRUE(q.restore()); TEST_ASSERT_TRUE(q.append(pending()));
  BootTimeSource clock; clock.anchor(otherBoot, 2000, 1797325200);
  TEST_ASSERT_TRUE(q.finalize(clock, identity())); TEST_ASSERT_EQUAL_UINT(1, q.blocked(otherBoot));
  TEST_ASSERT_EQUAL_UINT(1, q.pending()); TEST_ASSERT_EQUAL_UINT(1, q.size());
}
void full_queue_never_discards_old_records() {
  MemoryFiles files; TelemetryQueue q(files); TEST_ASSERT_TRUE(q.restore());
  for (unsigned n = 1; n <= kQueueCapacity; ++n) TEST_ASSERT_TRUE(q.append(pending(n)));
  const auto before = files.data; TEST_ASSERT_FALSE(q.append(pending(1000)));
  TEST_ASSERT_TRUE(before == files.data); TEST_ASSERT_EQUAL_UINT(kQueueCapacity, q.size());
}
void duplicate_uuid_does_not_overwrite() {
  MemoryFiles files; TelemetryQueue q(files); q.restore(); TEST_ASSERT_TRUE(q.append(pending()));
  TEST_ASSERT_FALSE(q.append(pending())); TEST_ASSERT_EQUAL_UINT(1, q.size());
}
void failed_commit_preserves_original() {
  MemoryFiles files; TelemetryQueue q(files); q.restore(); q.append(pending()); const auto before = files.data;
  files.failWrite = true; TEST_ASSERT_FALSE(q.append(pending(2))); TEST_ASSERT_EQUAL_UINT(1, q.size());
  BootTimeSource clock; clock.anchor(boot, 2000, 1797325200);
  TEST_ASSERT_FALSE(q.finalize(clock, identity())); TEST_ASSERT_TRUE(files.data == before); TEST_ASSERT_EQUAL_UINT(1, q.pending());
}
void corrupted_or_unreadable_storage_is_not_overwritten() {
  MemoryFiles files; files.data[0] = "broken"; TelemetryQueue q(files);
  TEST_ASSERT_FALSE(q.restore()); TEST_ASSERT_FALSE(q.append(pending())); TEST_ASSERT_EQUAL_STRING("broken", files.data[0].c_str());
  files.data.clear(); files.failRead = true; TEST_ASSERT_FALSE(q.restore()); TEST_ASSERT_FALSE(q.append(pending()));
}
void only_matching_confirmed_receipt_deletes_record() {
  MemoryFiles files; TelemetryQueue q(files); q.restore(); const auto r = signedRow(); q.append(r); q.append(pending(2));
  TEST_ASSERT_FALSE(q.acknowledgeConfirmed(r.id, "bad")); TEST_ASSERT_FALSE(q.acknowledgeConfirmed(id(2), ""));
  files.failRemove = true; TEST_ASSERT_FALSE(q.acknowledgeConfirmed(r.id, r.signature)); TEST_ASSERT_EQUAL_UINT(2, q.size());
  files.failRemove = false; TEST_ASSERT_TRUE(q.acknowledgeConfirmed(r.id, r.signature)); TEST_ASSERT_EQUAL_UINT(1, q.size());
  TEST_ASSERT_FALSE(q.acknowledgeConfirmed(r.id, r.signature));
}
void physical_file_restart_preserves_wire_bytes() {
  localDir(); DiskFiles files;
  // Тест керує тільки власними queue-test-N.json.
  for (unsigned n = 0; n < kQueueCapacity; ++n) { std::remove(files.path(n).c_str()); std::remove((files.path(n) + ".tmp").c_str()); }
  const auto r = signedRow(); const auto before = wireRecord(r);
  { TelemetryQueue q(files); TEST_ASSERT_TRUE(q.restore()); TEST_ASSERT_TRUE(q.append(r)); TEST_ASSERT_TRUE(q.append(pending(2))); }
  { TelemetryQueue q(files); TEST_ASSERT_TRUE(q.restore()); TelemetryRecord restored; TEST_ASSERT_TRUE(q.first(restored));
    TEST_ASSERT_EQUAL_STRING(before.c_str(), wireRecord(restored).c_str()); TEST_ASSERT_EQUAL_UINT(1, q.pending());
    TEST_ASSERT_TRUE(q.acknowledgeConfirmed(r.id, r.signature)); }
  { TelemetryQueue q(files); TEST_ASSERT_TRUE(q.restore()); TEST_ASSERT_EQUAL_UINT(1, q.size()); TEST_ASSERT_EQUAL_UINT(1, q.pending()); }
}
void identity_codec_and_command_errors_are_safe() {
  auto i = identity(); Identity restored; TEST_ASSERT_TRUE(decodeIdentity(encodeIdentity(i), restored)); TEST_ASSERT_TRUE(restored.valid());
  TEST_ASSERT_FALSE(decodeIdentity("{\"format\":8}", restored));
  MemoryFiles files; TelemetryQueue q(files); q.restore(); BootTimeSource clock; IdentityMemory store; TelemetryCommands cmd(i, store, q, clock, boot); std::string reply;
  for (const char* text : {"identity bad bad bad", "sign-key short", "utc -1", "utc 1", "utc 123456789000000000000", "buffer-peek extra"}) {
    const auto before = encodeIdentity(i); TEST_ASSERT_TRUE(cmd.execute(text, 0, reply)); TEST_ASSERT_EQUAL_STRING(before.c_str(), encodeIdentity(i).c_str());
    TEST_ASSERT_TRUE(reply.find(seed) == std::string::npos);
  }
  TEST_ASSERT_FALSE(cmd.execute("interval 5", 0, reply));
  TEST_ASSERT_TRUE(cmd.execute("sign-key " + std::string(385, 'a'), 0, reply));
  TEST_ASSERT_TRUE(reply.size() < 200);
  TEST_ASSERT_TRUE(cmd.execute("utc 1797325200\n", 0, reply));
  TEST_ASSERT_TRUE(cmd.execute("buffer-info a b c d", 0, reply));
}
void local_provisioning_is_atomic_and_never_echoes_key() {
  Identity i; IdentityMemory store; MemoryFiles files; TelemetryQueue q(files); q.restore(); BootTimeSource clock; TelemetryCommands cmd(i, store, q, clock, boot); std::string reply;
  TEST_ASSERT_TRUE(cmd.execute("identity " + id(100) + " " + id(101) + " " + id(102), 0, reply));
  store.fail = true; cmd.execute(std::string("sign-key ") + seed, 0, reply); TEST_ASSERT_FALSE(i.hasKey);
  store.fail = false; cmd.execute(std::string("sign-key ") + seed, 0, reply); TEST_ASSERT_TRUE(i.valid()); TEST_ASSERT_TRUE(reply.find(seed) == std::string::npos);
  cmd.execute("telemetry-info", 0, reply); TEST_ASSERT_TRUE(reply.find(seed) == std::string::npos);
  q.append(pending()); const auto before = encodeIdentity(i);
  cmd.execute("identity " + id(900) + " " + id(901) + " " + id(902), 0, reply); TEST_ASSERT_EQUAL_STRING(before.c_str(), encodeIdentity(i).c_str());
  cmd.execute("utc 1797325200", 2000, reply); TEST_ASSERT_EQUAL_UINT(0, q.pending());
  cmd.execute("buffer-peek", 2000, reply); TEST_ASSERT_TRUE(reply.find("signature") != std::string::npos);
  TEST_ASSERT_FALSE(cmd.execute("buffer-ack anything", 2000, reply));
}
void export_cpp_vectors_for_python_verifier() {
  localDir(); std::ofstream out(".local/telemetry-vectors.jsonl", std::ios::binary | std::ios::trunc); TEST_ASSERT_TRUE(out.good());
  const char* metrics[] = {"air_temperature_c", "soil_moisture_pct", "water_level_pct", "air_temperature_c"};
  const int32_t values[] = {-12375, 50062, 100000, 0};
  for (unsigned n = 0; n < 4; ++n) {
    auto r = pending(n + 1); r.metric = metrics[n]; r.milliValue = values[n]; r.sequence = n == 3 ? uint64_t(INT64_MAX) : n;
    r.measuredAt = "2026-12-15T09:00:00.123000Z"; r.timeQuality = n == 3 ? "synced" : "estimated";
    if (n == 3) r.quality = "suspect";
    TEST_ASSERT_TRUE(signRecord(r, identity()));
    JsonDocument d; d["canonical"] = canonicalTelemetry(r); d["public_key"] = r.publicKey;
    JsonDocument wire; TEST_ASSERT_FALSE(bool(deserializeJson(wire, wireRecord(r))));
    d["wire"] = wire; std::string text; serializeJson(d, text); out << text << '\n';
  }
  out.close(); TEST_ASSERT_TRUE(out.good());
}
int main() {
  UNITY_BEGIN();
  RUN_TEST(decimal_precision_and_negative_zero); RUN_TEST(invalid_sensor_never_queued);
  RUN_TEST(uuid_and_sequence_validation); RUN_TEST(seed_validation_does_not_modify_on_failure);
  RUN_TEST(rfc8032_empty_message_vector); RUN_TEST(canonical_bytes_are_fixed_sorted_strings);
  RUN_TEST(signature_tamper_detection_and_immutable_retry); RUN_TEST(all_signed_fields_are_bound);
  RUN_TEST(serialized_ready_roundtrip); RUN_TEST(no_uptime_as_utc);
  RUN_TEST(anchor_recovers_same_boot_and_milliseconds); RUN_TEST(time_validation_rejects_invalid_dates);
  RUN_TEST(queue_restores_pending_and_finalizes_once); RUN_TEST(pending_previous_boot_is_retained_and_blocked);
  RUN_TEST(full_queue_never_discards_old_records); RUN_TEST(duplicate_uuid_does_not_overwrite);
  RUN_TEST(failed_commit_preserves_original); RUN_TEST(corrupted_or_unreadable_storage_is_not_overwritten);
  RUN_TEST(only_matching_confirmed_receipt_deletes_record); RUN_TEST(physical_file_restart_preserves_wire_bytes);
  RUN_TEST(identity_codec_and_command_errors_are_safe); RUN_TEST(local_provisioning_is_atomic_and_never_echoes_key);
  RUN_TEST(export_cpp_vectors_for_python_verifier);
  return UNITY_END();
}
