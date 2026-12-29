#!/usr/bin/env python3
"""Read-only ZIP inventory to locate bootloader, partition and NVS evidence."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys
import zipfile

from compare_bootloader import image_info, part_info
from partition_layout import parse_table, FLASH_SIZE, TABLE_OFFSET, TABLE_SIZE

MAX_MEMBERS=2048
MAX_TOTAL=128*1024*1024
MAX_TEXT=1024*1024
SOURCE_SUFFIXES={".c",".cc",".cpp",".h",".hpp",".py",".sh",".ps1",".patch",".diff",
                 ".txt",".md",".csv",".ini",".cmake",".json",".conf",".yaml",".yml"}
PATTERNS={
    "nvs_open":r"\bnvs_open(?:_from_partition)?\b",
    "nvs_write":r"\bnvs_(?:set_[a-z0-9_]+|erase_key|erase_all|commit)\b",
    "nvs_init":r"\bnvs_flash_[a-z0-9_]+\b",
    "partition_write":r"\besp_partition_(?:write(?:_raw)?|erase_range)\b",
    "flash_write":r"\b(?:esp_flash_write|esp_flash_erase_region|spi_flash_write|spi_flash_erase_range)\b",
    "readonly":r"\b(?:NVS_READONLY|NVS_READWRITE|PART_FLAG_READONLY|readonly|read_only)\b",
    "bootloader":r"\b(?:bootloader_[a-z0-9_]+|CONFIG_BOOTLOADER_[A-Z0-9_]+)\b",
    "region":r"\bregion(?:_code|_id)?\b",
}
COMPILED={k:re.compile(v,re.IGNORECASE) for k,v in PATTERNS.items()}

def scan_archive(path):
    report={"members":[],"evidence":[],"notes":[]}
    with zipfile.ZipFile(path) as archive:
        members=archive.infolist()
        if len(members)>MAX_MEMBERS or sum(m.file_size for m in members)>MAX_TOTAL:
            raise ValueError("Archive exceeds diagnostic member/size limits")
        seen=set()
        for m in members:
            name=m.filename
            p=PurePosixPath(name.replace("\\","/"))
            if p.is_absolute() or ".." in p.parts or ":" in name or name in seen:
                raise ValueError("Unsafe or duplicate ZIP member name")
            seen.add(name)
            if m.is_dir():
                continue
            report["members"].append({"name":name,"size":m.file_size})
            if m.flag_bits&1:
                report["notes"].append({"name":name,"note":"Encrypted ZIP entry skipped"})
                continue
            suffix=p.suffix.lower()
            if suffix in SOURCE_SUFFIXES or p.name.lower()=="sdkconfig":
                if m.file_size>MAX_TEXT:
                    report["notes"].append({"name":name,"note":"Text entry exceeds scan limit"})
                    continue
                try:
                    data=archive.read(m).decode("utf-8-sig")
                except UnicodeError:
                    report["notes"].append({"name":name,"note":"Not UTF-8; source scan skipped"})
                    continue
                hits=[]
                total_hits=0
                for no,line in enumerate(data.splitlines(),1):
                    matches=[k for k,pattern in COMPILED.items() if pattern.search(line)]
                    if matches:
                        total_hits+=1
                        if len(hits)<100:
                            hits.append({"line":no,"categories":matches})
                if hits:
                    report["evidence"].append({"name":name,"kind":"source_references","hits":hits,"total_matching_lines":total_hits})
            elif suffix==".bin" and (24<=m.file_size<=TABLE_OFFSET or m.file_size==FLASH_SIZE):
                data=archive.read(m)
                checksum=hashlib.sha256(data).hexdigest()
                item={"name":name,"sha256":checksum}
                if len(data)==FLASH_SIZE:
                    try:
                        item["partitions"]=[part_info(p) for p in parse_table(data[TABLE_OFFSET:TABLE_OFFSET+TABLE_SIZE])]
                        item["kind"]="full_flash"
                    except ValueError as error:
                        item["partition_error"]=str(error)
                    try:
                        item["bootloader"]=image_info(data[:TABLE_OFFSET])
                    except ValueError as error:
                        item["bootloader_error"]=str(error)
                elif len(data) in (0xc00,0x1000) and data[:2]==b"\xaa\x50":
                    try:
                        item.update(kind="partition_table",partitions=[
                            part_info(p) for p in parse_table(data.ljust(TABLE_SIZE,b"\xff"))])
                    except ValueError as error:
                        item["partition_error"]=str(error)
                elif data[0]==0xe9:
                    try:
                        item.update(kind="small_esp_image",bootloader=image_info(data))
                    except ValueError as error:
                        item["image_error"]=str(error)
                else:
                    continue
                report["evidence"].append(item)
    report["note"]="No files extracted or modified. Source hits are pointers, not proof of behavior. Small ESP images require manual identification."
    return report

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    args=parser.parse_args()
    try:
        print(json.dumps(scan_archive(args.archive),indent=2,ensure_ascii=True))
    except (OSError,ValueError,RuntimeError,zipfile.BadZipFile) as error:
        print("Archive audit failed:",error,file=sys.stderr)
        return 1
    return 0
if __name__=="__main__":
    sys.exit(main())
