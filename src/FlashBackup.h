#pragma once
#include <cstdint>
#include <cstddef>
#include <string>
#include <vector>

namespace flash_backup {
struct Entry {
  std::string label;
  uint32_t address = 0, size = 0;
  uint8_t type = 0, subtype = 0;
  bool encrypted = false, running = false, boot = false;
};
struct Inventory {
  uint32_t flashSize = 0;
  bool encrypted = false, valid = false;
  std::vector<Entry> entries;
};
Inventory inventory();
struct Report {
  bool ok = false;
  std::string directory, error;
};
using Progress = void (*)(size_t done, size_t total, bool verifying);
// Read only. The optional partition identifies a live partition by address,
// size, type and subtype; nullptr requests the whole chip.
Report save(const Entry* partition, Progress progress);
struct RestorePlan {
  bool ok=false, eligible=false;
  std::string id, label, error, digest, layout;
  uint32_t address=0,size=0,subtype=0;
};
std::vector<std::string> listBackups();
// Verify fresh NVS backup and compare exact live bytes before a logical write.
// This grants no raw restore/erase permission.
bool verifyCurrentNvs(const std::string& directory,std::string& error);
// Verify manifest, payload, device identity and live table without writing flash.
RestorePlan inspect(const std::string& id,Progress progress);
// Restore only a verified inactive OTA app; never change boot metadata.
Report restoreInactiveApp(const RestorePlan& confirmed,Progress progress);
}
