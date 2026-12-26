"""Cap CC1101 sub-GHz capture, analysis and replay for CardputerZero.

Hardware map (from the official CardputerZero CC1101 app):

- SPI: ``/dev/spidev0.1``, mode 0, 500 kHz, kernel CS
- GDO0: GPIO15 (RX data out / TX data in)
- RF_SW0: GPIO14 (host GPIO)
- RF_SW1: CC1101 GDO2 (IOCFG2)
- Cap power: ``pinctrl`` G14/G15 alt, GPIO26 high, EXT5V LED

The radio is configured for raw ASK/OOK.  Receive timestamps come from
``gpiomon`` edge events (kernel timestamps); replay drives GDO0 with a
busy-wait loop.  This is fixed-code capture/replay plus a PWM decoder.  It
does not implement jamming, noise generation or rolling-code attacks.
"""

from __future__ import annotations

import hashlib
import json
import os
import select
import statistics
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

try:
    import spidev
except ImportError:  # host tests
    spidev = None

try:
    import numpy as np
except ImportError:  # optional; only HackRF IQ import needs it
    np = None

from . import cappower
from .capability import run, tool
from .lora import GpioLine

CAP_SPI = "/dev/spidev0.1"
GPIO_CHIP = "/dev/gpiochip0"
GDO0 = 15
RF_SW0 = 14
POWER_EN = 26
EXT5V = "/sys/class/leds/ext_5v_out/brightness"

#: Common remote-control centre frequencies.  433.92 MHz is the most common
#: fixed-code fob band; 433.0 MHz is kept for older devices.
BANDS = (315.0, 433.0, 433.42, 433.92, 868.35, 915.0)
DEFAULT_FREQ = 433.92
DEFAULT_POWER = 10

#: Long low gap that ends one OOK burst.
BURST_GAP_US = 5000
MIN_BURST_EDGES = 8
MAX_DURATIONS = 4000
# A burst is shown only when it looks like a real frame (enough bits/edges and
# length) or when the same fingerprint repeats. Ambient noise otherwise made
# the format chip cycle through PWM3/PWM5/PWM7 several times per second.
DISPLAY_MIN_BITS = 10
RECENT_BURSTS = 12
REPLACE_HOLD_S = 1.2
REARM_IGNORE_S = 12.0
MAX_TX_SECONDS = 5.0

KNOWN_VERSIONS = (0x04, 0x14, 0x20, 0x3F, 0x94, 0xBF, 0xFC)

# CC1101 registers
IOCFG2 = 0x00
IOCFG1 = 0x01
IOCFG0 = 0x02
FIFOTHR = 0x03
SYNC1 = 0x04
SYNC0 = 0x05
PKTLEN = 0x06
PKTCTRL1 = 0x07
PKTCTRL0 = 0x08
ADDR = 0x09
CHANNR = 0x0A
FSCTRL1 = 0x0B
FSCTRL0 = 0x0C
FREQ2 = 0x0D
FREQ1 = 0x0E
FREQ0 = 0x0F
MDMCFG4 = 0x10
MDMCFG3 = 0x11
MDMCFG2 = 0x12
MDMCFG1 = 0x13
MDMCFG0 = 0x14
DEVIATN = 0x15
MCSM2 = 0x16
MCSM1 = 0x17
MCSM0 = 0x18
FOCCFG = 0x19
BSCFG = 0x1A
AGCCTRL2 = 0x1B
AGCCTRL1 = 0x1C
AGCCTRL0 = 0x1D
WOREVT1 = 0x1E
WOREVT0 = 0x1F
WORCTRL = 0x20
FREND1 = 0x21
FREND0 = 0x22
FSCAL3 = 0x23
FSCAL2 = 0x24
FSCAL1 = 0x25
FSCAL0 = 0x26
RCCTRL1 = 0x27
RCCTRL0 = 0x28
FSTEST = 0x29
PTEST = 0x2A
AGCTEST = 0x2B
TEST2 = 0x2C
TEST1 = 0x2D
TEST0 = 0x2E
PARTNUM = 0x30
VERSION = 0x31
RSSI = 0x34
MARCSTATE = 0x35
PATABLE = 0x3E

CMD_SRES = 0x30
CMD_SRX = 0x34
CMD_STX = 0x35
CMD_SIDLE = 0x36

#: PA table from the official app: rows are power, columns are bands
#: (315, 433, 868, 915).
_PA_TABLE = {
    -30: (0x12, 0x12, 0x03, 0x03),
    -20: (0x0D, 0x0E, 0x0F, 0x0E),
    -15: (0x1C, 0x1D, 0x1E, 0x1E),
    -10: (0x34, 0x34, 0x27, 0x27),
    0: (0x51, 0x60, 0x50, 0x8E),
    5: (0x85, 0x84, 0x81, 0xCD),
    7: (0xCB, 0xC8, 0xCB, 0xC7),
    10: (0xC2, 0xC0, 0xC2, 0xC0),
}


class SubGhzError(RuntimeError):
    pass


