#pragma once
#include "telemetry.h"
namespace pasture {
class NvsIdentityStore : public IdentityStore {
 public:
  bool load(Identity& identity);
  bool save(const Identity& identity) override;
};
class LittleFsQueueFiles : public QueueFiles {
 public:
  bool begin();
  FileRead read(unsigned slot, std::string& text) override;
  bool replace(unsigned slot, const std::string& text) override;
  bool remove(unsigned slot) override;
 private:
  bool mounted_ = false;
};
std::string randomUuid();
uint64_t monotonicMs();
}  // namespace pasture
