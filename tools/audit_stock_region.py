#!/usr/bin/env python3
"""Read-only evidence audit of Xteink stock app images and raw flash dumps."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys

from compare_bootloader import image_info, part_info
from inspect_nvs import parse_nvs
from partition_layout import parse_table, FLASH_SIZE, TABLE_OFFSET, TABLE_SIZE

DUMP_SIZES=(0x400000,0x800000,FLASH_SIZE)
APP_DESC_MAGIC=0xabcd5432
MARKERS=("hw_calib","region","region_code","regionCode","region_id","regionId",
         "user_config","language","fbLangDone","xteink_sys")

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def app_descriptor(raw,info):
    first=info["segments"][0]
    offset=first["file_offset"]
    if first["length"]<144 or struct.unpack_from("<I",raw,offset)[0]!=APP_DESC_MAGIC:
        return None
    def field(start,length):
        value=raw[offset+start:offset+start+length].split(b"\0",1)[0]
        if all(32<=c<127 for c in value):
            return value.decode("ascii")
        return None
    return {"version":field(16,32),"project":field(48,32),
            "build_time":field(80,16),"build_date":field(96,16),"idf_version":field(112,32)}

def app_evidence(raw,base=0):
    info=image_info(raw,image_limit=FLASH_SIZE)
    desc=app_descriptor(raw,info)
    if desc is None:
        raise ValueError("ESP image does not have a recognized app descriptor")
    findings=[]
    for segment in info["segments"]:
        start=segment["file_offset"]
        data=raw[start:start+segment["length"]]
        for marker in MARKERS:
            needle=re.compile(rb"(?<![A-Za-z0-9_])"+re.escape(marker.encode("ascii"))+rb"\x00")
            count=0
            offsets=[]
            for match in needle.finditer(data):
                count+=1
                if len(offsets)<16:
                    offsets.append({"file_offset":base+start+match.start(),
                                    "load_address":segment["load_address"]+match.start()})
            if count:
                findings.append({"marker":marker,"count":count,"locations":offsets})
    return {"chip":info["chip"],"image_sha256":info["image_sha256"],
            "image_size":info["image_size"],"descriptor":desc,"string_markers":findings,
            "note":"Marker strings do not establish namespace/key association, type, value or executable behavior."}

def nvs_evidence(raw,part):
    result={"partition":part_info(part)}
    if part.flags&~2:
        result["error"]="Encrypted/unknown flags; plaintext NVS parsing refused"
        return result
    try:
        entries=parse_nvs(raw[part.offset:part.offset+part.size])
    except ValueError as error:
        result["error"]=str(error)
        return result
    candidates=[]
    for (space,key),(kind,size,value) in sorted(entries.items()):
        if "region" not in key.lower():
            continue
        item={"namespace":space,"key":key,"type":kind,"size":size}
        if isinstance(value,int):
            item["value"]=value
        candidates.append(item)
    result["region_candidates"]=candidates
    result["entries_total"]=len(entries)
    result["note"]="Only actual parsed region-named keys are listed. Their presence does not establish historical firmware behavior."
    return result

def audit(path):
    path=Path(path)
    with path.open("rb") as f:
        raw=f.read(FLASH_SIZE+1)
    if not raw or len(raw)>FLASH_SIZE:
        raise ValueError("Unsupported input size")
    report={"file":path.name,"size":len(raw),"sha256":sha(raw)}
    if len(raw) in DUMP_SIZES and raw[TABLE_OFFSET:TABLE_OFFSET+2]==b"\xaa\x50":
        table=raw[TABLE_OFFSET:TABLE_OFFSET+TABLE_SIZE]
        md5_verified=True
        try:
            parts=parse_table(table,flash_size=len(raw))
        except ValueError as error:
            if "Missing partition table termination/MD5" not in str(error):
                raise
            parts=parse_table(table,require_md5=False,flash_size=len(raw))
            md5_verified=False
        report.update(kind="full_flash",table_md5_verified=md5_verified,
                      partition_table_sha256=sha(table),partitions=[part_info(p) for p in parts],
                      nvs=[],apps=[])
        for p in parts:
            if p.type==1 and p.subtype==2:
                report["nvs"].append(nvs_evidence(raw,p))
            elif p.type==0:
                item={"partition":part_info(p)}
                image=raw[p.offset:p.offset+p.size]
                if image==b"\xff"*len(image):
                    item["state"]="erased"
                else:
                    try:
                        item["app"]=app_evidence(image,p.offset)
                    except ValueError as error:
                        item["error"]=str(error)
                report["apps"].append(item)
        return report
    report.update(kind="standalone_app",app=app_evidence(raw))
    return report

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("images",type=Path,nargs="+")
    args=parser.parse_args()
    reports=[]
    failures=False
    for path in args.images:
        try:
            reports.append(audit(path))
        except (OSError,ValueError) as error:
            reports.append({"file":path.name,"error":str(error)})
            failures=True
    print(json.dumps({"reports":reports},indent=2,ensure_ascii=True))
    return int(failures)
if __name__=="__main__":
    sys.exit(main())
