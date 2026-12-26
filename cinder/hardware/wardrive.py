"""WiGLE wardriving: GPS, CSV recording, keys/upload UI.

GPS comes from gpsd (the Cap LoRa-1262 GPS on /dev/serial0) or a phone
browser that posts its position to the local wardrive web UI.  Observations
are written in WiGLE CSV v1.6 and uploaded with the WiGLE v2 API.
"""

from __future__ import annotations

import contextlib
import csv
import datetime as dt
import html
import hmac
import json
import math
import os
import re
import secrets
import select
import socket
import ssl
import subprocess
import tempfile
import termios
import threading
import time
import urllib.parse
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import cappower
from .capability import run, tool

WIGLE_URL = "https://api.wigle.net/api/v2/file/upload"
WDGWARS_URL = "https://wdgwars.pl/api/upload-csv"
UPLOAD_LEDGER_NAME = "uploads.json"
UPLOAD_MIN_MAX_TIME = 180
UPLOAD_MAX_MAX_TIME = 1800
UPLOAD_MIN_BYTES_PER_SEC = 64 * 1024
UPLOAD_RESPONSE_LIMIT = 4 * 1024 * 1024
# Service limits: WiGLE v2 accepts 180 MiB; WDGWars caps upload-csv at 35 MB.
WIGLE_MAX_BYTES = 160 * 1024 * 1024
WDGWARS_MAX_BYTES = 30 * 1024 * 1024
CSV_HEADER = ("MAC,SSID,AuthMode,FirstSeen,Channel,Frequency,RSSI,"
              "CurrentLatitude,CurrentLongitude,AltitudeMeters,"
              "AccuracyMeters,RCOIs,MfgrId,Type")
APP_VERSION = "0.1"
GPSD_SOCKET = Path("/run/gpsd.sock")
GPSD_SOCKETS = (GPSD_SOCKET, Path("/var/run/gpsd.sock"))
GPSD_TCP = ("127.0.0.1", 2947)
ANTENNA_LABELS = {"OPEN": "INT ANT", "OK": "EXT ANT", "SHORT": "ANT SHORT"}
GNSS_NAMES = {0: "GPS", 1: "SBAS", 2: "GAL", 3: "BDS", 4: "IMES",
              5: "QZSS", 6: "GLO"}
CAP_GPS_DEVICES = ("/dev/serial0", "/dev/ttyS0", "/dev/ttyAMA0")
CAP_GPS_BAUD = 115200
#: CASIC query that wakes the ATGM336H from hardsleep.  Sleep state persists
#: across restarts (VBAT backed), so the stock init script sends this too.
CAP_GPS_WAKE = b"$PCAS06,0*1B\r\n"


def antenna_label(status: str) -> str:
    """Translate LC86 antenna NMEA state into a user-facing label."""
    key = str(status or "").strip().upper()
    return ANTENNA_LABELS.get(key, f"ANT {key}" if key else "")


# ---------------------------------------------------------------------------
# GPS


@dataclass
class GpsFix:
    lat: float
    lon: float
    altitude: float = 0.0
    accuracy: float = 0.0
    source: str = "gps"
    ts: float = 0.0

    def __post_init__(self) -> None:
        if not self.ts:
            self.ts = time.time()


def _gpsd_pids() -> list[int]:
    pids: list[int] = []
    for comm in sorted(Path("/proc").glob("[0-9]*/comm")):
        try:
            if comm.read_text().strip() == "gpsd":
                pids.append(int(comm.parent.name))
        except (OSError, ValueError):
            continue
    return pids


def gpsd_device_paths() -> list[str]:
    """Devices currently named on the gpsd command line."""
    found: list[str] = []
    for pid in _gpsd_pids():
        try:
            raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            continue
        for arg in raw.split(b"\0"):
            text = arg.decode("utf-8", "replace").strip()
            if text.startswith("/dev/"):
                found.append(text)
    return found


def _gpsd_connect(timeout: float = 0.4):
    """Connect to gpsd over localhost TCP, then the Unix socket.

    Some gpsd builds leave a control-oriented Unix socket that answers
    ``?WATCH`` with ``{"class":"ERROR"}`` even though TCP 2947 works.  TCP is
    therefore tried first; the Unix socket remains the fallback for builds
    where TCP is disabled.

    Do not probe when no gpsd process exists: on this image gpsd.socket is
    enabled and would socket-activate gpsd on /dev/ttyS0 (the LoRa cap), which
    steals the receiver selection from a plugged-in USB GPS.
    """
    if not _gpsd_pids():
        return None
    try:
        return socket.create_connection(GPSD_TCP, timeout=timeout)
    except OSError:
        pass
    for path in GPSD_SOCKETS:
        if not path.exists():
            continue
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect(str(path))
            return sock
        except OSError:
            try:
                sock.close()
            except OSError:
                pass
    return None


def _gpsd_fix(timeout: float = 1.2, wanted=None) -> GpsFix | None:
    sock = _gpsd_connect()
    if sock is None:
        return None
    try:
        sock.sendall(b'?WATCH={"enable":true,"json":true}\n')
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                data = sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if not data:
                break
            for line in data.decode("utf-8", "replace").splitlines():
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if obj.get("class") != "TPV":
                    continue
                lat, lon = obj.get("lat"), obj.get("lon")
                if lat is None or lon is None:
                    continue
                try:
                    lat_f, lon_f = float(lat), float(lon)
                    alt_f = float(obj.get("alt") or 0)
                    acc_f = float(obj.get("epy") or 0)
                except (TypeError, ValueError):
                    continue
                if (not math.isfinite(lat_f) or not math.isfinite(lon_f)
                        or not -90 <= lat_f <= 90 or not -180 <= lon_f <= 180
                        or not math.isfinite(alt_f) or not math.isfinite(acc_f)
                        or acc_f < 0):
                    continue
                device = str(obj.get("device") or "")
                if "ttyS0" in device or "serial0" in device:
                    source = "cap"
                elif any(tag in device for tag in (
                        "ttyUSB", "ttyACM", "serial/by-id",
                        "serial/by-path")):
                    source = "dongle"
                else:
                    source = "gpsd"
                fix = GpsFix(lat_f, lon_f, alt_f, acc_f, source, time.time())
                if wanted is not None and not wanted(fix):
                    continue
                return fix
    except OSError:
        return None
    finally:
        try:
            sock.close()
        except OSError:
            pass
    return None


class GpsReader:
    """Phone/gpsd/dongle fixes with explicit source and staleness policy.

    ``source`` is ``auto`` (phone first, then gpsd), ``phone`` (QR page only),
    or ``dongle`` (gpsd on a USB GPS).  Old fixes are never used for captures.
    """

    SOURCES = ("auto", "phone", "dongle", "cap")

    def __init__(self, max_age: float = 30.0, source: str = "auto") -> None:
        self._lock = threading.Lock()
        self._phone: GpsFix | None = None
        self._last: GpsFix | None = None
        self._last_fix: GpsFix | None = None
        self._manual = False
        self._last_manual = False
        self.max_age = max(0.1, float(max_age))
        self.source = self.normalize_source(source)
        self.last_error = ""
        self._diag_at = 0.0
        self._diag_cache: dict = {}
        self._diag_stop = threading.Event()
        self._diag_thread: threading.Thread | None = None

    @classmethod
    def normalize_source(cls, source) -> str:
        value = str(source or "").strip().lower()
        return value if value in cls.SOURCES else "auto"

    def set_source(self, source: str) -> None:
        self.source = self.normalize_source(source)
        with self._lock:
            fix = self._last_fix
            if fix is not None and not self._allowed(fix):
                self._last_fix = None

    def source_label(self) -> str:
        return {"auto": "auto", "phone": "phone",
                "dongle": "dongle", "cap": "LoRa cap"}.get(self.source, "auto")

    def start_diagnostics(self) -> None:
        """Refresh satellite/antenna facts in the background, not the UI loop."""
        if self._diag_thread is not None and self._diag_thread.is_alive():
            return
        stop = threading.Event()
        self._diag_stop = stop
        self._diag_thread = threading.Thread(
            target=self._diagnostics_loop, args=(stop,),
            name="cinder-gps-diag", daemon=True)
        self._diag_thread.start()

    def stop_diagnostics(self) -> None:
        self._diag_stop.set()
        thread = self._diag_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        if self._diag_thread is thread and (thread is None or not thread.is_alive()):
            self._diag_thread = None

    def _diagnostics_loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self._refresh_diagnostics(timeout=1.3)
            except Exception:
                pass
            stop.wait(2.5)

    def diagnostics(self, max_age: float = 2.5) -> dict:
        """Return cached satellite/antenna facts; never block the draw loop."""
        if max_age <= 0:
            self._refresh_diagnostics()
        with self._lock:
            return dict(self._diag_cache)

    def _refresh_diagnostics(self, timeout: float = 0.9) -> dict:
        now = time.monotonic()
        result = {
            "satellites": 0, "used": 0, "antenna": "", "driver": "",
            "device": "", "bps": None, "mode": 0, "lat": None, "lon": None,
            "alt": None, "speed": None, "track": None, "hdop": None,
            "constellations": {},
        }
        sock = _gpsd_connect(0.25)
        if sock is not None:
            try:
                sock.sendall(b'?WATCH={"enable":true,"json":true,'
                             b'"nmea":true}\n')
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    try:
                        data = sock.recv(4096)
                    except socket.timeout:
                        continue
                    except OSError:
                        break
                    if not data:
                        break
                    for line in data.decode("utf-8", "replace").splitlines():
                        if "ANTSTATUS=" in line:
                            result["antenna"] = (
                                line.split("ANTSTATUS=", 1)[1]
                                .split("*", 1)[0].split(",", 1)[0].strip())
                            continue
                        if not line.startswith("{"):
                            continue
                        try:
                            obj = json.loads(line)
                        except ValueError:
                            continue
                        cls = obj.get("class")
                        if cls == "SKY":
                            sats = obj.get("satellites") or []
                            result["satellites"] = len(sats)
                            result["used"] = sum(1 for sat in sats
                                                 if sat.get("used"))
                            counts: dict[str, int] = {}
                            for sat in sats:
                                name = GNSS_NAMES.get(
                                    int(sat.get("gnssid", 0) or 0),
                                    str(sat.get("gnssid", "?")))
                                counts[name] = counts.get(name, 0) + 1
                            result["constellations"] = counts
                            if obj.get("hdop") is not None:
                                result["hdop"] = obj.get("hdop")
                        elif cls == "TPV":
                            result["mode"] = int(obj.get("mode") or 0)
                            for key in ("lat", "lon", "alt", "speed", "track"):
                                if obj.get(key) is not None:
                                    result[key] = obj.get(key)
                            if obj.get("device"):
                                result["device"] = str(obj.get("device"))
                        elif cls == "DEVICES":
                            devices = obj.get("devices") or []
                            if devices:
                                subtype = str(devices[0].get("subtype") or "")
                                result["driver"] = subtype.split(",", 1)[0]
                                result["device"] = str(
                                    devices[0].get("path") or "")
                                result["bps"] = devices[0].get("bps")
            except OSError:
                pass
            finally:
                try:
                    sock.close()
                except OSError:
                    pass
        with self._lock:
            self._diag_at = now
            self._diag_cache = result
        return dict(result)

    @staticmethod
    def _valid_coords(lat, lon, accuracy=0, altitude=0):
        try:
            lat_f, lon_f = float(lat), float(lon)
            acc_f, alt_f = float(accuracy or 0), float(altitude or 0)
        except (TypeError, ValueError) as exc:
            raise ValueError("coordinates must be numbers") from exc
        if (not math.isfinite(lat_f) or not math.isfinite(lon_f)
                or not -90.0 <= lat_f <= 90.0 or not -180.0 <= lon_f <= 180.0
                or not math.isfinite(acc_f) or not math.isfinite(alt_f)
                or acc_f < 0):
            raise ValueError("invalid GPS coordinates")
        return lat_f, lon_f, acc_f, alt_f

    def phone_update(self, lat: float, lon: float, accuracy: float = 0,
                     altitude: float = 0, manual: bool = False) -> None:
        lat, lon, accuracy, altitude = self._valid_coords(
            lat, lon, accuracy, altitude)
        with self._lock:
            self._phone = GpsFix(lat, lon, altitude, accuracy, "manual" if manual
                                 else "phone", time.time())
            self._manual = bool(manual)
            if self.source not in ("dongle", "cap"):
                self._last_fix = self._phone
                self._last_manual = self._manual

    def manual_update(self, lat: float, lon: float, accuracy: float = 0,
                      altitude: float = 0) -> None:
        self.phone_update(lat, lon, accuracy, altitude, manual=True)

    def phone_age(self) -> float:
        with self._lock:
            if self._phone is None:
                return 9999.0
            return time.time() - self._phone.ts

    def age(self) -> float | None:
        with self._lock:
            fix = self._last_fix
            manual = self._last_manual
        if fix is None:
            return None
        if manual:
            return 0.0
        return max(0.0, time.time() - fix.ts)

    def _allowed(self, fix: GpsFix) -> bool:
        if self.source == "phone":
            return fix.source not in ("gpsd", "cap", "dongle")
        if self.source == "dongle":
            return fix.source in ("dongle", "gpsd")
        if self.source == "cap":
            return fix.source in ("cap", "gpsd")
        return True

    def fresh(self) -> bool:
        with self._lock:
            fix = self._last_fix
            manual = self._last_manual
        if fix is None or not self._allowed(fix):
            return False
        return manual or (time.time() - fix.ts) <= self.max_age

    def fix(self) -> GpsFix | None:
        now = time.time()
        with self._lock:
            phone = self._phone
            manual = self._manual
            last = self._last
        if self.source in ("auto", "phone"):
            if phone is not None and (manual or now - phone.ts <= self.max_age):
                self._set_active(phone, manual)
                self.last_error = ""
                return phone
            if self.source == "phone":
                if phone is not None:
                    self._set_active(phone, manual)
                self.last_error = "no phone GPS fix (open the QR page)"
                return None
        if (last is not None and last.source != "phone"
                and now - last.ts <= self.max_age and self._allowed(last)):
            self._set_active(last, False)
            self.last_error = ""
            return last
        found = _gpsd_fix(wanted=self._allowed)
        if found is not None and now - found.ts <= self.max_age:
            with self._lock:
                self._last = found
            self._set_active(found, False)
            self.last_error = ""
            return found
        if self.source == "dongle":
            self.last_error = "no USB GPS dongle fix (is gpsd running?)"
        elif self.source == "cap":
            self.last_error = "no LoRa cap GPS fix (is the cap attached?)"
        else:
            self.last_error = "stale or missing GPS fix (phone, cap or dongle)"
        return None

    def _set_active(self, fix: GpsFix, manual: bool) -> None:
        with self._lock:
            self._last_fix = fix
            self._last_manual = manual

    def status(self) -> str:
        with self._lock:
            fix = self._last_fix
            manual = self._last_manual
        label = self.source_label()
        if fix is None:
            return f"NO FIX · {label}"
        if not self._allowed(fix):
            return f"NO FIX · {label}"
        age = 0 if manual else int(max(0, time.time() - fix.ts))
        state = "LOCK" if (manual or age <= self.max_age) else "STALE"
        return (f"{fix.lat:.5f},{fix.lon:.5f} {fix.source} {age}s "
                f"{state} [{label}]")