@dataclass
class Capture:
    freq_mhz: float
    durations_us: list[tuple[int, float]] = field(default_factory=list)
    rssi: int | None = None
    protocol: str = ""
    bits: int = 0
    code: str = ""
    created: float = field(default_factory=time.time)
    label: str = ""
    modulation: str = "OOK"
    source: str = ""
    key_only: bool = False

    @property
    def edges(self) -> int:
        return len(self.durations_us)

    @property
    def length_us(self) -> float:
        return sum(duration for _level, duration in self.durations_us)

    @property
    def replayable(self) -> bool:
        return (not self.key_only and bool(self.durations_us)
                and self.modulation.upper() == "OOK")

    @property
    def fingerprint(self) -> str:
        digest = hashlib.sha1()
        digest.update(f"{self.freq_mhz:.3f}|{self.modulation.upper()}|".encode())
        for level, duration in self.durations_us[:MAX_DURATIONS]:
            digest.update(f"{int(level)}:{round(float(duration))};".encode())
        if not self.durations_us:
            digest.update(f"{self.bits}|{self.code}|{self.protocol}".encode())
        return digest.hexdigest()

    def summary(self) -> str:
        bits = f" · {self.bits}bit" if self.bits else ""
        code = f" · {self.code}" if self.code else ""
        return (f"{self.freq_mhz:g}MHz{bits}{code} · "
                f"{self.edges} edges · {self.length_us / 1000:.1f}ms")

    def compact_dict(self) -> dict:
        durations = ",".join(
            str(int(round(duration))) if level else str(-int(round(duration)))
            for level, duration in self.durations_us)
        return {
            "f": round(float(self.freq_mhz), 4),
            "r": self.rssi,
            "p": self.protocol,
            "b": self.bits,
            "c": self.code,
            "m": self.modulation,
            "s": self.source,
            "k": self.key_only,
            "l": self.label,
            "t": self.created,
            "d": durations,
        }

    @classmethod
    def from_compact(cls, data: dict) -> "Capture":
        durations = []
        for token in str(data.get("d", "")).split(","):
            token = token.strip()
            if not token:
                continue
            try:
                value = int(token)
            except ValueError:
                continue
            if value:
                durations.append((1 if value > 0 else 0, float(abs(value))))
        return cls(
            freq_mhz=float(data.get("f", DEFAULT_FREQ)),
            durations_us=durations[:MAX_DURATIONS],
            rssi=data.get("r"),
            protocol=str(data.get("p", "")),
            bits=int(data.get("b", 0)),
            code=str(data.get("c", "")),
            created=float(data.get("t", time.time())),
            label=str(data.get("l", "")),
            modulation=str(data.get("m", "OOK")),
            source=str(data.get("s", "")),
            key_only=bool(data.get("k", False)),
        )

    def as_dict(self) -> dict:
        return {
            "freq_mhz": round(float(self.freq_mhz), 4),
            "durations_us": [[level, round(duration, 2)]
                             for level, duration in self.durations_us],
            "rssi": self.rssi,
            "protocol": self.protocol,
            "bits": self.bits,
            "code": self.code,
            "created": self.created,
            "label": self.label,
            "modulation": self.modulation,
            "source": self.source,
            "key_only": self.key_only,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Capture":
        durations = [(int(row[0]), float(row[1]))
                     for row in data.get("durations_us", [])
                     if isinstance(row, (list, tuple)) and len(row) == 2]
        return cls(
            freq_mhz=float(data.get("freq_mhz", DEFAULT_FREQ)),
            durations_us=durations[:MAX_DURATIONS],
            rssi=data.get("rssi"),
            protocol=str(data.get("protocol", "")),
            bits=int(data.get("bits", 0)),
            code=str(data.get("code", "")),
            created=float(data.get("created", time.time())),
            label=str(data.get("label", "")),
            modulation=str(data.get("modulation", "OOK")),
            source=str(data.get("source", "")),
            key_only=bool(data.get("key_only", False)),
        )


@dataclass
class CaptureRef:
    """Where a capture lives: one JSON file or one line in a pack bundle."""
    kind: str
    path: Path
    index: int = -1


def frequency_word(freq_mhz: float) -> int:
    return int((freq_mhz * 65536.0) / 26.0) & 0xFFFFFF


def antenna_selection(freq_mhz: float) -> tuple[bool, int]:
    """Return (RF_SW0 high?, IOCFG2 value) from the official app."""
    if freq_mhz < 374.0:
        return False, 0x6F
    if freq_mhz < 650.5:
        return True, 0x2F
    return True, 0x6F


def rssi_dbm(raw: int) -> float:
    value = raw & 0xFF
    if value >= 128:
        return (value - 256) / 2.0 - 74.0
    return value / 2.0 - 74.0


def _validate_freq(freq_mhz) -> float:
    value = float(freq_mhz)
    if not (300.0 <= value <= 348.0 or 387.0 <= value <= 464.0
            or 779.0 <= value <= 928.0):
        raise SubGhzError(f"frequency {value:g} MHz is outside the CC1101 bands")
    return value


class _Power:
    """Enable the Cap CC1101 rails, matching the official app."""

    def __init__(self):
        self.previous_led: str | None = None
        self.gpio26: GpioLine | None = None
        self.enabled = False

    def _pinctrl(self, *args: str) -> bool:
        if tool("pinctrl") is None:
            return False
        rc, _out, _err = run(["pinctrl", "set", *args], timeout=4)
        return rc == 0

    def enable(self) -> None:
        if self.enabled:
            return
        self._pinctrl("14", "a5")
        self._pinctrl("15", "a5")
        self._pinctrl("26", "op", "dh")
        try:
            self.gpio26 = GpioLine(GPIO_CHIP, POWER_EN, output=True, initial=1)
        except Exception:
            self.gpio26 = None
        path = Path(EXT5V)
        try:
            self.previous_led = path.read_text(encoding="ascii").strip()
            path.write_text("1", encoding="ascii")
        except OSError:
            self.previous_led = None
        time.sleep(1.5)
        self.enabled = True

    def disable(self, keep_rails: bool = True) -> None:
        if self.gpio26 is not None:
            try:
                self.gpio26.close()
            except Exception:
                pass
            self.gpio26 = None
        # G14/G15 are the cap's RF_SW0/GDO0, not power rails; release them.
        if tool("pinctrl") is not None:
            run(["pinctrl", "set", "14", "a5"], timeout=4)
            run(["pinctrl", "set", "15", "a5"], timeout=4)
        if not keep_rails:
            if self.previous_led is not None:
                try:
                    Path(EXT5V).write_text(self.previous_led, encoding="ascii")
                except OSError:
                    pass
            if tool("pinctrl") is not None:
                run(["pinctrl", "set", "26", "ip"], timeout=4)
        self.enabled = False


class CC1101:
    """Minimal raw-OOK CC1101 driver."""

    def __init__(self, spi=None, power=None):
        self.spi = spi
        self.power = power or _Power()
        self._owns_spi = spi is None
        self.version = 0
        self.partnum = 0
        self.freq_mhz = DEFAULT_FREQ
        self.power_dbm = DEFAULT_POWER
        self._rf_sw0: GpioLine | None = None
        self._rx = False

    # ------------------------------------------------------------------
    def open(self) -> None:
        if self.spi is not None and self.version:
            return
        self.power.enable()
        if self.spi is None:
            if spidev is None:
                raise SubGhzError("python3-spidev is not installed")
            if not Path(CAP_SPI).exists():
                raise SubGhzError(f"{CAP_SPI} not present")
            spi = spidev.SpiDev()
            try:
                spi.open(0, 1)
                spi.mode = 0
                spi.max_speed_hz = 500000
                spi.bits_per_word = 8
            except OSError as exc:
                raise SubGhzError(f"cannot open {CAP_SPI}: {exc}") from exc
            self.spi = spi
            self._owns_spi = True
        self._request_rf_sw0()
        self.reset()
        self.partnum = self.read(PARTNUM)
        self.version = self.read(VERSION)
        if self.partnum != 0x00 or self.version not in KNOWN_VERSIONS:
            raise SubGhzError(
                f"CC1101 did not answer (PARTNUM=0x{self.partnum:02X}, "
                f"VERSION=0x{self.version:02X}); seat the Cap CC1101 with "
                "the device powered off")

    def close(self, keep_power: bool = True) -> None:
        try:
            if self.spi is not None and self.version:
                self.strobe(CMD_SIDLE)
                self.write(FREND0, 0x10)
        except Exception:
            pass
        if self._rf_sw0 is not None:
            try:
                self._rf_sw0.close()
            except Exception:
                pass
            self._rf_sw0 = None
        if self._owns_spi and self.spi is not None:
            try:
                self.spi.close()
            except Exception:
                pass
            self.spi = None
        self.version = 0
        self.partnum = 0
        self.power.disable(keep_rails=keep_power)

    # ------------------------------------------------------------------
    def _request_rf_sw0(self) -> None:
        try:
            self._rf_sw0 = GpioLine(GPIO_CHIP, RF_SW0, output=True, initial=0)
        except Exception:
            self._rf_sw0 = None

    def strobe(self, command: int) -> None:
        if self.spi is None:
            raise SubGhzError("SPI is not open")
        self.spi.xfer2([command])

    def read(self, address: int) -> int:
        if self.spi is None:
            raise SubGhzError("SPI is not open")
        # 0x2F-0x3D are status registers (PARTNUM, VERSION, RSSI, MARCSTATE).
        # They use the status-read command 0xC0|addr, not 0x80|addr.
        command = (0xC0 | address) if 0x2F <= address <= 0x3D else (0x80 | address)
        result = self.spi.xfer2([command, 0x00])
        return int(result[1]) if len(result) > 1 else 0

    def write(self, address: int, value: int) -> None:
        if self.spi is None:
            raise SubGhzError("SPI is not open")
        self.spi.xfer2([address & 0x3F, value & 0xFF])

    def reset(self) -> None:
        self.strobe(CMD_SRES)
        time.sleep(0.15)
        deadline = time.monotonic() + 0.3
        while time.monotonic() < deadline:
            if (self.read(MARCSTATE) & 0x1F) == 0x01:
                break
            time.sleep(0.01)

    # ------------------------------------------------------------------
    def configure(self, freq_mhz: int, power_dbm: int = DEFAULT_POWER,
                  tx: bool = False) -> None:
        freq_mhz = _validate_freq(freq_mhz)
        self.freq_mhz = freq_mhz
        self.power_dbm = power_dbm
        self.strobe(CMD_SIDLE)
        self.write(IOCFG2, antenna_selection(freq_mhz)[1])
        self.write(IOCFG1, 0x2E)
        self.write(IOCFG0, 0x0E if tx else 0x0D)
        self.write(FIFOTHR, 0x07)
        self.write(SYNC1, 0x12)
        self.write(SYNC0, 0xAD)
        self.write(PKTLEN, 0xFF)
        self.write(PKTCTRL1, 0x64)
        self.write(PKTCTRL0, 0x32)  # async serial, infinite length
        self.write(ADDR, 0x00)
        self.write(CHANNR, 0x00)
        self.write(FSCTRL1, 0x0F)
        self.write(FSCTRL0, 0x00)
        word = frequency_word(freq_mhz)
        self.write(FREQ2, (word >> 16) & 0xFF)
        self.write(FREQ1, (word >> 8) & 0xFF)
        self.write(FREQ0, word & 0xFF)
        self.write(MDMCFG4, 0xF6)  # 58 kHz RX filter, 4.8 kBaud
        self.write(MDMCFG3, 0x83)
        self.write(MDMCFG2, 0x30)  # ASK/OOK, no preamble/sync
        self.write(MDMCFG1, 0x02)
        self.write(MDMCFG0, 0xF8)
        self.write(DEVIATN, 0x40)
        self.write(MCSM2, 0x07)
        self.write(MCSM1, 0x30)  # stay in RX, idle after TX
        self.write(MCSM0, 0x14)
        self.write(FOCCFG, 0x76)
        self.write(BSCFG, 0x6C)
        self.write(AGCCTRL2, 0x03)
        self.write(AGCCTRL1, 0x40)
        self.write(AGCCTRL0, 0x91)
        self.write(WOREVT1, 0x87)
        self.write(WOREVT0, 0x6B)
        self.write(WORCTRL, 0xF8)
        self.write(FREND1, 0x56)
        self.write(FREND0, 0x10)
        self.write(FSCAL3, 0xA9)
        self.write(FSCAL2, 0x0A)
        self.write(FSCAL1, 0x20)
        self.write(FSCAL0, 0x0D)
        self.write(RCCTRL1, 0x41)
        self.write(RCCTRL0, 0x00)
        self.write(FSTEST, 0x59)
        self.write(PTEST, 0x7F)
        self.write(AGCTEST, 0x3F)
        self.write(TEST2, 0x88)
        self.write(TEST1, 0x31)
        self.write(TEST0, 0x0B)
        self.write(PATABLE, _pa_table(power_dbm, freq_mhz))
        sw0, _iocfg2 = antenna_selection(freq_mhz)
        if self._rf_sw0 is not None:
            self._rf_sw0.set(1 if sw0 else 0)

    def start_rx(self) -> None:
        self.strobe(CMD_SRX)
        self._rx = True

    def stop(self) -> None:
        self.strobe(CMD_SIDLE)
        self._rx = False

    def read_rssi(self) -> int:
        return int(round(rssi_dbm(self.read(RSSI))))

    # ------------------------------------------------------------------
    def transmit(self, durations_us: list[tuple[int, float]]) -> None:
        if not durations_us:
            raise SubGhzError("empty capture")
        total = sum(duration for _level, duration in durations_us) / 1_000_000
        if total > MAX_TX_SECONDS:
            raise SubGhzError("capture is too long to replay")
        self.configure(self.freq_mhz, self.power_dbm, tx=True)
        self.strobe(CMD_STX)
        line = GpioLine(GPIO_CHIP, GDO0, output=True, initial=0)
        try:
            start = time.perf_counter_ns()
            elapsed_ns = 0
            for level, duration_us in durations_us:
                line.set(1 if level else 0)
                elapsed_ns += max(1.0, float(duration_us)) * 1000.0
                target = start + int(elapsed_ns)
                while time.perf_counter_ns() < target:
                    pass
            line.set(0)
        finally:
            line.close()
            self.strobe(CMD_SIDLE)


def _pa_table(power_dbm: int, freq_mhz: int) -> int:
    suitable = [value for value in _PA_TABLE if value <= power_dbm]
    key = max(suitable) if suitable else min(_PA_TABLE)
    row = _PA_TABLE[key]
    index = 0 if freq_mhz < 374 else 1 if freq_mhz < 650.5 else 2 if freq_mhz < 891.5 else 3
    return row[index]


def decode_pwm(durations_us: list[tuple[int, float]]) -> tuple[str, int, str]:
    """Decode a simple fixed-code PWM burst (EV1527/Princeton style)."""
    if len(durations_us) < 8:
        return "", 0, ""
    marks = [dur for level, dur in durations_us if level == 1 and 50 <= dur <= 2000]
    lows = [dur for level, dur in durations_us if level == 0 and 50 <= dur <= 20000]
    if not marks or not lows:
        return "OOK", 0, ""
    unit = statistics.median(marks)
    if unit <= 0:
        return "OOK", 0, ""
    # Find a long sync gap, then read (mark, space) pairs.
    start = None
    for index, (level, duration) in enumerate(durations_us):
        if level == 0 and duration > max(3000.0, unit * 8):
            start = index + 1
            break
    pairs = durations_us[start:] if start is not None else durations_us
    bits = []
    index = 0
    while index + 1 < len(pairs):
        mark_level, mark = pairs[index]
        space_level, space = pairs[index + 1]
        if mark_level != 1 or space_level != 0:
            index += 1
            continue
        if not (0.4 * unit <= mark <= 2.2 * unit):
            index += 2
            continue
        bits.append(1 if space > 1.5 * unit else 0)
        index += 2
        if len(bits) >= 64:
            break
    if not bits:
        return "OOK", 0, ""
    code = f"{int(''.join(str(bit) for bit in bits), 2):0{(len(bits) + 3) // 4}X}"
    if len(bits) in (24, 28, 32):
        protocol = "EV1527"
    elif len(bits) == 12:
        protocol = "CAME/Nice"
    elif len(bits) == 10:
        protocol = "Linear"
    elif len(bits) == 9:
        protocol = "Chamberlain"
    else:
        protocol = f"PWM{len(bits)}"
    return protocol, len(bits), code


# ---------------------------------------------------------------------------
# file interop: Flipper .sub and HackRF IQ

_SUB_SUFFIXES = (".sub",)
_IQ_SUFFIXES = (".raw", ".iq", ".bin", ".complex", ".cs8")
MAX_IMPORT_BYTES = 16 * 1024 * 1024


def parse_flipper_sub(text: str, fallback_freq: float = DEFAULT_FREQ,
                      decode: bool = True) -> Capture:
    """Parse a Flipper SubGHz ``.sub`` file into a Capture."""
    fields: dict[str, str] = {}
    raw_tokens: list[str] = []
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if key == "RAW_Data":
            room = MAX_DURATIONS * 4 - len(raw_tokens)
            if room > 0:
                raw_tokens.extend(
                    value.replace(",", " ").split()[:room])
        elif key:
            fields[key] = value
    try:
        freq_hz = int(fields.get("Frequency", "0") or 0)
    except ValueError:
        freq_hz = 0
    freq = round(freq_hz / 1_000_000.0, 4) if freq_hz else float(fallback_freq)
    preset = fields.get("Preset", "")
    modulation = "FSK" if "FSK" in preset.upper() else "OOK"
    file_protocol = fields.get("Protocol", "RAW") or "RAW"
    durations: list[tuple[int, float]] = []
    for token in raw_tokens:
        try:
            value = int(token)
        except ValueError:
            continue
        if value == 0:
            continue
        durations.append((1 if value > 0 else 0, float(abs(value))))
    if durations:
        if decode:
            protocol, bits, code = decode_pwm(durations)
        else:
            protocol, bits, code = "", 0, ""
        if file_protocol.upper() not in ("RAW", ""):
            protocol = file_protocol
        return Capture(
            freq_mhz=freq, durations_us=durations[:MAX_DURATIONS],
            protocol=protocol, bits=bits, code=code,
            modulation=modulation, source="flipper",
        )
    try:
        bits = int(fields.get("Bit", "0") or 0)
    except ValueError:
        bits = 0
    key = fields.get("Key", "").replace(" ", "").replace("-", "")
    return Capture(
        freq_mhz=freq, protocol=file_protocol, bits=bits,
        code=key[-16:], modulation=modulation, source="flipper",
        key_only=True,
    )


def export_flipper_sub(capture: Capture) -> str:
    """Render a replayable capture as a Flipper RAW ``.sub`` file."""
    if not capture.replayable:
        raise SubGhzError("only raw OOK captures can be exported")
    tokens = [str(int(round(duration))) if level else str(-int(round(duration)))
              for level, duration in capture.durations_us]
    lines = [
        "Filetype: Flipper SubGhz RAW File",
        "Version: 1",
        f"Frequency: {int(round(capture.freq_mhz * 1_000_000))}",
        "Preset: FuriHalSubGhzPresetOok650Async",
        "Protocol: RAW",
    ]
    current = "RAW_Data:"
    for token in tokens:
        if len(current) + len(token) + 1 > 100:
            lines.append(current)
            current = "RAW_Data:"
        current += " " + token
    if current.strip() != "RAW_Data:":
        lines.append(current)
    return "\n".join(lines) + "\n"


def parse_hackrf_iq(data: bytes, sample_rate: float,
                    freq_mhz: float = DEFAULT_FREQ) -> Capture:
    """Demodulate an 8-bit signed IQ capture into OOK mark/space timings."""
    if np is None:
        raise SubGhzError("numpy is required for HackRF IQ import")
    if sample_rate <= 0:
        raise SubGhzError("sample rate must be positive")
    if len(data) < 4096:
        raise SubGhzError("IQ file is too short")
    raw = np.frombuffer(data[:MAX_IMPORT_BYTES], dtype=np.int8)
    if raw.size % 2:
        raw = raw[:-1]
    if raw.size < 2048:
        raise SubGhzError("IQ file is too short")
    iq = raw[0::2].astype(np.float32) + 1j * raw[1::2].astype(np.float32)
    envelope = np.abs(iq)
    # Decimate to ~200 kSa/s: OOK pulses are hundreds of microseconds, so this
    # keeps the edges while making the envelope pass cheap on the CM0.
    decimation = max(1, int(sample_rate / 200_000.0))
    if decimation > 1:
        envelope = envelope[::decimation]
        sample_rate = sample_rate / decimation
    window = max(1, int(sample_rate / 100_000.0))
    if window > 1:
        kernel = np.ones(window, dtype=np.float32) / window
        envelope = np.convolve(envelope, kernel, mode="same")
    low = float(np.percentile(envelope, 20))
    high = float(np.percentile(envelope, 80))
    if high - low < 1.0:
        raise SubGhzError("IQ file has no usable OOK envelope")
    threshold = (low + high) / 2.0
    state = envelope > threshold
    edges = np.flatnonzero(np.diff(state.astype(np.int8)) != 0) + 1
    bounds = np.concatenate(([0], edges, [state.size]))
    durations: list[tuple[int, float]] = []
    for start, end in zip(bounds[:-1], bounds[1:]):
        duration = (int(end) - int(start)) / sample_rate * 1_000_000.0
        if 20.0 <= duration <= 50_000.0:
            durations.append((1 if state[int(start)] else 0, round(duration, 1)))
    if len(durations) < MIN_BURST_EDGES:
        raise SubGhzError("no OOK burst found in IQ file")
    protocol, bits, code = decode_pwm(durations)
    return Capture(
        freq_mhz=freq_mhz, durations_us=durations[:MAX_DURATIONS],
        protocol=protocol or "OOK", bits=bits, code=code,
        modulation="OOK", source="hackrf",
    )


# ---------------------------------------------------------------------------
# capture session


class SubGhzSession:
    def __init__(self, paths, radio: CC1101 | None = None, sim: bool = False):
        self.paths = paths
        self.sim = sim
        self.radio = radio or CC1101()
        self.freq_mhz = DEFAULT_FREQ
        self.power_dbm = DEFAULT_POWER
        self.status = "idle"
        self.error = ""
        self.latest: Capture | None = None
        self.bursts = 0
        self.armed = False
        self.strong = False
        self.held_signature: tuple | None = None
        self.ignore_signature: tuple | None = None
        self.ignore_until = 0.0
        self.detected_at = 0.0
        self.revision = 0
        self.last_edge_at = 0.0
        self.recent_capture: Capture | None = None
        self.recent_at = 0.0
        self._ready = False
        self._started_at = 0.0
        self._duration = 0.0
        self._stop = threading.Event()
        self._radio_lock = threading.RLock()
        self._thread = None

    @property
    def ready(self) -> bool:
        return self._ready

    def probe(self) -> dict:
        # The CC1101 and LoRa caps share one slot.  Power the shared rail
        # first so the LoRa antenna switch at I2C 0x43 is visible and we do
        # not energize the CC1101 control lines on a LoRa cap.
        cappower.enable_cap_power()
        try:
            from .lora import Pi4ioAntenna
            if Pi4ioAntenna().present():
                self.status = "unavailable"
                self.error = ("Cap LoRa-1262 detected; power off and swap to "
                              "the Cap CC1101")
                return {"ready": False, "error": self.error,
                        "version": 0, "freq_mhz": self.freq_mhz}
        except Exception:
            pass
        try:
            self.radio.open()
            self._ready = True
            self.status = "ready"
            self.error = ""
        except Exception as exc:
            self._ready = False
            self.status = "unavailable"
            self.error = str(exc)
            try:
                self.radio.close(keep_power=True)
            except Exception:
                pass
        return {"ready": self.ready, "error": self.error,
                "version": self.radio.version if self.ready else 0,
                "freq_mhz": self.freq_mhz}

    def close(self) -> None:
        self.stop()
        self._ready = False
        try:
            self.radio.close()
        except Exception:
            pass

    def set_frequency(self, freq_mhz) -> None:
        self.freq_mhz = _validate_freq(freq_mhz)

    def start_listen(self, duration: float = 0.0) -> None:
        """Listen for OOK bursts.

        ``duration <= 0`` (the default) listens until :meth:`stop` is called;
        a positive value is a bounded session kept for tests and one-shot use.
        """
        self.stop()
        if self._thread is not None and self._thread.is_alive():
            self.error = "previous listener is still stopping"
            return
        if not self.ready:
            self.error = "probe the Cap CC1101 first"
            return
        try:
            requested = float(duration)
        except (TypeError, ValueError):
            requested = 0.0
        stop_event = threading.Event()
        self._stop = stop_event
        self.status = "listening"
        self.error = ""
        # Clearing a held result should give the operator a moment to press
        # the actual remote without the same background signal stealing the
        # screen back immediately.
        self.ignore_signature = (self.held_signature
                                 if self.latest is not None else None)
        self.ignore_until = (time.monotonic() + REARM_IGNORE_S
                             if self.ignore_signature is not None else 0.0)
        self.last_edge_at = 0.0
        self.recent_capture = None
        self.recent_at = 0.0
        self.latest = None
        self.bursts = 0
        self.armed = True
        self.strong = False
        self.held_signature = None
        self.detected_at = 0.0
        self.revision = 0
        self._started_at = time.monotonic()
        self._duration = (max(0.5, min(30.0, requested))
                          if requested > 0 else 0.0)
        self._thread = _ListenThread(self, self._duration, stop_event)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.armed = False
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.5)
            if not thread.is_alive():
                self._thread = None
        self.status = "idle"

    def snapshot(self) -> dict:
        latest = self.latest
        now = time.monotonic()
        elapsed = 0.0
        if self.status in ("listening", "detected") and self._started_at:
            elapsed = max(0.0, time.monotonic() - self._started_at)
        indefinite = self._duration <= 0
        progress = (0.0 if indefinite else
                    min(1.0, elapsed / self._duration))
        return {
            "ready": self.ready,
            "status": self.status,
            "error": self.error,
            "freq_mhz": self.freq_mhz,
            "power_dbm": self.power_dbm,
            "version": self.radio.version,
            "latest": latest.summary() if latest else "",
            "bursts": self.bursts,
            "armed": self.armed,
            "revision": self.revision,
            "activity_age": (round(now - self.last_edge_at, 2)
                             if self.last_edge_at else None),
            "recent_capture": (self.recent_capture is not None
                               and now - self.recent_at <= 10.0),
            "latest_edges": latest.edges if latest else 0,
            "latest_length": latest.length_us if latest else 0.0,
            "latest_protocol": latest.protocol if latest else "",
            "latest_bits": latest.bits if latest else 0,
            "latest_code": latest.code if latest else "",
            "latest_rssi": latest.rssi if latest else None,
            "latest_pulses": [[level, round(duration, 1)]
                              for level, duration in (latest.durations_us[-400:]
                                                      if latest else [])],
            "elapsed": round(elapsed, 1),
            "duration": round(self._duration, 1),
            "indefinite": indefinite,
            "progress": round(progress, 3),
            "rssi": getattr(self, "rssi", None),
            "edges": getattr(self, "edges", 0),
        }

    # ------------------------------------------------------------------
    def save_latest(self, label: str = "") -> Path:
        capture = self.latest
        if capture is None:
            # A signal that has not decoded yet can still be saved as a raw
            # pulse train while the reader is armed.
            if (self.recent_capture is not None
                    and time.monotonic() - self.recent_at <= 10.0):
                capture = self.recent_capture
                label = label or "raw"
            else:
                raise SubGhzError("no signal detected yet; hold the remote")
        capture.label = label
        return CaptureStore(self.paths).save(capture)

    def replay(self, capture: Capture) -> None:
        if not self.ready:
            raise SubGhzError(self.error or "CC1101 is not ready; probe the cap")
        self.stop()
        if self._thread is not None and self._thread.is_alive():
            raise SubGhzError("listener is still stopping; retry replay")
        with self._radio_lock:
            self.radio.freq_mhz = capture.freq_mhz
            self.radio.power_dbm = self.power_dbm
            self.radio.transmit(capture.durations_us)


