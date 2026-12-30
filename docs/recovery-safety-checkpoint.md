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

## Stage 3 — 2026-12-30

Base: `8812ee7050b390ffd11c05ff6b566abaf7f4b8a9`.
[Stage 2 CI run 52630735558](https://github.com/evoll/rescueos-xteink/actions/runs/52630735558) completed successfully (host, default, x4c, x4pro).

- Live partition inventory with physical flash capacity, type/subtype, address/size, encryption, running and boot-selected markers; range/overlap checks.
- Scrollable top-level menu, partition-by-partition navigation, explicit backup confirmation, full or selected raw partition backup (including NVS).
- Exclusively created backup folders, bounded streaming, SHA-256 of source and reopened SD file, manifest readback, data rename then manifest completion marker, no flash writes. Encrypted flash/partitions rejected, stock 16 MiB only. Backup folders hidden from firmware flashing browser.
- Manifest records device ID and raw table SHA-256 before/after backup. Raw dumps may contain confidential data; no upload. No atomic snapshot guarantee.
- Standalone read-only Python verifier checks manifest, exact size, SHA-256 and table digest for full backups; it does not prove authenticity or same-device restore eligibility.
- Regression tests for stream errors and offline verifier. Stream host job passed at [run 52632836788](https://github.com/evoll/rescueos-xteink/actions/runs/52632836788); latest full CI/updated Python verifier still pending at checkpoint.
- Local Windows process launch failed, then execution environment disconnected. No hardware testing, no device flash, no release.

Reproduce: `g++ -std=c++17 -Wall -Wextra -Werror -Wno-deprecated-declarations -I src tests/test_backup_stream.cpp -lcrypto -o /tmp/backup-stream && /tmp/backup-stream`; `python3 tests/test_verify_backup.py`; PlatformIO: `pio run -e default`, `pio run -e x4c`, `pio run -e x4pro`.

Next: review final CI, fix defects, independently check provided archive/dump layouts, test backup on emulator or hardware, then implement strict same-device restore preflight and region/NVS schema investigation. Do not write live partition tables or bootloaders from the recovery app. Full raw restore requires external recovery path and explicit hardware validation.

## Stage 4 — 2026-12-30

Base: `03757812cbd0502b14aa8d804936873d232e381b`.
[Stage 3 CI run 52633073353](https://github.com/evoll/rescueos-xteink/actions/runs/52633073353): host and all three firmware profiles succeeded.

- Strict bounded firmware manifest parser, same physical device/board/chip/layout/range checks, exact payload size and SHA-256, full-dump table digest verification.
- Backup browser (latest 64 completed directories). Explicitly confirmed restoration of the original inactive, non-boot-selected OTA app partition only; raw app prefix validated, source rehashed before erase, target layout and subtype rechecked, entire written raw partition re-read and verified. Boot selection is not modified. Full flash, running app, selected boot app, NVS, otadata and other data partitions are not writable through this restore feature.
- Read-only NVS metadata inventory (namespace/key/type, bounded to 128 entries; no values, no initialization or writes). Factory region schema still unverified; no guessed region keys.
- Host regression for manifest/target policy and raw OTA prefix passed at [run 52633926447](https://github.com/evoll/rescueos-xteink/actions/runs/52633926447).
- Added actual FlashBackup.cpp host integration with mocked flash/SD, no real device access. Checks same-device/active/boot-selected/layout/digest/encryption rejection, NVS non-eligibility and readback corruption. Final integration and firmware CI still pending.
- Local Windows process launch still fails HRESULT 0x80070005. No hardware testing, no device flash, main untouched.

Next: validate final CI, then physical/emulator backup & restore; obtain and inspect the supplied archived region sources/dumps, identify exact NVS namespace/key/type/values per device; design offline same-device NVS restoration and safe region operations. No release until hardware validation. Existing stock layout source dumps remain not independently extracted.


## Stage 5 — 2026-12-30

Base: `a90112e2d49f45f9b27070b82af4c228bc224720`.
[Stage 4 CI run 52634391690](https://github.com/evoll/rescueos-xteink/actions/runs/52634391690): host and all three firmware profiles succeeded.

- Added strict offline 16 MiB ESP partition table decoder, sector alignment,
  bounds, overlap, labels, required MD5 and exact unflagged stock NVS range.
- Added read-only NVS v1/v2 inventory for raw NVS, raw full dump or verified
  backup directories; validates header, entry and variable data CRCs,
  bitmap/spans, namespaces and blob chunks. Ambiguous or transitional states
  fail closed. Values hidden by default; exact scalar/string key opt-in.
  Comparison does not compare blob contents.
- ESP ROM-only preflight for an original device: verified source, eFuse MAC
  using Arduino's little-endian numeric representation, ROM chip ID, protection
  flags, 16 MiB JEDEC capacity, live table SHA-256, readback MD5, NVS range,
  current/source hashes. No flash write, stub upload or automatic reboot.
  Uses the esptool 4.8.1 API; not tested on physical hardware.
- Mock ROM and malformed-fixture regression tests in CI, plus independent
  NVS v1/v2 fixtures from the official Espressif generator pinned at
  `0204a9812b6a05dd5c6c3693f74dc4ec9f9e527`. Final CI pending.
- Primary references: [ESP-IDF NVS internals](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-reference/storage/nvs_flash.html),
  [official generator](https://github.com/espressif/esp-idf-nvs-partition-gen/tree/0204a9812b6a05dd5c6c3693f74dc4ec9f9e527),
  [esptool v4.8.1](https://github.com/espressif/esptool/tree/v4.8.1).
- No real board/emulator tested and no actual region key confirmed. Archive
  contents remain unavailable in the failed local Windows workspace.
  No live flash write, main merge, tag or release.

Next: validate current CI and official generator compatibility, recover
the supplied stock dump/region archive access, independently inspect their
partition layouts and exact keys. Then test ROM preflight on an actual reader,
including USB serial stability and current NVS backup before any guarded
restore. Do not guess region settings or write full raw images.


## Stage 6 — 2026-12-30

Base: `083bd40454a9395e030c1260d1ab24f634b094dd`.
[Stage 5 CI run 52636572299](https://github.com/evoll/rescueos-xteink/actions/runs/52636572299): all four jobs succeeded, including the official NVS generator fixtures.

- User identified `rescue-os-x4pro-v1.1.zip` as a reference containing NVS write functionality and a modified X4 Pro bootloader. The file is confirmed in the project's Library (343218 bytes); contents have not been opened. Do not infer the modified bootloader's implementation from its name.
- Local workspace diagnosis: PowerShell process launch fails with HRESULT 0x80070005 even without login profile and in C:\Temp. C:\workspace returns invalid directory (Win32 267). Node managed execution reports "Managed execution requires a usable CODEX_CLI_PATH". Runtime dependency discovery resolves installed bundle paths, but does not establish that the executables can run. Requested user restart/repair without deleting the project.
- ROM preflight gained optional `--save-current` to capture a verified, same-device NVS backup on the host before future restoration, even if current NVS contents cannot be parsed. Exclusive destination, host readback, manifest last; still no flash writes or automatic reset. Mock tests exercise damaged current NVS, existing destination protection and identity mismatch.
- Next: verify current CI; obtain actual archive bytes (or separately provided extracted source and bootloader); analyze NVS write calls, partition flags, stock vs modified bootloader and exact region schema. Implement a guarded feature only after the actual mechanism is supported by evidence. Do not flash a replacement bootloader or write region/NVS until hardware or emulator validation.


## Stage 7 — 2026-12-30

Base: `7a71a6cf8013809b3fd867d9f748a1f0f42b66a9`.
[Stage 6 CI run 52637466979](https://github.com/evoll/rescueos-xteink/actions/runs/52637466979): host and all three firmware profiles succeeded.

- Added structural bootloader comparator for C3/S3 standalone images or stock 16 MiB dumps; checks XOR and optional SHA-256, records segment and header hashes, opaque trailing bytes, exact table changes and encrypted/readonly/unknown flags. No signature authentication and no code-semantic conclusions from binary differences.
- Confirmed ESP-IDF v6.0.1 definitions in [esp_flash_partitions.h](https://github.com/espressif/esp-idf/blob/v6.0.1/components/bootloader_support/include/esp_flash_partitions.h): bit 0 encrypted, bit 1 readonly. [ESP-IDF documentation](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-guides/partition-tables.html#flags) describes NVS write failures on readonly partitions. This is a hypothesis to investigate for the user-supplied reference, not an Xteink-specific finding.
- ZIP inspector inventories members, scans relevant source line locations without exposing contents or extracting files, identifies ESP-style small binaries and partition-table flags. Bounds entry count, total size, and text hit output. Added regression tests and CI audit of the actual PlatformIO-built bootloaders.
- Local PowerShell and computer-use kernel both still fail 0x80070005; archive contents remain unread. No modification of bootloader, NVS, region or live device. No release/main merge. Stage 7 CI pending.
- Next: use the audit tool on `rescue-os-x4pro-v1.1.zip` once local execution is restored (or inspect extracted source files provided separately). Compare actual stock/modified images and identify exact NVS mechanism before implementing a write feature.


### Stage 7 follow-up: source-verified X4 Pro stock region schema

- [Rescue OS v1.1 author release page](https://note.com/ample_zephyr2723/n/necd67d1bccb3)
  identifies its custom second-stage bootloader as an OTA-slot switching feature,
  and identifies NVS region rewriting as a separate feature. No evidence there that
  the custom bootloader is required to set the region.
- The [independent device investigation](https://github.com/kycube/x4pro-emu/blob/7df1a46360e16ab9b1165f883572020dbf84b7c9/docs/log.md)
  identifies stock X4 Pro region as `hw_calib/region`, type `u8`, with 1=CN,
  2=overseas. The [partition inventory](https://github.com/kycube/x4pro-emu/blob/7df1a46360e16ab9b1165f883572020dbf84b7c9/docs/device/partitions.md)
  reports an observed value 2. Another [real-device report](https://note.com/miya_bee_note/n/n1897747e4c17?hl=en)
  documents 0=unset, 1=CN, 2=Global and explains that a region change does not
  transform the installed CN firmware into the EN firmware.
- Host inspector gained explicit `--x4pro-region`: shows the documented value
  only; missing, wrong type and unknown values are distinct states. This is
  opt-in and does not detect the device automatically. Full-dump inspection may
  read a plaintext NVS partition flagged readonly, but ROM recovery preflight
  still rejects flagged partitions. X4 Classic / X3 / X4 schema not inferred.
- The user's ZIP bytes and modified bootloader are not yet inspected. Local
  environment still unavailable. No region write, protection bypass, bootloader
  change or release. New CI pending.


## Stage 8 — 2026-12-30

Base: `9a7c3b071f1beffb3e71f66317419f41cc0141bd`.
Stage 7 [CI run 52705554455](https://github.com/evoll/rescueos-xteink/actions/runs/52705554455):
host succeeded; firmware jobs were cancelled by newer development commits,
not independently confirmed at that SHA.

- User explicitly clarified that NVS editing must support every supported
  reader, not only X4 Pro. Added common existing-`u8` editor for X3/X4,
  X4 Classic and X4 Pro: select key in inventory; read current value using
  NVS_READONLY; select new byte; separate confirmation. No type conversion,
  namespace/key creation, initialization, erase, raw NVS writes or reboot.
- Validate stock layout and reject encrypted/read-only partition and Secure
  Boot. Save raw NVS to an exclusive verified SD backup, re-open and verify
  manifest/device/table/payload, compare current NVS SHA-256 with that backup
  before native NVS_RDWR open, recheck typed value, set, commit and re-open
  read-only to verify. Report backup directory and uncertain write outcome
  upon error; no automatic rollback.
- X4 Pro known region preset restricts existing `hw_calib/region` u8 to
  0/1/2. Other profiles are not assigned a speculative region schema; generic
  existing u8 editing is available. Additional scalar types are not yet
  editable. Wrong settings may prevent boot; hardware validation required.
- Production backup/editor host mocks check successful change, no-op,
  absent key, restricted target, encryption/secure boot/readonly, no SD,
  stale expected value, readback mismatch, set/commit failure, backup
  existence and generic edits across C3, Classic, Pro identities. Latest CI
  pending, no actual flash/device operations. Local launch still 0x80070005.
- No main merge, release or tag. The original reference archive has not yet
  been extracted because local runtime is unavailable; the mechanism remains
  independent of its modified bootloader.


## Stage 9 — 2026-12-30

Base: `929be02f6076317efe1f6bf7063bdba83a3b08c1`.
[Stage 8 CI run 52706934645](https://github.com/evoll/rescueos-xteink/actions/runs/52706934645):
host and all three firmware profiles succeeded.

- User prioritized region switching on old X3 and X4 XT/XTOS, as well as X4
  Classic and Pro, and provided `X4C_XT_V7_1_4.bin`,
  `used_flash_0x0_X4.bin`, `globalx3.bin`. The current attachments are
  identified, but there are no verified contents or file sizes yet. Local
  PowerShell still fails 0x80070005; the authorized selected-file reader
  could not reserve a workspace directory and instructed not to retry.
- Added read-only app/full-dump audit: structural ESP image validation,
  chip and app descriptor, region-related NUL-terminated string marker
  locations, bounded output, table and actual region-named NVS entries.
  Supports diagnostic 4/8/16 MiB tables, including historical MD5-absent
  tables explicitly marked unverified; existing recovery policies unchanged.
  App-only files cannot prove a stored NVS value; string markers alone cannot
  prove key association or semantics. Synthetic regression checks added.
- Do not infer the regional schema of historical XT/XTOS from X4 Pro, nor
  from filename, SDK namespace or shared chip. Dedicated region switch
  remains blocked on model-specific evidence. Generic u8 editor remains.
- Next: materialize actual provided images after workspace recovery; run
  audit locally, inspect NVS candidates and validate namespace/key/type/values
  against code references, then implement exact model/firmware-specific
  switch and regression fixtures without publishing private raw dumps.
- No write to device, no release, no main merge. Latest CI pending.
