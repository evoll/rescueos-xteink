#include "NvsEditor.h"
#include <esp_partition.h>
#include <esp_flash_encrypt.h>
#include <esp_secure_boot.h>
#include <nvs.h>

namespace nvs_editor {
namespace {
bool validName(const std::string& value){
  if(value.empty()||value.size()>15)return false;
  for(unsigned char c:value)if(c<32||c>=127)return false;
  return true;
}
bool writablePartition(flash_backup::Entry& out,std::string& error){
  const auto* part=esp_partition_find_first(ESP_PARTITION_TYPE_DATA,ESP_PARTITION_SUBTYPE_DATA_NVS,"nvs");
  const auto inventory=flash_backup::inventory();
  if(!inventory.valid||inventory.flashSize!=0x1000000||!part||
     part->address!=0x9000||part->size!=0x5000){
    error="Unsupported NVS layout";return false;
  }
  if(inventory.encrypted||part->encrypted||part->readonly||esp_flash_encryption_enabled()||
     esp_secure_boot_enabled()){
    error="Protected NVS/flash: writing blocked";return false;
  }
  for(const auto& entry:inventory.entries){
    if(entry.label=="nvs"&&entry.address==part->address&&entry.size==part->size&&
       entry.type==1&&entry.subtype==2&&!entry.encrypted){
      out=entry;return true;
    }
  }
  error="NVS partition not verified";return false;
}
}
Selection read(const std::string& space,const std::string& key){
  Selection result;
  result.space=space;result.key=key;
  if(!validName(space)||!validName(key)){result.error="Invalid NVS name";return result;}
  nvs_handle_t handle;
  const auto opened=nvs_open_from_partition("nvs",space.c_str(),NVS_READONLY,&handle);
  if(opened!=ESP_OK){result.error=esp_err_to_name(opened);return result;}
  const auto rc=nvs_get_u8(handle,key.c_str(),&result.value);
  nvs_close(handle);
  if(rc!=ESP_OK){result.error=esp_err_to_name(rc);return result;}
  result.ok=true;return result;
}
Result change(const Selection& expected,uint8_t target,flash_backup::Progress progress){
  Result result;
  auto fail=[&](const std::string& why){result.error=why;return result;};
  if(!expected.ok||!validName(expected.space)||!validName(expected.key))
    return fail("Existing u8 key required");
#if defined(FREEINK_DEVICE_X4PRO) && FREEINK_DEVICE_X4PRO
  if(expected.space=="hw_calib"&&expected.key=="region"&&(target>2||expected.value>2))
    return fail("Unknown X4 Pro stock region value");
#endif
  auto current=read(expected.space,expected.key);
  if(!current.ok||current.value!=expected.value)return fail("NVS key/type/value changed");
  if(target==expected.value){result.ok=true;return result;}
  flash_backup::Entry part;
  std::string error;
  if(!writablePartition(part,error))return fail(error);
  const auto backup=flash_backup::save(&part,progress);
  result.backup=backup.directory;
  if(!backup.ok)return fail("Backup failed: "+backup.error);
  if(!flash_backup::verifyCurrentNvs(result.backup,error))return fail(error);
  if(!writablePartition(part,error))return fail(error);
  // Never create a namespace or key: confirm an existing u8 with a read-only
  // handle immediately before opening the same namespace for writing.
  current=read(expected.space,expected.key);
  if(!current.ok||current.value!=expected.value)return fail("NVS key changed after backup");
  nvs_handle_t handle;
  const auto opened=nvs_open_from_partition("nvs",expected.space.c_str(),NVS_READWRITE,&handle);
  if(opened!=ESP_OK)return fail(esp_err_to_name(opened));
  uint8_t before=0;
  auto rc=nvs_get_u8(handle,expected.key.c_str(),&before);
  if(rc!=ESP_OK||before!=expected.value){
    nvs_close(handle);return fail("NVS changed before set");
  }
  result.writeAttempted=true;
  rc=nvs_set_u8(handle,expected.key.c_str(),target);
  if(rc==ESP_OK)rc=nvs_commit(handle);
  nvs_close(handle);
  if(rc!=ESP_OK)return fail(std::string("Write/commit failed: ")+esp_err_to_name(rc));
  const auto verified=read(expected.space,expected.key);
  if(!verified.ok||verified.value!=target)return fail("NVS readback mismatch");
  result.ok=true;return result;
}
}
