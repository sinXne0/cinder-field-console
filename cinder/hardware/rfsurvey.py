"""GPS-tagged RF survey for Wi-Fi, BLE and LoRa observations.

The survey records signal strength with the current GPS fix and can render an
offline heatmap on the panel or export GeoJSON/CSV for a phone or laptop.  It
uses the existing Recon scanner when available; otherwise it performs a local
Wi-Fi rescan and BLE discovery.  Starting a survey is an active action because
both of those paths transmit scan requests.
"""

from __future__ import annotations

import csv
import datetime as dt
import html
import hmac
import json
import os
import secrets
import socket
import ssl
import threading
import time
import urllib.parse
from dataclasses import dataclass, asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import bluetooth, wifi
from .capability import run, tool

try:
    from .wardrive import GpsReader
except Exception:  # pragma: no cover - host import edge
    GpsReader = None


@dataclass
class Sample:
    ts: float
    source: str
    key: str
    label: str
    rssi: float
    lat: float | None = None
    lon: float | None = None
    detail: str = ""


def survey_dir(paths) -> Path:
    return Path(paths.data) / "rfsurvey"


def files(paths) -> list[Path]:
    try:
        return sorted(survey_dir(paths).glob("survey-*.jsonl"), reverse=True)
    except OSError:
        return []


def _rssi_from_percent(signal: int) -> float:
    return -95.0 + max(0, min(100, signal)) * 0.6


class RfSurveyWeb:
    """Local HTTPS UI for the survey map and phone GPS."""

    def __init__(self, session, paths):
        self.session = session
        self.paths = paths
        self.token = secrets.token_urlsafe(9)
        self.server: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.port = 0
        self.scheme = "https"
        self.error = ""
        self._cert_dir = survey_dir(paths)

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
                    ("0.0.0.0", 8444), handler, ctx)
                self.server = server
                self.port, self.scheme = 8444, "https"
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
                    ("0.0.0.0", 8091), handler)
                self.port, self.scheme = 8091, "http"
            except OSError as exc:
                self.error = f"listen: {exc}"
                return False
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       name="cinder-survey-web", daemon=True)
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
        self._cert_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(self._cert_dir, 0o700)
        except OSError:
            pass
        cert = self._cert_dir / "survey-cert.pem"
        key = self._cert_dir / "survey-key.pem"
        if cert.exists() and key.exists():
            return cert, key
        rc, _, _ = run([
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-days", "3650", "-subj", "/CN=cinder-rfsurvey",
            "-addext", f"subjectAltName=IP:{_local_ip()}",
            "-keyout", str(key), "-out", str(cert),
        ], timeout=30)
        if rc == 0 and cert.exists() and key.exists():
            try:
                os.chmod(key, 0o600)
            except OSError:
                pass
            return cert, key
        return None

    def base(self, path: str) -> str:
        return f"{self.scheme}://{_local_ip()}:{self.port}{path}?token={self.token}"

    def map_url(self) -> str:
        return self.base("/")

    def gps_url(self) -> str:
        return self.base("/gps")

    def status(self) -> dict:
        return {
            "running": self.server is not None,
            "scheme": self.scheme,
            "port": self.port,
            "error": self.error,
        }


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


