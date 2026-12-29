#!/usr/bin/env python3
"""Regression coverage for read-only bootloader/partition evidence comparison."""
import hashlib
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from compare_bootloader import image_info, read_evidence, compare
from audit_rescue_archive import scan_archive

def boot(chip=9,body=b"\x01\x02\x03\x04",append=True):
    header=bytearray(24)
    header[0:2]=b"\xe9\x01"
    struct.pack_into("<I",header,4,0x40378000)
    struct.pack_into("<H",header,12,chip)
    header[23]=int(append)
    raw=header+struct.pack("<II",0x40378000,len(body))+body
    checksum=0xef
    for value in body:
        checksum^=value
    raw+=bytes((-len(raw)-1)%16)+bytes([checksum])
    if append:
        raw+=hashlib.sha256(raw).digest()
    return bytes(raw)

def table(flags):
    row=struct.pack("<HBBII16sI",0x50aa,1,2,0x9000,0x5000,b"nvs",flags)
    return (row+b"\xeb\xeb"+b"\xff"*14+hashlib.md5(row).digest()).ljust(4096,b"\xff")

def dump(image,flags):
    out=bytearray(b"\xff"*0x1000000)
    out[:len(image)]=image
    out[0x8000:0x9000]=table(flags)
    return out

class AuditTests(unittest.TestCase):
    def test_valid(self):
        for append in (True,False):
            raw=boot(append=append)
            info=image_info(raw+b"\xff"*30)
            self.assertEqual(info["image_size"],len(raw))
            self.assertEqual(info["sha256_trailer"],append)
            self.assertEqual(info["trailing_non_erased"],0)
        self.assertEqual(image_info(boot()+b"opaque")["trailing_non_erased"],6)
    def test_errors(self):
        raw=boot()
        self.assertIsNotNone(image_info(raw))
        for idx in (0,1,12,23,28,32,len(raw)-1):
            damaged=bytearray(raw)
            damaged[idx]^=0x80
            with self.subTest(offset=idx),self.assertRaises(ValueError):
                image_info(damaged)
        with self.assertRaises(ValueError):
            image_info(raw[:-1])
    def test_compare(self):
        with tempfile.TemporaryDirectory() as d:
            old=Path(d)/"stock.bin"
            new=Path(d)/"modified.bin"
            raw=boot()
            old.write_bytes(dump(raw,2))
            new.write_bytes(dump(boot(body=b"\x01\x02\x03\x05"),0))
            before=read_evidence(old)
            after=read_evidence(new)
            report=compare(before,after)
            self.assertFalse(report["same_image"])
            self.assertTrue(report["same_header"])
            self.assertEqual(len(report["different_segments"]),1)
            change=report["partition_changes"][0]
            self.assertEqual(change["label"],"nvs")
            self.assertTrue(change["stock"]["readonly_flag"])
            self.assertFalse(change["modified"]["readonly_flag"])
            self.assertEqual(old.read_bytes(),dump(raw,2))
            new.write_bytes(raw)
            standalone=read_evidence(new)
            self.assertTrue(compare(before,standalone)["same_image"])
            self.assertIsNone(compare(before,standalone)["partition_changes"])
            new.write_bytes(boot(chip=5))
            with self.assertRaises(ValueError):
                compare(before,read_evidence(new))
            new.write_bytes(dump(raw,0x10))
            self.assertEqual(read_evidence(new)["partitions"][0]["unknown_flags"],0x10)

class ArchiveTests(unittest.TestCase):
    def test_inventory(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"reference.zip"
            with zipfile.ZipFile(p,"w",compression=zipfile.ZIP_DEFLATED) as z:
                z.writestr("src/main.c",'nvs_open("private-value", NVS_READWRITE, &h);\nnvs_commit(h);\n')
                z.writestr("bootloader.bin",boot())
                z.writestr("partitions.bin",table(2)[:0xc00])
                z.writestr("firmware.bin",b"\x00"*0x10000)
            before=p.read_bytes()
            report=scan_archive(p)
            items={item["name"]:item for item in report["evidence"]}
            self.assertEqual(len(report["members"]),4)
            self.assertEqual(items["src/main.c"]["hits"][0]["categories"],["nvs_open","readonly"])
            self.assertEqual(items["src/main.c"]["hits"][1]["categories"],["nvs_write"])
            self.assertNotIn("private-value",str(report))
            self.assertEqual(items["bootloader.bin"]["bootloader"]["chip_id"],9)
            self.assertTrue(items["partitions.bin"]["partitions"][0]["readonly_flag"])
            self.assertEqual(p.read_bytes(),before)
            self.assertEqual(sorted(x.name for x in Path(d).iterdir()),["reference.zip"])
    def test_unsafe_path(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"reference.zip"
            with zipfile.ZipFile(p,"w") as z:
                z.writestr("../outside.c","nvs_commit(h);")
            with self.assertRaises(ValueError):
                scan_archive(p)

if __name__=="__main__":
    unittest.main()
