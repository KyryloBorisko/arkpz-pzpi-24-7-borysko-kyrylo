#include <unity.h>
#include <ArduinoJson.h>
#include <map>
#include <cstdio>
#include <fstream>
#ifdef _WIN32
#include <direct.h>
#else
#include <sys/stat.h>
#endif
#include "ble_protocol.h"
using namespace pasture;
void setUp() {}
void tearDown() {}
namespace {
const BleSecurity secure(true, true, 16);
std::string id(unsigned n) { char text[40]; snprintf(text, sizeof(text), "aaaaaaaa-aaaa-4aaa-8aaa-%012u", n); return text; }
Identity device() {
  Identity i; i.farm = id(100); i.station = id(101); i.deployment = id(102);
  // RFC8032 відкритий тестовий seed, не credentials пристрою.
  i.hasKey = seedFromHex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60", i.seed); return i;
}
BleStation station() { return {id(100), id(101), id(200)}; }
TelemetryRecord row(unsigned n, bool ready = true) {
  TelemetryRecord r; captureRecord(temperatureReading(-2.125f, true), device(), id(200), n, 1000, id(n), r);
  if (ready) { r.measuredAt = "2026-12-15T09:00:00.123000Z"; r.timeQuality = "synced"; signRecord(r, device()); }
  return r;
}
struct Files : QueueFiles {
  std::map<unsigned, std::string> files;
  FileRead read(unsigned s, std::string& text) override { if (!files.count(s)) return FileRead::Missing; text = files[s]; return FileRead::Ok; }
  bool replace(unsigned s, const std::string& text) override { files[s] = text; return true; }
  bool remove(unsigned s) override { return files.erase(s) == 1; }
};
uint16_t u16(const std::vector<uint8_t>& b, unsigned p) { return b[p] | uint16_t(b[p + 1]) << 8; }
uint32_t nonce(const std::vector<uint8_t>& b) { return uint32_t(u16(b, 2)) | uint32_t(u16(b, 4)) << 16; }
std::vector<uint8_t> command(uint8_t opcode, uint32_t snapshot, uint16_t offset, unsigned count = 0) {
  std::vector<uint8_t> out{opcode, uint8_t(snapshot), uint8_t(snapshot >> 8), uint8_t(snapshot >> 16), uint8_t(snapshot >> 24), uint8_t(offset), uint8_t(offset >> 8)};
  if (opcode == 2) out.push_back(count);
  return out;
}
struct Fixture {
  Files files; TelemetryQueue queue{files}; BleTelemetry ble;
  Fixture() { queue.restore(); queue.append(row(1)); queue.append(row(2)); queue.append(row(3, false)); ble.open(station(), 0, 123); }
  uint32_t snapshot() {
    TEST_ASSERT_EQUAL_INT(0, int(ble.command({1}, 1, secure, queue)));
    return nonce(ble.frame(23, 1, secure));
  }
  std::string document(unsigned mtu = 23) {
    auto first = ble.frame(mtu, 1, secure); const auto token = nonce(first); const unsigned total = u16(first, 8);
    TEST_ASSERT_EQUAL_INT(0, first[1]);
    std::string text;
    for (unsigned offset = 0; offset < total;) {
      TEST_ASSERT_EQUAL_INT(0, int(ble.command(command(3, token, offset), 1, secure, queue)));
      const auto frame = ble.frame(mtu, 1, secure);
      TEST_ASSERT_EQUAL_INT(0, frame[1]); TEST_ASSERT_EQUAL_UINT(offset, u16(frame, 6));
      TEST_ASSERT_EQUAL_UINT(total, u16(frame, 8));
      TEST_ASSERT_TRUE(frame.size() <= mtu - 3 && frame.size() <= kBleFrameLimit);
      const auto size = u16(frame, 10); TEST_ASSERT_TRUE(size > 0);
      text.append(reinterpret_cast<const char*>(frame.data() + kBleHeaderSize), size); offset += size;
    }
    return text;
  }
};
}
void ble_closed_by_default_and_invalid_open_is_rejected() {
  Files files; TelemetryQueue queue(files); queue.restore(); BleTelemetry ble;
  TEST_ASSERT_FALSE(ble.isOpen(0)); TEST_ASSERT_EQUAL_INT(7, ble.frame(23, 0, secure)[1]);
  TEST_ASSERT_EQUAL_INT(7, int(ble.command({1}, 0, secure, queue)));
  TEST_ASSERT_FALSE(ble.open(station(), 0, 0)); auto invalid = station(); invalid.farm = "bad";
  TEST_ASSERT_FALSE(ble.open(invalid, 0, 1)); TEST_ASSERT_FALSE(ble.open(station(), UINT64_MAX, 1));
}
void unauthenticated_unencrypted_and_short_keys_have_no_access() {
  Fixture f; const auto before = f.files.files;
  for (const auto& security : {BleSecurity(), BleSecurity(false, true, 16), BleSecurity(true, false, 16), BleSecurity(true, true, 15)}) {
    TEST_ASSERT_TRUE(f.ble.information(1, security, f.queue).empty());
    TEST_ASSERT_EQUAL_INT(1, int(f.ble.command({1}, 1, security, f.queue)));
    TEST_ASSERT_EQUAL_INT(1, f.ble.frame(247, 1, security)[1]);
  }
  TEST_ASSERT_TRUE(before == f.files.files);
}
void window_expires_without_extension_and_close_revokes_snapshot() {
  Fixture f; f.snapshot();
  TEST_ASSERT_TRUE(f.ble.isOpen(119999)); TEST_ASSERT_FALSE(f.ble.isOpen(120000));
  TEST_ASSERT_EQUAL_INT(7, f.ble.frame(23, 120000, secure)[1]); TEST_ASSERT_TRUE(f.ble.information(120000, secure, f.queue).empty());
  TEST_ASSERT_EQUAL_INT(7, int(f.ble.command({1}, 120000, secure, f.queue)));
  f.ble.close(); TEST_ASSERT_FALSE(f.ble.isOpen(1)); TEST_ASSERT_EQUAL_UINT(3, f.queue.size());
}
void information_is_twenty_bytes_with_station_uuid_and_counts() {
  Fixture f; const auto info = f.ble.information(1, secure, f.queue);
  TEST_ASSERT_EQUAL_UINT(20, info.size()); TEST_ASSERT_EQUAL_UINT(1, info[0]);
  TEST_ASSERT_EQUAL_UINT(2, info[2]); TEST_ASSERT_EQUAL_UINT(1, info[3]);
  TEST_ASSERT_EQUAL_UINT(0xaa, info[4]); TEST_ASSERT_EQUAL_UINT(0x01, info[18]); TEST_ASSERT_EQUAL_UINT(0x01, info[19]);
}
void manifest_contains_only_explicit_public_fields() {
  Fixture f; f.snapshot(); const auto text = f.document(); JsonDocument d;
  TEST_ASSERT_FALSE(bool(deserializeJson(d, text))); TEST_ASSERT_EQUAL_UINT(8, d.size());
  TEST_ASSERT_EQUAL_STRING("pasture-ble-v1", d["protocol"].as<std::string>().c_str());
  TEST_ASSERT_EQUAL_STRING(station().farm.c_str(), d["farm_id"].as<std::string>().c_str());
  TEST_ASSERT_EQUAL_UINT(2, d["ready"].as<unsigned>()); TEST_ASSERT_EQUAL_UINT(1, d["pending"].as<unsigned>());
  for (const char* forbidden : {"seed", "token", "password", "caPem", "publicKey"}) TEST_ASSERT_TRUE(text.find(forbidden) == std::string::npos);
}
void chunks_reconstruct_at_default_and_large_mtu_without_mutation() {
  Fixture f; const auto token = f.snapshot();
  TEST_ASSERT_EQUAL_INT(0, int(f.ble.command(command(2, token, 0, 6), 1, secure, f.queue)));
  const auto before = f.files.files;
  const auto expected = f.document(23);
  for (unsigned mtu : {24u, 64u, 185u, 247u, 517u}) TEST_ASSERT_EQUAL_STRING(expected.c_str(), f.document(mtu).c_str());
  TEST_ASSERT_TRUE(before == f.files.files); TEST_ASSERT_EQUAL_UINT(3, f.queue.size());
}
void repeated_reads_and_chunk_requests_are_idempotent() {
  Fixture f; const auto token = f.snapshot();
  f.ble.command(command(3, token, 8), 1, secure, f.queue);
  const auto first = f.ble.frame(23, 1, secure); TEST_ASSERT_TRUE(first == f.ble.frame(23, 1, secure));
  f.ble.command(command(3, token, 8), 1, secure, f.queue); TEST_ASSERT_TRUE(first == f.ble.frame(23, 1, secure));
}
void signed_values_and_historical_ids_are_preserved() {
  Fixture f; auto historic = row(4, false); auto oldIdentity = device(); oldIdentity.deployment = id(500);
  historic.deployment = oldIdentity.deployment; historic.boot = id(501); historic.measuredAt = "2026-12-14T09:00:00.000000Z";
  historic.timeQuality = "estimated"; TEST_ASSERT_TRUE(signRecord(historic, oldIdentity)); f.queue.append(historic);
  const auto token = f.snapshot(); f.ble.command(command(2, token, 0, 6), 1, secure, f.queue);
  JsonDocument page; deserializeJson(page, f.document());
  JsonDocument wire; deserializeJson(wire, wireRecord(historic));
  for (const char* field : {"id", "deployment_id", "boot_id", "sample_seq", "metric_code", "value", "measured_at", "quality", "time_quality", "signature"})
    TEST_ASSERT_EQUAL_STRING(wire["item"][field].as<std::string>().c_str(), page["items"][2][field].as<std::string>().c_str());
}
void pending_records_are_excluded_and_empty_snapshot_is_valid() {
  Files files; TelemetryQueue queue(files); queue.restore(); queue.append(row(1, false));
  BleTelemetry ble; ble.open(station(), 0, 1); ble.command({1}, 1, secure, queue);
  const auto token = nonce(ble.frame(247, 1, secure));
  TEST_ASSERT_EQUAL_INT(0, int(ble.command(command(2, token, 0, 6), 1, secure, queue)));
  const auto frame = ble.frame(247, 1, secure); JsonDocument page;
  TEST_ASSERT_FALSE(bool(deserializeJson(page, frame.data() + 12, u16(frame, 10))));
  TEST_ASSERT_EQUAL_UINT(0, page["items"].size()); TEST_ASSERT_TRUE(page["next_index"].isNull());
  TEST_ASSERT_EQUAL_UINT(1, queue.pending());
}
void snapshot_does_not_include_newly_appended_or_finalized_data() {
  Fixture f; const auto token = f.snapshot(); f.queue.append(row(4));
  BootTimeSource clock; clock.anchor(id(200), 1000, 1797325200); f.queue.finalize(clock, device());
  f.ble.command(command(2, token, 0, 6), 1, secure, f.queue); JsonDocument page; deserializeJson(page, f.document());
  TEST_ASSERT_EQUAL_UINT(2, page["items"].size()); TEST_ASSERT_TRUE(page["next_index"].isNull());
  TEST_ASSERT_EQUAL_UINT(4, f.queue.size());
}
void paging_is_bounded_and_last_index_is_explicit() {
  Fixture f; for (unsigned n = 4; n < 12; ++n) f.queue.append(row(n)); const auto token = f.snapshot();
  f.ble.command(command(2, token, 0, 6), 1, secure, f.queue); JsonDocument d; deserializeJson(d, f.document());
  TEST_ASSERT_EQUAL_UINT(6, d["items"].size()); TEST_ASSERT_EQUAL_UINT(6, d["next_index"].as<unsigned>());
  f.ble.command(command(2, token, 6, 6), 1, secure, f.queue); deserializeJson(d, f.document());
  TEST_ASSERT_EQUAL_UINT(4, d["items"].size()); TEST_ASSERT_TRUE(d["next_index"].isNull());
  for (unsigned count : {0u, 7u, 255u}) TEST_ASSERT_EQUAL_INT(2, int(f.ble.command(command(2, token, 0, count), 1, secure, f.queue)));
  TEST_ASSERT_EQUAL_INT(2, int(f.ble.command(command(2, token, 65535, 6), 1, secure, f.queue)));
}
void server_deletion_during_snapshot_is_reported_without_silent_skips() {
  Fixture f; const auto token = f.snapshot();
  TEST_ASSERT_TRUE(f.queue.acknowledgeConfirmed(id(1), row(1).signature));
  TEST_ASSERT_EQUAL_INT(4, int(f.ble.command(command(2, token, 0, 6), 1, secure, f.queue)));
  TEST_ASSERT_EQUAL_UINT(12, f.ble.frame(23, 1, secure).size()); TEST_ASSERT_EQUAL_UINT(2, f.queue.size());
  const auto fresh = f.snapshot(); TEST_ASSERT_NOT_EQUAL(token, fresh);
  TEST_ASSERT_EQUAL_INT(0, int(f.ble.command(command(2, fresh, 0, 6), 1, secure, f.queue)));
}
void cached_page_survives_confirmed_https_deletion() {
  Fixture f; const auto token = f.snapshot(); f.ble.command(command(2, token, 0, 6), 1, secure, f.queue);
  const auto expected = f.document(); f.queue.acknowledgeConfirmed(id(1), row(1).signature);
  TEST_ASSERT_EQUAL_STRING(expected.c_str(), f.document().c_str());
}
void offsets_mtu_and_stale_snapshots_are_rejected() {
  Fixture f; const auto token = f.snapshot(); const auto header = f.ble.frame(23, 1, secure); const auto total = u16(header, 8);
  TEST_ASSERT_EQUAL_INT(5, int(f.ble.command(command(3, token, total + 1), 1, secure, f.queue)));
  TEST_ASSERT_EQUAL_INT(0, int(f.ble.command(command(3, token, total), 1, secure, f.queue)));
  TEST_ASSERT_EQUAL_UINT(0, u16(f.ble.frame(23, 1, secure), 10));
  TEST_ASSERT_EQUAL_INT(2, f.ble.frame(22, 1, secure)[1]); TEST_ASSERT_EQUAL_INT(2, f.ble.frame(518, 1, secure)[1]);
  const auto next = f.snapshot(); TEST_ASSERT_NOT_EQUAL(token, next);
  TEST_ASSERT_EQUAL_INT(3, int(f.ble.command(command(3, token, 0), 1, secure, f.queue)));
}
void unknown_ack_commands_cannot_delete_records() {
  Fixture f; f.snapshot(); const auto before = f.files.files;
  for (const auto& bytes : {std::vector<uint8_t>{}, std::vector<uint8_t>{4}, std::vector<uint8_t>{255}, std::vector<uint8_t>(9, 0), std::vector<uint8_t>{'a','c','k'}})
    TEST_ASSERT_EQUAL_INT(2, int(f.ble.command(bytes, 1, secure, f.queue)));
  TEST_ASSERT_TRUE(before == f.files.files); TEST_ASSERT_EQUAL_UINT(3, f.queue.size());
}
void foreign_farm_station_and_unreadable_storage_are_not_exported() {
  Fixture f; auto foreign = row(4, false); foreign.farm = id(999); auto other = device(); other.farm = foreign.farm;
  foreign.measuredAt = "2026-12-15T09:00:00.000000Z"; foreign.timeQuality = "synced"; signRecord(foreign, other);
  f.queue.append(foreign); const auto token = f.snapshot();
  TEST_ASSERT_EQUAL_INT(6, int(f.ble.command(command(2, token, 2, 6), 1, secure, f.queue)));
  Files corrupt; corrupt.files[0] = "bad"; TelemetryQueue bad(corrupt); TEST_ASSERT_FALSE(bad.restore());
  TEST_ASSERT_EQUAL_INT(6, int(f.ble.command({1}, 1, secure, bad))); TEST_ASSERT_TRUE(f.ble.information(1, secure, bad).empty());
}
void full_buffer_is_readable_and_not_drained_by_ble() {
  Files files; TelemetryQueue queue(files); queue.restore(); for (unsigned n = 1; n <= kQueueCapacity; ++n) queue.append(row(n));
  TEST_ASSERT_FALSE(queue.append(row(1000))); TEST_ASSERT_TRUE(queue.readable());
  BleTelemetry ble; ble.open(station(), 0, 1); TEST_ASSERT_EQUAL_INT(0, int(ble.command({1}, 1, secure, queue)));
  const auto token = nonce(ble.frame(247, 1, secure));
  for (unsigned start = 0; start < 64; start += 6) TEST_ASSERT_EQUAL_INT(0, int(ble.command(command(2, token, start, 6), 1, secure, queue)));
  ble.close(); TEST_ASSERT_EQUAL_UINT(64, queue.size());
}
void reopening_revokes_previous_transfer_nonce_and_state() {
  Fixture f; auto token = f.snapshot(); f.ble.close(); f.ble.open(station(), 500, 999);
  TEST_ASSERT_EQUAL_INT(3, int(f.ble.command(command(3, token, 0), 501, secure, f.queue)));
  TEST_ASSERT_EQUAL_INT(3, f.ble.frame(23, 501, secure)[1]); TEST_ASSERT_EQUAL_UINT(3, f.queue.size());
}
void export_reassembled_ble_vector_for_server_dto_verification() {
#ifdef _WIN32
  _mkdir(".local");
#else
  mkdir(".local", 0700);
#endif
  Fixture f; const auto token = f.snapshot(); f.ble.command(command(2, token, 0, 6), 1, secure, f.queue);
  JsonDocument d; deserializeJson(d, f.document()); d["test_public_key"] = row(1).publicKey;
  std::string text; serializeJson(d, text); std::ofstream out(".local/ble-vector.json", std::ios::binary | std::ios::trunc);
  out << text; out.close(); TEST_ASSERT_TRUE(out.good()); TEST_ASSERT_EQUAL_UINT(3, f.queue.size());
}
int main() {
  UNITY_BEGIN();
  RUN_TEST(ble_closed_by_default_and_invalid_open_is_rejected);
  RUN_TEST(unauthenticated_unencrypted_and_short_keys_have_no_access);
  RUN_TEST(window_expires_without_extension_and_close_revokes_snapshot);
  RUN_TEST(information_is_twenty_bytes_with_station_uuid_and_counts);
  RUN_TEST(manifest_contains_only_explicit_public_fields);
  RUN_TEST(chunks_reconstruct_at_default_and_large_mtu_without_mutation);
  RUN_TEST(repeated_reads_and_chunk_requests_are_idempotent);
  RUN_TEST(signed_values_and_historical_ids_are_preserved);
  RUN_TEST(pending_records_are_excluded_and_empty_snapshot_is_valid);
  RUN_TEST(snapshot_does_not_include_newly_appended_or_finalized_data);
  RUN_TEST(paging_is_bounded_and_last_index_is_explicit);
  RUN_TEST(server_deletion_during_snapshot_is_reported_without_silent_skips);
  RUN_TEST(cached_page_survives_confirmed_https_deletion);
  RUN_TEST(offsets_mtu_and_stale_snapshots_are_rejected);
  RUN_TEST(unknown_ack_commands_cannot_delete_records);
  RUN_TEST(foreign_farm_station_and_unreadable_storage_are_not_exported);
  RUN_TEST(full_buffer_is_readable_and_not_drained_by_ble);
  RUN_TEST(reopening_revokes_previous_transfer_nonce_and_state);
  RUN_TEST(export_reassembled_ble_vector_for_server_dto_verification);
  return UNITY_END();
}
