"""Read-only GPIO logic monitor and I2C inventory helpers.

A real logic analyzer needs microsecond sampling.  This module is deliberately
honest about the limits of a Linux userspace loop: it polls ``gpioget`` and is
useful for buttons, relays, slow sensors and bus-idle checks, not for decoding
a 115200-baud UART.  Nothing here writes a pin.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from dataclasses import dataclass

from .capability import run, tool

_LINE_RE = re.compile(r"^\s*line\s+(\d+):\s*(.*)$")
_CHIP_RE = re.compile(r"^(gpiochip\d+)\b")


@dataclass(frozen=True)
class PinInfo:
    """One line reported by ``gpioinfo``."""

    chip: str
    line: int
    name: str = ""
    consumer: str = ""
    direction: str = ""
    used: bool = False

    @property
    def readable(self) -> bool:
        return self.direction in ("input", "both") and not self.used

    @property
    def display(self) -> str:
        name = self.name if self.name and self.name != "unnamed" else f"GPIO {self.line}"
        if self.consumer and self.consumer not in ("unused", "-"):
            return f"{name} ({self.consumer})"
        return name

    @property
    def detail(self) -> str:
        return f"{self.chip} line {self.line}"


def parse_gpioinfo(text: str) -> list[PinInfo]:
    """Parse libgpiod v1 and v2 ``gpioinfo`` output."""
    pins: list[PinInfo] = []
    chip = ""
    for raw in text.splitlines():
        header = _CHIP_RE.match(raw.strip())
        if header is not None:
            chip = header.group(1)
            continue
        match = _LINE_RE.match(raw)
        if match is None:
            continue
        line = int(match.group(1))
        rest = match.group(2)
        quoted = re.findall(r'"([^"]*)"', rest)
        direction = next((word for word in ("input", "output", "both")
                          if re.search(rf"\b{word}\b", rest)), "")
        used = "[used]" in rest
        if quoted:
            name = quoted[0]
            consumer = quoted[1] if len(quoted) > 1 else ""
            # libgpiod v1 prints `line 17: unnamed "gpio-ir-tx" output ...`,
            # so the only quoted string is the consumer, not the name.
            if len(quoted) == 1 and re.search(r"\bunnamed\b", rest):
                name, consumer = "unnamed", quoted[0]
        else:
            tokens = rest.split()
            name = tokens[0] if tokens else ""
            consumer = tokens[1] if len(tokens) > 1 else ""
        pins.append(PinInfo(chip=chip or "gpiochip0", line=line, name=name,
                            consumer=consumer, direction=direction, used=used))
    return pins


def read_lines(chip: str, lines: list[int]) -> dict[int, int]:
    """Read several lines on one chip in a single ``gpioget`` call."""
    if not lines:
        return {}
    argv = ["gpioget", "--numeric", chip, *[str(line) for line in lines]]
    rc, out, _err = run(argv, timeout=4)
    if rc != 0:
        return {}
    values = [int(token) for token in out.split() if token in ("0", "1")]
    return {line: value for line, value in zip(lines, values)}


def auto_pin(samples: int = 6, interval: float = 0.1) -> tuple[PinInfo | None, str]:
    """Pick the readable pin with the most activity.

    If no pin changed state during the sample window, return the first
    readable pin with a ``no activity`` note so the operator still gets a live
    (flat) trace.  ``None`` means no readable pins were found at all.  The
    check is read-only and short enough to run when the screen opens.
    """
    pins, error = list_pins()
    if not pins:
        return None, error or "no readable pins"
    groups: dict[str, list[int]] = {}
    for pin in pins:
        groups.setdefault(pin.chip, []).append(pin.line)
    previous: dict[tuple[str, int], int] = {}
    edges: dict[tuple[str, int], int] = {}
    for index in range(max(1, samples)):
        for chip, lines in groups.items():
            for line, value in read_lines(chip, lines).items():
                key = (chip, line)
                if key in previous and previous[key] != value:
                    edges[key] = edges.get(key, 0) + 1
                previous[key] = value
        if index < samples - 1 and interval > 0:
            time.sleep(interval)
    active = [pin for pin in pins
              if edges.get((pin.chip, pin.line), 0) > 0]
    if not active:
        return pins[0], "no activity"
    best = max(active, key=lambda pin: edges[(pin.chip, pin.line)])
    return best, ""


def list_pins() -> tuple[list[PinInfo], str]:
    """Return unused input pins, readable first, plus an error string."""
    if tool("gpioinfo") is None:
        return [], "gpioinfo is not installed"
    rc, out, err = run(["gpioinfo"], timeout=8)
    if rc != 0:
        return [], (err or out).strip() or f"gpioinfo exit {rc}"
    pins = parse_gpioinfo(out)
    if not pins:
        return [], "gpioinfo reported no GPIO lines"
    readable = [pin for pin in pins if pin.readable]
    if not readable:
        return [], ("No unused input pins were found. The lines may be used by "
                    "the display, keyboard, IR or another driver.")
    readable.sort(key=lambda pin: (pin.chip, pin.line))
    return readable, ""

DEFAULT_CHIP = "gpiochip0"
DEFAULT_LINE = 17
DEFAULT_INTERVAL = 0.03

#: Common I2C addresses on the CardputerZero and typical breakouts.
I2C_NAMES = {
    0x1D: "ADXL345 accelerometer",
    0x3C: "SSD1306 OLED",
    0x3D: "SSD1306 OLED",
    0x43: "PI4IOE5V6408 expander",
    0x48: "ADS1115 ADC",
    0x50: "EEPROM",
    0x51: "EEPROM",
    0x57: "EEPROM",
    0x68: "RTC RX8130 / MPU-6050",
    0x69: "IMU / power monitor",
    0x76: "BME280 / BME680",
    0x77: "BME280 / BMP180",
    0x40: "INA219 / sensor",
}


def available(sim: bool = False) -> tuple[bool, str]:
    if sim:
        return True, "simulator fixtures"
    if tool("gpioget") is None:
        return False, "gpioget is not installed"
    return True, "gpioget"


@dataclass
class PinStatus:
    chip: str
    line: int
    value: int | None
    transitions: int
    hz: float
    duty: float
    samples: int
    elapsed: float
    error: str = ""


class PinMonitor:
    """Poll one GPIO line and expose a short live trace."""

    def __init__(self, chip: str = DEFAULT_CHIP, line: int = DEFAULT_LINE,
                 interval: float = DEFAULT_INTERVAL, sim: bool = False,
                 reader=None):
        self.chip = chip
        self.line = line
        self.interval = max(0.01, float(interval))
        self.sim = sim
        self.reader = reader or self._read_gpio
        self.samples: deque[tuple[float, int]] = deque(maxlen=900)
        self.edges: deque[float] = deque(maxlen=400)
        self.error = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last: int | None = None
        self._started = 0.0
        self._sim_phase = 0

    def _read_gpio(self) -> int:
        rc, out, err = run(["gpioget", "--numeric", self.chip, str(self.line)],
                           timeout=2)
        if rc != 0:
            raise RuntimeError((err or out).strip() or f"gpioget exit {rc}")
        text = out.strip().splitlines()
        if not text:
            raise RuntimeError("gpioget returned no value")
        return 1 if text[-1].strip().endswith("1") else 0

    def _sim_value(self) -> int:
        self._sim_phase += 1
        return 1 if (self._sim_phase // 7) % 2 else 0

    def probe(self) -> tuple[bool, int | str]:
        """Read the line once so an unusable pin fails immediately."""
        if self.sim:
            return True, self._sim_value()
        try:
            return True, int(self.reader())
        except (OSError, RuntimeError, ValueError) as exc:
            return False, str(exc)

    def start(self) -> tuple[bool, str]:
        ok, why = available(self.sim)
        if not ok:
            self.error = why
            return False, why
        if self._thread is not None and self._thread.is_alive():
            return True, "already running"
        self.reset()
        if not self.sim:
            ok, value = self.probe()
            if not ok:
                self.error = str(value)
                return False, self.error
            self.record(time.monotonic(), int(value))
        stop = threading.Event()
        self._stop = stop
        self._started = time.monotonic()
        self._thread = threading.Thread(target=self._loop, args=(stop,),
                                        daemon=True,
                                        name="cinder-gpio-monitor")
        self._thread.start()
        return True, f"polling {self.chip} line {self.line}"

    def running(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive())

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.5)
        if self._thread is thread and (thread is None or not thread.is_alive()):
            self._thread = None
        self._started = 0.0

    def reset(self) -> None:
        self.samples.clear()
        self.edges.clear()
        self._last = None
        self.error = ""

    def _loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            now = time.monotonic()
            try:
                value = self._sim_value() if self.sim else int(self.reader())
            except (OSError, RuntimeError, ValueError) as exc:
                self.error = str(exc)[:120]
                stop.wait(max(0.5, self.interval * 4))
                continue
            self.record(now, value)
            stop.wait(self.interval)

    def record(self, now: float, value: int) -> None:
        value = 1 if value else 0
        self.samples.append((now, value))
        if self._last is not None and value != self._last:
            self.edges.append(now)
        self._last = value

    def status(self) -> PinStatus:
        values = [value for _ts, value in self.samples]
        elapsed = (max(0.0, self.samples[-1][0] - self.samples[0][0])
                   if len(self.samples) > 1 else 0.0)
        edges = list(self.edges)
        hz = 0.0
        if len(edges) > 1 and edges[-1] > edges[0]:
            hz = (len(edges) - 1) / (edges[-1] - edges[0])
        duty = (sum(values) / len(values)) if values else 0.0
        return PinStatus(
            chip=self.chip,
            line=self.line,
            value=values[-1] if values else None,
            transitions=len(edges),
            hz=hz,
            duty=duty,
            samples=len(values),
            elapsed=elapsed,
            error=self.error,
        )

    def trace(self, width: int, window: float = 4.0) -> list[tuple[float, int]]:
        if not self.samples:
            return []
        end = self.samples[-1][0]
        start = end - max(0.5, window)
        rows = [(ts, value) for ts, value in self.samples if ts >= start]
        if len(rows) <= width:
            return rows
        step = len(rows) / width
        return [rows[min(len(rows) - 1, int(index * step))]
                for index in range(width)]


def parse_i2cdetect(text: str) -> list[tuple[int, str]]:
    """Parse ``i2cdetect -y <bus>`` output into ``(address, status)`` rows."""
    rows: list[tuple[int, str]] = []
    for line in text.splitlines():
        match = re.match(r"^([0-9a-fA-F]{2}):\s+(.*)$", line.strip())
        if match is None:
            continue
        base = int(match.group(1), 16)
        for column, token in enumerate(match.group(2).split()):
            cell = token.strip()
            if cell in ("--", "00"):
                continue
            if cell.upper() == "UU":
                rows.append((base + column, "in use"))
                continue
            try:
                address = int(cell, 16)
            except ValueError:
                continue
            rows.append((address, I2C_NAMES.get(address, "unknown")))
    return rows


def i2c_scan(bus: int = 1) -> tuple[list[tuple[int, str]], str]:
    if tool("i2cdetect") is None:
        return [], "i2cdetect is not installed"
    rc, out, err = run(["i2cdetect", "-y", str(bus)], timeout=10)
    if rc != 0:
        return [], (err or out).strip() or f"i2cdetect exit {rc}"
    return parse_i2cdetect(out), ""
