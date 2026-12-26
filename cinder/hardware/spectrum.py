"""Spectrum view: Wi-Fi channel waterfall plus optional RTL-SDR power sweeps.

The built-in radio is not an SDR.  The default source is therefore a
*channel* spectrum built from ordinary Wi-Fi scans: one vertical slice per
2.4/5 GHz channel, with the strongest AP and the number of APs on that
channel.  It is an active scan, so starting it uses the normal confirmation.

If ``rtl_power`` is installed and an RTL-SDR dongle is attached, the same
screen can show a real frequency waterfall for FM, airband, 433/868/915 MHz,
2.4 GHz or a custom range.  The SDR path is receive-only.
"""

from __future__ import annotations

import csv
import json
import math
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from . import recon, wifiscan, wifi
from .capability import tool

NOISE_FLOOR = -100.0
STRONG = -25.0
MAX_ROWS = 120

WIFI_BANDS: dict[str, tuple[int, ...]] = {
    "2.4": tuple(range(1, 15)),
    "5": (36, 40, 44, 48, 52, 56, 60, 64, 100, 104, 108, 112,
          116, 120, 124, 128, 132, 136, 140, 144, 149, 153, 157, 161, 165),
}

SDR_PRESETS: dict[str, tuple[float, float, float]] = {
    "FM": (88_000_000, 108_000_000, 200_000),
    "AIR": (118_000_000, 137_000_000, 50_000),
    "433": (430_000_000, 440_000_000, 50_000),
    "868": (863_000_000, 870_000_000, 50_000),
    "915": (902_000_000, 928_000_000, 100_000),
    "2.4G": (2_400_000_000, 2_500_000_000, 500_000),
}


@dataclass
class SpectrumRow:
    """One time slice of a spectrum waterfall."""

    ts: float
    band: str
    bins: tuple[float, ...]
    values: tuple[float, ...]
    ticks: tuple[tuple[float, str], ...]
    peak_index: int = 0
    peak_dbm: float = NOISE_FLOOR
    meta: dict = field(default_factory=dict)

    @property
    def peak_label(self) -> str:
        if self.ticks and 0 <= self.peak_index < len(self.values):
            if self.meta.get("kind") == "wifi":
                return f"ch {self.meta.get('channels', [])[self.peak_index]}"
            return f"bin {self.peak_index + 1}"
        return "-"


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def normalise(dbm: float) -> float:
    """Map a dBm reading to 0..1 for the waterfall colour ramp."""
    return _clamp((float(dbm) - NOISE_FLOOR) / (STRONG - NOISE_FLOOR))


def _channel(value) -> int | None:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def channel_freq(channel: int) -> int:
    if int(channel) == 14:
        return 2484
    if 1 <= int(channel) <= 13:
        return 2407 + int(channel) * 5
    return 5000 + int(channel) * 5


