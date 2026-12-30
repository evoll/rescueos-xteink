#!/usr/bin/env python3
"""Read-only comparison of stock and modified C3/S3 bootloader evidence."""
import argparse
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import struct
import sys

from partition_layout import FLASH_SIZE, TABLE_OFFSET, TABLE_SIZE, parse_table

CHIPS={5:"ESP32-C3",9:"ESP32-S3"}
BOOT_LIMIT=TABLE_OFFSET

def sha(data):
    return hashlib.sha256(data).hexdigest()

def image_info(raw,image_limit=BOOT_LIMIT):
    """Validate image framing, XOR and optional SHA-256; do not authenticate."""
    if not 24<=len(raw)<=image_limit or raw[0]!=0xe9:
        raise ValueError("Invalid ESP image size/magic")
    count,hash_flag=raw[1],raw[23]
    chip=struct.unpack_from("<H",raw,12)[0]
    if chip not in CHIPS or not 1<=count<=16 or hash_flag not in (0,1):
        raise ValueError("Unsupported chip, segment count or hash flag")
    pos=24
    checksum=0xef
    segments=[]
    for _ in range(count):
        if len(raw)-pos<8:
            raise ValueError("Truncated segment header")
        addr,length=struct.unpack_from("<II",raw,pos)
        pos+=8
        if length>len(raw)-pos or addr+length>0x100000000:
            raise ValueError("Segment exceeds image bounds")
        segment=raw[pos:pos+length]
        for value in segment:
            checksum^=value
        segments.append({"load_address":addr,"length":length,"file_offset":pos,
                         "sha256":sha(segment)})
        pos+=length
    checksum_end=(pos+16)&~15
    end=checksum_end+32*hash_flag
    if end>len(raw):
        raise ValueError("Truncated checksum/hash")
    if raw[checksum_end-1]!=checksum:
        raise ValueError("Image XOR checksum mismatch")
    if hash_flag and raw[checksum_end:end]!=hashlib.sha256(raw[:checksum_end]).digest():
        raise ValueError("Appended SHA-256 mismatch")
    tail=raw[end:]
    return {"chip":CHIPS[chip],"chip_id":chip,"entry_address":struct.unpack_from("<I",raw,4)[0],
            "header_sha256":sha(raw[:24]),"image_size":end,"image_sha256":sha(raw[:end]),
            "sha256_trailer":bool(hash_flag),"segments":segments,
            "trailing_bytes":len(tail),"trailing_non_erased":sum(b!=255 for b in tail),
            "trailing_sha256":sha(tail) if tail else None,
            "note":"Structural integrity only; any signature or trailing data remains unverified."}

def part_info(p):
    data=asdict(p)
    data.update(encrypted_flag=bool(p.flags&1),readonly_flag=bool(p.flags&2),
                unknown_flags=p.flags&~3)
    return data

def read_evidence(path):
    with Path(path).open("rb") as f:
        raw=f.read(FLASH_SIZE+1)
    if len(raw)==FLASH_SIZE:
        kind="full_flash"
        table=raw[TABLE_OFFSET:TABLE_OFFSET+TABLE_SIZE]
        partitions=[part_info(p) for p in parse_table(table)]
        boot=raw[:BOOT_LIMIT]
    elif 24<=len(raw)<=BOOT_LIMIT:
        kind="standalone_bootloader"
        table=None
        partitions=None
        boot=raw
    else:
        raise ValueError("Expected standalone bootloader <=32 KiB or complete 16 MiB flash dump")
    return {"kind":kind,"source_size":len(raw),"source_sha256":sha(raw),
            "bootloader":image_info(boot),
            "partition_table_sha256":sha(table) if table is not None else None,
            "partitions":partitions}

def compare(left,right):
    a,b=left["bootloader"],right["bootloader"]
    if a["chip_id"]!=b["chip_id"]:
        raise ValueError("Cannot compare bootloaders for different chips")
    # Match segment by index: moved/inserted segments are not asserted equivalent.
    differences=[]
    for i in range(max(len(a["segments"]),len(b["segments"]))):
        old=a["segments"][i] if i<len(a["segments"]) else None
        new=b["segments"][i] if i<len(b["segments"]) else None
        if old!=new:
            differences.append({"index":i,"stock":old,"modified":new})
    partitions=None
    if left["partitions"] is not None and right["partitions"] is not None:
        old={p["label"]:p for p in left["partitions"]}
        new={p["label"]:p for p in right["partitions"]}
        partitions=[{"label":k,"stock":old.get(k),"modified":new.get(k)}
                    for k in sorted(old.keys()|new.keys()) if old.get(k)!=new.get(k)]
    return {"same_image":a["image_sha256"]==b["image_sha256"],
            "same_header":a["header_sha256"]==b["header_sha256"],
            "different_segments":differences,"partition_changes":partitions,
            "note":"Differences do not establish which code implements NVS write permission."}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock",type=Path)
    parser.add_argument("--compare",type=Path,help="Modified bootloader or full flash image")
    args=parser.parse_args()
    try:
        stock=read_evidence(args.stock)
        report={"stock":stock}
        if args.compare:
            modified=read_evidence(args.compare)
            report.update(modified=modified,comparison=compare(stock,modified))
        print(json.dumps(report,indent=2))
    except (OSError,ValueError) as error:
        print("Bootloader audit failed:",error,file=sys.stderr)
        return 1
    return 0
if __name__=="__main__":
    sys.exit(main())
