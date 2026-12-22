# NFC GHOST

**Field → NFC Ghost** is a native NFC-A card reader, Type 2 content cloner and
passive Type 2 emulator for the ST25R3916 NFC front-end built into the
**Cap CC1101** accessory.

Seat the Cap CC1101 with the CardputerZero **powered off**. The Cinder process
runs as root on the device and loads the BSP SPI overlay
`spi0-spidev2-gpio22-overlay` automatically when `/dev/spidev0.2` is missing.
GPIO26 POWER_EN and EXT 5 V stay enabled because the Cap shares the SPI bus
with the LCD.

![NFC Ghost card dossier](screenshots/45-nfc-ghost-card.png)

## Hardware

| Signal | Value |
|---|---|
| NFC front-end | ST25R3916 (identity type bits `0x28`, also accepts 3916B `0x30`) |
| SPI | `/dev/spidev0.2`, mode 1, 5 MHz, 8 bits |
| Kernel CS | GPIO22 (`spi0-spidev2-gpio22-overlay`) |
| Power | `ext_5v_out` + GPIO26 POWER_EN, HAT GPIO/USB selector in GPIO mode |
| RF | 13.56 MHz NFC-A, 106 kbps |

If another cap (for example Cap LoRa-1262) is attached, the ST25R3916 does not
answer and the screen reports `FAULT · ST25R3916 not detected`. No tag data is
faked.

## Keys

| Key | Action |
|---|---|
| `x` | Scan / read one NFC-A card (or stop the active operation) |
| `s` | Save the current card profile to `loot/nfc` |
| `c` | Clone Type 2 user memory to another tag |
| `t` | Write a custom URI or Text NDEF payload to a Type 2 tag |
| `e` | Emulate the current Type 2 card as a passive NFC-A listener |
| `l` | Load the next saved profile |
| `o` | Open the stock CardputerZero RFID app for MIFARE Classic dumps |
| `?` | On-screen help |
| `Esc` | Back, or confirm abort while an operation is active |

Starting a scan, clone, write or emulation asks for an explicit confirmation
first. Writes and cloning overwrite the target tag's user memory, so use blank
tags you own or are authorized to write.

## Reading

A scan energizes the field and polls NFC-A cards:

1. WUPA, anticollision (cascade levels 1–3) and SELECT return UID, ATQA and SAK.
2. Type 2 cards (SAK `0x00`, NFC Forum Type 2 / MIFARE Ultralight / NTAG) are
   read 4 pages at a time via `READ (0x30)`.
3. The capability container at page 3 (`E1 10 xx 00`) gives NDEF capacity.
   User memory from page 4 is dumped and the NDEF TLV (`0x03`) is extracted.
4. Type 2 records are decoded: **Text** (`T`), **URI** (`U`), **MIME**
   (`application/...`), **WiFi WSC** (`application/vnd.wfa.wsc`, SSID/key when
   present) and generic records. Unknown payloads are shown as hex.
5. GET_VERSION (`0x60`) is used to refine the tag name (NTAG210/212/213/215/
   216 / Ultralight EV1) and to size unformatted Type 2 cards.

Non-Type-2 NFC-A cards (for example MIFARE Classic SAK `0x08`/`0x18`) show
UID, ATQA, SAK and type only. Use the stock **RFID** app (`o`) for MIFARE
Classic sector dumps, default-key authentication, Gen1A/magic-card handling,
hardnested/mfkey workflows and other reader hardware.

## Cloning

`c` writes the current Type 2 profile's user memory (from page 4 onward) to a
second NDEF-formatted Type 2 tag placed on the antenna:

- target must be Type 2 with a valid `E1 10 xx 00` capability container;
- target capacity must be at least the profile's user memory size;
- each 4-byte page is written with `WRITE (0xA2)` and must return ACK `0x0A`;
- the first 16 bytes of page 4 are read back to verify the write.

