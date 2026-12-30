#!/usr/bin/env python3
"""Offline NVS and partition-table regression checks."""
import hashlib
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from inspect_nvs import parse_nvs, inspect, x4pro_region_report
from partition_layout import parse_table, nvs_partition
from nvs_preflight import preflight, load_source
from verify_backup import verify

def checksum(data):
    return zlib.crc32(data,0xffffffff)&0xffffffff

def entry(ns,kind,key,value,span=1,chunk=255):
    row=bytearray(b"\xff"*32)
    row[:4]=bytes((ns,kind,span,chunk))
    row[8:24]=key.encode().ljust(16,b"\0")
    row[24:24+len(value)]=value
    struct.pack_into("<I",row,4,checksum(row[:4]+row[8:]))
    return bytes(row)

def variable(ns,kind,key,value,chunk=255):
    count=(len(value)+31)//32
    return [entry(ns,kind,key,struct.pack("<H2xI",len(value),checksum(value)),1+count,chunk)]+[
        value[i:i+32].ljust(32,b"\xff") for i in range(0,len(value),32)]

def page(rows,seq=0):
    p=bytearray(b"\xff"*4096)
    struct.pack_into("<II",p,0,0xfffffffe,seq)
    p[8]=0xfe
    struct.pack_into("<I",p,28,checksum(p[4:28]))
    for i,row in enumerate(rows):
        p[32+i//4]&=~(1<<((i%4)*2))
        p[64+32*i:96+32*i]=row
    return bytes(p)

def nvs(*pages):
    return b"".join(pages).ljust(0x5000,b"\xff")

def partition_table(offset=0x9000,flags=0):
    p=struct.pack("<HBBII16sI",0x50aa,1,2,offset,0x5000,b"nvs",flags)
    return (p+b"\xeb\xeb"+b"\xff"*14+hashlib.md5(p).digest()).ljust(4096,b"\xff")

class Check(unittest.TestCase):
    def setUp(self):
        self.rows=[entry(0,1,"settings",b"\x01"),entry(1,1,"mode",b"\x03")]
        self.rows+=variable(1,0x21,"name",b"example\0")
        self.rows+=variable(1,0x42,"blob",b"0123456789"*4,0)
        self.rows+=[entry(1,0x48,"blob",struct.pack("<IBB",40,1,0))]
        self.raw=nvs(page(self.rows))

    def test_inventory(self):
        records=parse_nvs(self.raw)
        self.assertEqual(records[("settings","mode")],("u8",1,3))
        self.assertEqual(records[("settings","name")],("string",8,b"example"))
        self.assertEqual(records[("settings","blob")],("blob",40,None))
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"nvs.bin"
            p.write_bytes(self.raw)
            self.assertNotIn("example",str(inspect(p)))
            self.assertEqual(inspect(p,"settings:name")["selected"]["value"],"example")
            with self.assertRaises(ValueError):
                inspect(p,"settings:blob")

    def test_corruption(self):
        for i in (4,64+4,64+32*3,32):
            damaged=bytearray(self.raw)
            damaged[i]^=1
            with self.subTest(offset=i),self.assertRaises(ValueError):
                parse_nvs(damaged)
        with self.assertRaises(ValueError):
            parse_nvs(self.raw[:-1])

    def test_ambiguity(self):
        for rows in (self.rows+[self.rows[1]], self.rows[1:], self.rows[:-1]):
            with self.assertRaises(ValueError):
                parse_nvs(nvs(page(rows)))
        with self.assertRaises(ValueError):
            parse_nvs(nvs(page(self.rows),page([],0)))

    def test_x4pro_region_schema(self):
        for value,state in ((0,"unset"),(1,"CN"),(2,"Global"),(255,"unknown_value")):
            raw=nvs(page([entry(0,1,"hw_calib",b"\x01"),entry(1,1,"region",bytes([value]))]))
            report=x4pro_region_report(parse_nvs(raw))
            self.assertEqual(report["state"],state)
            self.assertEqual(report["value"],value)
        self.assertEqual(x4pro_region_report({})["state"],"missing")
        self.assertEqual(x4pro_region_report({("hw_calib","region"):("u32",4,2)})["state"],"unexpected_type")

    def test_readonly_partition_inspection(self):
        table=partition_table(flags=2)
        with self.assertRaises(ValueError):
            nvs_partition(parse_table(table))
        self.assertEqual(nvs_partition(parse_table(table),allow_readonly=True).flags,2)
        for flag in (1,3,4):
            with self.assertRaises(ValueError):
                nvs_partition(parse_table(partition_table(flags=flag)),allow_readonly=True)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"full.bin"
            full=bytearray(b"\xff"*0x1000000)
            full[0x8000:0x9000]=table
            full[0x9000:0xe000]=nvs(page([entry(0,1,"hw_calib",b"\x01"),entry(1,1,"region",b"\x02")]))
            p.write_bytes(full)
            report=inspect(p,x4pro_region=True)
            self.assertEqual(report["x4pro_region"]["state"],"Global")

    def test_layout(self):
        table=partition_table()
        self.assertEqual(nvs_partition(parse_table(table)).size,0x5000)
        for t in (partition_table(0xa000),partition_table(flags=1)):
            with self.assertRaises(ValueError):
                nvs_partition(parse_table(t))
        corrupted=bytearray(table)
        corrupted[48]^=1
        with self.assertRaises(ValueError):
            parse_table(corrupted)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"full.bin"
            full=bytearray(b"\xff"*0x1000000)
            full[0x8000:0x9000]=table
            full[0x9000:0xe000]=self.raw
            p.write_bytes(full)
            self.assertEqual(inspect(p,"settings:mode")["selected"]["value"],3)

class MockROM:
    IS_STUB=False
    secure_download_mode=False
    IMAGE_CHIP_ID=5
    def __init__(self,table,raw):
        self.table=table
        self.raw=raw
        self.operations=[]
        self.security={"chip_id":5,"flags":0,"flash_crypt_cnt":0}
    def get_security_info(self):
        return self.security
    def read_mac(self):
        return (1,2,3,4,5,6)
    def flash_spi_attach(self,arg):
        self.operations.append(("attach",arg))
    def flash_id(self):
        return 0x1840ef
    def flash_set_parameters(self,size):
        self.operations.append(("parameters",size))
    def read_flash(self,address,size):
        self.operations.append(("read",address,size))
        return self.table if address==0x8000 else self.raw
    def flash_md5sum(self,address,size):
        return hashlib.md5(self.table if address==0x8000 else self.raw).hexdigest()

class PreflightCheck(unittest.TestCase):
    def setUp(self):
        self.table=partition_table()
        self.raw=nvs(page([entry(0,1,"settings",b"\x01"),entry(1,1,"mode",b"\x03")]))
        self.meta={"chip_id":"0005","device_id":"060504030201","board":"x4",
                   "layout_sha256":hashlib.sha256(self.table).hexdigest()}
    def test_device_preflight(self):
        rom=MockROM(self.table,self.raw)
        result=preflight(rom,self.meta,self.raw)
        self.assertTrue(result["identical"])
        self.assertTrue(result["current_nvs_parseable"])
        self.assertEqual(rom.operations,[("attach",0),("parameters",0x1000000),
                                         ("read",0x8000,4096),("read",0x9000,0x5000)])
    def test_rejections(self):
        for changes in ({"chip_id":"0009"},{"device_id":"000000000001"},{"layout_sha256":"0"*64}):
            with self.assertRaises(ValueError):
                preflight(MockROM(self.table,self.raw),dict(self.meta,**changes),self.raw)
        for flag,crypt in ((1,0),(4,0),(0,1)):
            rom=MockROM(self.table,self.raw)
            rom.security.update(flags=flag,flash_crypt_cnt=crypt)
            with self.assertRaises(ValueError):
                preflight(rom,self.meta,self.raw)
            self.assertEqual(rom.operations,[])
        rom=MockROM(self.table,self.raw)
        rom.flash_md5sum=lambda *_:"0"*32
        with self.assertRaises(ValueError):
            preflight(rom,self.meta,self.raw)
    def test_save_current_including_corrupt_nvs(self):
        meta=dict(self.meta,format="rescueos-backup-v1",mode="full",
                  flash_size=str(0x1000000),address="0",size=str(0x1000000),
                  partition_type="0",partition_subtype="0",label="full",sha256="0"*64)
        damaged=bytearray(self.raw)
        damaged[4]^=1
        with tempfile.TemporaryDirectory() as d:
            output=Path(d)/"before-recovery"
            rom=MockROM(self.table,bytes(damaged))
            res=preflight(rom,meta,self.raw,output)
            self.assertTrue(res["current_backup_saved"])
            self.assertFalse(res["current_nvs_parseable"])
            self.assertEqual((output/"data.bin").read_bytes(),bytes(damaged))
            self.assertEqual(verify(output)["sha256"],hashlib.sha256(damaged).hexdigest())
            self.assertEqual(verify(output)["mode"],"partition")
            original=(output/"manifest.txt").read_bytes()
            with self.assertRaises(FileExistsError):
                preflight(rom,meta,self.raw,output)
            self.assertEqual((output/"manifest.txt").read_bytes(),original)
            self.assertEqual((output/"data.bin").read_bytes(),bytes(damaged))
    def test_no_backup_on_failed_preflight(self):
        with tempfile.TemporaryDirectory() as d:
            output=Path(d)/"never-created"
            with self.assertRaises(ValueError):
                preflight(MockROM(self.table,self.raw),dict(self.meta,device_id="000000000001"),
                          self.raw,output)
            self.assertFalse(output.exists())
    def test_source(self):
        metadata=dict(self.meta,format="rescueos-backup-v1",mode="partition",
            flash_size=str(0x1000000),address=str(0x9000),size=str(0x5000),
            partition_type="1",partition_subtype="2",label="nvs",sha256=hashlib.sha256(self.raw).hexdigest())
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/"data.bin").write_bytes(self.raw)
            (p/"manifest.txt").write_text("".join(f"{k}={v}\n" for k,v in metadata.items()),encoding="ascii")
            self.assertEqual(load_source(p),(metadata,self.raw))
            (p/"data.bin").write_bytes(b"\xff"*len(self.raw))
            with self.assertRaises(ValueError):
                load_source(p)

if __name__=="__main__":
    unittest.main()
