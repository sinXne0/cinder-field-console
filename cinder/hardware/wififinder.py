"""Wi-Fi signal finder.

A single omnidirectional antenna cannot give a bearing.  This module does the
honest alternative: it locks one SSID/BSSID and tracks its RSSI while you walk,
so the peak tells you when you are on top of the signal.  The current AP can be
sampled from ``iw link``; other APs come from a passive ``iw scan dump``.

Everything is local: ``iw`` plus, optionally, ``aplay`` for Geiger-style clicks
that speed up as the signal gets stronger.  No internet connection is required.
"""

from __future__ import annotations

import math
import re
import shutil
import statistics
import threading
import time
from collections import deque
from dataclasses import dataclass

from ..config import Paths
from . import wifi
from .capability import run
from .geiger import Geiger, GeigerError, clicks_per_minute

SIGNAL_RE = re.compile(r"signal:\s*(-?\d+)\s*dBm", re.I)
BSSID_RE = re.compile(r"Connected to\s+([0-9a-f:]{17})", re.I)
DUMP_BSS_RE = re.compile(r"^BSS\s+([0-9a-fA-F:]{17})")
DUMP_SIGNAL_RE = re.compile(r"signal:\s*(-?\d+(?:\.\d+)?)\s*dBm")
DUMP_SSID_RE = re.compile(r"SSID:\s*(.*)$")


class FinderError(RuntimeError):
    pass


@dataclass
class FinderTarget:
    ssid: str
    bssid: str = ""
    channel: str = ""
    security: str = ""
    signal: int = 0

    @property
    def display(self) -> str:
        return self.ssid or "<hidden>"

    @property
    def detail(self) -> str:
        bits = [self.bssid or "no BSSID"]
        if self.channel:
            bits.append(f"ch{self.channel}")
        if self.security:
            bits.append(self.security)
        return "  ".join(bits)


def _refresh_scan(iface: str) -> tuple[bool, str]:
    """Ask for a fresh scan using NetworkManager, or `iw` as a fallback.

    The fallback keeps the finder working offline when NetworkManager is not
    managing the radio; the process runs as root, so the trigger is permitted.
    """
    try:
        ok, message = wifi.rescan(iface)
    except Exception as exc:
        ok, message = False, str(exc)
    if ok:
        return True, message
    if not iface:
        return False, message
    rc, out, err = run(["iw", "dev", iface, "scan", "trigger"], timeout=3)
    if rc == 0:
        return True, "scan triggered"
    return False, (err or out).strip() or message or "scan failed"


def _link_signal(iface: str) -> tuple[int | None, str]:
    rc, out, _ = run(["iw", "dev", iface, "link"], timeout=3)
    if rc != 0:
        return None, ""
    signal = SIGNAL_RE.search(out)
    bssid = BSSID_RE.search(out)
    return (int(signal.group(1)) if signal else None,
            bssid.group(1).lower() if bssid else "")


def _scan_dump(iface: str) -> dict[str, tuple[str, int]]:
    """Parse ``iw dev <iface> scan dump`` into BSSID -> (SSID, dBm).

    A scan dump is passive: it reads the driver's last scan instead of sending
    probe requests.  It reports real dBm, unlike NetworkManager's 0-100
    quality percentage.
    """
    rc, out, _ = run(["iw", "dev", iface, "scan", "dump"], timeout=6)
    if rc != 0:
        return {}
    found: dict[str, tuple[str, int]] = {}
    bssid = ""
    ssid = ""
    dbm: int | None = None
    for line in out.splitlines():
        header = DUMP_BSS_RE.match(line.strip())
        if header:
            if bssid and dbm is not None:
                found[bssid] = (ssid, dbm)
            bssid = header.group(1).lower()
            ssid = ""
            dbm = None
            continue
        if not bssid:
            continue
        signal = DUMP_SIGNAL_RE.search(line)
        if signal:
            dbm = int(round(float(signal.group(1))))
            continue
        name = DUMP_SSID_RE.search(line)
        if name:
            ssid = name.group(1).strip()
    if bssid and dbm is not None:
        found[bssid] = (ssid, dbm)
    return found


def dbm_from_quality(percent: float) -> int:
    """Invert ``wifi.signal_from_dbm`` (0-100 quality -> approximate dBm)."""
    value = max(0.0, min(100.0, float(percent)))
    return int(round(value * 0.6 - 90.0))


def distance_for(rssi: float, tx_power: float = -59.0,
                 path_loss: float = 2.0) -> float:
    return 10.0 ** ((tx_power - float(rssi)) / (10.0 * path_loss))


def uncertainty_for(distance: float) -> float:
    return max(0.4, distance * 0.25 + 0.3)


