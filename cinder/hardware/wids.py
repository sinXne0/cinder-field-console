"""Rogue AP and wireless intrusion detection.

Two complementary paths:

* **Scan analysis** compares the current cached/active scan against a saved
  local BSSID baseline and looks for security downgrades, SSID changes and
  evil-twin candidates (same SSID, unexpected new BSSID, weaker security).
* **Monitor WIDS** passively receives 802.11 management frames on a monitor
  adapter, counts deauthentication/disassociation bursts and watches beacons
  for SSID/security anomalies on known BSSIDs.

Everything is passive receive-only.  Starting monitor mode changes adapter
state and requires confirmation; no frames are transmitted.
"""

from __future__ import annotations

import collections
import datetime as dt
import json
import os
import socket
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .. import privacy
from . import posture, radio, recon
from .capability import run

DEAUTH_THRESHOLD = 12
DISASSOC_THRESHOLD = 10
WINDOW_SECONDS = 5.0
ALERT_COOLDOWN = 10.0
SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


@dataclass
class Alert:
    severity: str
    kind: str
    title: str
    detail: str
    bssid: str = ""
    ssid: str = ""
    ts: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        if self.ssid:
            privacy.register_ssid(self.ssid)
        if self.bssid:
            self.bssid = self.bssid.upper()

    @property
    def display(self) -> str:
        return f"{self.title}" + (f" · {self.ssid}" if self.ssid else "")

    def as_dict(self) -> dict:
        return asdict(self)


def baseline_path(paths) -> Path:
    return Path(paths.data) / "wids" / "baseline.json"


def _norm_bssid(value: str) -> str:
    return str(value or "").strip().upper()


def _row_field(row, name: str, default=""):
    if isinstance(row, dict):
        return row.get(name, default)
    return getattr(row, name, default)


def security_strength(security: str, row=None) -> int:
    """Coarse strength rank: 0 open/WEP, 1 WPA, 2 WPA2, 3 transition, 4 WPA3."""
    upper = str(security or "").upper()
    if getattr(row, "owe", False) or "OWE" in upper or "ENHANCED OPEN" in upper:
        return 3
    if getattr(row, "transition", False) or "WPA2/3" in upper or "WPA2/WPA3" in upper:
        return 3
    if "SAE" in upper or "WPA3" in upper:
        return 4
    if "WPA2" in upper or "EAP" in upper or "802.1X" in upper:
        return 2
    if "WEP" in upper:
        return 0
    if upper.strip() == "WPA" or "WPA " in upper or upper.startswith("WPA"):
        return 1
    return 0


def _strength_label(rank: int) -> str:
    return {0: "open/WEP", 1: "WPA", 2: "WPA2", 3: "WPA2/3", 4: "WPA3"}.get(rank, "?")


def _baseline_entry(row) -> dict:
    return {
        "ssid": str(_row_field(row, "ssid", "") or ""),
        "security": str(_row_field(row, "security", "") or "open"),
        "channel": str(_row_field(row, "channel", "") or ""),
    }


def save_baseline(paths, rows) -> tuple[Path, int]:
    target = baseline_path(paths)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(target.parent, 0o700)
    except OSError:
        pass
    aps: dict[str, dict] = {}
    for row in rows or []:
        bssid = _norm_bssid(_row_field(row, "bssid", ""))
        if not bssid:
            continue
        aps[bssid] = _baseline_entry(row)
    payload = {
        "saved": dt.datetime.now().isoformat(timespec="seconds"),
        "aps": aps,
    }
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(target)
    return target, len(aps)


