#pragma once
#include "telemetry.h"
#include "settings.h"
namespace pasture {
constexpr unsigned kSendBatchLimit = 6;
constexpr size_t kResponseLimit = 4096;
struct TelemetryBatch {
  std::vector<TelemetryRecord> rows;
  std::string body;
};
bool prepareBatch(const TelemetryQueue& queue, const Identity& identity, TelemetryBatch& batch);
std::string measurementEndpoint(const std::string& base);
struct ReceiptResult {
  bool valid = false;
  unsigned accepted = 0, duplicates = 0, removed = 0;
  std::string message;
};
ReceiptResult applyReceipt(TelemetryQueue& queue, const TelemetryBatch& batch,
                           int status, const std::string& response);
// Один цикл спорожнює підписану частину порціями, із паузою між порціями.
// Помилки: 5/10/20/.../300 с; ручна команда не обходить backoff.
class SendSchedule {
 public:
  void request() { requested_ = true; }
  bool due(uint64_t now, uint32_t interval) const;
  void complete(uint64_t now, bool success);
  void empty(uint64_t now);
 private:
  bool requested_ = false, draining_ = false;
  unsigned failures_ = 0;
  uint64_t lastCycle_ = 0, retryAt_ = 0;
};
struct NetworkCredentials {
  std::string token, caPem;
};
bool tokenValid(const std::string& token);
std::string encodeNetwork(const NetworkCredentials& credentials);
bool decodeNetwork(const std::string& text, NetworkCredentials& credentials);
class NetworkStore {
 public:
  virtual ~NetworkStore() = default;
  virtual bool save(const NetworkCredentials& credentials) = 0;
};
class CertificateValidator {
 public:
  virtual ~CertificateValidator() = default;
  virtual bool valid(const std::string& pem) = 0;
};
class NetworkCommands {
 public:
  NetworkCommands(NetworkCredentials& credentials, NetworkStore& store, CertificateValidator& ca)
      : credentials_(credentials), store_(store), ca_(ca) {}
  bool execute(const std::string& line, std::string& reply);
 private:
  NetworkCredentials& credentials_;
  NetworkStore& store_;
  CertificateValidator& ca_;
  std::string staging_;
  bool collecting_ = false;
};
}  // namespace pasture
