#include "settings_store.h"

#include <Preferences.h>

namespace pasture {
namespace {
constexpr const char* kNamespace = "pasture4";
constexpr const char* kKey = "config";
}

LoadResult NvsSettingsStore::load(Settings& target) {
  Preferences nvs;
  if (!nvs.begin(kNamespace, false)) return LoadResult::Unavailable;
  if (!nvs.isKey(kKey)) { nvs.end(); return LoadResult::Missing; }
  const size_t length = nvs.getBytesLength(kKey);
  if (length < 16 || length > kMaxSettingsBytes) { nvs.end(); return LoadResult::Invalid; }
  std::vector<uint8_t> bytes(length);
  const size_t read = nvs.getBytes(kKey, bytes.data(), bytes.size());
  nvs.end();
  return read == length && decodeSettings(bytes.data(), bytes.size(), target) ? LoadResult::Loaded : LoadResult::Invalid;
}

bool NvsSettingsStore::save(const Settings& settings) {
  const auto bytes = encodeSettings(settings);
  if (bytes.empty()) return false;
  Preferences nvs;
  if (!nvs.begin(kNamespace, false)) return false;
  // Єдиний blob/commit замість частково оновлених незалежних ключів.
  const bool saved = nvs.putBytes(kKey, bytes.data(), bytes.size()) == bytes.size();
  nvs.end();
  return saved;
}
}  // namespace pasture