class _ListenThread:
    """Collect gpiomon edge events and turn them into one OOK burst."""

    def __init__(self, session: SubGhzSession, duration: float,
                 stop_event: threading.Event | None = None):
        self.session = session
        try:
            duration = float(duration)
        except (TypeError, ValueError):
            duration = 0.0
        # Zero means "until stop"; positive values are a bounded session.
        self.duration = (max(0.5, min(30.0, duration))
                         if duration > 0 else 0.0)
        self.stop_event = stop_event or threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def join(self, timeout: float | None = None) -> None:
        self.thread.join(timeout)

    def is_alive(self) -> bool:
        return self.thread.is_alive()

    def _run(self) -> None:
        session = self.session
        radio = session.radio
        try:
            with session._radio_lock:
                radio.configure(session.freq_mhz, session.power_dbm)
                radio.start_rx()
                session.rssi = radio.read_rssi()
            gpiomon = tool("gpiomon")
            if gpiomon is None:
                raise SubGhzError("gpiomon is not installed")
            # No --num-events limit: listening runs until the operator stops
            # it, even through long noise bursts.
            argv = [gpiomon, "-c", "gpiochip0", "-e", "both",
                    "-E", "monotonic", "-F", "%S %e", str(GDO0)]
            proc = subprocess.Popen(argv, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, text=True,
                                    bufsize=1)
            deadline = (time.monotonic() + self.duration
                        if self.duration else None)
            burst: list[tuple[int, float]] = []
            recent: list[tuple] = []
            previous: float | None = None
            previous_level = 0
            session.edges = 0
            last_rssi = 0.0
            noise_floor: float | None = session.rssi
            peak_rssi = (session.rssi if session.rssi is not None else -120.0)
            peak_at = time.monotonic()
            try:
                while (not self.stop_event.is_set()
                       and (deadline is None or time.monotonic() < deadline)):
                    now = time.monotonic()
                    interval = 0.02 if burst else 0.1
                    if now - last_rssi >= interval:
                        last_rssi = now
                        try:
                            with session._radio_lock:
                                value = radio.read_rssi()
                            session.rssi = value
                            if not burst:
                                noise_floor = (value if noise_floor is None
                                               else 0.85 * noise_floor
                                               + 0.15 * value)
                            if now - peak_at > 1.0:
                                peak_rssi = value
                                peak_at = now
                            elif value > peak_rssi:
                                peak_rssi = value
                        except Exception:
                            pass
                    ready, _, _ = select.select([proc.stdout], [], [], 0.25)
                    if not ready:
                        continue
                    line = proc.stdout.readline()
                    if not line:
                        break
                    parts = line.split()
                    if len(parts) < 2:
                        continue
                    try:
                        stamp = float(parts[0])
                        level = 1 if parts[1] == "1" else 0
                    except ValueError:
                        continue
                    if previous is not None:
                        duration = (stamp - previous) * 1_000_000
                        if duration <= 0:
                            previous = stamp
                            previous_level = level
                            continue
                        if not burst:
                            peak_rssi = (session.rssi
                                         if session.rssi is not None else -120.0)
                        session.edges += 1
                        session.last_edge_at = time.monotonic()
                        burst.append((previous_level, round(duration, 1)))
                        if duration > BURST_GAP_US and len(burst) >= MIN_BURST_EDGES:
                            # Arm once, keep the first frame that repeats like a
                            # real remote, and hold it until the operator asks
                            # for another read.  The radio keeps listening.
                            capture = _make_capture(session, burst)
                            if peak_rssi > -120:
                                capture.rssi = int(round(peak_rssi))
                            strong = (peak_rssi >= -78 or
                                      (noise_floor is not None
                                       and peak_rssi >= noise_floor + 10))
                            if strong:
                                session.recent_capture = capture
                                session.recent_at = time.monotonic()
                            signature = _burst_signature(capture)
                            stable = _stable_burst(capture, recent, strong)
                            now = time.monotonic()
                            if _should_lock(session, signature, strong, stable,
                                            now, capture.rssi):
                                session.latest = capture
                                session.held_signature = signature
                                session.ignore_signature = None
                                session.strong = strong
                                session.detected_at = now
                                session.revision += 1
                                session.bursts += 1
                            recent.append(signature)
                            if len(recent) > RECENT_BURSTS:
                                recent.pop(0)
                            burst = []
                        if len(burst) > MAX_DURATIONS:
                            burst = burst[-MAX_DURATIONS:]
                    previous = stamp
                    previous_level = level
            finally:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.0)
                except Exception:
                    try:
                        proc.kill()
                        proc.wait(timeout=2.0)
                    except Exception:
                        pass
                try:
                    if proc.stdout is not None:
                        proc.stdout.close()
                except Exception:
                    pass
            if self.stop_event.is_set():
                session.status = "idle"
            elif session.latest is None:
                session.status = "no signal"
            elif self.duration:
                session.status = "detected"
            else:
                session.status = "listening"
        except Exception as exc:
            session.error = str(exc)
            session.status = "error"
            session.armed = False
        finally:
            try:
                with session._radio_lock:
                    radio.stop()
            except Exception:
                pass


