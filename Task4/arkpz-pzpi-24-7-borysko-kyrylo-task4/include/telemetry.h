#pragma once
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>
#include "measurements.h"

namespace pasture {
constexpr unsigned kQueueCapacity = 64;
bool uuidValid(const std::string& value);
std::string normalizedUuid(std::string value);
bool seedFromHex(const std::string& value, uint8_t seed[32]);
std::string hexBytes(const uint8_t* value, size_t size);
struct Identity {
  std::string farm, station, deployment;
  uint8_t seed[32]{};
  bool hasKey = false;
  bool valid() const;
};
struct TelemetryRecord {
  std::string id, farm, station, deployment, boot, metric;
  uint64_t sequence = 0, tickMs = 0;
  int32_t milliValue = 0;
  bool ready = false;
  std::string measuredAt, quality = "valid", timeQuality, signature, publicKey;
};
std::string decimalValue(int32_t milli);
std::string canonicalTelemetry(const TelemetryRecord& row);
std::string encodeRecord(const TelemetryRecord& row);
bool decodeRecord(const std::string& text, TelemetryRecord& row);
std::string wireRecord(const TelemetryRecord& row);
bool signRecord(TelemetryRecord& row, const Identity& identity);
bool verifyRecord(const TelemetryRecord& row);

class TimeSource {
 public:
  virtual ~TimeSource() = default;
  virtual bool resolve(const std::string& boot, uint64_t tickMs, std::string& utc, std::string& quality) const = 0;
};
class BootTimeSource : public TimeSource {
 public:
  bool anchor(const std::string& boot, uint64_t tickMs, uint64_t utcSeconds,
              const std::string& quality = "estimated", uint32_t microseconds = 0);
  bool resolve(const std::string& boot, uint64_t tickMs, std::string& utc, std::string& quality) const override;
 private:
  std::string boot_;
  std::string quality_ = "estimated";
  uint64_t tick_ = 0, utcMs_ = 0;
};

enum class FileRead { Missing, Ok, Error };
class QueueFiles {
 public:
  virtual ~QueueFiles() = default;
  virtual FileRead read(unsigned slot, std::string& text) = 0;
  virtual bool replace(unsigned slot, const std::string& text) = 0;
  virtual bool remove(unsigned slot) = 0;
};
class TelemetryQueue {
 public:
  explicit TelemetryQueue(QueueFiles& files) : files_(files) {}
  bool restore();
  bool append(const TelemetryRecord& row);
  bool finalize(const TimeSource& clock, const Identity& identity);
  // Викликає тільки довірений транспорт після перевіреної відповіді
  // сервера та зіставлення квитанції з надісланим id/signature. Serial цього не надає.
  bool acknowledgeConfirmed(const std::string& id, const std::string& signature);
  unsigned size() const;
  unsigned pending() const;
  unsigned blocked(const std::string& currentBoot) const;
  bool first(TelemetryRecord& target) const;
  std::vector<TelemetryRecord> ready(unsigned limit) const;
  std::vector<std::string> readyIds() const;
  bool getReady(const std::string& id, TelemetryRecord& row) const;
  bool readable() const { return healthy_; }
  std::string error;
 private:
  QueueFiles& files_;
  std::vector<TelemetryRecord> rows_;
  std::vector<unsigned> slots_;
  bool healthy_ = false;
};
bool captureRecord(const Reading& reading, const Identity& identity, const std::string& boot,
                   uint64_t sequence, uint64_t tick, const std::string& id, TelemetryRecord& target);
std::string encodeIdentity(const Identity& identity);
bool decodeIdentity(const std::string& text, Identity& identity);
class IdentityStore {
 public:
  virtual ~IdentityStore() = default;
  virtual bool save(const Identity& identity) = 0;
};
class TelemetryCommands {
 public:
  TelemetryCommands(Identity& identity, IdentityStore& store, TelemetryQueue& queue,
                    BootTimeSource& clock, const std::string& boot)
      : identity_(identity), store_(store), queue_(queue), clock_(clock), boot_(boot) {}
  bool execute(const std::string& line, uint64_t tick, std::string& reply);
 private:
  Identity& identity_;
  IdentityStore& store_;
  TelemetryQueue& queue_;
  BootTimeSource& clock_;
  std::string boot_;
};
}  // namespace pasture