Pages 0–3 (UID, BCC, internal bytes, capability container) and the target's
configuration/lock pages are **not** written. The target keeps its own UID;
content cloning does not change a UID unless a UID-writable magic tag and a
separate writer are used.

![NFC Ghost cloning](screenshots/46-nfc-ghost-cloning.png)

## NDEF payload

`t` accepts:

- a URI (`http://`, `https://`, `www.`, `tel:`, `mailto:`, `ftp://`, etc.;
  `www.` is expanded to `https://www.`), encoded as a well-known URI record
  using the standard URI prefix table;
- any other text, encoded as a well-known Text record (`en` language code).

The TLV (`0x03`, length, NDEF message, `0xFE`) must fit the target's NDEF
capacity. Pages 4+ are overwritten and the first block is verified.

## Emulation

`e` loads the current Type 2 profile into the ST25R3916 passive-target
listener:

- UID (4 or 7 bytes), ATQA and SAK are loaded into PT Memory A; the chip
  enters NFC-A bitrate-detection/listen mode.
- Incoming reader frames are handled in software:
  - REQA/WUPA → ATQA;
  - anticollision CL1/CL2 → UID + BCC;
  - SELECT CL1/CL2 → SAK with CRC;
  - `READ (0x30)` / `FAST_READ (0x3A)` → bytes from saved memory;
  - `GET_VERSION (0x60)` → version record matching the saved capacity;
  - `WRITE (0xA2)` → updates the in-memory emulated image and returns ACK;
  - `PWD_AUTH (0x1B)` → returns the saved PACK bytes when present;
  - unknown commands → NAK; HLTA → deselects.
- The screen shows `EMULATING`, the frame/read counters, the saved hex memory
  and expanding field rings until you press `e`, `x` or `Esc` to stop.

![NFC Ghost emulating](screenshots/47-nfc-ghost-emulating.png)

Emulation is for cards/NDEF payloads you own and authorized readers. It does
not implement password-protected memory, Crypto1 authentication or MIFARE
Classic sector responses.

## Storage and logging

```text
/var/lib/cinder/loot/nfc/card-YYYYMMDD-HHMMSS.json
```

The `loot/nfc` directory is mode `0700`; each profile is `0600` and contains
the UID, ATQA, SAK, type, capacity, page count, full memory hex dump, NDEF
bytes and decoded records. Profiles stay local; the Web UI and payloads do not
upload them. The activity feed records scans, clones, NDEF writes, emulation
and profile saves without raw memory dumps.

## Limits

- NFC-A only. NFC-B, NFC-F/FeliCa, NFC-V/ISO15693 and ISO-DEP/DESFire are not
  implemented natively.
- Type 2 read/write covers user memory and the NDEF TLV. Lock bits, OTP,
  configuration pages, AUTH0/ACCESS and PWD/PACK are not changed by clone.
- Ordinary MIFARE Classic dumps cannot be read without Crypto1 authentication;
  use the stock RFID app (`o`) for that workflow.
- Emulation of MIFARE Classic sectors and password-protected NTAG memory is not
  implemented.
- Hardware path: the host test suite uses a fake ST25R3916 backend for the
  session and response logic. On this documentation pass the test unit had the
  Cap LoRa-1262 attached, so the overlay loader and missing-cap fault path were
  exercised on the device but a live physical ST25R3916 card read/clone/emulate
  run remains to be performed with a Cap CC1101 seated.

## Attribution

The ST25R3916 register initialisation, NFC-A anticollision/transceive flow and
Type 2 NDEF reading logic are ported from the MIT-licensed
[CardputerZero/Cap-CC1101-NFC](https://github.com/CardputerZero/Cap-CC1101-NFC)
reference and the MIT-licensed
[M5Stack/M5Unit-NFC](https://github.com/m5stack/M5Unit-NFC) project.

```text
MIT License

Copyright (c) 2026 M5Stack CardputerZero Community
Copyright (c) 2025 M5Stack Technology CO LTD

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
