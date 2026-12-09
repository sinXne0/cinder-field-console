"""Cinder Strike: a scope-aware web engagement workflow.

The workflow is deliberately operator-driven.  It runs non-destructive recon
and validation, streams the real tool output, and records evidence.  It does
not extract credentials from responses, dump credential stores, or open a
remote session.  A finding can be saved as evidence; credentials are entered by
the operator and used only after an explicit approval.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import secrets
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ..config import Paths

UA = "CinderStrike/1.0 (authorized testing)"
TOP_PORTS = (21, 22, 23, 25, 53, 80, 110, 143, 443, 445, 587, 993, 995,
             3000, 3001, 3306, 3389, 4000, 5000, 5432, 6379, 8000, 8008,
             8080, 8081, 8443, 8888, 9000, 9090, 9200, 27017)
EXPOSURE_PATHS = (
    ("/admin", "Admin panel"),
    ("/login", "Login panel"),
    ("/wp-admin/", "WordPress admin"),
    ("/.git/HEAD", "Exposed Git metadata"),
    ("/.env", "Exposed environment file (manual review required)"),
    ("/backup.zip", "Exposed backup archive"),
    ("/server-status", "Apache server-status"),
    ("/actuator/env", "Spring actuator environment"),
)
SECURITY_HEADERS = (
    ("content-security-policy", "Content-Security-Policy"),
    ("x-frame-options", "X-Frame-Options"),
    ("x-content-type-options", "X-Content-Type-Options"),
    ("strict-transport-security", "Strict-Transport-Security"),
    ("referrer-policy", "Referrer-Policy"),
)
PHASES = ("Recon", "Web", "Exposure", "Report")


class StrikeError(RuntimeError):
    pass


@dataclass
class Target:
    raw: str
    scheme: str
    host: str
    port: int
    explicit_scheme: bool = False

    @property
    def host_display(self) -> str:
        return f"[{self.host}]" if ":" in self.host else self.host

    @property
    def base_url(self) -> str:
        default = 443 if self.scheme == "https" else 80
        suffix = "" if self.port == default else f":{self.port}"
        return f"{self.scheme}://{self.host_display}{suffix}"

    @classmethod
    def parse(cls, text: str) -> "Target":
        raw = str(text or "").strip()
        if not raw:
            raise StrikeError("target is empty")
        explicit = "://" in raw
        if not explicit:
            port_hint = ""
            if not raw.startswith("[") and ":" in raw:
                port_hint = raw.rsplit(":", 1)[1]
            if port_hint.isdigit() and int(port_hint) not in (443, 8443):
                raw = "http://" + raw
            else:
                raw = "https://" + raw
        parts = urllib.parse.urlsplit(raw)
        host = parts.hostname or ""
        if not host:
            raise StrikeError("target needs a hostname or IP")
        scheme = "https" if parts.scheme == "https" else "http"
        try:
            port = parts.port or (443 if scheme == "https" else 80)
        except ValueError as exc:
            raise StrikeError(f"invalid port: {exc}") from exc
        if not 1 <= port <= 65535:
            raise StrikeError("port must be 1-65535")
        return cls(raw=raw, scheme=scheme, host=host, port=port,
                   explicit_scheme=explicit)


@dataclass
class Finding:
    title: str
    severity: str
    asset: str
    detail: str
    evidence: list[str] = field(default_factory=list)
    confidence: str = "high"
    kind: str = "web"
    id: str = ""

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "severity": self.severity,
            "asset": self.asset,
            "detail": self.detail,
            "evidence": self.evidence,
            "confidence": self.confidence,
            "kind": self.kind,
        }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _Response:
    def __init__(self, status: int, headers, body: bytes, url: str):
        self.status = status
        self.headers = headers
        self.body = body
        self.url = url

    def header(self, name: str) -> str:
        return self.headers.get(name, "") if self.headers else ""


def _fetch(url: str, max_body: int = 4096, timeout: float = 8.0) -> _Response:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    opener = urllib.request.build_opener(
        _NoRedirect, urllib.request.HTTPSHandler(context=context))
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with opener.open(req, timeout=timeout) as response:
            return _Response(response.status, response.headers,
                             response.read(max_body), response.geturl())
    except urllib.error.HTTPError as exc:
        return _Response(exc.code, exc.headers, exc.read(max_body), url)
    except Exception as exc:
        raise StrikeError(f"{url}: {exc}") from exc


def _title(body: bytes) -> str:
    text = body.decode("utf-8", "replace")
    match = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
    return re.sub(r"\s+", " ", match.group(1)).strip()[:100] if match else ""


def _tls_info(host: str, port: int) -> tuple[str, str]:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=5) as raw:
        with context.wrap_socket(raw, server_hostname=host) as tls:
            version = tls.version() or "?"
            cipher = tls.cipher()[0] if tls.cipher() else "?"
            return version, cipher


def _severity_rank(value: str) -> int:
    return {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}.get(
        value.lower(), 0)


class StrikeSession:
    """One background engagement with a live log and finding stream."""

    def __init__(self):
        self.target: Target | None = None
        self.paths: Paths | None = None
        self.status = "idle"
        self.phase = "Idle"
        self.paused = False
        self.started = 0.0
        self.finished = 0.0
        self.revision = 0
        self.findings: list[Finding] = []
        self.report_lines: list[str] = []
        self.log: deque[tuple[str, str]] = deque(maxlen=600)
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._dashboard: StrikeDashboard | None = None
        self._finding_seq = 0

    # ------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self, target: Target, paths: Paths) -> None:
        if self.running:
            raise StrikeError("a Strike workflow is already running")
        self.target = target
        self.paths = paths
        self.status = "running"
        self.phase = "Recon"
        self.paused = False
        self.started = time.monotonic()
        self.finished = 0.0
        self.findings = []
        self.report_lines = []
        self.log.clear()
        self._cancel.clear()
        self._finding_seq = 0
        self._log(f"# Cinder Strike {target.base_url}", "accent")
        self._log("# non-destructive checks; no automatic credential use", "dim")
        self._dashboard = StrikeDashboard(self)
        try:
            self._dashboard.start()
            self._log(f"+ dashboard {self._dashboard.url}", "accent")
        except OSError as exc:
            self._dashboard = None
            self._log(f"!dashboard unavailable: {exc}", "red")
        self._thread = threading.Thread(target=self._run, name="cinder-strike",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._cancel.set()
        if self._thread is not None:
            self._thread.join(timeout=8)
        self.status = "stopped"
        self.phase = "Stopped"
        self.revision += 1

    def pause(self) -> None:
        if self.running:
            self.paused = True
            self.status = "paused"
            self.revision += 1

    def resume(self) -> None:
        if self.running and self.paused:
            self.paused = False
            self.status = "running"
            self.revision += 1

    def _log(self, text: str, level: str = "text") -> None:
        stamp = dt.datetime.now().strftime("%H:%M:%S")
        with self._lock:
            self.log.append((stamp, text, level))
            self.revision += 1

    def _add(self, finding: Finding) -> None:
        self._finding_seq += 1
        finding.id = f"F-{self._finding_seq:03d}"
        with self._lock:
            self.findings.append(finding)
            self.revision += 1
        self._log(f"! {finding.severity.upper():8} {finding.title}  "
                  f"{finding.asset}", "red" if finding.severity in
                  ("high", "critical") else "amber")

    def _pause_point(self) -> None:
        while self.paused and not self._cancel.is_set():
            time.sleep(0.15)
        if self._cancel.is_set():
            raise StrikeError("cancelled")

    def _run(self) -> None:
        try:
            self._scan_ports()
            self._pause_point()
            self.phase = "Web"
            self._check_web()
            self._pause_point()
            self.phase = "Exposure"
            self._check_exposure()
            self._pause_point()
            self.phase = "Report"
            self._write_report()
            self.status = "done"
            self._log("+ engagement complete", "accent")
        except StrikeError as exc:
            if self._cancel.is_set():
                self._log("! stopped by operator", "amber")
                self.status = "stopped"
            else:
                self._log(f"! {exc}", "red")
                self.status = "error"
        except Exception as exc:
            self._log(f"! {type(exc).__name__}: {exc}", "red")
            self.status = "error"
        finally:
            self.finished = time.monotonic()
            self.revision += 1
            dashboard, self._dashboard = self._dashboard, None
            if dashboard is not None:
                dashboard.stop()

    # ------------------------------------------------------------------
    def _scan_ports(self) -> None:
        target = self.target
        assert target is not None
        self.phase = "Recon"
        self._log(f"$ connect-scan {target.host} ({len(set(TOP_PORTS + (target.port,)))} ports)")

        def probe(port: int) -> tuple[int, bool]:
            try:
                with socket.create_connection((target.host, port), timeout=0.45):
                    return port, True
            except OSError:
                return port, False

        ports = sorted(set(TOP_PORTS + (target.port,)))
        open_ports = []
        with ThreadPoolExecutor(max_workers=12) as pool:
            for port, is_open in pool.map(probe, ports):
                if self._cancel.is_set():
                    raise StrikeError("cancelled")
                if is_open:
                    open_ports.append(port)
                    self._log(f"  {port:5d}/tcp open")
        if not open_ports:
            self._log("  no common ports open")
            self._add(Finding("No common TCP ports open", "info", target.host,
                              "The top-port scan saw no accepting sockets.",
                              [f"host: {target.host}"]))
            return
        self._add(Finding("Open TCP services", "info", target.host,
                          f"{len(open_ports)} common ports accepted connections.",
                          [f"{port}/tcp" for port in open_ports], kind="network"))

    def _check_web(self) -> None:
        target = self.target
        assert target is not None
        url = target.base_url + "/"
        self._log(f"$ GET {url}")
        try:
            response = _fetch(url)
        except StrikeError as exc:
            if not target.explicit_scheme and target.scheme == "https":
                alt = f"http://{target.host_display}:{target.port}/"
                self._log(f"! HTTPS failed: {exc}", "amber")
                self._log(f"$ retry {alt}", "amber")
                try:
                    response = _fetch(alt)
                    target.scheme = "http"
                    target.raw = alt.rstrip("/")
                    url = alt
                except StrikeError as second:
                    self._log(f"! {second}", "red")
                    self._add(Finding("HTTP request failed", "info", url,
                                      str(second), [f"GET {url}", str(second)],
                                      kind="web"))
                    return
            else:
                self._log(f"! {exc}", "red")
                self._add(Finding("HTTP request failed", "info", url,
                                  str(exc), [f"GET {url}", str(exc)],
                                  kind="web"))
                return
        title = _title(response.body)
        server = response.header("server")
        powered = response.header("x-powered-by")
        self._log(f"  {response.status} {title or '(no title)'}")
        if server:
            self._log(f"  server {server}")
        evidence = [f"GET {url}", f"status: {response.status}"]
        if title:
            evidence.append(f"title: {title}")
        if server:
            evidence.append(f"server: {server}")
        if powered:
            evidence.append(f"x-powered-by: {powered}")
        self._add(Finding("HTTP endpoint reachable", "info", url,
                          f"HTTP {response.status}",
                          evidence, kind="web"))
        if response.status in (301, 302, 303, 307, 308):
            location = response.header("location")
            self._add(Finding("HTTP redirect", "info", url,
                              f"Redirects to {location or 'unknown'}",
                              evidence + [f"location: {location}"],
                              kind="web"))
        if server and re.search(r"\d+\.\d+", server):
            self._add(Finding("Server banner exposes version", "low", url,
                              f"Server header: {server}",
                              evidence, kind="web"))
        if powered:
            self._add(Finding("Application framework disclosure", "low", url,
                              f"X-Powered-By: {powered}", evidence, kind="web"))
        missing = [label for key, label in SECURITY_HEADERS
                   if not response.header(key)]
        if missing:
            self._add(Finding("Missing security headers", "medium", url,
                              ", ".join(missing),
                              evidence + [f"missing: {', '.join(missing)}"],
                              kind="web"))
        cookies = response.headers.get_all("set-cookie") if response.headers else []
        weak = []
        for cookie in cookies or []:
            name = cookie.split("=", 1)[0].strip()
            if "secure" not in cookie.lower():
                weak.append(f"{name}: no Secure")
            if "httponly" not in cookie.lower():
                weak.append(f"{name}: no HttpOnly")
            if "samesite" not in cookie.lower():
                weak.append(f"{name}: no SameSite")
        if weak:
            self._add(Finding("Weak cookie flags", "medium", url,
                              "; ".join(weak), evidence + weak, kind="web"))
        if target.scheme == "https":
            try:
                version, cipher = _tls_info(target.host, target.port)
                self._log(f"  TLS {version} {cipher}")
                self._add(Finding("TLS endpoint", "info", url,
                                  f"{version} / {cipher}",
                                  evidence + [f"TLS: {version}", f"cipher: {cipher}"],
                                  kind="web"))
            except Exception as exc:
                self._add(Finding("TLS handshake failed", "medium", url,
                                  str(exc), evidence, kind="web"))

    def _check_exposure(self) -> None:
        target = self.target
        assert target is not None
        for path, label in EXPOSURE_PATHS:
            if self._cancel.is_set():
                raise StrikeError("cancelled")
            url = target.base_url + path
            self._log(f"$ GET {url}")
            try:
                response = _fetch(url, max_body=1)
            except StrikeError:
                continue
            if response.status not in (200, 204, 301, 302, 401, 403):
                continue
            severity = "medium" if response.status in (200, 204) else "info"
            detail = f"HTTP {response.status}"
            if response.status in (200, 204) and path in ("/.env", "/backup.zip"):
                detail += " — manual review required; content not captured"
            self._add(Finding(label, severity, url, detail,
                              [f"GET {url}", f"status: {response.status}",
                               "body: not stored"], kind="exposure"))
        self._log("  exposure checks complete")

    def _write_report(self) -> None:
        target = self.target
        assert target is not None
        severity = {key: 0 for key in ("critical", "high", "medium", "low", "info")}
        for finding in self.findings:
            severity[finding.severity] = severity.get(finding.severity, 0) + 1
        lines = [
            f"# Cinder Strike report — {target.base_url}",
            "",
            f"- started: {dt.datetime.fromtimestamp(self.started).isoformat(timespec='seconds')}",
            f"- findings: {len(self.findings)}",
            "- mode: non-destructive validation",
            "- credential use: operator-initiated only",
            "",
            "## Summary",
            "",
            "| Severity | Count |",
            "|---|---:|",
        ]
        for key in ("critical", "high", "medium", "low", "info"):
            lines.append(f"| {key.title()} | {severity.get(key, 0)} |")
        lines += ["", "## Findings", ""]
        for finding in sorted(self.findings,
                              key=lambda row: -_severity_rank(row.severity)):
            lines += [
                f"### {finding.id} — {finding.title}",
                "",
                f"- severity: **{finding.severity}**",
                f"- confidence: {finding.confidence}",
                f"- asset: `{finding.asset}`",
                f"- detail: {finding.detail}",
                "",
                "Evidence:",
                "",
            ]
            lines += [f"- `{row}`" for row in finding.evidence]
            lines.append("")
        lines += [
            "## Graph",
            "",
            "```text",
            *self.graph_lines(),
            "```",
            "",
            "## Safety note",
            "",
            "This run did not dump credential stores, capture authentication",
            "traffic, open a remote session, or change target state. Any",
            "credential use requires a separate operator decision.",
        ]
        self.report_lines = lines
        if self.paths is not None:
            root = self.paths.data / "loot" / "strike"
            root.mkdir(parents=True, exist_ok=True)
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            path = root / f"strike-{stamp}.md"
            try:
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")
                self._log(f"+ report {path}", "accent")
            except OSError as exc:
                self._log(f"! report: {exc}", "red")

    def graph_lines(self) -> list[str]:
        target = self.target
        if target is None:
            return ["(no target)"]
        rows = [target.host]
        ports = [f for f in self.findings if f.title == "Open TCP services"]
        for finding in ports:
            for row in finding.evidence:
                rows.append(f" ├── {row}")
        for finding in self.findings:
            if finding.title == "Open TCP services":
                continue
            rows.append(f" ├── {finding.severity.upper():8} {finding.title}")
            rows.append(f" │    {finding.asset}")
        return rows

    def snapshot(self) -> dict:
        target = self.target
        elapsed = 0.0
        if self.started:
            end = self.finished or time.monotonic()
            elapsed = max(0.0, end - self.started)
        with self._lock:
            log = [{"time": stamp, "text": text, "level": level}
                   for stamp, text, level in list(self.log)[-220:]]
            findings = [finding.as_dict() for finding in self.findings]
        return {
            "target": target.base_url if target else "",
            "host": target.host if target else "",
            "phase": self.phase,
            "status": self.status,
            "paused": self.paused,
            "elapsed": round(elapsed, 1),
            "revision": self.revision,
            "log": log,
            "findings": findings,
            "graph": self.graph_lines(),
            "dashboard": self._dashboard.url if self._dashboard else "",
        }


_SESSION: StrikeSession | None = None


def short_status() -> str:
    if _SESSION is None or not _SESSION.running:
        return "workflow"
    return _SESSION.phase.lower()


def session() -> StrikeSession:
    global _SESSION
    if _SESSION is None:
        _SESSION = StrikeSession()
    return _SESSION


def stop() -> None:
    if _SESSION is not None and _SESSION.running:
        _SESSION.stop()


# ----------------------------------------------------------------------
# Local web console
# ----------------------------------------------------------------------
class StrikeDashboard:
    """A tiny read-only dashboard for a laptop or phone on the same LAN."""

    def __init__(self, strike: StrikeSession, host: str = "0.0.0.0",
                 port: int = 8095):
        self.strike = strike
        self.host = host
        self.port = port
        self.token = secrets.token_urlsafe(8)
        self.server: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.url = ""

    def start(self) -> None:
        token = self.token
        strike = self.strike

        class Handler(BaseHTTPRequestHandler):
            server_version = "CinderStrike/1.0"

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
                    (query.get("token") or [""])[0], token)

            def do_GET(self):  # noqa: N802
                path = urllib.parse.urlsplit(self.path).path
                if not self._authorized():
                    self._send(403, b"token required\n", "text/plain")
                    return
                if path == "/state.json":
                    payload = json.dumps(strike.snapshot()).encode()
                    self._send(200, payload, "application/json")
                    return
                if path == "/report":
                    text = "\n".join(strike.report_lines) or "report not ready\n"
                    self._send(200, text.encode(), "text/markdown; charset=utf-8")
                    return
                self._send(200, _dashboard_html(token).encode(),
                           "text/html; charset=utf-8")

        for port in range(self.port, self.port + 10):
            try:
                self.server = ThreadingHTTPServer((self.host, port), Handler)
                self.port = port
                break
            except OSError:
                continue
        if self.server is None:
            raise OSError("no free dashboard port")
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       name="cinder-strike-web", daemon=True)
        self.thread.start()
        display = self.host if self.host not in ("0.0.0.0", "::") else _lan_host()
        self.url = f"http://{display}:{self.port}/?token={self.token}"

    def stop(self) -> None:
        server, self.server = self.server, None
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except OSError:
                pass


def _lan_host() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _dashboard_html(token: str) -> str:
    token_js = json.dumps(token)
    page = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Cinder Strike</title>
<style>
:root{color-scheme:dark;--bg:#080b0e;--panel:#10161b;--line:#24303a;
--text:#e7eef4;--dim:#8fa0ad;--accent:#38c9b2;--red:#ff4d5f;--amber:#d9a84a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);
font:14px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace}
header{display:flex;align-items:center;gap:18px;padding:12px 18px;
border-bottom:1px solid var(--line);background:#0b1116;position:sticky;top:0}
h1{font:800 18px/1 system-ui;letter-spacing:.12em;margin:0;color:var(--accent)}
.meta{color:var(--dim)}.live{color:var(--accent);font-weight:700}
main{display:grid;grid-template-columns:170px minmax(0,1fr) 340px;gap:0;
height:calc(100vh - 54px)}
aside,section{min-height:0;overflow:auto}aside{border-right:1px solid var(--line);
padding:14px}#term{padding:14px;background:#070a0d;white-space:pre-wrap;
font-size:12.5px}#findings{border-left:1px solid var(--line);padding:12px}
.phase{padding:7px 8px;color:var(--dim);border-left:2px solid transparent}
.phase.on{color:var(--accent);border-color:var(--accent);background:#0d1a1a}
.card{border:1px solid var(--line);background:var(--panel);padding:10px;
margin:0 0 9px;border-radius:4px;cursor:pointer}
.card b{display:block;font:700 12px system-ui;margin-bottom:4px}
.sev{font:800 10px system-ui;letter-spacing:.12em}
.high{color:var(--red)}.medium{color:var(--amber)}.low,.info{color:var(--dim)}
.asset{color:var(--dim);font-size:11px;word-break:break-all}
pre{margin:0}#graph{padding:14px;white-space:pre-wrap;color:var(--dim)}
footer{position:fixed;bottom:0;left:0;right:0;display:flex;gap:18px;
padding:7px 18px;background:#0b1116;border-top:1px solid var(--line);
color:var(--dim);font-size:11px}
</style></head><body>
<header><h1>CINDER STRIKE</h1><span class="live" id="status">starting</span>
<span class="meta" id="target"></span><span class="meta" id="phase"></span>
<span class="meta" id="clock"></span></header>
<main><aside id="timeline"></aside>
<section><div id="term"></div><h3>Attack graph</h3><pre id="graph"></pre></section>
<section id="findings"></section></main>
<footer><span>non-destructive checks</span><span>no automatic credential use</span>
<span>operator-driven</span></footer>
<script>
const token=__TOKEN__;
const phases=["Recon","Web","Exposure","Report"];
function esc(s){return String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));}
async function tick(){
 try{
  const r=await fetch('/state.json?token='+encodeURIComponent(token));
  const s=await r.json();
  document.getElementById('status').textContent=s.status.toUpperCase();
  document.getElementById('target').textContent=s.target;
  document.getElementById('phase').textContent=s.phase;
  document.getElementById('clock').textContent=s.elapsed.toFixed(1)+'s';
  document.getElementById('timeline').innerHTML=phases.map(p=>
    `<div class="phase ${p===s.phase?'on':''}">${p}</div>`).join('');
  document.getElementById('term').textContent=s.log.map(x=>
    `${x.time}  ${x.text}`).join('\n');
  document.getElementById('graph').textContent=s.graph.join('\n');
  document.getElementById('findings').innerHTML=s.findings.map(f=>
    `<div class="card"><span class="sev ${f.severity}">${esc(f.severity.toUpperCase())}</span>
     <b>${esc(f.title)}</b><div class="asset">${esc(f.asset)}</div>
     <div class="asset">${esc(f.detail)}</div></div>`).join('');
 }catch(e){}
}
setInterval(tick,1000); tick();
</script></body></html>"""
    return page.replace("__TOKEN__", token_js)


def format_finding(finding: Finding) -> list[str]:
    lines = [
        f"# {finding.id} {finding.title}",
        "",
        f"severity   {finding.severity}",
        f"confidence {finding.confidence}",
        f"asset      {finding.asset}",
        "",
        finding.detail,
        "",
        "# evidence",
    ]
    lines += [f"- {row}" for row in finding.evidence]
    lines += [
        "",
        "# next",
        "This finding is evidence, not an automatic action.",
        "Use an operator-approved module in the next phase.",
    ]
    return lines


def save_finding_note(paths: Paths, finding: Finding, name: str) -> Path:
    root = paths.data / "loot" / "strike" / "notes"
    root.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", name.strip() or finding.id)
    target = root / f"{safe}.md"
    target.write_text("\n".join(format_finding(finding)) + "\n", encoding="utf-8")
    return target
