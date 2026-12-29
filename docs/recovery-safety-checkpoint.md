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
