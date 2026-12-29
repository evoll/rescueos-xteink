import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest

path = Path(__file__).resolve().parents[1] / "tools/verify_backup.py"
spec = importlib.util.spec_from_file_location("verify_backup", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.data = bytes(range(256))*80
        self.meta = dict(format="rescueos-backup-v1", mode="partition", board="x4pro",
            chip_id="0009", flash_size=str(0x1000000), address=str(0x9000), size=str(len(self.data)),
            partition_type="1", partition_subtype="2", label="nvs", device_id="0123456789ab",
            layout_sha256="a"*64, sha256=hashlib.sha256(self.data).hexdigest())
        self.write()
    def write(self):
        (self.directory/"data.bin").write_bytes(self.data)
        (self.directory/"manifest.txt").write_text("".join(f"{k}={v}\n" for k,v in self.meta.items()),encoding="ascii")
    def test_partition(self):
        result=module.verify(self.directory)
        self.assertTrue(result["ok"])
        self.assertFalse(result["layout_verified"])
    def test_missing_manifest(self):
        (self.directory/"manifest.txt").unlink()
        with self.assertRaises(OSError): module.verify(self.directory)
    def test_tampered(self):
        (self.directory/"data.bin").write_bytes(self.data[:-1]+b"\0")
        with self.assertRaisesRegex(ValueError,"SHA-256"): module.verify(self.directory)
    def test_truncated(self):
        (self.directory/"data.bin").write_bytes(self.data[:-1])
        with self.assertRaisesRegex(ValueError,"Truncated"): module.verify(self.directory)
    def test_trailing(self):
        (self.directory/"data.bin").write_bytes(self.data+b"x")
        with self.assertRaisesRegex(ValueError,"trailing"): module.verify(self.directory)
    def test_out_of_bounds(self):
        self.meta["address"]=str(0xffffff)
        self.write()
        with self.assertRaisesRegex(ValueError,"bounds"): module.verify(self.directory)
    def test_full(self):
        self.data=bytes(0x1000000)
        self.meta.update(mode="full",address="0",size=str(len(self.data)),label="full",partition_type="0",partition_subtype="0",
            sha256=hashlib.sha256(self.data).hexdigest(),
            layout_sha256=hashlib.sha256(self.data[0x8000:0x9000]).hexdigest())
        self.write()
        self.assertTrue(module.verify(self.directory)["layout_verified"])
        self.meta["layout_sha256"]="f"*64
        self.write()
        with self.assertRaisesRegex(ValueError,"table digest"): module.verify(self.directory)
    def test_unknown_key(self):
        self.meta["extra"]="x"
        self.write()
        with self.assertRaisesRegex(ValueError,"key"): module.verify(self.directory)

if __name__ == "__main__":
    unittest.main()
