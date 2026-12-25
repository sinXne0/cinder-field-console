"""Passive RF sensor decoding through rtl_433.

RTL-SDR dongles plus ``rtl_433`` decode common 315/433/868/915 MHz devices:
weather stations, tire-pressure monitors, door/window contacts, remotes,
energy meters and more.  Cinder runs ``rtl_433 -F json``, normalises each JSON
line into a SensorReading and keeps the newest value per device.  Receive-only:
no RF is transmitted.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .. import privacy
from .capability import tool

BANDS = (
    ("433.92M", "433.92 MHz · ISM"),
    ("315M", "315 MHz · ISM"),
    ("915M", "915 MHz · ISM US"),
    ("868.3M", "868.3 MHz · ISM EU"),
)

KNOWN_FIELDS = {
    "time", "model", "id", "channel", "freq", "freq1", "freq2", "rssi",
    "snr", "noise", "mod", "protocol", "temperature_C", "humidity",
    "battery_ok", "battery_volt", "battery", "status", "code", "command",
    "seq", "button", "state", "unit", "mic", "integrity", "heartbeat",
    "tamper", "alarm",
}


class RfSensorError(RuntimeError):
    pass


@dataclass
class SensorReading:
    model: str
    id: str = ""
    channel: str = ""
    kind: str = "Sensor"
    time_text: str = ""
    freq: str = ""
    rssi: float | None = None
    snr: float | None = None
    temperature_c: float | None = None
    humidity: float | None = None
    battery_ok: bool | None = None
    code: str = ""
    command: str = ""
    received_at: float = field(default_factory=time.time)
    extras: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.time_text:
            self.time_text = time.strftime("%H:%M:%S",
                                           time.localtime(self.received_at))

    @property
    def key(self) -> tuple:
        return (self.model.lower(), str(self.id), str(self.channel))

    @property
    def display(self) -> str:
        ident = f" #{self.id}" if self.id not in ("", None) else ""
        channel = f" ch{self.channel}" if self.channel not in ("", None) else ""
        return f"{self.model}{ident}{channel}"

    @property
    def detail(self) -> str:
        bits: list[str] = []
        if self.temperature_c is not None:
            bits.append(f"{self.temperature_c:.1f}°C")
        if self.humidity is not None:
            bits.append(f"{self.humidity:.0f}%")
        if self.rssi is not None:
            bits.append(f"{self.rssi:.0f}dBm")
        if self.code:
            bits.append(f"code {self.code}")
        if self.command:
            bits.append(str(self.command))
        if not bits:
            bits.append(self.kind)
        return " · ".join(bits)

    def as_dict(self) -> dict:
        return asdict(self)


def classify_model(model: str) -> str:
    lower = str(model or "").lower()
    if any(token in lower for token in ("tpms", "tire", "tyre")):
        return "TPMS"
    if any(token in lower for token in ("weather", "acurite", "lacrosse",
                                        "ambient", "thermo", "wh31", "wh32",
                                        "bresser", "fineoffset", "oregon")):
        return "Weather"
    if any(token in lower for token in ("meter", "energy", "utility", "em100",
                                        "em200", "rtl_433")):
        return "Meter"
    if any(token in lower for token in ("remote", "button", "keyfob",
                                        "door", "window", "contact", "garage",
                                        "smoke", "security", "interlogix")):
        return "Remote"
    return "Sensor"


def _number(value) -> float | None:
    try:
        if value is None or isinstance(value, bool):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _bool(value) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    return None


def parse_payload(data: dict) -> SensorReading | None:
    if not isinstance(data, dict):
        return None
    model = str(data.get("model") or "").strip()
    if not model:
        return None
    extras = {str(key): value for key, value in data.items()
              if key not in KNOWN_FIELDS}
    # Keep a small set of common extras visible without unbounded payloads.
    if len(extras) > 12:
        extras = dict(list(extras.items())[:12])
    reading = SensorReading(
        model=model[:40],
        id=str(data.get("id", "") or ""),
        channel=str(data.get("channel", "") or ""),
        kind=classify_model(model),
        time_text=str(data.get("time") or ""),
        freq=str(data.get("freq", "") or ""),
        rssi=_number(data.get("rssi")),
        snr=_number(data.get("snr")),
        temperature_c=_number(data.get("temperature_C")),
        humidity=_number(data.get("humidity")),
        battery_ok=_bool(data.get("battery_ok")),
        code=str(data.get("code", "") or ""),
        command=str(data.get("command", "") or data.get("button", "") or ""),
        extras=extras,
    )
    privacy.register_ssid(reading.display)
    return reading


def parse_line(line: str) -> SensorReading | None:
    text = str(line or "").strip()
    if not text or not text.startswith("{"):
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return parse_payload(data)


def parse_rtl433_lines(lines) -> list[SensorReading]:
    readings: list[SensorReading] = []
    for line in lines or []:
        reading = parse_line(line)
        if reading is not None:
            readings.append(reading)
    return readings


def rtl433_argv(freq: str = "433.92M", protocols: str = "",
                timeout: int = 0) -> list[str]:
    """Build the receive-only rtl_433 JSON command line."""
    target = str(freq or "433.92M").strip()
    if not target:
        target = "433.92M"
    argv = ["rtl_433", "-f", target, "-F", "json", "-M", "time:iso",
            "-M", "level"]
    if protocols:
        argv += ["-R", str(protocols)]
    if timeout and str(timeout).isdigit() and int(timeout) > 0:
        argv += ["-T", str(int(timeout))]
    return argv


def available() -> bool:
    return tool("rtl_433") is not None


def capability() -> tuple[str, str]:
    if not available():
        return ("unavailable",
                ("rtl_433 missing; install the rtl-433 package via System → "
                 "Toolchain or apt"))
    return ("unverified",
            "rtl_433 present; passive 315/433/868/915 MHz decode")


def short_status() -> str:
    return "rtl_433" if available() else "unavailable"


class SensorSession:
    """Background rtl_433 receiver keeping the latest value per device."""

    def __init__(self, freq: str = "433.92M", protocols: str = ""):
        self.freq = str(freq or "433.92M")
        self.protocols = str(protocols or "")
        self.state = "idle"
        self.error = ""
        self.readings: dict[tuple, SensorReading] = {}
        self.history: deque[SensorReading] = deque(maxlen=500)
        self.packets = 0
        self.lines = 0
        self.messages: deque[str] = deque(maxlen=20)
        self.started_at = 0.0
        self.revision = 0
        self._lock = threading.RLock()
        self._proc = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive()
                    and self._proc is not None
                    and self._proc.poll() is None)

    def start(self, job=None) -> SensorSession:
        if self.running:
            return self
        if tool("rtl_433") is None:
            raise RfSensorError("rtl_433 is not installed")
        argv = rtl433_argv(self.freq, self.protocols)
        try:
            self._proc = subprocess.Popen(
                argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, text=True, bufsize=1,
                errors="replace", start_new_session=True,
            )
        except OSError as exc:
            self.state = "error"
            self.error = str(exc)
            raise RfSensorError(str(exc)) from exc
        if job is not None:
            job.log("$ " + " ".join(argv))
        self.state = "running"
        self.error = ""
        self.started_at = time.time()
        stop = threading.Event()
        self._stop = stop
        self._thread = threading.Thread(target=self._reader, args=(stop,),
                                        name="cinder-rf433", daemon=True)
        self._thread.start()
        return self

    def _reader(self, stop: threading.Event) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            for raw in proc.stdout:
                line = raw.rstrip("\n")
                with self._lock:
                    self.lines += 1
                if not line:
                    continue
                reading = parse_line(line)
                if reading is not None:
                    with self._lock:
                        self.packets += 1
                        self.readings[reading.key] = reading
                        self.history.append(reading)
                        self.revision += 1
                elif line.strip():
                    with self._lock:
                        self.messages.append(line.strip()[:160])
            code = proc.wait(timeout=2)
            with self._lock:
                if self.state == "running":
                    if stop.is_set() or code in (0, None):
                        self.state = "stopped"
                    else:
                        self.state = "error"
                        tail = list(self.messages)[-2:]
                        self.error = ("rtl_433 exited "
                                      f"{code}" + (": " + " | ".join(tail)
                                                   if tail else ""))
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            with self._lock:
                self.state = "error"
                self.error = str(exc)
        finally:
            try:
                if proc.stdout is not None:
                    proc.stdout.close()
            except OSError:
                pass

    def stop(self) -> None:
        stop = self._stop
        stop.set()
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                except OSError:
                    pass
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=4)
        if self._thread is thread and (thread is None or not thread.is_alive()):
            self._thread = None
        with self._lock:
            if self.state == "running":
                self.state = "stopped"

    def snapshot(self) -> dict:
        with self._lock:
            rows = sorted(self.readings.values(),
                          key=lambda row: (-row.received_at, row.display))
            return {
                "state": self.state,
                "running": self.running,
                "error": self.error,
                "freq": self.freq,
                "packets": self.packets,
                "lines": self.lines,
                "revision": self.revision,
                "elapsed": (time.time() - self.started_at
                            if self.started_at else 0.0),
                "readings": [row.as_dict() for row in rows[:80]],
                "messages": list(self.messages)[-5:],
            }


class SimSensorSession:
    """Fixture receiver for the simulator and host tests."""

    def __init__(self, freq: str = "433.92M"):
        self.freq = freq
        self.state = "running"
        self.error = ""
        self.packets = len(sim_readings())
        self.revision = 1
        self.started_at = time.time()

    @property
    def running(self) -> bool:
        return self.state == "running"

    def start(self, job=None) -> SimSensorSession:
        self.state = "running"
        return self

    def stop(self) -> None:
        self.state = "stopped"

    def snapshot(self) -> dict:
        return {
            "state": self.state, "running": self.running, "error": "",
            "freq": self.freq, "packets": self.packets, "lines": 0,
            "revision": self.revision,
            "elapsed": time.time() - self.started_at,
            "readings": [row.as_dict() for row in sim_readings()],
            "messages": [],
        }


def sim_readings() -> list[SensorReading]:
    samples = [
        {"model": "Acurite-986", "id": 1234, "channel": "A", "freq": "433.92",
         "rssi": -63.2, "snr": 18.4, "temperature_C": 21.4,
         "humidity": 47, "battery_ok": 1, "time": time.strftime("%H:%M:%S")},
        {"model": "Fineoffset-WH24", "id": 77, "channel": "1",
         "freq": "433.92", "rssi": -71.0, "temperature_C": 19.8,
         "humidity": 52, "battery_ok": 1, "time": time.strftime("%H:%M:%S")},
        {"model": "Schrader-TPMS", "id": "0x4a2b", "freq": "315",
         "rssi": -58.7, "temperature_C": 27.0, "pressure_kPa": 235.0,
         "battery_ok": 1, "time": time.strftime("%H:%M:%S")},
        {"model": "Interlogix-Security", "id": "0x00a3", "freq": "319.5",
         "rssi": -66.1, "code": "0x5c1a2", "command": "open",
         "tamper": 0, "time": time.strftime("%H:%M:%S")},
    ]
    return [row for row in (parse_payload(sample) for sample in samples) if row]


def load_readings(snapshot_rows) -> list[SensorReading]:
    rows: list[SensorReading] = []
    for raw in snapshot_rows or []:
        if not isinstance(raw, dict):
            continue
        try:
            rows.append(SensorReading(
                model=str(raw.get("model") or "Sensor"),
                id=str(raw.get("id") or ""),
                channel=str(raw.get("channel") or ""),
                kind=str(raw.get("kind") or "Sensor"),
                time_text=str(raw.get("time_text") or ""),
                freq=str(raw.get("freq") or ""),
                rssi=_number(raw.get("rssi")),
                snr=_number(raw.get("snr")),
                temperature_c=_number(raw.get("temperature_c")),
                humidity=_number(raw.get("humidity")),
                battery_ok=_bool(raw.get("battery_ok")),
                code=str(raw.get("code") or ""),
                command=str(raw.get("command") or ""),
                received_at=float(raw.get("received_at") or time.time()),
                extras=raw.get("extras") if isinstance(
                    raw.get("extras"), dict) else {},
            ))
        except (TypeError, ValueError):
            continue
    return rows


def export_dir(paths) -> Path:
    root = Path(paths.data) / "loot" / "rf433"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return root


def save_readings(paths, readings: list[SensorReading],
                  freq: str = "433.92M") -> Path:
    root = export_dir(paths)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = root / f"sensors-{stamp}.json"
    suffix = 1
    while path.exists():
        suffix += 1
        path = root / f"sensors-{stamp}-{suffix}.json"
    payload = {
        "time": dt.datetime.now().isoformat(timespec="seconds"),
        "freq": freq,
        "count": len(readings),
        "readings": [row.as_dict() for row in readings],
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def lines(readings: list[SensorReading], freq: str = "433.92M") -> list[str]:
    out = [
        "# RTL-SDR / rtl_433 passive sensors",
        f"band     {freq}",
        f"devices  {len(readings)}",
        "",
    ]
    for row in readings:
        out.append(f"[{row.kind}] {row.display}  {row.time_text}")
        out.append(f"    {row.detail}")
        if row.freq:
            out.append(f"    freq {row.freq} MHz"
                       + (f" · snr {row.snr:.1f}" if row.snr is not None else ""))
        if row.battery_ok is not None:
            out.append(f"    battery {'ok' if row.battery_ok else 'low'}")
        if row.extras:
            out.append("    " + " ".join(
                f"{key}={value}" for key, value in list(row.extras.items())[:6]))
        out.append("")
    if not readings:
        out.append("No readings yet. Start rtl_433 and wait for devices in range.")
    return out
