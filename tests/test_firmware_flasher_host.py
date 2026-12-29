#!/usr/bin/env python3
"""Exercise the actual flasher and board scanner with in-memory SD/Flash stubs.
Requires a C++17 compiler and OpenSSL development headers. No real device I/O.
"""
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
STUBS = {
    "Arduino.h": r"""
#pragma once
#include <cstddef>
#include <cstdint>
inline void delay(unsigned long) {}
inline unsigned long millis() { return 0; }
struct MockSerial {
    explicit operator bool() const { return false; }
    template<typename... A> void printf(const char*, A...) {}
};
inline MockSerial Serial;
""",
    "BoardConfig.h": "#pragma once\n#define FREEINK_DEVICE_X4PRO 1\n",
    "spi_flash_mmap.h": "#pragma once\n#define SPI_FLASH_SEC_SIZE 4096\n",
    "esp_partition.h": r"""
#pragma once
#include <cstddef>
#include <cstdint>
constexpr int ESP_OK=0, ESP_PARTITION_TYPE_APP=0, ESP_PARTITION_TYPE_DATA=1;
struct esp_partition_t {
    int type;
    uint32_t address;
    size_t size;
    const char* label;
};
int esp_partition_read(const esp_partition_t*, size_t, void*, size_t);
int esp_partition_write(const esp_partition_t*, size_t, const void*, size_t);
int esp_partition_erase_range(const esp_partition_t*, size_t, size_t);
""",
    "esp_ota_ops.h": r"""
#pragma once
#include "esp_partition.h"
const esp_partition_t* esp_ota_get_running_partition();
const esp_partition_t* esp_ota_get_next_update_partition(const esp_partition_t*);
""",
    "SDCardManager.h": r"""
#pragma once
#include <cstdint>
#include <cstring>
#include <vector>
extern std::vector<uint8_t> sd;
extern bool changeOnSeek;
struct FsFile {
    size_t offset = 0;
    bool opened = false;
    explicit operator bool() const { return opened; }
    uint64_t fileSize() const { return sd.size(); }
    int read(void* out, size_t length) {
        if (!opened || offset > sd.size() || length > sd.size()-offset) return -1;
        std::memcpy(out, sd.data()+offset, length);
        offset += length;
        return static_cast<int>(length);
    }
    bool seekSet(size_t position) {
        if (!opened || position > sd.size()) return false;
        offset = position;
        if (changeOnSeek) {
            sd[100] ^= 1;
            sd[101] ^= 1;
        }
        return true;
    }
    void close() { opened = false; }
};
struct MockSd {
    bool openFileForRead(const char*, const char*, FsFile& file) {
        file.opened = true;
        file.offset = 0;
        return true;
    }
};
inline MockSd SdMan;
""",
    "mbedtls/sha256.h": r"""
#pragma once
#include <openssl/sha.h>
using mbedtls_sha256_context = SHA256_CTX;
inline void mbedtls_sha256_init(mbedtls_sha256_context*) {}
inline void mbedtls_sha256_free(mbedtls_sha256_context*) {}
inline int mbedtls_sha256_starts(mbedtls_sha256_context* p, int is224) {
    return !is224 && SHA256_Init(p) == 1 ? 0 : -1;
}
inline int mbedtls_sha256_update(mbedtls_sha256_context* p, const unsigned char* b, size_t n) {
    return SHA256_Update(p,b,n) == 1 ? 0 : -1;
}
inline int mbedtls_sha256_finish(mbedtls_sha256_context* p, unsigned char* out) {
    return SHA256_Final(out,p) == 1 ? 0 : -1;
}
""",
}

