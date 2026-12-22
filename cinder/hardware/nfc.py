"""NFC GHOST: ST25R3916 NFC-A card reader, cloner and Type 2 emulator.

The Cap CC1101 accessory carries an ST25R3916 NFC front-end on
``/dev/spidev0.2`` (SPI mode 1, 5 MHz, kernel CS2 on GPIO22).  This module
initialises the chip, polls NFC-A tags, reads UID/ATQA/SAK and Type 2
(NTAG/Ultralight) memory and NDEF records, saves local card profiles, writes
Type 2 user pages for content cloning or custom NDEF payloads, and emulates a
saved Type 2 card as a passive NFC-A listener.

The register-level reader flow is ported from the MIT-licensed
CardputerZero Cap-CC1101-NFC reference; see docs/nfc.md.  All profiles and
logs stay in the local Cinder data tree.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import threading
import time
from pathlib import Path

from . import cappower

# -- hardware map ------------------------------------------------------------

SPI_PATH = "/dev/spidev0.2"
SPI_BUS = 0
SPI_DEVICE = 2
SPI_SPEED_HZ = 5_000_000
OVERLAY_DIR = "/boot/firmware/overlays"
OVERLAY_NAME = "spi0-spidev2-gpio22-overlay"
OVERLAY_PATH = f"{OVERLAY_DIR}/{OVERLAY_NAME}.dtbo"
DROVERLAY = "/usr/bin/dtoverlay"
TIMEOUT_BIN = "/usr/bin/timeout"
GPIO_CHIP = "/dev/gpiochip0"
POWER_EN_GPIO = 26
EXT_USB_GPIO_FUN = "/sys/class/leds/ext_usb_gpio_fun/brightness"

# -- ST25R3916 registers -----------------------------------------------------
R_IO_CONF1 = 0x00
R_IO_CONF2 = 0x01
R_OP_CONTROL = 0x02
R_MODE = 0x03
R_BIT_RATE = 0x04
R_ISO14443A = 0x05
R_FELICA = 0x07
R_PASSIVE_TARGET = 0x08
R_AUX = 0x0A
R_RX_CONF1 = 0x0B
R_RX_CONF2 = 0x0C
R_RX_CONF3 = 0x0D
R_RX_CONF4 = 0x0E
R_MASK_RX_TIMER = 0x0F
R_NRT1 = 0x10
R_NRT2 = 0x11
R_TIMER_EMV = 0x12
R_IRQ_MASK_MAIN = 0x16
R_IRQ_MASK_TIMER = 0x17
R_IRQ_MASK_ERR = 0x18
R_IRQ_MASK_TARGET = 0x19
R_IRQ_MAIN = 0x1A
R_IRQ_TIMER = 0x1B
R_IRQ_ERR = 0x1C
R_IRQ_TARGET = 0x1D
R_FIFO_STATUS1 = 0x1E
R_FIFO_STATUS2 = 0x1F
R_COLLISION = 0x20
R_PT_STATUS = 0x21
R_TX_BYTES1 = 0x22
R_TX_BYTES2 = 0x23
R_NFCIP1_BIT_RATE = 0x24
R_AD_RESULT = 0x25
R_ANT_TUNE_A = 0x26
R_ANT_TUNE_B = 0x27
R_TX_DRIVER = 0x28
R_PT_MOD = 0x29
R_FIELD_THRES_ACTV = 0x2A
R_FIELD_THRES_DEACTV = 0x2B
R_B_REGULATOR_DISPLAY = 0x2C
R_AUX_DISPLAY = 0x31
R_IC_IDENTITY = 0x3F
# Space-B registers
B_EMD_SUPPRESSION = 0x05
B_CORR1 = 0x0C
B_CORR2 = 0x0D
B_RESISTIVE_AM = 0x2A
B_OVERSHOOT1 = 0x30
B_OVERSHOOT2 = 0x31
B_UNDERSHOOT1 = 0x32
B_UNDERSHOOT2 = 0x33
B_PPON2_GUARD = 0x15

# -- ST25R3916 direct commands (full opcodes) --------------------------------
C_SET_DEFAULT = 0xC1
C_STOP_ALL = 0xC2
C_TRANSMIT_WITH_CRC = 0xC4
C_TRANSMIT_WITHOUT_CRC = 0xC5
C_TRANSMIT_REQA = 0xC6
C_TRANSMIT_WUPA = 0xC7
C_INITIAL_FIELD_ON = 0xC8
C_GO_TO_SENSE = 0xCD
C_MASK_RECEIVE_DATA = 0xD0
C_UNMASK_RECEIVE_DATA = 0xD1
C_RESET_RX_GAIN = 0xD5
C_ADJUST_REGULATORS = 0xD6
C_CLEAR_FIFO = 0xDB
C_MEASURE_POWER = 0xDF
C_SPACE_B_ACCESS = 0xFB
C_TEST_ACCESS = 0xFC

# Interrupt bits as returned by St25r3916.read_interrupts()
IRQ_OSC = 0x80000000
IRQ_RX_START = 0x20000000
IRQ_RX_END = 0x10000000
IRQ_TX_END = 0x08000000
IRQ_COLLISION = 0x04000000
IRQ_NO_RESPONSE = 0x00400000
IRQ_EON = 0x00100000
IRQ_EOF = 0x00080000
IRQ_FIELD_COLLISION = 0x00040000
IRQ_FIELD_GUARD = 0x00020000
IRQ_NFCT = 0x00010000
IRQ_CRC_ERROR = 0x00008000
IRQ_PARITY_ERROR = 0x00004000
IRQ_HARD_ERROR = 0x00003000
IRQ_RX_ERRORS = IRQ_CRC_ERROR | IRQ_PARITY_ERROR | IRQ_HARD_ERROR
IRQ_RXE_PTA = 0x00000010
IRQ_WU_A = 0x00000001
IRQ_WU_AX = 0x00000002

OP_OSC = 0x80
OP_RX = 0x40
OP_TX = 0x08
OP_WAKEUP = 0x04
OP_FD = 0x03
OP_FD_CA = 0x01
AUX_NO_CRC_RX = 0x80
AUX_DISABLE_CORRELATOR = 0x04
AUX_DISPLAY_TX_ON = 0x20
AUX_DISPLAY_OSC_OK = 0x10
TIMER_NRT_EMV = 0x02

IC_TYPE_MASK = 0xF8
IC_TYPE_ST25R3916 = 0x28
IC_TYPE_ST25R3916B = 0x30
MAX_FIFO = 512
MAX_NDEF = 2040
MAX_PAGES = 255

# -- NDEF / Type 2 helpers ---------------------------------------------------

URI_PREFIXES = (
    "", "http://www.", "https://www.", "http://", "https://", "tel:",
    "mailto:", "ftp://anonymous:anonymous@", "ftp://ftp.", "ftps://",
    "sftp://", "smb://", "nfs://", "ftp://", "dav://", "news:",
    "telnet://", "imap:", "rtsp://", "urn:", "pop:", "sip:", "sips:",
    "tftp:", "btspp://", "btl2cap://", "btgoep://", "tcpobex://",
    "irdaobex://", "file://", "urn:epc:id:", "urn:epc:tag:",
    "urn:epc:pat:", "urn:epc:raw:", "urn:epc:", "urn:nfc:",
)

DEFAULT_KEYS = (
    "FFFFFFFFFFFF",
    "A0A1A2A3A4A5",
    "D3F7D3F7D3F7",
    "000000000000",
    "B0B1B2B3B4B5",
    "4D3A99C351DD",
    "1A982C7E459A",
    "AABBCCDDEEFF",
    "714C5C886E97",
    "587EE5F9350F",
    "A0478CC39091",
    "533CB6C723F6",
    "8FD0A4F256E9",
)


class NfcError(RuntimeError):
    pass


class NfcCancelled(NfcError):
    pass


def _hex_uid(data) -> str:
    return ":".join(f"{byte:02X}" for byte in bytes(data))


def _xor(data) -> int:
    value = 0
    for byte in data:
        value ^= byte
    return value & 0xFF


def type_name_for_sak(sak: int) -> str:
    if sak == 0x00:
        return "NFC Forum Type 2 / Ultralight-compatible"
    if sak in (0x08, 0x28):
        return "MIFARE Classic 1K-compatible"
    if sak == 0x09:
        return "MIFARE Classic Mini-compatible"
    if sak in (0x18, 0x38):
        return "MIFARE Classic 4K-compatible"
    if sak & 0x20:
        return "NFC-A / ISO-DEP (Type 4-compatible)"
    return "NFC-A tag"


def parse_ndef_message(data: bytes) -> list[dict]:
    """Decode an NDEF message into compact record dicts."""
    data = bytes(data or b"")
    records: list[dict] = []
    offset = 0
    while offset < len(data):
        header = data[offset]
        offset += 1
        if header & 0x20:
            raise NfcError("chunked NDEF records are not supported")
        tnf = header & 0x07
        if offset >= len(data):
            break
        type_len = data[offset]
        offset += 1
        if header & 0x10:
            if offset >= len(data):
                break
            payload_len = data[offset]
            offset += 1
        else:
            if offset + 4 > len(data):
                break
            payload_len = int.from_bytes(data[offset:offset + 4], "big")
            offset += 4
        id_len = 0
        if header & 0x08:
            if offset >= len(data):
                break
            id_len = data[offset]
            offset += 1
        id_bytes = data[offset:offset + id_len]
        offset += id_len
        type_bytes = data[offset:offset + type_len]
        offset += type_len
        payload = data[offset:offset + payload_len]
        offset += payload_len
        record = {
            "tnf": tnf,
            "type": type_bytes.decode("latin-1", "replace"),
            "kind": "record",
            "value": "",
            "payload_len": len(payload),
            "id": id_bytes.hex(),
        }
        if tnf == 0:
            record["kind"] = "empty"
        elif tnf == 1 and type_bytes == b"T" and payload:
            status = payload[0]
            lang_len = status & 0x3F
            lang = payload[1:1 + lang_len].decode("ascii", "replace")
            text_bytes = payload[1 + lang_len:]
            if status & 0x80:
                text = text_bytes.decode("utf-16", "replace")
            else:
                text = text_bytes.decode("utf-8", "replace")
            record.update({"kind": "text", "value": text,
                           "language": lang, "type": "text/plain"})
        elif tnf == 1 and type_bytes == b"U" and payload:
            code = payload[0]
            prefix = URI_PREFIXES[code] if code < len(URI_PREFIXES) else ""
            record.update({
                "kind": "uri",
                "value": prefix + payload[1:].decode("utf-8", "replace"),
                "type": "text/uri-list",
            })
        elif tnf == 2:
            mime = type_bytes.decode("ascii", "replace").lower()
            record.update({"kind": "mime", "type": mime})
            if mime == "application/vnd.wfa.wsc":
                wifi = _parse_wsc(payload)
                if wifi:
                    record["kind"] = "wifi"
                    record["wifi"] = wifi
                    record["value"] = wifi.get("ssid", "")
                    if wifi.get("password"):
                        record["value"] += " · key " + wifi["password"]
                    records.append(record)
                    if header & 0x40:
                        break
                    continue
            record["value"] = payload.decode("utf-8", "replace")
        elif tnf == 1:
            record["kind"] = "well-known"
            record["value"] = payload.decode("utf-8", "replace")
        else:
            text = payload.decode("utf-8", "replace")
            if text and all(ch.isprintable() or ch in "\r\n\t" for ch in text):
                record["value"] = text
            else:
                record["value"] = payload.hex()
        records.append(record)
        if header & 0x40:
            break
    return records


def _parse_wsc(payload: bytes) -> dict | None:
    """Extract SSID/key from a WiFi Simple Configuration TLV blob."""
    result: dict = {}
    offset = 0
    while offset + 4 <= len(payload):
        kind = int.from_bytes(payload[offset:offset + 2], "big")
        length = int.from_bytes(payload[offset + 2:offset + 4], "big")
        offset += 4
        value = payload[offset:offset + length]
        offset += length
        if kind == 0x1045:
            result["ssid"] = value.decode("utf-8", "replace")
        elif kind == 0x1027:
            result["password"] = value.decode("utf-8", "replace")
        elif kind == 0x1020:
            result["mac"] = value.hex().upper()
    return result or None


def _encode_ndef_record(tnf: int, type_bytes: bytes, payload: bytes) -> bytes:
    header = 0x80 | 0x40 | (tnf & 0x07)
    if len(payload) < 256:
        header |= 0x10
        return (bytes([header, len(type_bytes), len(payload)])
                + type_bytes + payload)
    return (bytes([header, len(type_bytes)])
            + len(payload).to_bytes(4, "big") + type_bytes + payload)


def encode_ndef_uri(uri: str) -> bytes:
    text = str(uri or "").strip()
    if not text:
        raise NfcError("NDEF URI is empty")
    best_prefix, best_code = "", 0
    for index, prefix in enumerate(URI_PREFIXES):
        if prefix and text.startswith(prefix) and len(prefix) > len(best_prefix):
            best_prefix, best_code = prefix, index
    rest = text[len(best_prefix):].encode("utf-8")
    return _encode_ndef_record(1, b"U", bytes([best_code]) + rest)


def encode_ndef_text(text: str, language: str = "en") -> bytes:
    value = str(text or "")
    if not value:
        raise NfcError("NDEF text is empty")
    lang = (language or "en").encode("ascii", "replace")[:63]
    payload = bytes([len(lang) & 0x3F]) + lang + value.encode("utf-8")
    return _encode_ndef_record(1, b"T", payload)


def encode_ndef_payload(text: str) -> tuple[bytes, str]:
    value = str(text or "").strip()
    if not value:
        raise NfcError("NDEF payload is empty")
    lower = value.lower()
    if (lower.startswith(("http://", "https://", "tel:", "mailto:", "ftp://",
                          "ftps://", "sftp://", "smb://", "file://"))
            or lower.startswith("www.")):
        uri = "https://" + value if lower.startswith("www.") else value
        return encode_ndef_uri(uri), "URI"
    return encode_ndef_text(value), "TEXT"


def build_type2_tlv(ndef: bytes) -> bytes:
    data = bytes(ndef or b"")
    if len(data) < 255:
        return b"\x03" + bytes([len(data)]) + data + b"\xFE"
    return b"\x03\xFF" + len(data).to_bytes(2, "big") + data + b"\xFE"


def parse_type2_tlv(memory: bytes, offset: int = 16,
                    limit: int | None = None) -> bytes:
    mem = bytes(memory or b"")
    end = len(mem) if limit is None else min(len(mem), int(limit))
    pos = int(offset)
    while pos < end:
        kind = mem[pos]
        pos += 1
        if kind == 0x00:
            continue
        if kind == 0xFE:
            return b""
        if pos >= end:
            return b""
        length = mem[pos]
        pos += 1
        if length == 0xFF:
            if pos + 2 > end:
                return b""
            length = int.from_bytes(mem[pos:pos + 2], "big")
            pos += 2
        if kind == 0x03:
            if pos + length > len(mem):
                return b""
            return mem[pos:pos + length]
        pos += length
    return b""


def parse_type2_memory(memory: bytes, capacity: int = 0) -> dict:
    mem = bytes(memory or b"")
    if len(mem) < 16:
        return {"formatted": False, "capacity": 0, "ndef": b"", "records": []}
    cc = mem[12:16]
    cap = int(cc[2]) * 8 if cc[0] == 0xE1 and (cc[1] >> 4) >= 1 else 0
    if capacity:
        cap = capacity
    formatted = bool(cap and 16 <= cap <= MAX_NDEF)
    limit = 16 + cap if formatted else len(mem)
    ndef = parse_type2_tlv(mem, 16, limit) if formatted else b""
    records: list[dict] = []
    error = ""
    if ndef:
        try:
            records = parse_ndef_message(ndef)
        except NfcError as exc:
            error = str(exc)
    return {"formatted": formatted, "capacity": cap, "cc": cc.hex(),
            "ndef": ndef, "records": records, "ndef_error": error}


def _type2_type_name(capacity: int, version: bytes | None = None) -> str:
    if version and len(version) >= 7:
        size = version[6]
        names = {0x0B: "NTAG210 / Ultralight EV1",
                 0x0E: "NTAG212 / Ultralight EV1",
                 0x0F: "NTAG213",
                 0x11: "NTAG215",
                 0x12: "NTAG215",
                 0x13: "NTAG216"}
        if size in names:
            return names[size] + " (Type 2)"
    names = {48: "NTAG210 / Ultralight EV1 (Type 2)",
             64: "MIFARE Ultralight (Type 2)",
             144: "NTAG213 / Ultralight EV1 (Type 2)",
             504: "NTAG215 (Type 2)",
             888: "NTAG216 (Type 2)"}
    return names.get(int(capacity or 0), "NFC Forum Type 2")


def card_summary(card: dict | None) -> str:
    if not card:
        return ""
    for record in card.get("records") or []:
        value = str(record.get("value") or "").strip()
        if value:
            return value[:120]
    return ""


# -- profiles ----------------------------------------------------------------


def profile_dir(paths) -> Path:
    return Path(paths.data) / "loot" / "nfc"


def list_profiles(paths) -> list[Path]:
    folder = profile_dir(paths)
    try:
        files = [path for path in folder.glob("card-*.json") if path.is_file()]
        files.sort(key=lambda path: (path.stat().st_mtime, path.name),
                   reverse=True)
        return files
    except OSError:
        return []


def load_profile(path) -> dict | None:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    try:
        uid_bytes = [int(value) & 0xFF for value in raw.get("uid_bytes") or []]
        if len(uid_bytes) not in (4, 7, 10):
            return None
        memory = bytes.fromhex(str(raw.get("memory") or ""))
        card = {
            "schema": 1,
            "kind": str(raw.get("kind") or ("type2" if raw.get("type2")
                                            else "nfc-a")),
            "type2": bool(raw.get("type2", card_is_type2_sak(
                int(raw.get("sak") or 0)))),
            "uid": str(raw.get("uid") or _hex_uid(uid_bytes)),
            "uid_bytes": uid_bytes,
            "atqa": str(raw.get("atqa") or "0000")[:16],
            "sak": int(raw.get("sak") or 0) & 0xFF,
            "type": str(raw.get("type") or "NFC-A tag")[:64],
            "formatted": bool(raw.get("formatted")),
            "capacity": int(raw.get("capacity") or 0),
            "pages": int(raw.get("pages") or len(memory) // 4),
            "memory": memory.hex(),
            "ndef": str(raw.get("ndef") or ""),
            "records": raw.get("records")
            if isinstance(raw.get("records"), list) else [],
            "summary": str(raw.get("summary") or "")[:160],
            "error": str(raw.get("error") or "")[:120],
        }
        card["kind"] = "type2" if card["type2"] else card["kind"]
        card["summary"] = card["summary"] or card_summary(card)
        return card
    except (TypeError, ValueError):
        return None


def card_is_type2_sak(sak: int) -> bool:
    return int(sak or 0) == 0x00


def save_profile(paths, card: dict) -> str:
    if not card or not card.get("uid_bytes"):
        return ""
    root = profile_dir(paths)
    try:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(root, 0o700)
        except OSError:
            pass
        stamp = time.strftime("%Y%m%d-%H%M%S")
        path = root / f"card-{stamp}.json"
        suffix = 1
        while path.exists():
            suffix += 1
            path = root / f"card-{stamp}-{suffix}.json"
        payload = copy.deepcopy(card)
        payload["schema"] = 1
        payload["saved_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        path.write_text(json.dumps(payload, indent=2) + "\n",
                        encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return str(path)
    except OSError:
        return ""


# -- low-level transport / driver -------------------------------------------


class SpiTransport:
    def __init__(self, spi):
        self.spi = spi

    def transfer(self, data) -> list[int]:
        values = list(data)
        result = self.spi.xfer2(values)
        return [int(value) for value in result]

    @staticmethod
    def sleep(seconds: float) -> None:
        time.sleep(seconds)


class St25r3916:
    """Direct SPI driver for the ST25R3916 NFC front-end."""

    def __init__(self, transport, miso_pull_mode: int = 3):
        self.transport = transport
        self.miso_pull_mode = miso_pull_mode & 3
        self._stored_irq = 0
        self.identity = 0
        self.revision = 0
        self._listener_active = False
        self._listener_state = "off"
        self._listener_bitrate: int | None = None
        self._pt_page = 0
        self._ems = 0

    # -- SPI primitives --------------------------------------------------
    def _exchange(self, data) -> list[int]:
        if not data:
            raise NfcError("empty ST25R3916 SPI transaction")
        return self.transport.transfer(data)

    def read_register(self, reg: int) -> int:
        rx = self._exchange([0x40 | (reg & 0x3F), 0x00])
        return int(rx[1]) if len(rx) > 1 else 0

    def read_registers(self, reg: int, size: int) -> list[int]:
        if size <= 0 or size > 255:
            raise NfcError("invalid ST25R3916 register read size")
        rx = self._exchange([0x40 | (reg & 0x3F)] + [0] * size)
        return [int(value) for value in rx[1:1 + size]]

    def write_register(self, reg: int, value: int) -> None:
        self._exchange([reg & 0x3F, int(value) & 0xFF])

    def write_registers(self, reg: int, values) -> None:
        data = [int(value) & 0xFF for value in values]
        if not data or len(data) > 255:
            raise NfcError("invalid ST25R3916 register write size")
        self._exchange([reg & 0x3F] + data)

    def write_register16(self, reg: int, value: int) -> None:
        self.write_registers(reg, [(value >> 8) & 0xFF, value & 0xFF])

    def read_register16(self, reg: int) -> int:
        values = self.read_registers(reg, 2)
        return ((values[0] << 8) | values[1]) if len(values) == 2 else 0

    def write_register32(self, reg: int, value: int) -> None:
        self.write_registers(reg, [(value >> 24) & 0xFF,
                                   (value >> 16) & 0xFF,
                                   (value >> 8) & 0xFF, value & 0xFF])

    def read_register_b(self, reg: int) -> int:
        rx = self._exchange([C_SPACE_B_ACCESS, 0x40 | (reg & 0x3F), 0x00])
        return int(rx[2]) if len(rx) > 2 else 0

    def write_register_b(self, reg: int, value: int) -> None:
        self._exchange([C_SPACE_B_ACCESS, reg & 0x3F, int(value) & 0xFF])

    def direct_command(self, command: int, data: bytes | None = None) -> int:
        payload = [int(command) & 0xFF]
        if data:
            if len(data) > 255:
                raise NfcError("invalid ST25R3916 direct command payload")
            payload.extend(int(value) & 0xFF for value in data)
        rx = self._exchange(payload)
        return int(rx[0]) if rx else 0

    def modify_register(self, reg: int, set_mask: int,
                        clear_mask: int) -> None:
        current = self.read_register(reg)
        updated = (current & ~clear_mask) | set_mask
        if updated != current:
            self.write_register(reg, updated & 0xFF)

    # -- interrupts / FIFO ----------------------------------------------
    def read_interrupts(self) -> int:
        error = self.read_register(R_IRQ_ERR)
        main_timer = self.read_register16(R_IRQ_MAIN)
        target = self.read_register(R_IRQ_TARGET)
        return ((main_timer << 16) | (error << 8) | target) & 0xFFFFFFFF

    def clear_interrupts(self) -> None:
        self._stored_irq = 0
        for _ in range(4):
            self.read_interrupts()

    def wait_for_interrupt(self, flags: int, timeout_ms: float) -> int:
        deadline = time.monotonic() + max(0.0, timeout_ms) / 1000.0
        while True:
            self._stored_irq |= self.read_interrupts()
            matched = self._stored_irq & flags
            if matched:
                self._stored_irq &= ~matched
                return matched
            if time.monotonic() >= deadline:
                return 0
            self.transport.sleep(0.001)

    def fifo_size(self) -> int:
        status = self.read_register16(R_FIFO_STATUS1)
        return (status >> 8) | ((status & 0x00C0) << 2)

    def write_fifo(self, values) -> None:
        data = [int(value) & 0xFF for value in values]
        if not data or len(data) > MAX_FIFO:
            raise NfcError("invalid ST25R3916 FIFO write size")
        self._exchange([0x80] + data)

    def read_fifo(self, capacity: int = MAX_FIFO) -> bytes:
        available = self.fifo_size()
        count = min(available, int(capacity))
        if count <= 0:
            return b""
        rx = self._exchange([0x9F] + [0] * count)
        return bytes(int(value) & 0xFF for value in rx[1:1 + count])

    def set_transmit_length(self, byte_count: int,
                            trailing_bits: int = 0) -> None:
        if byte_count > 0x1FF or trailing_bits > 7:
            raise NfcError("invalid ST25R3916 transmit length")
        self.write_register16(R_TX_BYTES1,
                              ((byte_count & 0x1FF) << 3) | trailing_bits)

    # -- init ------------------------------------------------------------
    def initialize(self) -> dict:
        self.direct_command(C_STOP_ALL)
        motif = 0
        for _ in range(5):
            motif = self.read_register(R_IC_IDENTITY)
            if (motif & IC_TYPE_MASK) in (IC_TYPE_ST25R3916,
                                          IC_TYPE_ST25R3916B):
                break
            self.transport.sleep(0.02)
        if (motif & IC_TYPE_MASK) not in (IC_TYPE_ST25R3916,
                                          IC_TYPE_ST25R3916B):
            raise NfcError(
                f"ST25R3916 not detected (IC=0x{motif:02X}); seat the "
                "Cap CC1101 with the device powered off")
        self.identity = motif
        self.revision = motif & 0x07
        self.direct_command(C_STOP_ALL)
        self.modify_register(R_OP_CONTROL, 0, OP_TX | OP_RX)
        self.transport.sleep(0.002)
        self.direct_command(C_SET_DEFAULT)
        self.direct_command(C_TEST_ACCESS, bytes([0x04, 0x10]))
        miso = ((0x08 if self.miso_pull_mode & 1 else 0)
                | (0x10 if self.miso_pull_mode & 2 else 0))
        self.write_registers(R_IO_CONF1, [0x07, 0x24 | miso])
        self.write_register(R_TX_DRIVER, 0xD0)
        self.write_register_b(B_RESISTIVE_AM, 0x80)
        self.write_register_b(B_RESISTIVE_AM, 0x00)
        self.write_register(R_FIELD_THRES_ACTV, 0x13)
        self.write_register(R_FIELD_THRES_DEACTV, 0x02)
        self.modify_register(R_PASSIVE_TARGET, 0x50, 0xF0)
        self.write_register(R_PT_MOD, 0x5F)
        self.write_register_b(B_EMD_SUPPRESSION, 0x40)
        self.write_register(R_ANT_TUNE_A, 0x82)
        self.write_register(R_ANT_TUNE_B, 0x82)
        self.direct_command(C_CLEAR_FIFO)
        self.write_register32(R_IRQ_MASK_MAIN, 0xFFFFFFFF)
        self.clear_interrupts()
        self._enable_oscillator()
        self.write_register32(R_IRQ_MASK_MAIN, 0)
        self.direct_command(C_MEASURE_POWER)
        self.transport.sleep(0.001)
        supply = self.read_register(R_AD_RESULT)
        self.direct_command(C_ADJUST_REGULATORS)
        self.transport.sleep(0.005)
        regulator = self.read_register_b(R_B_REGULATOR_DISPLAY)
        self.configure_nfc_a()
        return {"chip": "ST25R3916", "identity": f"0x{motif:02X}",
                "revision": self.revision, "supply": f"0x{supply:02X}",
                "regulator": f"0x{regulator:02X}"}

    def _enable_oscillator(self) -> None:
        self.modify_register(R_IRQ_MASK_MAIN, 0, 0x80)
        self.clear_interrupts()
        self.modify_register(R_OP_CONTROL, OP_OSC, 0)
        self.wait_for_interrupt(IRQ_OSC, 50)
        for _ in range(10):
            if self.read_register(R_AUX_DISPLAY) & AUX_DISPLAY_OSC_OK:
                return
            self.transport.sleep(0.001)
        raise NfcError("ST25R3916 oscillator did not become stable")

    def configure_nfc_a(self) -> None:
        self.direct_command(C_STOP_ALL)
        self.modify_register(R_OP_CONTROL, 0, OP_WAKEUP)
        self.write_register(R_MODE, 0x08)
        self.write_register(R_BIT_RATE, 0x00)
        self.write_register(R_ISO14443A, 0x00)
        self.modify_register(R_TIMER_EMV, 0, TIMER_NRT_EMV)
        self.modify_register(R_AUX, 0, AUX_DISABLE_CORRELATOR)
        self.write_register_b(B_OVERSHOOT1, 0x40)
        self.write_register_b(B_OVERSHOOT2, 0x03)
        self.write_register_b(B_UNDERSHOOT1, 0x40)
        self.write_register_b(B_UNDERSHOOT2, 0x03)
        self.write_register_b(B_CORR1, 0x47)
        self.write_register_b(B_CORR2, 0x00)
        self.write_register(R_RX_CONF1, 0x08)
        self.write_register(R_RX_CONF2, 0x2D)
        self.write_register(R_RX_CONF3, 0xD8)
        self.write_register(R_RX_CONF4, 0x22)
        self.direct_command(C_RESET_RX_GAIN)
        self.write_register32(R_IRQ_MASK_MAIN, 0)
        self.clear_interrupts()
        self._enable_field()

    def _enable_field(self) -> None:
        self.direct_command(C_STOP_ALL)
        self.modify_register(R_OP_CONTROL, 0,
                             OP_RX | OP_TX | OP_WAKEUP | OP_FD)
        self.modify_register(R_OP_CONTROL, OP_FD_CA, OP_FD)
        self.write_register_b(B_PPON2_GUARD, 33)
        self.clear_interrupts()
        self.direct_command(C_INITIAL_FIELD_ON)
        flags = self.wait_for_interrupt(IRQ_FIELD_GUARD | IRQ_FIELD_COLLISION,
                                        15)
        if flags & IRQ_FIELD_COLLISION:
            raise NfcError("external RF field detected during collision "
                           "avoidance")
        if not flags & IRQ_FIELD_GUARD:
            raise NfcError("NFC field-on guard timer did not complete")
        self.modify_register(R_OP_CONTROL, OP_RX, OP_WAKEUP)
        operation = self.read_register(R_OP_CONTROL)
        if not operation & OP_TX:
            raise NfcError("RF transmitter did not stay enabled")

    def ensure_nfc_a_field(self) -> None:
        operation = self.read_register(R_OP_CONTROL)
        mode = self.read_register(R_MODE)
        bitrate = self.read_register(R_BIT_RATE)
        rx = self.read_registers(R_RX_CONF1, 4)
        timer = self.read_register(R_TIMER_EMV)
        expected_op = (OP_OSC | OP_RX | OP_TX | OP_FD_CA)
        mask = OP_OSC | OP_RX | OP_TX | OP_WAKEUP | OP_FD
        if ((operation & mask) == expected_op and mode == 0x08
                and bitrate == 0x00 and rx == [0x08, 0x2D, 0xD8, 0x22]
                and not (timer & TIMER_NRT_EMV)):
            return
        if not operation & OP_OSC:
            self._enable_oscillator()
        self.configure_nfc_a()

    def stop(self) -> None:
        try:
            if self._listener_active:
                self.stop_listener()
            else:
                self.direct_command(C_STOP_ALL)
                self.modify_register(R_OP_CONTROL, 0, OP_TX | OP_RX)
                self.write_register32(R_IRQ_MASK_MAIN, 0xFFFFFFFF)
        except Exception:
            pass

    # -- ISO14443A initiator --------------------------------------------
    def _prepare_transceive(self) -> None:
        self.direct_command(C_STOP_ALL)
        self.direct_command(C_RESET_RX_GAIN)

    def _set_no_response_timeout(self, timeout_ms: float) -> None:
        slow = bool(self.read_register(R_TIMER_EMV) & 0x01)
        step = 4096 if slow else 64
        carrier = 13_560_000
        value = int(timeout_ms * carrier / (1000 * step) + 0.999)
        self.write_register16(R_NRT1, max(1, min(0xFFFF, value)))

    def _transceive(self, transmit: bytes, timeout_ms: float = 12.0,
                    minimum: int = 0) -> bytes | None:
        if not transmit:
            return None
        self._prepare_transceive()
        self._set_no_response_timeout(timeout_ms)
        self.write_register(R_ISO14443A, 0x00)
        self.modify_register(R_AUX, 0, AUX_NO_CRC_RX)
        self.clear_interrupts()
        self.direct_command(C_CLEAR_FIFO)
        self.write_fifo(transmit)
        self.set_transmit_length(len(transmit))
        self.direct_command(C_TRANSMIT_WITH_CRC)
        flags = self.wait_for_interrupt(IRQ_RX_END | IRQ_NO_RESPONSE
                                        | IRQ_RX_ERRORS, timeout_ms + 2)
        if flags & (IRQ_NO_RESPONSE | IRQ_RX_ERRORS) or not flags & IRQ_RX_END:
            return None
        for _ in range(3):
            if self.fifo_size() >= minimum:
                break
            self.transport.sleep(0.001)
        data = self.read_fifo()
        if len(data) < minimum:
            return None
        return data

    def _request_wakeup(self) -> bytes | None:
        self.ensure_nfc_a_field()
        self._prepare_transceive()
        self._set_no_response_timeout(4.0)
        self.write_register(R_ISO14443A, 0x00)
        self.modify_register(R_AUX, AUX_NO_CRC_RX, 0)
        self.clear_interrupts()
        self.direct_command(C_CLEAR_FIFO)
        self.set_transmit_length(0)
        self.direct_command(C_TRANSMIT_WUPA)
        flags = self.wait_for_interrupt(IRQ_RX_END | IRQ_COLLISION
                                        | IRQ_NO_RESPONSE | IRQ_RX_ERRORS,
                                        6.0)
        if (flags & IRQ_RX_ERRORS or not flags
                & (IRQ_RX_END | IRQ_COLLISION)):
            return None
        for _ in range(3):
            if self.fifo_size() >= 2:
                break
            self.transport.sleep(0.001)
        data = self.read_fifo(2)
        return data[:2] if len(data) >= 2 else None

    def _anticollision_level(self, level: int) -> bytes | None:
        self._set_no_response_timeout(8.0)
        self.write_register(R_ISO14443A, 0x01)
        self.modify_register(R_AUX, 0, AUX_NO_CRC_RX)
        frame = bytearray([0x91 + level * 2, 0x20] + [0] * 5)
        sent_bytes = 2
        sent_bits = 0
        response = bytearray(5)
        response_offset = 0
        for _ in range(32):
            self._prepare_transceive()
            self.clear_interrupts()
            self.direct_command(C_CLEAR_FIFO)
            self.write_fifo(frame[:sent_bytes + (1 if sent_bits else 0)])
            self.set_transmit_length(sent_bytes, sent_bits)
            self.direct_command(C_TRANSMIT_WITHOUT_CRC)
            flags = self.wait_for_interrupt(
                IRQ_RX_END | IRQ_COLLISION | IRQ_NO_RESPONSE | IRQ_RX_ERRORS,
                10.0)
            collision = bool(flags & IRQ_COLLISION)
            if not collision and not flags & IRQ_RX_END:
                return None
            chunk = self.read_fifo(5 - response_offset)
            if not chunk:
                return None
            actual = len(chunk)
            response[response_offset:response_offset + actual] = chunk
            if not collision:
                return bytes(response[:response_offset + actual])
            display = self.read_register(R_COLLISION)
            collision_bytes = (display >> 4) & 0x0F
            collision_bits = (display >> 1) & 0x07
            if response_offset + actual > 5 or not 2 <= collision_bytes <= 6:
                return None
            collision_byte = (response[response_offset + actual - 1]
                              | (1 << collision_bits)) & 0xFF
            sent_bytes = collision_bytes + (1 if collision_bits == 7 else 0)
            sent_bits = (collision_bits + 1) & 0x07
            if sent_bytes >= len(frame):
                return None
            frame[1] = ((sent_bytes << 4) | sent_bits) & 0xFF
            frame[2 + response_offset:2 + response_offset + actual] = (
                response[response_offset:response_offset + actual])
            frame[sent_bytes] = collision_byte
            response_offset = actual - 1
            if sent_bits:
                response[response_offset] = (
                    (response[response_offset] >> sent_bits) << sent_bits)
                response[response_offset] |= collision_byte
        return None

    def _select_level(self, level: int, anticollision: bytes) -> int | None:
        frame = bytes([0x91 + level * 2, 0x70]) + bytes(anticollision)
        response = self._transceive(frame, timeout_ms=8.0, minimum=3)
        if response is None or len(response) < 3:
            return None
        return response[0]

    def halt_selected_tag(self) -> bool:
        self._prepare_transceive()
        self.write_register(R_ISO14443A, 0x00)
        self.modify_register(R_AUX, 0, AUX_NO_CRC_RX)
        self.clear_interrupts()
        self.direct_command(C_CLEAR_FIFO)
        self.write_fifo(b"\x50\x00")
        self.set_transmit_length(2)
        self.direct_command(C_TRANSMIT_WITH_CRC)
        flags = self.wait_for_interrupt(IRQ_TX_END, 3.0)
        self.transport.sleep(0.001)
        return bool(flags & IRQ_TX_END)

    def _reset_nfc_a_field(self) -> None:
        try:
            self.direct_command(C_STOP_ALL)
            self.write_register(R_OP_CONTROL, OP_OSC)
            self.transport.sleep(0.006)
            self.configure_nfc_a()
        except Exception:
            pass

    def poll_nfc_a(self, deep: bool = True, halt: bool = True) -> dict | None:
        atqa = self._request_wakeup()
        if not atqa:
            return None
        uid = bytearray()
        sak = 0
        for level in (1, 2, 3):
            anticollision = self._anticollision_level(level)
            if anticollision is None or len(anticollision) != 5:
                self._reset_nfc_a_field()
                return None
            if _xor(anticollision) != 0:
                self._reset_nfc_a_field()
                return None
            cascade = anticollision[0] == 0x88
            uid.extend(anticollision[1:4] if cascade
                       else anticollision[0:4])
            sak_value = self._select_level(level, anticollision)
            if sak_value is None:
                self._reset_nfc_a_field()
                return None
            sak = sak_value
            more = bool(sak & 0x04)
            if cascade != more:
                self._reset_nfc_a_field()
                return None
            if not more:
                break
        if len(uid) not in (4, 7, 10):
            self._reset_nfc_a_field()
            return None
        tag = {
            "schema": 1,
            "kind": "type2" if sak == 0x00 else "nfc-a",
            "type2": sak == 0x00,
            "uid": _hex_uid(uid),
            "uid_bytes": list(uid),
            "atqa": atqa.hex().upper(),
            "sak": sak,
            "type": type_name_for_sak(sak),
            "formatted": False,
            "capacity": 0,
            "pages": 0,
            "memory": "",
            "ndef": "",
            "records": [],
            "summary": "",
            "error": "",
        }
        if deep and sak == 0x00:
            try:
                self._read_type2_into(tag)
            except NfcCancelled:
                raise
            except Exception as exc:
                tag["error"] = str(exc)[:120]
        if halt:
            self.halt_selected_tag()
        return tag

    def _read_type2_block(self, page: int) -> bytes | None:
        response = self._transceive(bytes([0x30, page & 0xFF]),
                                    timeout_ms=12.0, minimum=16)
        if response is None or len(response) < 16:
            return None
        return bytes(response[:16])

    def _read_type2_into(self, tag: dict) -> None:
        block0 = self._read_type2_block(0)
        if block0 is None:
            raise NfcError("could not read Type 2 manufacturer block")
        version = self._transceive(b"\x60", timeout_ms=12.0, minimum=8)
        version = bytes(version[:8]) if version and len(version) >= 8 else None
        cc = block0[12:16]
        formatted = (cc[0] == 0xE1 and (cc[1] >> 4) >= 1
                     and 16 <= int(cc[2]) * 8 <= MAX_NDEF)
        if formatted:
            capacity = int(cc[2]) * 8
            total_pages = min(MAX_PAGES, 4 + capacity // 4)
        else:
            capacity = 0
            total_pages = 45
            if version is not None:
                total_pages = {0x0B: 45, 0x0E: 45, 0x0F: 45,
                               0x11: 135, 0x12: 135, 0x13: 231}.get(
                                   version[6], 45)
            total_pages = min(MAX_PAGES, total_pages)
        memory = bytearray(block0)
        read_error = ""
        for page in range(4, total_pages, 4):
            block = self._read_type2_block(page)
            if block is None:
                read_error = f"read failed at page {page}"
                break
            memory.extend(block)
        memory = memory[:total_pages * 4]
        if formatted and len(memory) < 16 + capacity:
            memory.extend(b"\x00" * (16 + capacity - len(memory)))
        parsed = parse_type2_memory(memory, capacity=capacity)
        tag.update({
            "formatted": formatted,
            "capacity": capacity,
            "pages": len(memory) // 4,
            "memory": bytes(memory).hex(),
            "ndef": parsed["ndef"].hex(),
            "records": parsed["records"],
            "summary": "",
            "type": _type2_type_name(capacity, version) if formatted
            else "NFC Forum Type 2 (not NDEF-formatted)",
            "error": read_error or parsed.get("ndef_error", ""),
        })
        tag["summary"] = card_summary(tag)
        if not tag["records"]:
            tag["records"] = parsed["records"]

    def write_type2_page(self, page: int, data: bytes) -> bool:
        if not 0 <= page <= MAX_PAGES:
            raise NfcError("page address out of range")
        chunk = bytes(data or b"").ljust(4, b"\x00")[:4]
        response = self._transceive(bytes([0xA2, page & 0xFF]) + chunk,
                                    timeout_ms=15.0, minimum=1)
        return bool(response and (response[0] & 0x0F) == 0x0A)

    def write_type2(self, data: bytes, start_page: int = 4,
                    stop_event=None, on_progress=None) -> int:
        payload = bytes(data or b"")
        if len(payload) % 4:
            payload += b"\x00" * (4 - len(payload) % 4)
        if not payload:
            raise NfcError("nothing to write")
        pages = len(payload) // 4
        if start_page + pages > MAX_PAGES:
            raise NfcError("image exceeds maximum Type 2 address range")
        for index in range(pages):
            if stop_event is not None and stop_event.is_set():
                raise NfcCancelled("write cancelled")
            page = start_page + index
            if not self.write_type2_page(page, payload[index * 4:(index + 1) * 4]):
                raise NfcError(f"tag rejected write at page {page}")
            if on_progress is not None:
                on_progress(index + 1, pages)
        return pages

    # -- passive target / Type 2 emulation ------------------------------
    def start_listener(self, card: dict) -> None:
        uid = bytes(int(value) & 0xFF for value in card.get("uid_bytes") or [])
        if len(uid) not in (4, 7):
            raise NfcError("emulation supports 4-byte or 7-byte NFC-A UIDs")
        try:
            atqa = bytes.fromhex(str(card.get("atqa") or "0000"))
        except ValueError as exc:
            raise NfcError("invalid ATQA in card profile") from exc
        if len(atqa) != 2:
            raise NfcError("invalid ATQA in card profile")
        sak = int(card.get("sak") or 0) & 0xFF
        self.direct_command(C_STOP_ALL)
        self.write_register(R_MODE, 0xC8)
        self.write_register(R_OP_CONTROL, 0x82)
        self.write_register(R_PASSIVE_TARGET, 0x5C)
        self.write_register(R_FIELD_THRES_ACTV, 0x13)
        self.write_register(R_FIELD_THRES_DEACTV, 0x02)
        self.write_register(R_PT_MOD, 0x5F)
        self.write_register(R_OP_CONTROL, 0x82)
        self.modify_register(R_TIMER_EMV, 0x00, 0xE0)
        self.modify_register(R_TIMER_EMV, 0x08, 0x00)
        self.write_register(R_MASK_RX_TIMER, 0x04)
        self.modify_register(R_ISO14443A, 0x00, 0xE0)
        self.write_register_b(B_EMD_SUPPRESSION, 0x40)
        self.write_register(R_ANT_TUNE_A, 0x00)
        self.write_register(R_ANT_TUNE_B, 0xFF)
        for reg in (B_OVERSHOOT1, B_OVERSHOOT2, B_UNDERSHOOT1, B_UNDERSHOOT2):
            self.write_register_b(reg, 0x00)
        aux = self.read_register(R_AUX) & 0x4F
        self.write_register(R_AUX, aux | (0x10 if len(uid) == 7 else 0x00)
                            | 0x80)
        self.transport.sleep(0.005)
        pt = bytearray(15)
        pt[0:len(uid)] = uid
        pt[10] = atqa[0]
        pt[11] = atqa[1]
        if len(uid) == 4:
            pt[12] = sak & ~0x04
        else:
            pt[12] = sak | 0x04
        pt[13] = sak & ~0x04
        pt[14] = sak & ~0x04
        self._exchange([0xA0] + list(pt))
        self.transport.sleep(0.002)
        self.write_register(R_IRQ_MASK_MAIN, 0x5F)
        self.write_register(R_IRQ_MASK_TIMER, 0xE6)
        self.write_register(R_IRQ_MASK_ERR, 0x0F)
        self.write_register(R_IRQ_MASK_TARGET, 0xEC)
        self.read_interrupts()
        self._listener_active = True
        self._listener_bitrate = None
        self._listener_state = "off"
        self._listener_enter_off()

    def _listener_enter_off(self) -> None:
        self._listener_state = "off"
        self.direct_command(C_STOP_ALL)
        self.write_register(R_MODE, 0xC8)
        self.write_register(R_OP_CONTROL, 0x82)
        self.modify_register(R_PASSIVE_TARGET, 0x00, 0x01)
        self.write_register(R_IRQ_MASK_MAIN, 0x5F)

    def _listener_enter_idle(self) -> None:
        self._listener_state = "idle"
        self.write_register(R_MODE, 0xC8)
        self.write_register(R_OP_CONTROL, 0xC2)
        self.modify_register(R_PASSIVE_TARGET, 0x00, 0x01)
        self.direct_command(C_GO_TO_SENSE)
        self.write_register(R_IRQ_MASK_MAIN, 0x5F)
        self.direct_command(C_CLEAR_FIFO)
        self.direct_command(C_UNMASK_RECEIVE_DATA)

    def _listener_enter_ready(self) -> None:
        self._listener_state = "ready"
        self.write_register(R_MODE, 0x88)
        if self._listener_bitrate is not None and self._listener_bitrate <= 2:
            br = (self._listener_bitrate << 4) | self._listener_bitrate
            self.write_register(R_BIT_RATE, br)
        self.modify_register(R_PASSIVE_TARGET, 0x00, 0x01)
        self.write_register(R_IRQ_MASK_MAIN, 0x5F)
        self.direct_command(C_CLEAR_FIFO)
        self.direct_command(C_UNMASK_RECEIVE_DATA)

    def _listener_enter_active(self) -> None:
        self._listener_state = "active"
        self.write_register(R_MODE, 0x88)
        self.write_register(R_OP_CONTROL, 0xC2)
        self.modify_register(R_PASSIVE_TARGET, 0x01, 0x00)
        self.write_register(R_IRQ_MASK_MAIN, 0xEF)
        self.direct_command(C_CLEAR_FIFO)
        self.direct_command(C_UNMASK_RECEIVE_DATA)

    def poll_listener(self, timeout_ms: float = 20.0) -> bytes | None:
        if not self._listener_active:
            return None
        deadline = time.monotonic() + max(0.0, timeout_ms) / 1000.0
        while True:
            main = self.read_register(R_IRQ_MAIN)
            timer = self.read_register(R_IRQ_TIMER)
            error = self.read_register(R_IRQ_ERR)
            target = self.read_register(R_IRQ_TARGET)
            state = self._listener_state
            if state == "off":
                if timer & 0x10:  # EON: external field detected
                    self._listener_enter_idle()
            elif state == "idle":
                if timer & 0x01:  # NFCT: bitrate recognised
                    value = self.read_register(R_NFCIP1_BIT_RATE)
                    self._listener_bitrate = min((value >> 4) & 0x03, 2)
                if timer & 0x08:  # EOF
                    self.direct_command(C_CLEAR_FIFO)
                    self.direct_command(C_UNMASK_RECEIVE_DATA)
                elif (target & IRQ_RXE_PTA) and self._listener_bitrate == 0:
                    frame = self.read_fifo(64)
                    if frame:
                        self._listener_enter_active()
                        return bytes(frame)
                    pta_state = self.read_register(R_PT_STATUS) & 0x0F
                    if pta_state > 0x01:
                        self._listener_enter_ready()
            elif state == "ready":
                if timer & 0x08:
                    self.direct_command(C_CLEAR_FIFO)
                    self.direct_command(C_UNMASK_RECEIVE_DATA)
                    self._listener_enter_idle()
                elif (target & IRQ_WU_A) or (target & IRQ_WU_AX):
                    self._listener_enter_active()
                elif target & IRQ_RXE_PTA:
                    self._listener_enter_active()
            else:  # active
                if timer & 0x08:
                    self._listener_enter_off()
                elif (main & 0x10) or (target & IRQ_RXE_PTA):
                    if (error & 0x80) or (error & 0x10):
                        frame = self.read_fifo(64)
                        if frame:
                            return bytes(frame)
                        self.direct_command(C_CLEAR_FIFO)
                        self.direct_command(C_UNMASK_RECEIVE_DATA)
                        self._listener_enter_idle()
                    else:
                        frame = self.read_fifo(64)
                        if frame:
                            return bytes(frame)
            if time.monotonic() >= deadline:
                return None
            self.transport.sleep(0.002)

    def send_listener_frame(self, tx: bytes, with_crc: bool = True) -> bool:
        data = bytes(tx or b"")
        if not self._listener_active or not data:
            return False
        restore_iso = None
        if not with_crc and len(data) == 5:
            restore_iso = self.read_register(R_ISO14443A)
            self.write_register(R_ISO14443A, (restore_iso & ~0x01) | 0x01)
        self.direct_command(C_CLEAR_FIFO)
        self.write_fifo(data)
        self.set_transmit_length(len(data))
        self.direct_command(C_TRANSMIT_WITH_CRC if with_crc
                            else C_TRANSMIT_WITHOUT_CRC)
        self.wait_for_interrupt(IRQ_TX_END, 40.0)
        if restore_iso is not None:
            self.write_register(R_ISO14443A, restore_iso)
        self.direct_command(C_UNMASK_RECEIVE_DATA)
        return True

    def stop_listener(self) -> None:
        if not self._listener_active:
            return
        try:
            self.direct_command(C_STOP_ALL)
            self.modify_register(R_OP_CONTROL, 0, OP_TX | OP_RX | OP_FD
                                 | OP_WAKEUP)
            self.write_register(R_MODE, 0x00)
            self.write_register32(R_IRQ_MASK_MAIN, 0xFFFFFFFF)
        finally:
            self._listener_active = False
            self._listener_state = "off"


# -- emulation responder -----------------------------------------------------


class EmulationResponder:
    """Pure ISO14443A Type 2 card response logic for listener frames."""

    def __init__(self, card: dict):
        uid = bytes(int(value) & 0xFF for value in card.get("uid_bytes") or [])
        if len(uid) not in (4, 7):
            raise NfcError("emulation needs a 4-byte or 7-byte UID")
        self.uid = uid
        self.atqa = bytes.fromhex(str(card.get("atqa") or "0000"))[:2]
        self.sak = int(card.get("sak") or 0) & 0xFF
        memory = bytes.fromhex(str(card.get("memory") or ""))
        self.memory = bytearray(memory)
        self.selected = False
        self.select_pending = False
        self.frames = 0
        self.reads = 0
        self.writes = 0
        self.selects = 0

    def _bcc(self, data: bytes) -> int:
        return _xor(data)

    def handle(self, frame: bytes) -> tuple[bytes, bool] | None:
        data = bytes(frame or b"")
        if not data:
            return None
        self.frames += 1
        cmd0 = data[0]
        cmd1 = data[1] if len(data) > 1 else 0
        if cmd0 in (0x26, 0x52):
            if self.selected:
                self.selected = False
            self.select_pending = False
            return self.atqa, False
        if cmd0 in (0x13, 0x29):
            return None
        if cmd0 == 0x93 and cmd1 == 0x20:
            self.select_pending = True
            if len(self.uid) == 4:
                payload = self.uid
            else:
                payload = b"\x88" + self.uid[:3]
            return payload + bytes([self._bcc(payload)]), False
        if cmd0 == 0x93 and cmd1 == 0x70:
            self.selects += 1
            if len(self.uid) == 4:
                self.selected = True
                return bytes([self.sak & ~0x04]), True
            return bytes([self.sak | 0x04]), True
        if len(self.uid) == 7 and cmd0 == 0x95 and cmd1 == 0x20:
            payload = self.uid[3:7]
            return payload + bytes([self._bcc(payload)]), False
        if len(self.uid) == 7 and cmd0 == 0x95 and cmd1 == 0x70:
            self.selects += 1
            self.selected = True
            return bytes([self.sak & ~0x04]), True
        if cmd0 == 0x50 and cmd1 == 0x00:
            self.selected = False
            return None
        if not self.selected:
            return None
        pages = len(self.memory) // 4
        if cmd0 == 0x30 and len(data) >= 2:
            start = data[1]
            if start >= pages:
                return b"\x00", True
            self.reads += 1
            out = bytearray()
            for page in range(start, start + 4):
                if page < pages:
                    out.extend(self.memory[page * 4:page * 4 + 4])
                else:
                    out.extend(b"\x00" * 4)
            return bytes(out[:16]), True
        if cmd0 == 0x3A and len(data) >= 3 and data[1] <= data[2]:
            start, end = data[1], min(data[2], pages - 1)
            if start >= pages:
                return None
            length = min(256, (end - start + 1) * 4)
            return bytes(self.memory[start * 4:start * 4 + length]), True
        if cmd0 == 0x60 and len(data) == 1:
            capacity = max(0, pages * 4 - 16)
            size_code = {48: 0x0B, 144: 0x0F, 504: 0x11,
                         888: 0x13}.get(capacity, 0x0F)
            return bytes([0x00, 0x04, 0x04, 0x02, 0x01, 0x00,
                          size_code, 0x03]), True
        if cmd0 == 0x3C and len(data) >= 2 and data[1] == 0x00:
            return bytes(32), True
        if cmd0 == 0xA2 and len(data) == 6:
            page = data[1]
            if 4 <= page < pages:
                self.memory[page * 4:page * 4 + 4] = data[2:6]
                self.writes += 1
                return b"\x0A", True
            return b"\x00", True
        if cmd0 == 0x1B and len(data) >= 5:
            if len(self.memory) >= 180:
                return bytes(self.memory[176:178]), True
            return b"\x00\x00", True
        return b"\x00", True


# -- hardware backend --------------------------------------------------------


def _run_quiet(argv: list[str], timeout: float) -> tuple[int, str]:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              timeout=timeout, errors="replace", check=False)
        return proc.returncode, (proc.stderr or proc.stdout or "").strip()
    except FileNotFoundError:
        return 127, f"{argv[0]}: not found"
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    except OSError as exc:
        return 126, str(exc)


def ensure_spi_overlay() -> dict:
    if Path(SPI_PATH).exists():
        return {"loaded": True, "already": True, "error": ""}
    if not Path(OVERLAY_PATH).exists():
        return {"loaded": False, "already": False,
                "error": f"required overlay missing: {OVERLAY_PATH}"}
    if os.geteuid() != 0:
        return {"loaded": False, "already": False,
                "error": "loading the Cap SPI overlay requires root"}
    command = [TIMEOUT_BIN, "--signal=KILL", "5s", DROVERLAY, "-d",
               OVERLAY_DIR, OVERLAY_NAME]
    rc, text = _run_quiet(command, timeout=7.0)
    deadline = time.monotonic() + 2.0
    while not Path(SPI_PATH).exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    if Path(SPI_PATH).exists():
        return {"loaded": True, "already": False, "error": ""}
    detail = text or f"dtoverlay exit {rc}"
    return {"loaded": False, "already": False,
            "error": f"Cap SPI overlay did not create {SPI_PATH}: {detail}"}


class CapNfcBackend:
    """Real ST25R3916 backend over /dev/spidev0.2."""

    def __init__(self):
        self.driver: St25r3916 | None = None
        self.spi = None
        self._power_line = None
        self._info: dict = {}

    def _enable_power(self) -> None:
        try:
            selector = Path(EXT_USB_GPIO_FUN)
            if selector.exists():
                value = selector.read_text(encoding="ascii").strip()
                if value != "0":
                    selector.write_text("0", encoding="ascii")
        except OSError:
            pass
        cappower.enable_cap_power()
        _run_quiet(["pinctrl", "set", "26", "op", "dh"], timeout=3.0)
        try:
            from .lora import GpioLine
            self._power_line = GpioLine(GPIO_CHIP, POWER_EN_GPIO,
                                        output=True, initial=1)
        except Exception:
            self._power_line = None
        time.sleep(0.15)

    def open(self) -> dict:
        if self.driver is not None:
            return dict(self._info)
        overlay = ensure_spi_overlay()
        if not overlay["loaded"]:
            raise NfcError(overlay["error"])
        self._enable_power()
        try:
            import spidev
        except ImportError as exc:
            raise NfcError("python3-spidev is not installed") from exc
        if not Path(SPI_PATH).exists():
            raise NfcError(f"{SPI_PATH} not present; seat Cap CC1101")
        spi = spidev.SpiDev()
        try:
            spi.open(SPI_BUS, SPI_DEVICE)
            spi.mode = 1
            spi.max_speed_hz = SPI_SPEED_HZ
            spi.bits_per_word = 8
        except OSError as exc:
            try:
                spi.close()
            except Exception:
                pass
            raise NfcError(f"cannot open {SPI_PATH}: {exc}") from exc
        self.spi = spi
        transport = SpiTransport(spi)
        driver = St25r3916(transport, miso_pull_mode=3)
        try:
            chip = driver.initialize()
        except Exception:
            self.close()
            raise
        self.driver = driver
        self._info = {
            "chip": "ST25R3916",
            "identity": chip.get("identity", ""),
            "transport": f"{SPI_PATH} mode 1 @ {SPI_SPEED_HZ // 1000} kHz",
            "power": "ext_5v_out + GPIO26",
        }
        return dict(self._info)

    def close(self) -> None:
        driver, self.driver = self.driver, None
        if driver is not None:
            try:
                driver.stop()
            except Exception:
                pass
        spi, self.spi = self.spi, None
        if spi is not None:
            try:
                spi.close()
            except Exception:
                pass
        line, self._power_line = self._power_line, None
        if line is not None:
            try:
                line.close()
            except Exception:
                pass

    def poll_tag(self, deep: bool = True, halt: bool = True) -> dict | None:
        if self.driver is None:
            raise NfcError("NFC backend is not open")
        return self.driver.poll_nfc_a(deep=deep, halt=halt)

    def halt_tag(self) -> None:
        if self.driver is not None:
            try:
                self.driver.halt_selected_tag()
            except Exception:
                pass

    def write_type2(self, data: bytes, start_page: int = 4,
                    on_progress=None, stop_event=None) -> int:
        if self.driver is None:
            raise NfcError("NFC backend is not open")
        return self.driver.write_type2(data, start_page=start_page,
                                       stop_event=stop_event,
                                       on_progress=on_progress)

    def read_type2_block(self, page: int) -> bytes | None:
        if self.driver is None:
            raise NfcError("NFC backend is not open")
        return self.driver._read_type2_block(page)

    def start_listener(self, card: dict) -> None:
        if self.driver is None:
            raise NfcError("NFC backend is not open")
        self.driver.start_listener(card)

    def poll_listener(self, timeout_ms: float = 20.0) -> bytes | None:
        if self.driver is None:
            return None
        return self.driver.poll_listener(timeout_ms)

    def send_listener(self, tx: bytes, with_crc: bool = True) -> bool:
        if self.driver is None:
            return False
        return self.driver.send_listener_frame(tx, with_crc=with_crc)

    def stop_listener(self) -> None:
        if self.driver is not None:
            try:
                self.driver.stop_listener()
            except Exception:
                pass


# -- session -----------------------------------------------------------------


class NfcSession:
    """Background NFC operation with live telemetry for the UI."""

    def __init__(self, paths, backend_factory=None, log=None):
        self.paths = paths
        self._backend_factory = backend_factory or CapNfcBackend
        self.log = log
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._reset()

    def _reset(self) -> None:
        with getattr(self, "_lock", threading.RLock()):
            self.state = "idle"
            self.mode = ""
            self.stage = "ready"
            self.error = ""
            self.message = ""
            self.running = False
            self.card: dict | None = None
            self.progress = 0.0
            self.pages_written = 0
            self.pages_total = 0
            self.backend_info: dict = {}
            self.started_at = 0.0
            self.finished_at = 0.0
            self.stats = {"frames": 0, "reads": 0, "writes": 0, "selects": 0}
            self.logs: list[str] = []

    def _event(self, message: str, **fields) -> None:
        if self.log is None:
            return
        try:
            self.log.event("nfc", message, **fields)
        except Exception:
            pass

    def _log(self, line: str) -> None:
        with self._lock:
            self.logs.append(str(line))
            self.logs = self.logs[-40:]

    def _begin(self, mode: str, stage: str) -> None:
        self._reset()
        self._stop.clear()
        with self._lock:
            self.mode = mode
            self.stage = stage
            self.state = "running"
            self.running = True
            self.started_at = time.monotonic()

    def _finish(self, state: str, error: str = "", message: str = "") -> None:
        with self._lock:
            self.state = state
            self.error = error
            self.message = message or error
            self.running = False
            self.finished_at = time.monotonic()
            if state == "failed":
                self.stage = "fault"
            elif state == "cancelled":
                self.stage = "stopped"
            elif state == "empty":
                self.stage = "no tag"
            else:
                self.stage = "done"

    def _active(self) -> bool:
        with self._lock:
            return self.running

    # -- public launchers -------------------------------------------------
    def start_scan(self, timeout: float = 8.0) -> bool:
        with self._lock:
            if self.running:
                return False
        self._begin("scan", "scanning")
        self._log("$ nfc scan (NFC-A / Type 2)")
        self._thread = threading.Thread(target=self._worker_scan,
                                        args=(float(timeout),),
                                        name="cinder-nfc-scan", daemon=True)
        self._thread.start()
        return True

    def start_clone(self, card: dict, timeout: float = 12.0) -> bool:
        with self._lock:
            if self.running:
                return False
        if not card or card.get("kind") != "type2" or not card.get("memory"):
            return False
        self._begin("clone", "waiting")
        with self._lock:
            self.card = copy.deepcopy(card)
        self._log(f"$ nfc clone {card.get('uid', '?')}")
        self._thread = threading.Thread(target=self._worker_clone,
                                        args=(copy.deepcopy(card), float(timeout)),
                                        name="cinder-nfc-clone", daemon=True)
        self._thread.start()
        return True

    def start_write_ndef(self, ndef: bytes, label: str = "",
                         timeout: float = 12.0) -> bool:
        with self._lock:
            if self.running:
                return False
        self._begin("write", "waiting")
        self._log(f"$ nfc write {label or 'NDEF'} ({len(ndef)}B)")
        self._thread = threading.Thread(
            target=self._worker_write, args=(bytes(ndef), label, float(timeout)),
            name="cinder-nfc-write", daemon=True)
        self._thread.start()
        return True

    def start_emulate(self, card: dict) -> bool:
        with self._lock:
            if self.running:
                return False
        if not card or card.get("kind") != "type2" or not card.get("memory"):
            return False
        self._begin("emulate", "listening")
        with self._lock:
            self.card = copy.deepcopy(card)
        self._log(f"$ nfc emulate {card.get('uid', '?')}")
        self._thread = threading.Thread(target=self._worker_emulate,
                                        args=(copy.deepcopy(card),),
                                        name="cinder-nfc-emulate", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            if self.running and self.state == "running":
                self.stage = "stopping"

    # -- workers ----------------------------------------------------------
    def _worker_scan(self, timeout: float) -> None:
        backend = None
        try:
            backend = self._backend_factory()
            with self._lock:
                self.stage = "probing"
            info = backend.open()
            with self._lock:
                self.backend_info = dict(info or {})
            self._log(f"+ {info.get('chip', 'ST25R3916')} ready")
            deadline = time.monotonic() + max(0.5, timeout)
            while not self._stop.is_set() and time.monotonic() < deadline:
                tag = backend.poll_tag(deep=True, halt=True)
                if tag:
                    card = dict(tag)
                    with self._lock:
                        self.card = card
                        self.pages_total = int(card.get("pages") or 0)
                        self.progress = 1.0
                    self._log(f"+ {card['uid']} · {card['type']}")
                    self._event("scanned", uid=card["uid"],
                                card_type=card["type"], ok=True,
                                records=len(card.get("records") or []))
                    self._finish(
                        "done",
                        message=(card.get("summary")
                                 or f"{card['uid']} · {card['type']}"))
                    return
                self._stop.wait(0.05)
            if self._stop.is_set():
                self._finish("cancelled", message="scan stopped")
            else:
                self._finish("empty", message="no NFC-A card found")
                self._event("scanned", ok=False, error="no NFC-A card found")
        except NfcCancelled:
            self._finish("cancelled", message="scan stopped")
        except NfcError as exc:
            self._finish("failed", error=str(exc), message=str(exc))
            self._event("scanned", ok=False, error=str(exc)[:120])
        except Exception as exc:
            self._finish("failed", error=f"{type(exc).__name__}: {exc}",
                         message=str(exc))
        finally:
            if backend is not None:
                try:
                    backend.close()
                except Exception:
                    pass

    def _wait_tag(self, backend, timeout: float) -> dict | None:
        deadline = time.monotonic() + max(0.5, timeout)
        with self._lock:
            self.stage = "waiting for tag"
        while not self._stop.is_set() and time.monotonic() < deadline:
            tag = backend.poll_tag(deep=True, halt=False)
            if tag:
                return dict(tag)
            self._stop.wait(0.05)
        return None

    def _worker_clone(self, card: dict, timeout: float) -> None:
        backend = None
        try:
            backend = self._backend_factory()
            info = backend.open()
            with self._lock:
                self.backend_info = dict(info or {})
            self._log("+ place target Type 2 tag on antenna")
            tag = self._wait_tag(backend, timeout)
            if tag is None:
                if self._stop.is_set():
                    self._finish("cancelled", message="clone stopped")
                else:
                    self._finish("failed", error="no target tag detected (timeout)",
                                 message="no target tag detected")
                    self._event("cloned", ok=False, error="no target tag")
                return
            with self._lock:
                self.stage = "cloning"
            if not tag.get("type2"):
                raise NfcError(f"target is not a Type 2 card ({tag.get('type')})")
            if not tag.get("formatted"):
                raise NfcError("target tag is not NDEF-formatted")
            profile_memory = bytes.fromhex(str(card.get("memory") or ""))
            user_data = profile_memory[16:]
            if len(user_data) < 4:
                raise NfcError("saved profile has no user memory to clone")
            capacity = int(tag.get("capacity") or 0)
            if len(user_data) > capacity:
                raise NfcError(
                    f"target too small ({capacity}B; need {len(user_data)}B)")
            pages = (len(user_data) + 3) // 4
            with self._lock:
                self.pages_total = pages
                self.pages_written = 0
            self._log(f"+ target {tag['uid']} · {capacity}B · writing {pages} pages")

            def progress(done: int, total: int) -> None:
                with self._lock:
                    self.pages_written = done
                    self.pages_total = total
                    self.progress = (done / total) if total else 0.0
                self._stop.wait(0.002)

            backend.write_type2(user_data, start_page=4,
                                on_progress=progress, stop_event=self._stop)
            first = backend.read_type2_block(4)
            if first is not None and first[:min(16, len(user_data))] != user_data[:min(16, len(user_data))]:
                raise NfcError("verification failed after writing target tag")
            with self._lock:
                self.progress = 1.0
                self.pages_written = pages
            self._log(f"+ clone verified · {pages} pages")
            self._event("cloned", uid=tag["uid"], pages=pages, ok=True)
            self._finish("done", message=f"cloned {pages} pages → {tag['uid']}")
        except NfcCancelled:
            self._finish("cancelled", message="clone stopped")
        except NfcError as exc:
            self._finish("failed", error=str(exc), message=str(exc))
            self._event("cloned", ok=False, error=str(exc)[:120])
        except Exception as exc:
            self._finish("failed", error=f"{type(exc).__name__}: {exc}",
                         message=str(exc))
        finally:
            if backend is not None:
                try:
                    backend.halt_tag()
                except Exception:
                    pass
                try:
                    backend.close()
                except Exception:
                    pass

    def _worker_write(self, ndef: bytes, label: str, timeout: float) -> None:
        backend = None
        try:
            backend = self._backend_factory()
            info = backend.open()
            with self._lock:
                self.backend_info = dict(info or {})
            self._log("+ place NDEF-formatted Type 2 tag on antenna")
            tag = self._wait_tag(backend, timeout)
            if tag is None:
                if self._stop.is_set():
                    self._finish("cancelled", message="write stopped")
                else:
                    self._finish("failed", error="no target tag detected (timeout)",
                                 message="no target tag detected")
                    self._event("written", ok=False, error="no target tag")
                return
            with self._lock:
                self.stage = "writing"
            if not tag.get("type2"):
                raise NfcError(f"target is not a Type 2 card ({tag.get('type')})")
            if not tag.get("formatted"):
                raise NfcError("target tag is not NDEF-formatted")
            tlv = build_type2_tlv(ndef)
            if len(tlv) % 4:
                tlv += b"\x00" * (4 - len(tlv) % 4)
            capacity = int(tag.get("capacity") or 0)
            if len(tlv) > capacity:
                raise NfcError(
                    f"payload too large ({len(tlv)}B; tag has {capacity}B)")
            pages = len(tlv) // 4
            with self._lock:
                self.pages_total = pages
                self.pages_written = 0
            self._log(f"+ target {tag['uid']} · writing {len(tlv)}B NDEF")

            def progress(done: int, total: int) -> None:
                with self._lock:
                    self.pages_written = done
                    self.pages_total = total
                    self.progress = (done / total) if total else 0.0
                self._stop.wait(0.002)

            backend.write_type2(tlv, start_page=4,
                                on_progress=progress, stop_event=self._stop)
            first = backend.read_type2_block(4)
            if first is not None and first[:min(16, len(tlv))] != tlv[:min(16, len(tlv))]:
                raise NfcError("verification failed after writing NDEF")
            with self._lock:
                self.progress = 1.0
                self.pages_written = pages
            self._log(f"+ wrote {len(ndef)}B {label or 'NDEF'} · verified")
            self._event("written", uid=tag["uid"], pages=pages,
                        label=label[:48], ok=True)
            self._finish("done", message=f"wrote {len(tlv)}B NDEF → {tag['uid']}")
        except NfcCancelled:
            self._finish("cancelled", message="write stopped")
        except NfcError as exc:
            self._finish("failed", error=str(exc), message=str(exc))
            self._event("written", ok=False, error=str(exc)[:120])
        except Exception as exc:
            self._finish("failed", error=f"{type(exc).__name__}: {exc}",
                         message=str(exc))
        finally:
            if backend is not None:
                try:
                    backend.halt_tag()
                except Exception:
                    pass
                try:
                    backend.close()
                except Exception:
                    pass

    def _worker_emulate(self, card: dict) -> None:
        backend = None
        responder = None
        try:
            backend = self._backend_factory()
            info = backend.open()
            with self._lock:
                self.backend_info = dict(info or {})
            responder = EmulationResponder(card)
            backend.start_listener(card)
            with self._lock:
                self.stage = "emulating"
            self._log(f"+ emulating {card['uid']} · {card.get('type', 'Type 2')}")
            self._event("emulating", uid=card["uid"], ok=True)
            while not self._stop.is_set():
                frame = backend.poll_listener(20.0)
                if frame is None:
                    continue
                response = responder.handle(frame)
                if response is not None:
                    tx, with_crc = response
                    backend.send_listener(tx, with_crc=with_crc)
                with self._lock:
                    self.stats = {
                        "frames": responder.frames,
                        "reads": responder.reads,
                        "writes": responder.writes,
                        "selects": responder.selects,
                    }
                    self.progress = (responder.reads / 8.0) % 1.0
            self._log("! emulation stopped")
            self._finish("cancelled", message="emulation stopped")
        except NfcCancelled:
            self._finish("cancelled", message="emulation stopped")
        except NfcError as exc:
            self._finish("failed", error=str(exc), message=str(exc))
            self._event("emulating", ok=False, error=str(exc)[:120])
        except Exception as exc:
            self._finish("failed", error=f"{type(exc).__name__}: {exc}",
                         message=str(exc))
        finally:
            if backend is not None:
                try:
                    backend.stop_listener()
                except Exception:
                    pass
                try:
                    backend.close()
                except Exception:
                    pass

    def snapshot(self) -> dict:
        now = time.monotonic()
        with self._lock:
            started = self.started_at or now
            elapsed = ((self.finished_at or now) - started) if started else 0.0
            if not self.running and not self.finished_at and not self.started_at:
                elapsed = 0.0
            card = copy.deepcopy(self.card) if self.card else None
            return {
                "state": self.state,
                "mode": self.mode,
                "stage": self.stage,
                "error": self.error,
                "message": self.message,
                "running": self.running,
                "card": card,
                "progress": max(0.0, min(1.0, self.progress)),
                "pages_written": self.pages_written,
                "pages_total": self.pages_total,
                "backend_info": dict(self.backend_info),
                "stats": dict(self.stats),
                "elapsed": max(0.0, elapsed),
                "logs": list(self.logs)[-8:],
            }


def idle_status() -> dict:
    return {
        "state": "idle", "mode": "", "stage": "ready", "error": "",
        "message": "", "running": False, "card": None, "progress": 0.0,
        "pages_written": 0, "pages_total": 0, "backend_info": {},
        "stats": {"frames": 0, "reads": 0, "writes": 0, "selects": 0},
        "elapsed": 0.0, "logs": [],
    }
