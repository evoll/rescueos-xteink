#pragma once
#include <cstdint>
#include <string>
#include <map>
#include "BackupStream.h"

namespace flash_backup {
struct Manifest {
  std::string mode, board, chip, device, label, layoutDigest, dataDigest;
  uint32_t flashSize=0, address=0, size=0, type=0, subtype=0;
};
inline bool lowerHex(const std::string& value,size_t min,size_t max) {
  if(value.size()<min||value.size()>max)return false;
  for(char c:value)if(!((c>='0'&&c<='9')||(c>='a'&&c<='f')))return false;
  return true;
}
inline bool decimal(const std::string& text,uint32_t& result) {
  if(text.empty()||text.size()>10)return false;
  uint64_t value=0;
  for(char c:text){if(c<'0'||c>'9')return false;value=value*10+(c-'0');if(value>UINT32_MAX)return false;}
  result=static_cast<uint32_t>(value);
  return true;
}
inline bool safeName(const std::string& name){
  if(name.empty()||name.size()>16)return false;
  for(char c:name)if(!((c>='a'&&c<='z')||(c>='A'&&c<='Z')||(c>='0'&&c<='9')||c=='_'||c=='-'))return false;
  return true;
}
inline bool backupId(const std::string& id){
  if(id.size()!=4||id=="0000")return false;
  for(char c:id)if(c<'0'||c>'9')return false;
  return true;
}
inline bool parseManifest(const std::string& text,Manifest& out) {
  if(text.empty()||text.size()>4096)return false;
  std::map<std::string,std::string> fields;
  size_t start=0;
  while(start<text.size()){
    const size_t end=text.find('\n',start);
    const auto line=text.substr(start,end==std::string::npos?std::string::npos:end-start);
    const auto eq=line.find('=');
    if(eq==std::string::npos||eq==0||eq>24||line.size()-eq-1>64||fields.size()>=13||
       !fields.emplace(line.substr(0,eq),line.substr(eq+1)).second)return false;
    if(end==std::string::npos)break;
    start=end+1;
  }
  static const char* keys[]={"format","mode","board","chip_id","flash_size","address","size","partition_type",
    "partition_subtype","label","device_id","layout_sha256","sha256"};
  if(fields.size()!=sizeof(keys)/sizeof(keys[0]))return false;
  for(const char* key:keys)if(fields.find(key)==fields.end())return false;
  if(fields["format"]!="rescueos-backup-v1")return false;
  Manifest m;
  m.mode=fields["mode"];m.board=fields["board"];m.chip=fields["chip_id"];m.device=fields["device_id"];
  m.label=fields["label"];m.layoutDigest=fields["layout_sha256"];m.dataDigest=fields["sha256"];
  if(!((m.board=="x4"&&m.chip=="0005")||((m.board=="x4c"||m.board=="x4pro")&&m.chip=="0009")))return false;
  if(!lowerHex(m.device,12,16)||!lowerHex(m.layoutDigest,64,64)||!lowerHex(m.dataDigest,64,64)||!safeName(m.label))return false;
  if(!decimal(fields["flash_size"],m.flashSize)||!decimal(fields["address"],m.address)||!decimal(fields["size"],m.size)||
     !decimal(fields["partition_type"],m.type)||!decimal(fields["partition_subtype"],m.subtype))return false;
  if(m.flashSize!=0x1000000||!validRange(m.flashSize,m.address,m.size)||m.type>255||m.subtype>255)return false;
  if(m.mode=="full"){
    if(m.address||m.size!=m.flashSize||m.label!="full"||m.type||m.subtype)return false;
  } else if(m.mode!="partition"||m.address<0x9000||m.address%4096||m.size%4096)return false;
  out=m;return true;
}
inline bool sameDevice(const Manifest& m,const std::string& board,const std::string& chip,
                       const std::string& device,const std::string& layout,uint32_t capacity){
  return m.board==board&&m.chip==chip&&m.device==device&&m.layoutDigest==layout&&m.flashSize==capacity;
}
// Only an inactive, non-boot-selected OTA app may be restored in the running
// recovery application. NVS, otadata, filesystems and full dumps require offline recovery.
inline bool eligibleApp(const Manifest& m,bool running,bool boot,bool encrypted) {
  return m.mode=="partition"&&m.type==0&&m.subtype>=0x10&&m.subtype<=0x1f&&!running&&!boot&&!encrypted;
}
}