def load_baseline(paths) -> dict[str, dict]:
    try:
        raw = json.loads(baseline_path(paths).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    rows = raw.get("aps") if isinstance(raw.get("aps"), dict) else raw
    result: dict[str, dict] = {}
    if not isinstance(rows, dict):
        return {}
    for bssid, value in rows.items():
        key = _norm_bssid(bssid)
        if not key:
            continue
        if isinstance(value, dict):
            result[key] = {
                "ssid": str(value.get("ssid", "") or ""),
                "security": str(value.get("security", "open") or "open"),
                "channel": str(value.get("channel", "") or ""),
            }
        elif isinstance(value, str):
            result[key] = {"ssid": value, "security": "open", "channel": ""}
    return result


def baseline_info(paths) -> dict:
    try:
        raw = json.loads(baseline_path(paths).read_text(encoding="utf-8"))
        saved = raw.get("saved", "") if isinstance(raw, dict) else ""
    except (OSError, ValueError):
        saved = ""
    aps = load_baseline(paths)
    return {"saved": saved, "count": len(aps),
            "ssids": sorted({row.get("ssid", "") for row in aps.values()
                             if row.get("ssid")})}


def detect(rows, baseline: dict[str, dict] | None = None,
           monitor_alerts: list[Alert] | None = None) -> list[Alert]:
    """Compare scan rows against a BSSID baseline and each other."""
    baseline = baseline or {}
    alerts: list[Alert] = []
    seen_keys: set[tuple] = set()

    def add(severity, kind, title, detail, bssid="", ssid=""):
        key = (kind, _norm_bssid(bssid), ssid, title)
        if key in seen_keys:
            return
        seen_keys.add(key)
        alerts.append(Alert(severity, kind, title, detail, bssid, ssid))

    by_ssid_base: dict[str, list[tuple[str, dict]]] = {}
    for bssid, entry in baseline.items():
        ssid = str(entry.get("ssid", "") or "")
        if ssid:
            by_ssid_base.setdefault(ssid.casefold(), []).append(
                (_norm_bssid(bssid), entry))

    current_by_ssid: dict[str, list[dict]] = {}
    for row in rows or []:
        bssid = _norm_bssid(_row_field(row, "bssid", ""))
        if not bssid:
            continue
        ssid = str(_row_field(row, "ssid", "") or "")
        security = str(_row_field(row, "security", "") or "open")
        channel = str(_row_field(row, "channel", "") or "")
        strength = security_strength(security, row)
        if ssid:
            current_by_ssid.setdefault(ssid.casefold(), []).append(row)
        known = baseline.get(bssid)
        if known is not None:
            known_ssid = str(known.get("ssid", "") or "")
            known_sec = str(known.get("security", "") or "open")
            known_rank = security_strength(known_sec)
            if ssid and known_ssid and ssid != known_ssid:
                add("medium", "ssid_changed", "BSSID SSID changed",
                    f"{bssid} was {known_ssid!r}, now {ssid!r}", bssid, ssid)
            if strength < known_rank:
                add("high", "security_downgrade", "Security downgrade",
                    f"{bssid} ({ssid or 'hidden'}) dropped from "
                    f"{known_sec} ({_strength_label(known_rank)}) to "
                    f"{security} ({_strength_label(strength)})", bssid, ssid)
            known_channel = str(known.get("channel", "") or "")
            if channel and known_channel and channel != known_channel:
                add("low", "channel_changed", "Channel changed",
                    f"{bssid} ({ssid or 'hidden'}) moved ch{known_channel} -> "
                    f"ch{channel}", bssid, ssid)
            continue
        # Unknown BSSID: check whether it clones a known SSID.
        if ssid:
            known_same_ssid = by_ssid_base.get(ssid.casefold())
            if known_same_ssid:
                baseline_ranks = [security_strength(entry.get("security", ""))
                                  for _base, entry in known_same_ssid]
                best = max(baseline_ranks) if baseline_ranks else 0
                if strength < best:
                    add("high", "evil_twin", "Evil twin candidate",
                        f"new BSSID {bssid} advertises {ssid!r} as "
                        f"{security}; known BSSIDs use "
                        f"{_strength_label(best)}", bssid, ssid)
                else:
                    add("medium", "new_bssid", "New BSSID for known SSID",
                        f"{bssid} advertises known SSID {ssid!r} "
                        f"({security} ch{channel or '?'})", bssid, ssid)
            elif strength == 0:
                add("low", "open_network", "New open network",
                    f"{bssid} advertises {ssid!r} without encryption",
                    bssid, ssid)

    # Current-scan cross-check: same SSID, mixed security strengths.
    for group in current_by_ssid.values():
        if len(group) < 2:
            continue
        ranked = [(security_strength(_row_field(row, "security", ""),
                                     row), row) for row in group]
        best = max(rank for rank, _row in ranked)
        for rank, row in ranked:
            if best - rank >= 2:
                bssid = _norm_bssid(_row_field(row, "bssid", ""))
                ssid = str(_row_field(row, "ssid", "") or "")
                add("high", "evil_twin_cluster", "SSID security mismatch",
                    f"{ssid!r} has multiple BSSIDs: {bssid} uses "
                    f"{_row_field(row, 'security', '')} while another uses "
                    f"{_strength_label(best)}", bssid, ssid)

    if monitor_alerts:
        alerts.extend(monitor_alerts)
    alerts.sort(key=lambda item: (SEVERITY_ORDER.get(item.severity, 9),
                                  -item.ts))
    return alerts


def analyze(paths, rows=None) -> list[Alert]:
    if rows is None:
        rows = posture.cached_postures()
    return detect(rows, load_baseline(paths))


def sim_baseline() -> dict[str, dict]:
    return {
        "02:11:22:33:44:55": {"ssid": "FIELD-LAB", "security": "WPA3",
                              "channel": "6"},
        "02:AA:BB:CC:DD:EE": {"ssid": "cinder-demo", "security": "WPA2/3",
                               "channel": "11"},
        "02:00:00:00:00:10": {"ssid": "office-mesh", "security": "WPA3",
                               "channel": "149"},
        "02:00:00:00:00:20": {"ssid": "field-lab", "security": "WPA3",
                               "channel": "6"},
        "02:00:00:00:00:30": {"ssid": "warehouse", "security": "WPA2",
                               "channel": "1"},
    }


def sim_rows() -> list[posture.ApPosture]:
    rows = list(posture.sim_postures())
    rows.append(posture.ApPosture(
        bssid="02:00:00:00:00:20", ssid="field-lab", dbm=-49, channel="6",
        freq="2437", security="open", pmf="off", source="sim",
    ))
    rows.append(posture.ApPosture(
        bssid="02:00:00:00:00:30", ssid="warehouse", dbm=-66, channel="1",
        freq="2412", security="WPA", wpa=True, pmf="off", source="sim",
    ))
    return rows


def sim_alerts() -> list[Alert]:
    return [
        Alert("high", "evil_twin", "Evil twin candidate",
              "new BSSID 02:00:00:00:00:20 advertises 'field-lab' as open; "
              "known BSSID 02:11:22:33:44:55 uses WPA3",
              "02:00:00:00:00:20", "field-lab"),
        Alert("high", "security_downgrade", "Security downgrade",
              "02:00:00:00:00:30 (warehouse) dropped from WPA2 to WPA",
              "02:00:00:00:00:30", "warehouse"),
        Alert("high", "deauth_flood", "Deauth flood",
              "18 deauth frames from 02:DE:AD:BE:EF:99 in 5s (threshold 12)",
              "02:DE:AD:BE:EF:99", ""),
        Alert("medium", "new_bssid", "New BSSID for known SSID",
              "02:00:00:00:00:40 advertises known SSID 'cinder-demo' "
              "(WPA2 ch11)", "02:00:00:00:00:40", "cinder-demo"),
    ]


# -- monitor-mode frame parsing ---------------------------------------------

def parse_wids_frame(buf: bytes) -> dict | None:
    """Parse radiotap + 802.11 into a WIDS event (deauth/disassoc/beacon)."""
    rt_len, frequency, dbm = recon.parse_radiotap(buf)
    frame = buf[rt_len:] if rt_len else buf
    if len(frame) < 24:
        return None
    fc = frame[0] | (frame[1] << 8)
    ftype = (fc >> 2) & 3
    subtype = (fc >> 4) & 0xF
    addr1 = recon._mac(frame[4:10])
    addr2 = recon._mac(frame[10:16])
    addr3 = recon._mac(frame[16:22])
    if ftype == 0 and subtype in (10, 12):
        reason = 0
        if len(frame) >= 26:
            reason = frame[24] | (frame[25] << 8)
        return {
            "kind": "deauth" if subtype == 12 else "disassoc",
            "bssid": addr3, "source": addr2, "destination": addr1,
            "reason": reason, "channel": recon.freq_to_channel(frequency or 0),
            "dbm": dbm, "ts": time.time(),
        }
    if ftype == 0 and subtype in (4, 5, 8):
        event = recon.parse_frame(buf)
        if event is None:
            return None
        event["source"] = addr2
        return event
    return None


class WidsMonitor:
    """Passive monitor-mode WIDS receiver with channel hopping."""

    def __init__(self, baseline: dict[str, dict] | None = None,
                 bands: set[str] | None = None, dwell: float = 0.35):
        self.baseline = baseline or {}
        self.bands = bands or {"2.4", "5"}
        self.dwell = max(0.05, min(2.0, float(dwell)))
        self.state = "idle"
        self.error = ""
        self.iface = ""
        self.created_from = ""
        self.frames = 0
        self.deauth = 0
        self.disassoc = 0
        self.beacons = 0
        self.probes = 0
        self.alerts: list[Alert] = []
        self.errors: list[str] = []
        self.started_at = 0.0
        self.revision = 0
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._sock = None
        self._threads: list[threading.Thread] = []
        self._deauth_times: collections.deque[float] = collections.deque()
        self._disassoc_times: collections.deque[float] = collections.deque()
        self._last_alert: dict[tuple, float] = {}
        self._seen_aps: dict[str, dict] = {}
        self._channels = recon.channels_for(self.bands)

    @property
    def running(self) -> bool:
        return self.state == "running"

    def start(self) -> None:
        if self.running:
            return
        held = radio.acquire("wids")
        if not held.ok:
            raise RuntimeError(f"radio busy with {held.holder}")
        try:
            mon, created, error = recon.ensure_monitor()
            if not mon:
                raise RuntimeError(error or "no monitor-capable adapter")
            self.iface = mon
            self.created_from = created
            run(["ip", "link", "set", mon, "up"], timeout=5)
            sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW,
                                 socket.htons(0x0003))
            sock.bind((mon, 0))
            sock.settimeout(0.25)
            self._sock = sock
            stop = threading.Event()
            self._stop = stop
            self.started_at = time.time()
            self.state = "running"
            self.error = ""
            capture = threading.Thread(target=self._capture_loop, args=(stop,),
                                       name="cinder-wids-capture", daemon=True)
            hopper = threading.Thread(target=self._hop_loop, args=(stop,),
                                      name="cinder-wids-hop", daemon=True)
            self._threads = [capture, hopper]
            capture.start()
            hopper.start()
        except Exception:
            self._cleanup()
            radio.release("wids")
            raise

    def _hop_loop(self, stop: threading.Event) -> None:
        index = 0
        while not stop.is_set() and self._channels:
            channel = self._channels[index % len(self._channels)]
            index += 1
            rc, out, err = run(["iw", "dev", self.iface, "set", "channel",
                                str(channel)], timeout=3)
            if stop.is_set():
                break
            if rc != 0:
                message = (err or out).strip()
                if message:
                    with self._lock:
                        if message not in self.errors:
                            self.errors = (self.errors + [message])[-4:]
            if stop.wait(self.dwell):
                break

    def _capture_loop(self, stop: threading.Event) -> None:
        sock = self._sock
        if sock is None:
            return
        while not stop.is_set():
            try:
                data = sock.recv(65535)
            except socket.timeout:
                continue
            except OSError as exc:
                if stop.is_set():
                    break
                with self._lock:
                    self.errors = (self.errors + [str(exc)])[-4:]
                stop.wait(0.3)
                continue
            if stop.is_set():
                break
            event = parse_wids_frame(data)
            if event is not None:
                self._ingest(event)

    def _emit(self, key: tuple, alert: Alert) -> None:
        now = time.monotonic()
        if now - self._last_alert.get(key, 0.0) < ALERT_COOLDOWN:
            return
        self._last_alert[key] = now
        if len(self._last_alert) > 512:
            cutoff = now - max(ALERT_COOLDOWN * 2, 30.0)
            for old_key, stamp in list(self._last_alert.items()):
                if stamp < cutoff:
                    self._last_alert.pop(old_key, None)
            while len(self._last_alert) > 256:
                oldest = min(self._last_alert,
                             key=self._last_alert.get)
                self._last_alert.pop(oldest, None)
        alert.ts = time.time()
        self.alerts.append(alert)
        if len(self.alerts) > 200:
            del self.alerts[:-200]

    def _ingest(self, event: dict) -> None:
        now = time.time()
        kind = event.get("kind")
        with self._lock:
            self.frames += 1
            self.revision += 1
            if kind in ("deauth", "disassoc"):
                bucket = self._deauth_times if kind == "deauth" else self._disassoc_times
                if kind == "deauth":
                    self.deauth += 1
                else:
                    self.disassoc += 1
                bucket.append(now)
                cutoff = now - WINDOW_SECONDS
                while bucket and bucket[0] < cutoff:
                    bucket.popleft()
                threshold = (DEAUTH_THRESHOLD if kind == "deauth"
                             else DISASSOC_THRESHOLD)
                if len(bucket) >= threshold:
                    source = str(event.get("source") or event.get("bssid") or "?")
                    title = "Deauth flood" if kind == "deauth" else "Disassoc flood"
                    self._emit((kind, source), Alert(
                        "high", f"{kind}_flood", title,
                        f"{len(bucket)} {kind} frames from {source} in "
                        f"{int(WINDOW_SECONDS)}s (threshold {threshold})",
                        source, "",
                    ))
            elif kind == "beacon":
                self.beacons += 1
                bssid = _norm_bssid(event.get("bssid", ""))
                ssid = str(event.get("ssid", "") or "")
                security = str(event.get("security", "") or "open")
                channel = str(event.get("channel", "") or "")
                if not bssid:
                    return
                known = self.baseline.get(bssid)
                if known is not None:
                    known_ssid = str(known.get("ssid", "") or "")
                    known_sec = str(known.get("security", "") or "open")
                    if ssid and known_ssid and ssid != known_ssid:
                        self._emit(("ssid", bssid), Alert(
                            "medium", "ssid_changed", "BSSID SSID changed",
                            f"{bssid} was {known_ssid!r}, now {ssid!r}",
                            bssid, ssid))
                    if security_strength(security) < security_strength(known_sec):
                        self._emit(("downgrade", bssid), Alert(
                            "high", "security_downgrade", "Security downgrade",
                            f"{bssid} ({ssid or 'hidden'}) dropped from "
                            f"{known_sec} to {security}", bssid, ssid))
                elif ssid:
                    for base_bssid, entry in self.baseline.items():
                        if str(entry.get("ssid", "")).casefold() != ssid.casefold():
                            continue
                        base_rank = security_strength(entry.get("security", ""))
                        if security_strength(security) < base_rank:
                            self._emit(("twin", bssid, ssid), Alert(
                                "high", "evil_twin", "Evil twin candidate",
                                f"new BSSID {bssid} advertises {ssid!r} as "
                                f"{security}; known {base_bssid} uses "
                                f"{entry.get('security')}", bssid, ssid))
                        break
                previous = self._seen_aps.get(bssid)
                if previous and previous.get("ssid") and ssid and \
                        previous["ssid"] != ssid:
                    self._emit(("beacon_ssid", bssid, ssid), Alert(
                        "medium", "ssid_changed", "Beacon SSID changed",
                        f"{bssid} changed from {previous['ssid']!r} to {ssid!r}",
                        bssid, ssid))
                self._seen_aps[bssid] = {"ssid": ssid, "security": security,
                                         "channel": channel, "ts": now}
                if len(self._seen_aps) > 2048:
                    cutoff = now - 300.0
                    for old_bssid, row in list(self._seen_aps.items()):
                        if float(row.get("ts", 0.0)) < cutoff:
                            self._seen_aps.pop(old_bssid, None)
                    while len(self._seen_aps) > 1024:
                        oldest = min(
                            self._seen_aps,
                            key=lambda key: float(
                                self._seen_aps[key].get("ts", 0.0)))
                        self._seen_aps.pop(oldest, None)
            elif kind == "probe_req":
                self.probes += 1

    def _cleanup(self) -> None:
        self._stop.set()
        current = threading.current_thread()
        threads, self._threads = self._threads, []
        for thread in threads:
            if thread is not current:
                thread.join(timeout=4.0)
        self._threads = []
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self.created_from:
            run(["airmon-ng", "stop", self.iface], timeout=20)
            if self.iface == self.created_from:
                run(["ip", "link", "set", self.iface, "down"], timeout=5)
                run(["iw", "dev", self.iface, "set", "type", "managed"], timeout=8)
            elif Path(f"/sys/class/net/{self.iface}").exists():
                run(["iw", "dev", self.iface, "del"], timeout=8)
            run(["ip", "link", "set", self.created_from, "up"], timeout=6)
            run(["nmcli", "dev", "set", self.created_from, "managed", "yes"],
                timeout=8)
            self.created_from = ""
        self.state = "idle"

    def stop(self) -> None:
        self._cleanup()
        radio.release("wids")

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "state": self.state,
                "running": self.running,
                "error": self.error,
                "iface": self.iface,
                "frames": self.frames,
                "deauth": self.deauth,
                "disassoc": self.disassoc,
                "beacons": self.beacons,
                "probes": self.probes,
                "alerts": [alert.as_dict() for alert in self.alerts[-80:]],
                "errors": list(self.errors),
                "revision": self.revision,
                "elapsed": (time.time() - self.started_at
                            if self.started_at else 0.0),
            }