def _burst_signature(capture: Capture) -> tuple:
    """Identity for repeat detection before timing jitter is applied."""
    return (capture.edges, capture.length_us, capture.bits,
            capture.protocol, capture.code)


def _same_frame(first: tuple, second: tuple) -> bool:
    # Remote repeats can lose or gain an edge and drift a little in timing.
    if (abs(first[0] - second[0]) > 2 or first[2] != second[2]
            or first[3] != second[3] or first[4] != second[4]):
        return False
    tolerance = max(1000.0, first[1] * 0.08, second[1] * 0.08)
    return abs(first[1] - second[1]) <= tolerance


def _stable_burst(capture: Capture, recent: list[tuple],
                  strong: bool = False) -> bool:
    """Return True when a burst is a real remote frame.

    A single strong press is accepted immediately.  Otherwise the frame must
    repeat: two sightings for a decoded code, three for an undecoded train.
    """
    if capture.edges < 12:
        return False
    if capture.bits and capture.bits < 8:
        return False
    if strong and capture.edges >= 20 and capture.length_us >= 8000:
        if capture.bits >= DISPLAY_MIN_BITS and capture.code:
            return True
        if capture.edges >= 28 and capture.length_us >= 15000:
            return True
    signature = _burst_signature(capture)
    matches = sum(1 for other in recent if _same_frame(signature, other))
    if capture.bits >= DISPLAY_MIN_BITS and capture.code:
        return matches >= 1
    return matches >= 2


