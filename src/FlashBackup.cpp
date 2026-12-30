#include "FlashBackup.h"
#include "BackupStream.h"
#include "BackupManifest.h"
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
#include <functional>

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
namespace {
std::string backupDirectory(const std::string& id){return std::string(kRoot)+"/"+id;}
bool hashPayload(FsFile& file,uint32_t size,uint8_t* buffer,std::string& digest,Progress progress){
  if(!file||file.fileSize()!=size||!file.seekSet(0))return false;
  Sha hash;
  for(size_t pos=0;pos<size;){
    const size_t n=std::min<size_t>(kChunk,size-pos);
    const int got=file.read(buffer,n);
    if(got<0||static_cast<size_t>(got)!=n||!hash.update(buffer,n))return false;
    pos+=n;
    if(progress)progress(pos,size,true);
    delay(1);
  }
  uint8_t bytes[32];
  if(!hash.finish(bytes))return false;
  digest=hexDigest(bytes);
  return file.seekSet(0);
}
bool liveLayoutDigest(uint8_t* buffer,std::string& digest){
  Sha hash;
  uint8_t bytes[32];
  if(esp_flash_read(nullptr,buffer,0x8000,kChunk)!=ESP_OK||!hash.update(buffer,kChunk)||!hash.finish(bytes))return false;
  digest=hexDigest(bytes);
  return true;
}
bool readManifest(const std::string& dir,Manifest& out,uint8_t* buffer){
  FsFile file=SdMan.open((dir+"/manifest.txt").c_str(),O_RDONLY);
  if(!file||file.fileSize()==0||file.fileSize()>kChunk){file.close();return false;}
  const size_t n=file.fileSize();
  const int got=file.read(buffer,n);
  file.close();
  return got>=0&&static_cast<size_t>(got)==n&&parseManifest(std::string(reinterpret_cast<char*>(buffer),n),out);
}
const esp_partition_t* eligibleTarget(const RestorePlan& plan){
  const auto* running=esp_ota_get_running_partition();
  const auto* boot=esp_ota_get_boot_partition();
  if(!running||!boot||esp_flash_encryption_enabled())return nullptr;
  for(auto it=esp_partition_find(ESP_PARTITION_TYPE_APP,ESP_PARTITION_SUBTYPE_ANY,nullptr);
      it;it=esp_partition_next(it)){
    const auto* p=esp_partition_get(it);
    if(p&&p->address==plan.address&&p->size==plan.size&&safeLabel(p->label)==plan.label&&
       static_cast<unsigned>(p->subtype)==plan.subtype&&plan.subtype>=0x10&&plan.subtype<=0x1f&&
       !p->encrypted&&p->address!=running->address&&p->address!=boot->address){
      esp_partition_iterator_release(it);return p;
    }
  }
  return nullptr;
}
}
std::vector<std::string> listBackups(){
  std::vector<std::string> ids;
  if(!SdMan.begin())return ids;
  FsFile root=SdMan.open(kRoot);
  if(!root||!root.isDirectory()){root.close();return ids;}
  for(FsFile child=root.openNextFile();child;child=root.openNextFile()){
    char name[16]={};
    child.getName(name,sizeof(name));
    const bool isDir=child.isDirectory();
    child.close();
    if(!isDir||!backupId(name))continue;
    const auto dir=backupDirectory(name);
    if(!SdMan.exists((dir+"/manifest.txt").c_str())||!SdMan.exists((dir+"/data.bin").c_str()))continue;
    // Maintain a bounded list of latest 64 backups on constrained devices.
    ids.insert(std::lower_bound(ids.begin(),ids.end(),std::string(name),std::greater<std::string>()),name);
    if(ids.size()>64)ids.pop_back();
  }
  root.close();
  return ids;
}
RestorePlan inspect(const std::string& id,Progress progress){
  RestorePlan plan;
  plan.id=id;
  auto fail=[&](const char* error){plan.error=error;return plan;};
  if(!backupId(id)||!SdMan.begin())return fail("Invalid backup or SD unavailable");
  const auto dir=backupDirectory(id);
  auto buffer=std::unique_ptr<uint8_t[]>(new(std::nothrow) uint8_t[kChunk]);
  if(!buffer)return fail("Not enough memory");
  Manifest m;
  if(!readManifest(dir,m,buffer.get()))return fail("Invalid manifest");
  const auto live=inventory();
  if(!live.valid||live.encrypted)return fail("Invalid or encrypted flash");
  char chip[5],device[17];
  snprintf(chip,sizeof(chip),"%04x",static_cast<unsigned>(firmware_flash::runningPartitionChipId()));
  snprintf(device,sizeof(device),"%012llx",static_cast<unsigned long long>(ESP.getEfuseMac()));
  const std::string board(board_tag::boardName(),board_tag::boardNameLen());
  std::string layout;
  if(!liveLayoutDigest(buffer.get(),layout))return fail("Cannot read partition table");
  if(!sameDevice(m,board,chip,device,layout,live.flashSize))return fail("Device or layout mismatch");
  plan.label=m.label;plan.address=m.address;plan.size=m.size;plan.digest=m.dataDigest;
  plan.layout=m.layoutDigest;plan.subtype=m.subtype;
  if(m.mode=="partition"){
    const auto it=std::find_if(live.entries.begin(),live.entries.end(),[&](const Entry& e){
      return e.address==m.address&&e.size==m.size&&e.type==m.type&&e.subtype==m.subtype&&e.label==m.label;
    });
    if(it==live.entries.end()||it->encrypted)return fail("Partition mismatch/encrypted");
    plan.eligible=eligibleApp(m,it->running,it->boot,it->encrypted)&&eligibleTarget(plan)!=nullptr;
  }
  const auto payload=dir+"/data.bin";
  FsFile file=SdMan.open(payload.c_str(),O_RDONLY);
  std::string digest;
  if(!hashPayload(file,m.size,buffer.get(),digest,progress)||digest!=m.dataDigest){
    file.close();return fail("Backup payload SHA-256 failed");
  }
  if(m.mode=="full"){
    Sha table;
    uint8_t tableDigest[32];
    if(!file.seekSet(0x8000)||file.read(buffer.get(),kChunk)!=static_cast<int>(kChunk)||
       !table.update(buffer.get(),kChunk)||!table.finish(tableDigest)||hexDigest(tableDigest)!=m.layoutDigest){
      file.close();return fail("Backup table digest mismatch");
    }
  }
  file.close();
  if(plan.eligible && firmware_flash::validateImageFilePrefix(payload.c_str(),m.size)!=firmware_flash::Result::OK){
    plan.eligible=false;
    plan.error="App prefix invalid; offline only";
  }
  plan.ok=true;
  return plan;
}
bool verifyCurrentNvs(const std::string& directory,std::string& error){
  auto fail=[&](const char* reason){error=reason;return false;};
  constexpr uint32_t address=0x9000,size=0x5000;
  const auto pos=directory.rfind('/');
  if(pos==std::string::npos)return fail("Invalid backup directory");
  const auto id=directory.substr(pos+1);
  if(!backupId(id)||backupDirectory(id)!=directory)return fail("Invalid backup directory");
  const auto plan=inspect(id,nullptr);
  if(!plan.ok||plan.label!="nvs"||plan.address!=address||plan.size!=size||plan.subtype!=2)
    return fail("NVS backup did not verify");
  const auto* part=esp_partition_find_first(ESP_PARTITION_TYPE_DATA,ESP_PARTITION_SUBTYPE_DATA_NVS,"nvs");
  if(!part||part->address!=address||part->size!=size||part->encrypted||esp_flash_encryption_enabled())
    return fail("Live NVS changed or encrypted");
  auto buffer=std::unique_ptr<uint8_t[]>(new(std::nothrow) uint8_t[kChunk]);
  if(!buffer)return fail("Not enough memory");
  std::string layout;
  if(!liveLayoutDigest(buffer.get(),layout)||layout!=plan.layout)
    return fail("Live partition table changed");
  Sha hash;
  uint8_t digest[32];
  for(size_t offset=0;offset<size;offset+=kChunk){
    const size_t count=std::min<size_t>(kChunk,size-offset);
    if(esp_flash_read(nullptr,buffer.get(),address+offset,count)!=ESP_OK||
       !hash.update(buffer.get(),count))return fail("Cannot hash current NVS");
    delay(1);
  }
  if(!hash.finish(digest)||hexDigest(digest)!=plan.digest)
    return fail("NVS changed since backup");
  if(!liveLayoutDigest(buffer.get(),layout)||layout!=plan.layout)
    return fail("Live partition table changed during verification");
  error.clear();
  return true;
}
Report restoreInactiveApp(const RestorePlan& confirmed,Progress progress){
  Report report;
  auto fail=[&](const char* error){report.error=error;return report;};
  if(!confirmed.ok||!confirmed.eligible||!backupId(confirmed.id))return fail("Restore not confirmed");
  const auto plan=inspect(confirmed.id,nullptr);
  if(!plan.ok||!plan.eligible||plan.address!=confirmed.address||plan.size!=confirmed.size||
     plan.digest!=confirmed.digest||plan.label!=confirmed.label||plan.layout!=confirmed.layout||plan.subtype!=confirmed.subtype)return fail("Backup or target changed");
  report.directory=backupDirectory(plan.id);
  auto buffer=std::unique_ptr<uint8_t[]>(new(std::nothrow) uint8_t[kChunk]);
  if(!buffer)return fail("Not enough memory");
  FsFile file=SdMan.open((report.directory+"/data.bin").c_str(),O_RDONLY);
  std::string digest;
  if(!hashPayload(file,plan.size,buffer.get(),digest,nullptr)||digest!=plan.digest){
    file.close();return fail("Backup changed before restore");
  }
  // Resolve the target again immediately before erase; no boot selection writes.
  std::string layout;
  if(!liveLayoutDigest(buffer.get(),layout)||layout!=plan.layout){file.close();return fail("Partition table changed before restore");}
  const auto* dest=eligibleTarget(plan);
  if(!dest){file.close();return fail("Target is no longer inactive");}
  size_t writePos=0,readPos=0;
  Sha sourceHash,flashHash;
  uint8_t writtenDigest[32];
  const auto result=copyVerified(plan.size,buffer.get(),kChunk,
    [&](size_t,uint8_t* data,size_t n){const int got=file.read(data,n);return got>=0&&static_cast<size_t>(got)==n;},
    [&](const uint8_t* data,size_t n){
      if(n!=kChunk||writePos%kChunk||esp_partition_erase_range(dest,writePos,n)!=ESP_OK||
         esp_partition_write(dest,writePos,data,n)!=ESP_OK)return false;
      writePos+=n;return true;
    },
    [&](){file.close();return writePos==plan.size;},
    [&](uint8_t* data,size_t n){
      if(esp_partition_read(dest,readPos,data,n)!=ESP_OK)return false;
      readPos+=n;return true;
    },
    sourceHash,flashHash,writtenDigest,[&](size_t done,size_t total,bool verify){if(progress)progress(done,total,verify);delay(1);});
  file.close();
  if(result!=StreamResult::OK||hexDigest(writtenDigest)!=plan.digest)return fail("Restore/readback failed; boot unchanged");
  buffer.reset();
  if(firmware_flash::validatePartitionImage(dest)!=firmware_flash::Result::OK)
    return fail("Restored image invalid; boot unchanged");
  report.ok=true;
  return report;
}

}
