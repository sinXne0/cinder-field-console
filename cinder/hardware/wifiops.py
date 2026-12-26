"""Local Wi-Fi Ops dashboard.

A token-gated HTTP dashboard for Recon state and loot downloads.  It is meant
for a phone or laptop on the same authorized test network; nothing is exposed
without the per-run token printed in the Cinder job output.
"""

from __future__ import annotations

import html
import json
import secrets
import shutil
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from .capability import run as run_cmd


def loot_root(paths) -> Path:
    return Path(paths.data) / "loot"


def _is_relative(path: Path, root: Path) -> bool:
    try:
        return path.is_relative_to(root)
    except AttributeError:  # Python < 3.9
        return str(path).startswith(str(root))


def loot_files(paths) -> list[dict]:
    root = loot_root(paths)
    rows = []
    if not root.is_dir():
        return rows
    try:
        candidates = list(root.rglob("*"))
    except OSError:
        return rows
    files: list[Path] = []
    for path in candidates:
        try:
            if path.is_file():
                files.append(path)
        except OSError:
            continue
    files.sort()
    for path in files[-200:]:
        try:
            rel = path.relative_to(root).as_posix()
            size = path.stat().st_size
        except (OSError, ValueError):
            continue
        rows.append({"path": rel, "size": size, "name": path.name})
    rows.sort(key=lambda row: row["name"].lower())
    return rows


def _state(paths, snapshot_provider) -> dict:
    snap = {}
    try:
        snap = snapshot_provider() or {}
    except Exception:
        snap = {}
    aps = snap.get("aps") or []
    clients = snap.get("clients") or []
    ssids = snap.get("ssids") or []
    recent = []
    for ap in aps[:80]:
        recent.append({
            "ssid": getattr(ap, "ssid", "") or "<hidden>",
            "bssid": getattr(ap, "bssid", ""),
            "channel": getattr(ap, "channel", ""),
            "security": getattr(ap, "security", ""),
            "dbm": getattr(ap, "dbm", None),
            "signal": getattr(ap, "signal", 0),
            "clients": len(getattr(ap, "clients", set()) or set()),
        })
    return {
        "mode": snap.get("mode", "none"),
        "iface": snap.get("iface", ""),
        "running": snap.get("running", False),
        "aps": len(aps),
        "clients": len(clients),
        "probes": len(ssids),
        "packets": snap.get("packets", 0),
        "pps": snap.get("pps", 0),
        "elapsed": int(snap.get("elapsed", 0) or 0),
        "errors": snap.get("errors", [])[-4:],
        "recent_aps": recent,
        "loot": loot_files(paths),
    }


class OpsHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, paths, token: str, snapshot_provider):
        super().__init__(address, OpsHandler)
        self.paths = paths
        self.token = token
        self.snapshot_provider = snapshot_provider
        self.bind_host = str(address[0])


