#!/usr/bin/env python3
"""Regression tests for the offline stock region evidence audit."""
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest

from test_compare_bootloader import boot
from test_inspect_nvs import entry, page, nvs
from audit_stock_region import audit

def application(chip=5):
    desc=bytearray(256)
    struct.pack_into("<I",desc,0,0xabcd5432)
    desc[16:21]=b"5.1.6"
    desc[48:52]=b"XTOS"
    return boot(chip=chip,body=bytes(desc)+b"\x00hw_calib\x00region\x00subregion\x00user_config\x00")

def table(capacity=0x800000,flags=0,md5=True):
    rows=b"".join([
        struct.pack("<HBBII16sI",0x50aa,1,2,0x9000,0x5000,b"nvs",flags),
        struct.pack("<HBBII16sI",0x50aa,0,0x10,0x10000,capacity-0x10000,b"app0",0)])
    if md5:
        rows+=b"\xeb\xeb"+b"\xff"*14+hashlib.md5(rows).digest()
    return rows.ljust(4096,b"\xff")

class StockAudit(unittest.TestCase):
    def test_app_only(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"old-xtos.bin"
            p.write_bytes(application())
            report=audit(p)
            self.assertEqual(report["kind"],"standalone_app")
            self.assertEqual(report["app"]["chip"],"ESP32-C3")
            self.assertEqual(report["app"]["descriptor"]["version"],"5.1.6")
            markers={m["marker"]:m["count"] for m in report["app"]["string_markers"]}
            self.assertEqual(markers["region"],1)
            self.assertEqual(markers["hw_calib"],1)
            self.assertNotIn("nvs",report)
            self.assertEqual(p.read_bytes(),application())
    def test_dump_variants(self):
        for size,md5 in ((0x400000,False),(0x800000,True),(0x1000000,True)):
            with self.subTest(size=size),tempfile.TemporaryDirectory() as d:
                p=Path(d)/"dump.bin"
                raw=bytearray(b"\xff"*size)
                raw[0x8000:0x9000]=table(size,flags=2,md5=md5)
                raw[0x9000:0xe000]=nvs(page([entry(0,1,"hw_calib",b"\x01"),entry(1,1,"region",b"\x02"),
                    entry(1,1,"private",b"\x63")]))
                app=application(9)
                raw[0x10000:0x10000+len(app)]=app
                p.write_bytes(raw)
                report=audit(p)
                self.assertEqual(report["kind"],"full_flash")
                self.assertEqual(report["table_md5_verified"],md5)
                candidates=report["nvs"][0]["region_candidates"]
                self.assertEqual(candidates,[{"namespace":"hw_calib","key":"region","type":"u8","size":1,"value":2}])
                self.assertTrue(report["nvs"][0]["partition"]["readonly_flag"])
                self.assertEqual(report["apps"][0]["app"]["chip"],"ESP32-S3")
                self.assertNotIn("private",str(report))
                raw[0x8000+70]^=1
                if md5:
                    p.write_bytes(raw)
                    with self.assertRaises(ValueError):
                        audit(p)
    def test_invalid_app(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"bad.bin"
            p.write_bytes(boot())
            with self.assertRaises(ValueError):
                audit(p)
            raw=bytearray(application())
            raw[-1]^=1
            p.write_bytes(raw)
            with self.assertRaises(ValueError):
                audit(p)

if __name__=="__main__":
    unittest.main()