# ---------------------------------------------------------------------------
# GPS dongle helpers


def gps_device_identity(device: str) -> dict:
    """Return stable by-id/by-path aliases for a serial GPS device."""
    target = Path(device)
    try:
        resolved = target.resolve()
    except OSError:
        resolved = target
    info = {"device": str(device), "by_id": "", "by_path": ""}
    for key, folder in (("by_id", Path("/dev/serial/by-id")),
                        ("by_path", Path("/dev/serial/by-path"))):
        try:
            if not folder.is_dir():
                continue
            for link in sorted(folder.iterdir()):
                try:
                    if link.resolve() == resolved:
                        info[key] = str(link)
                        break
                except OSError:
                    continue
        except OSError:
            continue
    return info


def serial_gps_devices() -> list[str]:
    """USB GPS receivers: prefer CH340/Quectel, then ttyUSB*/ttyACM*."""
    found: list[str] = []
    for pattern in ("ttyUSB*", "ttyACM*"):
        found.extend(str(path) for path in sorted(Path("/dev").glob(pattern)))

    def rank(device: str):
        ident = gps_device_identity(device)
        text = f"{ident['by_id']} {ident['by_path']}".lower()
        preferred = any(token in text for token in (
            "1a86", "ch340", "quectel", "gps", "gnss"))
        return (0 if preferred else 1, device)

    return sorted(found, key=rank)


def serial_gps_details() -> list[dict]:
    return [gps_device_identity(device) for device in serial_gps_devices()]


def gpsd_uptime_seconds() -> int:
    """Seconds since the running gpsd process started, or 0."""
    try:
        uptime = float(Path("/proc/uptime").read_text().split()[0])
        ticks = os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError):
        return 0
    for comm in sorted(Path("/proc").glob("[0-9]*/comm")):
        try:
            if comm.read_text().strip() != "gpsd":
                continue
            stat = comm.with_name("stat").read_text()
            rest = stat.rsplit(")", 1)[1].split()
            started = int(rest[19]) / ticks
            return max(0, int(uptime - started))
        except (OSError, ValueError, IndexError):
            continue
    return 0


def cap_gps_device() -> str:
    for name in CAP_GPS_DEVICES:
        path = Path(name)
        try:
            if path.exists():
                return str(path.resolve())
        except OSError:
            continue
    return ""


def _raw_serial_open(device: str, baud: int = CAP_GPS_BAUD) -> int:
    fd = os.open(device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        attrs = termios.tcgetattr(fd)
        cflag = attrs[2]
        cflag &= ~(termios.PARENB | termios.CSTOPB | termios.CSIZE)
        cflag |= termios.CS8 | termios.CREAD | termios.CLOCAL
        if hasattr(termios, "CRTSCTS"):
            cflag &= ~termios.CRTSCTS
        cc = list(attrs[6])
        cc[termios.VMIN] = 0
        cc[termios.VTIME] = 0
        speed = getattr(termios, f"B{baud}", termios.B115200)
        termios.tcsetattr(
            fd, termios.TCSANOW,
            [0, 0, cflag, 0, speed, speed, cc])
        termios.tcflush(fd, termios.TCIOFLUSH)
        return fd
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        raise


def _write_serial(fd: int, data: bytes, timeout: float = 0.5) -> bool:
    view = memoryview(data)
    deadline = time.monotonic() + timeout
    while view:
        try:
            written = os.write(fd, view)
            if written <= 0:
                return False
            view = view[written:]
        except BlockingIOError:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            try:
                _ready, writable, _error = select.select(
                    [], [fd], [], remaining)
            except (OSError, ValueError):
                return False
            if not writable:
                return False
        except OSError:
            return False
    return True


def _read_nmea_sample(device: str, timeout: float = 0.45,
                      wake: bool = True) -> bytes:
    try:
        fd = _raw_serial_open(device)
    except OSError:
        return b""
    try:
        if wake:
            _write_serial(fd, CAP_GPS_WAKE)
        deadline = time.monotonic() + max(0.0, timeout)
        data = bytearray()
        while len(data) < 2048:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                ready, _writable, _error = select.select(
                    [fd], [], [], remaining)
            except (OSError, ValueError):
                break
            if not ready:
                break
            try:
                chunk = os.read(fd, 512)
            except BlockingIOError:
                continue
            except OSError:
                break
            if not chunk:
                break
            data.extend(chunk)
            if b"$G" in data or b"$P" in data:
                break
        return bytes(data)
    finally:
        if wake:
            try:
                termios.tcflush(fd, termios.TCOFLUSH)
            except OSError:
                pass
        try:
            os.close(fd)
        except OSError:
            pass


def prepare_cap_gps(device: str | None = None,
                    wake: bool = True) -> tuple[bool, str]:
    """Configure the cap UART for 115200 8N1 and wake the GNSS receiver."""
    target = device or cap_gps_device()
    if not target:
        return False, "cap GPS UART not found"
    try:
        fd = _raw_serial_open(target)
    except OSError as exc:
        return False, f"cannot open {target}: {exc}"
    try:
        if wake and not _write_serial(fd, CAP_GPS_WAKE):
            return False, f"cannot wake GPS on {target}"
        if wake:
            # Give the UART a moment to transmit, then drop any untransmitted
            # tail so close() cannot block on a silent/disconnected port.
            time.sleep(0.04)
            try:
                termios.tcflush(fd, termios.TCOFLUSH)
            except OSError:
                pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
    return True, f"cap GPS ready on {target}"


_cap_nmea_lock = threading.Lock()
_cap_nmea_at = 0.0
_cap_nmea_value = False


def serial_nmea_seen(device: str | None = None, timeout: float = 0.45) -> bool:
    target = device or cap_gps_device()
    if not target:
        return False
    sample = _read_nmea_sample(target, timeout=timeout, wake=True)
    return b"$G" in sample or b"$P" in sample


def cap_gps_present() -> bool:
    """True when the Cap LoRa-1262 (or its GNSS UART) is present and powered."""
    global _cap_nmea_at, _cap_nmea_value
    cappower.enable_cap_power()
    try:
        from .lora import Pi4ioAntenna
        if Pi4ioAntenna().present():
            return True
    except Exception:
        pass
    # Some cap revisions/seat states can hide the I2C expander briefly; also
    # accept live NMEA on the cap UART.  Negative probes are cached so status
    # polling on a CC1101 cap does not open the UART every frame.
    if gpsd_running():
        return False
    with _cap_nmea_lock:
        if time.monotonic() - _cap_nmea_at < 2.5:
            return _cap_nmea_value
    value = serial_nmea_seen(timeout=0.45)
    with _cap_nmea_lock:
        _cap_nmea_at = time.monotonic()
        _cap_nmea_value = value
    return value


def gpsd_running() -> bool:
    if not _gpsd_pids():
        return False
    sock = _gpsd_connect(0.3)
    if sock is None:
        return False
    try:
        sock.close()
    except OSError:
        pass
    return True


def _gpsd_streams() -> bool:
    """True when a running gpsd was started with ``-n`` (do not wait)."""
    for pid in _gpsd_pids():
        try:
            args = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if b"-n" in args:
            return True
    return False


def gpsd_status(timeout: float = 1.2) -> dict:
    """Return a concise gpsd status including whether a real fix exists."""
    running = gpsd_running()
    fix = _gpsd_fix(timeout=timeout) if running else None
    return {
        "running": running,
        "fix": fix is not None,
        "lat": fix.lat if fix else None,
        "lon": fix.lon if fix else None,
        "source": fix.source if fix else "",
    }


def gps_dongle_status() -> dict:
    return {
        "gpsd": gpsd_running(),
        "gpsd_tool": tool("gpsd") is not None,
        "devices": serial_gps_devices(),
        "cap": cap_gps_present(),
        "cap_device": cap_gps_device(),
        "cap_power": cappower.cap_power_status(),
    }


def gps_devices_for(source: str = "auto") -> list[str]:
    """Pick gpsd devices for a source without mixing incompatible baud rates."""
    usb = serial_gps_devices()
    cap = cap_gps_device() if cap_gps_present() else ""
    if source == "cap":
        return [cap] if cap else []
    if source == "dongle":
        return usb
    # Auto prefers the USB dongle and falls back to the cap.
    return usb or ([cap] if cap else [])


def stop_gpsd() -> None:
    """Stop systemd/Cinder gpsd instances and remove stale sockets."""
    for command in (["systemctl", "stop", "gpsd.socket", "gpsd.service"],
                    ["pkill", "-x", "gpsd"]):
        try:
            subprocess.run(command, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=8,
                           check=False)
        except (OSError, subprocess.SubprocessError):
            pass
    for path in GPSD_SOCKETS:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def ensure_gpsd(restart: bool = False, source: str = "auto") -> tuple[bool, str]:
    """Start gpsd on the receiver selected by ``source``.

    ``restart`` stops a gpsd that is already running on another receiver
    (for example switching between the Cap LoRa GPS and a USB dongle).
    """
    devices = gps_devices_for(source)
    cap_device = cap_gps_device()
    running = gpsd_running()
    current_devices = gpsd_device_paths() if running else []
    mismatch = bool(devices and current_devices
                    and sorted(current_devices) != sorted(devices))
    streaming = _gpsd_streams() if running else False
    if running and not (restart and devices) and not mismatch and streaming:
        return True, "gpsd is running"
    if running or _gpsd_pids() or devices:
        # Always stop systemd's cap-oriented socket before starting our own
        # receiver selection.  Otherwise socket activation can start gpsd on
        # /dev/ttyS0 while a USB receiver is present.
        stop_gpsd()
        for _ in range(30):
            if not _gpsd_pids():
                break
            time.sleep(0.1)
        if _gpsd_pids():
            return False, "gpsd is still running; stop it manually"
    if not devices:
        return False, "no USB GPS dongle or LoRa cap GPS found"
    if tool("gpsd") is None:
        return False, "gpsd is not installed (sudo apt install gpsd)"
    if cap_device and cap_device in devices:
        # Wake the CASIC receiver before gpsd claims the UART.  Best effort:
        # gpsd can still autodetect if the wake ioctl is unavailable.
        prepare_cap_gps(cap_device)
    argv = ["gpsd", "-n", "-F", str(GPSD_SOCKET)]
    if len(devices) == 1 and cap_device and devices[0] == cap_device:
        # The Cap LoRa GPS runs at 115200; USB receivers autobaud.
        argv += ["-s", "115200"]
    argv += devices
    try:
        subprocess.Popen(argv,
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except OSError as exc:
        return False, str(exc)
    for _ in range(40):
        if gpsd_running():
            return True, "gpsd started on " + ", ".join(devices)
        time.sleep(0.1)
    return False, "gpsd did not become ready on " + ", ".join(devices)


def set_gps_source(paths, settings, source: str, restart: bool = True,
                   save: bool = True) -> tuple[bool, str]:
    """Apply a GPS source and start gpsd for dongle/cap/auto.

    Missing hardware does not silently change the saved preference.  ``auto``
    is allowed to fall back to phone GPS when no receiver is present.
    """
    value = GpsReader.normalize_source(source)
    if value == "dongle" and not serial_gps_devices():
        return False, "USB GPS dongle not detected; source unchanged"
    if value == "cap" and not cap_gps_present():
        return False, "LoRa cap GPS not detected; source unchanged"
    suffix = ""
    if value in ("auto", "dongle", "cap"):
        ok, message = ensure_gpsd(restart=restart, source=value)
        if not ok and value != "auto":
            return False, message
        suffix = " · gpsd ready" if ok else " · phone only"
    settings.gps_source = value
    if save:
        try:
            from ..config import save_settings
            save_settings(paths, settings)
        except OSError as exc:
            return False, str(exc)
    return True, f"GPS source: {value}{suffix}"


# ---------------------------------------------------------------------------
# files and WiGLE CSV


def wardrive_dir(paths) -> Path:
    return Path(paths.data) / "wardrive"


def credentials_path(paths) -> Path:
    return wardrive_dir(paths) / "wigle.json"


def load_credentials(paths) -> dict:
    try:
        raw = json.loads(credentials_path(paths).read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_private_json(target: Path, payload: dict) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(target.parent, 0o700)
    except OSError:
        pass
    tmp = None
    try:
        fd, name = tempfile.mkstemp(prefix=".secret-", suffix=".tmp",
                                    dir=str(target.parent))
        tmp = Path(name)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2) + "\n")
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, target)
        tmp = None
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
    return target


