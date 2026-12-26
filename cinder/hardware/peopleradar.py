"""People Radar: Wi-Fi motion sensing plus BLE range tracking.

The CardputerZero's internal Wi-Fi radio is used as a passive motion sensor:
changes in the RSSI of the associated AP are caused by movement in the room.
A BLE device (phone, watch, earbuds) can be locked as a moving target, and its
RSSI gives an estimated range.  A single antenna cannot give bearing; the UI
labels the target as range-only.

No packets are injected and no credential or identity data is collected.  BLE
scanning uses the normal adapter and stops when the module stops.
"""

from __future__ import annotations

import json
import math
import re
import secrets
import statistics
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from ..config import Paths
from . import bluetooth, csi, rooms, wifi, zones
from .capability import run, tool

DEFAULT_TX = -59.0
PATH_LOSS = 2.0
MAX_RANGE = 6.0
SIGNAL_RE = re.compile(r"signal:\s*(-?\d+)\s*dBm", re.I)


class RadarError(RuntimeError):
    pass


@dataclass
class Target:
    address: str
    name: str = ""
    rssi: int | None = None
    distance: float | None = None
    uncertainty: float | None = None
    last_seen: float = 0.0
    history: deque[float] = field(default_factory=lambda: deque(maxlen=60))
    trend: float = 0.0
    zone: str = ""

    @property
    def display(self) -> str:
        return self.name or self.address

    @property
    def detail(self) -> str:
        bits = [self.address]
        if self.rssi is not None:
            bits.append(f"{self.rssi}dBm")
        if self.distance is not None:
            bits.append(f"~{self.distance:.1f}m")
        return "  ".join(bits)

    @property
    def stale(self) -> bool:
        return self.last_seen and time.time() - self.last_seen > 8


def estimate_distance(rssi: float, tx_power: float = DEFAULT_TX,
                      path_loss: float = PATH_LOSS) -> float:
    return 10.0 ** ((tx_power - float(rssi)) / (10.0 * path_loss))


def uncertainty(distance: float) -> float:
    return max(0.35, distance * 0.22 + 0.25)


def zone_for(distance: float | None) -> str:
    if distance is None:
        return "unknown"
    if distance < 1.5:
        return "near"
    if distance < 3.5:
        return "room"
    return "far"


def trend_text(trend: float) -> str:
    if trend < -0.15:
        return "closing"
    if trend > 0.15:
        return "leaving"
    return "steady"


def _read_rssi(iface: str) -> int | None:
    rc, out = run(["iw", "dev", iface, "link"], timeout=3)[0:2]
    if rc != 0:
        return None
    match = SIGNAL_RE.search(out)
    return int(match.group(1)) if match else None


