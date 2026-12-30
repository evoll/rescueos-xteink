#pragma once
#include "FlashBackup.h"
#include <cstdint>
#include <string>

namespace nvs_editor {
struct Selection {
  std::string space,key,error;
  uint8_t value=0;
  bool ok=false;
};
struct Result {
  std::string backup,error;
  bool ok=false,writeAttempted=false;
};
// Explicit existing u8 only; does not initialize NVS or create keys.
Selection read(const std::string& space,const std::string& key);
// Save, verify and recheck all prerequisites before the logical NVS write.
Result change(const Selection& expected,uint8_t target,flash_backup::Progress progress);
}
