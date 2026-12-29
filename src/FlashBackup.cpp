#include "FlashBackup.h"
#include "BackupStream.h"
#include "FirmwareBoardTag.h"
#include "FirmwareFlasher.h"
#include <Arduino.h>
#include <SDCardManager.h>
#include <esp_flash.h>
#include <esp_flash_encrypt.h>
#include <esp_partition.h>
#include <esp_ota_ops.h>
#include <mbedtls/sha256.h>
#include <algorithm>
#include <memory>
#include <cstdio>

namespace flash_backup {
namespace {
constexpr uint32_t kFlashSize = 0x1000000;
constexpr size_t kChunk = 4096;
constexpr char kRoot[] = "/rescue-backups";
struct Sha {
  mbedtls_sha256_context ctx;
  bool ready;
  Sha() { mbedtls_sha256_init(&ctx); ready=mbedtls_sha256_starts(&ctx,0)==0; }
  ~Sha() { mbedtls_sha256_free(&ctx); }
  bool update(const uint8_t* data,size_t n) { return ready && mbedtls_sha256_update(&ctx,data,n)==0; }
  bool finish(uint8_t* out) { return ready && mbedtls_sha256_finish(&ctx,out)==0; }
};
std::string safeLabel(const char* label) {
  std::string result;
  for (size_t i=0;i<16 && label[i];++i) {
    const char c=label[i];
    result += (c>='a'&&c<='z')||(c>='A'&&c<='Z')||(c>='0'&&c<='9')||c=='_'||c=='-' ? c : '_';
  }
  return result;
}
const char* streamError(StreamResult r) {
  switch(r) {
    case StreamResult::SOURCE: return "Flash read failed";
    case StreamResult::WRITE: return "SD write failed";
    case StreamResult::SEAL: return "SD sync/reopen failed";
    case StreamResult::READBACK: return "SD readback failed";
    case StreamResult::HASH: return "SHA-256 failed";
    case StreamResult::MISMATCH: return "SHA-256 mismatch";
    default: return "Invalid transfer";
  }
}
std::string hexDigest(const uint8_t* digest) {
  std::string out;
  char hex[3];
  for(size_t i=0;i<32;++i) {
    snprintf(hex,sizeof(hex),"%02x",static_cast<unsigned>(digest[i]));
    out += hex;
  }
  return out;
}
}
Inventory inventory() {
  Inventory result;
  result.encrypted=esp_flash_encryption_enabled();
  if (esp_flash_get_size(nullptr,&result.flashSize)!=ESP_OK) return result;
  const auto* running=esp_ota_get_running_partition();
  const auto* boot=esp_ota_get_boot_partition();
  for(auto it=esp_partition_find(ESP_PARTITION_TYPE_ANY,ESP_PARTITION_SUBTYPE_ANY,nullptr);
      it;it=esp_partition_next(it)) {
    const auto* p=esp_partition_get(it);
    if(!p) { esp_partition_iterator_release(it); return result; }
    result.entries.push_back({safeLabel(p->label),p->address,p->size,
      static_cast<uint8_t>(p->type),static_cast<uint8_t>(p->subtype),p->encrypted,
      running && running->address==p->address,boot && boot->address==p->address});
  }
  std::sort(result.entries.begin(),result.entries.end(),[](const Entry& a,const Entry& b){return a.address<b.address;});
  uint32_t end=0;
  if(result.entries.empty()) return result;
  for(const auto& p:result.entries) {
    if(!validRange(result.flashSize,p.address,p.size)||p.address<end) return result;
    end=p.address+p.size;
  }
  result.valid=true;
  return result;
}
Report save(const Entry* selected,Progress progress) {
  Report report;
  auto fail=[&](const char* error){report.error=error;return report;};
  const auto live=inventory();
  if(!live.valid || live.flashSize!=kFlashSize) return fail("Unsupported flash layout");
  if(live.encrypted) return fail("Encrypted flash: backup blocked");
  if(firmware_flash::runningPartitionChipId()==0xffff) return fail("Unknown chip ID");
  Entry range;
  range.label="full";
  range.size=live.flashSize;
  if(selected) {
    const auto it=std::find_if(live.entries.begin(),live.entries.end(),[&](const Entry& e){
      return e.address==selected->address&&e.size==selected->size&&e.type==selected->type&&e.subtype==selected->subtype;
    });
    if(it==live.entries.end()||it->encrypted) return fail("Partition changed/encrypted");
    range=*it;
  } else {
    for(const auto& e:live.entries) if(e.encrypted) return fail("Encrypted partition: backup blocked");
  }
  if(!SdMan.begin()||!SdMan.ensureDirectoryExists(kRoot)) return fail("SD unavailable");
  for(unsigned i=1;i<=9999;++i) {
    char dir[48];
    snprintf(dir,sizeof(dir),"%s/%04u",kRoot,i);
    if(SdMan.exists(dir)) continue;
    if(!SdMan.mkdir(dir,false)) return fail("Cannot create backup folder");
    report.directory=dir;
    break;
  }
  if(report.directory.empty()) return fail("No free backup folder");
  const auto partial=report.directory+"/data.partial";
  const auto final=report.directory+"/data.bin";
  const auto metaPartial=report.directory+"/manifest.partial";
  const auto meta=report.directory+"/manifest.txt";
  auto buffer=std::unique_ptr<uint8_t[]>(new(std::nothrow) uint8_t[kChunk]);
  if(!buffer) return fail("Not enough memory");
  // Bind the backup to the partition table and this physical device. These
  // supported stock profiles store their table at 0x8000.
  uint8_t layoutDigest[32],layoutAfter[32];
  auto hashLayout=[&](uint8_t* out){
    Sha hash;
    return esp_flash_read(nullptr,buffer.get(),0x8000,kChunk)==ESP_OK &&
           hash.update(buffer.get(),kChunk) && hash.finish(out);
  };
  if(!hashLayout(layoutDigest)) return fail("Partition table read failed");
  FsFile file=SdMan.open(partial.c_str(),O_WRONLY|O_CREAT|O_EXCL);
  if(!file) return fail("Cannot create backup");
  Sha sourceHash,sdHash;
  uint8_t digest[32];
  auto result=copyVerified(range.size,buffer.get(),kChunk,
    [&](size_t pos,uint8_t* data,size_t n){return esp_flash_read(nullptr,data,range.address+pos,n)==ESP_OK;},
    [&](const uint8_t* data,size_t n){return file.write(data,n)==n;},
    [&](){
      const bool synced=file.sync();
      file.close();
      if(!synced) return false;
      file=SdMan.open(partial.c_str(),O_RDONLY);
      return file && file.fileSize()==range.size;
    },
    [&](uint8_t* data,size_t n){const int got=file.read(data,n);return got>=0&&static_cast<size_t>(got)==n;},
    sourceHash,sdHash,digest,[&](size_t done,size_t total,bool verify){if(progress)progress(done,total,verify);delay(1);});
  file.close();
  if(result!=StreamResult::OK) return fail(streamError(result));
  if(!hashLayout(layoutAfter)||std::memcmp(layoutDigest,layoutAfter,32)!=0)
    return fail("Partition table changed");
  char fields[384];
  const int fieldLength=snprintf(fields,sizeof(fields),
    "format=rescueos-backup-v1\nmode=%s\nboard=%.*s\nchip_id=%04x\nflash_size=%lu\naddress=%lu\nsize=%lu\npartition_type=%u\npartition_subtype=%u\nlabel=%s\ndevice_id=%012llx\n",
    selected?"partition":"full",static_cast<int>(board_tag::boardNameLen()),board_tag::boardName(),
    static_cast<unsigned>(firmware_flash::runningPartitionChipId()),static_cast<unsigned long>(live.flashSize),
    static_cast<unsigned long>(range.address),static_cast<unsigned long>(range.size),
    static_cast<unsigned>(range.type),static_cast<unsigned>(range.subtype),range.label.c_str(),
    static_cast<unsigned long long>(ESP.getEfuseMac()));
  if(fieldLength<0||static_cast<size_t>(fieldLength)>=sizeof(fields)) return fail("Manifest too long");
  const std::string metadata=std::string(fields)+"layout_sha256="+hexDigest(layoutDigest)+"\nsha256="+hexDigest(digest)+"\n";
  FsFile manifest=SdMan.open(metaPartial.c_str(),O_WRONLY|O_CREAT|O_EXCL);
  if(!manifest) return fail("Cannot create manifest");
  const bool written=manifest.write(metadata.data(),metadata.size())==metadata.size()&&manifest.sync();
  manifest.close();
  if(!written) return fail("Manifest write failed");
  manifest=SdMan.open(metaPartial.c_str(),O_RDONLY);
  if(!manifest||manifest.fileSize()!=metadata.size()||metadata.size()>kChunk) {
    manifest.close();return fail("Manifest readback failed");
  }
  const int got=manifest.read(buffer.get(),metadata.size());
  manifest.close();
  if(got<0||static_cast<size_t>(got)!=metadata.size()||std::memcmp(buffer.get(),metadata.data(),metadata.size())!=0)
    return fail("Manifest readback mismatch");
  // A verified manifest is the final completion marker; interrupted folders
  // have no manifest.txt and must never be treated as restorable.
  if(!SdMan.rename(partial.c_str(),final.c_str())||!SdMan.rename(metaPartial.c_str(),meta.c_str()))
    return fail("Backup finalization failed");
  report.ok=true;
  return report;
}
}