def _ticks(channels: tuple[int, ...]) -> tuple[tuple[float, str], ...]:
    count = len(channels)
    if count <= 1:
        return ((0.0, str(channels[0]) if channels else ""),)
    wanted = {0, count // 4, count // 2, (3 * count) // 4, count - 1}
    return tuple((index / (count - 1), str(channels[index]))
                 for index in sorted(wanted))


_BENIGN_MONITOR_ERRORS = (
    "channel is disabled",
    "Invalid argument (-22)",
    "kernel reports: (extension)",
)


def monitor_error(errors: list[str]) -> str:
    """Ignore channel-plan noise while hopping; keep real monitor failures."""
    for error in reversed(errors or []):
        text = str(error)
        if any(marker in text for marker in _BENIGN_MONITOR_ERRORS):
            continue
        return text
    return ""


def _entry_dbm(entry) -> float:
    dbm = getattr(entry, "dbm", None)
    if dbm is None:
        signal = getattr(entry, "signal", None)
        return (-95.0 + float(signal) * 0.6
                if signal is not None else NOISE_FLOOR)
    return float(dbm)


def _channel_scores(channels: tuple[int, ...], busy: list[float],
                    counts: list[int], strongest: list[float],
                    widths: list[list[int]], band: str) -> list[float]:
    """Lower is better: airtime + AP load + adjacent-channel overlap."""
    scores: list[float] = []
    for index, channel in enumerate(channels):
        score = busy[index]
        score += counts[index] * 7.0
        if strongest[index] > NOISE_FLOOR:
            score += max(0.0, strongest[index] + 90.0) * 0.35
        if band == "2.4":
            for other_index, other in enumerate(channels):
                if other_index == index:
                    continue
                distance = abs(other - channel)
                width = max(widths[other_index] or [20])
                reach = max(2, width // 10)
                if distance <= reach:
                    weight = 1.0 - distance / (reach + 1)
                    score += busy[other_index] * 0.4 * weight
                    score += counts[other_index] * 3.0 * weight
        scores.append(score)
    return scores


def wifi_row(entries: list, band: str = "2.4",
             surveys: list | None = None) -> SpectrumRow:
    """Aggregate scan entries and survey counters into one channel row."""
    channels = WIFI_BANDS.get(band, WIFI_BANDS["2.4"])
    survey_map: dict[int, object] = {}
    for sample in surveys or []:
        channel = getattr(sample, "channel", None)
        if channel in channels:
            current = survey_map.get(channel)
            if current is None or getattr(sample, "active_ms", 0) > getattr(
                    current, "active_ms", 0):
                survey_map[channel] = sample

    values: list[float] = []
    counts: list[int] = []
    busy: list[float] = []
    noise: list[int] = []
    clients: list[int] = []
    bss_load: list[float] = []
    widths: list[list[int]] = []
    ssids: list[str] = []
    security: dict[str, int] = {}
    ap_rows: list[dict] = []
    for channel in channels:
        found = [entry for entry in entries
                 if _channel(getattr(entry, "channel", "")) == channel]
        dbms = [_entry_dbm(entry) for entry in found]
        sample = survey_map.get(channel)
        raw_noise = int(getattr(sample, "noise", NOISE_FLOOR)) if sample else int(NOISE_FLOOR)
        channel_noise = raw_noise if -120 <= raw_noise <= -20 else int(NOISE_FLOOR)
        channel_busy = float(getattr(sample, "busy_pct", 0.0)) if sample else 0.0
        utils = [float(getattr(entry, "utilization", 0) or 0) for entry in found]
        utils = [value for value in utils if value > 0]
        channel_widths = sorted({int(getattr(entry, "width_mhz", 0) or 0)
                                 for entry in found
                                 if getattr(entry, "width_mhz", 0)})
        counts.append(len(found))
        values.append(max(dbms) if dbms else float(channel_noise))
        busy.append(channel_busy)
        noise.append(channel_noise)
        clients.append(sum(int(getattr(entry, "clients", 0) or 0)
                           for entry in found))
        bss_load.append(max(utils) * 100.0 / 255.0 if utils else 0.0)
        widths.append(channel_widths)
        for entry in found:
            label = str(getattr(entry, "security", "") or "open")
            security[label] = security.get(label, 0) + 1
            ap_rows.append({
                "ssid": str(getattr(entry, "ssid", "") or "<hidden>"),
                "bssid": str(getattr(entry, "bssid", "")),
                "channel": channel,
                "dbm": round(_entry_dbm(entry), 1),
                "security": label,
                "clients": int(getattr(entry, "clients", 0) or 0),
                "width": int(getattr(entry, "width_mhz", 0) or 0),
                "utilization": int(getattr(entry, "utilization", 0) or 0),
                "vendor": str(getattr(entry, "vendor", "") or ""),
                "frequency": str(getattr(entry, "freq", "") or ""),
            })
        if found:
            best = max(found, key=lambda entry: getattr(entry, "dbm", -999))
            if getattr(best, "ssid", ""):
                ssids.append(str(best.ssid))

    peak_index = max(range(len(values)), key=lambda index: values[index])
    strongest = max(values) if values else NOISE_FLOOR
    scores = _channel_scores(channels, busy, counts, values, widths, band)
    if band == "2.4":
        candidates = [index for index, channel in enumerate(channels)
                      if channel in (1, 6, 11)]
    else:
        candidates = list(range(len(channels)))
    best_index = min(candidates or list(range(len(scores))),
                     key=lambda index: scores[index])
    quiet_index = min(
        range(len(channels)),
        key=lambda index: (busy[index], counts[index], -values[index]))
    # Busy airtime with no AP is usually non-Wi-Fi interference or hidden load.
    interference = [channels[index] for index in range(len(channels))
                    if busy[index] >= 60.0 and counts[index] == 0]
    congested = [channels[index] for index in range(len(channels))
                 if busy[index] >= 60.0 and counts[index] > 0]
    # Blend signal strength with real airtime so a busy, weak channel is still
    # visible.  With no survey data this collapses to the old signal ramp.
    bins = tuple(max(normalise(value), busy[index] / 100.0 * 0.9)
                 for index, value in enumerate(values))
    return SpectrumRow(
        ts=time.time(),
        band=f"WI-FI {band}G",
        bins=bins,
        values=tuple(values),
        ticks=_ticks(channels),
        peak_index=peak_index,
        peak_dbm=strongest,
        meta={
            "kind": "wifi",
            "channels": list(channels),
            "counts": counts,
            "busy": busy,
            "noise": noise,
            "clients": clients,
            "bss_load": bss_load,
            "widths": widths,
            "security": security,
            "aps": sum(counts),
            "clients_total": sum(clients),
            "ssids": ssids[:8],
            "ap_rows": sorted(ap_rows, key=lambda row: row["dbm"], reverse=True)[:24],
            "quiet_channel": channels[quiet_index],
            "quiet_dbm": values[quiet_index],
            "best_channel": channels[best_index],
            "best_score": round(scores[best_index], 1),
            "interference": interference,
            "congested": congested,
            "metric": "airtime" if survey_map else "signal",
        },
    )


def parse_rtl_power_line(line: str, preset: str = "SDR") -> SpectrumRow | None:
    """Parse one ``rtl_power`` CSV line into a waterfall row.

    ``rtl_power`` emits ``date, time, low_hz, high_hz, step_hz, samples, db...``
    with ``-`` for bins that were not sampled.  Tests use this directly, so it
    does not require a dongle.
    """
    try:
        fields = next(csv.reader([line.strip()]))
    except (StopIteration, csv.Error):
        return None
    if len(fields) < 7:
        return None
    try:
        low = float(fields[2])
        high = float(fields[3])
        step = float(fields[4])
    except (TypeError, ValueError):
        return None
    raw: list[float] = []
    bins: list[float] = []
    missing: list[int] = []
    missing_set: set[int] = set()
    for index, value in enumerate(fields[6:]):
        text = value.strip()
        if not text or text == "-":
            # Keep positional slots: dropping a bin would shift every later
            # frequency label in the waterfall.
            raw.append(NOISE_FLOOR)
            bins.append(0.0)
            missing.append(index)
            missing_set.add(index)
            continue
        try:
            number = float(text)
        except ValueError:
            return None
        if not math.isfinite(number):
            raw.append(NOISE_FLOOR)
            bins.append(0.0)
            missing.append(index)
            missing_set.add(index)
            continue
        raw.append(number)
        bins.append(normalise(number))
    if not raw or high <= low:
        return None
    valid = [index for index in range(len(raw)) if index not in missing_set]
    if not valid:
        return None
    values = tuple(raw)
    peak_index = max(valid, key=lambda index: values[index])
    mid = (low + high) / 2.0
    return SpectrumRow(
        ts=time.time(),
        band=preset,
        bins=tuple(bins),
        values=values,
        ticks=((0.0, f"{low / 1e6:.2f}"),
               (0.5, f"{mid / 1e6:.2f}"),
               (1.0, f"{high / 1e6:.2f}")),
        peak_index=peak_index,
        peak_dbm=values[peak_index],
        meta={
            "kind": "sdr",
            "low_hz": low,
            "high_hz": high,
            "step_hz": step,
            "samples": int(fields[5]) if fields[5].isdigit() else 0,
            "missing_bins": missing,
        },
    )


def recon_entries(snapshot: dict) -> list:
    """Convert a Recon scanner snapshot into Wi-Fi scan entries."""
    entries = []
    for ap in snapshot.get("aps") or []:
        clients = getattr(ap, "clients", None)
        entries.append(wifi.ScanEntry(
            bssid=str(getattr(ap, "bssid", "")),
            ssid=str(getattr(ap, "ssid", "")),
            dbm=int(getattr(ap, "dbm", -95) or -95),
            channel=str(getattr(ap, "channel", "") or ""),
            freq=str(getattr(ap, "frequency", "") or ""),
            security=str(getattr(ap, "security", "") or "open"),
            vendor=str(getattr(ap, "vendor", "") or ""),
            clients=len(clients) if clients else 0,
        ))
    return entries


class WifiSpectrum:
    """Channel spectrum sourced from managed scan or monitor channel hops."""

    def __init__(self, sim: bool = False, iface: str | None = None):
        self.sim = sim
        self.iface = iface
        self.monitor: recon.ReconScanner | None = None
        self.scanner: wifi.WifiScanner | None = None
        self.mode = "sim" if sim else "managed"
        self.dwell = 0.35
        self.error = ""
        self._started = 0.0
        self._sim_t = 0.0
        self._sim_entries = wifi.sim_scan_entries()
        self._survey: list = []
        self._survey_at = 0.0
        self._cancel = threading.Event()
        self._monitor_empty_since = 0.0
        self._monitor_reset_tried = False
        self._recovering = False
        self._recover_thread: threading.Thread | None = None
        # Managed scan is the reliable default.  Monitor/channel hopping is
        # opt-in because some 8812AU units enumerate but receive no frames.
        self.prefer_managed = True
        if sim:
            self.bands = {"2.4", "5"}
        else:
            managed = iface or recon.managed_iface(prefer_default=True)
            self.iface = managed or iface
            self.bands = wifi.bands_for(managed) or {"2.4"}

    def available(self) -> tuple[bool, str]:
        if self.sim:
            return True, "simulator fixtures"
        if tool("iw") is None:
            return False, "iw is not installed"
        return True, "iw monitor or managed scan"

    def start(self) -> tuple[bool, str]:
        ok, why = self.available()
        if not ok:
            self.error = why
            return False, why
        if self.sim:
            self._started = time.monotonic()
            self.mode = "sim"
            return True, "simulator"
        if self.running():
            return True, "already running"
        if (self._recover_thread is not None
                and self._recover_thread.is_alive()):
            return False, "previous monitor recovery is still stopping"
        self.error = ""
        self._cancel = threading.Event()
        self._monitor_empty_since = 0.0
        self._monitor_reset_tried = False
        monitor_error = ""
        if not self.prefer_managed:
            recon.ensure_driver_ready()
            monitor, created, monitor_error = recon.ensure_monitor()
            if self._cancel.is_set():
                if created:
                    recon.restore_monitor_to_managed()
                return False, "cancelled"
            if monitor:
                bands = wifi.bands_for(monitor) or {"2.4", "5"}
                scanner = None
                try:
                    scanner = recon.ReconScanner(
                        monitor, created_from=created, bands=bands,
                        dwell=self.dwell)
                    scanner.start()
                    if self._cancel.is_set():
                        scanner.stop()
                        recon.restore_monitor_to_managed()
                        return False, "cancelled"
                    self.monitor = scanner
                    self.iface = monitor
                    self.bands = bands
                    self.mode = "monitor"
                    self._started = time.monotonic()
                    return True, (f"monitor {monitor} · hopping "
                                  f"{len(scanner.channels)} channels")
                except Exception as exc:  # noqa: BLE001 - fall back to managed
                    if scanner is not None:
                        try:
                            scanner.stop()
                        except Exception:
                            pass
                    try:
                        recon.restore_monitor_to_managed()
                    except Exception:
                        pass
                    self.error = str(exc)
        ok, detail = self._start_managed()
        if not ok:
            self.error = monitor_error or detail
            return False, self.error
        if monitor_error:
            detail += " · no monitor adapter"
        return True, detail

    def _start_managed(self) -> tuple[bool, str]:
        if self.monitor is not None:
            self.monitor.stop()
            self.monitor = None
        managed = (recon.managed_iface(prefer_default=True)
                   or self.iface)
        if not managed:
            return False, "no managed Wi-Fi interface"
        self.scanner = wifiscan.shared(managed)
        self.scanner.acquire("spectrum")
        if self._cancel.is_set():
            self.scanner.release("spectrum")
            self.scanner = None
            return False, "cancelled"
        self.iface = managed
        self.bands = wifi.bands_for(managed) or {"2.4"}
        self.mode = "managed"
        self._started = time.monotonic()
        return True, f"managed {managed} · {'/'.join(sorted(self.bands))}"

    def stop(self) -> None:
        self._cancel.set()
        thread = self._recover_thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=3.0)
        self._recover_thread = None
        if self.monitor is not None:
            self.monitor.stop()
            self.monitor = None
        if self.scanner is not None:
            if hasattr(self.scanner, "release"):
                self.scanner.release("spectrum")
            else:
                self.scanner.stop()
            self.scanner = None
        self._started = 0.0

    def running(self) -> bool:
        if self.sim:
            return self._started > 0
        if self.monitor is not None:
            return self.monitor.running
        return bool(self.scanner is not None
                    and getattr(self.scanner, "running", False))

    def survey(self, force: bool = False, band: str = "2.4") -> list:
        """Refresh ``iw survey dump`` at most every few seconds."""
        if self.sim:
            return self._sim_surveys(band)
        now = time.monotonic()
        if force or now - self._survey_at >= 5.0:
            self._survey = wifi.survey_dump(self.iface)
            self._survey_at = now
        return self._survey

    def sample(self, band: str = "2.4") -> SpectrumRow | None:
        if self.sim:
            row = self._sim_row(band)
            row.meta["mode"] = "sim"
            row.meta["iface"] = "sim"
            return row
        if self.monitor is not None:
            snapshot = self.monitor.snapshot()
            entries = recon_entries(snapshot)
            if entries:
                self._monitor_empty_since = 0.0
            else:
                frames = int(snapshot.get("frames") or 0)
                raw_frames = int(snapshot.get("raw_frames") or 0)
                if frames or raw_frames:
                    # The monitor is alive and receiving; the channel-hop
                    # sweep or beacon parser just has not produced an AP yet.
                    self._monitor_empty_since = 0.0
                else:
                    now = time.monotonic()
                    if not self._monitor_empty_since:
                        self._monitor_empty_since = now
                    elif (now - self._monitor_empty_since >= 4.0
                          and not self._monitor_reset_tried):
                        # rtw88 can enter a deaf state after repeated mode
                        # switches. Rebind the USB device once in the
                        # background, then retry monitor mode.
                        self._monitor_reset_tried = True
                        self._start_monitor_recovery()
                    elif now - self._monitor_empty_since >= 15.0:
                        self.prefer_managed = True
                        ok, _detail = self._start_managed()
                        if ok:
                            self.error = ""
                            return self._managed_sample(band)
                # Keep the cached AP row on screen while the monitor warms up
                # or while we wait to fall back; do not append a blank row.
                return None
            row = wifi_row(entries, band, self.survey(band=band))
            row.meta["mode"] = self.monitor.mode
            row.meta["iface"] = self.iface
            error = monitor_error(snapshot.get("errors") or [])
            if error:
                row.meta["error"] = error
            if self.error:
                row.meta["error"] = self.error
            return row
        return self._managed_sample(band)

    def _start_monitor_recovery(self) -> None:
        if self._recovering:
            return
        self._recovering = True
        thread = threading.Thread(target=self._recover_monitor,
                                  args=(self._cancel,),
                                  name="cinder-spectrum-recover", daemon=True)
        self._recover_thread = thread
        thread.start()

    def _recover_monitor(self, stop=None) -> None:
        stop = stop or self._cancel
        try:
            iface = self.iface
            if self.monitor is not None:
                self.monitor.stop()
                self.monitor = None
            if stop.is_set() or not recon.reset_usb_device(iface):
                return
            if stop.is_set():
                return
            recon.ensure_driver_ready()
            mon, created, _error = recon.ensure_monitor()
            if not mon or stop.is_set():
                if mon:
                    try:
                        recon.restore_monitor_to_managed()
                    except Exception:
                        pass
                return
            bands = wifi.bands_for(mon) or {"2.4", "5"}
            scanner = None
            try:
                scanner = recon.ReconScanner(
                    mon, created_from=created, bands=bands, dwell=self.dwell)
                scanner.start()
            except Exception:
                if scanner is not None:
                    try:
                        scanner.stop()
                    except Exception:
                        pass
                try:
                    recon.restore_monitor_to_managed()
                except Exception:
                    pass
                raise
            if stop.is_set():
                scanner.stop()
                try:
                    recon.restore_monitor_to_managed()
                except Exception:
                    pass
                return
            self.monitor = scanner
            self.iface = mon
            self.bands = bands
            self.mode = "monitor"
            self._monitor_empty_since = 0.0
            self._survey_at = 0.0
            self.error = ""
        except Exception as exc:  # noqa: BLE001 - fall back after this attempt
            self.error = str(exc)
        finally:
            self._recovering = False

    def _managed_sample(self, band: str) -> SpectrumRow | None:
        if self.scanner is None:
            return None
        _revision, cycles, entries = self.scanner.snapshot()
        if not entries and cycles == 0:
            # First scan has not completed yet; keep the cached AP row instead
            # of replacing it with an empty first sample.
            return None
        row = wifi_row(entries, band, self.survey(band=band))
        row.meta["mode"] = "managed"
        row.meta["iface"] = self.iface
        if self.scanner.last_error:
            row.meta["error"] = self.scanner.last_error
        if self.error:
            row.meta["error"] = self.error
        return row

    def _sim_surveys(self, band: str) -> list:
        rows = []
        for channel in WIFI_BANDS.get(band, WIFI_BANDS["2.4"]):
            if band == "2.4":
                baseline = {1: 12, 6: 58, 11: 31}.get(channel, 5)
            else:
                baseline = {36: 38, 100: 20, 149: 15}.get(channel, 3)
            busy = max(0, min(100, int(baseline +
                                       8 * math.sin(self._sim_t * 0.4 + channel))))
            active = 1000
            rows.append(wifi.Survey(
                frequency=channel_freq(channel),
                noise=-96 + (channel % 5),
                active_ms=active,
                busy_ms=int(active * busy / 100),
                receive_ms=int(active * busy / 160),
                transmit_ms=int(active * busy / 400),
            ))
        return rows

    def _sim_row(self, band: str) -> SpectrumRow:
        self._sim_t += 0.9
        entries = []
        for index, base in enumerate(self._sim_entries):
            if band == "5" and str(base.channel) != "36":
                continue
            if band == "2.4" and str(base.channel) == "36":
                continue
            channel = base.channel
            wobble = 4.0 * math.sin(self._sim_t * 0.8 + index)
            entries.append(wifi.ScanEntry(
                base.bssid, base.ssid, int(base.dbm + wobble), channel,
                base.freq, base.security, base.vendor, base.clients,
                self._sim_t, self._sim_t))
        if band == "2.4":
            for offset, channel in enumerate((3, 9, 13)):
                dbm = int(-80 + 14 * math.sin(self._sim_t * 0.55 + offset))
                entries.append(wifi.ScanEntry(
                    f"02:aa:bb:cc:dd:{offset:02x}", "", dbm, str(channel),
                    "", "WPA2", "", 0, self._sim_t, self._sim_t))
        return wifi_row(entries, band, self._sim_surveys(band))


class SdrSpectrum:
    """Optional RTL-SDR power sweep via ``rtl_power``."""

    def __init__(self, sim: bool = False):
        self.sim = sim
        self.error = ""
        self.proc: subprocess.Popen | None = None
        self.thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._latest: SpectrumRow | None = None
        self._started = 0.0
        self._sim_t = 0.0

    def available(self) -> tuple[bool, str]:
        if self.sim:
            return True, "simulator fixtures"
        if tool("rtl_power") is None:
            return False, "rtl_power is not installed"
        return True, "rtl_power"

    def start(self, preset: str = "FM") -> tuple[bool, str]:
        ok, why = self.available()
        if not ok:
            self.error = why
            return False, why
        self.stop()
        self.error = ""
        self._started = time.monotonic()
        if self.sim:
            return True, f"simulated {preset}"
        low, high, step = SDR_PRESETS.get(preset, SDR_PRESETS["FM"])
        argv = ["rtl_power", "-f", f"{low:.0f}:{high:.0f}:{step:.0f}",
                "-i", "1", "-"]
        try:
            self.proc = subprocess.Popen(
                argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, bufsize=1)
        except OSError as exc:
            self.error = str(exc)
            return False, self.error
        self.thread = threading.Thread(target=self._read, args=(preset,),
                                       daemon=True, name="cinder-rtl-power")
        self.thread.start()
        return True, f"rtl_power {preset}"

    def stop(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                except OSError:
                    pass
        thread = self.thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3)
            if not thread.is_alive():
                self.thread = None
        self._started = 0.0

    def running(self) -> bool:
        if self.sim:
            return self._started > 0
        return bool(self.proc is not None and self.proc.poll() is None)

    def _read(self, preset: str) -> None:
        proc = self.proc
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                row = parse_rtl_power_line(line, preset)
                if row is not None:
                    with self._lock:
                        self._latest = row
        except (OSError, ValueError):
            pass
        finally:
            code = proc.poll()
            if self.proc is proc and code not in (None, 0, -15):
                self.error = f"rtl_power exited {code}"

    def sample(self, preset: str = "FM") -> SpectrumRow | None:
        if self.sim:
            return self._sim_row(preset)
        with self._lock:
            return self._latest

    def _sim_row(self, preset: str) -> SpectrumRow:
        self._sim_t += 1.0
        low, high, step = SDR_PRESETS.get(preset, SDR_PRESETS["FM"])
        count = max(32, int((high - low) / step))
        values = []
        for index in range(count):
            value = -92.0 + 9 * math.sin(self._sim_t * 0.6 + index * 0.15)
            value += 4 * math.sin(index * 0.7)
            if abs(index - count * 0.42) < 3:
                value = -55.0 + 5 * math.sin(self._sim_t + index * 1.3)
            elif abs(index - count * 0.71) < 2:
                value = -68.0 + 4 * math.sin(self._sim_t + index)
            values.append(value)
        bins = tuple(normalise(value) for value in values)
        peak_index = max(range(len(values)), key=lambda index: values[index])
        return SpectrumRow(
            ts=time.time(), band=preset, bins=bins, values=tuple(values),
            ticks=((0.0, f"{low / 1e6:.1f}"), (0.5, f"{(low + high) / 2e6:.1f}"),
                   (1.0, f"{high / 1e6:.1f}")),
            peak_index=peak_index, peak_dbm=values[peak_index],
            meta={"kind": "sdr", "low_hz": low, "high_hz": high,
                  "step_hz": step, "samples": count})


class SpectrumSession:
    """Shared state for the Spectrum screen and its exports."""

    def __init__(self, paths=None, sim: bool = False):
        self.paths = paths
        self.sim = sim
        self.source = "wifi"
        self.band = "2.4"
        self.frozen = False
        self.live_seen = False
        self.error = ""
        self.rows: deque[SpectrumRow] = deque(maxlen=MAX_ROWS)
        self.wifi = WifiSpectrum(sim=sim)
        self.sdr = SdrSpectrum(sim=sim)
        self._last_sample = 0.0
        if sim:
            for _ in range(36):
                self.rows.append(self.wifi.sample("2.4"))

    def sources(self) -> list[str]:
        out = ["wifi"]
        if self.sdr.available()[0]:
            out.append("sdr")
        return out

    def set_source(self, source: str) -> bool:
        if source not in self.sources():
            self.error = self.sdr.available()[1] if source == "sdr" else "unknown source"
            return False
        self.stop()
        self.source = source
        self.band = "2.4" if source == "wifi" else "FM"
        self.rows.clear()
        return True

    def cycle_source(self) -> str:
        order = self.sources()
        index = order.index(self.source) if self.source in order else 0
        self.set_source(order[(index + 1) % len(order)])
        return self.source

    def bands(self) -> list[str]:
        if self.source != "wifi":
            return list(SDR_PRESETS)
        supported = self.wifi.bands or {"2.4"}
        out = [band for band in WIFI_BANDS if band in supported]
        return out or ["2.4"]

    def cycle_band(self) -> str:
        choices = self.bands()
        index = choices.index(self.band) if self.band in choices else 0
        self.band = choices[(index + 1) % len(choices)]
        self.rows.clear()
        return self.band

    def toggle_wifi_mode(self) -> str:
        self.wifi.prefer_managed = not self.wifi.prefer_managed
        return "managed" if self.wifi.prefer_managed else "monitor"

    def cycle_dwell(self) -> float:
        dwells = (0.15, 0.35, 0.75, 1.5)
        current = min(dwells, key=lambda value: abs(value - self.wifi.dwell))
        self.wifi.dwell = dwells[(dwells.index(current) + 1) % len(dwells)]
        if self.wifi.monitor is not None:
            self.wifi.monitor.dwell = self.wifi.dwell
        return self.wifi.dwell

    def preview(self) -> SpectrumRow | None:
        """Show cached Wi-Fi channel occupancy without transmitting."""
        if self.source != "wifi":
            return None
        row = wifi_row(wifi.cached_networks(), self.band,
                       self.wifi.survey(force=True, band=self.band))
        row.meta["cached"] = True
        row.meta["mode"] = "cached"
        row.meta["iface"] = self.wifi.iface or "-"
        self.live_seen = False
        self.rows.clear()
        self.rows.append(row)
        return row

    def start(self) -> tuple[bool, str]:
        if self.source == "wifi":
            ok, why = self.wifi.start()
        else:
            ok, why = self.sdr.start(self.band)
        if ok:
            self.error = ""
            self.live_seen = True
            if self.source == "wifi" and self.band not in self.bands():
                self.band = self.bands()[0]
        else:
            self.error = why
        return ok, why

    def stop(self) -> None:
        self.wifi.stop()
        self.sdr.stop()

    def running(self) -> bool:
        return self.wifi.running() if self.source == "wifi" else self.sdr.running()

    def sample(self, force: bool = False) -> SpectrumRow | None:
        if self.frozen and not force:
            return None
        if not self.running():
            return None
        row = (self.wifi.sample(self.band) if self.source == "wifi"
               else self.sdr.sample(self.band))
        if row is not None:
            self.rows.append(row)
            self._last_sample = time.monotonic()
        return row

    def latest(self) -> SpectrumRow | None:
        return self.rows[-1] if self.rows else None

    def status(self) -> dict:
        latest = self.latest()
        busy: list = []
        noise: list = []
        if latest is not None:
            busy = latest.meta.get("busy") or []
            noise = latest.meta.get("noise") or []
        peak = latest.peak_index if latest is not None else 0
        return {
            "source": self.source,
            "band": self.band,
            "running": self.running(),
            "frozen": self.frozen,
            "rows": len(self.rows),
            "live_seen": self.live_seen,
            "mode": self.wifi.mode,
            "iface": self.wifi.iface or "-",
            "bands": sorted(self.wifi.bands),
            "dwell": self.wifi.dwell,
            "channels": (len(self.wifi.monitor.channels)
                         if self.wifi.monitor is not None
                         else len(WIFI_BANDS.get(self.band, ()))),
            "peak": latest.peak_dbm if latest is not None else NOISE_FLOOR,
            "peak_label": latest.peak_label if latest is not None else "-",
            "aps": latest.meta.get("aps", 0) if latest is not None else 0,
            "quiet": (latest.meta.get("quiet_channel", "-")
                      if latest is not None else "-"),
            "best": (latest.meta.get("best_channel", "-")
                     if latest is not None else "-"),
            "busy": busy[peak] if 0 <= peak < len(busy) else 0,
            "noise": noise[peak] if 0 <= peak < len(noise) else NOISE_FLOOR,
            "clients": (latest.meta.get("clients_total", 0)
                        if latest is not None else 0),
            "bss_load": (max(latest.meta.get("bss_load") or [0])
                         if latest is not None else 0),
            "interference": (latest.meta.get("interference") or []
                             if latest is not None else []),
            "congested": (latest.meta.get("congested") or []
                          if latest is not None else []),
            "metric": (latest.meta.get("metric", "signal")
                       if latest is not None else "signal"),
            "error": (self.error or self.wifi.error
                      or (latest.meta.get("error", "")
                          if latest is not None else "")),
            "sdr": self.sdr.available(),
        }

    def export(self, job) -> Path:
        if self.paths is None:
            raise RuntimeError("no data directory")
        root = Path(self.paths.data) / "spectrum"
        root.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        path = root / f"spectrum-{stamp}.csv"
        rows = list(self.rows)
        total = max(1, len(rows))
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["timestamp", "source", "band", "index",
                             "dbm", "normalised", "busy_pct", "noise_dbm"])
            for row_index, row in enumerate(rows):
                busy = row.meta.get("busy") or []
                noise = row.meta.get("noise") or []
                for index, value in enumerate(row.values):
                    writer.writerow([
                        f"{row.ts:.3f}", self.source, row.band, index,
                        f"{value:.1f}", f"{row.bins[index]:.4f}",
                        f"{busy[index]:.1f}" if index < len(busy) else "",
                        f"{noise[index]}" if index < len(noise) else "",
                    ])
                if row_index % 10 == 0:
                    job.progress((row_index + 1) / total, "exporting")
        json_path = path.with_suffix(".json")
        payload = {
            "source": self.source,
            "band": self.band,
            "exported": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "rows": [{
                "timestamp": row.ts,
                "band": row.band,
                "values_dbm": list(row.values),
                "bins": list(row.bins),
                "peak_index": row.peak_index,
                "peak_dbm": row.peak_dbm,
                "meta": row.meta,
            } for row in rows],
        }
        json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        job.log(f"+ {path}")
        job.log(f"+ {json_path}")
        job.progress(1.0, "done")
        return path


def available_sources() -> list[tuple[str, str]]:
    """Capability summary used by the screen/help text."""
    wifi_ok, wifi_why = WifiSpectrum(sim=False).available()
    sdr_ok, sdr_why = SdrSpectrum(sim=False).available()
    return [("Wi-Fi", (f"ready: {wifi_why}" if wifi_ok else f"unavailable: {wifi_why}")),
            ("RTL-SDR", (f"ready: {sdr_why}" if sdr_ok else f"unavailable: {sdr_why}"))]
