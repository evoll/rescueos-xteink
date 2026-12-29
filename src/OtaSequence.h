#pragma once
#include <stdint.h>

namespace ota_boot {
// Return the first sequence greater than active that selects index.
// 0 signals invalid inputs or exhaustion; 0xFFFFFFFF is erased flash.
constexpr uint32_t nextSequence(uint32_t active, uint32_t count, uint32_t index) {
  if (count < 2 || count > 16 || index >= count || active == UINT32_MAX) return 0;
  const uint64_t delta = (index + count - (active % count)) % count;
  const uint64_t next = static_cast<uint64_t>(active) + 1 + delta;
  return next < UINT32_MAX ? static_cast<uint32_t>(next) : 0;
}
static_assert(nextSequence(0, 2, 0) == 1, "initial ota_0");
static_assert(nextSequence(1, 2, 1) == 2, "dual ota_1");
static_assert(nextSequence(2, 2, 0) == 3, "dual ota_0");
static_assert(nextSequence(1, 3, 2) == 3, "triple ota_2");
static_assert(nextSequence(3, 3, 0) == 4, "triple wrap");
static_assert(nextSequence(1, 1, 0) == 0, "single slot rejected");
static_assert(nextSequence(1, 2, 2) == 0, "invalid index");
static_assert(nextSequence(UINT32_MAX - 1, 2, 0) == 0, "no reserved sequence");
}  // namespace ota_boot