class PeopleRadar:
    """Background Wi-Fi motion sampler and BLE target tracker."""

    def __init__(self, paths: Paths | None = None, sim: bool = False):
        self.paths = paths
        self.sim = sim
        self.iface = wifi.managed_iface() if not sim else "sim0"
        self.status = "idle"
        self.error = ""
        self.rssi: int | None = None
        self.ap_distance: float | None = None
        self.motion = 0.0
        self.motion_label = "STILL"
        self.quality = 0.0
        self.presence = False
        self._presence_until = 0.0
        self.confidence = 0.0
        self.baseline = 0.0
        self.diff_baseline = 0.0
        self.raw: deque[int] = deque(maxlen=5)
        self.samples: deque[float] = deque(maxlen=48)
        self.motion_history: deque[tuple[float, float, int | None]] = deque(maxlen=120)
        self.targets: dict[str, Target] = {}
        self.selected: str = ""
        self.tx_power = DEFAULT_TX
        self.path_loss = PATH_LOSS
        self.cal_points: list[tuple[float, int]] = []
        self.last_ble = 0.0
        self.ble_error = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._ble_thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._started = 0.0
        self.dashboard: RadarDashboard | None = None
        self.dashboard_error = ""
        self.csi = csi.CsiListener()
        self.rooms = rooms.RoomBook(paths)
        self.zones = zones.ZoneMap(paths)
        self.room: dict = {}
        self.motion_source = "RSSI"
        self._room_thread: threading.Thread | None = None
        self._load_calibration()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _path(self) -> Path | None:
        if self.paths is None:
            return None
        return self.paths.data / "peopleradar" / "calibration.json"

    def _load_calibration(self) -> None:
        path = self._path()
        if path is None:
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            try:
                value = float(data.get("tx_power", DEFAULT_TX))
                if -100 <= value <= -20:
                    self.tx_power = value
            except (TypeError, ValueError, OverflowError):
                pass
            try:
                loss = float(data.get("path_loss", PATH_LOSS))
                if 1.5 <= loss <= 4.0:
                    self.path_loss = loss
            except (TypeError, ValueError, OverflowError):
                pass
            points = data.get("points")
            if not isinstance(points, list):
                return
            clean = []
            for item in points:
                if not isinstance(item, (list, tuple)) or len(item) != 2:
                    continue
                try:
                    distance = float(item[0])
                    rssi = int(float(item[1]))
                except (TypeError, ValueError, OverflowError):
                    continue
                if 0.2 <= distance <= 20:
                    clean.append((distance, rssi))
            self.cal_points = clean
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def save_calibration(self) -> None:
        path = self._path()
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({
                "tx_power": round(self.tx_power, 2),
                "path_loss": round(self.path_loss, 2),
                "points": [[round(d, 2), r] for d, r in self.cal_points[-6:]],
            }, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass

    def calibrate(self, distance_m: float) -> int:
        target = self.target()
        if target is None or target.rssi is None:
            raise RadarError("select a BLE target with a live RSSI first")
        distance = max(0.2, min(20.0, float(distance_m)))
        self.cal_points.append((distance, target.rssi))
        self.cal_points = self.cal_points[-6:]
        points = self.cal_points
        if len(points) >= 2:
            import math as _math
            xs = [_math.log10(d) for d, _r in points]
            ys = [float(r) for _d, r in points]
            mx = sum(xs) / len(xs)
            my = sum(ys) / len(ys)
            denom = sum((x - mx) ** 2 for x in xs)
            if denom > 0.0001:
                slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / denom
                if -60 <= slope <= -5:
                    self.path_loss = max(1.5, min(4.0, -slope / 10.0))
                    self.tx_power = max(-100.0, min(-20.0, my - slope * mx))
        if len(points) == 1:
            self.tx_power = max(-100.0, min(
                -20.0, target.rssi + 10.0 * self.path_loss * math.log10(distance)))
        self.save_calibration()
        for row in self.targets.values():
            if row.rssi is not None:
                row.distance = estimate_distance(row.rssi, self.tx_power,
                                                 self.path_loss)
                row.uncertainty = uncertainty(row.distance)
                row.zone = zone_for(row.distance)
        return len(points)

    def start(self) -> None:
        if self.running:
            return
        self.status = "starting"
        self.error = ""
        stop = threading.Event()
        self._stop = stop
        self._started = time.monotonic()
        self.dashboard = RadarDashboard(self)
        try:
            self.dashboard.start()
        except OSError as exc:
            self.dashboard_error = str(exc)
            self.dashboard = None
        if not self.sim:
            self.csi.start()
        self._thread = threading.Thread(target=self._loop, args=(stop,),
                                        name="cinder-radar", daemon=True)
        self._thread.start()
        if not self.sim:
            self._ble_thread = threading.Thread(target=self._ble_loop,
                                                args=(stop,),
                                                name="cinder-radar-ble",
                                                daemon=True)
            self._ble_thread.start()
            self._room_thread = threading.Thread(target=self._room_loop,
                                                 args=(stop,),
                                                 name="cinder-radar-room",
                                                 daemon=True)
            self._room_thread.start()
        else:
            self.room = {"name": "Simulated Lab", "confidence": 92.0,
                         "common_aps": 4, "aps": [], "profiles": ["Simulated Lab"]}

    def stop(self) -> None:
        stop = self._stop
        stop.set()
        for name, timeout in (("_thread", 4.0), ("_ble_thread", 8.0),
                              ("_room_thread", 3.0)):
            thread = getattr(self, name)
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=timeout)
            if thread is None or not thread.is_alive():
                setattr(self, name, None)
        if self.dashboard is not None:
            self.dashboard.stop()
            self.dashboard = None
        self.csi.stop()
        self.status = "idle"
        self.presence = False
        self.motion = 0.0

    def target(self) -> Target | None:
        if not self.selected:
            return None
        return self.targets.get(self.selected)

    def select(self, address: str) -> None:
        address = str(address or "").upper()
        self.selected = address if address in self.targets else ""
        target = self.target()
        if target is not None and target.rssi is not None:
            target.distance = estimate_distance(target.rssi, self.tx_power,
                                                self.path_loss)
            target.uncertainty = uncertainty(target.distance)
            target.zone = zone_for(target.distance)

    def snapshot(self) -> dict:
        csi_state = self.csi.snapshot()
        if self.sim and not csi_state.get("fresh"):
            csi_state = {
                "running": False, "port": 5005, "error": "", "fresh": True,
                "vitals": {
                    "node": 1,
                    "presence": bool(self.presence),
                    "motion": bool(self.motion >= 8),
                    "breathing_bpm": 14.2,
                    "heart_bpm": 72.0,
                    "rssi": self.rssi,
                    "persons": 1,
                    "presence_score": min(1.0, self.motion / 100.0),
                },
                "motion": round(max(0.0, self.motion), 1),
                "vitals_packets": 32, "csi_packets": 640,
                "last_vitals": 0.2, "last_csi": None,
            }
        with self._lock:
            targets = sorted(self.targets.values(),
                             key=lambda row: (row.distance is None,
                                              row.distance or 99))
            target = self.target()
            rows = [{
                "address": row.address,
                "name": row.display,
                "rssi": row.rssi,
                "distance": round(row.distance, 2) if row.distance is not None else None,
                "uncertainty": round(row.uncertainty, 2) if row.uncertainty is not None else None,
                "stale": row.stale,
                "selected": row.address == self.selected,
                "trend": round(row.trend, 2),
                "trend_text": trend_text(row.trend),
                "zone": row.zone or zone_for(row.distance),
            } for row in targets]
            history = [{"t": stamp, "motion": motion, "rssi": rssi}
                       for stamp, motion, rssi in list(self.motion_history)[-60:]]
            selected = None
            if target is not None:
                selected = {
                    "address": target.address,
                    "name": target.display,
                    "rssi": target.rssi,
                    "distance": round(target.distance, 2) if target.distance else None,
                    "uncertainty": round(target.uncertainty, 2) if target.uncertainty else None,
                    "stale": target.stale,
                    "history": [round(value, 2) for value in target.history],
                    "trend": round(target.trend, 2),
                    "trend_text": trend_text(target.trend),
                    "zone": target.zone or zone_for(target.distance),
                }
        return {
            "running": self.running,
            "status": self.status,
            "error": self.error,
            "iface": self.iface,
            "rssi": self.rssi,
            "ap_distance": round(self.ap_distance, 2) if self.ap_distance else None,
            "motion": round(self.motion, 1),
            "motion_label": self.motion_label,
            "motion_source": self.motion_source,
            "presence": self.presence,
            "csi": csi_state,
            "zones": self.zones.classify(self.csi),
            "room": self.room,
            "quality": self.quality,
            "confidence": round(self.confidence, 1),
            "baseline": round(self.baseline, 2),
            "diff_baseline": round(self.diff_baseline, 2),
            "targets": rows,
            "selected": selected,
            "tx_power": round(self.tx_power, 1),
            "path_loss": round(self.path_loss, 2),
            "cal_points": len(self.cal_points),
            "history": history,
            "ble_error": self.ble_error,
            "dashboard": self.dashboard.url if self.dashboard else "",
            "dashboard_error": self.dashboard_error,
        }

    # ------------------------------------------------------------------
    def _loop(self, stop: threading.Event) -> None:
        self.status = "running"
        if self.sim:
            self._sim_loop(stop)
            return
        if not self.iface:
            self.error = "no managed Wi-Fi interface; connect to an AP"
            self.status = "error"
            return
        while not stop.is_set():
            self._sample()
            stop.wait(0.2)
        self.status = "idle"

    def _ble_loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self.last_ble = time.monotonic()
            self._scan()
            stop.wait(0.2)

    def _room_loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            rows = self.rooms.aps()
            snapshot = self.rooms.snapshot(rows)
            with self._lock:
                self.room = snapshot
            stop.wait(8.0)

    def _sample(self) -> None:
        rssi = _read_rssi(self.iface)
        now = time.monotonic()
        with self._lock:
            if rssi is None:
                self.rssi = None
                self.ap_distance = None
                self.motion = max(0.0, self.motion - 6.0)
                self.presence = False
                self.motion_history.append((now, self.motion, None))
                return
            self.rssi = rssi
            self.raw.append(rssi)
            filtered = float(statistics.median(self.raw))
            self.ap_distance = estimate_distance(filtered, DEFAULT_TX)
            self.samples.append(filtered)
            window = list(self.samples)
            diffs = [abs(window[i] - window[i - 1]) for i in range(1, len(window))]
            if len(window) < 12:
                self.baseline = statistics.pstdev(window) if len(window) > 1 else 0.0
                self.diff_baseline = statistics.fmean(diffs) if diffs else 0.0
                self.motion = 0.0
            else:
                recent = window[-16:]
                spread = statistics.pstdev(recent)
                movement = statistics.fmean(diffs[-8:]) if diffs else 0.0
                floor = max(0.55, self.baseline * 0.85)
                diff_floor = max(0.20, self.diff_baseline * 0.85)
                score = (spread - floor) * 18.0 + (movement - diff_floor) * 26.0
                score = max(0.0, min(100.0, score))
                self.motion = self.motion * 0.65 + score * 0.35
                if self.motion < 6.0:
                    self.baseline = self.baseline * 0.98 + spread * 0.02
                    self.diff_baseline = (self.diff_baseline * 0.98 +
                                          movement * 0.02)
            csi_snapshot = self.csi.snapshot()
            csi_presence = False
            if csi_snapshot.get("fresh"):
                csi_motion = float(csi_snapshot.get("motion") or 0)
                self.motion = max(self.motion, csi_motion)
                vitals = csi_snapshot.get("vitals") or {}
                csi_presence = bool(vitals.get("presence"))
                self.motion_source = "CSI+RSSI"
            else:
                self.motion_source = "RSSI"
            self.motion_label = ("STILL" if self.motion < 8 else
                                 "MOTION" if self.motion < 45 else "ACTIVE")
            if csi_presence or self.motion >= 24.0:
                self._presence_until = now + 2.0
            self.presence = now < self._presence_until
            self.quality = max(0, min(100, int((rssi + 90) * 2.2)))
            room_conf = float((self.room or {}).get("confidence") or 0)
            csi_bonus = 22.0 if csi_presence else 0.0
            self.confidence = max(0.0, min(100.0, self.quality * 0.35 +
                                            min(100.0, self.motion + 15) * 0.25 +
                                            csi_bonus + room_conf * 0.20))
            self.motion_history.append((now, self.motion, rssi))

    def _scan(self) -> None:
        try:
            rows = bluetooth.scan(2)
        except Exception as exc:
            self.ble_error = str(exc)
            return
        self.ble_error = ""
        now = time.time()
        with self._lock:
            seen = set()
            for row in rows:
                if row.rssi is None:
                    continue
                target = self.targets.get(row.address)
                if target is None:
                    target = Target(row.address, row.name, last_seen=now)
                    self.targets[row.address] = target
                previous = target.distance
                previous_seen = target.last_seen or now
                target.rssi = row.rssi
                target.name = target.name or row.name
                target.last_seen = now
                estimate = estimate_distance(row.rssi, self.tx_power,
                                             self.path_loss)
                if target.distance is None:
                    target.distance = estimate
                else:
                    target.distance = target.distance * 0.6 + estimate * 0.4
                target.uncertainty = uncertainty(target.distance)
                target.zone = zone_for(target.distance)
                if previous is not None:
                    target.trend = (target.distance - previous) / max(
                        0.1, now - previous_seen)
                target.history.append(target.distance)
                seen.add(row.address)
            if target := self.target():
                if target.address not in seen and target.stale:
                    target.distance = None
                    target.uncertainty = None

    def _sim_loop(self, stop: threading.Event) -> None:
        phase = 0.0
        while not stop.is_set():
            phase += 0.2
            now = time.monotonic()
            rssi = int(-52 - 4 * math.sin(phase / 2))
            motion = 50 + 45 * abs(math.sin(phase / 3))
            with self._lock:
                self.rssi = rssi
                self.ap_distance = estimate_distance(rssi, DEFAULT_TX)
                self.motion = motion
                self.presence = motion >= 24
                self.motion_label = ("STILL" if motion < 8 else
                                     "MOTION" if motion < 45 else "ACTIVE")
                self.motion_source = "CSI+RSSI"
                self.confidence = min(100.0, 55 + motion * 0.4)
                self.motion_history.append((now, motion, rssi))
                if "SIM:PHONE" not in self.targets:
                    self.targets["SIM:PHONE"] = Target(
                        "SIM:PHONE", "Simulated phone", rssi, 2.4,
                        uncertainty(2.4), time.time())
                target = self.targets["SIM:PHONE"]
                target.rssi = rssi
                previous = target.distance
                target.distance = 2.2 + 1.4 * math.sin(phase / 4)
                target.uncertainty = uncertainty(target.distance)
                target.zone = zone_for(target.distance)
                if previous is not None:
                    target.trend = target.distance - previous
                target.last_seen = time.time()
                target.history.append(target.distance)
                if not self.selected:
                    self.selected = target.address
            stop.wait(0.2)


