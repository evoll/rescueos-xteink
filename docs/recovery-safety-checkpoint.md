# Recovery safety checkpoint — 2026-12-29

Base: `9255e8b94a968932e9a2d7ad8fe0f882ddcdb2f3` (main).
Development branch: `dev/recovery-safety`. No release or device flash.

## Changes
- C3 selection checks feature values, not just defined macros.
- OTA selection derives the contiguous OTA app count from the live partition table, rejects absent destinations, sparse or single-slot tables, invalid/reserved sequences and overflow.
- SD image validation rejects zero/excessive segment counts and invalid hash flags; checks segment lengths using subtraction to avoid unsigned overflow; rechecks file size before erasing.
- Branch-only GitHub Actions workflow for host regression and PlatformIO profiles default, x4c, x4pro.

## Verification
- Sequence algorithm independently compared in JavaScript against a brute-force reference for 69,120 combinations (counts 2–16, active sequences 0–511, all valid destinations).
- C++ static assertions and host regression exist, but no successful CI compilation is yet recorded at this checkpoint.
- Local Windows process launch failed with HRESULT 0x80070005. No device/emulator flashing performed.
- Original three archives are identified in the project library, but their contents have not yet been extracted or compared.

## Next
1. Inspect CI and run `pio run -e default`, `pio run -e x4c`, `pio run -e x4pro` after obtaining a working environment.
2. Compare the project archives (escape-hatch.zip, rescue-os-x4pro-v1.1.zip, X4pro_crossink_2_0_0region.zip) with the pinned base before changing actual partition CSVs, GPIO or panel profiles.
3. Validate complete inactive-slot images before switching; verify flashed bytes before activation. Preserve the running recovery app and existing bootloader.
4. Implement a read-only partition inventory and backup/restore design, then guarded region/NVS operations only after layout and key schema are verified.
5. Test on hardware or emulator; do not treat checksum/host/compile checks as physical validation.

The existing shared partition CSV is intentionally unchanged pending evidence from the supplied device-specific files. No claim is made that the new branch is release-ready.

## Stage 2 — 2026-12-30

Base checkpoint: `b4b3907ffd069b61e677541b50165f0d32f40c06`.
The previous stage's CI run [52530344524](https://github.com/evoll/rescueos-xteink/actions/runs/52530344524) completed successfully: host and all three PlatformIO profiles.

Changes:
- Shared image validator for SD and partition readers, including length checks, board tag, chip ID, checksum and SHA-256. Invalid or unreadable running chip ID now fails closed.
- Validation and rewind of the same SD handle, per-chunk readback, final structural validation and SHA-256 comparison to the initial source even for images without a SHA trailer. Never erase the running app.
- Boot Other Slot now validates the image before confirmation and again immediately before changing boot selection; otadata is read back after writing.
- Host regression harness compiles production FirmwareFlasher and FirmwareBoardTag with mocked SD/Flash and OpenSSL SHA-256. It checks corrupt/truncated/wrong-device images, padding, source mutation, readback failures, running-slot protection and successful activation. CI is configured to run it.
- Explicit C3 and S3 profile maps: C3 0x640000/6553600-byte slots, S3 0x7E0000/8257536-byte slots; Classic LittleFS reference, Pro SPIFFS reference. S3 offsets/sizes cross-checked against the XteinkFlasherAndroid feature/esp32-s3 validator, which permits both FS types. Actual supplied dumps not independently extracted in this environment. No live partition table writes added.
- All three committed CSVs independently checked in JavaScript for sector alignment, bounds, overlap and the expected two OTA slot addresses/sizes.
- README warns against standard blanket USB upload and documents the layouts.

Current-stage CI is pending; host harness and new firmware binaries are not yet confirmed. Local shell still fails 0x80070005. No hardware/device test or release.

Next: wait for current CI, fix any failures, independently compare provided full dumps, implement read-only partition inventory and backup/restore, then NVS/region handling. Do not treat structural integrity as proof of authenticity or bootability; untagged images cannot be distinguished by board within an MCU family.
