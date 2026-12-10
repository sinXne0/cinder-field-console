"""Wi-Fi signal finder.

A single omnidirectional antenna cannot give a bearing.  This module does the
honest alternative: it locks one SSID/BSSID and tracks its RSSI while you walk,
so the peak tells you when you are on top of the signal.  The current AP is
sampled from ``iw link``; other APs come from ``iw scan dump`` with a direct
``scan trigger`` so the readings do not go stale.

The displayed value is a median-filtered, lightly smoothed RSSI.  That matters:
raw RSSI jumps several dB from packet to packet, and a naive average or all-time
peak makes the gauge look far less accurate than the radio really is.  A
two-point calibration fits the path-loss exponent for better distance estimates.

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
from .monitor import (MonitorSource, channel_number,
                      find_monitor_iface)

SIGNAL_RE = re.compile(r"signal:\s*(-?\d+)\s*dBm", re.I)
BSSID_RE = re.compile(r"Connected to\s+([0-9a-f:]{17})", re.I)
DUMP_BSS_RE = re.compile(r"^BSS\s+([0-9a-fA-F:]{17})")
DUMP_SIGNAL_RE = re.compile(r"signal:\s*(-?\d+(?:\.\d+)?)\s*dBm")
DUMP_SSID_RE = re.compile(r"SSID:\s*(.*)$")

#: Filter constants.  The median window kills single-packet spikes; the EMA
#: then smooths the median just enough to read without lagging behind a walk.
MEDIAN_WINDOW = 5
EMA_ALPHA = 0.5
SLOPE_WINDOW = 4.0
#: Trend hysteresis.  A state change needs a sustained slope *and* a real
#: change in dB; leaving it needs less, but still not a single noisy packet.
TREND_ENTER_DB_PER_SEC = 0.9
TREND_EXIT_DB_PER_SEC = 0.30
TREND_MIN_DELTA_DB = 2.0
TREND_DWELL_SECONDS = 1.25
TREND_MIN_HOLD_SECONDS = 1.5
#: The peak is a slowly falling envelope, not an all-time maximum, so one noisy
#: packet cannot pin the "best spot" forever.
PEAK_DECAY_DB_PER_SEC = 0.25
#: Freshness: non-connected targets need an active scan, but not too often.
SCAN_INTERVAL = 3.0
DUMP_INTERVAL = 1.0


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
    """Request a fresh scan without waiting for NetworkManager.

    A direct ``iw scan trigger`` is not rate-limited like nmcli rescans, and it
    returns immediately.  nmcli is the fallback for non-root or older stacks.
    """
    out = err = ""
    if iface:
        rc, out, err = run(["iw", "dev", iface, "scan", "trigger"], timeout=3)
        if rc == 0:
            return True, "scan triggered"
    try:
        ok, message = wifi.rescan(iface)
    except Exception as exc:
        ok, message = False, str(exc)
    if ok:
        return True, message
    return False, (err or out or message or "scan failed").strip()


def _link_signal(iface: str) -> tuple[int | None, str]:
    rc, out, _ = run(["iw", "dev", iface, "link"], timeout=3)
    if rc != 0:
        return None, ""
    signal = SIGNAL_RE.search(out)
    bssid = BSSID_RE.search(out)
    return (int(signal.group(1)) if signal else None,
            bssid.group(1).lower() if bssid else "")


def _parse_scan(text: str) -> dict[str, tuple[str, int]]:
    """Parse ``iw scan``/``scan dump`` output into BSSID -> (SSID, dBm)."""
    found: dict[str, tuple[str, int]] = {}
    bssid = ""
    ssid = ""
    dbm: int | None = None
    for line in text.splitlines():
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


def _scan_dump(iface: str) -> dict[str, tuple[str, int]]:
    """Read the driver's last scan (passive; no probes are sent)."""
    rc, out, _ = run(["iw", "dev", iface, "scan", "dump"], timeout=6)
    if rc != 0:
        return {}
    return _parse_scan(out)


def dbm_from_quality(percent: float) -> int:
    """Invert ``wifi.signal_from_dbm`` (0-100 quality -> approximate dBm)."""
    value = max(0.0, min(100.0, float(percent)))
    return int(round(value * 0.6 - 90.0))


def distance_for(rssi: float, tx_power: float = -59.0,
                 path_loss: float = 2.0) -> float:
    return 10.0 ** ((tx_power - float(rssi)) / (10.0 * path_loss))


