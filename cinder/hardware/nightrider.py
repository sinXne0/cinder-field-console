"""Nightrider: self-contained Wi-Fi + BLE wardriving for Cinder.

This is the Nightrider engine (darkLabz001/nightrider) adapted to Cinder's
hardware layer.  It scans managed Wi-Fi interfaces with ``iw`` for real dBm,
scans BLE/Classic devices with BlueZ, serves a phone GPS page over HTTPS with
a QR code, and appends WiGLE CSV rows as observations arrive.
"""

from __future__ import annotations

import csv
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import bluetooth, radio, wardrive, wifi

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
        # Do not block the UI for the full iw scan timeout.
        try:
            self.scanner._stop.set()
            thread = self.scanner._thread
            if thread is not None:
                thread.join(timeout=1.5)
            self.scanner._thread = None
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
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop,
                                        name="cinder-nightrider-ble",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                rows = bluetooth.scan(self.duration)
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
            self._stop.wait(self.interval)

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

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        root = wardrive.wardrive_dir(self.paths)
        root.mkdir(parents=True, exist_ok=True)
        stamp = _stamp_name()
        self.file = root / f"wardrive-{stamp}.csv"
        self.file.write_text(
            "WigleWifi-1.6,appRelease=" + APP_RELEASE +
            ",model=CardputerZero,release=Kali,device=cinder,display=320x170,"
            "board=CM0,brand=M5Stack,star=Sol,body=3,subBody=0\n" +
            wardrive.CSV_HEADER + "\n", encoding="utf-8")
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop,
                                        name="cinder-nightrider",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _loop(self) -> None:
        assert self.file is not None
        with self.file.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            while not self._stop.wait(2.0):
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
        return not seen or (time.monotonic() - float(seen)) <= WIFI_FRESH_S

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


class NightriderSession:
    """Owns Wi-Fi, BLE, GPS and the phone-facing web UI for one drive."""

    def __init__(self, paths, wifi_iface: str | None = None,
                 gps_source: str = "auto"):
        self.paths = paths
        self.gps = wardrive.GpsReader(max_age=30.0, source=gps_source)
        self.wifi = WifiSource(wifi_iface)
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
        self.recorder.start()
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
            "wifi_error": self.wifi.error,
            "ble_error": self.ble.error,
            "web": web,
            "gps_source": self.gps.source,
            "dongle": wardrive.gps_dongle_status(),
            "error": self.error or base.get("error", ""),
            "running": self.recorder.running,
        })
        return base

    def feed(self, limit: int = 6) -> list[dict]:
        return self.recorder.feed(limit)
