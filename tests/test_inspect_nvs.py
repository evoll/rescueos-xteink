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
from inspect_nvs import parse_nvs, inspect
from partition_layout import parse_table, nvs_partition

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

if __name__=="__main__":
    unittest.main()
