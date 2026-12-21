#include <unity.h>
#include <ArduinoJson.h>
#include <map>
#include "transmission.h"
using namespace pasture;
void setUp() {}
void tearDown() {}
namespace {
std::string id(unsigned n) { char text[40]; snprintf(text, sizeof(text), "aaaaaaaa-aaaa-4aaa-8aaa-%012u", n); return text; }
Identity device() {
  Identity i; i.farm = id(100); i.station = id(101); i.deployment = id(102);
  // Загальновідомий RFC8032 тестовий seed, не credentials станції.
  i.hasKey = seedFromHex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60", i.seed); return i;
}
TelemetryRecord row(unsigned n, bool ready = true) {
  TelemetryRecord r; captureRecord(validateValue(Metric::WaterLevel, 50), device(), id(200), n, 1000, id(n), r);
  if (ready) { r.measuredAt = "2026-12-15T09:00:00.000000Z"; r.timeQuality = "synced"; signRecord(r, device()); }
  return r;
}
struct Files : QueueFiles {
  std::map<unsigned, std::string> files; bool failRemove = false;
  FileRead read(unsigned s, std::string& text) override { if (!files.count(s)) return FileRead::Missing; text = files[s]; return FileRead::Ok; }
  bool replace(unsigned s, const std::string& text) override { files[s] = text; return true; }
  bool remove(unsigned s) override { return !failRemove && files.erase(s); }
};
struct Fixture {
  Files files; TelemetryQueue queue{files}; TelemetryBatch batch;
  Fixture() { queue.restore(); queue.append(row(1)); queue.append(row(2)); queue.append(row(3, false)); prepareBatch(queue, device(), batch); }
};
std::string receipt(const TelemetryBatch& batch, bool duplicate = false) {
  JsonDocument d; d["accepted"] = duplicate ? 0 : batch.rows.size(); d["duplicates"] = duplicate ? batch.rows.size() : 0;
  if (duplicate) d["ingest_revision"] = nullptr; else d["ingest_revision"] = "1";
  auto items = d["items"].to<JsonArray>();
  for (const auto& r : batch.rows) { auto item = items.add<JsonObject>(); item["id"] = r.id; item["status"] = duplicate ? "duplicate" : "accepted"; }
  std::string text; serializeJson(d, text); return text;
}
std::string serialize(JsonDocument& d) { std::string text; serializeJson(d, text); return text; }
struct Store : NetworkStore { bool fail = false; std::string text; bool save(const NetworkCredentials& n) override { if (fail) return false; text = encodeNetwork(n); return true; } };
struct Validator : CertificateValidator { bool accept = true; bool valid(const std::string&) override { return accept; } };
}
void batch_contains_only_ready_immutable_dto_records() {
  Fixture f; TEST_ASSERT_EQUAL_UINT(2, f.batch.rows.size()); JsonDocument d;
  TEST_ASSERT_FALSE(bool(deserializeJson(d, f.batch.body)));
  TEST_ASSERT_EQUAL_STRING(device().station.c_str(), d["station_id"].as<std::string>().c_str());
  TEST_ASSERT_EQUAL_UINT(2, d["items"].size());
  TEST_ASSERT_EQUAL_STRING(row(1).signature.c_str(), d["items"][0]["signature"].as<std::string>().c_str());
  const auto original = f.files.files; TelemetryBatch again; prepareBatch(f.queue, device(), again);
  TEST_ASSERT_EQUAL_STRING(f.batch.body.c_str(), again.body.c_str()); TEST_ASSERT_TRUE(original == f.files.files);
}
void batch_limit_and_farm_isolation() {
  Files files; TelemetryQueue q(files); q.restore();
  for (unsigned n = 1; n < 10; ++n) q.append(row(n));
  TelemetryBatch batch; TEST_ASSERT_TRUE(prepareBatch(q, device(), batch)); TEST_ASSERT_EQUAL_UINT(kSendBatchLimit, batch.rows.size());
  auto wrong = device(); wrong.farm = id(999); TEST_ASSERT_FALSE(prepareBatch(q, wrong, batch));
  wrong = device(); wrong.station = id(999); TEST_ASSERT_FALSE(prepareBatch(q, wrong, batch));
}
void pending_only_is_not_transmittable() {
  Files files; TelemetryQueue q(files); q.restore(); q.append(row(1, false)); TelemetryBatch batch;
  TEST_ASSERT_FALSE(prepareBatch(q, device(), batch)); TEST_ASSERT_EQUAL_UINT(1, q.size());
  TEST_ASSERT_TRUE(q.ready(0).empty());
}
void accepted_receipts_delete_only_selected_ids() {
  Fixture f; auto result = applyReceipt(f.queue, f.batch, 200, receipt(f.batch));
  TEST_ASSERT_TRUE(result.valid); TEST_ASSERT_EQUAL_UINT(2, result.accepted); TEST_ASSERT_EQUAL_UINT(2, result.removed);
  TEST_ASSERT_EQUAL_UINT(1, f.queue.size()); TEST_ASSERT_EQUAL_UINT(1, f.queue.pending());
}
void duplicate_receipts_and_reordered_items_are_valid() {
  Fixture f; JsonDocument d; deserializeJson(d, receipt(f.batch, true));
  d["items"][0]["id"] = f.batch.rows[1].id; d["items"][1]["id"] = f.batch.rows[0].id;
  auto result = applyReceipt(f.queue, f.batch, 200, serialize(d));
  TEST_ASSERT_TRUE(result.valid); TEST_ASSERT_EQUAL_UINT(2, result.duplicates); TEST_ASSERT_EQUAL_UINT(1, f.queue.size());
}
void mixed_receipts_require_the_complete_contract() {
  Fixture f; JsonDocument d; deserializeJson(d, receipt(f.batch));
  d["accepted"] = 1; d["duplicates"] = 1; d["items"][1]["status"] = "duplicate";
  auto result = applyReceipt(f.queue, f.batch, 200, serialize(d));
  TEST_ASSERT_TRUE(result.valid); TEST_ASSERT_EQUAL_UINT(2, result.removed);
  Fixture missing; deserializeJson(d, receipt(missing.batch, true));
  d.remove("ingest_revision"); d["unexpected"] = nullptr;
  TEST_ASSERT_FALSE(applyReceipt(missing.queue, missing.batch, 200, serialize(d)).valid);
  TEST_ASSERT_EQUAL_UINT(3, missing.queue.size());
}
void network_server_errors_preserve_exact_files() {
  for (int status : {-1, 0, 201, 301, 400, 401, 403, 409, 422, 429, 500, 503}) {
    Fixture f; const auto before = f.files.files;
    TEST_ASSERT_FALSE(applyReceipt(f.queue, f.batch, status, receipt(f.batch)).valid);
    TEST_ASSERT_TRUE(before == f.files.files);
  }
}
void malformed_or_oversized_json_never_acknowledges() {
  for (const auto& text : {std::string("not json"), std::string("{}"), std::string("null"), std::string(kResponseLimit + 1, 'x')}) {
    Fixture f; const auto before = f.files.files;
    TEST_ASSERT_FALSE(applyReceipt(f.queue, f.batch, 200, text).valid); TEST_ASSERT_TRUE(before == f.files.files);
  }
}
void partial_unknown_duplicate_ids_and_states_are_rejected_atomically() {
  for (unsigned variant = 0; variant < 8; ++variant) {
    Fixture f; JsonDocument d; deserializeJson(d, receipt(f.batch));
    if (variant == 0) d["items"].as<JsonArray>().remove(1);
    if (variant == 1) d["items"][1]["id"] = id(999);
    if (variant == 2) d["items"][1]["id"] = f.batch.rows[0].id;
    if (variant == 3) d["items"][1]["status"] = "rejected";
    if (variant == 4) d["accepted"] = 1;
    if (variant == 5) d["items"][1]["status"] = "duplicate";
    if (variant == 6) d["accepted"] = "2";
    if (variant == 7) d["items"][1] = 42;
    const auto before = f.files.files;
    TEST_ASSERT_FALSE(applyReceipt(f.queue, f.batch, 200, serialize(d)).valid); TEST_ASSERT_TRUE(before == f.files.files);
  }
}
void invalid_revision_rejects_whole_response() {
  for (const char* revision : {"", "0", "-1", "1x", "9223372036854775808"}) {
    Fixture f; JsonDocument d; deserializeJson(d, receipt(f.batch)); d["ingest_revision"] = revision;
    TEST_ASSERT_FALSE(applyReceipt(f.queue, f.batch, 200, serialize(d)).valid); TEST_ASSERT_EQUAL_UINT(3, f.queue.size());
  }
  Fixture f; JsonDocument d; deserializeJson(d, receipt(f.batch, true)); d["ingest_revision"] = "1";
  TEST_ASSERT_FALSE(applyReceipt(f.queue, f.batch, 200, serialize(d)).valid);
}
void local_delete_failure_keeps_unremoved_records_for_replay() {
  Fixture f; f.files.failRemove = true;
  auto result = applyReceipt(f.queue, f.batch, 200, receipt(f.batch));
  TEST_ASSERT_TRUE(result.valid); TEST_ASSERT_EQUAL_UINT(0, result.removed); TEST_ASSERT_EQUAL_UINT(3, f.queue.size());
  f.files.failRemove = false;
  result = applyReceipt(f.queue, f.batch, 200, receipt(f.batch, true));
  TEST_ASSERT_EQUAL_UINT(2, result.removed);
}
void endpoint_requires_https_and_exact_contract_path() {
  for (const char* base : {"https://localhost:8443", "https://localhost:8443/", "https://localhost:8443/api/v1", "https://localhost:8443/api/v1/iot/measurements:batch"})
    TEST_ASSERT_EQUAL_STRING("https://localhost:8443/api/v1/iot/measurements:batch", measurementEndpoint(base).c_str());
  for (const char* base : {"http://localhost:8003", "https://host/other", "https://user:pass@host", "https://host/?a=b", ""})
    TEST_ASSERT_TRUE(measurementEndpoint(base).empty());
}
void retry_backoff_and_manual_request_are_bounded() {
  SendSchedule s; TEST_ASSERT_FALSE(s.due(100, 60000)); s.request(); TEST_ASSERT_TRUE(s.due(100, 60000));
  uint64_t now = 100;
  for (unsigned delay : {5000u, 10000u, 20000u, 40000u, 80000u, 160000u, 300000u, 300000u}) {
    s.complete(now, false); s.request(); TEST_ASSERT_FALSE(s.due(now + delay - 1, 60000));
    TEST_ASSERT_TRUE(s.due(now + delay, 60000)); now += delay;
  }
  s.complete(now, true); TEST_ASSERT_FALSE(s.due(now + 249, 60000)); TEST_ASSERT_TRUE(s.due(now + 250, 60000));
  s.empty(now + 250); TEST_ASSERT_FALSE(s.due(now + 60249, 60000)); TEST_ASSERT_TRUE(s.due(now + 60250, 60000));
}
void sntp_anchor_is_synced_and_does_not_resign_old_rows() {
  Fixture f; const auto signature = f.batch.rows[0].signature;
  BootTimeSource clock; TEST_ASSERT_TRUE(clock.anchor(id(200), 1000, 1797325200, "synced", 123456));
  TEST_ASSERT_TRUE(f.queue.finalize(clock, device()));
  TEST_ASSERT_EQUAL_STRING(signature.c_str(), f.queue.ready(1)[0].signature.c_str());
  auto rows = f.queue.ready(6); TEST_ASSERT_EQUAL_STRING("synced", rows[2].timeQuality.c_str());
  TEST_ASSERT_EQUAL_STRING("2026-12-15T09:00:00.123000Z", rows[2].measuredAt.c_str());
  TEST_ASSERT_FALSE(clock.anchor(id(200), 0, 1797325200, "invented"));
  TEST_ASSERT_FALSE(clock.anchor(id(200), 0, 1797325200, "synced", 1000000));
}
void credential_codec_rejects_header_injection_and_oversize() {
  NetworkCredentials c; c.token = "synthetic-token-test-only"; c.caPem = "test CA";
  NetworkCredentials restored; TEST_ASSERT_TRUE(decodeNetwork(encodeNetwork(c), restored));
  TEST_ASSERT_EQUAL_STRING(c.token.c_str(), restored.token.c_str());
  for (const char* token : {"short", "x\r\nAuthorization: hack", "some token with spaces"}) TEST_ASSERT_FALSE(tokenValid(token));
  TEST_ASSERT_FALSE(tokenValid(std::string(257, 'a'))); TEST_ASSERT_FALSE(decodeNetwork(std::string(8193, 'a'), restored));
}
void network_commands_do_not_echo_token_and_commit_atomically() {
  NetworkCredentials c; Store store; Validator ca; NetworkCommands cmd(c, store, ca); std::string reply;
  const std::string secret = "synthetic-token-test-only";
  cmd.execute("station-token " + secret, reply); TEST_ASSERT_EQUAL_STRING(secret.c_str(), c.token.c_str());
  TEST_ASSERT_TRUE(reply.find(secret) == std::string::npos);
  store.fail = true; cmd.execute("station-token another-synthetic-token", reply); TEST_ASSERT_EQUAL_STRING(secret.c_str(), c.token.c_str());
  store.fail = false; cmd.execute("station-token bad", reply); TEST_ASSERT_EQUAL_STRING(secret.c_str(), c.token.c_str());
  TEST_ASSERT_FALSE(cmd.execute("send", reply));
}
void ca_chunks_validate_size_x509_and_preserve_old_ca_on_error() {
  NetworkCredentials c; c.caPem = "old CA"; Store store; Validator ca; NetworkCommands cmd(c, store, ca); std::string reply;
  cmd.execute("tls-ca-add AAAA", reply); TEST_ASSERT_EQUAL_STRING("old CA", c.caPem.c_str());
  cmd.execute("tls-ca-begin", reply); cmd.execute("tls-ca-add AAAA", reply);
  ca.accept = false; cmd.execute("tls-ca-save", reply); TEST_ASSERT_EQUAL_STRING("old CA", c.caPem.c_str());
  ca.accept = true; cmd.execute("tls-ca-save", reply); TEST_ASSERT_TRUE(c.caPem.find("BEGIN CERTIFICATE") != std::string::npos);
  const auto before = c.caPem; cmd.execute("tls-ca-begin", reply);
  for (unsigned n = 0; n < 17; ++n) cmd.execute("tls-ca-add " + std::string(256, 'A'), reply);
  cmd.execute("tls-ca-save", reply); TEST_ASSERT_EQUAL_STRING(before.c_str(), c.caPem.c_str());
}
int main() {
  UNITY_BEGIN();
  RUN_TEST(batch_contains_only_ready_immutable_dto_records); RUN_TEST(batch_limit_and_farm_isolation);
  RUN_TEST(pending_only_is_not_transmittable); RUN_TEST(accepted_receipts_delete_only_selected_ids);
  RUN_TEST(duplicate_receipts_and_reordered_items_are_valid); RUN_TEST(network_server_errors_preserve_exact_files);
  RUN_TEST(mixed_receipts_require_the_complete_contract);
  RUN_TEST(malformed_or_oversized_json_never_acknowledges); RUN_TEST(partial_unknown_duplicate_ids_and_states_are_rejected_atomically);
  RUN_TEST(invalid_revision_rejects_whole_response); RUN_TEST(local_delete_failure_keeps_unremoved_records_for_replay);
  RUN_TEST(endpoint_requires_https_and_exact_contract_path); RUN_TEST(retry_backoff_and_manual_request_are_bounded);
  RUN_TEST(sntp_anchor_is_synced_and_does_not_resign_old_rows); RUN_TEST(credential_codec_rejects_header_injection_and_oversize);
  RUN_TEST(network_commands_do_not_echo_token_and_commit_atomically); RUN_TEST(ca_chunks_validate_size_x509_and_preserve_old_ca_on_error);
  return UNITY_END();
}
