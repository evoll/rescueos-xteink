# Escape Hatch

The most minimal possible firmware for the Xteink **X3 / X4** (ESP32-C3) and **X4 Classic / X4 PRO** (ESP32-S3): a tiny
SD-card **firmware recovery and diagnostic utility**. It supports app flashing,
live partition inspection and verified read-only backups.

It exists as a recovery / escape hatch — if a main firmware build is broken,
flash this once and you can always reflash from the SD card with three buttons.

## What it does

1. **Auto-detects X3 vs X4** at boot via an I²C fingerprint of the X3-only
   peripherals (BQ27220 gauge / DS3231 RTC / QMI8658 IMU on SDA20/SCL0) and
   selects the matching panel driver — one binary drives both.
2. Boots to a small **menu** — **Flash Firmware** and **Button Test**.
3. **Flash Firmware** mounts the SD card and shows a **file browser** of folders
   and `.bin` files (built from FreeInkUI's `list`), then **flashes** the selected
   image straight into the inactive OTA partition with interleaved erase/write,
   checks the written bytes and complete image against the validated source, then
   switches `otadata` and reboots into it.
4. **Button Test** is a hardware diagnostic: press any button to see its name and
   the live ADC value of the resistor-ladder GPIO it drives. Double-tap **Back**
   to return to the menu.
5. **Boot Other Slot** points the bootloader at the *other* OTA app partition and
   reboots into it (e.g. back into your main firmware) — without reflashing. It
   validates the stored image, including segment bounds, checksum, optional SHA-256,
   chip ID and any embedded board tag, and refuses a slot that fails validation.
6. **EFuse / Security** reads (never burns) the chip's security efuses — Secure
   Boot, flash encryption, serial-download / JTAG disables, chip revision — and
   gives a one-line verdict on whether a custom-bootloader recovery is possible
   and recoverable on this device. See
   [`docs/recovery-bootloader-feasibility.md`](docs/recovery-bootloader-feasibility.md).

7. **Flash Partitions** displays the live partition address, size, type/subtype,
   running and selected boot slots. Up/Down browses partitions; Confirm opens
   a separate confirmation screen for a raw backup of the selected partition.
8. **Backup Full Flash** creates a 16 MiB raw backup on SD after confirmation.
   Each backup receives a fresh numbered directory under `/rescue-backups/`.
   A completed backup contains `data.bin` and `manifest.txt` with SHA-256,
   range, device identity and partition-table digest. Files are read back
   before completion. Unfinished directories are not restorable backups;
   their final manifest is absent. Encrypted flash is refused.
   Backup contents may include credentials and device-specific data: keep
   the SD card private. They are never uploaded automatically. A running
   backup is not an atomic snapshot of concurrent flash writes.
   Use `python3 tools/verify_backup.py /path/to/backup/0001` for offline
   verification.
9. **Verify / Restore Backup** scans the latest 64 completed backup folders,
   validates the manifest, exact payload length and SHA-256, device ID and live
   partition-table digest. An intact, same-device raw OTA app backup can be
   restored only into its original inactive, non-boot-selected slot after
   explicit confirmation. Restoration does not activate the slot; it verifies
   written bytes and the app image before reporting success. Always keep an
   external recovery path. Full flash, NVS, otadata, running and boot-selected
   partitions are offline-only; no restore writes to them are provided here.
10. **NVS Key Inventory** lists existing namespaces, keys and value types,
    without reading values, opening for write, initializing or erasing NVS.
    Region mutation is deferred until the actual factory schema is verified.

The button hints along the bottom of every screen are drawn as icons (the
Lucide-derived set shared with the inkdeck firmware) rather than text labels.

A short **boot splash** seeds the panel on power-up. **Hold the power button**
(~1.5 s) from any screen to show a **sleep screen** and enter deep sleep; pressing
the power button again wakes the device (it resets into a fresh boot). The wake
source is configured per-SoC by the SDK's `PowerManager`.

The flash path is the exact SD-flash process from
[`crosspoint-reader`](../crosspoint-reader-main) — `FirmwareFlasher` (full ESP32
image validation: magic, segment table, XOR checksum, SHA-256 trailer; raw
`esp_partition_erase_range`/`write`) plus `OtaBootSwitch` (raw `otadata` slot
write that bypasses `esp_image_verify`, which rejects the patched X4 image).
Those two files are ported verbatim; only the file-read seam was repointed from
CrossPoint's `HalStorage` to the FreeInk `SDCardManager` (`FsFile`).

## Controls

| Button   | Action                                             |
| -------- | -------------------------------------------------- |
| **Up**   | Move selection up                                  |
| **Down** | Move selection down                                |
| **OK**   | Select a menu item / enter a folder / pick a `.bin`|
| **Back** | Go up a folder; at the root, return to the menu    |

On the confirm screen, **OK** flashes and reboots; **Back** returns to the list.
In **Button Test**, every press shows that button's name and ADC reading;
double-tap **Back** to exit to the menu.

**Hold Power** (~1.5 s) on any screen to deep-sleep; tap **Power** again to wake.

## Building

The [FreeInk SDK](https://github.com/Free-Ink/freeink-sdk) is vendored as a git
submodule at `freeink-sdk/`, and the committed `platformio.ini` builds against it
via relative `symlink://freeink-sdk/libs/...` paths. Clone with the submodule:

```sh
git clone --recurse-submodules <repo-url>
# already cloned without it?
git submodule update --init freeink-sdk
```

Then:

```sh
pio run                 # build (env: default, X3+X4 dual binary)
pio run -e x4pro        # ESP32-S3 X4 Pro (touch)
pio run -e x4c          # ESP32-S3 X4 Classic (buttons only)
pio device monitor      # 115200 baud logs
```

### Building against a local SDK working copy

To iterate on the SDK without bumping the submodule, create a
`platformio.local.ini` (gitignored, machine-specific — same pattern as
`crosspoint-reader`) that overrides `[base].lib_deps` with absolute
`symlink:///abs/path/to/freeink-sdk/libs/...` paths. PlatformIO loads it
automatically via `extra_configs`, so the local copy takes precedence over the
submodule. Once changes are committed and pushed to the SDK remote, bump the
pinned version here:

```sh
git -C freeink-sdk pull          # advance the submodule to the new SDK commit
git add freeink-sdk && git commit -m "Bump freeink-sdk submodule"
```

### SDK addition

This project adds one small library to the SDK,
`libs/hardware/XteinkDetect`, providing `freeink::detectXteinkIsX3()` /
`freeink::selectXteinkDevice()` — the canonical Xteink X3/X4 runtime fingerprint
the SDK previously left to each consumer. Any dual X3/X4 app can reuse it.

## Layout

The three build profiles have separate OTA size limits and partition references:

| Profile | CSV | OTA 0 | OTA 1 | Each OTA slot |
| --- | --- | --- | --- | --- |
| X3 / X4 (C3) | partitions.csv | 0x10000 | 0x650000 | 0x640000 |
| X4 Classic (S3) | partitions-x4c.csv | 0x10000 | 0x7F0000 | 0x7E0000 |
| X4 Pro (S3) | partitions-x4pro.csv | 0x10000 | 0x7F0000 | 0x7E0000 |

S3 variants may use filesystem subtype 0x82 (SPIFFS) or 0x83 (LittleFS).
The Classic reference uses LittleFS, the Pro reference SPIFFS; neither
should be written over a device's existing partition table merely because
the model name matches. The firmware uses the live OTA partition metadata
rather than the build CSV for SD flashing. The S3 address/size mapping is
cross-checked against the [XteinkFlasherAndroid validator](https://github.com/evoll/XteinkFlasherAndroid/blob/feature/esp32-s3/tools/xteink_probe.py);
the source dumps still require independent inspection here.

**Build only by default.** Standard PlatformIO USB upload may replace
bootloader and partition metadata. For an existing reader, first verify its
live table and back up the device; use the appropriate app-only recovery
procedure rather than a blanket upload. Do not overwrite bootloader,
partition table, NVS, or filesystem during a routine app update.
The recovery firmware validates SD input, verifies Flash readback, and
validates the inactive slot before changing OTA selection. Structural
integrity validation is not a guarantee of bootability or authenticity.

## Patching an image's version fields

`tools/patch_secure_version.py` rewrites an ESP32 app image's **`secure_version`**
and/or **app `version` string** in place, then fixes the two integrity fields the
bootloader checks — the 1-byte image XOR checksum and the appended SHA-256 trailer.

These X3/X4 images are hash-validated only (no Secure Boot *signature*), so there's
nothing to re-sign: change the field, recompute checksum + hash, and the image is
valid again. Two uses:

- **Anti-rollback fleets** — a stock build with `CONFIG_BOOTLOADER_APP_ANTI_ROLLBACK`
  refuses to activate any image whose `secure_version` is below the eFuse minimum
  (surfaces as an "activate"/error-9 failure). Bump Escape Hatch to that minimum so
  it flashes *and* boots. Match the minimum **exactly** — a higher value can ratchet
  the eFuse up on confirm and deepen the wall for everything else.
- **Version-check flashers** — a stock SD flasher that rejects "downgrades" by
  comparing the app `version` string. Escape Hatch's default `version` is a git
  hash (e.g. `8cabf2c`), which such a check reads as older/unparseable; set it to a
  value that clears the check.

```sh
# Bump the app version string (defeats a version-downgrade check in a stock flasher)
python3 tools/patch_secure_version.py .pio/build/default/firmware.bin \
  --app-version 9.9.9 --out eh_v999.bin

# Set secure_version to satisfy an anti-rollback eFuse minimum (match it exactly)
python3 tools/patch_secure_version.py .pio/build/default/firmware.bin \
  --secure-version 5 --out eh_sv5.bin

# Both at once; --out is optional (a name is derived from the fields if omitted)
python3 tools/patch_secure_version.py .pio/build/default/firmware.bin \
  --secure-version 5 --app-version 9.9.9
```

Verify the result — esptool independently re-checks both integrity fields and
prints the patched values:

```sh
esptool image-info eh_v999.bin   # expect "Checksum: … (valid)" + "Validation hash: … (valid)"
```

Once you know which field/value a target fleet needs, the cleanest artifact is a
real build carrying that version; the patcher is for turning an existing `.bin`
without a rebuild.

## Recovery combo (boot back into Escape Hatch)

The SDK lib **`RecoveryBoot`** provides `freeink::recovery::checkBootCombo()`:
held at reset, the combo **Back + Up** repoints `otadata` at `ota_0` and reboots
into Escape Hatch. It's called as the first line of `setup()` here.

The stock second-stage bootloader can't read buttons — only the firmware that
boots can — so this check has to run inside *each* firmware, as the first line of
`setup()`. Calling it in Escape Hatch itself is a no-op (it's already `ota_0`);
the payoff is calling the **same function from your main firmware(s)** (it lives
in the shared SDK so any firmware can `#include <RecoveryBoot.h>`), so a held
combo there bounces you back here. It's safe to call unconditionally: it does
nothing unless the combo is held, `ota_0` holds a valid app, and you're not
already running from `ota_0`.

Why **Back + Up** specifically: the buttons are an ADC resistor ladder with
Back/Confirm/Left/Right on GPIO1 and Up/Down on GPIO2. Two buttons on the *same*
pin (e.g. Back+Right) collapse to one reading and can't be told apart, so a
detectable combo must take one button from each pin.

Two limits worth knowing:

- A firmware that crashes in ROM / early SDK init *before* reaching the check
  can't be escaped this way. A corrupt app *image*, though, is caught for free:
  the bootloader falls back to the other OTA slot on its own.
- Truly unconditional GPIO recovery (independent of the running app) would need a
  custom second-stage bootloader — which Escape Hatch deliberately never
  reflashes, since a bad bootloader is the one thing it couldn't recover from.


## Offline NVS recovery diagnostics

The host tools do not change the reader or its flash. On a PC with Python 3:

```sh
python tools/verify_backup.py /path/to/0001
python tools/inspect_nvs.py /path/to/0001
python tools/inspect_nvs.py full-flash.bin
python tools/inspect_nvs.py nvs.bin --compare other-nvs.bin
```

NVS inspection accepts the standard plaintext 20 KiB partition, a complete
16 MiB image with a valid MD5-protected partition table, or a verified RescueOS
backup directory. It checks page and record CRCs, item spans, namespaces and
blob chunk structure. Unknown, ambiguous, transitional or corrupted structures
are rejected rather than repaired. The default report lists only names, types
and sizes; `--key namespace:key` explicitly reads a scalar or string and may
disclose private settings. Blob contents are not displayed or compared.

For a **read-only** check against the original physical reader, manually enter
its ROM download mode and use:

```sh
python -m pip install esptool==4.8.1
python tools/nvs_preflight.py /path/to/0001 --port COM5
```

Replace COM5 with the actual USB serial port. To additionally preserve the
current NVS bytes on your PC, even if they fail NVS parsing, use a new directory:

```sh
python tools/nvs_preflight.py /path/to/0001 --port COM5 --save-current /path/to/new-backup
python tools/verify_backup.py /path/to/new-backup
```

The destination must not exist; its parent must exist. The saved bytes and
manifest are independently read back, with the manifest published last. Keep
this directory private: NVS may contain credentials, identifiers and other
settings, and Windows permissions depend on the parent directory ACL.
Interrupted extraction can leave an incomplete directory; never use one as a
completed backup. No stub upload, flash erase,
write, or automatic reboot is performed. The tool rejects a different eFuse
MAC/chip, secure boot, encrypted flash, restricted download mode, unsupported
capacity, changed partition table or corrupt source backup. It compares current
NVS and verified backup hashes. The board label is taken from the backup, not
independently determined by the USB loader. The backup manifest is not a
cryptographic signature. No restore command is implemented here; physical
device testing and confirmation of factory-specific region keys remain pending.


## Bootloader and reference archive audit (read-only)

To inspect a reference ZIP without extracting or executing any of its content:

```sh
python tools/audit_rescue_archive.py rescue-os-x4pro-v1.1.zip
```

The report inventories members, checks small ESP images and partition tables,
and lists source line numbers containing NVS/partition/flash/bootloader/region
references. It does not expose source lines or NVS values. A source hit or a
small ESP image is not proof of its role. Archives above configured limits,
encrypted entries and non-UTF-8 sources may require manual inspection.

To compare original and modified bootloaders or two full flash dumps:

```sh
python tools/compare_bootloader.py stock-bootloader.bin --compare modified-bootloader.bin
python tools/compare_bootloader.py stock-full.bin --compare modified-full.bin
```

This checks ESP image framing, checksum, optional SHA-256, chip, segment hashes
and (for two validated full images) partition metadata, including flag bit 0
(encrypted) and bit 1 (readonly). The reader is never accessed. Structural
checks do not validate secure boot signatures or identify the implementation
of a write permission mechanism. Trailing bootloader bytes are reported as
opaque evidence. The ESP-IDF read-only partition feature is documented
[here](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-guides/partition-tables.html#flags);
its presence on a specific Xteink model must be verified from actual evidence.


For the specifically documented X4 Pro stock region schema, opt in to:

```sh
python tools/inspect_nvs.py full-flash.bin --x4pro-region
```

This reads `hw_calib/region` as a u8 and distinguishes unset (0), CN (1),
Global (2), absent, unexpected type and unrecognized value. It is not a
model detector or write command. The source is the [independent X4 Pro
firmware investigation](https://github.com/kycube/x4pro-emu/blob/7df1a46360e16ab9b1165f883572020dbf84b7c9/docs/log.md)
and [device verification](https://note.com/miya_bee_note/n/n1897747e4c17?hl=en).
The offline inspector can read a plaintext table partition flagged readonly;
the recovery preflight still disallows flagged NVS. A region value alone
does not identify the installed firmware's language or OTA distribution.


## Editing existing NVS values (development feature)

All four reader models (X3, X4, X4 Classic and X4 Pro) use the same guarded
editor. In **NVS Key Inventory**, select an existing `u8` entry, confirm to
open its current value, choose the new byte, then review and confirm the
change. The initial version supports existing unsigned 8-bit values only;
other NVS types remain metadata-only. No namespaces or keys are created.

Before a write, RescueOS verifies stock 16 MiB flash and the expected 20 KiB
NVS partition, refuses protected/read-only or encrypted storage and Secure
Boot, saves and reopens the original full NVS partition backup on SD, checks
the current raw NVS digest against it, and rechecks the old typed value.
Writes use only the ordinary NVS API, commit and read back with a reopened
handle. No initialization, partition erase, raw NVS writes, bootloader
changes or automatic reboot are performed by the editor. A failed
write/commit/readback is reported with the backup path; failure after the
write attempt does not establish that the old value is still present.
The backup is not an atomic snapshot of other background writes.

For the known X4 Pro region key only, the UI labels 0 as Unset, 1 as CN and
2 as Global; unknown original values are rejected. No assumed region schema
is applied to X3, X4 or X4 Classic. Their actual existing u8 keys can be
edited using the same workflow. Incorrect values can prevent normal boot;
do not change undocumented settings casually. Physical testing is still
required.


## Historical XT/XTOS region evidence

The old X3/X4 XT and XTOS firmware must be examined separately from newer
Licorice and from X4 Classic / X4 Pro. To audit local stock app files and
full flash backups without changing or uploading them:

```sh
python tools/audit_stock_region.py X4C_XT_V7_1_4.bin used_flash_0x0_X4.bin globalx3.bin
```

The report validates ESP image framing, identifies app descriptor/version and
chip, locates exact region-related string markers within image segments,
and, for a validated complete 4/8/16 MiB flash dump, lists partition metadata
and parsed NVS entries whose key includes `region`. App-only files do not
contain the device's NVS snapshot. String matches alone are not proof of
namespace, type or firmware behavior. Older tables without MD5 can be
reported as unverified, but no write policy is relaxed. Non-region NVS values
are not emitted. Only verified model/firmware-specific schemas should be
used for dedicated region presets; the generic NVS editor remains separate.
