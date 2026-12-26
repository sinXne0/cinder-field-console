"""Nightrider: self-contained Wi-Fi + BLE wardriving for Cinder.

This is the Nightrider engine (darkLabz001/nightrider) adapted to Cinder's
hardware layer.  It scans managed Wi-Fi interfaces with ``iw`` for real dBm,
scans BLE/Classic devices with BlueZ, serves a phone GPS page over HTTPS with
a QR code, and appends WiGLE CSV rows as observations arrive.
"""

from __future__ import annotations

import csv
import json
import math
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import bluetooth, radio, recon, wardrive, wifi

APP_RELEASE = "CINDER Nightrider"
#: Only tag observations the radios actually saw near the current fix.
WIFI_FRESH_S = 8.0
BLE_FRESH_S = 15.0


def _stamp_name() -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.localtime())


def preferred_wifi_iface() -> str:
    """Prefer a spare USB managed adapter over the default-route radio."""
    try:
        rows = radio.interface_rows()
    except Exception:
        rows = []
    default = radio.default_iface()
    candidates = [row for row in rows
                  if row.get("name") and not row.get("monitor")]
    for row in candidates:
        if row["name"] != default and row.get("usb"):
            return str(row["name"])
    for row in candidates:
        if row["name"] != default:
            return str(row["name"])
    try:
        managed = wifi.managed_iface()
    except Exception:
        managed = ""
    if managed:
        return managed
    return str(rows[0]["name"]) if rows else "wlan0"


@dataclass
class BleObservation:
    address: str
    name: str = ""
    rssi: int | None = None
    address_type: str = ""
    last_seen: float = 0.0

    @property
    def display(self) -> str:
        return self.name or "<unnamed>"

    @property
    def signal(self) -> int:
        if self.rssi is None:
            return 0
        return max(0, min(100, int(round((self.rssi + 90) * 100 / 60))))


class WifiSource:
    """Continuous managed ``iw scan`` source with real dBm."""

    def __init__(self, iface: str | None = None):
        self.iface = iface or preferred_wifi_iface()
        self.scanner = wifi.WifiScanner(self.iface, dwell=2.0,
                                        scan_timeout=10.0)
        self.error = ""
        self.count = 0

    def start(self) -> None:
        self.scanner.start()

    def stop(self) -> None:
        try:
            self.scanner.stop()
        except Exception:
            pass

    @property
    def running(self) -> bool:
        return self.scanner.running

    def snapshot(self) -> list:
        try:
            _revision, _cycles, rows = self.scanner.snapshot()
            self.error = self.scanner.last_error
            self.count = len(rows)
            return rows
        except Exception as exc:  # pragma: no cover - adapter-specific
            self.error = str(exc)
            return []


class MonitorWifiSource:
    """Passive 802.11 monitor capture with channel hopping for wardriving.

    Reuses the Recon frame parser/table so hidden SSIDs, association frames,
    clients and probe requests are captured as well as beacons.  Only APs with
    a beacon/probe response (or a decloaked SSID) are returned as rows.
    """

    def __init__(self, iface: str, created_from: str = "",
                 bands: set[str] | None = None, dwell: float = 0.25):
        self.scanner = recon.ReconScanner(
            iface, created_from=created_from,
            bands=bands or {"2.4", "5"}, dwell=dwell)
        self.iface = iface
        self.error = ""
        self.count = 0
        self.mode = "monitor"
        self._last_stats: dict = {}

    def start(self) -> None:
        self.scanner.start()

    def stop(self) -> None:
        try:
            self.scanner.stop()
        except Exception:
            pass

    @property
    def running(self) -> bool:
        return self.scanner.running

    def snapshot(self) -> list:
        try:
            snap = self.scanner.snapshot()
        except Exception as exc:
            self.error = str(exc)[:160]
            return []
        errors = snap.get("errors") or []
        self.error = str(errors[-1])[:160] if errors else ""
        rows = [ap for ap in snap.get("aps", [])
                if getattr(ap, "beacons", 0) or getattr(ap, "ssid", "")]
        self.count = len(rows)
        self._last_stats = {
            "mode": "monitor",
            "clients": len(snap.get("clients", [])),
            "probes": len(snap.get("ssids", [])),
            "pps": int(snap.get("pps") or 0),
            "packets": int(snap.get("packets") or 0),
        }
        return rows

    def stats(self) -> dict:
        return dict(self._last_stats or {"mode": "monitor"})