HARNESS = r"""
#include "FirmwareFlasher.h"
#include "OtaBootSwitch.h"
#include <openssl/sha.h>
#include <algorithm>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <vector>

using firmware_flash::Result;
std::vector<uint8_t> sd, flash(128*1024, 0xFF);
bool changeOnSeek=false, corruptWrite=false, readFail=false, sameSlot=false;
bool switched=false;
unsigned erases=0;
esp_partition_t running{0,0x10000,128*1024,"running"};
esp_partition_t target{0,0x30000,128*1024,"target"};

const esp_partition_t* esp_ota_get_running_partition() { return &running; }
const esp_partition_t* esp_ota_get_next_update_partition(const esp_partition_t*) {
    return sameSlot ? &running : &target;
}
int esp_partition_read(const esp_partition_t* p, size_t o, void* b, size_t n) {
    if (p == &running && o == 12 && n == 2) {
        uint8_t chip[2]={9,0};
        std::memcpy(b,chip,2);
        return ESP_OK;
    }
    if (p != &target || readFail || o > flash.size() || n > flash.size()-o) return -1;
    std::memcpy(b,flash.data()+o,n);
    return ESP_OK;
}
int esp_partition_write(const esp_partition_t* p, size_t o, const void* b, size_t n) {
    assert(p == &target && o <= flash.size() && n <= flash.size()-o);
    std::memcpy(flash.data()+o,b,n);
    if(corruptWrite) flash[o] ^= 1;
    return ESP_OK;
}
int esp_partition_erase_range(const esp_partition_t* p, size_t o, size_t n) {
    assert(p == &target && o % 4096 == 0 && n % 4096 == 0 && n <= flash.size()-o);
    std::fill_n(flash.begin()+o,n,0xFF);
    ++erases;
    return ESP_OK;
}
bool ota_boot::switchTo(const esp_partition_t* p) { assert(p==&target); switched=true; return true; }

std::vector<uint8_t> image(bool hash, const char* tag="CROSSPOINT-BOARD-V1:x4pro;") {
    constexpr uint32_t dataLen=65536;
    std::vector<uint8_t> bytes(32+dataLen,0);
    bytes[0]=0xE9; bytes[1]=1; bytes[12]=9; bytes[23]=hash;
    // Explicit little-endian segment length.
    for(unsigned i=0;i<4;i++) bytes[28+i]=(dataLen>>(i*8))&0xff;
    std::memcpy(bytes.data()+4092,tag,std::strlen(tag));
    uint8_t checksum=0xEF;
    for(size_t i=32;i<bytes.size();i++) checksum ^= bytes[i];
    bytes.resize((bytes.size()+16)&~size_t(15),0);
    bytes.back()=checksum;
    if(hash){
        uint8_t digest[32];
        SHA256(bytes.data(),bytes.size(),digest);
        bytes.insert(bytes.end(),digest,digest+32);
    }
    return bytes;
}
void reset() {
    sd=image(true);
    std::fill(flash.begin(),flash.end(),0xFF);
    changeOnSeek=corruptWrite=readFail=sameSlot=switched=false;
    erases=0;
}
void putImage() { std::copy(sd.begin(),sd.end(),flash.begin()); }
Result validate() { return firmware_flash::validateImageFile("test",target.size); }
Result slot() { return firmware_flash::validatePartitionImage(&target); }
Result write() { return firmware_flash::flashFromSdPath("test",nullptr,nullptr); }

int main() {
    reset(); assert(validate()==Result::OK);
    putImage(); assert(slot()==Result::OK);
    assert(firmware_flash::validatePartitionImage(&target,sd.size())==Result::OK);
    assert(firmware_flash::validatePartitionImage(&target,sd.size()+1)==Result::BAD_SIZE);
    reset(); assert(slot()==Result::BAD_MAGIC);
    flash[0]=0xE9; flash[12]=9; flash[13]=0;
    assert(slot()==Result::BAD_SEGMENTS);
    reset(); sd[12]=5; assert(validate()==Result::BAD_CHIP); putImage(); assert(slot()==Result::BAD_CHIP);
    reset(); sd[1]=0; assert(validate()==Result::BAD_SEGMENTS);
    reset(); sd[23]=2; assert(validate()==Result::BAD_SEGMENTS);
    reset(); std::fill(sd.begin()+28,sd.begin()+32,0xff); assert(validate()==Result::BAD_SEGMENTS);
    reset(); sd[100]^=1; assert(validate()==Result::BAD_CHECKSUM); putImage(); assert(slot()==Result::BAD_CHECKSUM);
    reset(); sd.back()^=1; assert(validate()==Result::BAD_SHA); putImage(); assert(slot()==Result::BAD_SHA);
    reset(); sd=image(false,"CROSSPOINT-BOARD-V1:x4c;"); assert(validate()==Result::WRONG_BOARD);
    putImage(); assert(slot()==Result::WRONG_BOARD);
    reset(); sd.pop_back(); assert(validate()==Result::BAD_SIZE); assert(write()==Result::BAD_SIZE && !erases && !switched);
    reset(); sd.push_back(0); assert(validate()==Result::BAD_SIZE);
    reset(); sd.resize(target.size,0xff);
    assert(validate()==Result::BAD_SIZE);
    assert(firmware_flash::validateImageFilePrefix("test",target.size)==Result::OK);
    assert(firmware_flash::validateImageFilePrefix("test",target.size-1)==Result::BAD_SIZE);
    sd[100]^=1;
    assert(firmware_flash::validateImageFilePrefix("test",target.size)==Result::BAD_CHECKSUM);
    reset(); sd=image(false); assert(validate()==Result::OK && write()==Result::OK && switched);
    reset(); assert(write()==Result::OK && switched && slot()==Result::OK);
    reset(); corruptWrite=true; assert(write()==Result::VERIFY_FAIL && !switched && erases);
    reset(); readFail=true; assert(write()==Result::VERIFY_FAIL && !switched);
    reset(); sameSlot=true; assert(write()==Result::NO_PARTITION && !erases && !switched);
    reset(); sd=image(false); changeOnSeek=true;
    assert(write()==Result::VERIFY_FAIL && !switched && erases);
    reset(); sd[1]=0; assert(firmware_flash::flashFromSdPath("test",nullptr,nullptr,true)==Result::BAD_SEGMENTS && !erases);
    puts("Flasher regression assertions passed");
}
"""

with tempfile.TemporaryDirectory(prefix="recovery-host-") as temp:
    temp = Path(temp)
    for name, body in STUBS.items():
        path = temp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    main = temp / "test.cpp"
    main.write_text(HARNESS, encoding="utf-8")
    binary = temp / "regression"
    subprocess.run(["g++", "-std=c++17", "-Wall", "-Wextra",
                    "-Wno-deprecated-declarations", "-I", str(temp),
                    "-I", str(ROOT / "src"), str(main),
                    str(ROOT / "src/FirmwareFlasher.cpp"),
                    str(ROOT / "src/FirmwareBoardTag.cpp"),
                    "-lcrypto", "-o", str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
