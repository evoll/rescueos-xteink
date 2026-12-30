#!/usr/bin/env python3
"""Actual FlashBackup.cpp integration with in-memory Flash and SD mocks."""
from pathlib import Path
import subprocess
import tempfile

ROOT=Path(__file__).resolve().parents[1]
STUBS={
"Arduino.h":r"""
#pragma once
#include <cstdint>
#include <cstddef>
extern uint64_t deviceId;
struct MockESP { uint64_t getEfuseMac() const { return deviceId; } };
inline MockESP ESP;
inline void delay(unsigned) {}
""",
"esp_partition.h":r"""
#pragma once
#include <cstdint>
#include <cstddef>
constexpr int ESP_OK=0,ESP_PARTITION_TYPE_APP=0,ESP_PARTITION_TYPE_DATA=1,ESP_PARTITION_SUBTYPE_DATA_NVS=2,ESP_PARTITION_TYPE_ANY=255,ESP_PARTITION_SUBTYPE_ANY=255;
struct esp_partition_t { int type,subtype; uint32_t address,size; const char* label; bool encrypted; bool readonly=false; };
struct Iterator { size_t index; int type; };
using esp_partition_iterator_t=Iterator*;
esp_partition_iterator_t esp_partition_find(int,int,const char*);
esp_partition_iterator_t esp_partition_next(esp_partition_iterator_t);
const esp_partition_t* esp_partition_get(esp_partition_iterator_t);
const esp_partition_t* esp_partition_find_first(int,int,const char*);
void esp_partition_iterator_release(esp_partition_iterator_t);
int esp_partition_read(const esp_partition_t*,size_t,void*,size_t);
int esp_partition_write(const esp_partition_t*,size_t,const void*,size_t);
int esp_partition_erase_range(const esp_partition_t*,size_t,size_t);
""",
"esp_ota_ops.h":r"""
#pragma once
#include "esp_partition.h"
const esp_partition_t* esp_ota_get_running_partition();
const esp_partition_t* esp_ota_get_boot_partition();
""",
"esp_flash.h":r"""
#pragma once
#include <cstdint>
#include <cstddef>
int esp_flash_get_size(void*,uint32_t*);
int esp_flash_read(void*,void*,uint32_t,size_t);
""",
"esp_flash_encrypt.h":r"""
#pragma once
extern bool encryption;
inline bool esp_flash_encryption_enabled(){return encryption;}
""",
"esp_secure_boot.h":r"""
#pragma once
extern bool secureBoot;
inline bool esp_secure_boot_enabled(){return secureBoot;}
""",
"nvs.h":r"""
#pragma once
#include <cstdint>
using nvs_handle_t=unsigned;
constexpr int NVS_READONLY=0,NVS_READWRITE=1;
int nvs_open_from_partition(const char*,const char*,int,nvs_handle_t*);
int nvs_get_u8(nvs_handle_t,const char*,uint8_t*);
int nvs_set_u8(nvs_handle_t,const char*,uint8_t);
int nvs_commit(nvs_handle_t);
void nvs_close(nvs_handle_t);
inline const char* esp_err_to_name(int code){return code==0?"OK":"mock error";}
""",
"SDCardManager.h":r"""
#pragma once
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <map>
#include <set>
#include <string>
#include <vector>
constexpr int O_RDONLY=0,O_WRONLY=1,O_CREAT=2,O_EXCL=4;
extern std::map<std::string,std::vector<uint8_t>> files;
extern std::set<std::string> dirs;
extern bool sdAvailable;
struct FsFile {
  std::string path;
  size_t offset=0;
  bool opened=false;
  explicit operator bool() const {return opened;}
  bool isDirectory() const {return dirs.count(path)!=0;}
  void close(){opened=false;}
  uint64_t fileSize() const {return files.at(path).size();}
  bool seekSet(size_t p){if(!opened||p>fileSize())return false;offset=p;return true;}
  int read(void* out,size_t n){
    if(!opened||!files.count(path)||offset>fileSize()||n>fileSize()-offset)return -1;
    std::memcpy(out,files.at(path).data()+offset,n);offset+=n;return static_cast<int>(n);
  }
  size_t write(const void* p,size_t n){
    if(!opened||!files.count(path))return 0;
    auto& v=files[path];v.resize(offset+n);std::memcpy(v.data()+offset,p,n);offset+=n;return n;
  }
  bool sync(){return opened;}
  FsFile openNextFile(){return {};}
  bool getName(char* name,size_t n){if(n)name[0]=0;return false;}
};
struct MockSd {
  bool begin(){return sdAvailable;}
  bool ensureDirectoryExists(const char* p){dirs.insert(p);return true;}
  bool exists(const char* p){return dirs.count(p)||files.count(p);}
  bool mkdir(const char* p,bool){return dirs.insert(p).second;}
  FsFile open(const char* p,int flags=O_RDONLY){
    if(flags&O_CREAT){
      if((flags&O_EXCL)&&exists(p))return {};
      files[p]={};
    }
    return {p,0,exists(p)};
  }
  bool rename(const char* a,const char* b){
    if(!files.count(a)||exists(b))return false;
    files[b]=std::move(files[a]);files.erase(a);return true;
  }
};
inline MockSd SdMan;
""",
"mbedtls/sha256.h":r"""
#pragma once
#include <openssl/sha.h>
using mbedtls_sha256_context=SHA256_CTX;
inline void mbedtls_sha256_init(mbedtls_sha256_context*){}
inline void mbedtls_sha256_free(mbedtls_sha256_context*){}
inline int mbedtls_sha256_starts(mbedtls_sha256_context* p,int i){return !i&&SHA256_Init(p)==1?0:-1;}
inline int mbedtls_sha256_update(mbedtls_sha256_context* p,const unsigned char* b,size_t n){return SHA256_Update(p,b,n)==1?0:-1;}
inline int mbedtls_sha256_finish(mbedtls_sha256_context* p,unsigned char* o){return SHA256_Final(o,p)==1?0:-1;}
"""
}
HARNESS=r"""
#include "FlashBackup.h"
#include "FirmwareFlasher.h"
#include "FirmwareBoardTag.h"
#include "NvsEditor.h"
#include <nvs.h>
#include <esp_ota_ops.h>
#include <algorithm>
#include <cassert>
#include <cstring>
#include <map>
#include <set>
#include <vector>
uint64_t deviceId=0x123456789ab;
bool encryption=false,corrupt=false,secureBoot=false,sdAvailable=true;
bool failCommit=false,wrongReadback=false,missingKey=false,failWrite=false;
unsigned nvsWrites=0,commits=0;
uint8_t nvsValue=1;
const char* mockBoard="x4pro";
uint16_t mockChip=9;
unsigned erases=0;
std::map<std::string,std::vector<uint8_t>> files;
std::set<std::string> dirs;
std::vector<uint8_t> flash(0x1000000,0xff);
esp_partition_t partitions[]={{1,2,0x9000,0x5000,"nvs",false},{0,16,0x10000,8192,"app0",false},{0,17,0x30000,8192,"app1",false}};
const esp_partition_t* running=&partitions[1];
const esp_partition_t* boot=&partitions[1];
const esp_partition_t* esp_ota_get_running_partition(){return running;}
const esp_partition_t* esp_ota_get_boot_partition(){return boot;}
esp_partition_iterator_t esp_partition_find(int type,int,const char*){
  size_t i=0;while(i<3&&type!=255&&partitions[i].type!=type)++i;
  return i<3?new Iterator{i,type}:nullptr;
}
esp_partition_iterator_t esp_partition_next(esp_partition_iterator_t i){
  do{++i->index;}while(i->index<3&&i->type!=255&&partitions[i->index].type!=i->type);
  if(i->index<3)return i;
  delete i;return nullptr;
}
const esp_partition_t* esp_partition_get(esp_partition_iterator_t i){return &partitions[i->index];}
void esp_partition_iterator_release(esp_partition_iterator_t i){delete i;}
const esp_partition_t* esp_partition_find_first(int type,int subtype,const char* name){
  for(const auto& part:partitions)if(part.type==type&&part.subtype==subtype&&std::strcmp(part.label,name)==0)return &part;
  return nullptr;
}
int nvs_open_from_partition(const char* part,const char* space,int mode,nvs_handle_t* h){
  if(std::strcmp(part,"nvs")||(std::strcmp(space,"hw_calib")&&std::strcmp(space,"user_config")))return -1;
  *h=mode+1;return 0;
}
int nvs_get_u8(nvs_handle_t,const char* key,uint8_t* out){
  if(missingKey||(std::strcmp(key,"region")&&std::strcmp(key,"net_en")))return -1;
  *out=nvsValue;return 0;
}
int nvs_set_u8(nvs_handle_t handle,const char* key,uint8_t value){
  assert(handle==2&&(std::strcmp(key,"region")==0||std::strcmp(key,"net_en")==0));++nvsWrites;
  if(failWrite)return -1;
  if(!wrongReadback)nvsValue=value;
  flash[0x9000]=nvsValue;return 0;
}
int nvs_commit(nvs_handle_t handle){assert(handle==2);++commits;return failCommit?-1:0;}
void nvs_close(nvs_handle_t){}
int esp_flash_get_size(void*,uint32_t* n){*n=flash.size();return 0;}
int esp_flash_read(void*,void* b,uint32_t a,size_t n){
  if(a>flash.size()||n>flash.size()-a)return -1;
  std::memcpy(b,flash.data()+a,n);return 0;
}
int esp_partition_read(const esp_partition_t* p,size_t pos,void* b,size_t n){
  if(pos>p->size||n>p->size-pos)return -1;
  return esp_flash_read(nullptr,b,p->address+pos,n);
}
int esp_partition_erase_range(const esp_partition_t* p,size_t pos,size_t n){
  assert(p==&partitions[2]&&p!=running&&p!=boot&&pos%4096==0&&n==4096&&pos+n<=p->size);
  std::fill_n(flash.begin()+p->address+pos,n,0xff);++erases;return 0;
}
int esp_partition_write(const esp_partition_t* p,size_t pos,const void* bytes,size_t n){
  assert(p==&partitions[2]&&p!=running&&p!=boot&&pos+n<=p->size);
  std::memcpy(flash.data()+p->address+pos,bytes,n);
  if(corrupt)flash[p->address+pos]^=1;
  return 0;
}
uint16_t firmware_flash::runningPartitionChipId(){return mockChip;}
firmware_flash::Result firmware_flash::validateImageFilePrefix(const char*,size_t){return firmware_flash::Result::OK;}
firmware_flash::Result firmware_flash::validatePartitionImage(const esp_partition_t*,size_t){return firmware_flash::Result::OK;}
const char* board_tag::boardName(){return mockBoard;}
size_t board_tag::boardNameLen(){return std::strlen(mockBoard);}
int main(){
  using namespace flash_backup;
  const auto inv=inventory();assert(inv.valid&&inv.entries.size()==3);
  for(unsigned i=0;i<8192;++i)flash[0x30000+i]=i%251;
  const auto saved=save(&inv.entries[2],nullptr);assert(saved.ok);
  const auto payload=files.at(saved.directory+"/data.bin");
  const auto plan=inspect("0001",nullptr);assert(plan.ok&&plan.eligible&&!erases);
  boot=&partitions[2];assert(!inspect("0001",nullptr).eligible);
  assert(!restoreInactiveApp(plan,nullptr).ok&&!erases);
  boot=running;running=&partitions[2];assert(!restoreInactiveApp(plan,nullptr).ok&&!erases);
  running=&partitions[1];
  ++deviceId;assert(!restoreInactiveApp(plan,nullptr).ok&&!erases);--deviceId;
  flash[0x8000]^=1;assert(!restoreInactiveApp(plan,nullptr).ok&&!erases);flash[0x8000]^=1;
  files[saved.directory+"/data.bin"][100]^=1;assert(!restoreInactiveApp(plan,nullptr).ok&&!erases);
  files[saved.directory+"/data.bin"][100]^=1;
  encryption=true;assert(!restoreInactiveApp(plan,nullptr).ok&&!erases);encryption=false;
  const auto nvs=save(&inv.entries[0],nullptr);assert(nvs.ok);
  assert(inspect("0002",nullptr).ok&&!inspect("0002",nullptr).eligible);
  std::string error;assert(verifyCurrentNvs(nvs.directory,error));
  flash[0x9000]^=1;assert(!verifyCurrentNvs(nvs.directory,error));flash[0x9000]^=1;
  const auto selected=nvs_editor::read("hw_calib","region");assert(selected.ok&&selected.value==1);
  assert(nvs_editor::change(selected,1,nullptr).ok&&nvsWrites==0);
  assert(!nvs_editor::change(selected,3,nullptr).ok&&nvsWrites==0);
  assert(!nvs_editor::read("hw_calib","other").ok);
  missingKey=true;assert(!nvs_editor::change(selected,2,nullptr).ok&&nvsWrites==0);missingKey=false;
  secureBoot=true;assert(!nvs_editor::change(selected,2,nullptr).ok&&nvsWrites==0);secureBoot=false;
  partitions[0].readonly=true;assert(!nvs_editor::change(selected,2,nullptr).ok&&nvsWrites==0);partitions[0].readonly=false;
  encryption=true;assert(!nvs_editor::change(selected,2,nullptr).ok&&nvsWrites==0);encryption=false;
  sdAvailable=false;assert(!nvs_editor::change(selected,2,nullptr).ok&&nvsWrites==0);sdAvailable=true;
  auto changed=nvs_editor::change(selected,2,nullptr);assert(changed.ok&&changed.writeAttempted&&nvsWrites==1&&commits==1&&nvsValue==2);
  assert(files.count(changed.backup+"/manifest.txt"));
  assert(!nvs_editor::change(selected,0,nullptr).ok&&nvsWrites==1);
  const auto after=nvs_editor::read("hw_calib","region");
  wrongReadback=true;auto mismatch=nvs_editor::change(after,0,nullptr);assert(!mismatch.ok&&mismatch.writeAttempted&&files.count(mismatch.backup+"/manifest.txt"));wrongReadback=false;
  failWrite=true;auto failure=nvs_editor::change(after,0,nullptr);assert(!failure.ok&&failure.writeAttempted&&files.count(failure.backup+"/manifest.txt"));failWrite=false;
  failCommit=true;auto committed=nvs_editor::change(after,0,nullptr);assert(!committed.ok&&committed.writeAttempted&&files.count(committed.backup+"/manifest.txt"));failCommit=false;
  assert(!erases);
  // Same generic editor and backup policy on all three supported build profiles.
  for(const char* model:{"x4","x4c","x4pro"}){
    mockBoard=model;mockChip=std::strcmp(model,"x4")==0?5:9;
    const auto generic=nvs_editor::read("user_config","net_en");
    assert(generic.ok);
    const auto edit=nvs_editor::change(generic,static_cast<uint8_t>(generic.value^1),nullptr);
    assert(edit.ok&&edit.writeAttempted&&files.count(edit.backup+"/manifest.txt"));
  }
  mockBoard="x4pro";mockChip=9;
  std::fill_n(flash.begin()+0x30000,8192,0);
  assert(restoreInactiveApp(plan,nullptr).ok&&erases==2&&boot==running);
  assert(std::equal(payload.begin(),payload.end(),flash.begin()+0x30000));
  corrupt=true;assert(!restoreInactiveApp(plan,nullptr).ok&&boot==running);
}
"""
with tempfile.TemporaryDirectory(prefix="recovery-restore-") as temp:
    temp=Path(temp)
    for name,value in STUBS.items():
        p=temp/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(value,encoding="utf-8")
    main=temp/"test.cpp";main.write_text(HARNESS,encoding="utf-8")
    binary=temp/"test"
    subprocess.run(["g++","-std=c++17","-Wall","-Wextra","-Wno-deprecated-declarations","-I",str(temp),
        "-DFREEINK_DEVICE_X4PRO=1","-I",str(ROOT/"src"),str(main),str(ROOT/"src/FlashBackup.cpp"),str(ROOT/"src/NvsEditor.cpp"),"-lcrypto","-o",str(binary)],check=True)
    subprocess.run([str(binary)],check=True)