class WardriveWifiSource:
    """Try passive monitor capture, then fall back to managed iw scanning."""

    def __init__(self, managed_iface: str | None = None,
                 mode: str = "auto", bands: set[str] | None = None):
        self.managed_iface = managed_iface
        self.mode_setting = mode if mode in ("auto", "managed", "monitor") else "auto"
        self.bands = bands or {"2.4", "5"}
        self.managed: WifiSource | None = None
        self.monitor: MonitorWifiSource | None = None
        self.active_mode = "managed"
        self.error = ""
        self.fallback_reason = ""

    @property
    def iface(self) -> str:
        if self.monitor is not None:
            return self.monitor.iface
        if self.managed is not None:
            return self.managed.iface
        if self.managed_iface:
            return self.managed_iface
        try:
            return preferred_wifi_iface()
        except Exception:
            return ""

    @property
    def mode(self) -> str:
        return self.active_mode

    @property
    def running(self) -> bool:
        if self.monitor is not None and self.monitor.running:
            return True
        return bool(self.managed is not None and self.managed.running)

    def start(self) -> None:
        if self.mode_setting in ("auto", "monitor"):
            try:
                mon, created, err = recon.ensure_monitor()
                if mon:
                    source = MonitorWifiSource(
                        mon, created_from=created, bands=self.bands)
                    source.start()
                    self.monitor = source
                    self.active_mode = "monitor"
                    self.error = ""
                    return
                self.fallback_reason = err or "no monitor adapter"
            except Exception as exc:
                self.fallback_reason = str(exc)[:160]
            if self.mode_setting == "monitor":
                raise RuntimeError(self.fallback_reason or
                                   "monitor mode unavailable")
        self.managed = WifiSource(self.managed_iface)
        self.managed.start()
        self.active_mode = "managed"
        self.error = self.managed.error

    def stop(self) -> None:
        if self.monitor is not None:
            self.monitor.stop()
            self.monitor = None
        if self.managed is not None:
            self.managed.stop()
            self.managed = None

    def snapshot(self) -> list:
        if self.monitor is not None:
            rows = self.monitor.snapshot()
            self.error = self.monitor.error
            return rows
        if self.managed is not None:
            rows = self.managed.snapshot()
            self.error = self.managed.error
            return rows
        return []

    def stats(self) -> dict:
        if self.monitor is not None:
            stats = self.monitor.stats()
            stats["fallback"] = self.fallback_reason
            return stats
        return {"mode": "managed", "clients": 0, "probes": 0,
                "pps": 0, "packets": 0, "fallback": self.fallback_reason}


class BleSource:
    """Periodic BlueZ scan; keeps the strongest/latest observation per device."""

    def __init__(self, duration: int = 5, interval: float = 2.0):
        self.duration = max(2, min(20, int(duration)))
        self.interval = max(2.0, float(interval))
        self._devices: dict[str, BleObservation] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.error = ""

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop,
                                        args=(self._stop,),
                                        name="cinder-nightrider-ble",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        stop = self._stop
        stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=self.duration + 4.0)
        if self._thread is thread and (thread is None or not thread.is_alive()):
            self._thread = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                rows = bluetooth.scan(self.duration)
                if stop.is_set():
                    break
                now = time.time()
                with self._lock:
                    for device in rows:
                        if not device.address:
                            continue
                        current = self._devices.get(device.address)
                        if current is None:
                            current = BleObservation(
                                address=device.address,
                                name=device.name,
                                rssi=device.rssi,
                                address_type=device.address_type,
                                last_seen=now,
                            )
                            self._devices[device.address] = current
                        else:
                            current.name = device.name or current.name
                            current.rssi = (device.rssi
                                            if device.rssi is not None
                                            else current.rssi)
                            current.address_type = (device.address_type
                                                    or current.address_type)
                            current.last_seen = now
                    stale = [address for address, row in self._devices.items()
                             if now - row.last_seen > 90.0]
                    for address in stale:
                        del self._devices[address]
                self.error = ""
            except Exception as exc:  # adapter busy / BlueZ unavailable
                self.error = str(exc)[:120]
            stop.wait(self.interval)

    def snapshot(self) -> list[BleObservation]:
        with self._lock:
            rows = list(self._devices.values())
        rows.sort(key=lambda row: (row.rssi is None,
                                   -(row.rssi or -999),
                                   row.display.lower()))
        return rows


