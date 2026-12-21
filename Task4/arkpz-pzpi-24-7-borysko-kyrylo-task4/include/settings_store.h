#pragma once

#include "settings.h"

namespace pasture {
class NvsSettingsStore : public SettingsStore {
 public:
  LoadResult load(Settings& target) override;
  bool save(const Settings& settings) override;
};
}  // namespace pasture