class OpsHandler(BaseHTTPRequestHandler):
    server_version = "CinderWifiOps/1.0"

    def log_message(self, fmt, *args):
        # Keep the Cinder job output quiet; the access log is the server's
        # own stderr and is not needed for the dashboard.
        return

    def _token(self, query: str) -> str:
        value = (parse_qs(query, keep_blank_values=True).get("token") or [""])[0]
        return value or self.headers.get("X-Ops-Token") or ""

    def _allowed(self, query: str) -> bool:
        import hmac
        return hmac.compare_digest(
            str(self._token(query)).encode("utf-8"),
            str(self.server.token).encode("utf-8"))

    def _send(self, status: int, body, content_type="text/html; charset=utf-8",
              headers: dict | None = None) -> None:
        data = body.encode("utf-8") if isinstance(body, str) else body
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _json(self, data) -> None:
        self._send(200, json.dumps(data, indent=2) + "\n",
                   "application/json; charset=utf-8")

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path or "/"
        query = parsed.query
        if not self._allowed(query):
            return self._send(404, "Not found")
        if path == "/api/state.json":
            return self._json(_state(self.server.paths, self.server.snapshot_provider))
        if path == "/loot":
            return self._serve_loot()
        if path == "/download":
            return self._serve_download(query)
        if path in ("/", "/index.html"):
            return self._serve_dashboard()
        return self._send(404, "Not found")

    def _serve_dashboard(self) -> None:
        token = html.escape(self.server.token)
        body = f"""<!doctype html>
<html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Cinder Wi-Fi Ops</title>
<style>
body{{margin:0;background:#0d0f12;color:#eef2ee;font:15px system-ui,sans-serif}}
header{{padding:18px 22px;background:#15191d;border-bottom:1px solid #3a4449}}
h1{{margin:0;font-size:20px;color:#3ee0c2;letter-spacing:.04em}}
main{{max-width:980px;margin:auto;padding:18px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px}}
.card{{background:#15191d;border:1px solid #2a3136;border-radius:8px;padding:14px}}
.k{{color:#8a968e;font-size:12px;text-transform:uppercase;letter-spacing:.08em}}
.v{{font-size:24px;margin-top:6px;color:#dce6df}}
table{{width:100%;border-collapse:collapse;margin-top:16px;font-size:13px}}
th,td{{padding:7px 8px;border-bottom:1px solid #252c30;text-align:left}}
th{{color:#8a968e;font-weight:500}} a{{color:#3ee0c2}}
.small{{color:#8a968e;font-size:12px}}
</style></head><body>
<header><h1>CINDER // WI-FI OPS</h1>
<div class="small">token-gated live dashboard</div></header>
<main>
<div class="grid">
<div class="card"><div class="k">Mode</div><div class="v" id="mode">-</div></div>
<div class="card"><div class="k">APs</div><div class="v" id="aps">0</div></div>
<div class="card"><div class="k">Clients</div><div class="v" id="clients">0</div></div>
<div class="card"><div class="k">Probes</div><div class="v" id="probes">0</div></div>
<div class="card"><div class="k">PPS</div><div class="v" id="pps">0</div></div>
<div class="card"><div class="k">Elapsed</div><div class="v" id="elapsed">0s</div></div>
</div>
<p class="small" id="iface"></p>
<table><thead><tr><th>SSID</th><th>BSSID</th><th>Ch</th><th>Security</th><th>dBm</th><th>Clients</th></tr></thead>
<tbody id="aps_table"></tbody></table>
<p><a href="/loot?token={token}">Loot files</a></p>
<p class="small" id="errors"></p>
</main>
<script>
const token = {json.dumps(self.server.token)};
async function tick() {{
  const r = await fetch('/api/state.json?token=' + encodeURIComponent(token));
  if (!r.ok) return;
  const s = await r.json();
  document.getElementById('mode').textContent = s.mode + ' ' + (s.running ? 'live' : '');
  document.getElementById('aps').textContent = s.aps;
  document.getElementById('clients').textContent = s.clients;
  document.getElementById('probes').textContent = s.probes;
  document.getElementById('pps').textContent = s.pps;
  document.getElementById('elapsed').textContent = s.elapsed + 's';
  document.getElementById('iface').textContent = s.iface ? ('interface ' + s.iface) : '';
  document.getElementById('errors').textContent = (s.errors || []).join(' · ');
  const tbody = document.getElementById('aps_table');
  tbody.textContent = '';
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => (
    {{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
  for (const a of (s.recent_aps || [])) {{
    const row = document.createElement('tr');
    for (const value of [a.ssid, a.bssid, a.channel, a.security,
                         a.dbm ?? '?', a.clients]) {{
      const cell = document.createElement('td');
      cell.textContent = String(value ?? '');
      row.appendChild(cell);
    }}
    tbody.appendChild(row);
  }}
}}
tick(); setInterval(tick, 2500);
</script></body></html>"""
        self._send(200, body)

    def _serve_loot(self) -> None:
        token = html.escape(self.server.token)
        rows = loot_files(self.server.paths)
        body = ["<html><body style='background:#0d0f12;color:#eef2ee;font:14px system-ui'>",
                "<h2>Loot</h2><ul>"]
        for row in rows:
            body.append(
                "<li><a style='color:#3ee0c2' href='/download?path=%s&token=%s'>%s</a>"
                " <small>%s bytes</small></li>"
                % (quote(row["path"]), token, html.escape(row["path"]),
                   row["size"])
            )
        body.append("</ul><p><a style='color:#3ee0c2' href='/?token=%s'>Dashboard</a></p>"
                    "</body></html>" % token)
        self._send(200, "".join(body))

    def _serve_download(self, query: str) -> None:
        rel = (parse_qs(query, keep_blank_values=True).get("path") or [""])[0]
        root = loot_root(self.server.paths).resolve()
        target = (root / rel).resolve()
        if not rel or not _is_relative(target, root) or not target.is_file():
            return self._send(404, "Not found")
        try:
            size = target.stat().st_size
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition",
                             f'attachment; filename="{target.name}"')
            self.end_headers()
            with target.open("rb") as fh:
                shutil.copyfileobj(fh, self.wfile)
        except (OSError, BrokenPipeError, ConnectionResetError):
            pass


def lan_addresses() -> list[str]:
    out = []
    rc, text, _ = run_cmd(["hostname", "-I"], timeout=3)
    if rc == 0:
        out = [part for part in text.split() if ":" not in part]
    if not out:
        try:
            out = [socket.gethostbyname(socket.gethostname())]
        except OSError:
            out = []
    return out


def run(paths, port: int, snapshot_provider, job) -> bool:
    token = secrets.token_urlsafe(9)
    last_error = ""
    server = None
    for candidate in (port, 8091, 8092, 8093):
        try:
            server = OpsHTTPServer(("0.0.0.0", candidate), paths, token,
                                   snapshot_provider)
            port = candidate
            break
        except OSError as exc:
            last_error = str(exc)
            continue
    if server is None:
        job.log("!Wi-Fi Ops dashboard failed: " + (last_error or "no port"))
        return False
    thread = threading.Thread(target=server.serve_forever,
                              name="cinder-wifiops", daemon=True)
    thread.start()
    job.log(f"# Wi-Fi Ops token {token}")
    for address in lan_addresses() or ["<device-ip>"]:
        job.log(f"+ dashboard http://{address}:{port}/?token={token}")
    job.log(f"+ loot browser http://{address}:{port}/loot?token={token}"
            if (lan_addresses() or [""])[0] else "")
    try:
        while not job.cancel_event.is_set():
            job.progress(0.5, "dashboard running")
            time.sleep(0.4)
    finally:
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass
    return True