def _should_lock(session, signature: tuple, strong: bool,
                 stable: bool, now: float, rssi: int | None = None) -> bool:
    """Decide whether the live view should switch to this burst.

    The reader stays live: a stronger fob press always takes over, and a
    different confirmed signal replaces a weak background result after a
    short hold.  ``r`` ignores the old code for a few seconds.
    """
    if not stable:
        return False
    ignore = getattr(session, "ignore_signature", None)
    if (ignore is not None
            and now < getattr(session, "ignore_until", 0.0)
            and _same_frame(signature, ignore)):
        return False
    if session.latest is None or session.held_signature is None:
        return True
    if _same_frame(signature, session.held_signature):
        return False
    held = (session.latest.rssi
            if getattr(session, "latest", None) is not None
            and session.latest.rssi is not None else -120)
    new = rssi if rssi is not None else -120
    if strong and new >= held + 3 and now - session.detected_at >= 0.4:
        return True
    if not session.strong and now - session.detected_at >= REPLACE_HOLD_S:
        return True
    return False


def _make_capture(session: SubGhzSession,
                  durations: list[tuple[int, float]]) -> Capture:
    protocol, bits, code = decode_pwm(durations)
    return Capture(
        freq_mhz=session.freq_mhz,
        durations_us=list(durations),
        rssi=getattr(session, "rssi", None),
        protocol=protocol,
        bits=bits,
        code=code,
    )