def save_credentials(paths, name: str, token: str, donate: bool = False) -> Path:
    return _save_private_json(
        credentials_path(paths),
        {"name": name, "token": token, "donate": bool(donate)})


def wdgwars_credentials_path(paths) -> Path:
    return wardrive_dir(paths) / "wdgwars.json"


def load_wdgwars_key(paths) -> str:
    try:
        raw = json.loads(wdgwars_credentials_path(paths).read_text(
            encoding="utf-8"))
        return str(raw.get("key") or "").strip() if isinstance(raw, dict) else ""
    except (OSError, ValueError):
        return ""


def save_wdgwars_key(paths, key: str) -> Path:
    return _save_private_json(wdgwars_credentials_path(paths),
                              {"key": str(key).strip()})


def _curl_quote(value: str) -> str:
    return '"' + (str(value).replace("\\", "\\\\")
                  .replace('"', '\\"').replace("\n", "\\n")
                  .replace("\r", "\\r")) + '"'


def _curl_config(options: list[tuple[str, str]]) -> Path:
    """Write a private curl config file so secrets never appear in argv."""
    fd, name = tempfile.mkstemp(prefix="cinder-curl-", suffix=".conf")
    path = Path(name)
    try:
        os.chmod(path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            for key, value in options:
                handle.write(f"{key} = {_curl_quote(value)}\n")
    except Exception:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path


def upload_ledger_path(paths) -> Path:
    return wardrive_dir(paths) / UPLOAD_LEDGER_NAME


_LEDGER_LOCK = threading.RLock()


_LEDGER_LOCK = threading.RLock()


def load_upload_ledger(paths) -> dict[str, dict]:
    """Return per-file upload results keyed by CSV filename."""
    with _LEDGER_LOCK:
        try:
            raw = json.loads(upload_ledger_path(paths).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        rows = raw.get("files") if isinstance(raw, dict) else raw
        if not isinstance(rows, dict):
            return {}
        ledger: dict[str, dict] = {}
        for name, row in rows.items():
            if not isinstance(name, str) or not isinstance(row, dict):
                continue
            if Path(name).name != name or not name.endswith(".csv"):
                continue
            clean: dict = {}
            for key in ("wigle_ok", "wdg_ok", "wigle_attempted", "wdg_attempted"):
                if key in row:
                    clean[key] = bool(row.get(key))
            for key in ("wigle_msg", "wdg_msg"):
                if key in row:
                    clean[key] = str(row.get(key) or "")[:180]
            for key in ("wigle_at", "wdg_at", "last_attempt"):
                if key in row:
                    try:
                        clean[key] = float(row.get(key) or 0.0)
                    except (TypeError, ValueError):
                        pass
            if "attempts" in row:
                try:
                    clean["attempts"] = int(row.get("attempts") or 0)
                except (TypeError, ValueError):
                    pass
            ledger[name] = clean
        return ledger


def save_upload_ledger(paths, ledger: dict[str, dict]) -> None:
    with _LEDGER_LOCK:
        target = upload_ledger_path(paths)
        tmp: str | None = None
        try:
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, tmp = tempfile.mkstemp(prefix=".uploads-", suffix=".tmp",
                                       dir=str(target.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps({"schema": 1, "files": ledger},
                                        indent=2) + "\n")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, target)
            tmp = None
        except OSError:
            pass
        finally:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass


def record_upload_result(paths, target, service: str, ok: bool, message: str,
                         attempted: bool = True) -> None:
    """Persist the latest upload outcome for one service and file."""
    name = (getattr(target, "name", "") if isinstance(target, Path)
            else Path(str(target or "")).name)
    if not name or not name.endswith(".csv"):
        return
    key = "wigle" if str(service).lower().startswith("wigle") else "wdg"
    if not attempted and not ok:
        return
    with _LEDGER_LOCK:
        ledger = load_upload_ledger(paths)
        row = dict(ledger.get(name) or {})
        now = time.time()
        row[f"{key}_ok"] = bool(ok)
        row[f"{key}_attempted"] = bool(attempted)
        row[f"{key}_msg"] = str(message or "")[:180]
        row[f"{key}_at"] = now
        row["last_attempt"] = now
        try:
            row["attempts"] = int(row.get("attempts") or 0) + 1
        except (TypeError, ValueError):
            row["attempts"] = 1
        ledger[name] = row
        save_upload_ledger(paths, ledger)


def clear_upload_record(paths, name: str) -> None:
    with _LEDGER_LOCK:
        ledger = load_upload_ledger(paths)
        if name in ledger:
            del ledger[name]
            save_upload_ledger(paths, ledger)


def upload_state(paths, name: str, queue_row: dict | None = None,
                 ledger: dict | None = None, keys: dict | None = None) -> dict:
    """Combine the persistent ledger and retry queue into a UI state."""
    source = ledger if ledger is not None else load_upload_ledger(paths)
    row = source.get(name, {}) if isinstance(source, dict) else {}
    wigle_ok = bool(row.get("wigle_ok"))
    wdg_ok = bool(row.get("wdg_ok"))
    wigle_attempted = bool(row.get("wigle_attempted",
                                   bool(row.get("wigle_at"))))
    wdg_attempted = bool(row.get("wdg_attempted", bool(row.get("wdg_at"))))
    wigle_msg = str(row.get("wigle_msg") or "")
    wdg_msg = str(row.get("wdg_msg") or "")
    if isinstance(queue_row, dict):
        wigle_ok = wigle_ok or bool(queue_row.get("wigle_ok"))
        wdg_ok = wdg_ok or bool(queue_row.get("wdg_ok"))
        wigle_msg = str(queue_row.get("wigle_msg") or "") or wigle_msg
        wdg_msg = str(queue_row.get("wdg_msg") or "") or wdg_msg
        wigle_attempted = wigle_attempted or bool(queue_row.get("wigle_msg"))
        wdg_attempted = wdg_attempted or bool(queue_row.get("wdg_msg"))
    if keys is None and paths is not None:
        try:
            keys = upload_key_status(paths)
        except Exception:  # noqa: BLE001 - UI state must not crash
            keys = {}
    keys = keys or {}
    wigle_configured = bool(keys.get("wigle"))
    wdg_configured = bool(keys.get("wdgwars") and keys.get("wdgwars_valid"))
    if wigle_configured or wdg_configured:
        required = []
        if wigle_configured:
            required.append(wigle_ok)
        if wdg_configured:
            required.append(wdg_ok)
        complete = all(required)
    else:
        complete = wigle_ok and wdg_ok
    queued = isinstance(queue_row, dict)
    return {
        "wigle_ok": wigle_ok,
        "wdg_ok": wdg_ok,
        "wigle_attempted": wigle_attempted,
        "wdg_attempted": wdg_attempted,
        "wigle_msg": wigle_msg,
        "wdg_msg": wdg_msg,
        "wigle_at": float(row.get("wigle_at") or 0.0),
        "wdg_at": float(row.get("wdg_at") or 0.0),
        "last_attempt": float(row.get("last_attempt") or 0.0),
        "attempts": int(row.get("attempts") or 0),
        "queued": queued,
        "complete": complete,
        "partial": (wigle_ok or wdg_ok) and not complete,
        "uploaded": complete,
    }


def delete_file(paths, name: str) -> tuple[bool, str]:
    """Delete one wardrive CSV plus its ledger and queue records."""
    target = find_file(paths, name)
    if target is None:
        return False, "select a valid wardrive CSV"
    try:
        target.unlink()
    except OSError as exc:
        return False, str(exc)
    clear_upload_record(paths, target.name)
    with contextlib.suppress(Exception):
        from . import upload_queue
        upload_queue.remove(paths, target.name)
    return True, f"deleted {target.name}"


def charger_connected() -> bool:
    """True when a battery reports Charging/Full or a supply reports online."""
    root = Path("/sys/class/power_supply")
    try:
        entries = list(root.glob("*"))
    except OSError:
        return False
    for base in entries:
        try:
            status = (base / "status").read_text().strip().lower()
        except OSError:
            status = ""
        if status in ("charging", "full"):
            return True
        for key in ("online", "ac"):
            try:
                value = int((base / key).read_text().strip())
            except (OSError, ValueError):
                continue
            if value:
                return True
    return False


def auto_upload_ready(settings) -> tuple[bool, str]:
    """Whether auto-upload may run now: enabled + Wi-Fi + charger."""
    if not getattr(settings, "wardrive_auto_upload", False):
        return False, "auto-upload off"
    try:
        from . import wifi
        link = wifi.current_connection()
    except Exception:  # noqa: BLE001 - radio state probe must not raise
        link = ""
    if not link:
        return False, "no Wi-Fi link"
    if not charger_connected():
        return False, "not charging"
    return True, f"Wi-Fi {link} + charger"


def _uploaded_for_keys(state: dict, keys: dict) -> bool:
    services = []
    if keys.get("wigle"):
        services.append(bool(state.get("wigle_ok")))
    if keys.get("wdgwars") and keys.get("wdgwars_valid"):
        services.append(bool(state.get("wdg_ok")))
    return bool(services) and all(services)


def apply_retention(paths, settings, log=None, active_name: str = "") -> dict:
    """Delete old uploaded CSVs and enforce the optional storage cap.

    Only files whose configured services all recorded success are removed.
    Active recordings and un-uploaded files are never touched.
    """
    days = int(getattr(settings, "wardrive_retention_days", 0) or 0)
    cap_mb = int(getattr(settings, "wardrive_storage_cap_mb", 0) or 0)
    result = {"deleted": [], "freed": 0, "remaining": 0, "skipped": 0,
              "reason": ""}
    if days <= 0 and cap_mb <= 0:
        result["reason"] = "off"
        return result
    paths_list = files(paths)
    ledger = load_upload_ledger(paths)
    try:
        from . import upload_queue
        queue_map = {str(row.get("file")): row
                     for row in upload_queue.load(paths)}
    except Exception:  # noqa: BLE001 - queue copy is best effort
        queue_map = {}
    keys = upload_key_status(paths)
    active = str(active_name or "")
    active_set = active_file_names()
    entries = []
    for path in paths_list:
        try:
            stat = path.stat()
        except OSError:
            continue
        state = upload_state(paths, path.name,
                             queue_row=queue_map.get(path.name),
                             ledger=ledger)
        entries.append({
            "path": path, "name": path.name, "size": stat.st_size,
            "mtime": stat.st_mtime,
            "uploaded": _uploaded_for_keys(state, keys),
        })
    now = time.time()
    cutoff = (now - days * 86400) if days > 0 else 0.0
    remaining = list(entries)
    if cutoff > 0:
        for row in sorted(entries, key=lambda item: item["mtime"]):
            if (row["name"] in active_set or row["name"] == active
                    or (now - row["mtime"] < 120)):
                result["skipped"] += 1
                continue
            if not row["uploaded"] or row["mtime"] > cutoff:
                continue
            ok, _message = delete_file(paths, row["name"])
            if ok:
                result["deleted"].append(row["name"])
                result["freed"] += row["size"]
                remaining = [item for item in remaining
                             if item["name"] != row["name"]]
    if cap_mb > 0:
        limit = cap_mb * 1024 * 1024
        total = sum(row["size"] for row in remaining)
        for row in sorted(remaining, key=lambda item: item["mtime"]):
            if total <= limit:
                break
            if (row["name"] in active_set or row["name"] == active
                    or (now - row["mtime"] < 120)):
                result["skipped"] += 1
                continue
            if not row["uploaded"]:
                continue
            ok, _message = delete_file(paths, row["name"])
            if ok:
                result["deleted"].append(row["name"])
                result["freed"] += row["size"]
                total -= row["size"]
                remaining = [item for item in remaining
                             if item["name"] != row["name"]]
        result["remaining"] = max(0, total)
    else:
        result["remaining"] = sum(row["size"] for row in remaining)
    if log is not None and result["deleted"]:
        log.event("wardrive", "clean", ok=True,
                  detail=(f"retention removed {len(result['deleted'])} file"
                          f"{'' if len(result['deleted']) == 1 else 's'} "
                          f"({result['freed'] / (1024 * 1024):.1f} MB)"))
    return result


def files(paths) -> list[Path]:
    root = wardrive_dir(paths)
    try:
        return sorted(root.glob("wardrive-*.csv"), reverse=True)
    except OSError:
        return []


def latest_file(paths) -> Path | None:
    rows = files(paths)
    return rows[0] if rows else None


def find_file(paths, name: str) -> Path | None:
    """Resolve a single wardrive CSV name without allowing path traversal."""
    raw = str(name or "").strip()
    if not raw or Path(raw).name != raw:
        return None
    if not raw.startswith("wardrive-") or not raw.endswith(".csv"):
        return None
    root = wardrive_dir(paths)
    target = root / raw
    try:
        if target.parent.resolve() != root.resolve() or not target.is_file():
            return None
    except OSError:
        return None
    return target


def file_rows(paths, limit: int = 50) -> list[dict]:
    rows = []
    for path in files(paths)[:max(1, limit)]:
        try:
            stat = path.stat()
        except OSError:
            continue
        rows.append({"name": path.name, "size": stat.st_size,
                     "mtime": stat.st_mtime})
    return rows


def auth_mode(security: str) -> str:
    value = (security or "").upper()
    if "WPA3" in value or "SAE" in value:
        return "[WPA3-SAE-CCMP][ESS]"
    if "EAP" in value or "802.1" in value or "ENT" in value:
        return "[WPA2-EAP-CCMP][ESS]"
    if "WPA2" in value:
        return "[WPA2-PSK-CCMP][ESS]"
    if "WPA" in value:
        return "[WPA-PSK-TKIP][ESS]"
    if "WEP" in value:
        return "[WEP][ESS]"
    return "[ESS]"


def frequency(channel: str, stored: int | None = None) -> str:
    if stored:
        return str(stored)
    try:
        ch = int(channel)
    except (TypeError, ValueError):
        return ""
    if ch == 14:
        return "2484"
    if 1 <= ch <= 13:
        return str(2407 + ch * 5)
    return str(5000 + ch * 5)


def _stamp(epoch: float) -> str:
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S")


def _row(ap, fix: GpsFix) -> list[str]:
    return [
        ap.bssid, ap.ssid, auth_mode(ap.security), _stamp(fix.ts),
        str(ap.channel or ""), frequency(ap.channel, ap.frequency),
        str(ap.dbm if ap.dbm is not None else ""),
        f"{fix.lat:.8f}", f"{fix.lon:.8f}",
        f"{fix.altitude:.1f}", f"{fix.accuracy:.1f}", "", "", "WIFI",
    ]


def _ble_row(device, fix: GpsFix) -> list[str]:
    return [
        str(getattr(device, "address", "") or ""),
        str(getattr(device, "display", "") or ""), "", _stamp(fix.ts),
        "", "", str(getattr(device, "rssi", "") or ""),
        f"{fix.lat:.8f}", f"{fix.lon:.8f}",
        f"{fix.altitude:.1f}", f"{fix.accuracy:.1f}", "", "", "BLE",
    ]


_ACTIVE_LOCK = threading.RLock()
_ACTIVE_FILES: set[str] = set()


def register_active(path: Path | str | None) -> None:
    name = Path(str(path or "")).name
    if name:
        with _ACTIVE_LOCK:
            _ACTIVE_FILES.add(name)


def unregister_active(path: Path | str | None) -> None:
    name = Path(str(path or "")).name
    if name:
        with _ACTIVE_LOCK:
            _ACTIVE_FILES.discard(name)


def active_file_names() -> set[str]:
    with _ACTIVE_LOCK:
        return set(_ACTIVE_FILES)


def create_recording_csv(paths, header: str, stamp: str = "") -> Path:
    """Atomically create a unique wardrive CSV (never overwrite an old one)."""
    root = wardrive_dir(paths)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = stamp or dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = root / f"wardrive-{stamp}.csv"
    candidate = base
    suffix = 1
    while True:
        try:
            fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            suffix += 1
            candidate = root / f"wardrive-{stamp}-{suffix}.csv"
            continue
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(header)
        return candidate


class WardriveRecorder:
    def __init__(self, paths, scanner, gps: GpsReader):
        self.paths = paths
        self.scanner = scanner
        self.gps = gps
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._rows: dict[tuple[str, int], bool] = {}
        self.file: Path | None = None
        self.observations = 0
        self.networks: set[str] = set()
        self.last_error = ""
        self.last_fix: GpsFix | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        header = (
            "WigleWifi-1.6,appRelease=CINDER " + APP_VERSION +
            ",model=CardputerZero,release=Kali,device=cinder,display=320x170,"
            "board=CM0,brand=M5Stack,star=Sol,body=3,subBody=0\n" +
            CSV_HEADER + "\n")
        self.file = create_recording_csv(self.paths, header)
        register_active(self.file)
        stop = threading.Event()
        self._stop = stop
        self._thread = threading.Thread(target=self._run_loop, args=(stop,),
                                        name="cinder-wardrive", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=4)
        if self._thread is thread and (thread is None or not thread.is_alive()):
            self._thread = None

    def _run_loop(self, stop: threading.Event) -> None:
        try:
            self._loop(stop)
        finally:
            unregister_active(self.file)

    def _loop(self, stop: threading.Event) -> None:
        with self.file.open("a", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh, lineterminator="\n")
            while not stop.wait(2.0):
                fix = self.gps.fix()
                if fix is None:
                    self.last_error = self.gps.last_error
                    continue
                self.last_fix = fix
                self.last_error = ""
                snap = self.scanner.snapshot() if self.scanner is not None else None
                if not snap:
                    continue
                for ap in snap["aps"]:
                    if not ap.bssid or ap.dbm is None:
                        continue
                    bucket = int(fix.ts // 5)
                    key = (ap.bssid, bucket)
                    if key in self._rows:
                        continue
                    self._rows[key] = True
                    writer.writerow(_row(ap, fix))
                    self.observations += 1
                    self.networks.add(ap.bssid)
                fh.flush()
                if len(self._rows) > 4000:
                    self._rows = dict(list(self._rows.items())[-2000:])

    def status(self) -> list[str]:
        return [
            f"file        {self.file.name if self.file else '-'}",
            f"recording   {self.running}",
            f"observations {self.observations}",
            f"networks    {len(self.networks)}",
            f"gps         {self.gps.status()}",
            f"error       {self.last_error or '-'}",
        ]


# ---------------------------------------------------------------------------
# WiGLE upload


def is_duplicate_response(message) -> bool:
    """True when a service reports the exact same CSV was already accepted."""
    text = str(message or "").lower()
    return "already uploaded" in text or "same byte-for-byte" in text


def upload_succeeded(message) -> bool:
    """True when every service line in an upload_both summary says OK."""
    lines = [line for line in str(message or "").splitlines() if line.strip()]
    return bool(lines) and all(": FAIL" not in line for line in lines)


def has_observations(path: Path) -> bool:
    """True when a WiGLE CSV contains at least one data row."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for index, line in enumerate(handle):
                if index >= 2 and line.strip():
                    return True
    except OSError:
        return False
    return False


def upload_max_time(size: int) -> int:
    """Seconds allowed for one service upload, scaled for large CSVs."""
    try:
        length = max(0, int(size))
    except (TypeError, ValueError):
        length = 0
    estimate = 60 + length // UPLOAD_MIN_BYTES_PER_SEC
    return max(UPLOAD_MIN_MAX_TIME, min(UPLOAD_MAX_MAX_TIME, estimate))


def upload_job_timeout(size: int) -> float:
    """Overall UI job timeout for WiGLE + WDGWars on one file."""
    try:
        length = max(1, int(size))
    except (TypeError, ValueError):
        length = 1
    wigle_parts = max(1, (length + WIGLE_MAX_BYTES - 1) // WIGLE_MAX_BYTES)
    wdg_parts = max(1, (length + WDGWARS_MAX_BYTES - 1) // WDGWARS_MAX_BYTES)
    wigle_time = upload_max_time(min(length, WIGLE_MAX_BYTES)) * wigle_parts
    wdg_time = upload_max_time(min(length, WDGWARS_MAX_BYTES)) * wdg_parts
    return float(wigle_time + wdg_time + 180)


def _split_csv_file(path: Path, max_bytes: int) -> list[Path]:
    """Stream-split a WiGLE CSV into same-header parts under max_bytes."""
    try:
        size = path.stat().st_size
    except OSError:
        return [path]
    if size <= max_bytes:
        return [path]
    parts: list[Path] = []
    handle = None
    current_size = 0

    def close_part() -> None:
        nonlocal handle
        if handle is not None:
            try:
                handle.close()
            finally:
                handle = None

    def cleanup() -> None:
        close_part()
        for part in parts:
            try:
                part.unlink()
            except OSError:
                pass
        parts.clear()

    try:
        with open(path, "r", encoding="utf-8", errors="replace",
                  newline="") as src:
            header = [src.readline()]
            if not header[0]:
                return [path]
            second = src.readline()
            if second:
                header.append(second)
            header_size = sum(len(line.encode("utf-8", "replace"))
                              for line in header)

            def open_part() -> None:
                nonlocal handle, current_size
                close_part()
                fd, name = tempfile.mkstemp(
                    prefix="upload-part-", suffix=".csv", dir=str(path.parent))
                try:
                    os.chmod(name, 0o600)
                except OSError:
                    pass
                handle = os.fdopen(fd, "w", encoding="utf-8", newline="")
                handle.writelines(header)
                current_size = header_size
                parts.append(Path(name))

            body_lines = 0
            for line in src:
                body_lines += 1
                line_size = len(line.encode("utf-8", "replace"))
                if (handle is None or (current_size > header_size
                                       and current_size + line_size > max_bytes)):
                    open_part()
                handle.write(line)
                current_size += line_size
            close_part()
            if not parts or body_lines == 0:
                cleanup()
                if body_lines == 0:
                    return [path]
                return [path]
            return parts
    except OSError:
        cleanup()
        return [path]


def _remove_temp_parts(parts: list[Path], original: Path) -> None:
    for part in parts:
        if part == original:
            continue
        try:
            part.unlink()
        except OSError:
            pass


def _clean_curl_stderr(raw: bytes | str) -> str:
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", "replace")
    else:
        text = str(raw or "")
    lines: list[str] = []
    for part in re.split(r"[\r\n]+", text):
        line = part.strip()
        if not line:
            continue
        if re.fullmatch(r"#*\s*\d{1,3}(?:\.\d+)?%", line):
            continue
        if re.fullmatch(r"#+", line):
            continue
        lines.append(line)
    return "\n".join(lines[-12:])[:2000]


def _terminate_upload(proc) -> None:
    try:
        proc.terminate()
    except OSError:
        pass
    try:
        proc.wait(timeout=3)
        return
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        pass


class _StageJob:
    """Map a single service's 0..100% progress onto an overall job bar.

    Progress text always reports the overall bar percentage, so a finished
    service at 50% shows ``WiGLE 50%`` (not ``WiGLE 100%`` with a half bar).
    Nested stages (batch file -> service -> CSV part) compose cleanly.
    """

    def __init__(self, job, base: float, span: float, label: str = ""):
        self._job = job
        self._base = min(1.0, max(0.0, float(base)))
        self._span = max(0.0, min(1.0 - self._base, float(span)))
        self._label = str(label or "").strip()

    def log(self, line: str) -> None:
        self._job.log(line)

    def progress(self, fraction: float, text: str = "",
                 detail: str = "") -> None:
        mapped = self._base + self._span * max(0.0, min(1.0, float(fraction)))
        label = str(text or "").strip() or self._label
        label = re.sub(r"\s*\d{1,3}%$", "", label).strip() or self._label
        if isinstance(self._job, _StageJob):
            self._job.progress(mapped, label, detail)
            return
        pct = round(mapped * 100)
        suffix = f" · {detail}" if detail else ""
        text_out = (f"{label} {pct}%{suffix}" if label
                    else f"{pct}%{suffix}")
        self._job.progress(mapped, text_out)

    @property
    def cancel_event(self):
        return self._job.cancel_event

    def __getattr__(self, name):
        return getattr(self._job, name)


def _emit_progress(job, fraction: float, label: str = "",
                   detail: str = "") -> None:
    fraction = max(0.0, min(1.0, float(fraction)))
    if isinstance(job, _StageJob):
        job.progress(fraction, label, detail)
        return
    pct = round(fraction * 100)
    suffix = f" · {detail}" if detail else ""
    job.progress(fraction, (f"{label} {pct}%{suffix}" if label
                            else f"{pct}%{suffix}"))


def _format_speed(bytes_per_sec: float) -> str:
    value = max(0.0, float(bytes_per_sec or 0.0))
    if value >= 1024 * 1024:
        return f"{value / (1024 * 1024):.1f} MB/s"
    if value >= 1024:
        return f"{value / 1024:.0f} KB/s"
    return f"{value:.0f} B/s"


def _format_eta(seconds: float) -> str:
    total = max(0, round(float(seconds or 0.0)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h{minutes:02d}m"
    return f"{minutes}:{secs:02d}"


UPLOAD_STATS_KEYS = {
    "imported", "captured", "updated", "duplicates", "duplicate", "no_gps",
    "bad_rows", "total", "added", "new", "skipped", "accepted", "rejected",
    "rows", "networks", "observations", "files", "processed", "invalid",
}
QUOTA_HINTS = ("quota", "limit", "remaining", "left", "today", "daily",
               "resets", "reset")


def upload_stats(data) -> str:
    """Summarise numeric upload counters/quota fields from a JSON response."""
    if not isinstance(data, dict):
        return ""
    parts: list[str] = []

    def visit(mapping: dict, prefix: str = "", depth: int = 0) -> None:
        for raw_key, value in mapping.items():
            key = str(raw_key)
            lower = key.lower()
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)):
                is_quota = any(token in lower for token in QUOTA_HINTS)
                is_stat = (lower in UPLOAD_STATS_KEYS or any(
                    token in lower for token in
                    ("import", "duplicate", "bad_row", "no_gps",
                     "captured", "updated", "accepted", "rejected",
                     "skipped", "added")))
                if is_quota or is_stat:
                    number = (int(value) if float(value).is_integer()
                              else round(float(value), 2))
                    parts.append(f"{prefix}{key} {number}")
            elif (isinstance(value, dict) and depth < 1 and any(
                    token in lower for token in
                    ("stat", "result", "summary", "quota", "upload"))):
                visit(value, prefix=f"{key}.", depth=depth + 1)

    visit(data)
    # De-duplicate while preserving order and keep the toast/storage concise.
    seen: set[str] = set()
    out = []
    for part in parts:
        if part in seen:
            continue
        seen.add(part)
        out.append(part)
    return " · ".join(out[:12])


def with_upload_stats(message: str, data) -> str:
    base = str(message or "").strip()
    stats = upload_stats(data)
    if not stats:
        return base
    return f"{base} · {stats}" if base else stats


def _run_upload_argv(argv: list[str], job, label: str,
                     timeout: float, total_bytes: int = 0) -> tuple[int, str]:
    """Run curl, streaming its progress bar into job.progress when present."""
    timeout = max(0.1, float(timeout))
    if job is None:
        rc, out, err = run(argv, timeout=timeout + 10)
        if rc == 0:
            return rc, (out or err).strip()
        text = (out or "").strip() or _clean_curl_stderr(err)
        return rc, text or f"curl exited {rc}"

    try:
        proc = subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL, start_new_session=True,
        )
    except OSError as exc:
        return 127, str(exc)

    state = {"pct": -1.0, "milestone": 25, "stdout": bytearray(),
             "stderr": bytearray()}
    started = time.monotonic()
    try:
        size_hint = max(0, int(total_bytes))
    except (TypeError, ValueError):
        size_hint = 0

    def read_stdout() -> None:
        try:
            while proc.stdout is not None:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                room = UPLOAD_RESPONSE_LIMIT - len(state["stdout"])
                if room > 0:
                    state["stdout"].extend(chunk[:room])
        except (OSError, ValueError):
            pass

    def read_stderr() -> None:
        buf = ""
        try:
            while proc.stderr is not None:
                chunk = proc.stderr.read(4096)
                if not chunk:
                    break
                room = 16384 - len(state["stderr"])
                if room > 0:
                    state["stderr"].extend(chunk[:room])
                buf += chunk.decode("utf-8", "replace")
                matches = re.findall(r"(\d{1,3}(?:\.\d+)?)%", buf)
                buf = buf[-32:]
                if not matches:
                    continue
                try:
                    pct = max(0.0, min(100.0, float(matches[-1])))
                except ValueError:
                    continue
                if abs(pct - state["pct"]) >= 0.5 or (
                        pct >= 100.0 and state["pct"] < 100.0):
                    state["pct"] = pct
                    detail = ""
                    if size_hint > 0:
                        elapsed = max(0.05, time.monotonic() - started)
                        sent = size_hint * (pct / 100.0)
                        speed = sent / elapsed
                        detail = _format_speed(speed)
                        if pct < 100.0 and speed > 0:
                            detail += " · ETA " + _format_eta(
                                (size_hint - sent) / speed)
                    _emit_progress(job, pct / 100.0, label, detail)
                    if pct >= state["milestone"]:
                        job.log(f"+ {label} upload {int(pct)}%"
                                + (f" · {detail}" if detail else ""))
                        state["milestone"] += 25
        except (OSError, ValueError):
            pass

    out_thread = threading.Thread(target=read_stdout, daemon=True,
                                  name="cinder-upload-stdout")
    err_thread = threading.Thread(target=read_stderr, daemon=True,
                                  name="cinder-upload-stderr")
    out_thread.start()
    err_thread.start()
    reason = ""
    try:
        while proc.poll() is None:
            if job.cancel_event.is_set():
                reason = "cancelled"
                job.log("!upload cancelled")
                _terminate_upload(proc)
                break
            if time.monotonic() - started > timeout:
                reason = "timeout"
                job.log(f"!upload timed out after {int(timeout)}s")
                _terminate_upload(proc)
                break
            time.sleep(0.1)
        rc = proc.poll()
        if rc is None:
            try:
                rc = proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                _terminate_upload(proc)
                rc = proc.poll()
        out_thread.join(timeout=2.0)
        err_thread.join(timeout=2.0)
    finally:
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass
    if reason == "cancelled":
        return 130, "upload cancelled"
    if reason == "timeout":
        return 124, f"upload timed out after {int(timeout)}s"
    body = bytes(state["stdout"]).decode("utf-8", "replace").strip()
    if rc == 0:
        _emit_progress(job, 1.0, label)
        return 0, body
    text = body or _clean_curl_stderr(bytes(state["stderr"]))
    return int(rc or 1), text or f"curl exited {rc}"


def upload(paths, csv_path: Path | None, job=None) -> tuple[bool, str]:
    creds = load_credentials(paths)
    name = str(creds.get("name") or "").strip()
    token = str(creds.get("token") or "").strip()
    if not name or not token:
        return False, "WiGLE API name/token not set (Cinder web UI → Nightrider keys)"
    target = csv_path or latest_file(paths)
    if target is None or not target.exists():
        return False, "no wardrive CSV to upload"
    if not has_observations(target):
        return False, ("CSV has no observations (check GPS fix and scan "
                       "before uploading)")
    if tool("curl") is None:
        return False, "curl is not installed"
    size = target.stat().st_size
    parts = _split_csv_file(target, WIGLE_MAX_BYTES)
    count = len(parts)
    curl_config = None
    try:
        curl_config = _curl_config([("user", f"{name}:{token}")])
        if job:
            job.log(f"$ upload {target.name} ({size} bytes)")
            if count > 1:
                job.log(f"+ split into {count} parts for WiGLE "
                        f"(max {WIGLE_MAX_BYTES // (1024 * 1024)} MiB/part)")
            job.log(f"+ WiGLE upload max {upload_max_time(size)}s for "
                    f"{size / (1024 * 1024):.1f} MB")
        messages: list[str] = []
        for index, part in enumerate(parts):
            part_size = part.stat().st_size
            max_time = upload_max_time(part_size)
            label = f"WiGLE {index + 1}/{count}" if count > 1 else "WiGLE"
            stage_job = (_StageJob(job, index / count, 1 / count, label)
                         if job is not None and count > 1 else job)
            if job and count > 1:
                job.log(f"$ upload {label}: {part.name} ({part_size} bytes)")
            argv = ["curl", "--progress-bar", "--show-error",
                    "--connect-timeout", "10", "--max-time", str(max_time),
                    "--config", str(curl_config),
                    "-F", f"file=@{part};type=text/csv",
                    "-F", "donate=" + ("on" if creds.get("donate") else "off"),
                    WIGLE_URL]
            rc, text = _run_upload_argv(argv, stage_job, label, max_time + 10,
                                        total_bytes=part_size)
            text = (text or "").strip()
            if job and text:
                job.log(text[:4000])
            if rc != 0:
                message = text or f"curl exited {rc}"
                return False, (f"part {index + 1}/{count}: {message}"
                               if count > 1 else message)
            try:
                data = json.loads(text)
            except ValueError:
                message = text or "invalid WiGLE response"
                return False, (f"part {index + 1}/{count}: {message}"
                               if count > 1 else message)
            if data.get("success"):
                messages.append(with_upload_stats(
                    str(data.get("message") or "upload accepted"), data))
                continue
            message = str(data.get("message") or data)
            if is_duplicate_response(message):
                messages.append("already uploaded (duplicate skipped)")
                continue
            return False, (f"part {index + 1}/{count}: {message}"
                           if count > 1 else message)
        return True, (messages[-1] if messages else "upload accepted")
    finally:
        _remove_temp_parts(parts, target)
        if curl_config is not None:
            try:
                curl_config.unlink(missing_ok=True)
            except OSError:
                pass

def _wifi_only_csv(path: Path) -> tuple[Path | None, bool]:
    """Return (file, temporary) containing only WIFI rows for WDGWars.

    WDGWars rejects BLE-only files; a mixed WiGLE CSV is reduced to its Wi-Fi
    rows in a private temporary file.  Both passes stream line by line so large
    90+ MB recordings do not have to fit in RAM.
    """
    try:
        with open(path, "r", encoding="utf-8", errors="replace",
                  newline="") as handle:
            has_wifi = False
            has_ble = False
            for index, line in enumerate(handle):
                if index < 2:
                    continue
                stripped = line.rstrip("\r\n")
                if not stripped:
                    continue
                if stripped.endswith(",WIFI"):
                    has_wifi = True
                elif stripped.endswith(",BLE"):
                    has_ble = True
                if has_wifi and has_ble:
                    break
    except OSError:
        return None, False
    if not has_wifi:
        return None, False
    if not has_ble:
        return path, False
    fd, name = tempfile.mkstemp(prefix="wdgwars-", suffix=".csv",
                                dir=str(path.parent))
    temp = Path(name)
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    try:
        with open(path, "r", encoding="utf-8", errors="replace",
                  newline="") as src, os.fdopen(fd, "w", encoding="utf-8",
                                               newline="") as dst:
            for index, line in enumerate(src):
                if index < 2 or line.rstrip("\r\n").endswith(",WIFI"):
                    if not line.endswith(("\n", "\r")):
                        line += "\n"
                    dst.write(line)
        return temp, True
    except OSError:
        try:
            temp.unlink()
        except OSError:
            pass
        return None, False


def _wdgwars_parts(path: Path, max_bytes: int) -> tuple[list[Path], list[Path]]:
    """Return (parts, temporary_paths) for WDGWars: Wi-Fi rows, under limit.

    Large files are filtered and split in a single streaming pass to avoid an
    intermediate full-file copy and keep memory use flat.
    """
    try:
        size = path.stat().st_size
    except OSError:
        return [], []
    if size <= max_bytes:
        wifi_csv, temporary = _wifi_only_csv(path)
        if wifi_csv is None:
            return [], []
        return [wifi_csv], ([wifi_csv] if temporary else [])
    parts: list[Path] = []
    handle = None
    current_size = 0

    def close_part() -> None:
        nonlocal handle
        if handle is not None:
            try:
                handle.close()
            finally:
                handle = None

    def cleanup() -> None:
        close_part()
        for part in parts:
            try:
                part.unlink()
            except OSError:
                pass
        parts.clear()

    try:
        with open(path, "r", encoding="utf-8", errors="replace",
                  newline="") as src:
            header = [src.readline()]
            if not header[0]:
                return [], []
            second = src.readline()
            if second:
                header.append(second)
            header_size = sum(len(line.encode("utf-8", "replace"))
                              for line in header)

            def open_part() -> None:
                nonlocal handle, current_size
                close_part()
                fd, name = tempfile.mkstemp(
                    prefix="upload-part-", suffix=".csv", dir=str(path.parent))
                try:
                    os.chmod(name, 0o600)
                except OSError:
                    pass
                handle = os.fdopen(fd, "w", encoding="utf-8", newline="")
                handle.writelines(header)
                current_size = header_size
                parts.append(Path(name))

            has_wifi = False
            for line in src:
                if not line.rstrip("\r\n").endswith(",WIFI"):
                    continue
                has_wifi = True
                if not line.endswith(("\n", "\r")):
                    line += "\n"
                line_size = len(line.encode("utf-8", "replace"))
                if (handle is None or (current_size > header_size
                                       and current_size + line_size > max_bytes)):
                    open_part()
                handle.write(line)
                current_size += line_size
            close_part()
            if not has_wifi or not parts:
                cleanup()
                return [], []
            return parts, list(parts)
    except OSError:
        cleanup()
        return [], []


def upload_wdgwars(paths, csv_path: Path | None = None,
                   job=None) -> tuple[bool, str]:
    key = load_wdgwars_key(paths)
    if not key:
        return False, "WDGWars API key not set (Cinder web UI → Nightrider keys)"
    if not re.fullmatch(r"[0-9a-fA-F]{64}", key):
        return False, "WDGWars key must be 64 hex characters"
    target = csv_path or latest_file(paths)
    if target is None or not target.exists():
        return False, "no wardrive CSV to upload"
    if job:
        job.log("+ preparing WDGWars CSV (Wi-Fi rows, 30 MiB parts)...")
    parts, temporary = _wdgwars_parts(target, WDGWARS_MAX_BYTES)
    if not parts:
        return False, "WDGWars needs a CSV with Wi-Fi rows"
    if tool("curl") is None:
        for temp in temporary:
            temp.unlink(missing_ok=True)
        return False, "curl is not installed"
    count = len(parts)
    size = sum(part.stat().st_size for part in parts)
    curl_config = None
    try:
        curl_config = _curl_config([("header", f"X-API-Key: {key}")])
        if job:
            job.log(f"$ upload wdgwars {target.name} "
                    f"({target.stat().st_size} bytes)")
            if count > 1:
                job.log(f"+ split into {count} parts for WDGWars "
                        f"(max {WDGWARS_MAX_BYTES // (1024 * 1024)} MiB/part)")
            job.log(f"+ WDGWars upload max {upload_max_time(size)}s for "
                    f"{size / (1024 * 1024):.1f} MB")
        messages: list[str] = []
        for index, part in enumerate(parts):
            part_size = part.stat().st_size
            max_time = upload_max_time(part_size)
            label = f"WDGWars {index + 1}/{count}" if count > 1 else "WDGWars"
            stage_job = (_StageJob(job, index / count, 1 / count, label)
                         if job is not None and count > 1 else job)
            if job and count > 1:
                job.log(f"$ upload {label}: {part.name} ({part_size} bytes)")
            argv = ["curl", "--progress-bar", "--show-error",
                    "--connect-timeout", "10", "--max-time", str(max_time),
                    "--config", str(curl_config),
                    "-F", f"file=@{part};type=text/csv",
                    WDGWARS_URL]
            rc, text = _run_upload_argv(argv, stage_job, label, max_time + 10,
                                        total_bytes=part_size)
            text = (text or "").strip()
            if job and text:
                job.log(text[:4000])
            if rc != 0:
                message = text or f"curl exited {rc}"
                return False, (f"part {index + 1}/{count}: {message}"
                               if count > 1 else message)
            try:
                data = json.loads(text)
            except ValueError:
                message = text or "invalid WDGWars response"
                return False, (f"part {index + 1}/{count}: {message}"
                               if count > 1 else message)
            if data.get("ok") is True:
                messages.append(with_upload_stats(
                    str(data.get("message") or "upload accepted"), data))
                continue
            message = str(data.get("message") or data.get("error") or data)
            if is_duplicate_response(message):
                messages.append("already uploaded (duplicate skipped)")
                continue
            return False, (f"part {index + 1}/{count}: {message}"
                           if count > 1 else message)
        return True, (messages[-1] if messages else "upload accepted")
    finally:
        for temp in temporary:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
        if curl_config is not None:
            try:
                curl_config.unlink(missing_ok=True)
            except OSError:
                pass


def _curl_http_json(argv: list[str], timeout: float = 20.0
                    ) -> tuple[int, str, str]:
    """Run curl with a trailing HTTP-code line; return (status, body, error)."""
    argv = [*argv, "-w", "\n__HTTP__%{http_code}"]
    _rc, out, err = run(argv, timeout=timeout)
    text = (out or "").strip()
    status = 0
    if "__HTTP__" in text:
        body, tail = text.rsplit("__HTTP__", 1)
        body = body.rstrip("\n")
        try:
            status = int(tail.strip().splitlines()[0])
        except (ValueError, IndexError):
            status = 0
    else:
        body = text
    return status, body, (err or "").strip()


def validate_wigle_key(paths, job=None) -> tuple[bool, str]:
    creds = load_credentials(paths)
    name = str(creds.get("name") or "").strip()
    token = str(creds.get("token") or "").strip()
    if not name or not token:
        message = "WiGLE API name/token not set"
        if job:
            job.log("! " + message)
        return False, message
    if tool("curl") is None:
        return False, "curl is not installed"
    if job:
        job.log("$ test WiGLE key (GET /api/v2/profile/user)")
    config = _curl_config([("user", f"{name}:{token}")])
    try:
        argv = ["curl", "-sS", "--connect-timeout", "8", "--max-time", "20",
                "--config", str(config),
                "https://api.wigle.net/api/v2/profile/user"]
        status, body, error = _curl_http_json(argv)
    finally:
        config.unlink(missing_ok=True)
    detail = ""
    try:
        data = json.loads(body) if body else {}
    except ValueError:
        data = {}
    if isinstance(data, dict):
        user = data.get("user") if isinstance(data.get("user"), dict) else {}
        detail = str(user.get("displayName") or user.get("nickName")
                     or user.get("name") or data.get("message") or "").strip()
    if status == 200:
        message = "WiGLE key valid" + (f" ({detail[:40]})" if detail else "")
        if job:
            job.log("+ " + message)
        return True, message
    if status in (401, 403):
        message = f"WiGLE key invalid or unauthorized (HTTP {status})"
    elif status:
        message = (f"WiGLE key check failed (HTTP {status})"
                   + (f": {detail[:60]}" if detail else ""))
    else:
        message = "WiGLE key check failed" + (f": {(error or body)[:80]}"
                                               if (error or body) else "")
        if job:
            job.log("!" + message)
        return False, message
    if job:
        job.log("!" + message)
    return False, message


def validate_wdgwars_key(paths, job=None) -> tuple[bool, str]:
    key = load_wdgwars_key(paths)
    if not key:
        message = "WDGWars API key not set"
        if job:
            job.log("! " + message)
        return False, message
    if not re.fullmatch(r"[0-9a-fA-F]{64}", key):
        message = "WDGWars key must be 64 hex characters"
        if job:
            job.log("! " + message)
        return False, message
    if tool("curl") is None:
        return False, "curl is not installed"
    if job:
        job.log("$ test WDGWars key (GET /api/me)")
    config = _curl_config([("header", f"X-API-Key: {key}")])
    try:
        argv = ["curl", "-sS", "--connect-timeout", "8", "--max-time", "20",
                "--config", str(config), "https://wdgwars.pl/api/me"]
        status, body, error = _curl_http_json(argv)
    finally:
        config.unlink(missing_ok=True)
    detail = ""
    try:
        data = json.loads(body) if body else {}
    except ValueError:
        data = {}
    if isinstance(data, dict):
        user = data.get("user") if isinstance(data.get("user"), dict) else {}
        detail = str(data.get("message") or data.get("error")
                     or user.get("username") or user.get("name") or "").strip()
    if status == 200:
        message = "WDGWars key valid" + (f" ({detail[:40]})" if detail else "")
        if job:
            job.log("+ " + message)
        return True, message
    if status in (401, 403):
        message = ("WDGWars key invalid"
                   + (f": {detail[:60]}" if detail else f" (HTTP {status})"))
    elif status:
        message = (f"WDGWars key check failed (HTTP {status})"
                   + (f": {detail[:60]}" if detail else ""))
    else:
        message = "WDGWars key check failed" + (f": {(error or body)[:80]}"
                                                 if (error or body) else "")
        if job:
            job.log("!" + message)
        return False, message
    if job:
        job.log("!" + message)
    return False, message


def test_keys(paths, job=None) -> tuple[bool, str]:
    """Validate configured WiGLE/WDGWars keys without uploading a CSV."""
    keys = upload_key_status(paths)
    results: list[tuple[str, bool, str]] = []
    if keys["wigle"] or not keys["wdgwars"]:
        try:
            ok, message = validate_wigle_key(paths, job)
        except Exception as exc:  # noqa: BLE001 - network/JSON boundary
            ok, message = False, str(exc)
        results.append(("WiGLE", ok, message))
    if keys["wdgwars"] or not keys["wigle"]:
        try:
            ok, message = validate_wdgwars_key(paths, job)
        except Exception as exc:  # noqa: BLE001 - network/JSON boundary
            ok, message = False, str(exc)
        results.append(("WDGWars", ok, message))
    if not results:
        return False, "no API keys configured"
    summary = "\n".join(
        f"{name}: {'OK' if ok else 'FAIL'} — {message}"
        for name, ok, message in results)
    return any(ok for _n, ok, _m in results), summary


def upload_key_status(paths) -> dict:
    """Return which upload services have credentials saved, without exposing them."""
    creds = load_credentials(paths)
    name = str(creds.get("name") or "").strip()
    token = str(creds.get("token") or "").strip()
    key = str(load_wdgwars_key(paths) or "").strip()
    return {
        "wigle": bool(name and token),
        "wdgwars": bool(key),
        "wdgwars_valid": bool(re.fullmatch(r"[0-9a-fA-F]{64}", key)),
    }


def upload_both(paths, csv_path: Path | None = None,
                job=None) -> tuple[bool, str]:
    """Upload to WiGLE and WDGWars, reporting each result separately."""
    results = []
    services = (("WiGLE", upload), ("WDGWars", upload_wdgwars))
    total = len(services)
    target = csv_path or latest_file(paths)
    keys = upload_key_status(paths)
    for index, (name, fn) in enumerate(services):
        stage_job = (_StageJob(job, index / total, 1 / total, name)
                     if job is not None else None)
        if job:
            _emit_progress(job, index / total, f"{name} starting...")
            job.log(f"+ {name} upload starting")
        try:
            ok, message = fn(paths, target, stage_job)
        except Exception as exc:
            ok, message = False, str(exc)
        results.append((name, ok, message))
        if target is not None:
            attempted = (keys["wigle"] if name == "WiGLE" else
                         bool(keys["wdgwars"] and keys["wdgwars_valid"]))
            record_upload_result(paths, target, name, ok, message,
                                 attempted=attempted)
        if job:
            _emit_progress(job, (index + 1) / total,
                           f"{name} {'done' if ok else 'failed'}")
            job.log(f"{'+' if ok else '!'}{name}: {message}")
    summary = "\n".join(
        f"{name}: {'OK' if ok else 'FAIL'} — {message}"
        for name, ok, message in results)
    return any(ok for _name, ok, _message in results), summary


# ---------------------------------------------------------------------------
# local web UI and phone GPS


def _local_ip() -> str:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("192.0.2.1", 9))
            return sock.getsockname()[0]
        finally:
            sock.close()
    except OSError:
        return "127.0.0.1"


def qr_matrix(text: str) -> list[list[bool]]:
    try:
        import qrcode
    except ImportError:
        return []
    code = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M,
                         box_size=1, border=0)
    code.add_data(text)
    code.make(fit=True)
    return [[bool(cell) for cell in row] for row in code.get_matrix()]


class WardriveWeb:
    def __init__(self, paths, gps: GpsReader, stats=None):
        self.paths = paths
        self.gps = gps
        self.stats = stats
        self.token = secrets.token_urlsafe(9)
        self.server: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.port = 0
        self.scheme = "https"
        self.error = ""
        self._cert_dir = wardrive_dir(paths)

    def start(self) -> bool:
        from .tls_server import SecureThreadingHTTPServer
        handler = _handler_for(self)
        cert = self._cert()
        if cert is not None:
            cert_path, key_path = cert
            server = None
            try:
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ctx.load_cert_chain(cert_path, key_path)
                server = SecureThreadingHTTPServer(
                    ("0.0.0.0", 8443), handler, ctx)
                self.server = server
                self.port, self.scheme = 8443, "https"
            except (OSError, ssl.SSLError) as exc:
                self.error = f"https: {exc}"
                if server is not None:
                    try:
                        server.server_close()
                    except OSError:
                        pass
                self.server = None
        if self.server is None:
            try:
                self.server = SecureThreadingHTTPServer(
                    ("0.0.0.0", 8090), handler)
                self.port, self.scheme = 8090, "http"
            except OSError as exc:
                self.error = f"listen: {exc}"
                return False
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       name="cinder-wardrive-web", daemon=True)
        self.thread.start()
        return True

    def stop(self) -> None:
        if self.server is not None:
            try:
                self.server.shutdown()
                self.server.server_close()
            except OSError:
                pass
            self.server = None
        if self.thread is not None:
            self.thread.join(timeout=2)
            self.thread = None

    def _cert(self) -> tuple[Path, Path] | None:
        if tool("openssl") is None:
            return None
        self._cert_dir.mkdir(parents=True, exist_ok=True)
        cert = self._cert_dir / "wardrive-cert.pem"
        key = self._cert_dir / "wardrive-key.pem"
        if cert.exists() and key.exists():
            return cert, key
        rc, _, _ = run([
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-days", "3650", "-subj", "/CN=cinder-wardrive",
            "-addext", f"subjectAltName=IP:{_local_ip()}",
            "-keyout", str(key), "-out", str(cert),
        ], timeout=30)
        if rc == 0 and cert.exists() and key.exists():
            return cert, key
        return None

    def base(self, path: str) -> str:
        return f"{self.scheme}://{_local_ip()}:{self.port}{path}?token={self.token}"

    def gps_url(self) -> str:
        return self.base("/gps")

    def keys_url(self) -> str:
        return self.base("/")

    def status(self) -> dict:
        return {
            "running": self.server is not None,
            "scheme": self.scheme,
            "port": self.port,
            "error": self.error,
            "token": self.token,
            "gps": self.gps.status(),
            "session": self.stats() if self.stats else {},
        }


def _gps_values(query: dict) -> tuple[float, float, float, float, bool]:
    lat = query["lat"][0]
    lon = query["lon"][0]
    accuracy = query.get("acc", query.get("accuracy", ["0"]))[0] or 0
    altitude = query.get("alt", query.get("altitude", ["0"]))[0] or 0
    lat_f, lon_f, acc_f, alt_f = GpsReader._valid_coords(
        lat, lon, accuracy, altitude)
    manual = str(query.get("manual", ["0"])[0]).lower() in ("1", "true", "yes")
    return lat_f, lon_f, acc_f, alt_f, manual


def _handler_for(web: WardriveWeb):
    class Handler(BaseHTTPRequestHandler):
        server_version = "CinderWardrive/1.0"

        def log_message(self, *_args) -> None:
            return

        def _token_ok(self) -> bool:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            supplied = str(query.get("token", [""])[0])
            return bool(supplied) and hmac.compare_digest(
                supplied.encode("utf-8"), str(web.token).encode("utf-8"))

        def _send(self, code: int, body: str, ctype: str = "text/html") -> None:
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            path = urllib.parse.urlparse(self.path).path
            if path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            if not self._token_ok():
                self._send(403, "<h1>token required</h1>")
                return
            if path == "/gps/update":
                query = urllib.parse.parse_qs(
                    urllib.parse.urlparse(self.path).query)
                try:
                    lat, lon, accuracy, altitude, manual = _gps_values(query)
                    web.gps.phone_update(lat, lon, accuracy, altitude,
                                         manual=manual)
                except (KeyError, IndexError, TypeError, ValueError):
                    self._send(400, '{"ok":false}', "application/json")
                    return
                if query.get("beacon"):
                    self.send_response(204)
                    self.end_headers()
                    return
                self._send(200, '{"ok":true}', "application/json")
                return
            if path == "/gps":
                query = urllib.parse.parse_qs(
                    urllib.parse.urlparse(self.path).query)
                if "lat" in query and "lon" in query:
                    try:
                        lat, lon, accuracy, altitude, manual = _gps_values(query)
                        web.gps.phone_update(lat, lon, accuracy, altitude,
                                             manual=manual)
                    except (KeyError, IndexError, TypeError, ValueError):
                        self._send(400, "bad coordinates", "text/plain")
                        return
                    self._send(200, "OK", "text/plain")
                    return
                self._send(200, _gps_page(web))
            elif path == "/status":
                self._send(200, json.dumps(web.status()), "application/json")
            else:
                self._send(200, _keys_page(web))

        def do_POST(self) -> None:
            path = urllib.parse.urlparse(self.path).path
            if not self._token_ok():
                self._send(403, "<h1>token required</h1>")
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                length = 0
            body = self.rfile.read(max(0, min(length, 16384)))
            if path == "/gps/update":
                try:
                    data = json.loads(body.decode("utf-8"))
                    web.gps.phone_update(float(data["lat"]), float(data["lon"]),
                                         float(data.get("accuracy") or 0),
                                         float(data.get("altitude") or 0),
                                         manual=bool(data.get("manual")))
                    self._send(200, '{"ok":true}', "application/json")
                except (ValueError, KeyError, TypeError):
                    self._send(400, '{"ok":false}', "application/json")
                return
            if path == "/keys":
                form = urllib.parse.parse_qs(body.decode("utf-8", "replace"))
                name = form.get("name", [""])[0].strip()
                token = form.get("token", [""])[0].strip()
                wdgwars = form.get("wdgwars_key", [""])[0].strip()
                donate = form.get("donate", [""])[0] in ("on", "1", "yes")
                if name or token:
                    save_credentials(web.paths, name, token, donate)
                if wdgwars:
                    save_wdgwars_key(web.paths, wdgwars)
                self.send_response(303)
                self.send_header("Location", web.base("/"))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path == "/upload":
                target = latest_file(web.paths)
                stats = web.stats() if web.stats else {}
                active = str(stats.get("file") or "")
                if target is not None and stats.get("running") and active == target.name:
                    self._send(409, _result_page(
                        False, "stop the active recording before uploading it"))
                    return
                ok, message = upload_both(web.paths, target)
                self._send(200, _result_page(ok, message))
                return
            self._send(404, "not found")

    return Handler


def _html(title: str, body: str) -> str:
    return ("<!doctype html><html><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{html.escape(title)}</title><style>"
            ":root{color-scheme:dark}"
            "body{background:#0b0e11;color:#eef2ee;font:16px system-ui;margin:0;padding:18px}"
            "a{color:#3ee0c2}.box{max-width:720px;margin:auto}"
            "h1{color:#3ee0c2;font-size:24px;margin:0 0 2px;letter-spacing:.04em}"
            "h2{color:#aebbb3;font-size:13px;text-transform:uppercase;letter-spacing:.12em;margin:24px 0 8px}"
            ".sub{color:#7a867e;font-size:12px;letter-spacing:.08em;text-transform:uppercase}"
            ".grid{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin:16px 0}"
            ".stat{background:#15191d;border:1px solid #2a333a;border-radius:8px;padding:10px}"
            ".stat span{display:block;color:#7a867e;font-size:10px;letter-spacing:.1em;text-transform:uppercase}"
            ".stat b{display:block;font-size:24px;color:#eef2ee;margin-top:2px}"
            ".chip{display:inline-block;border:1px solid #2a333a;border-radius:999px;padding:4px 10px;margin:2px 6px 2px 0;font-size:12px;color:#aebbb3}"
            ".chip.live{border-color:#3ee0c2;color:#3ee0c2}.chip.warn{border-color:#e8b254;color:#e8b254}"
            ".chip.bad{border-color:#e8645a;color:#e8645a}"
            "table{width:100%;border-collapse:collapse;font-size:13px}"
            "th,td{padding:7px 4px;border-bottom:1px solid #222a30;text-align:left}"
            "th{color:#7a867e;font-size:10px;text-transform:uppercase;letter-spacing:.1em}"
            "td.mono,code{font-family:ui-monospace,monospace;color:#3ee0c2;word-break:break-all}"
            ".muted{color:#7a867e;font-size:12px}.ok{color:#3ee0c2}.warn{color:#e8b254}.bad{color:#e8645a}"
            "label{display:block;color:#aebbb3;font-size:12px;margin-top:10px}"
            "input{width:100%;box-sizing:border-box;padding:10px;margin:4px 0 10px;background:#15191d;"
            "color:#eef2ee;border:1px solid #3a444b;border-radius:6px}"
            "button{padding:10px 16px;background:#3ee0c2;color:#07110f;border:0;"
            "border-radius:6px;font-weight:700;margin:4px 6px 4px 0}"
            "button.ghost{background:#15191d;color:#eef2ee;border:1px solid #3a444b}"
            "button.stop{background:#e8645a}"
            "</style></head><body>"
            f"<div class='box'><div class='sub'>CINDER · NIGHTRIDER</div>"
            f"<h1>{html.escape(title)}</h1>{body}</div></body></html>")


def _feed_html(feed: list) -> str:
    out = []
    for row in feed:
        kind = str(row.get("type", ""))
        colour = "ok" if kind == "BLE" else ""
        out.append(
            "<tr><td class='" + colour + "'>" + html.escape(kind) + "</td>"
            "<td>" + html.escape(str(row.get("name", ""))) + "</td>"
            "<td class='mono'>" + html.escape(str(row.get("mac", ""))) + "</td>"
            "<td>" + html.escape(str(row.get("dbm", ""))) + " dBm</td>"
            "<td>" + html.escape(str(row.get("channel", ""))) + "</td>"
            "<td>" + html.escape(str(row.get("security", ""))) + "</td></tr>")
    return "".join(out)


def _keys_page(web: WardriveWeb) -> str:
    creds = load_credentials(web.paths)
    rows = files(web.paths)
    last = rows[0].name if rows else "none"
    stats = web.stats() if web.stats else {}
    wifi_count = stats.get("wifi", 0)
    ble_count = stats.get("ble", 0)
    open_count = stats.get("open", 0)
    row_count = stats.get("rows", 0)
    gps_text = html.escape(str(stats.get("gps") or web.gps.status()))
    gps_source = html.escape(str(stats.get("gps_source", "auto")))
    feed = _feed_html(stats.get("feed", []))
    filename = html.escape(str(stats.get("file") or last))
    wdgwars_set = bool(load_wdgwars_key(web.paths))
    body = f"""
<div class='grid'>
 <div class='stat'><span>Wi-Fi</span><b id='wifi'>{wifi_count}</b></div>
 <div class='stat'><span>BLE</span><b id='ble'>{ble_count}</b></div>
 <div class='stat'><span>Open</span><b id='open'>{open_count}</b></div>
 <div class='stat'><span>Rows</span><b id='rows'>{row_count}</b></div>
</div>
<p><span class='chip live' id='live'>LIVE</span>
<span class='chip' id='gps'>{gps_text}</span></p>
<p class='muted'>File: <code id='file'>{filename}</code></p>
<p class='muted'>GPS source: <code>{gps_source}</code> · change it in the
Cinder web UI → Nightrider keys.</p>
<h2>Live feed</h2>
<table><thead><tr><th>Type</th><th>Name</th><th>MAC</th><th>RSSI</th><th>Ch</th><th>Security</th></tr></thead>
<tbody id='feed'>{feed}</tbody></table>
<p class='muted'>Phone GPS: <a href='/gps?token={web.token}'>open the GPS page</a>.
Keep it in the foreground while driving.</p>
<h2>Upload keys</h2>
<p class='muted'>The same keys are available in the Cinder web UI → Nightrider keys.</p>
<form method='post' action='/keys?token={web.token}'>
<label>WiGLE API name</label><input name='name' value='{html.escape(str(creds.get("name", "")))}'>
<label>WiGLE API token</label><input name='token' type='password'
 value='{html.escape(str(creds.get("token", "")))}'>
<label>WDGWars API key {("<span class='ok'>SET</span>" if wdgwars_set else "<span class='warn'>not set</span>")} (64 hex; leave blank to keep)</label>
<input name='wdgwars_key' type='password' autocomplete='off'
 placeholder='{'saved — leave blank' if wdgwars_set else '64 hex key'}'>
<label><input type='checkbox' name='donate' value='on'
 {'checked' if creds.get('donate') else ''}> donate data (public WiGLE)</label>
<button>Save keys</button></form>
<p>Latest file: <code>{html.escape(last)}</code></p>
<form method='post' action='/upload?token={web.token}'><button>Upload to WiGLE + WDGWars</button></form>
<script>
const TOKEN='{web.token}';
function esc(value){{return String(value??'').replace(/[&<>"']/g,
 c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));}}
function feedRows(rows){{return (rows||[]).map(f=>'<tr><td>'+esc(f.type)+'</td><td>'+
 esc(f.name)+'</td><td class="mono">'+esc(f.mac)+'</td><td>'+esc(f.dbm)+
 ' dBm</td><td>'+esc(f.channel||'')+'</td><td>'+esc(f.security||'')+'</td></tr>').join('');}}
async function refresh(){{try{{
 const r=await fetch('/status?token='+encodeURIComponent(TOKEN),{{cache:'no-store'}});
 const d=await r.json(); const s=d.session||{{}};
 for (const key of ['wifi','ble','open','rows']) {{
   const el=document.getElementById(key); if(el) el.textContent=s[key]??0;
 }}
 const g=document.getElementById('gps'); if(g) g.textContent=d.gps||s.gps||'NO FIX';
 const file=document.getElementById('file'); if(file) file.textContent=s.file||'none';
 const feed=document.getElementById('feed'); if(feed) feed.innerHTML=feedRows(s.feed);
 const live=document.getElementById('live');
 if(live){{ live.textContent=s.running?'LIVE':'IDLE';
   live.className='chip '+(s.running?'live':''); }}
}}catch(e){{}}}}
setInterval(refresh,2000); refresh();
</script>
"""
    return _html("Nightrider", body)


def _gps_page(web: WardriveWeb) -> str:
    return _html("Phone GPS", f"""
<p>Keep this page open and the screen awake while driving. Cinder only tags
observations while the fix is fresh; it stops tagging after 30 seconds without
an update.</p>
<p><span class='chip' id='live'>WAITING</span>
<span class='muted' id='coords'>no fix yet</span></p>
<p><button id='start'>START GPS</button>
<button id='stop' class='ghost'>STOP</button></p>
<p class='muted'>If the browser blocks location on a self-signed certificate,
use the manual fields below.</p>
<h2>Manual position</h2>
<label>Latitude</label><input id='mlat' inputmode='decimal' placeholder='40.12345'>
<label>Longitude</label><input id='mlon' inputmode='decimal' placeholder='-75.12345'>
<button class='ghost' id='send'>Send manual</button>
<script>
const TOKEN='{web.token}';
let watch=null, wake=null, started=false, lastFixAt=0, restartTimer=null;
function status(text, cls){{
 const el=document.getElementById('live');
 if(el){{el.textContent=text;el.className='chip '+(cls||'');}}
}}
function gpsQuery(lat,lon,acc,alt,manual){{
 return new URLSearchParams({{token:TOKEN,lat:lat,lon:lon,
  accuracy:acc||0,altitude:alt||0,manual:manual?'1':'0'}}).toString();
}}
function post(lat,lon,acc,alt,manual){{
 const qs=gpsQuery(lat,lon,acc,alt,manual);
 return fetch('/gps/update?'+qs,{{cache:'no-store'}}).then(async r=>{{
  const text=await r.text();
  let data={{}}; try{{data=JSON.parse(text);}}catch(e){{}}
  if(!r.ok || data.ok===false){{
   throw new Error((r.status||'')+' '+(data.error||text.slice(0,60)));
  }}
  document.getElementById('coords').textContent=
   lat.toFixed(6)+', '+lon.toFixed(6)+' ±'+Math.round(acc||0)+'m';
 }});
}}
function beacon(lat,lon,acc,alt,manual){{
 const img=new Image();
 img.src='/gps/update?'+gpsQuery(lat,lon,acc,alt,manual)+
  '&beacon=1&r='+Math.random();
}}
async function keepAwake(){{
 try {{
  if ('wakeLock' in navigator) {{
   wake = await navigator.wakeLock.request('screen');
   wake.addEventListener('release', ()=>{{ wake=null; }});
  }}
 }} catch(e) {{}}
}}
function stopWatch(){{
 if(watch!==null){{navigator.geolocation.clearWatch(watch);watch=null;}}
}}
function onGeoError(e){{
 status('GPS: '+e.message,'bad');
}}
function sendPos(p){{
 const c=p.coords;
 lastFixAt=Date.now();
 status('SENDING','live');
 post(c.latitude,c.longitude,c.accuracy,c.altitude,false)
  .then(()=>status('LIVE','live'))
  .catch(e=>{{ beacon(c.latitude,c.longitude,c.accuracy,c.altitude,false);
            status('SENT · '+e.message,'warn'); }});
}}
function startWatch(){{
 if(!navigator.geolocation){{status('NO GEOLOCATION','bad');return;}}
 started=true;
 keepAwake();
 stopWatch();
 watch=navigator.geolocation.watchPosition(sendPos,onGeoError,
  {{enableHighAccuracy:true,maximumAge:0,timeout:20000}});
 navigator.geolocation.getCurrentPosition(sendPos,()=>{{}},
  {{enableHighAccuracy:true,timeout:20000}});
 if(restartTimer) clearInterval(restartTimer);
 restartTimer=setInterval(()=>{{
  if(!started || document.visibilityState!=='visible') return;
  const age=lastFixAt?(Date.now()-lastFixAt)/1000:999;
  if(age>25) startWatch();
 }}, 15000);
}}
function stop(){{
 started=false;
 stopWatch();
 if(restartTimer){{clearInterval(restartTimer);restartTimer=null;}}
 status('STOPPED','warn');
}}
setInterval(()=>{{
 if(!started) return;
 const age=lastFixAt?Math.round((Date.now()-lastFixAt)/1000):null;
 if(age===null) status('WAITING FOR GPS','warn');
 else if(age<=10) status('LIVE · '+age+'s','live');
 else if(age<=30) status('STALE · '+age+'s','warn');
 else status('NO UPDATES · '+age+'s','bad');
}},1000);
document.addEventListener('visibilitychange',()=>{{
 if(document.visibilityState==='visible' && started){{
  keepAwake();
  const age=lastFixAt?(Date.now()-lastFixAt)/1000:999;
  if(age>10) startWatch();
 }}
}});
document.getElementById('start').onclick=startWatch;
document.getElementById('stop').onclick=stop;
document.getElementById('send').onclick=function(){{
 const lat=parseFloat(document.getElementById('mlat').value);
 const lon=parseFloat(document.getElementById('mlon').value);
 if(!isFinite(lat)||!isFinite(lon)){{status('BAD COORDS','bad');return;}}
 post(lat,lon,0,0,true).then(()=>status('MANUAL','warn'))
  .catch(e=>status('SEND FAILED · '+e.message,'bad'));
}};
</script>""")


def _result_page(ok: bool, message: str) -> str:
    lines = "<br>".join(html.escape(line) for line in message.splitlines())
    return _html("CINDER upload",
                 f"<p><strong>{'OK' if ok else 'FAILED'}</strong></p>"
                 f"<p><code>{lines}</code></p>"
                 f"<p><a style='color:#3ee0c2' href='/'>Back</a></p>")


# ---------------------------------------------------------------------------
# session


class WardriveSession:
    def __init__(self, paths, scanner):
        self.paths = paths
        self.scanner = scanner
        self.gps = GpsReader()
        self.recorder = WardriveRecorder(paths, scanner, self.gps)
        self.web: WardriveWeb | None = None
        self.error = ""

    def start(self) -> bool:
        self.web = WardriveWeb(self.paths, self.gps)
        if not self.web.start():
            self.error = self.web.error
            return False
        self.recorder.start()
        return True

    def stop(self) -> None:
        self.recorder.stop()
        if self.web is not None:
            self.web.stop()
            self.web = None

    @property
    def running(self) -> bool:
        return self.recorder.running

    def status(self) -> dict:
        return {
            "running": self.running,
            "records": self.recorder.observations,
            "networks": len(self.recorder.networks),
            "file": self.recorder.file.name if self.recorder.file else "",
            "gps": self.gps.status(),
            "web": self.web.status() if self.web else {},
            "error": self.error or self.recorder.last_error,
        }
