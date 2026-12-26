"""Cap LoRa-1262: SX1262 radio, APRS beacons and CINDER text messages.

The Cap LoRa-1262 contains an SX1262 on ``/dev/spidev0.1``.  Reset, BUSY and
IRQ are GPIO 26/22/23 on ``gpiochip0``; the antenna switch is a
PI4IOE5V6408 at I2C address ``0x43`` on ``/dev/i2c-1``.  The accessory is
powered through the EXT 5 V rail.  The module is receive-safe to start; every
transmit is an explicit active action in the UI.

Only the 868-923 MHz part of the radio's range is exposed.  APRS is normally
144.390 MHz in North America, so this module sends APRS over LoRa using the
regional 868/915 MHz centre frequencies, not FM APRS.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import datetime as dt
import json
import os
import threading
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from . import aprs, cappower

try:
    import spidev
except ImportError:  # host tests and non-CardputerZero use
    spidev = None

try:
    import smbus2
except ImportError:
    smbus2 = None


class LoraError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# regions


@dataclass(frozen=True)
class Region:
    code: str
    label: str
    lower_khz: int
    upper_khz: int
    power_dbm: int = 22
    duty_permille: int = 1000
    bandwidth_khz: float = 125
    comment: str = ""

    @property
    def usable_lower(self) -> int:
        return max(self.lower_khz, 868000)

    @property
    def usable_upper(self) -> int:
        return min(self.upper_khz, 923000)

    @property
    def center_khz(self) -> int:
        return (self.usable_lower + self.usable_upper) // 2

    @property
    def fits(self) -> bool:
        half = int(self.bandwidth_khz * 500)
        return (self.center_khz * 1000 - half >= self.usable_lower * 1000
                and self.center_khz * 1000 + half <= self.usable_upper * 1000)

    @property
    def mhz(self) -> str:
        return f"{self.center_khz / 1000:.3f}"

    def contains(self, khz: int) -> bool:
        half = int(self.bandwidth_khz // 2)
        return self.usable_lower + half <= khz <= self.usable_upper - half


REGIONS: tuple[Region, ...] = (
    Region("US", "United States 902-928", 902000, 928000, 22),
    Region("ANZ", "Australia / NZ 915-928", 915000, 928000, 22),
    Region("EU_868", "Europe 869.4-869.65", 869400, 869650, 22, 100),
    Region("EU_N_868", "Europe N 869.4-869.65", 869400, 869650, 22, 100, 62.5),
    Region("RU", "Russia 868.7-869.2", 868700, 869200, 20),
    Region("BR_902", "Brazil 902-907.5", 902000, 907500, 22),
    Region("JP", "Japan 920.5-923.5", 920500, 923500, 13),
    Region("KR", "Korea 920-923", 920000, 923000, 20),
    Region("TW", "Taiwan 920-925", 920000, 925000, 20),
    Region("SG_923", "Singapore 917-925", 917000, 925000, 20),
    Region("MY_919", "Malaysia 919-924", 919000, 924000, 20),
    Region("PH_915", "Philippines 915-918", 915000, 918000, 20),
    Region("PH_868", "Philippines 868-869.4", 868000, 869400, 14),
    Region("TH", "Thailand 920-925", 920000, 925000, 20, 100),
)

REGION_BY_CODE = {region.code: region for region in REGIONS}


def region_for(code: str) -> Region:
    return REGION_BY_CODE.get((code or "").upper(), REGIONS[0])


# ---------------------------------------------------------------------------
# settings


@dataclass
class LoraSettings:
    region: str = "US"
    frequency_khz: int = 0
    callsign: str = "N0CALL"
    ssid: int = 0
    power_dbm: int = 0
    spreading_factor: int = 12
    bandwidth_khz: float = 125
    coding_rate: int = 1
    path: str = "WIDE1-1"
    beacon_minutes: int = 10
    auto_beacon: bool = False
    comment: str = "CINDER"

    @property
    def profile(self) -> Region:
        return region_for(self.region)

    @property
    def frequency(self) -> int:
        if self.frequency_khz and self.profile.contains(self.frequency_khz):
            return self.frequency_khz
        return self.profile.center_khz

    @property
    def bandwidth(self) -> float:
        if (not self.bandwidth_khz or self.bandwidth_khz == 125) and \
                self.profile.bandwidth_khz != 125:
            return self.profile.bandwidth_khz
        return float(self.bandwidth_khz or self.profile.bandwidth_khz)

    @property
    def tx_power(self) -> int:
        if self.power_dbm:
            return max(-9, min(22, self.power_dbm))
        return max(-9, min(22, self.profile.power_dbm))

    @property
    def source(self) -> str:
        call = (self.callsign or "N0CALL").upper().strip()
        if "-" in call:
            call = call.split("-")[0]
        call = call[:6] or "N0CALL"
        return f"{call}-{self.ssid}" if self.ssid else call

    @property
    def path_list(self) -> list[str]:
        return [item.strip() for item in (self.path or "").split(",") if item.strip()]

    def as_dict(self) -> dict:
        return {
            "region": self.region,
            "frequency_khz": self.frequency_khz,
            "callsign": self.callsign,
            "ssid": self.ssid,
            "power_dbm": self.power_dbm,
            "spreading_factor": self.spreading_factor,
            "bandwidth_khz": self.bandwidth_khz,
            "coding_rate": self.coding_rate,
            "path": self.path,
            "beacon_minutes": self.beacon_minutes,
            "auto_beacon": self.auto_beacon,
            "comment": self.comment,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "LoraSettings":
        settings = cls()
        for key in settings.as_dict():
            if key in data:
                setattr(settings, key, data[key])
        if not isinstance(settings.region, str) or settings.region not in REGION_BY_CODE:
            settings.region = "US"
        if not isinstance(settings.callsign, str):
            settings.callsign = "N0CALL"
        if not isinstance(settings.path, str):
            settings.path = "WIDE1-1"
        if not isinstance(settings.comment, str):
            settings.comment = "CINDER"
        if not isinstance(settings.auto_beacon, bool):
            settings.auto_beacon = False
        for name, low, high in (
                ("ssid", 0, 15), ("power_dbm", -9, 22),
                ("spreading_factor", 5, 12), ("coding_rate", 1, 4),
                ("beacon_minutes", 1, 120)):
            try:
                value = int(getattr(settings, name))
            except (TypeError, ValueError):
                value = getattr(LoraSettings(), name)
            setattr(settings, name, max(low, min(high, value)))
        try:
            bandwidth = float(settings.bandwidth_khz)
        except (TypeError, ValueError):
            bandwidth = 125.0
        settings.bandwidth_khz = bandwidth if bandwidth in (62.5, 125, 250, 500) else 125
        try:
            settings.frequency_khz = int(settings.frequency_khz or 0)
        except (TypeError, ValueError):
            settings.frequency_khz = 0
        return settings


def settings_path(paths) -> Path:
    return Path(paths.data) / "lora" / "settings.json"


def load_settings(paths) -> LoraSettings:
    try:
        data = json.loads(settings_path(paths).read_text(encoding="utf-8"))
        return LoraSettings.from_dict(data if isinstance(data, dict) else {})
    except (OSError, ValueError):
        return LoraSettings()


def save_settings(paths, settings: LoraSettings) -> Path:
    target = settings_path(paths)
    try:
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, name = tempfile.mkstemp(prefix=".lora-", suffix=".tmp",
                                    dir=str(target.parent))
        tmp = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(settings.as_dict(), indent=2) + "\n")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, target)
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
    except OSError:
        pass
    return target


# ---------------------------------------------------------------------------
# GPIO via libgpiod v2


class GpioLine:
    def __init__(self, chip: str, line: int, *, output: bool = False,
                 initial: int = 0, consumer: str = "cinder-lora"):
        self.chip = chip
        self.line = line
        self.output = output
        library = ctypes.util.find_library("gpiod") or "libgpiod.so.3"
        self._lib = ctypes.CDLL(library, use_errno=True)
        if not hasattr(self._lib, "gpiod_line_settings_new"):
            raise LoraError("libgpiod v2 is required for the LoRa GPIO lines")
        self._chip = None
        self._request = None
        self._open(initial, consumer)

    def _open(self, initial: int, consumer: str) -> None:
        lib = self._lib
        lib.gpiod_chip_open.argtypes = [ctypes.c_char_p]
        lib.gpiod_chip_open.restype = ctypes.c_void_p
        lib.gpiod_line_settings_new.restype = ctypes.c_void_p
        lib.gpiod_line_settings_set_direction.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.gpiod_line_settings_set_output_value.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.gpiod_line_config_new.restype = ctypes.c_void_p
        lib.gpiod_line_config_add_line_settings.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint),
            ctypes.c_size_t, ctypes.c_void_p]
        lib.gpiod_request_config_new.restype = ctypes.c_void_p
        lib.gpiod_request_config_set_consumer.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.gpiod_chip_request_lines.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        lib.gpiod_chip_request_lines.restype = ctypes.c_void_p
        lib.gpiod_line_request_set_value.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_int]
        lib.gpiod_line_request_get_value.argtypes = [
            ctypes.c_void_p, ctypes.c_uint]
        lib.gpiod_line_request_get_value.restype = ctypes.c_int
        lib.gpiod_line_request_release.argtypes = [ctypes.c_void_p]
        lib.gpiod_chip_close.argtypes = [ctypes.c_void_p]
        lib.gpiod_line_settings_free.argtypes = [ctypes.c_void_p]
        lib.gpiod_line_config_free.argtypes = [ctypes.c_void_p]
        lib.gpiod_request_config_free.argtypes = [ctypes.c_void_p]

        self._chip = lib.gpiod_chip_open(self.chip.encode())
        if not self._chip:
            raise LoraError(f"cannot open {self.chip}")
        settings = lib.gpiod_line_settings_new()
        # libgpiod v2: AS_IS=1, INPUT=2, OUTPUT=3.
        lib.gpiod_line_settings_set_direction(settings, 3 if self.output else 2)
        if self.output:
            lib.gpiod_line_settings_set_output_value(settings, initial)
        config = lib.gpiod_line_config_new()
        offsets = (ctypes.c_uint * 1)(self.line)
        lib.gpiod_line_config_add_line_settings(config, offsets, 1, settings)
        request = lib.gpiod_request_config_new()
        lib.gpiod_request_config_set_consumer(request, consumer.encode())
        self._request = lib.gpiod_chip_request_lines(self._chip, request, config)
        lib.gpiod_line_settings_free(settings)
        lib.gpiod_line_config_free(config)
        lib.gpiod_request_config_free(request)
        if not self._request:
            lib.gpiod_chip_close(self._chip)
            self._chip = None
            raise LoraError(f"cannot claim {self.chip} line {self.line}")

    def get(self) -> int:
        return int(self._lib.gpiod_line_request_get_value(self._request, self.line))

    def set(self, value: int) -> None:
        if not self.output:
            raise LoraError("line is not an output")
        rc = self._lib.gpiod_line_request_set_value(
            self._request, self.line, 1 if value else 0)
        if rc < 0:
            errno = ctypes.get_errno()
            raise LoraError(f"GPIO set failed: {os.strerror(errno)}")

    def close(self) -> None:
        if self._request:
            self._lib.gpiod_line_request_release(self._request)
            self._request = None
        if self._chip:
            self._lib.gpiod_chip_close(self._chip)
            self._chip = None


class GpioChip:
    def __init__(self, path: str = "/dev/gpiochip0"):
        self.path = path
        self.lines: list[GpioLine] = []

    def output(self, line: int, value: int = 0) -> GpioLine:
        found = GpioLine(self.path, line, output=True, initial=value)
        self.lines.append(found)
        return found

    def input(self, line: int) -> GpioLine:
        found = GpioLine(self.path, line, output=False)
        self.lines.append(found)
        return found

    def close(self) -> None:
        for line in reversed(self.lines):
            line.close()
        self.lines.clear()


# ---------------------------------------------------------------------------
# power and antenna


class CapPower:
    """Compatibility wrapper around the shared Cap rail controller.

    The Cap LoRa-1262 shares its EXT 5 V rail between the SX1262 and the
    GNSS receiver.  Stopping LoRa must not cut power to gpsd, so ``disable``
    only clears this instance's local flag; the rail stays on until system
    shutdown.
    """

    LEDS = cappower.LEDS

    def __init__(self):
        self.on = False

    def enable(self) -> bool:
        self.on = cappower.enable_cap_power()
        return self.on

    def disable(self) -> None:
        self.on = False


class Pi4ioAntenna:
    ADDRESS = 0x43
    BUS = 1

    def __init__(self):
        self.bus = None
        self.snapshot: dict[int, int] = {}
        self.enabled = False

    def present(self) -> bool:
        if smbus2 is None:
            return False
        try:
            bus = smbus2.SMBus(self.BUS)
            try:
                bus.read_byte_data(self.ADDRESS, 0x01)
                return True
            finally:
                bus.close()
        except OSError:
            return False

    def open(self) -> None:
        if smbus2 is None:
            raise LoraError("python3-smbus2 is not installed")
        if not self.present():
            raise LoraError(
                "Cap LoRa-1262 antenna switch not found at I2C 0x43 "
                "(seat the cap and check EXT 5 V)")
        self.bus = smbus2.SMBus(self.BUS)
        for register in (0x05, 0x03, 0x07):
            self.snapshot[register] = self.bus.read_byte_data(self.ADDRESS, register)

    def enable(self) -> None:
        if not self.bus:
            raise LoraError("antenna switch is not open")
        # Latch first, then direction, then leave high-impedance.
        for register, value in ((0x05, self.snapshot[0x05] | 0x01),
                                (0x03, self.snapshot[0x03] | 0x01),
                                (0x07, self.snapshot[0x07] & ~0x01)):
            self.bus.write_byte_data(self.ADDRESS, register, value & 0xFF)
        self.enabled = True

    def restore(self) -> None:
        if self.bus and self.snapshot:
            for register in (0x07, 0x03, 0x05):
                current = self.bus.read_byte_data(self.ADDRESS, register)
                value = (current & ~0x01) | (self.snapshot[register] & 0x01)
                if value != current:
                    self.bus.write_byte_data(self.ADDRESS, register, value & 0xFF)
        self.enabled = False

    def close(self) -> None:
        if self.bus:
            try:
                self.restore()
            except OSError:
                pass
            self.bus.close()
            self.bus = None


# ---------------------------------------------------------------------------
# SX1262


class Sx1262:
    """Minimal SX1262 LoRa driver for the Cap LoRa-1262."""

    CMD_SET_SLEEP = 0x84
    CMD_SET_STANDBY = 0x80
    CMD_SET_TX = 0x83
    CMD_SET_RX = 0x82
    CMD_SET_REGULATOR_MODE = 0x96
    CMD_CALIBRATE = 0x89
    CMD_CALIBRATE_IMAGE = 0x98
    CMD_SET_PA_CONFIG = 0x95
    CMD_SET_RX_TX_FALLBACK = 0x93
    CMD_WRITE_REGISTER = 0x0D
    CMD_READ_REGISTER = 0x1D
    CMD_WRITE_BUFFER = 0x0E
    CMD_READ_BUFFER = 0x1E
    CMD_SET_DIO_IRQ_PARAMS = 0x08
    CMD_GET_IRQ_STATUS = 0x12
    CMD_CLEAR_IRQ_STATUS = 0x02
    CMD_SET_DIO2_RF_SWITCH = 0x9D
    CMD_SET_DIO3_TCXO = 0x97
    CMD_SET_RF_FREQUENCY = 0x86
    CMD_SET_PACKET_TYPE = 0x8A
    CMD_GET_PACKET_TYPE = 0x11
    CMD_SET_TX_PARAMS = 0x8E
    CMD_SET_MODULATION_PARAMS = 0x8B
    CMD_SET_PACKET_PARAMS = 0x8C
    CMD_SET_BUFFER_BASE = 0x8F
    CMD_GET_STATUS = 0xC0
    CMD_GET_RSSI_INST = 0x15
    CMD_GET_RX_BUFFER_STATUS = 0x13
    CMD_GET_PACKET_STATUS = 0x14
    CMD_GET_DEVICE_ERRORS = 0x17
    CMD_CLEAR_DEVICE_ERRORS = 0x07

    IRQ_TX_DONE = 0x0001
    IRQ_RX_DONE = 0x0002
    IRQ_HEADER_VALID = 0x0010
    IRQ_HEADER_ERR = 0x0020
    IRQ_CRC_ERR = 0x0040
    IRQ_TIMEOUT = 0x0200

    REG_OCP = 0x08E7
    REG_SYNC_WORD = 0x0740

    def __init__(self, *, spi_path: str = "/dev/spidev0.1",
                 gpio_chip: str = "/dev/gpiochip0",
                 reset_line: int = 26, busy_line: int = 22,
                 irq_line: int = 23):
        self.spi_path = spi_path
        self.gpio_chip_path = gpio_chip
        self.reset_line = reset_line
        self.busy_line = busy_line
        self.irq_line = irq_line
        self.spi = None
        self.gpio: GpioChip | None = None
        self.reset: GpioLine | None = None
        self.busy: GpioLine | None = None
        self.irq: GpioLine | None = None
        self.power = CapPower()
        self.antenna = Pi4ioAntenna()
        self.present = False
        self.configured = False
        self.profile: Region | None = None
        self.settings: LoraSettings | None = None
        self.status_text = "closed"
        self.last_error = ""

    # -- low-level SPI -------------------------------------------------
    def _xfer(self, payload: list[int]) -> list[int]:
        if self.spi is None:
            raise LoraError("SPI is not open")
        return list(self.spi.xfer2(payload))

    def _write(self, payload: list[int]) -> None:
        self._xfer(payload)

    def read_status(self) -> int:
        result = self._xfer([self.CMD_GET_STATUS, 0x00])
        return result[1] if len(result) > 1 else 0

    def get_packet_type(self) -> int:
        result = self._xfer([self.CMD_GET_PACKET_TYPE, 0x00, 0x00])
        return result[2] if len(result) > 2 else 0

    def get_device_errors(self) -> int:
        result = self._xfer([self.CMD_GET_DEVICE_ERRORS, 0x00, 0x00, 0x00])
        return ((result[2] << 8) | result[3]) if len(result) > 3 else 0

    def clear_device_errors(self) -> None:
        self._write([self.CMD_CLEAR_DEVICE_ERRORS, 0x00, 0x00])

    def get_irq(self) -> int:
        result = self._xfer([self.CMD_GET_IRQ_STATUS, 0x00, 0x00, 0x00])
        return ((result[2] << 8) | result[3]) if len(result) > 3 else 0

    def clear_irq(self, mask: int = 0xFFFF) -> None:
        self._write([self.CMD_CLEAR_IRQ_STATUS, (mask >> 8) & 0xFF, mask & 0xFF])

    def write_register(self, address: int, data: list[int] | bytes) -> None:
        self._write([self.CMD_WRITE_REGISTER, (address >> 8) & 0xFF,
                     address & 0xFF] + list(data))

    def read_register(self, address: int, length: int) -> bytes:
        result = self._xfer([self.CMD_READ_REGISTER, (address >> 8) & 0xFF,
                             address & 0xFF, 0x00] + [0] * length)
        return bytes(result[4:4 + length])

    def write_buffer(self, offset: int, data: bytes) -> None:
        self._write([self.CMD_WRITE_BUFFER, offset & 0xFF] + list(data))

    def read_buffer(self, offset: int, length: int) -> bytes:
        result = self._xfer([self.CMD_READ_BUFFER, offset & 0xFF, 0x00]
                            + [0] * length)
        return bytes(result[3:3 + length])

    # -- GPIO / power --------------------------------------------------
    def wait_busy(self, timeout: float = 1.0) -> None:
        deadline = time.monotonic() + timeout
        while self.busy is not None and self.busy.get():
            if time.monotonic() > deadline:
                raise LoraError("SX1262 BUSY did not clear")
            time.sleep(0.002)

    def _standby(self, mode: int = 0x00) -> None:
        self._write([self.CMD_SET_STANDBY, mode])
        self.wait_busy()

    def _reset(self) -> None:
        if self.reset is None:
            raise LoraError("reset line is not open")
        self.reset.set(0)
        time.sleep(0.003)
        self.reset.set(1)
        time.sleep(0.003)
        self.wait_busy(0.5)

    def _frequency_word(self, khz: int) -> list[int]:
        value = int(khz * 1000 * (1 << 25) / 32_000_000)
        return [(value >> 24) & 0xFF, (value >> 16) & 0xFF,
                (value >> 8) & 0xFF, value & 0xFF]

    # -- public lifecycle ---------------------------------------------
    def open(self) -> None:
        if self.spi is not None or self.gpio is not None:
            self.close()
        if spidev is None:
            raise LoraError("python3-spidev is not installed")
        if not Path(self.spi_path).exists():
            raise LoraError(f"{self.spi_path} is missing")
        if not Path(self.gpio_chip_path).exists():
            raise LoraError(f"{self.gpio_chip_path} is missing")
        self.power.enable()
        try:
            self.gpio = GpioChip(self.gpio_chip_path)
            self.reset = self.gpio.output(self.reset_line, 1)
            self.busy = self.gpio.input(self.busy_line)
            self.irq = self.gpio.input(self.irq_line)
            self.spi = spidev.SpiDev()
            self.spi.open(0, 1)
            self.spi.max_speed_hz = 1_000_000
            self.spi.mode = 0
            self._reset()
            # The SX126x often ignores the first few commands after reset.
            last = None
            for _ in range(100):
                try:
                    self._standby()
                    last = None
                    break
                except LoraError as exc:
                    last = exc
                    time.sleep(0.01)
            if last is not None:
                raise LoraError(f"SX1262 did not answer: {last}")
            # A power-on reset can leave XOSC_START_ERR latched before the
            # TCXO command is sent; clear stale errors like RadioLib does.
            self.clear_device_errors()
            self._write([self.CMD_SET_PACKET_TYPE, 0x01])
            self.wait_busy()
            packet_type = self.get_packet_type()
            status = self.read_status()
            if packet_type != 0x01 or (status & 0x70) == 0:
                raise LoraError(
                    "SX1262 did not respond over SPI (check cap seating, "
                    f"status=0x{status:02X}, packet=0x{packet_type:02X})")
            self.present = True
            try:
                self.antenna.open()
                self.antenna.enable()
            except LoraError as exc:
                raise LoraError(f"SX1262 responded, but {exc}") from exc
            self.status_text = "open"
        except Exception:
            self.close()
            raise

    def configure(self, settings: LoraSettings) -> None:
        profile = settings.profile
        if not profile.fits:
            raise LoraError(f"region {profile.code} does not fit the cap")
        frequency = settings.frequency
        self._standby()
        self._write([self.CMD_SET_REGULATOR_MODE, 0x01])
        self.wait_busy()
        self.clear_device_errors()
        # DIO3 TCXO: 3.0 V with a 10 ms timeout (matches the stock cap app).
        self._write([self.CMD_SET_DIO3_TCXO, 0x06, 0x00, 0x02, 0x80])
        self.wait_busy()
        self._write([self.CMD_CALIBRATE, 0x7F])
        self.wait_busy(1.0)
        self._write([self.CMD_SET_PACKET_TYPE, 0x01])
        self.wait_busy()
        self._write([self.CMD_SET_RX_TX_FALLBACK, 0x20])
        self._write([self.CMD_SET_BUFFER_BASE, 0x00, 0x00])
        self._write([self.CMD_SET_DIO2_RF_SWITCH, 0x01])
        self._write([self.CMD_SET_RF_FREQUENCY] + self._frequency_word(frequency))
        self.wait_busy()
        if frequency >= 900000:
            calibration = [0xE1, 0xE9]
        elif frequency >= 863000:
            calibration = [0xD7, 0xDB]
        else:
            calibration = [0xE1, 0xE9]
        self._write([self.CMD_CALIBRATE_IMAGE] + calibration)
        self.wait_busy(1.0)
        # SX1262 high-power PA: +22 dBm.
        self._write([self.CMD_SET_PA_CONFIG, 0x04, 0x07, 0x00, 0x01])
        power = settings.tx_power
        self._write([self.CMD_SET_TX_PARAMS, power & 0xFF, 0x04])
        self._write([self.CMD_SET_MODULATION_PARAMS, settings.spreading_factor,
                     self._bandwidth_code(settings.bandwidth),
                     settings.coding_rate, 1 if settings.spreading_factor >= 11 else 0])
        self._packet_params(255)
        self.write_register(self.REG_SYNC_WORD, [0x34, 0x44])
        self.write_register(self.REG_OCP,
                            [max(0, min(0x38, int(140 / 2.5)))])
        mask = (self.IRQ_TX_DONE | self.IRQ_RX_DONE | self.IRQ_CRC_ERR |
                self.IRQ_TIMEOUT | self.IRQ_HEADER_ERR)
        self._write([self.CMD_SET_DIO_IRQ_PARAMS,
                     (mask >> 8) & 0xFF, mask & 0xFF,
                     (self.IRQ_RX_DONE | self.IRQ_TX_DONE) >> 8 & 0xFF,
                     (self.IRQ_RX_DONE | self.IRQ_TX_DONE) & 0xFF,
                     0x00, 0x00, 0x00, 0x00])
        self.clear_irq(0xFFFF)
        self.profile = profile
        self.settings = settings
        self.configured = True
        self.start_receive()

    @staticmethod
    def _bandwidth_code(khz: float) -> int:
        return {62.5: 0x03, 125: 0x04, 250: 0x05, 500: 0x06}.get(khz, 0x04)

    def _packet_params(self, length: int) -> None:
        self._write([self.CMD_SET_PACKET_PARAMS,
                     0x00, 20,          # preamble 20 symbols
                     0x00,              # explicit header
                     length & 0xFF,
                     0x01,              # CRC on
                     0x00])             # normal IQ
        self.wait_busy()

    def start_receive(self) -> None:
        self._standby()
        self._packet_params(255)
        self.clear_irq(0xFFFF)
        self._write([self.CMD_SET_RX, 0xFF, 0xFF, 0xFF])
        self.wait_busy()

    def send(self, payload: bytes, timeout: float = 15.0) -> float:
        if not self.configured:
            raise LoraError("radio is not configured")
        if not payload or len(payload) > 255:
            raise LoraError("LoRa payload must be 1..255 bytes")
        started = time.monotonic()
        self._standby()
        self.clear_irq(0xFFFF)
        self._packet_params(len(payload))
        self.write_buffer(0, payload)
        self._write([self.CMD_SET_TX, 0x00, 0x00, 0x00])
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            irq = self.get_irq()
            if irq & self.IRQ_TX_DONE:
                self.clear_irq(0xFFFF)
                airtime = time.monotonic() - started
                self.start_receive()
                return airtime
            if irq & (self.IRQ_CRC_ERR | self.IRQ_HEADER_ERR | self.IRQ_TIMEOUT):
                self.clear_irq(0xFFFF)
                self.start_receive()
                raise LoraError(f"transmit failed (IRQ 0x{irq:04X})")
            time.sleep(0.01)
        self.clear_irq(0xFFFF)
        self.start_receive()
        raise LoraError("transmit timed out")

    def poll(self) -> tuple[bytes, float, float] | None:
        if not self.configured:
            return None
        irq = self.get_irq()
        if not irq:
            return None
        if irq & (self.IRQ_CRC_ERR | self.IRQ_HEADER_ERR | self.IRQ_TIMEOUT):
            self.clear_irq(0xFFFF)
            self.start_receive()
            return None
        if not (irq & self.IRQ_RX_DONE):
            return None
        result = self._xfer([self.CMD_GET_RX_BUFFER_STATUS, 0x00, 0x00, 0x00])
        length = result[2] if len(result) > 2 else 0
        offset = result[3] if len(result) > 3 else 0
        payload = self.read_buffer(offset, min(length, 255)) if length else b""
        packet = self._xfer([self.CMD_GET_PACKET_STATUS, 0x00, 0x00, 0x00, 0x00])
        rssi = -packet[2] / 2 if len(packet) > 2 else 0.0
        snr_raw = packet[3] if len(packet) > 3 else 0
        snr = (snr_raw - 256 if snr_raw > 127 else snr_raw) / 4
        self.clear_irq(0xFFFF)
        self.start_receive()
        return (payload, rssi, snr) if payload else None

    def close(self) -> None:
        try:
            if self.configured:
                self._write([self.CMD_SET_SLEEP, 0x04])
        except Exception:
            pass
        self.configured = False
        self.present = False
        if self.spi is not None:
            try:
                self.spi.close()
            except OSError:
                pass
            self.spi = None
        if self.antenna is not None:
            self.antenna.close()
        if self.gpio is not None:
            self.gpio.close()
            self.gpio = None
        self.power.disable()
        self.status_text = "closed"

    def probe(self) -> dict:
        cappower.enable_cap_power()
        result = {
            "spi": Path(self.spi_path).exists(),
            "gpio": Path(self.gpio_chip_path).exists(),
            "python": spidev is not None and smbus2 is not None,
            "antenna": False,
            "power": cappower.cap_power_enabled(),
            "power_available": cappower.cap_power_status()["available"],
            "spi_path": self.spi_path,
        }
        try:
            result["antenna"] = self.antenna.present()
        except Exception:
            result["antenna"] = False
        result["ready"] = bool(result["spi"] and result["gpio"] and
                               result["python"] and result["antenna"])
        if not result["python"]:
            result["reason"] = "python3-spidev / python3-smbus2 missing"
        elif not result["spi"]:
            result["reason"] = f"{self.spi_path} missing"
        elif not result["gpio"]:
            result["reason"] = f"{self.gpio_chip_path} missing"
        elif not result["antenna"]:
            result["reason"] = "antenna switch 0x43 not detected"
        else:
            result["reason"] = "hardware probe ok"
        return result


# ---------------------------------------------------------------------------
# session


@dataclass
class LoraMessage:
    ts: float
    source: str
    text: str
    rssi: float = 0.0
    snr: float = 0.0
    kind: str = "text"
    lat: float | None = None
    lon: float | None = None

    @property
    def when(self) -> str:
        return dt.datetime.fromtimestamp(self.ts).strftime("%H:%M:%S")


class LoraSession:
    def __init__(self, paths, gps=None):
        self.paths = paths
        self.settings = load_settings(paths)
        self.radio = Sx1262()
        self.gps = gps
        self.messages: list[LoraMessage] = []
        self.error = ""
        self.rx_count = 0
        self.tx_count = 0
        self.last_rssi = 0.0
        self.last_snr = 0.0
        self.last_beacon = ""
        self._lock = threading.Lock()
        self._radio_lock = threading.RLock()
        self._stop = threading.Event()
        self._beacon_stop = threading.Event()
        self._rx_thread: threading.Thread | None = None
        self._beacon_thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._rx_thread is not None and self._rx_thread.is_alive()

    def start(self) -> tuple[bool, str]:
        if self.running:
            return True, "already running"
        try:
            with self._radio_lock:
                self.radio.open()
                self.radio.configure(self.settings)
        except Exception as exc:
            self.error = str(exc)
            try:
                self.radio.close()
            except Exception:
                pass
            return False, self.error
        stop = threading.Event()
        self._stop = stop
        self._rx_thread = threading.Thread(target=self._rx_loop, args=(stop,),
                                           name="cinder-lora-rx", daemon=True)
        self._rx_thread.start()
        if self.settings.auto_beacon:
            self.start_beacon(self.settings.beacon_minutes)
        self.error = ""
        return True, "radio open"

    def stop(self) -> None:
        self.stop_beacon()
        self._stop.set()
        thread = self._rx_thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=4)
        if self._rx_thread is thread and (thread is None or not thread.is_alive()):
            self._rx_thread = None
        self.radio.close()

    def _rx_loop(self, stop: threading.Event) -> None:
        while not stop.wait(0.15):
            try:
                with self._radio_lock:
                    result = self.radio.poll()
            except Exception as exc:
                self.error = str(exc)
                time.sleep(0.25)
                continue
            if result is None:
                continue
            payload, rssi, snr = result
            self.last_rssi, self.last_snr = rssi, snr
            self.rx_count += 1
            message = self._decode(payload, rssi, snr)
            with self._lock:
                self.messages.append(message)
                if len(self.messages) > 100:
                    del self.messages[:-100]

    def _decode(self, payload: bytes, rssi: float, snr: float) -> LoraMessage:
        now = time.time()
        try:
            frame = aprs.decode_frame(payload)
            if frame.pid == 0xF0:
                position = aprs.decode_position(frame.info)
                return LoraMessage(
                    now, frame.source, frame.text, rssi, snr, "aprs",
                    position.lat if position else None,
                    position.lon if position else None)
        except aprs.AprsError:
            pass
        text = payload.decode("utf-8", "replace")
        if text.startswith("CINDER|"):
            parts = text.split("|", 2)
            if len(parts) == 3:
                route, body = parts[1], parts[2]
                source = route.split(">", 1)[0] or "unknown"
                return LoraMessage(now, source, body, rssi, snr, "text")
        return LoraMessage(now, "raw", text, rssi, snr, "raw")

    def _payload(self, text: str, to: str | None = None) -> bytes:
        target = f">{to.strip()}" if to and to.strip() else ""
        return f"CINDER|{self.settings.source}{target}|{text}".encode(
            "utf-8", "replace")

    def send_text(self, text: str, to: str | None = None) -> float:
        text = (text or "").strip()
        if not text:
            raise LoraError("message is empty")
        payload = self._payload(text, to)
        if len(payload) > 240:
            raise LoraError("message is too long")
        with self._radio_lock:
            airtime = self.radio.send(payload)
        self.tx_count += 1
        with self._lock:
            self.messages.append(LoraMessage(
                time.time(), self.settings.source, text, 0.0, 0.0, "sent"))
        return airtime

    def _gps_fix(self):
        if self.gps is None:
            try:
                from .wardrive import GpsReader
                self.gps = GpsReader()
            except Exception:
                return None
        return self.gps.fix()

    def send_aprs(self) -> float:
        fix = self._gps_fix()
        if fix is None:
            raise LoraError("no GPS fix (gpsd or phone GPS)")
        info = aprs.encode_position(
            fix.lat, fix.lon, comment=self.settings.comment,
            altitude_m=fix.altitude or None)
        frame = aprs.encode_frame(
            self.settings.source, info, destination="APRS",
            path=self.settings.path_list)
        with self._radio_lock:
            airtime = self.radio.send(frame)
        self.tx_count += 1
        self.last_beacon = (f"{fix.lat:.5f},{fix.lon:.5f} "
                            f"{time.strftime('%H:%M:%S')}")
        return airtime

    def start_beacon(self, minutes: int | None = None) -> None:
        if minutes is not None:
            try:
                chosen = max(1, min(120, int(minutes)))
            except (TypeError, ValueError):
                chosen = self.settings.beacon_minutes
            self.settings.beacon_minutes = chosen
        if self._beacon_thread is not None and self._beacon_thread.is_alive():
            self.stop_beacon()
        interval = max(60, int(self.settings.beacon_minutes * 60))
        self.settings.auto_beacon = True
        save_settings(self.paths, self.settings)
        beacon_stop = threading.Event()
        self._beacon_stop = beacon_stop
        self._beacon_thread = threading.Thread(
            target=self._beacon_loop, args=(interval, beacon_stop,
                                           self._stop),
            name="cinder-lora-beacon", daemon=True)
        self._beacon_thread.start()

    def _beacon_loop(self, interval: int, beacon_stop: threading.Event,
                     rx_stop: threading.Event) -> None:
        while not beacon_stop.wait(interval) and not rx_stop.is_set():
            try:
                self.send_aprs()
            except Exception as exc:
                self.error = str(exc)

    def stop_beacon(self) -> None:
        self.settings.auto_beacon = False
        try:
            save_settings(self.paths, self.settings)
        except OSError:
            pass
        self._beacon_stop.set()
        thread = self._beacon_thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.5)
        if self._beacon_thread is thread and (thread is None or not thread.is_alive()):
            self._beacon_thread = None

    def status(self) -> dict:
        with self._lock:
            count = len(self.messages)
        return {
            "running": self.running,
            "configured": self.radio.configured,
            "region": self.settings.region,
            "frequency": f"{self.settings.frequency / 1000:.3f} MHz",
            "callsign": self.settings.source,
            "rx": self.rx_count,
            "tx": self.tx_count,
            "messages": count,
            "rssi": self.last_rssi,
            "snr": self.last_snr,
            "beacon": bool(self._beacon_thread and self._beacon_thread.is_alive()),
            "last_beacon": self.last_beacon,
            "error": self.error,
        }

    def lines(self) -> list[str]:
        status = self.status()
        probe = self.radio.probe()
        out = ["# LoRa / APRS", ""]
        for key in ("running", "configured", "region", "frequency", "callsign",
                    "rx", "tx", "messages", "rssi", "snr", "beacon",
                    "last_beacon", "error"):
            out.append(f"{key:<12} {status[key]}")
        out += ["", "# hardware"]
        for key in ("spi", "gpio", "python", "antenna", "power", "ready",
                    "reason"):
            out.append(f"{key:<12} {probe[key]}")
        out += ["", "# limits",
                "Cap LoRa-1262 tunes 868-923 MHz only.",
                "APRS here is a LoRa position beacon, not FM APRS.",
                "TX is +22 dBm max, SF12 / BW125 default."]
        return out


def capability() -> tuple[str, str]:
    """Return a cheap status for the dashboard without opening the radio."""
    probe = Sx1262().probe()
    if not probe["python"]:
        return "unavailable", "python3-spidev / python3-smbus2 missing"
    if not probe["spi"]:
        return "unavailable", "SPI device missing"
    if not probe["gpio"]:
        return "unavailable", "GPIO chip missing"
    if not probe["antenna"]:
        return "degraded", "cap not detected (I2C 0x43)"
    return "unverified", "SPI + antenna switch present"