def _wifi_row(ap, fix) -> list[str]:
    channel = str(getattr(ap, "channel", "") or "")
    freq = getattr(ap, "freq", "") or getattr(ap, "frequency", "")
    try:
        freq_int = int(freq) if freq else None
    except (TypeError, ValueError):
        freq_int = None
    dbm = getattr(ap, "dbm", None)
    return [
        str(getattr(ap, "bssid", "") or ""),
        str(getattr(ap, "ssid", "") or ""),
        wardrive.auth_mode(str(getattr(ap, "security", "") or "")),
        wardrive._stamp(fix.ts), channel,
        wardrive.frequency(channel, freq_int),
        str(dbm if dbm is not None else ""),
        f"{fix.lat:.8f}", f"{fix.lon:.8f}",
        f"{fix.altitude:.1f}", f"{fix.accuracy:.1f}", "", "", "WIFI",
    ]


class NightriderRecorder:
    """Append WiFi and BLE observations to a WiGLE CSV while a fix is fresh."""

    def __init__(self, paths, wifi_source: WifiSource,
                 ble_source: BleSource, gps: wardrive.GpsReader):
        self.paths = paths
        self.wifi_source = wifi_source
        self.ble_source = ble_source
        self.gps = gps
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._seen: set[tuple] = set()
        self._feed: list[dict] = []
        self.wifi_seen: set[str] = set()
        self.ble_seen: set[str] = set()
        self.open_seen: set[str] = set()
        self.rows = 0
        self.file: Path | None = None
        self.last_fix = None
        self.error = ""
        self._wait_for_fix = False

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _create_file(self) -> None:
        if self.file is not None:
            return
        header = (
            "WigleWifi-1.6,appRelease=" + APP_RELEASE +
            ",model=CardputerZero,release=Kali,device=cinder,display=320x170,"
            "board=CM0,brand=M5Stack,star=Sol,body=3,subBody=0\n" +
            wardrive.CSV_HEADER + "\n")
        self.file = wardrive.create_recording_csv(
            self.paths, header, _stamp_name())
        wardrive.register_active(self.file)

    def start(self, wait_for_fix: bool = False) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._wait_for_fix = bool(wait_for_fix)
        self.file = None
        if not self._wait_for_fix:
            self._create_file()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run_loop,
                                        args=(self._stop,),
                                        name="cinder-nightrider",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        stop = self._stop
        stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=4.0)
        if self._thread is thread and (thread is None or not thread.is_alive()):
            self._thread = None

    def _run_loop(self, stop: threading.Event) -> None:
        try:
            self._loop(stop)
        finally:
            wardrive.unregister_active(self.file)

    def _loop(self, stop: threading.Event) -> None:
        if self.file is None:
            while not stop.wait(1.0):
                fix = self.gps.fix()
                self.error = self.gps.last_error if fix is None else ""
                for ap in self.wifi_source.snapshot():
                    self._observe_wifi(ap)
                for device in self.ble_source.snapshot():
                    self._observe_ble(device)
                if fix is not None:
                    self._create_file()
                    break
            if self.file is None:
                return
        with self.file.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            while not stop.wait(2.0):
                fix = self.gps.fix()
                if fix is None:
                    self.error = self.gps.last_error
                    # Keep the live dashboard populated while waiting for a
                    # phone fix; only CSV rows require coordinates.
                    for ap in self.wifi_source.snapshot():
                        self._observe_wifi(ap)
                    for device in self.ble_source.snapshot():
                        self._observe_ble(device)
                    continue
                self.last_fix = fix
                self.error = ""
                wrote = False
                for ap in self.wifi_source.snapshot():
                    if self._record_wifi(writer, ap, fix):
                        wrote = True
                for device in self.ble_source.snapshot():
                    if self._record_ble(writer, device, fix):
                        wrote = True
                if wrote:
                    handle.flush()
                    try:
                        os.fsync(handle.fileno())
                    except OSError:
                        pass
                if len(self._seen) > 20000:
                    self._seen = set(list(self._seen)[-10000:])

    def _remember(self, kind: str, mac: str, fix) -> bool:
        bucket = int(fix.ts // 5)
        key = (kind, mac, bucket)
        with self._lock:
            if key in self._seen:
                return False
            self._seen.add(key)
        return True

    @staticmethod
    def _wifi_fresh(ap) -> bool:
        seen = getattr(ap, "last_seen", 0.0) or 0.0
        if not seen:
            return True
        seen = float(seen)
        # WifiScanner stamps monotonic time; recon.AP stamps wall-clock time.
        # Accept a fresh observation from either source.
        age = min(abs(time.time() - seen),
                  abs(time.monotonic() - seen))
        return age <= WIFI_FRESH_S

    @staticmethod
    def _ble_fresh(device) -> bool:
        seen = getattr(device, "last_seen", 0.0) or 0.0
        return not seen or (time.time() - float(seen)) <= BLE_FRESH_S

    def _observe_wifi(self, ap) -> None:
        if not self._wifi_fresh(ap):
            return
        mac = str(getattr(ap, "bssid", "") or "")
        if not mac:
            return
        dbm = getattr(ap, "dbm", None)
        ssid = str(getattr(ap, "ssid", "") or "")
        security = str(getattr(ap, "security", "") or "")
        channel = str(getattr(ap, "channel", "") or "")
        self.wifi_seen.add(mac)
        if wardrive.auth_mode(security) == "[ESS]":
            self.open_seen.add(mac)
        self._feed_append("WIFI", ssid or "<hidden>", mac, dbm, security,
                          channel)

    def _observe_ble(self, device) -> None:
        if not self._ble_fresh(device):
            return
        mac = str(getattr(device, "address", "") or "")
        if not mac:
            return
        name = str(getattr(device, "display", "") or "")
        if not name or name == "<unnamed>":
            name = f"BLE {mac[-5:]}"
        self.ble_seen.add(mac)
        self._feed_append("BLE", name, mac, getattr(device, "rssi", None), "", "")

    def _record_wifi(self, writer, ap, fix) -> bool:
        if not self._wifi_fresh(ap):
            return False
        mac = str(getattr(ap, "bssid", "") or "")
        if not mac:
            return False
        if not self._remember("W", mac, fix):
            return False
        writer.writerow(_wifi_row(ap, fix))
        self.rows += 1
        self._observe_wifi(ap)
        return True

    def _record_ble(self, writer, device, fix) -> bool:
        if not self._ble_fresh(device):
            return False
        mac = str(getattr(device, "address", "") or "")
        if not mac:
            return False
        if not self._remember("B", mac, fix):
            return False
        writer.writerow(wardrive._ble_row(device, fix))
        self.rows += 1
        self._observe_ble(device)
        return True

    def _feed_append(self, kind: str, name: str, mac: str, dbm,
                     security: str, channel: str) -> None:
        if dbm is None:
            return
        entry = {
            "type": kind,
            "name": name,
            "mac": mac,
            "dbm": int(dbm),
            "security": security,
            "channel": channel,
            "signal": wifi.signal_from_dbm(int(dbm)),
            "ts": time.time(),
        }
        with self._lock:
            self._feed.append(entry)
            if len(self._feed) > 80:
                self._feed = self._feed[-80:]

    def feed(self, limit: int = 6) -> list[dict]:
        with self._lock:
            rows = list(self._feed)
        latest: dict[tuple[str, str], dict] = {}
        for row in rows:
            latest[(row["type"], row["mac"])] = row
        ordered = sorted(latest.values(),
                         key=lambda row: (-row["dbm"], row["name"].lower()))
        return ordered[:max(1, limit)]

    def status(self) -> dict:
        return {
            "running": self.running,
            "file": self.file.name if self.file else "",
            "rows": self.rows,
            "wifi": len(self.wifi_seen),
            "ble": len(self.ble_seen),
            "open": len(self.open_seen),
            "gps": self.gps.status(),
            "gps_fresh": self.gps.fresh(),
            "gps_age": self.gps.age(),
            "feed": self.feed(8),
            "error": self.error or self.wifi_source.error or self.ble_source.error,
        }


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    rad = math.radians
    dlat = rad(lat2 - lat1)
    dlon = rad(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2
         + math.cos(rad(lat1)) * math.cos(rad(lat2))
         * math.sin(dlon / 2) ** 2)
    return 6371000.0 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def summarize_file(path: Path | None, duration: float = 0.0,
                   stats: dict | None = None, source: str = "auto",
                   started_at: float | None = None,
                   stopped_at: float | None = None) -> dict:
    stats = stats or {}
    summary = {
        "file": path.name if path is not None else "",
        "duration_seconds": round(max(0.0, float(duration)), 1),
        "started_at": started_at or 0.0,
        "stopped_at": stopped_at or time.time(),
        "source": source,
        "rows": 0, "wifi_rows": 0, "ble_rows": 0,
        "unique_macs": 0, "fix_rows": 0,
        "accuracy_avg": None, "distance_m": 0.0,
        "first_lat": None, "first_lon": None,
        "last_lat": None, "last_lon": None,
        "wifi": int(stats.get("wifi") or 0),
        "ble": int(stats.get("ble") or 0),
        "open": int(stats.get("open") or 0),
        "wifi_mode": str(stats.get("wifi_mode") or ""),
        "clients": int(stats.get("clients") or 0),
        "probes": int(stats.get("probes") or 0),
    }
    if path is None or not path.is_file():
        return summary
    macs = set()
    accuracies = []
    previous = None
    distance = 0.0
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            handle.readline()
            handle.readline()
            reader = csv.reader(handle)
            for row in reader:
                if len(row) < 14:
                    continue
                mac = row[0].strip().lower()
                if mac:
                    macs.add(mac)
                summary["rows"] += 1
                kind = row[13].strip().upper()
                if kind == "BLE":
                    summary["ble_rows"] += 1
                else:
                    summary["wifi_rows"] += 1
                try:
                    lat = float(row[7])
                    lon = float(row[8])
                except (TypeError, ValueError):
                    continue
                if abs(lat) > 90 or abs(lon) > 180 or (lat == 0 and lon == 0):
                    continue
                summary["fix_rows"] += 1
                if summary["first_lat"] is None:
                    summary["first_lat"], summary["first_lon"] = lat, lon
                summary["last_lat"], summary["last_lon"] = lat, lon
                try:
                    acc = float(row[10])
                    if acc > 0:
                        accuracies.append(acc)
                except (TypeError, ValueError):
                    pass
                if previous is not None:
                    step = _haversine_m(previous[0], previous[1], lat, lon)
                    if step >= 0.5:
                        distance += step
                previous = (lat, lon)
    except OSError:
        return summary
    summary["unique_macs"] = len(macs)
    if accuracies:
        summary["accuracy_avg"] = round(sum(accuracies) / len(accuracies), 2)
    summary["distance_m"] = round(distance, 1)
    return summary


def save_summary(path: Path | None, summary: dict) -> Path | None:
    if path is None:
        return None
    target = path.with_suffix(".summary.json")
    try:
        target.write_text(json.dumps(summary, indent=2) + "\n",
                          encoding="utf-8")
        return target
    except OSError:
        return None


def summary_lines(summary: dict, queued: bool = False) -> list[str]:
    def ago(value) -> str:
        return f"{value:.1f}" if isinstance(value, float) else "?"

    lines = [
        "# Wardrive summary",
        f"file       {summary.get('file') or '(none)'}",
        f"duration   {ago(float(summary.get('duration_seconds') or 0))} s",
        f"source     {summary.get('source', '?')}",
    ]
    if summary.get("wifi_mode"):
        lines.append(f"wifi mode  {summary['wifi_mode']}")
    if summary.get("clients") or summary.get("probes"):
        lines.append(f"clients    {summary.get('clients', 0)} · "
                     f"probes {summary.get('probes', 0)}")
    lines += [
        "",
        f"rows       {summary.get('rows', 0)}",
        f"wifi rows  {summary.get('wifi_rows', 0)}",
        f"ble rows   {summary.get('ble_rows', 0)}",
        f"unique MAC {summary.get('unique_macs', 0)}",
        f"fix rows   {summary.get('fix_rows', 0)}",
        f"distance   {float(summary.get('distance_m') or 0) / 1000:.2f} km",
    ]
    if summary.get("accuracy_avg") is not None:
        lines.append(f"avg acc    {summary['accuracy_avg']:.1f} m")
    if summary.get("last_lat") is not None:
        lines += ["", "# last position",
                  f"{summary['last_lat']:.6f}, {summary['last_lon']:.6f}"]
    lines += ["", "upload     " + ("queued for retry" if queued else
                                    "not queued")]
    return lines


class NightriderSession:
    """Owns Wi-Fi, BLE, GPS and the phone-facing web UI for one drive."""

    def __init__(self, paths, wifi_iface: str | None = None,
                 gps_source: str = "auto", wait_for_fix: bool = False,
                 wifi_mode: str = "auto"):
        self.paths = paths
        self.wait_for_fix = bool(wait_for_fix)
        self.gps = wardrive.GpsReader(max_age=30.0, source=gps_source)
        self.wifi = WardriveWifiSource(wifi_iface, mode=wifi_mode)
        self.ble = BleSource()
        self.recorder = NightriderRecorder(paths, self.wifi, self.ble, self.gps)
        self.web: wardrive.WardriveWeb | None = None
        self.error = ""
        self.started_at = 0.0

    def set_gps_source(self, source: str) -> None:
        self.gps.set_source(source)

    @property
    def running(self) -> bool:
        return self.recorder.running

    def start(self) -> bool:
        self.started_at = time.monotonic()
        self.gps.start_diagnostics()
        self.web = wardrive.WardriveWeb(self.paths, self.gps,
                                        stats=self.status)
        if not self.web.start():
            self.error = self.web.error
        self.wifi.start()
        self.ble.start()
        self.recorder.start(wait_for_fix=self.wait_for_fix)
        return self.recorder.running

    def stop(self) -> None:
        self.gps.stop_diagnostics()
        self.recorder.stop()
        self.wifi.stop()
        self.ble.stop()
        if self.web is not None:
            self.web.stop()
            self.web = None

    def status(self) -> dict:
        base = self.recorder.status()
        web = {
            "running": self.web is not None and self.web.server is not None,
            "scheme": self.web.scheme if self.web else "",
            "port": self.web.port if self.web else 0,
            "error": self.web.error if self.web else "",
        }
        base.update({
            "elapsed": round(time.monotonic() - self.started_at, 1)
            if self.started_at else 0.0,
            "iface": self.wifi.iface,
            "wifi_mode": self.wifi.mode,
            "wifi_fallback": getattr(self.wifi, "fallback_reason", ""),
            "wifi_error": self.wifi.error,
            "clients": int(self.wifi.stats().get("clients", 0)),
            "probes": int(self.wifi.stats().get("probes", 0)),
            "ble_error": self.ble.error,
            "web": web,
            "gps_source": self.gps.source,
            "waiting_for_fix": bool(self.wait_for_fix and self.recorder.running
                                    and self.recorder.file is None),
            "dongle": wardrive.gps_dongle_status(),
            "error": self.error or base.get("error", ""),
            "running": self.recorder.running,
        })
        return base

    def feed(self, limit: int = 6) -> list[dict]:
        return self.recorder.feed(limit)
