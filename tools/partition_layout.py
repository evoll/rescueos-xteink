#!/usr/bin/env python3
"""Read-only ESP partition table decoding for the supported 16 MiB devices."""
import hashlib
import struct
from dataclasses import dataclass

FLASH_SIZE = 0x1000000
TABLE_OFFSET = 0x8000
TABLE_SIZE = 4096

@dataclass(frozen=True)
class Partition:
    type: int
    subtype: int
    offset: int
    size: int
    label: str
    flags: int

def parse_table(data, require_md5=True, flash_size=FLASH_SIZE):
    if flash_size not in (0x400000,0x800000,FLASH_SIZE):
        raise ValueError("Unsupported diagnostic flash capacity")
    if len(data) != TABLE_SIZE:
        raise ValueError("Expected one 4096-byte partition table sector")
    parts = []
    terminated = False
    md5_ok = False
    for pos in range(0, len(data), 32):
        row = data[pos:pos+32]
        if row == b"\xff"*32:
            if any(byte != 255 for byte in data[pos:]):
                raise ValueError("Non-erased data after table")
            terminated = True
            break
        if row[:2] == b"\xeb\xeb":
            if row[2:16] != b"\xff"*14 or row[16:] != hashlib.md5(data[:pos]).digest():
                raise ValueError("Partition table MD5 mismatch")
            if any(byte != 255 for byte in data[pos+32:]):
                raise ValueError("Non-erased data after table MD5")
            terminated = md5_ok = True
            break
        magic, kind, subtype, offset, size, raw_label, flags = struct.unpack("<HBBII16sI", row)
        if magic != 0x50AA or offset < 0x9000 or not size or offset%4096 or size%4096 or offset+size>flash_size:
            raise ValueError("Invalid partition record")
        label = raw_label.split(b"\0",1)[0].decode("ascii")
        if not label or any(not (c.isalnum() or c in "_-") for c in label):
            raise ValueError("Unsupported partition label")
        if any(offset < p.offset+p.size and p.offset < offset+size for p in parts):
            raise ValueError("Overlapping partition records")
        parts.append(Partition(kind,subtype,offset,size,label,flags))
    if not terminated or not parts or require_md5 and not md5_ok:
        raise ValueError("Missing partition table termination/MD5")
    if len({p.label for p in parts}) != len(parts):
        raise ValueError("Duplicate partition labels")
    return parts

def nvs_partition(parts, allow_readonly=False):
    matches = [p for p in parts if p.type==1 and p.subtype==2 and p.label=="nvs"]
    if len(matches)!=1:
        raise ValueError("Unique standard NVS partition not found")
    p=matches[0]
    if p.flags and not (allow_readonly and p.flags==2):
        raise ValueError("Flagged NVS partition unsupported")
    if (p.offset,p.size)!=(0x9000,0x5000):
        raise ValueError("Unknown NVS range")
    return p