def uncertainty_for(distance: float, jitter_db: float = 0.0,
                    path_loss: float = 2.0) -> float:
    """Distance uncertainty in metres.

    With a measured RSSI jitter the band is derived from the actual spread;
    otherwise fall back to the old fixed 25% model.
    """
    if jitter_db > 0.05:
        exponent = max(1.2, float(path_loss))
        factor = 10.0 ** (jitter_db / (10.0 * exponent))
        return max(0.4, distance * (factor - 1.0) + 0.3)
    return max(0.4, distance * 0.25 + 0.3)


def _median(values) -> float:
    return float(statistics.median(values)) if values else 0.0


def _spread(values) -> float:
    """Robust-ish spread for the uncertainty band, with a small floor."""
    if len(values) < 3:
        return 0.0
    try:
        deviation = statistics.pstdev(values)
    except statistics.StatisticsError:
        return 0.0
    return max(0.3, min(8.0, deviation))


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
        self.filtered: float | None = None
        self.smoothed: float | None = None
        self.jitter = 0.0
        self.slope = 0.0
        self.delta = 0.0
        self.trend = "steady"
        self.peak: float | None = None
        self.tx_power = -59.0
        self.path_loss = 2.0
        self.cal_points: list[tuple[float, float]] = []
        self.sound = bool(sound)
        self.geiger = Geiger()
        self.samples: deque[tuple[float, int]] = deque(maxlen=240)
        self._hist: deque[tuple[float, float]] = deque(maxlen=64)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last = 0.0
        self._last_update_at = 0.0
        self._trend_at = 0.0
        self._trend_candidate = "steady"
        self._trend_candidate_at = 0.0
        self._dump: dict[str, tuple[str, int]] = {}
        self._dump_at = 0.0
        self._fallback_at = 0.0
        self._fallback_rows: list = []
        self._source = ""
        self.monitor: MonitorSource | None = None
        self.monitor_error = ""
        self._monitor_dirty = False

    # ------------------------------------------------------------------
    # target and calibration
    # ------------------------------------------------------------------
    def set_target(self, target: FinderTarget) -> None:
        self._stop_monitor()
        self.target = target
        self.rssi = None
        self.filtered = None
        self.smoothed = None
        self.jitter = 0.0
        self.slope = 0.0
        self.delta = 0.0
        self.trend = "steady"
        self._trend_at = 0.0
        self._trend_candidate = "steady"
        self._trend_candidate_at = 0.0
        self.peak = None
        self.samples.clear()
        self._hist.clear()
        self._dump = {}
        self._dump_at = 0.0
        self._last = 0.0
        self.error = ""
        self.reset_calibration()
        if self.running:
            self._monitor_dirty = True

    def reset_calibration(self) -> None:
        self.tx_power = -59.0
        self.path_loss = 2.0
        self.cal_points.clear()

    def calibrate(self, distance_m: float) -> None:
        """Add a known-distance measurement and refit the range model.

        One point sets the reference power at that distance (n=2.0).  A second
        point at a different distance solves the path-loss exponent, which is
        usually the largest error source in RSSI ranging indoors.
        """
        if self.filtered is None:
            raise FinderError("no filtered RSSI yet")
        distance = max(0.2, min(30.0, float(distance_m)))
        self.cal_points.append((distance, float(self.filtered)))
        self._fit_calibration()

    def _fit_calibration(self) -> None:
        points = self.cal_points[-6:]
        unique = {round(distance, 2) for distance, _ in points}
        if len(points) < 2 or len(unique) < 2:
            distance, rssi = points[-1]
            self.path_loss = 2.0
            self.tx_power = max(-100.0, min(-20.0,
                                            rssi + 10.0 * self.path_loss *
                                            math.log10(distance)))
            return
        xs = [math.log10(distance) for distance, _ in points]
        ys = [rssi for _, rssi in points]
        mean_x = statistics.fmean(xs)
        mean_y = statistics.fmean(ys)
        var = sum((x - mean_x) ** 2 for x in xs) / len(xs)
        if var < 1e-9:
            return
        cov = sum((x - mean_x) * (y - mean_y)
                  for x, y in zip(xs, ys)) / len(xs)
        slope = cov / var
        path_loss = max(1.4, min(4.0, -slope / 10.0))
        tx_power = mean_y + 10.0 * path_loss * mean_x
        self.path_loss = path_loss
        self.tx_power = max(-100.0, min(-20.0, tx_power))

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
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
        if self._thread is not None and self._thread.is_alive():
            raise FinderError("previous hunt is still stopping")
        if not self.iface:
            raise FinderError("no managed Wi-Fi interface")
        self._stop.clear()
        self.error = ""
        self._monitor_dirty = True
        self.geiger.update(self.filtered)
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
        thread = self._thread
        if thread is not None:
            thread.join(timeout=5)
            if thread.is_alive():
                self.error = "finder thread is still stopping"
            else:
                self._thread = None
        self._stop_monitor()
        self._monitor_dirty = False
        self.geiger.stop()
        self.running = False

    def _start_monitor(self) -> None:
        """Try to capture per-frame RSSI on a spare monitor adapter."""
        self._stop_monitor()
        self.monitor_error = ""
        if self.sim or self.target is None or not self.target.bssid:
            return
        channel = channel_number(self.target.channel)
        if channel is None:
            self.monitor_error = "target channel unknown"
            return
        iface = find_monitor_iface(self.iface)
        if not iface:
            self.monitor_error = "no monitor adapter detected"
            return
        source = MonitorSource(iface, self.target.bssid, channel)
        if source.start():
            if self._stop.is_set():
                source.stop()
                return
            self.monitor = source
        else:
            self.monitor_error = source.error or "monitor start failed"

    def _stop_monitor(self) -> None:
        if self.monitor is not None:
            try:
                self.monitor.stop()
            finally:
                self.monitor = None

    # ------------------------------------------------------------------
    # snapshots
    # ------------------------------------------------------------------
    def snapshot(self) -> dict:
        distance = None
        uncertainty = None
        if self.filtered is not None:
            distance = distance_for(self.filtered, self.tx_power, self.path_loss)
            uncertainty = uncertainty_for(distance, self.jitter, self.path_loss)
        return {
            "running": self.running,
            "iface": self.iface,
            "source": self._source,
            "target": {
                "ssid": self.target.display if self.target else "",
                "bssid": self.target.bssid if self.target else "",
                "channel": self.target.channel if self.target else "",
                "security": self.target.security if self.target else "",
            } if self.target else None,
            "rssi": self.rssi,
            "median": round(_median([row[1] for row in list(self.samples)[-MEDIAN_WINDOW:]]), 1)
            if self.samples else None,
            "smoothed": round(self.filtered, 1) if self.filtered is not None else None,
            "jitter": round(self.jitter, 1),
            "slope": round(self.slope, 2),
            "delta": round(self.delta, 1),
            "trend": self.trend,
            "peak": round(self.peak, 1) if self.peak is not None else None,
            "distance": round(distance, 2) if distance is not None else None,
            "uncertainty": round(uncertainty, 2) if uncertainty is not None else None,
            "samples": [{"t": round(stamp, 2), "rssi": rssi}
                        for stamp, rssi in list(self.samples)[-80:]],
            "error": self.error,
            "tx_power": round(self.tx_power, 1),
            "path_loss": round(self.path_loss, 2),
            "cal_points": len(self.cal_points),
            "sound": self.sound,
            "clicks": clicks_per_minute(self.filtered if self.filtered is not None
                                        else self.rssi),
            "geiger_running": self.geiger.running,
            "geiger_error": self.geiger.error,
            "monitor_iface": self.monitor.iface if self.monitor else "",
            "monitor_pps": self.monitor.pps if self.monitor else 0.0,
            "monitor_error": self.monitor_error,
        }

    # ------------------------------------------------------------------
    # sampling
    # ------------------------------------------------------------------
    def _loop(self) -> None:
        self.running = True
        try:
            while not self._stop.is_set():
                if self._monitor_dirty:
                    self._start_monitor()
                    self._monitor_dirty = False
                if self.sim:
                    self._sim()
                else:
                    self._sample()
                self._stop.wait(0.25)
        finally:
            self._stop_monitor()
            self.running = False

    def _sim(self) -> None:
        now = time.monotonic()
        base = -55 + 12 * math.sin(now * 0.25)
        noise = 1.6 * math.sin(now * 7.3) + 0.9 * math.sin(now * 13.1)
        self._update(int(round(base + noise)), now)

    def _sample(self) -> None:
        now = time.monotonic()
        target = self.target
        if target is None:
            return
        # A monitor adapter gives per-frame RSSI, far fresher than scanning.
        if self.monitor is not None:
            if self.monitor.fresh:
                self._source = "monitor"
                self._update(self.monitor.rssi, now)
                return
            if self.monitor.error:
                self.monitor_error = self.monitor.error
                self._stop_monitor()
        # The associated AP is the fast, accurate path: no scanning needed.
        link_rssi, link_bssid = _link_signal(self.iface)
        if (link_rssi is not None and target.bssid
                and target.bssid.lower() == link_bssid):
            self._source = "link"
            self._update(link_rssi, now)
            return
        # Other APs only exist in scan results.  Trigger a direct scan on a
        # slow cadence and read the cached dump between scans.
        self._source = "scan"
        if now - self._last > SCAN_INTERVAL:
            self._last = now
            _refresh_scan(self.iface)
        if now - self._dump_at > DUMP_INTERVAL:
            self._dump_at = now
            try:
                self._dump = _scan_dump(self.iface)
            except Exception:
                self._dump = {}
        for bssid, (ssid, dbm) in self._dump.items():
            if target.bssid:
                if bssid != target.bssid.lower():
                    continue
            elif ssid != target.ssid:
                continue
            self._update(dbm, now)
            return
        # Last resort: NetworkManager's cache, throttled so a missing target
        # cannot spawn nmcli on every 250 ms loop.
        if now - self._fallback_at > 2.0:
            self._fallback_at = now
            try:
                self._fallback_rows = wifi.cached_networks(self.iface)
            except Exception as exc:
                self.error = str(exc)
                self._fallback_rows = []
        for row in self._fallback_rows:
            if target.bssid and row.bssid.lower() != target.bssid.lower():
                continue
            if not target.bssid and row.ssid != target.ssid:
                continue
            self._update(dbm_from_quality(row.signal), now)
            return
        self.error = "target not in scan cache"

    def _update(self, rssi: int, now: float) -> None:
        self.error = ""
        self.rssi = int(rssi)
        self.samples.append((now, self.rssi))
        window = [row[1] for row in list(self.samples)[-MEDIAN_WINDOW:]]
        median = _median(window)
        self.jitter = _spread([row[1] for row in list(self.samples)[-9:]])
        if self.filtered is None:
            self.filtered = float(median)
        else:
            self.filtered += EMA_ALPHA * (median - self.filtered)
        self.smoothed = self.filtered
        self._hist.append((now, self.filtered))
        self._update_slope(now)
        previous = self._last_update_at
        self._last_update_at = now
        if self.peak is None or self.filtered >= self.peak:
            self.peak = self.filtered
        else:
            elapsed = max(0.0, now - previous)
            self.peak = max(self.filtered,
                            self.peak - PEAK_DECAY_DB_PER_SEC * elapsed)
        self.geiger.update(self.filtered)

    def _update_slope(self, now: float) -> None:
        points = [(stamp, value) for stamp, value in self._hist
                  if now - stamp <= SLOPE_WINDOW]
        if len(points) < 6:
            self.slope = 0.0
            self.delta = 0.0
            self._trend_candidate = self.trend
            self._trend_candidate_at = now
            return
        mean_t = statistics.fmean(stamp for stamp, _ in points)
        mean_v = statistics.fmean(value for _, value in points)
        var_t = sum((stamp - mean_t) ** 2 for stamp, _ in points)
        if var_t < 1e-6:
            self.slope = 0.0
            self.delta = 0.0
            return
        cov = sum((stamp - mean_t) * (value - mean_v) for stamp, value in points)
        self.slope = cov / var_t
        self.delta = points[-1][1] - points[0][1]
        self._advance_trend(now)

    def _advance_trend(self, now: float) -> None:
        """Hysteresis + dwell so the label only moves on a real trend."""
        current = self.trend
        slope = self.slope
        delta = self.delta
        # Noise floor: a change smaller than the recent spread is not a trend.
        margin = max(TREND_MIN_DELTA_DB, 1.5 * self.jitter)
        if current == "hotter":
            target = "hotter" if (slope > TREND_EXIT_DB_PER_SEC
                                  and delta > margin * 0.5) else "steady"
        elif current == "colder":
            target = "colder" if (slope < -TREND_EXIT_DB_PER_SEC
                                  and delta < -margin * 0.5) else "steady"
        elif slope >= TREND_ENTER_DB_PER_SEC and delta >= margin:
            target = "hotter"
        elif slope <= -TREND_ENTER_DB_PER_SEC and delta <= -margin:
            target = "colder"
        else:
            target = "steady"
        if target == current:
            self._trend_candidate = current
            self._trend_candidate_at = now
            return
        if target != self._trend_candidate:
            self._trend_candidate = target
            self._trend_candidate_at = now
            return
        if (now - self._trend_candidate_at >= TREND_DWELL_SECONDS
                and now - self._trend_at >= TREND_MIN_HOLD_SECONDS):
            self.trend = target
            self._trend_at = now
            self._trend_candidate = target
            self._trend_candidate_at = now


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
    if _SESSION.filtered is not None:
        return f"{_SESSION.filtered:.0f} dBm"
    if _SESSION.rssi is not None:
        return f"{_SESSION.rssi} dBm"
    return "searching"