class RadarDashboard:
    """A larger radar surface for a laptop or phone on the same network."""

    def __init__(self, radar: PeopleRadar, host: str = "0.0.0.0",
                 port: int = 8096):
        self.radar = radar
        self.host = host
        self.port = port
        self.token = secrets.token_urlsafe(8)
        self.server: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.url = ""

    def start(self) -> None:
        token = self.token
        radar = self.radar

        class Handler(BaseHTTPRequestHandler):
            server_version = "CinderRadar/1.0"

            def log_message(self, *_args):
                pass

            def _send(self, code: int, body: bytes, kind: str) -> None:
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _authorized(self) -> bool:
                query = urllib.parse.parse_qs(
                    urllib.parse.urlsplit(self.path).query)
                return secrets.compare_digest(
                    str((query.get("token") or [""])[0]).encode("utf-8"),
                    str(token).encode("utf-8"))

            def do_GET(self):  # noqa: N802
                if not self._authorized():
                    self._send(403, b"token required\n", "text/plain")
                    return
                path = urllib.parse.urlsplit(self.path).path
                if path == "/state.json":
                    self._send(200, json.dumps(radar.snapshot()).encode(),
                               "application/json")
                    return
                self._send(200, _radar_html(token).encode(),
                           "text/html; charset=utf-8")

        for port in range(self.port, self.port + 10):
            try:
                self.server = ThreadingHTTPServer((self.host, port), Handler)
                self.port = port
                break
            except OSError:
                continue
        if self.server is None:
            raise OSError("no free radar dashboard port")
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       name="cinder-radar-web", daemon=True)
        self.thread.start()
        display = self.host if self.host not in ("0.0.0.0", "::") else _lan_ip()
        self.url = f"http://{display}:{self.port}/?token={self.token}"

    def stop(self) -> None:
        server, self.server = self.server, None
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except OSError:
                pass


