#pragma once
#include <string>
#include <vector>

namespace nvs_inventory {
struct Entry { std::string space,key,type; };
struct Report { std::vector<Entry> entries; std::string error; bool truncated=false; };
// Metadata only. Does not initialize, erase, open for writing, or read values.
Report scan();
}