class SimWidsMonitor:
    """Fixture monitor used by the simulator and host tests."""

    def __init__(self):
        self.state = "running"
        self.error = ""
        self.frames = 1284
        self.deauth = 18
        self.disassoc = 3
        self.beacons = 960
        self.probes = 203
        self.alerts = sim_alerts()
        self.revision = 4
        self.started_at = time.time()

    @property
    def running(self) -> bool:
        return self.state == "running"

    def start(self) -> None:
        self.state = "running"

    def stop(self) -> None:
        self.state = "idle"

    def snapshot(self) -> dict:
        return {
            "state": self.state, "running": self.running, "error": "",
            "iface": "sim0", "frames": self.frames, "deauth": self.deauth,
            "disassoc": self.disassoc, "beacons": self.beacons,
            "probes": self.probes,
            "alerts": [alert.as_dict() for alert in self.alerts],
            "errors": [], "revision": self.revision,
            "elapsed": time.time() - self.started_at,
        }


def capability() -> tuple[str, str]:
    ok, detail = recon.monitor_status()
    if ok:
        return "unverified", detail + "; monitor WIDS not exercised on hardware"
    return "degraded", "scan analysis ready; monitor WIDS needs " + detail


def alerts_summary(alerts: list[Alert]) -> dict:
    high = sum(1 for alert in alerts if alert.severity in ("critical", "high"))
    medium = sum(1 for alert in alerts if alert.severity == "medium")
    return {"total": len(alerts), "high": high, "medium": medium}


def lines(alerts: list[Alert], baseline: dict | None = None) -> list[str]:
    out = ["# Rogue AP / WIDS", ""]
    if baseline is not None:
        out.append(f"baseline BSSIDs: {len(baseline)}")
    stats = alerts_summary(alerts)
    out.append(f"alerts: {stats['total']} ({stats['high']} high, "
               f"{stats['medium']} medium)")
    out.append("")
    for alert in alerts:
        out.append(f"[{alert.severity}] {alert.title}"
                   + (f" · {alert.ssid}" if alert.ssid else ""))
        out.append(f"    {alert.detail}")
        if alert.bssid:
            out.append(f"    bssid {alert.bssid}")
        out.append("")
    if not alerts:
        out.append("No anomalies detected.")
    return out
