#!/usr/bin/env python3
"""Read-only verification of RescueOS-Xteink backup directories."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

FLASH_SIZE = 0x1000000
KEYS = {"format", "mode", "board", "chip_id", "flash_size", "address", "size",
        "partition_type", "partition_subtype", "label", "device_id", "layout_sha256", "sha256"}

def verify(directory: Path):
    directory = Path(directory)
    with (directory / "manifest.txt").open("rb") as f:
        blob = f.read(4097)
    if len(blob) > 4096:
        raise ValueError("Manifest too large")
    metadata = {}
    for line in blob.decode("ascii").splitlines():
        key, sep, value = line.partition("=")
        if not sep or key not in KEYS or key in metadata:
            raise ValueError("Invalid or duplicate manifest key")
        metadata[key] = value
    if set(metadata) != KEYS or metadata["format"] != "rescueos-backup-v1":
        raise ValueError("Unsupported/incomplete manifest")
    chip_id = {"x4": "0005", "x4c": "0009", "x4pro": "0009"}.get(metadata["board"])
    if not chip_id or metadata["chip_id"] != chip_id:
        raise ValueError("Invalid board/chip pair")
    for key in ("sha256", "layout_sha256"):
        if not re.fullmatch(r"[a-f0-9]{64}", metadata[key]):
            raise ValueError("Invalid digest")
    if not re.fullmatch(r"[a-f0-9]{12,16}", metadata["device_id"]):
        raise ValueError("Invalid device ID")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,16}", metadata["label"]):
        raise ValueError("Invalid label")
    def integer(key):
        if not re.fullmatch(r"[0-9]{1,10}", metadata[key]):
            raise ValueError("Invalid numeric field: " + key)
        return int(metadata[key])
    size, address, capacity = (integer(k) for k in ("size", "address", "flash_size"))
    ptype, subtype = (integer(k) for k in ("partition_type", "partition_subtype"))
    if capacity != FLASH_SIZE or size <= 0 or address > capacity or size > capacity-address:
        raise ValueError("Backup range out of bounds")
    if ptype > 255 or subtype > 255:
        raise ValueError("Invalid partition type")
    if metadata["mode"] == "full":
        if address or size != capacity or metadata["label"] != "full" or ptype or subtype:
            raise ValueError("Invalid full-flash range")
    elif metadata["mode"] != "partition" or address < 0x9000 or address % 4096 or size % 4096:
        raise ValueError("Invalid partition range")
    digest = hashlib.sha256()
    data_path = directory / "data.bin"
    with data_path.open("rb") as f:
        remaining = size
        while remaining:
            chunk = f.read(min(remaining, 65536))
            if not chunk:
                raise ValueError("Truncated data")
            digest.update(chunk)
            remaining -= len(chunk)
        if f.read(1):
            raise ValueError("Unexpected trailing data")
        if digest.hexdigest() != metadata["sha256"]:
            raise ValueError("SHA-256 mismatch")
        if metadata["mode"] == "full":
            f.seek(0x8000)
            if hashlib.sha256(f.read(4096)).hexdigest() != metadata["layout_sha256"]:
                raise ValueError("Partition table digest mismatch")
    return {"ok": True, "mode": metadata["mode"], "board": metadata["board"],
            "size": size, "address": address, "sha256": metadata["sha256"],
            "layout_verified": metadata["mode"] == "full"}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.directory), indent=2))
    except (OSError, ValueError) as error:
        print("Backup verification failed:", error, file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
