#!/usr/bin/env python3
"""Read-only same-device NVS recovery preflight, using the ESP ROM loader."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

from inspect_nvs import load_nvs, parse_nvs
from partition_layout import FLASH_SIZE, TABLE_OFFSET, TABLE_SIZE, parse_table, nvs_partition
from verify_backup import verify

def digest(data):
    return hashlib.sha256(data).hexdigest()

def load_source(directory):
    directory=Path(directory)
    with (directory/"manifest.txt").open("rb") as f:
        manifest=f.read(4097)
    info=verify(directory)
    raw,source_hash=load_nvs(directory)
    with (directory/"manifest.txt").open("rb") as f:
        if manifest!=f.read(4097):
            raise ValueError("Manifest changed during verification")
    if len(manifest)>4096 or source_hash!=info["sha256"]:
        raise ValueError("Backup changed during verification")
    metadata=dict(line.split("=",1) for line in manifest.decode("ascii").splitlines())
    if metadata["sha256"]!=source_hash:
        raise ValueError("Manifest does not describe the verified backup")
    if not parse_nvs(raw):
        raise ValueError("Backup NVS has no live entries")
    return metadata,raw

def read_verified(esp,address,size):
    raw=bytes(esp.read_flash(address,size))
    if len(raw)!=size or hashlib.md5(raw).hexdigest()!=esp.flash_md5sum(address,size).lower():
        raise ValueError("ROM flash readback length or MD5 mismatch")
    return raw

def save_current(directory,metadata,part,table,current):
    """Save exact live NVS bytes, including unreadable NVS content, on the host."""
    directory=Path(directory)
    if len(current)!=part.size:
        raise ValueError("Current NVS length mismatch")
    fields=dict(metadata,mode="partition",address=str(part.offset),size=str(part.size),
                partition_type=str(part.type),partition_subtype=str(part.subtype),
                label=part.label,layout_sha256=digest(table),sha256=digest(current))
    manifest="".join(f"{key}={value}\n" for key,value in fields.items()).encode("ascii")
    # Exclusive directory: no previous backup is overwritten. A failed
    # extraction leaves an incomplete directory without a completion marker.
    directory.mkdir(mode=0o700)
    def write_exclusive(path,data):
        flags=os.O_CREAT|os.O_EXCL|os.O_WRONLY|getattr(os,"O_BINARY",0)
        fd=os.open(path,flags,0o600)
        with os.fdopen(fd,"wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
    partial=directory/"data.part"
    write_exclusive(partial,current)
    if partial.read_bytes()!=current:
        raise ValueError("Host backup readback mismatch")
    partial.rename(directory/"data.bin")
    # Publish the manifest only after payload readback has succeeded.
    pending=directory/"manifest.part"
    write_exclusive(pending,manifest)
    if pending.read_bytes()!=manifest:
        raise ValueError("Host manifest readback mismatch")
    pending.rename(directory/"manifest.txt")
    verify(directory)


def preflight(esp,metadata,raw,save_to=None):
    if esp.IS_STUB or esp.secure_download_mode:
        raise ValueError("Unrestricted ROM loader is required")
    sec=esp.get_security_info()
    expected=int(metadata["chip_id"],16)
    if expected not in (5,9) or sec["chip_id"]!=expected or esp.IMAGE_CHIP_ID!=expected:
        raise ValueError("Chip mismatch")
    if sec["flags"]&5 or bin(sec["flash_crypt_cnt"]).count("1")%2:
        raise ValueError("Secure Boot, restricted download or flash encryption enabled")
    mac=bytes(esp.read_mac())
    if len(mac)!=6 or mac in (b"\x00"*6,b"\xff"*6):
        raise ValueError("Invalid device identity")
    if int.from_bytes(mac,"little")!=int(metadata["device_id"],16):
        raise ValueError("Physical device ID mismatch")
    esp.flash_spi_attach(0)
    flash_id=esp.flash_id()
    if (flash_id>>16)&255!=0x18 or flash_id&255 in (0,255) or (flash_id>>8)&255 in (0,255):
        raise ValueError("Expected known 16 MiB JEDEC capacity")
    esp.flash_set_parameters(FLASH_SIZE)
    table=read_verified(esp,TABLE_OFFSET,TABLE_SIZE)
    if digest(table)!=metadata["layout_sha256"]:
        raise ValueError("Live partition table differs from backup")
    part=nvs_partition(parse_table(table))
    current=read_verified(esp,part.offset,part.size)
    try:
        entries=len(parse_nvs(current))
        valid=True
    except ValueError:
        entries=None
        valid=False
    if save_to is not None:
        save_current(save_to,metadata,part,table,current)
    return {"ok":True,"read_only":True,"board_from_backup":metadata["board"],
            "chip_id":metadata["chip_id"],"address":part.offset,"size":part.size,
            "layout_sha256":digest(table),"backup_nvs_sha256":digest(raw),
            "current_nvs_sha256":digest(current),"identical":current==raw,
            "current_nvs_parseable":valid,"current_nvs_entries":entries,
            "current_backup_saved":save_to is not None,
            "note":"No flash write or reboot; board label and backup authenticity not independently proven."}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup",type=Path,help="Verified RescueOS backup directory")
    parser.add_argument("--port",required=True,help="Serial port; manually enter ROM download mode first")
    parser.add_argument("--save-current",type=Path,help="Save live NVS in a new private backup directory on this PC")
    args=parser.parse_args()
    esp=None
    try:
        if args.save_current is not None and (args.save_current.exists() or args.save_current.is_symlink()):
            raise ValueError("Output directory must not already exist")
        metadata,raw=load_source(args.backup)
        import esptool
        if esptool.__version__!="4.8.1":
            raise ValueError("Install the tested API version: esptool==4.8.1")
        esp=esptool.detect_chip(port=args.port,baud=115200,connect_mode="no_reset")
        result=preflight(esp,metadata,raw,args.save_current)
        print(json.dumps(result,indent=2))
    except Exception as error:
        print("NVS preflight failed:",error,file=sys.stderr)
        return 1
    finally:
        if esp is not None:
            esp._port.close()
    return 0
if __name__=="__main__":
    sys.exit(main())