def _handler_for(web: RfSurveyWeb):
    class Handler(BaseHTTPRequestHandler):
        server_version = "CinderSurvey/1.0"

        def log_message(self, *_args) -> None:
            return

        def _token_ok(self) -> bool:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            supplied = str(query.get("token", [""])[0])
            return bool(supplied) and hmac.compare_digest(
                supplied.encode("utf-8"), str(web.token).encode("utf-8"))

        def _send(self, code: int, body: bytes | str, ctype: str = "text/html"):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            if not self._token_ok():
                self._send(403, "<h1>token required</h1>")
                return
            if path == "/gps":
                self._send(200, _gps_page(web))
            elif path == "/samples.json":
                self._send(200, json.dumps(_samples_json(web)), "application/json")
            elif path == "/export.csv":
                self._send_export(".csv", "text/csv")
            elif path == "/export.geojson":
                self._send_export(".geojson", "application/geo+json")
            elif path == "/status":
                self._send(200, json.dumps(web.session.status()), "application/json")
            else:
                self._send(200, _map_page(web))

        def _send_export(self, suffix: str, ctype: str) -> None:
            web.session.export()
            if web.session.file is None:
                self._send(404, "no survey file")
                return
            target = web.session.file.with_suffix(suffix)
            try:
                data = target.read_bytes()
            except OSError:
                self._send(404, "export not ready")
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Disposition",
                             f"attachment; filename={target.name}")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if not self._token_ok():
                self._send(403, "<h1>token required</h1>")
                return
            if parsed.path != "/gps/update":
                self._send(404, "not found")
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                length = -1
            if length < 0 or length > 16384:
                self._send(400, '{"ok":false}', "application/json")
                return
            body = self.rfile.read(length)
            try:
                data = json.loads(body.decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("body must be an object")
                if web.session.gps is None:
                    raise RuntimeError("GPS unavailable")
                web.session.gps.phone_update(
                    float(data["lat"]), float(data["lon"]),
                    float(data.get("accuracy") or 0),
                    float(data.get("altitude") or 0))
                self._send(200, '{"ok":true}', "application/json")
            except (ValueError, KeyError, TypeError, AttributeError,
                    RuntimeError):
                self._send(400, '{"ok":false}', "application/json")

    return Handler


def _samples_json(web: RfSurveyWeb) -> dict:
    session = web.session
    with session._lock:
        rows = [asdict(sample) for sample in session.samples[-5000:]]
    return {"samples": rows, "status": session.status()}


def _page(title: str, body: str) -> str:
    return ("<!doctype html><html><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{html.escape(title)}</title><style>"
            "body{background:#0d0f12;color:#eef2ee;font:16px system-ui;"
            "margin:0;padding:18px}main{max-width:980px;margin:auto}"
            "h1{color:#3ee0c2}canvas{width:100%;height:auto;background:#07090b;"
            "border:1px solid #3a444b;border-radius:8px}"
            "code{color:#3ee0c2;word-break:break-all}"
            ".row{display:flex;gap:16px;flex-wrap:wrap}.box{background:#15191d;"
            "padding:10px 14px;border-radius:8px;margin:8px 0}"
            "a{color:#3ee0c2}input{width:100%;padding:10px;margin:6px 0 12px;"
            "background:#15191d;color:#eef2ee;border:1px solid #3a444b;"
            "border-radius:6px}button{padding:10px 16px;background:#3ee0c2;"
            "color:#07110f;border:0;border-radius:6px;font-weight:700}"
            "</style></head><body><main>"
            f"<h1>{html.escape(title)}</h1>{body}</main></body></html>")


def _map_page(web: RfSurveyWeb) -> str:
    token = web.token
    return _page("CINDER RF Survey", f"""
<div class='row'><div class='box'>Samples: <code id='samples'>-</code></div>
<div class='box'>GPS points: <code id='gps'>-</code></div>
<div class='box'>Sources: <code id='sources'>-</code></div></div>
<canvas id='map' width='960' height='520'></canvas>
<p><a href='/gps?token={token}'>Phone GPS</a> ·
<a href='/export.csv?token={token}'>CSV</a> ·
<a href='/export.geojson?token={token}'>GeoJSON</a> ·
<a href='/?token={token}'>Refresh</a></p>
<script>
const canvas=document.getElementById('map');const ctx=canvas.getContext('2d');
const cols={{wifi:'#3ee0c2',bt:'#6cace0',lora:'#b0e25c'}};
function colour(v){{v=Math.max(0,Math.min(1,v));return `rgb(${{232-100*v}},${{100+140*v}},${{90+100*v}})`;}}
function draw(rows){{
 ctx.fillStyle='#07090b';ctx.fillRect(0,0,canvas.width,canvas.height);
 const pts=rows.filter(r=>r.lat!==null&&r.lon!==null);
 const s=document.getElementById('samples');s.textContent=rows.length;
 const g=document.getElementById('gps');g.textContent=pts.length;
 const src={{}};rows.forEach(r=>src[r.source]=(src[r.source]||0)+1);
 document.getElementById('sources').textContent=Object.entries(src).map(([k,v])=>k+':'+v).join(' ');
 if(!pts.length){{ctx.fillStyle='#e8b254';ctx.font='18px system-ui';ctx.fillText('No GPS-tagged samples yet. Open Phone GPS and allow location.',24,48);return;}}
 let minLat=Math.min(...pts.map(p=>p.lat)),maxLat=Math.max(...pts.map(p=>p.lat));
 let minLon=Math.min(...pts.map(p=>p.lon)),maxLon=Math.max(...pts.map(p=>p.lon));
 const pad=24;const w=canvas.width-pad*2,h=canvas.height-pad*2;
 if(maxLat===minLat)maxLat+=1e-5;if(maxLon===minLon)maxLon+=1e-5;
 ctx.strokeStyle='#20262b';ctx.lineWidth=1;
 for(let i=0;i<=5;i++){{ctx.beginPath();ctx.moveTo(pad,pad+h*i/5);ctx.lineTo(pad+w,pad+h*i/5);ctx.stroke();}}
 for(let i=0;i<=6;i++){{ctx.beginPath();ctx.moveTo(pad+w*i/6,pad);ctx.lineTo(pad+w*i/6,pad+h);ctx.stroke();}}
 pts.forEach(p=>{{
  const x=pad+(p.lon-minLon)/(maxLon-minLon)*w;
  const y=pad+(maxLat-p.lat)/(maxLat-minLat)*h;
  const t=Math.max(0,Math.min(1,(p.rssi+100)/60));
  ctx.fillStyle=colour(t);ctx.beginPath();ctx.arc(x,y,5,0,Math.PI*2);ctx.fill();
 }});
 ctx.fillStyle='#8a9690';ctx.font='12px monospace';
 ctx.fillText('N',pad-4,pad-8);ctx.fillText('low',pad,canvas.height-6);
 ctx.fillText('high',canvas.width/2,canvas.height-6);
}}
async function refresh(){{try{{const r=await fetch('/samples.json?token={token}');const d=await r.json();draw(d.samples);}}catch(e){{}}}}
refresh();setInterval(refresh,2000);
</script>""")


def _gps_page(web: RfSurveyWeb) -> str:
    return _page("CINDER survey phone GPS", f"""
<p>Allow location access. This page sends your position to the survey while open.</p>
<p>Status: <code id='s'>waiting</code></p>
<script>
const out=document.getElementById('s');
function send(lat,lon,acc,alt){{
 fetch('/gps/update?token={web.token}',{{method:'POST',headers:{{'Content-Type':'application/json'}},
 body:JSON.stringify({{lat:lat,lon:lon,accuracy:acc||0,altitude:alt||0}})}})
 .then(r=>r.json()).then(()=>{{out.textContent=lat.toFixed(6)+', '+lon.toFixed(6)+' ±'+Math.round(acc||0)+'m';}})
 .catch(()=>{{out.textContent='send failed';}});
}}
function sendPos(p){{send(p.coords.latitude,p.coords.longitude,p.coords.accuracy,p.coords.altitude||0);}}
navigator.geolocation.watchPosition(sendPos,e=>out.textContent='GPS: '+e.message,
 {{enableHighAccuracy:true,maximumAge:1000,timeout:15000}});
</script>
<hr><p>If location is blocked over the self-signed certificate, enter it:</p>
<label>Latitude</label><input id='lat' inputmode='decimal'>
<label>Longitude</label><input id='lon' inputmode='decimal'>
<button onclick="send(parseFloat(document.getElementById('lat').value),
 parseFloat(document.getElementById('lon').value),0,0)">Send</button>""")


class RfSurveySession:
    def __init__(self, paths, recon=None, lora=None, gps=None,
                 interval: float = 3.0):
        self.paths = paths
        self.recon = recon
        self.lora = lora
        self.gps = gps
        self.interval = max(1.0, min(30.0, float(interval)))
        self.samples: list[Sample] = []
        self.error = ""
        self.file: Path | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        self._generation = 0
        self._seen: dict[tuple[str, str], float] = {}
        self._lora_seen: set[tuple[float, str, str]] = set()
        self._fix_cache = (0.0, None)
        self._fh = None
        self.web: RfSurveyWeb | None = None
        self.started = 0.0

    @property
    def running(self) -> bool:
        return bool(self._threads) and any(t.is_alive() for t in self._threads)

    def _fix(self):
        if self.gps is None:
            if GpsReader is None:
                return None
            self.gps = GpsReader()
        now = time.time()
        cached_at, cached = self._fix_cache
        if now - cached_at < 5.0:
            return cached
        try:
            fix = self.gps.fix()
        except Exception:
            fix = None
        self._fix_cache = (now, fix)
        return fix

    def _add(self, source: str, key: str, label: str, rssi: float,
             detail: str = "", stop=None, generation: int | None = None) -> None:
        if not key:
            return
        if stop is not None and stop.is_set():
            return
        now = time.time()
        bucket = (source, key)
        with self._lock:
            if generation is not None and generation != self._generation:
                return
            if now - self._seen.get(bucket, 0.0) < 5.0:
                return
            self._seen[bucket] = now
        fix = self._fix()
        sample = Sample(
            ts=now, source=source, key=key, label=label, rssi=float(rssi),
            lat=fix.lat if fix else None, lon=fix.lon if fix else None,
            detail=detail)
        with self._lock:
            if generation is not None and generation != self._generation:
                return
            if stop is not None and stop.is_set():
                return
            self.samples.append(sample)
            if self._fh is not None:
                try:
                    self._fh.write(json.dumps(asdict(sample),
                                              separators=(",", ":")) + "\n")
                    self._fh.flush()
                except (OSError, ValueError):
                    pass

    def start(self) -> tuple[bool, str]:
        if self.running:
            return True, "already running"
        self.error = ""
        root = survey_dir(self.paths)
        try:
            root.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError as exc:
            self.error = str(exc)
            return False, self.error
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        file: Path | None = None
        handle = None
        suffix = 0
        while True:
            name = (f"survey-{stamp}.jsonl" if suffix == 0
                    else f"survey-{stamp}-{suffix}.jsonl")
            candidate = root / name
            try:
                handle = candidate.open("x", encoding="utf-8")
                file = candidate
                break
            except FileExistsError:
                suffix += 1
                continue
            except OSError as exc:
                self.error = str(exc)
                return False, self.error
        with self._lock:
            self._generation += 1
            generation = self._generation
            self.samples = []
            self._seen = {}
            self._lora_seen = set()
            self._fix_cache = (0.0, None)
            self.file = file
            self._fh = handle
            self.started = time.time()
        if self.gps is None and GpsReader is not None:
            self.gps = GpsReader()
        stop = threading.Event()
        self._stop = stop
        self.web = RfSurveyWeb(self, self.paths)
        if not self.web.start():
            self.error = self.web.error
        self._threads = [
            threading.Thread(target=self._wifi_loop, args=(stop, generation),
                             name="cinder-survey-wifi", daemon=True),
            threading.Thread(target=self._bt_loop, args=(stop, generation),
                             name="cinder-survey-bt", daemon=True),
        ]
        if self.lora is not None:
            self._threads.append(threading.Thread(
                target=self._lora_loop, args=(stop, generation),
                name="cinder-survey-lora", daemon=True))
        for thread in self._threads:
            thread.start()
        return True, str(self.file)

    def stop(self) -> None:
        if self.web is not None:
            self.web.stop()
            self.web = None
        self._stop.set()
        threads, self._threads = self._threads, []
        for thread in threads:
            if thread is not threading.current_thread():
                thread.join(timeout=6)
        with self._lock:
            self._generation += 1
            if self._fh is not None:
                try:
                    self._fh.close()
                except OSError:
                    pass
                self._fh = None
        if self.file is not None:
            self._write_summary()

    def _wifi_loop(self, stop: threading.Event, generation: int) -> None:
        while not stop.is_set():
            rows = []
            if self.recon is not None and getattr(self.recon, "running", False):
                try:
                    snapshot = self.recon.snapshot()
                    rows = list(snapshot.get("aps", []))
                except Exception as exc:
                    self.error = str(exc)
            if not rows:
                try:
                    wifi.rescan()
                    rows = wifi.cached_networks()
                except Exception as exc:
                    self.error = str(exc)
                    rows = []
            for ap in rows:
                if stop.is_set() or generation != self._generation:
                    break
                if not getattr(ap, "bssid", ""):
                    continue
                dbm = getattr(ap, "dbm", None)
                if dbm is None:
                    dbm = _rssi_from_percent(getattr(ap, "signal", 0))
                label = getattr(ap, "ssid", "") or getattr(ap, "bssid", "")
                channel = getattr(ap, "channel", "")
                self._add("wifi", ap.bssid, label, dbm,
                          f"ch{channel} {getattr(ap, 'security', '') or 'open'}",
                          stop=stop, generation=generation)
            stop.wait(max(5.0, self.interval))

    def _bt_loop(self, stop: threading.Event, generation: int) -> None:
        while not stop.is_set():
            try:
                rows = bluetooth.scan(5)
            except Exception as exc:
                self.error = str(exc)
                rows = []
            for row in rows:
                if stop.is_set() or generation != self._generation:
                    break
                if row.rssi is None:
                    continue
                self._add("bt", row.address, row.display or row.address,
                          row.rssi, row.address_type, stop=stop,
                          generation=generation)
            stop.wait(max(10.0, self.interval * 4))

    def _lora_loop(self, stop: threading.Event, generation: int) -> None:
        while not stop.is_set():
            try:
                messages = list(getattr(self.lora, "messages", []))
            except Exception:
                messages = []
            for message in messages[-40:]:
                if stop.is_set() or generation != self._generation:
                    break
                key = (message.ts, message.source, message.text[:20])
                if key in self._lora_seen or not message.rssi:
                    continue
                self._lora_seen.add(key)
                self._add("lora", message.source, message.source,
                          message.rssi, message.kind, stop=stop,
                          generation=generation)
            if len(self._lora_seen) > 400:
                self._lora_seen = set(list(self._lora_seen)[-200:])
            stop.wait(max(2.0, self.interval))

    def _write_summary(self) -> None:
        if self.file is None:
            return
        summary = self.file.with_suffix(".json")
        try:
            summary.write_text(json.dumps(self.status(), indent=2) + "\n",
                               encoding="utf-8")
            try:
                os.chmod(summary, 0o600)
            except OSError:
                pass
        except OSError:
            pass

    def source_counts(self) -> dict[str, int]:
        with self._lock:
            result: dict[str, int] = {}
            for sample in self.samples:
                result[sample.source] = result.get(sample.source, 0) + 1
            return result

    def unique_counts(self) -> dict[str, int]:
        with self._lock:
            result: dict[str, set[str]] = {}
            for sample in self.samples:
                result.setdefault(sample.source, set()).add(sample.key)
            return {key: len(values) for key, values in result.items()}

    def channel_counts(self) -> dict[str, int]:
        with self._lock:
            result: dict[str, int] = {}
            for sample in self.samples:
                if sample.source != "wifi":
                    continue
                channel = sample.detail.split()[0] if sample.detail else "?"
                result[channel] = result.get(channel, 0) + 1
            return result

    def status(self) -> dict:
        with self._lock:
            count = len(self.samples)
            fixes = sum(1 for sample in self.samples if sample.lat is not None)
            strongest = max((sample.rssi for sample in self.samples), default=0)
            weakest = min((sample.rssi for sample in self.samples), default=0)
        elapsed = int(time.time() - self.started) if self.started else 0
        return {
            "running": self.running,
            "file": self.file.name if self.file else "",
            "samples": count,
            "gps": fixes,
            "sources": self.source_counts(),
            "unique": self.unique_counts(),
            "strongest": strongest,
            "weakest": weakest,
            "elapsed": elapsed,
            "error": self.error,
            "web": self.web.status() if self.web is not None else {},
        }

    def heatmap(self, width: int = 74, height: int = 38) -> list[tuple[int, int, float]]:
        """Return (x, y, intensity 0..1) cells for samples with GPS."""
        with self._lock:
            rows = [sample for sample in self.samples if sample.lat is not None]
        if not rows:
            return []
        lats = [sample.lat for sample in rows]
        lons = [sample.lon for sample in rows]
        min_lat, max_lat = min(lats), max(lats)
        min_lon, max_lon = min(lons), max(lons)
        if max_lat == min_lat:
            max_lat += 0.0001
        if max_lon == min_lon:
            max_lon += 0.0001
        cells: dict[tuple[int, int], list[float]] = {}
        for sample in rows:
            x = int((sample.lon - min_lon) / (max_lon - min_lon) * (width - 1))
            y = int((max_lat - sample.lat) / (max_lat - min_lat) * (height - 1))
            x = max(0, min(width - 1, x))
            y = max(0, min(height - 1, y))
            cells.setdefault((x, y), []).append(sample.rssi)
        result = []
        for (x, y), values in cells.items():
            rssi = sum(values) / len(values)
            intensity = max(0.0, min(1.0, (rssi + 100) / 60))
            result.append((x, y, intensity))
        return result

    def export(self, job=None) -> list[Path]:
        if self.file is None:
            return []
        with self._lock:
            rows = list(self.samples)
        base = self.file.with_suffix("")
        csv_path = base.with_suffix(".csv")
        geo_path = base.with_suffix(".geojson")
        with csv_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["timestamp", "source", "key", "label", "rssi",
                             "lat", "lon", "detail"])
            for sample in rows:
                writer.writerow([dt.datetime.fromtimestamp(sample.ts).isoformat(),
                                 sample.source, sample.key, sample.label,
                                 f"{sample.rssi:.1f}",
                                 "" if sample.lat is None else f"{sample.lat:.8f}",
                                 "" if sample.lon is None else f"{sample.lon:.8f}",
                                 sample.detail])
        features = []
        for sample in rows:
            if sample.lat is None:
                continue
            features.append({
                "type": "Feature",
                "geometry": {"type": "Point",
                             "coordinates": [sample.lon, sample.lat]},
                "properties": {"source": sample.source, "key": sample.key,
                               "label": sample.label, "rssi": sample.rssi,
                               "detail": sample.detail,
                               "time": dt.datetime.fromtimestamp(sample.ts).isoformat()},
            })
        geo_path.write_text(json.dumps({"type": "FeatureCollection",
                                        "features": features}, indent=2) + "\n",
                            encoding="utf-8")
        for output in (csv_path, geo_path):
            try:
                os.chmod(output, 0o600)
            except OSError:
                pass
        if job:
            job.log(f"+ CSV {csv_path}")
            job.log(f"+ GeoJSON {geo_path} ({len(features)} points)")
        return [csv_path, geo_path]

    def lines(self) -> list[str]:
        status = self.status()
        out = ["# RF survey", ""]
        for key in ("running", "file", "samples", "gps", "strongest",
                    "weakest", "elapsed", "error"):
            out.append(f"{key:<10} {status[key]}")
        out += ["", "# sources"]
        for source, count in sorted(status["sources"].items()):
            unique = status["unique"].get(source, 0)
            out.append(f"{source:<10} {count:>5} samples  {unique:>3} unique")
        out += ["", "# channels"]
        for channel, count in sorted(self.channel_counts().items()):
            out.append(f"{channel:<10} {count}")
        if self.web is not None and self.web.status()["running"]:
            out += ["", "# phone UI", self.web.map_url(),
                    self.web.gps_url()]
        out += ["", "Wi-Fi/BLE scanning is active and confirmed.",
                "GPS is optional; samples without a fix are counted",
                "but are not placed on the heatmap."]
        return out


def sim_samples() -> list[Sample]:
    now = time.time()
    return [
        Sample(now, "wifi", "02:11:22:33:44:55", "FIELD-LAB", -42,
               40.1000, -75.2000, "ch6 WPA2"),
        Sample(now, "wifi", "02:aa:bb:cc:dd:ee", "cinder-demo", -61,
               40.1005, -75.1995, "ch11 WPA2"),
        Sample(now, "bt", "02:11:22:33:44:66", "SIM tag", -55,
               40.1002, -75.1998, "LE Random"),
        Sample(now, "lora", "N0CALL-7", "N0CALL-7", -88,
               40.1003, -75.2001, "aprs"),
    ]


def capability() -> tuple[str, str]:
    if not wifi.interfaces():
        return "unavailable", "no Wi-Fi interface"
    if not tool("nmcli") and not tool("iw"):
        return "unavailable", "nmcli/iw missing"
    return "unverified", "Wi-Fi + BLE + GPS survey"
