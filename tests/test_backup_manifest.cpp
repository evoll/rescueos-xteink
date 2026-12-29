#include "BackupManifest.h"
#include <cassert>
#include <string>
using namespace flash_backup;
std::string manifest(){
  return "format=rescueos-backup-v1\nmode=partition\nboard=x4pro\nchip_id=0009\nflash_size=16777216\naddress=8323072\nsize=8257536\npartition_type=0\npartition_subtype=17\nlabel=app1\ndevice_id=0123456789ab\nlayout_sha256="+std::string(64,'a')+"\nsha256="+std::string(64,'b')+"\n";
}
std::string change(std::string text,const std::string& field,const std::string& value){
  auto p=text.find(field+"=");assert(p!=std::string::npos);p+=field.size()+1;
  text.replace(p,text.find('\n',p)-p,value);return text;
}
int main(){
  Manifest m;
  assert(parseManifest(manifest(),m));
  assert(m.address==0x7f0000&&m.size==0x7e0000&&m.subtype==17);
  assert(eligibleApp(m,false,false,false));
  assert(!eligibleApp(m,true,false,false));
  assert(!eligibleApp(m,false,true,false));
  assert(!eligibleApp(m,false,false,true));
  assert(sameDevice(m,"x4pro","0009","0123456789ab",std::string(64,'a'),0x1000000));
  assert(!sameDevice(m,"x4c","0009","0123456789ab",std::string(64,'a'),0x1000000));
  assert(!sameDevice(m,"x4pro","0009","0123456789ac",std::string(64,'a'),0x1000000));
  assert(!sameDevice(m,"x4pro","0009","0123456789ab",std::string(64,'b'),0x1000000));
  assert(!parseManifest(manifest()+"size=1\n",m));
  assert(!parseManifest(change(manifest(),"size","42949672960"),m));
  assert(!parseManifest(change(manifest(),"size","0"),m));
  assert(!parseManifest(change(manifest(),"address","16777215"),m));
  assert(!parseManifest(change(manifest(),"size","8257537"),m));
  assert(!parseManifest(change(manifest(),"chip_id","0005"),m));
  assert(!parseManifest(change(manifest(),"label","../app1"),m));
  assert(!parseManifest(change(manifest(),"device_id","0123456789AB"),m));
  assert(!parseManifest(change(manifest(),"sha256","bad"),m));
  assert(!parseManifest(change(manifest(),"mode","full"),m));
  assert(!parseManifest(std::string(4097,'x'),m));
  assert(parseManifest(change(change(manifest(),"partition_type","1"),"partition_subtype","2"),m));
  assert(!eligibleApp(m,false,false,false));
  assert(parseManifest(change(manifest(),"partition_subtype","0"),m));
  assert(!eligibleApp(m,false,false,false));
  assert(backupId("0001")&&backupId("9999"));
  assert(!backupId("0000")&&!backupId("../1")&&!backupId("12345")&&!backupId("1a23"));
}