class SignalFinder:
    def __init__(self, paths: Paths | None = None, sim: bool = False,
                 sound: bool = False):
        self.paths = paths
        self.sim = sim
        self.iface = "sim0" if sim else wifi.managed_iface()
        self.target: FinderTarget | None = None
        self.running = False
        self.error = ""
        self.rssi: int | None = None
        self.smoothed: float | None = None
        self.peak: int | None = None
        self.tx_power = -59.0
        self.path_loss = 2.0
        self.sound = bool(sound)
        self.geiger = Geiger()
        self.samples: deque[tuple[float, int]] = deque(maxlen=240)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last = 0.0

    def set_target(self, target: FinderTarget) -> None:
        self.target = target
        self.rssi = None
        self.smoothed = None
        self.peak = None
        self.samples.clear()
        self.error = ""

    def calibrate(self, distance_m: float) -> None:
        if self.rssi is None:
            raise FinderError("no RSSI yet")
        distance = max(0.2, min(30.0, float(distance_m)))
        self.tx_power = max(-100.0, min(-20.0,
                                        self.rssi + 10.0 * self.path_loss *
                                        math.log10(distance)))

    def set_sound(self, enabled: bool) -> None:
        """Turn the Geiger clicks on or off, starting/stopping them live."""
        self.sound = bool(enabled)
        if not self.sound or self.sim or not self.running:
            self.geiger.stop()
            return
        try:
            self.geiger.start()
        except GeigerError as exc:
            self.sound = False
            self.geiger.error = str(exc)

    def start(self) -> None:
        if self.target is None:
            raise FinderError("choose a target first")
        if self.running:
            return
        if not self.iface:
            raise FinderError("no managed Wi-Fi interface")
        self._stop.clear()
        self.error = ""
        self.geiger.update(self.rssi)
        if self.sound and not self.sim:
            try:
                self.geiger.start()
            except GeigerError as exc:
                self.sound = False
                self.geiger.error = str(exc)
        self._thread = threading.Thread(target=self._loop, name="cinder-finder",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None
        self.geiger.stop()
        self.running = False

    def snapshot(self) -> dict:
        distance = None
        uncertainty = None
        if self.smoothed is not None:
            distance = distance_for(self.smoothed, self.tx_power, self.path_loss)
            uncertainty = uncertainty_for(distance)
        trend = "steady"
        if len(self.samples) >= 4:
            recent = [row[1] for row in list(self.samples)[-4:]]
            delta = recent[-1] - sum(recent[:-1]) / len(recent[:-1])
            if delta > 1.0:
                trend = "hotter"
            elif delta < -1.0:
                trend = "colder"
        return {
            "running": self.running,
            "iface": self.iface,
            "target": {
                "ssid": self.target.display if self.target else "",
                "bssid": self.target.bssid if self.target else "",
                "channel": self.target.channel if self.target else "",
                "security": self.target.security if self.target else "",
            } if self.target else None,
            "rssi": self.rssi,
            "smoothed": round(self.smoothed, 1) if self.smoothed is not None else None,
            "peak": self.peak,
            "distance": round(distance, 2) if distance is not None else None,
            "uncertainty": round(uncertainty, 2) if uncertainty is not None else None,
            "trend": trend,
            "samples": [{"t": round(stamp, 2), "rssi": rssi}
                        for stamp, rssi in list(self.samples)[-80:]],
            "error": self.error,
            "tx_power": round(self.tx_power, 1),
            "sound": self.sound,
            "clicks": clicks_per_minute(self.smoothed if self.smoothed is not None
                                        else self.rssi),
            "geiger_running": self.geiger.running,
            "geiger_error": self.geiger.error,
        }

    def _loop(self) -> None:
        self.running = True
        while not self._stop.is_set():
            if self.sim:
                self._sim()
            else:
                self._sample()
            self._stop.wait(0.35)
        self.running = False

    def _sim(self) -> None:
        now = time.monotonic()
        phase = now * 0.25
        rssi = int(-55 + 12 * math.sin(phase))
        self._update(rssi, now)

    def _sample(self) -> None:
        now = time.monotonic()
        target = self.target
        if target is None:
            return
        # If the target is the associated AP, iw link gives a fast RSSI.
        link_rssi, link_bssid = _link_signal(self.iface)
        if link_rssi is not None and (
                not target.bssid or target.bssid.lower() == link_bssid):
            self._update(link_rssi, now)
            return
        # Otherwise read the driver's last scan, which reports real dBm and
        # does not transmit.  Refresh it at most every 1.5s.
        if now - self._last > 1.5:
            self._last = now
            _refresh_scan(self.iface)
        try:
            dump = _scan_dump(self.iface)
        except Exception:
            dump = {}
        for bssid, (ssid, dbm) in dump.items():
            if target.bssid:
                if bssid != target.bssid.lower():
                    continue
            elif ssid != target.ssid:
                continue
            self._update(dbm, now)
            return
        # Last resort: NetworkManager's cache, which only has quality percent.
        try:
            rows = wifi.cached_networks(self.iface)
        except Exception as exc:
            self.error = str(exc)
            return
        for row in rows:
            if target.bssid and row.bssid.lower() != target.bssid.lower():
                continue
            if not target.bssid and row.ssid != target.ssid:
                continue
            # ``WifiNetwork.signal`` is a 0-100 quality figure, not dBm.
            self._update(dbm_from_quality(row.signal), now)
            return
        self.error = "target not in scan cache"

    def _update(self, rssi: int, now: float) -> None:
        self.error = ""
        self.rssi = rssi
        self.geiger.update(rssi)
        self.peak = rssi if self.peak is None else max(self.peak, rssi)
        self.samples.append((now, rssi))
        recent = [row[1] for row in list(self.samples)[-6:]]
        self.smoothed = statistics.fmean(recent) if recent else float(rssi)


_SESSION: SignalFinder | None = None


def session(app=None) -> SignalFinder:
    global _SESSION
    if _SESSION is None:
        paths = getattr(app, "paths", None) if app is not None else None
        sim = bool(getattr(app, "radio_sim", False)) if app is not None else False
        _SESSION = SignalFinder(paths, sim=sim)
    return _SESSION


def capability() -> tuple[str, str]:
    if not wifi.interfaces():
        return "degraded", "no Wi-Fi interface"
    if shutil.which("aplay") is None:
        return "ready", "local RSSI hunt; offline; clicks need aplay"
    return "ready", "local RSSI hunt + Geiger clicks; works offline"


def short_status() -> str:
    if _SESSION is None or not _SESSION.running:
        return "signal + clicks"
    if _SESSION.rssi is not None:
        return f"{_SESSION.rssi} dBm"
    return "searching"
