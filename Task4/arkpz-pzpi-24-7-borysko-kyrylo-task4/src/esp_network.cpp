#include "esp_network.h"
#include "telemetry_storage.h"
#include <Arduino.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <Preferences.h>
#include <mbedtls/x509_crt.h>
#include <esp_sntp.h>
#include <sys/time.h>
#include <atomic>
#include <algorithm>
#include <new>
#include <utility>

namespace pasture {
namespace {
std::atomic<bool> timeUpdated{false};
void timeCallback(struct timeval*) { timeUpdated.store(true); }
struct Job {
  TelemetryBatch batch;
  std::string url, token, ca;
};
struct Result {
  Job* job = nullptr;
  int status = -1;
  std::string body;
};
struct WorkerQueues { QueueHandle_t input, output; };
class LimitedBody : public Stream {
 public:
  std::string text;
  size_t write(uint8_t byte) override { return write(&byte, 1); }
  size_t write(const uint8_t* bytes, size_t length) override {
    if (text.size() + length > kResponseLimit) return 0;
    text.append(reinterpret_cast<const char*>(bytes), length); return length;
  }
  int available() override { return 0; }
  int read() override { return -1; }
  int peek() override { return -1; }
  void flush() override {}
};
void worker(void* argument) {
  const auto handles = *static_cast<WorkerQueues*>(argument);
  delete static_cast<WorkerQueues*>(argument);
  while (true) {
    Job* job = nullptr;
    if (xQueueReceive(handles.input, &job, portMAX_DELAY) != pdTRUE) continue;
    auto* result = new Result; result->job = job;
    WiFiClientSecure tls;
    tls.setCACert(job->ca.c_str()); // Обов'язкові ланцюжок, ім'я хоста та строк сертифіката.
    tls.setHandshakeTimeout(4);
    tls.setTimeout(5000);
    HTTPClient http;
    const char* responseHeaders[] = {"Content-Type"};
    http.collectHeaders(responseHeaders, 1);
    http.setConnectTimeout(3000);
    http.setTimeout(5000);
    http.setReuse(false);
    http.setFollowRedirects(HTTPC_DISABLE_FOLLOW_REDIRECTS);
    if (http.begin(tls, job->url.c_str())) {
      http.addHeader("Content-Type", "application/json");
      http.addHeader("Authorization", (std::string("Bearer ") + job->token).c_str());
      result->status = http.POST(reinterpret_cast<uint8_t*>(&job->batch.body[0]), job->batch.body.size());
      String contentType = http.header("Content-Type");
      const int separator = contentType.indexOf(';');
      if (separator >= 0) contentType = contentType.substring(0, separator);
      contentType.trim(); contentType.toLowerCase();
      if (result->status == 200 && contentType == "application/json" && http.getSize() <= static_cast<int>(kResponseLimit)) {
        LimitedBody body;
        if (http.writeToStream(&body) >= 0) result->body = std::move(body.text);
      }
      http.end();
    }
    // Тільки loop торкається LittleFS/черги. Очікування DNS/TLS/HTTP ізольоване.
    xQueueSend(handles.output, &result, portMAX_DELAY);
  }
}
}
bool NvsNetworkStore::load(NetworkCredentials& target) {
  Preferences p; if (!p.begin("pasture4net", false)) return false;
  const size_t size = p.getBytesLength("network");
  if (!size) { p.end(); return true; }
  if (size > 8192) { p.end(); return false; }
  std::string text(size, '\0'); const bool read = p.getBytes("network", &text[0], size) == size; p.end();
  return read && decodeNetwork(text, target);
}
bool NvsNetworkStore::save(const NetworkCredentials& credentials) {
  const auto text = encodeNetwork(credentials); NetworkCredentials checked;
  if (!decodeNetwork(text, checked)) return false;
  Preferences p; if (!p.begin("pasture4net", false)) return false;
  const bool ok = p.putBytes("network", text.data(), text.size()) == text.size(); p.end(); return ok;
}
bool EspCertificateValidator::valid(const std::string& pem) {
  mbedtls_x509_crt certificate; mbedtls_x509_crt_init(&certificate);
  const int result = mbedtls_x509_crt_parse(&certificate, reinterpret_cast<const unsigned char*>(pem.c_str()), pem.size() + 1);
  const bool valid = result == 0 && certificate.ca_istrue;
  mbedtls_x509_crt_free(&certificate); return valid;
}
bool EspNetwork::begin() {
  WiFi.persistent(false); WiFi.mode(WIFI_STA); WiFi.setAutoReconnect(false);
  jobs_ = xQueueCreate(1, sizeof(Job*)); results_ = xQueueCreate(1, sizeof(Result*));
  if (!jobs_ || !results_) {
    if (jobs_) vQueueDelete(jobs_);
    if (results_) vQueueDelete(results_);
    jobs_ = results_ = nullptr; return false;
  }
  auto* handles = new WorkerQueues{jobs_, results_};
  if (xTaskCreatePinnedToCore(worker, "pasture-https", 12288, handles, 1, nullptr, 0) != pdPASS) {
    delete handles; vQueueDelete(jobs_); vQueueDelete(results_); jobs_ = results_ = nullptr; return false;
  }
  sntp_set_time_sync_notification_cb(timeCallback);
  return true;
}
std::string EspNetwork::status() const {
  return std::string("Wi-Fi: ") + (connected_ ? "підключено" : "немає з'єднання") +
    "; SNTP: " + (synced_ ? "синхронізовано" : "очікування") +
    "; HTTPS: " + (!jobs_ ? "недоступний" : busy_ ? "очікування відповіді у фоновому завданні" : "готовий до планування");
}
void EspNetwork::poll(const Settings& settings, const NetworkCredentials& credentials, const Identity& identity,
                      const std::string& boot, BootTimeSource& clock, TelemetryQueue& queue) {
  const uint64_t now = monotonicMs();
  if (!configured_ || applied_.wifiSsid != settings.wifiSsid || applied_.wifiPassword != settings.wifiPassword) {
    WiFi.disconnect(false, false); configured_ = true; applied_ = settings; nextWifi_ = now; wifiFailures_ = 0;
  }
  const bool online = WiFi.status() == WL_CONNECTED;
  if (online != connected_) {
    connected_ = online;
    Serial.println(online ? "Wi-Fi підключено." : "Wi-Fi втрачено; черга зберігається.");
    if (online) wifiFailures_ = 0;
  }
  if (!online && !settings.wifiSsid.empty() && now >= nextWifi_) {
    WiFi.disconnect(false, false);
    WiFi.begin(settings.wifiSsid.c_str(), settings.wifiPassword.c_str());
    wifiFailures_ = std::min(wifiFailures_ + 1, 5u);
    nextWifi_ = now + std::min(uint64_t(5000) << (wifiFailures_ - 1), uint64_t(60000));
    Serial.println("Спроба підключення Wi-Fi без очікування в loop.");
  }
  if (online && !sntpStarted_) {
    configTime(0, 0, "pool.ntp.org", "time.cloudflare.com"); sntpStarted_ = true;
  }
  if (timeUpdated.exchange(false)) {
    timeval time; gettimeofday(&time, nullptr);
    if (time.tv_sec >= 1577836800 && clock.anchor(boot, monotonicMs(), time.tv_sec, "synced", time.tv_usec)) {
      synced_ = true;
      Serial.println("UTC синхронізовано через SNTP; якість synced.");
      if (!queue.finalize(clock, identity)) Serial.println(queue.error.c_str());
    } else Serial.println("SNTP надав непридатний UTC; виміри без часу не надсилаються.");
  }
  Result* result = nullptr;
  if (results_ && xQueueReceive(results_, &result, 0) == pdTRUE) {
    busy_ = false;
    // Якщо адресу/credentials змінили під час запиту, стару квитанцію не застосовуємо.
    ReceiptResult receipt;
    if (result->job->url == measurementEndpoint(settings.serverUrl) && result->job->token == credentials.token && result->job->ca == credentials.caPem)
      receipt = applyReceipt(queue, result->job->batch, result->status, result->body);
    const bool ok = receipt.valid && receipt.removed == result->job->batch.rows.size();
    schedule_.complete(now, ok);
    Serial.printf("HTTPS: код=%d; accepted=%u; duplicate=%u; вилучено=%u; %s\n", result->status,
      receipt.accepted, receipt.duplicates, receipt.removed, ok ? "успіх" : "повтор із backoff, решта записів збережена");
    delete result->job; delete result;
  }
  if (!jobs_ || busy_ || !schedule_.due(now, settings.sendIntervalMs)) return;
  if (!online || !synced_ || !identity.valid() || !tokenValid(credentials.token) || credentials.caPem.empty() || measurementEndpoint(settings.serverUrl).empty()) {
    Serial.println("Надсилання відкладено: потрібні Wi-Fi, SNTP, ідентичність, токен та CA/HTTPS URL.");
    schedule_.complete(now, false); return;
  }
  if (queue.size() == queue.pending()) { schedule_.empty(now); return; }
  auto* job = new Job;
  if (!prepareBatch(queue, identity, job->batch)) { delete job; schedule_.complete(now, false); Serial.println("Не вдалося підготувати підписаний пакет."); return; }
  job->url = measurementEndpoint(settings.serverUrl); job->token = credentials.token; job->ca = credentials.caPem;
  if (xQueueSend(jobs_, &job, 0) == pdTRUE) busy_ = true;
  else { delete job; schedule_.complete(now, false); }
}
}  // namespace pasture