class CaptureStore:
    def __init__(self, paths):
        self.directory = Path(paths.data) / "subghz"

    @property
    def import_dir(self) -> Path:
        return self.directory / "import"

    @property
    def export_dir(self) -> Path:
        return self.directory / "exports"

    @property
    def packs_dir(self) -> Path:
        return self.directory / "packs"

    def _ensure(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        for path in (self.import_dir, self.export_dir, self.packs_dir):
            path.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.directory, 0o700)
        except OSError:
            pass

    def save(self, capture: Capture) -> Path:
        self._ensure()
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(capture.created))
        freq = f"{capture.freq_mhz:g}".replace(".", "_")
        path = self.directory / f"subghz-{stamp}-{freq}.json"
        suffix = 1
        while path.exists():
            path = self.directory / f"subghz-{stamp}-{freq}-{suffix}.json"
            suffix += 1
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(capture.as_dict(), indent=2) + "\n",
                       encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(path)
        return path

    def list(self) -> list[Path]:
        if not self.directory.is_dir():
            return []
        return sorted(self.directory.glob("subghz-*.json"), reverse=True)

    def load(self, path: Path) -> Capture:
        return Capture.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    def delete(self, path: Path) -> None:
        try:
            Path(path).unlink()
        except OSError as exc:
            raise SubGhzError(str(exc)) from exc

    def fingerprints(self) -> set[str]:
        found: set[str] = set()
        for _ref, capture in self.entries():
            found.add(capture.fingerprint)
        return found

    def entries(self):
        """Yield (CaptureRef, Capture) for individual files and pack bundles."""
        for path in self.list():
            try:
                yield CaptureRef("file", path), self.load(path)
            except Exception:
                continue
        if not self.packs_dir.is_dir():
            return
        for path in sorted(self.packs_dir.glob("*.jsonl")):
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    header = handle.readline()
                    if not header:
                        continue
                    for index, line in enumerate(handle):
                        try:
                            row = json.loads(line)
                            capture = (Capture.from_compact(row)
                                       if "d" in row
                                       else Capture.from_dict(row))
                            yield CaptureRef("pack", path, index), capture
                        except Exception:
                            continue
            except OSError:
                continue

    def count(self) -> int:
        return sum(1 for _ in self.entries())

    def pack_bundles(self) -> list[dict]:
        rows = []
        if not self.packs_dir.is_dir():
            return rows
        for path in sorted(self.packs_dir.glob("*.jsonl")):
            try:
                header = json.loads(path.read_text(
                    encoding="utf-8").splitlines()[0])
                if not isinstance(header, dict):
                    continue
                count = int(header.get("count", 0) or 0)
                created = float(header.get("created", 0.0) or 0.0)
            except (OSError, ValueError, TypeError):
                continue
            rows.append({
                "path": path,
                "name": str(header.get("name", path.stem)),
                "count": max(0, count),
                "created": created,
            })
        return rows

    def pack_by_name(self, name: str) -> dict | None:
        for row in self.pack_bundles():
            if row["name"] == name:
                return row
        return None

    def save_bundle(self, captures, name: str,
                    known: set[str] | None = None) -> tuple[Path | None, int, int]:
        """Write many captures as one JSONL pack; returns (path, new, dup)."""
        self._ensure()
        seen = set(known) if known is not None else self.fingerprints()
        unique: list[Capture] = []
        duplicate = 0
        for capture in captures:
            fingerprint = capture.fingerprint
            if fingerprint in seen:
                duplicate += 1
                continue
            seen.add(fingerprint)
            unique.append(capture)
        if not unique:
            return None, 0, duplicate
        stamp = time.strftime("%Y%m%d-%H%M%S")
        slug = "".join(ch if ch.isalnum() or ch in "-_" else "-"
                       for ch in name.lower())[:40].strip("-") or "pack"
        path = self.packs_dir / f"pack-{stamp}-{slug}.jsonl"
        suffix = 1
        while path.exists():
            path = self.packs_dir / f"pack-{stamp}-{slug}-{suffix}.jsonl"
            suffix += 1
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "type": "cinder-subghz-pack",
                "name": name,
                "count": len(unique),
                "created": time.time(),
            }, separators=(",", ":")) + "\n")
            for capture in unique:
                handle.write(json.dumps(capture.compact_dict(),
                                        separators=(",", ":")) + "\n")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(path)
        return path, len(unique), duplicate

    def save_bundle_bytes(self, data: bytes, name: str,
                          source_sha: str = "") -> tuple[Path | None, int, int]:
        """Install a prebuilt JSONL bundle without re-parsing its signals."""
        self._ensure()
        slug = "".join(ch if ch.isalnum() or ch in "-_" else "-"
                       for ch in name.lower())[:40].strip("-") or "pack"
        token = (source_sha or hashlib.sha256(data).hexdigest())[:12]
        path = self.packs_dir / f"pack-{token}-{slug}.jsonl"
        if path.exists():
            try:
                header = json.loads(path.read_text(
                    encoding="utf-8").splitlines()[0])
                count = int(header.get("count", 0))
            except Exception:
                count = 0
            return None, 0, count
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(path)
        try:
            header = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
            count = int(header.get("count", 0))
        except Exception:
            count = sum(1 for line in path.read_text(
                encoding="utf-8").splitlines()[1:] if line.strip())
        return path, count, 0

    def load_ref(self, ref: CaptureRef) -> Capture:
        if ref.kind == "file":
            return self.load(ref.path)
        with open(ref.path, "r", encoding="utf-8") as handle:
            handle.readline()
            for index, line in enumerate(handle):
                if index == ref.index:
                    row = json.loads(line)
                    return (Capture.from_compact(row) if "d" in row
                            else Capture.from_dict(row))
        raise SubGhzError("capture no longer exists")

    def delete_ref(self, ref: CaptureRef) -> None:
        if ref.kind == "file":
            self.delete(ref.path)
            return
        path = ref.path
        try:
            lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
            if not lines:
                path.unlink(missing_ok=True)
                return
            header = lines[0]
            keep = [line for index, line in enumerate(lines[1:])
                    if index != ref.index]
            try:
                header_data = json.loads(header)
                if isinstance(header_data, dict):
                    header_data["count"] = len(keep)
                    header = json.dumps(header_data, separators=(",", ":")) + "\n"
            except (ValueError, TypeError):
                pass
            if keep:
                tmp = path.with_suffix(".tmp")
                tmp.write_text(header + "".join(keep), encoding="utf-8")
                try:
                    os.chmod(tmp, 0o600)
                except OSError:
                    pass
                tmp.replace(path)
            else:
                path.unlink(missing_ok=True)
        except OSError as exc:
            raise SubGhzError(str(exc)) from exc

    def import_file(self, path: Path, sample_rate: float = 2_000_000.0,
                    freq_mhz: float = DEFAULT_FREQ,
                    known: set[str] | None = None) -> tuple[Path | None, str]:
        """Convert one Flipper/HackRF file, skipping duplicates."""
        source = Path(path)
        suffix = source.suffix.lower()
        try:
            if suffix in _SUB_SUFFIXES:
                if source.stat().st_size > MAX_IMPORT_BYTES:
                    return None, "too large"
                capture = parse_flipper_sub(
                    source.read_text(encoding="utf-8", errors="replace"),
                    fallback_freq=freq_mhz)
            elif suffix in _IQ_SUFFIXES:
                if source.stat().st_size > MAX_IMPORT_BYTES:
                    return None, "too large"
                capture = parse_hackrf_iq(
                    source.read_bytes(), sample_rate, freq_mhz=freq_mhz)
            else:
                return None, "unsupported"
            if not capture.label:
                capture.label = source.stem[:48]
            seen = known if known is not None else self.fingerprints()
            if capture.fingerprint in seen:
                return None, "duplicate"
            saved = self.save(capture)
            seen.add(capture.fingerprint)
            return saved, "imported"
        except (OSError, ValueError, SubGhzError) as exc:
            return None, str(exc)[:60]

    def import_directory(self, directory: Path | None = None,
                         sample_rate: float = 2_000_000.0,
                         freq_mhz: float = DEFAULT_FREQ) -> dict:
        root = Path(directory) if directory else self.import_dir
        self._ensure()
        result = {"imported": 0, "duplicate": 0, "failed": 0, "seen": 0}
        if not root.is_dir():
            return result
        known = self.fingerprints()
        candidates = sorted(
            path for path in root.rglob("*")
            if path.is_file() and path.suffix.lower() in _SUB_SUFFIXES + _IQ_SUFFIXES)
        for path in candidates:
            result["seen"] += 1
            _saved, status = self.import_file(
                path, sample_rate=sample_rate, freq_mhz=freq_mhz, known=known)
            if status == "imported":
                result["imported"] += 1
            elif status == "duplicate":
                result["duplicate"] += 1
            else:
                result["failed"] += 1
        return result

    def export_sub(self, capture: Capture) -> Path:
        text = export_flipper_sub(capture)
        self._ensure()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        freq = f"{capture.freq_mhz:g}".replace(".", "_")
        path = self.export_dir / f"subghz-{freq}-{stamp}.sub"
        path.write_text(text, encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return path


def capability() -> tuple[str, str]:
    if spidev is None:
        return "degraded", "python3-spidev is not installed"
    if not Path(CAP_SPI).exists():
        return "degraded", f"{CAP_SPI} is not present"
    if tool("gpiomon") is None:
        return "degraded", "gpiomon is not installed"
    return "ready", "Cap CC1101 raw OOK capture and replay"


def short_status() -> str:
    return "CC1101"
