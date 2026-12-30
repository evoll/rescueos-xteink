#!/usr/bin/env python3
"""Read-only inventory of plaintext ESP-IDF NVS partitions; no values by default."""
import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import struct
import sys
import zlib

from partition_layout import FLASH_SIZE, TABLE_OFFSET, TABLE_SIZE, parse_table, nvs_partition
from verify_backup import verify

PAGE_SIZE=4096
NVS_SIZE=0x5000
INT_TYPES={0x01:("u8",1,False),0x11:("i8",1,True),0x02:("u16",2,False),
           0x12:("i16",2,True),0x04:("u32",4,False),0x14:("i32",4,True),
           0x08:("u64",8,False),0x18:("i64",8,True)}
STRING, OLD_BLOB, BLOB_DATA, BLOB_INDEX=0x21,0x41,0x42,0x48

def crc(data):
    # ESP-IDF generator and Item::calculateCrc32 use this seed.
    return zlib.crc32(data,0xffffffff)&0xffffffff

@dataclass(frozen=True)
class Record:
    namespace: int
    key: str
    kind: int
    chunk: int
    data: bytes

def parse_nvs(raw):
    if len(raw)!=NVS_SIZE:
        raise ValueError("Expected the stock 20 KiB NVS partition")
    pages=[]
    for base in range(0,len(raw),PAGE_SIZE):
        page=raw[base:base+PAGE_SIZE]
        if page==b"\xff"*PAGE_SIZE:
            continue
        state,seq=struct.unpack_from("<II",page)
        if state not in (0xfffffffe,0xfffffffc) or page[8] not in (0xff,0xfe):
            raise ValueError(f"NVS page {base//PAGE_SIZE}: unsupported/transitional state or version")
        if crc(page[4:28])!=struct.unpack_from("<I",page,28)[0]:
            raise ValueError(f"NVS page {base//PAGE_SIZE}: header CRC mismatch")
        if any(s==seq for s,_ in pages):
            raise ValueError("Duplicate NVS page sequence")
        pages.append((seq,page))
    records=[]
    for seq,page in sorted(pages):
        def state_at(i):
            return (page[32+i//4]>>((i%4)*2))&3
        i=0
        while i<126:
            status=state_at(i)
            if status in (0,3):
                i+=1
                continue
            if status!=2:
                raise ValueError(f"NVS page {seq}, entry {i}: invalid bitmap")
            entry=page[64+32*i:96+32*i]
            ns,kind,span,chunk=entry[:4]
            if not span or span>126-i or any(state_at(j)!=2 for j in range(i,i+span)):
                raise ValueError(f"NVS page {seq}, entry {i}: invalid span")
            if crc(entry[:4]+entry[8:])!=struct.unpack_from("<I",entry,4)[0]:
                raise ValueError(f"NVS page {seq}, entry {i}: entry CRC mismatch (or encrypted data)")
            keyfield=entry[8:24]
            if b"\0" not in keyfield:
                raise ValueError("Unterminated NVS key")
            key=keyfield.split(b"\0",1)[0].decode("ascii")
            if not key or not all(32<=ord(c)<127 for c in key):
                raise ValueError("Unsupported NVS key")
            if kind in INT_TYPES or kind==BLOB_INDEX:
                if span!=1:
                    raise ValueError("Invalid fixed-size entry span")
                value=entry[24:32]
            elif kind in (STRING,OLD_BLOB,BLOB_DATA):
                size=struct.unpack_from("<H",entry,24)[0]
                if span!=1+(size+31)//32:
                    raise ValueError("Invalid variable-size entry span")
                value=page[96+32*i:96+32*i+size]
                if crc(value)!=struct.unpack_from("<I",entry,28)[0]:
                    raise ValueError("NVS value CRC mismatch")
                if kind==STRING and (not value or value[-1]!=0 or b"\0" in value[:-1]):
                    raise ValueError("Invalid NVS string")
            else:
                raise ValueError(f"Unknown NVS item type 0x{kind:02x}")
            records.append(Record(ns,key,kind,chunk,value))
            i+=span
    namespaces={}
    namespace_names=set()
    for r in records:
        if r.namespace==0:
            if r.kind!=0x01 or not 1<=r.data[0]<=254 or r.data[0] in namespaces or r.key in namespace_names:
                raise ValueError("Ambiguous/invalid NVS namespace")
            namespaces[r.data[0]]=r.key
            namespace_names.add(r.key)
    groups={}
    for r in records:
        if r.namespace==0:
            continue
        if r.namespace not in namespaces:
            raise ValueError("Entry refers to unknown NVS namespace")
        groups.setdefault((namespaces[r.namespace],r.key),[]).append(r)
    result={}
    for key,items in groups.items():
        heads=[r for r in items if r.kind!=BLOB_DATA]
        if len(heads)!=1:
            raise ValueError("Ambiguous duplicate or incomplete NVS record")
        h=heads[0]
        if h.kind==BLOB_INDEX:
            size,count,start=struct.unpack_from("<IBB",h.data)
            chunks=[r for r in items if r.kind==BLOB_DATA]
            if start not in (0,0x80) or start+count>255 or len(chunks)!=count:
                raise ValueError("Incomplete/ambiguous blob chunks")
            by_index={r.chunk:r.data for r in chunks}
            if len(by_index)!=count or set(by_index)!=set(range(start,start+count)) or sum(map(len,by_index.values()))!=size:
                raise ValueError("Blob index size or chunk sequence mismatch")
            result[key]=("blob",size,None)
        else:
            if len(items)!=1:
                raise ValueError("Unexpected NVS record chunks")
            if h.kind in INT_TYPES:
                name,size,signed=INT_TYPES[h.kind]
                result[key]=(name,size,int.from_bytes(h.data[:size],"little",signed=signed))
            elif h.kind==STRING:
                result[key]=("string",len(h.data),h.data[:-1])
            elif h.kind==OLD_BLOB:
                result[key]=("blob",len(h.data),None)
    return result

def load_nvs(path):
    path=Path(path)
    if path.is_dir():
        info=verify(path)
        # Verify again against the bytes we actually read, to avoid a changed file.
        data_path=path/"data.bin"
        with data_path.open("rb") as f:
            raw=f.read(FLASH_SIZE+1)
        if len(raw)!=info["size"] or hashlib.sha256(raw).hexdigest()!=info["sha256"]:
            raise ValueError("Backup payload changed")
        if info["mode"]=="partition" and (info["address"],info["size"])!=(0x9000,NVS_SIZE):
            raise ValueError("Not a stock NVS backup")
        if info["mode"]=="partition":
            fields=dict(line.split("=",1) for line in (path/"manifest.txt").read_text(encoding="ascii").splitlines())
            if (fields["partition_type"],fields["partition_subtype"],fields["label"])!=("1","2","nvs"):
                raise ValueError("Backup is not labeled NVS")
    else:
        with path.open("rb") as f:
            raw=f.read(FLASH_SIZE+1)
    source_hash=hashlib.sha256(raw).hexdigest()
    if len(raw)==FLASH_SIZE:
        parts=parse_table(raw[TABLE_OFFSET:TABLE_OFFSET+TABLE_SIZE])
        p=nvs_partition(parts,allow_readonly=True)
        raw=raw[p.offset:p.offset+p.size]
    if len(raw)!=NVS_SIZE:
        raise ValueError("Expected raw NVS or complete 16 MiB flash dump")
    return raw,source_hash

def x4pro_region_report(entries):
    """Interpret only the externally documented X4 Pro stock schema."""
    status={"namespace":"hw_calib","key":"region","expected_type":"u8",
            "model":"X4 Pro (requested schema; not automatic device identification)"}
    item=entries.get(("hw_calib","region"))
    if item is None:
        status["state"]="missing"
    elif item[0]!="u8" or item[1]!=1:
        status.update(state="unexpected_type",observed_type=item[0])
    elif item[2] not in (0,1,2):
        status.update(state="unknown_value",value=item[2])
    else:
        status.update(state={0:"unset",1:"CN",2:"Global"}[item[2]],value=item[2])
    return status

def inspect(path,key=None,x4pro_region=False):
    raw,source_hash=load_nvs(path)
    entries=parse_nvs(raw)
    report={"source_sha256":source_hash,"nvs_sha256":hashlib.sha256(raw).hexdigest(),
            "entries":[{"namespace":ns,"key":name,"type":v[0],"size":v[1]}
                       for (ns,name),v in sorted(entries.items())]}
    if key is not None:
        ns,sep,name=key.partition(":")
        if not sep or (ns,name) not in entries:
            raise ValueError("Exact namespace:key not found")
        kind,_,value=entries[ns,name]
        if kind=="blob":
            raise ValueError("Blob values are not exposed")
        if isinstance(value,bytes):
            value=value.decode("utf-8")
        report["selected"]={"namespace":ns,"key":name,"type":kind,"value":value}
    if x4pro_region:
        report["x4pro_region"]=x4pro_region_report(entries)
    return report

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input",type=Path)
    parser.add_argument("--key",help="Explicit namespace:key to read; may disclose private settings")
    parser.add_argument("--x4pro-region",action="store_true",help="Read only the documented X4 Pro stock region key")
    parser.add_argument("--compare",type=Path,help="Compare key types/lengths and changed scalar values without displaying them")
    args=parser.parse_args()
    try:
        report=inspect(args.input,args.key,args.x4pro_region)
        if args.compare:
            left=parse_nvs(load_nvs(args.input)[0])
            right_raw,right_source=load_nvs(args.compare)
            right=parse_nvs(right_raw)
            report["comparison"]={"source_sha256":right_source,
                "added":[list(k) for k in sorted(right.keys()-left.keys())],
                "removed":[list(k) for k in sorted(left.keys()-right.keys())],
                "changed":[list(k) for k in sorted(left.keys()&right.keys()) if left[k]!=right[k]],
                "note":"Blob content not compared; size/type changes only"}
        print(json.dumps(report,indent=2,ensure_ascii=True))
    except (OSError,ValueError,KeyError) as error:
        print("NVS inspection failed:",error,file=sys.stderr)
        return 1
    return 0
if __name__=="__main__":
    sys.exit(main())
