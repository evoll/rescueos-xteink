#include "NvsInventory.h"
#include <nvs.h>
#include <algorithm>

namespace nvs_inventory {
namespace {
const char* typeName(nvs_type_t type){
  switch(type){
    case NVS_TYPE_U8:return "u8";
    case NVS_TYPE_I8:return "i8";
    case NVS_TYPE_U16:return "u16";
    case NVS_TYPE_I16:return "i16";
    case NVS_TYPE_U32:return "u32";
    case NVS_TYPE_I32:return "i32";
    case NVS_TYPE_U64:return "u64";
    case NVS_TYPE_I64:return "i64";
    case NVS_TYPE_STR:return "string";
    case NVS_TYPE_BLOB:return "blob";
    default:return "unknown";
  }
}
}
Report scan(){
  Report result;
  nvs_iterator_t it=nullptr;
  esp_err_t rc=nvs_entry_find("nvs",nullptr,NVS_TYPE_ANY,&it);
  constexpr size_t limit=128;
  while(rc==ESP_OK){
    nvs_entry_info_t info{};
    rc=nvs_entry_info(it,&info);
    if(rc!=ESP_OK)break;
    result.entries.push_back({info.namespace_name,info.key,typeName(info.type)});
    rc=nvs_entry_next(&it);
    if(result.entries.size()>=limit&&rc==ESP_OK){result.truncated=true;break;}
  }
  nvs_release_iterator(it);
  if(rc!=ESP_OK&&rc!=ESP_ERR_NVS_NOT_FOUND)result.error=esp_err_to_name(rc);
  std::sort(result.entries.begin(),result.entries.end(),[](const Entry& a,const Entry& b){
    return a.space==b.space?a.key<b.key:a.space<b.space;
  });
  return result;
}
}