def _lan_ip() -> str:
    try:
        import socket
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _radar_html(token: str) -> str:
    token_js = json.dumps(token)
    page = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Cinder People Radar</title>
<style>
:root{color-scheme:dark;--bg:#070a0d;--panel:#0f161b;--line:#22303a;
--text:#e7eef4;--dim:#8fa0ad;--accent:#38c9b2;--red:#ff4d5f;--amber:#d9a84a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);
font:14px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace}
header{display:flex;align-items:center;gap:16px;padding:12px 20px;
border-bottom:1px solid var(--line);background:#0b1116}
h1{font:900 18px/1 system-ui;letter-spacing:.14em;margin:0;color:var(--accent)}
.meta{color:var(--dim)}.live{color:var(--accent);font-weight:700}
main{display:grid;grid-template-columns:minmax(0,1fr) 290px;gap:0;
height:calc(100vh - 54px)}
#stage{display:flex;align-items:center;justify-content:center;overflow:hidden}
#radar{width:min(100%,720px);height:auto;aspect-ratio:1}
aside{border-left:1px solid var(--line);padding:20px;overflow:auto}
.metric{font:900 44px/1 system-ui;color:var(--red);margin:4px 0 12px}
.label{font:800 10px system-ui;letter-spacing:.16em;color:var(--dim);
margin-top:18px}.sub{color:var(--dim)}
.bar{height:8px;background:#1a252d;margin:7px 0 4px;border-radius:4px;overflow:hidden}
.bar i{display:block;height:100%;background:var(--amber)}
</style></head><body>
<header><h1>CINDER PEOPLE RADAR</h1><span class="live" id="status">starting</span>
<span class="meta" id="ap"></span><span class="meta" id="iface"></span></header>
<main><div id="stage"><canvas id="radar" width="720" height="720"></canvas></div>
<aside><div class="label">MOTION</div><div class="metric" id="motion">0%</div>
<div class="bar"><i id="motionbar" style="width:0%"></i></div>
<div class="sub" id="presence">STILL</div>
<div class="label">ROOM</div><div class="sub" id="room">unlabeled</div>
<div class="label">CSI ZONE</div><div class="sub" id="zone">no zone trained</div>
<div class="label">RANGE TARGET</div>
<div class="metric" id="distance">--</div>
<div class="sub" id="target">no BLE target · press t on device</div>
<div class="label">C6 VITALS</div><div class="sub" id="vitals">no packets</div>
<div class="label">DETAIL</div><div class="sub" id="detail">waiting</div>
<div class="label">MOTION HISTORY</div><canvas id="spark" width="250" height="70"></canvas>
<div class="label">NOTE</div><div class="sub">Range-only target: one antenna
cannot provide bearing. Wi-Fi motion is a motion field, not a position map.</div>
</aside></main>
<script>
const token=__TOKEN__;
const radar=document.getElementById('radar'), ctx=radar.getContext('2d');
const spark=document.getElementById('spark'), sctx=spark.getContext('2d');
let state={motion:0,presence:false,selected:null,history:[],targets:[]};
function esc(s){return String(s);}
async function tick(){
 try{
  const r=await fetch('/state.json?token='+encodeURIComponent(token));
  state=await r.json();
  document.getElementById('status').textContent=state.running?'LIVE':'STOPPED';
  document.getElementById('ap').textContent='AP '+(state.rssi??'--')+' dBm';
  document.getElementById('iface').textContent=state.iface||'';
  document.getElementById('motion').textContent=state.motion.toFixed(1)+'%';
  document.getElementById('motionbar').style.width=Math.min(100,state.motion)+'%';
  document.getElementById('presence').textContent=(state.motion_label||'STILL')+' · quality '+state.quality+'% · '+(state.motion_source||'RSSI');
  const room=state.room||{};
  document.getElementById('room').textContent=room.name?(room.name+' · '+room.confidence+'%'):'unlabeled';
  const z=state.zones||{};
  document.getElementById('zone').textContent=z.zone?(z.name+' · '+z.confidence+'%'):(z.trained?'not matched':'no zone trained');
  const v=(state.csi&&state.csi.vitals)||{};
  document.getElementById('vitals').textContent=(state.csi&&state.csi.fresh)?
    ('BR '+(v.breathing_bpm??'--')+' · HR '+(v.heart_bpm??'--')+' · '+(v.presence?'present':'clear')):
    'no packets · UDP '+(state.csi?state.csi.port:'5005');
  const t=state.selected;
  document.getElementById('distance').textContent=t&&t.distance!=null?t.distance.toFixed(1)+'m':'--';
  document.getElementById('target').textContent=t?t.name+' · '+(t.rssi??'--')+' dBm · ±'+((t.uncertainty??0).toFixed(1))+'m · '+(t.zone||'')+' · '+(t.trend_text||''):'no BLE target · press t on device';
  document.getElementById('detail').textContent='AP range '+(state.ap_distance??'--')+'m · tx '+state.tx_power+' dBm';
 }catch(e){}
}
function draw(){
 const w=radar.width,h=radar.height,cx=w/2,cy=h/2,R=Math.min(w,h)*0.43;
 ctx.clearRect(0,0,w,h); ctx.fillStyle='#070a0d'; ctx.fillRect(0,0,w,h);
 ctx.strokeStyle='#22303a'; ctx.fillStyle='#8fa0ad'; ctx.font='13px monospace';
 for(let i=1;i<=6;i++){const rr=R*i/6; ctx.beginPath();ctx.arc(cx,cy,rr,0,Math.PI*2);ctx.stroke();
   if(i%2===1){ctx.fillText(i+'m',cx+4,cy-rr+4);}}
 ctx.beginPath();ctx.moveTo(cx,cy-R);ctx.lineTo(cx,cy+R);ctx.moveTo(cx-R,cy);ctx.lineTo(cx+R,cy);ctx.stroke();
 const a=performance.now()/700;
 for(let k=0;k<3;k++){ctx.strokeStyle=['#38c9b2','#1f6e64','#22303a'][k];ctx.beginPath();
  ctx.moveTo(cx,cy);ctx.lineTo(cx+Math.cos(a-k*.09)*R,cy+Math.sin(a-k*.09)*R);ctx.stroke();}
 const m=state.motion||0;
 if(m>8){const col=m>65?'#ff4d5f':'#d9a84a';const rr=R*(.2+m/100*.7);
  ctx.strokeStyle=col;ctx.globalAlpha=.35;ctx.beginPath();ctx.arc(cx,cy,rr,0,Math.PI*2);ctx.stroke();
  ctx.globalAlpha=.18;ctx.beginPath();ctx.arc(cx,cy,rr*.72,0,Math.PI*2);ctx.stroke();ctx.globalAlpha=1;}
 const z=state.zones||{};
 if(z.zone){const zx=cx+(z.x/6)*R,zy=cy-(z.y/6)*R;
  ctx.strokeStyle='#38c9b2';ctx.beginPath();ctx.arc(zx,zy,9,0,Math.PI*2);ctx.stroke();
  ctx.fillStyle='#38c9b2';ctx.beginPath();ctx.arc(zx,zy,4,0,Math.PI*2);ctx.fill();
  ctx.fillStyle='#38c9b2';ctx.font='bold 12px monospace';ctx.fillText('ZONE '+z.confidence+'%',zx+12,zy-5);}
 const t=state.selected;
 if(t&&t.distance!=null){const d=Math.min(t.distance,6);const rr=R*d/6;const ty=cy-rr;
  (t.history||[]).slice(-10,-1).forEach(old=>{const orr=R*Math.min(old,6)/6;
    ctx.fillStyle='#1f6e64';ctx.beginPath();ctx.arc(cx,cy-orr,3,0,Math.PI*2);ctx.fill();});
  ctx.strokeStyle='#ff4d5f';ctx.beginPath();ctx.moveTo(cx,cy);ctx.lineTo(cx,ty);ctx.stroke();
  ctx.fillStyle='#ff4d5f';ctx.beginPath();ctx.arc(cx,ty,6,0,Math.PI*2);ctx.fill();
  ctx.strokeStyle='#ff4d5f';ctx.beginPath();ctx.arc(cx,ty,13,0,Math.PI*2);ctx.stroke();
  ctx.fillStyle='#ff4d5f';ctx.font='bold 14px monospace';ctx.fillText(d.toFixed(1)+'m',cx+16,ty-6);}
 ctx.fillStyle='#8fa0ad';ctx.font='12px monospace';ctx.fillText('RANGE ONLY',cx-38,cy+R+24);
 requestAnimationFrame(draw);
}
draw(); setInterval(tick,400); tick();
</script></body></html>"""
    return page.replace("__TOKEN__", token_js)


_SESSION: PeopleRadar | None = None


def session(app=None) -> PeopleRadar:
    global _SESSION
    if _SESSION is None:
        paths = getattr(app, "paths", None) if app is not None else None
        sim = bool(getattr(app, "sim", False)) if app is not None else False
        _SESSION = PeopleRadar(paths, sim=sim)
    return _SESSION


def reset_session() -> None:
    global _SESSION
    if _SESSION is not None and _SESSION.running:
        _SESSION.stop()
    _SESSION = None


def capability() -> tuple[str, str]:
    if not wifi.interfaces():
        return "degraded", "no Wi-Fi interface; motion sensing needs a connected AP"
    if not wifi.current_connection():
        return "degraded", "not connected to Wi-Fi; connect first"
    if tool("bluetoothctl") is None:
        return "degraded", "Bluetooth tooling missing; range target unavailable"
    return "ready", "Wi-Fi motion + BLE range tracking"


def short_status() -> str:
    current = _SESSION
    if current is None or not current.running:
        return "radar"
    target = current.target()
    if target is not None and target.distance is not None:
        return f"{target.distance:.1f}m"
    return f"motion {current.motion:.0f}%"
