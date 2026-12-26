"""Cinder Strike: a scope-aware web engagement workflow.

The workflow is deliberately operator-driven.  It runs non-destructive recon
and validation, streams the real tool output, and records evidence.  It does
not extract credentials from responses, dump credential stores, or open a
remote session.  A finding can be saved as evidence; credentials are entered by
the operator and used only after an explicit approval.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import html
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
    ("/administrator/", "Joomla administrator"),
    ("/user/login", "Drupal login"),
    ("/.git/HEAD", "Exposed Git metadata"),
    ("/.git/config", "Exposed Git config"),
    ("/.svn/entries", "Exposed Subversion metadata"),
    ("/.env", "Exposed environment file (manual review required)"),
    ("/backup.zip", "Exposed backup archive"),
    ("/backup.sql", "Exposed SQL backup"),
    ("/package.json", "Exposed Node package manifest"),
    ("/composer.json", "Exposed Composer manifest"),
    ("/web.config", "Exposed IIS web.config"),
    ("/phpinfo.php", "PHP info page"),
    ("/server-status", "Apache server-status"),
    ("/server-info", "Apache server-info"),
    ("/actuator", "Spring actuator index"),
    ("/actuator/env", "Spring actuator environment"),
    ("/actuator/health", "Spring actuator health"),
    ("/swagger-ui.html", "Swagger UI"),
    ("/swagger.json", "Swagger document"),
    ("/openapi.json", "OpenAPI document"),
    ("/api-docs", "API docs"),
    ("/graphql", "GraphQL endpoint"),
    ("/console", "Admin console"),
    ("/manager/html", "Tomcat manager"),
    ("/adminer.php", "Adminer"),
)
SECURITY_HEADERS = (
    ("content-security-policy", "Content-Security-Policy"),
    ("x-frame-options", "X-Frame-Options"),
    ("x-content-type-options", "X-Content-Type-Options"),
    ("strict-transport-security", "Strict-Transport-Security"),
    ("referrer-policy", "Referrer-Policy"),
    ("permissions-policy", "Permissions-Policy"),
    ("cross-origin-opener-policy", "Cross-Origin-Opener-Policy"),
    ("cross-origin-resource-policy", "Cross-Origin-Resource-Policy"),
)
TECH_HEADERS = (
    ("x-generator", "X-Generator"),
    ("x-drupal-cache", "X-Drupal-Cache"),
    ("x-aspnet-version", "X-AspNet-Version"),
    ("x-aspnetmvc-version", "X-AspNetMvc-Version"),
    ("x-backend", "X-Backend"),
    ("x-cache", "X-Cache"),
    ("via", "Via"),
    ("cf-ray", "Cloudflare"),
)
REMEDIATION = {
    "Server banner exposes version": "Reduce banner detail at the reverse proxy or application server.",
    "Application framework disclosure": "Remove X-Powered-By and framework version headers.",
    "Missing security headers": "Add the missing headers at the edge or application layer.",
    "Weak cookie flags": "Set Secure, HttpOnly and SameSite on session cookies.",
    "CORS misconfiguration": "Restrict Access-Control-Allow-Origin to trusted origins; do not combine a wildcard with credentials.",
    "Weak Content-Security-Policy": "Remove unsafe-inline/unsafe-eval and wildcard sources; use nonces or hashes.",
    "Short HSTS max-age": "Use Strict-Transport-Security with a max-age of at least one year.",
    "TLS certificate expiring": "Renew the certificate before expiry and automate renewal.",
    "TLS certificate self-signed": "Use a certificate from a trusted CA.",
    "TLS certificate hostname mismatch": "Issue a certificate that covers the requested hostname.",
    "Exposed Git metadata": "Block .git and VCS metadata at the web server; remove it from deploy roots.",
    "Exposed environment file (manual review required)": "Block dotfiles at the web server and rotate any secrets that may have been exposed.",
    "Exposed backup archive": "Remove backups from the web root and restrict backup storage.",
    "Exposed SQL backup": "Remove database dumps from the web root and rotate exposed credentials.",
    "PHP info page": "Remove phpinfo() from production.",
    "Apache server-status": "Restrict server-status to localhost or authorized monitors.",
    "Apache server-info": "Restrict server-info to localhost or disable it.",
    "Spring actuator environment": "Expose only health/info and protect actuator endpoints.",
    "Spring actuator index": "Restrict actuator endpoints to trusted management networks.",
    "Swagger UI": "Protect API documentation and disable Try-It-Out in production.",
    "Swagger document": "Protect API specifications and remove sensitive examples.",
    "OpenAPI document": "Protect API specifications and remove internal server examples.",
    "GraphQL endpoint": "Disable introspection in production and enforce authorization.",
    "Tomcat manager": "Restrict manager/html to trusted management networks and strong credentials.",
    "Adminer": "Remove Adminer from production or restrict it to trusted networks.",
}
PHASES = ("Recon", "Web", "Exposure", "Extras", "Report")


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
            if raw.startswith("["):
                raw = "https://" + raw
            elif raw.count(":") > 1:
                # Bare IPv6 literal (no scheme or port).
                raw = "https://[" + raw + "]"
            else:
                port_hint = raw.rsplit(":", 1)[1] if ":" in raw else ""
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
            parsed_port = parts.port
        except ValueError as exc:
            raise StrikeError(f"invalid port: {exc}") from exc
        port = (443 if scheme == "https" else 80) if parsed_port is None else parsed_port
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
    category: str = ""
    remediation: str = ""
    references: list[str] = field(default_factory=list)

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
            "category": self.category or self.kind,
            "remediation": self.remediation,
            "references": self.references,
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


def _request(url: str, method: str = "GET", headers: dict | None = None,
             max_body: int = 4096, timeout: float = 8.0) -> _Response:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    opener = urllib.request.build_opener(
        _NoRedirect, urllib.request.HTTPSHandler(context=context))
    merged = {"User-Agent": UA}
    merged.update(headers or {})
    req = urllib.request.Request(url, headers=merged, method=method)
    try:
        with opener.open(req, timeout=timeout) as response:
            return _Response(response.status, response.headers,
                             response.read(max_body), response.geturl())
    except urllib.error.HTTPError as exc:
        return _Response(exc.code, exc.headers, exc.read(max_body), url)
    except Exception as exc:
        raise StrikeError(f"{url}: {exc}") from exc


def _fetch(url: str, max_body: int = 4096, timeout: float = 8.0) -> _Response:
    return _request(url, "GET", max_body=max_body, timeout=timeout)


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


def _resolve(host: str, port: int) -> tuple[list[str], list[str]]:
    addresses: list[str] = []
    names: list[str] = []
    try:
        for row in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
            addr = row[4][0]
            if addr not in addresses:
                addresses.append(addr)
    except OSError:
        pass
    for addr in addresses[:4]:
        try:
            name = socket.gethostbyaddr(addr)[0]
        except OSError:
            continue
        if name and name not in names:
            names.append(name)
    return addresses, names


def _tls_certificate(host: str, port: int) -> dict:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=5) as raw:
        with context.wrap_socket(raw, server_hostname=host) as tls:
            der = tls.getpeercert(binary_form=True)
    if not der:
        return {}
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives.asymmetric import rsa, ec, ed25519
    except Exception:
        return {"der_sha256": hashlib.sha256(der).hexdigest()}
    cert = x509.load_der_x509_certificate(der)
    info = {
        "subject": cert.subject.rfc4514_string(),
        "issuer": cert.issuer.rfc4514_string(),
        "der_sha256": hashlib.sha256(der).hexdigest(),
    }
    try:
        info["not_after"] = cert.not_valid_after_utc.isoformat(timespec="seconds")
        info["not_before"] = cert.not_valid_before_utc.isoformat(timespec="seconds")
    except AttributeError:
        info["not_after"] = cert.not_valid_after.isoformat(timespec="seconds")
        info["not_before"] = cert.not_valid_before.isoformat(timespec="seconds")
    try:
        san = cert.extensions.get_extension_for_class(
            x509.SubjectAlternativeName).value
        info["san"] = san.get_values_for_type(x509.DNSName)
    except Exception:
        info["san"] = []
    try:
        key = cert.public_key()
        if isinstance(key, rsa.RSAPublicKey):
            info["key"] = f"RSA {key.key_size}"
        elif isinstance(key, ec.EllipticCurvePublicKey):
            info["key"] = f"EC {key.curve.name}"
        elif isinstance(key, ed25519.Ed25519PublicKey):
            info["key"] = "Ed25519"
        else:
            info["key"] = type(key).__name__
    except Exception:
        info["key"] = ""
    try:
        info["signature"] = cert.signature_hash_algorithm.name
    except Exception:
        info["signature"] = ""
    return info


def _tech_fingerprint(body: bytes) -> list[str]:
    text = body.decode("utf-8", "replace")[:12000]
    found: list[str] = []
    patterns = (
        (r"wp-content|wp-includes", "WordPress"),
        (r"/sites/default/files|Drupal\.settings", "Drupal"),
        (r"/media/jui/|Joomla!", "Joomla"),
        (r"__NEXT_DATA__|/_next/", "Next.js"),
        (r"__NUXT__|/_nuxt/", "Nuxt"),
        (r"ng-version|angular", "Angular"),
        (r"data-reactroot|react", "React"),
        (r"vue(?:\.js|@)|__VUE__", "Vue"),
        (r"jquery(?:-|\.)([0-9.]+)", "jQuery"),
        (r"bootstrap(?:\.min)?\.(?:css|js)", "Bootstrap"),
        (r"laravel", "Laravel"),
        (r"django", "Django"),
        (r"rails", "Rails"),
        (r"asp\.net", "ASP.NET"),
        (r"shopify", "Shopify"),
        (r"x-aspnet", "ASP.NET"),
    )
    for pattern, label in patterns:
        if re.search(pattern, text, re.I):
            found.append(label)
    return found


def _is_html(response: _Response) -> bool:
    return "text/html" in response.header("content-type").lower()


def _csp_weak(csp: str) -> list[str]:
    value = (csp or "").lower()
    weak = []
    if "'unsafe-inline'" in value:
        weak.append("unsafe-inline")
    if "'unsafe-eval'" in value:
        weak.append("unsafe-eval")
    if re.search(r"(?:^|\s)\*(?:\s|;|$)", value):
        weak.append("wildcard source")
    if "http:" in value and "https:" not in value:
        weak.append("plain http source")
    return weak


def html_escape(value) -> str:
    return html.escape(str(value))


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
        self.target = Target(raw=target.raw, scheme=target.scheme,
                             host=target.host, port=target.port,
                             explicit_scheme=target.explicit_scheme)
        target = self.target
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
        finding.category = finding.category or finding.kind
        finding.remediation = finding.remediation or REMEDIATION.get(
            finding.title, "Review the evidence and apply the vendor or platform guidance.")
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
            self._resolve_target()
            self._scan_ports()
            self._pause_point()
            self.phase = "Web"
            self._check_web()
            self._pause_point()
            self.phase = "Exposure"
            self._check_exposure()
            self._pause_point()
            self.phase = "Extras"
            self._check_extras()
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
    def _resolve_target(self) -> None:
        target = self.target
        assert target is not None
        self.phase = "Recon"
        addresses, names = _resolve(target.host, target.port)
        self._log(f"$ resolve {target.host}: {', '.join(addresses) or 'failed'}")
        evidence = [f"host: {target.host}", f"port: {target.port}"]
        if addresses:
            evidence.append("addresses: " + ", ".join(addresses))
        if names:
            evidence.append("reverse: " + ", ".join(names))
        self._add(Finding("DNS resolution", "info", target.host,
                          f"{len(addresses)} address(es)", evidence,
                          kind="dns"))
        if len(addresses) > 1:
            self._add(Finding("Multiple DNS addresses", "info", target.host,
                              "Target resolves to multiple addresses; review "
                              "whether every address is in scope.",
                              evidence, kind="dns"))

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
                alt_port = 80 if target.port == 443 else target.port
                suffix = "" if alt_port == 80 else f":{alt_port}"
                alt = f"http://{target.host_display}{suffix}/"
                self._log(f"! HTTPS failed: {exc}", "amber")
                self._log(f"$ retry {alt}", "amber")
                try:
                    response = _fetch(alt)
                    target.scheme = "http"
                    target.port = alt_port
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
            try:
                cert = _tls_certificate(target.host, target.port)
            except Exception:
                cert = {}
            if cert:
                cert_evidence = evidence + [
                    f"subject: {cert.get('subject', '?')}",
                    f"issuer: {cert.get('issuer', '?')}",
                    f"not after: {cert.get('not_after', '?')}",
                    f"key: {cert.get('key', '?')}",
                    f"sha256: {cert.get('der_sha256', '?')}",
                ]
                if cert.get("san"):
                    cert_evidence.append("SAN: " + ", ".join(cert["san"]))
                self._add(Finding("TLS certificate", "info", url,
                                  f"issuer {cert.get('issuer', '?')}",
                                  cert_evidence, kind="tls"))
                expires = cert.get("not_after", "")
                try:
                    when = dt.datetime.fromisoformat(expires)
                    if when.tzinfo is None:
                        when = when.replace(tzinfo=dt.timezone.utc)
                    days = (when - dt.datetime.now(dt.timezone.utc)).days
                    if days < 30:
                        self._add(Finding("TLS certificate expiring", "medium",
                                          url, f"expires in {days} day(s)",
                                          cert_evidence, kind="tls"))
                except (TypeError, ValueError):
                    pass
                if cert.get("subject") and cert.get("subject") == cert.get("issuer"):
                    self._add(Finding("TLS certificate self-signed", "low", url,
                                      "subject and issuer are identical",
                                      cert_evidence, kind="tls"))
                sans = cert.get("san") or []
                if sans and target.host not in sans and not any(
                        row.startswith("*.") and target.host.endswith(row[1:])
                        for row in sans):
                    self._add(Finding("TLS certificate hostname mismatch", "medium",
                                      url, f"{target.host} not in certificate SAN",
                                      cert_evidence, kind="tls"))
        csp = response.header("content-security-policy")
        weak_csp = _csp_weak(csp) if csp else []
        if weak_csp:
            self._add(Finding("Weak Content-Security-Policy", "medium", url,
                              ", ".join(weak_csp), evidence + [f"CSP: {csp}"],
                              kind="web"))
        hsts = response.header("strict-transport-security")
        if hsts:
            match = re.search(r"max-age=(\d+)", hsts, re.I)
            if match and int(match.group(1)) < 31536000:
                self._add(Finding("Short HSTS max-age", "low", url,
                                  f"max-age={match.group(1)}",
                                  evidence + [f"HSTS: {hsts}"], kind="web"))
        tech_headers = []
        for key, label in TECH_HEADERS:
            value = response.header(key)
            if value:
                tech_headers.append(f"{label}: {value}")
        if tech_headers:
            self._add(Finding("Technology disclosure headers", "low", url,
                              "; ".join(tech_headers),
                              evidence + tech_headers, kind="web"))
        html_tech = _tech_fingerprint(response.body)
        if html_tech:
            self._add(Finding("Technology fingerprint", "info", url,
                              ", ".join(html_tech),
                              evidence + [f"detected: {', '.join(html_tech)}"],
                              kind="web"))
        try:
            options = _request(url, "OPTIONS", headers={
                "Origin": "https://cinder.invalid",
                "Access-Control-Request-Method": "GET",
            }, max_body=1024)
            allow = options.header("allow")
            if allow:
                self._add(Finding("Allowed HTTP methods", "info", url,
                                  allow, evidence + [f"Allow: {allow}"],
                                  kind="web"))
            acao = options.header("access-control-allow-origin")
            acac = options.header("access-control-allow-credentials")
            if acao:
                detail = f"Access-Control-Allow-Origin: {acao}"
                if acac.lower() == "true":
                    detail += "; credentials allowed"
                severity = "medium" if (acao == "*" and acac.lower() == "true"
                                        or "cinder.invalid" in acao) else "low"
                self._add(Finding("CORS configuration", severity, url, detail,
                                  evidence + [f"ACAO: {acao}", f"ACAC: {acac}"],
                                  kind="web"))
        except StrikeError:
            pass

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
            static = path.endswith((".env", ".zip", ".sql", ".json", ".config",
                                    ".xml", "HEAD", "entries"))
            if static and _is_html(response):
                severity = "info"
                detail += " — HTML response; likely a SPA fallback, not the file"
            elif response.status in (200, 204) and path in ("/.env", "/backup.zip"):
                detail += " — manual review required; content not captured"
            self._add(Finding(label, severity, url, detail,
                              [f"GET {url}", f"status: {response.status}",
                               f"content-type: {response.header('content-type') or '?'}",
                               "body: not stored"], kind="exposure"))
        self._log("  exposure checks complete")

    def _check_extras(self) -> None:
        target = self.target
        assert target is not None
        extras = (
            ("/robots.txt", "robots.txt"),
            ("/sitemap.xml", "sitemap.xml"),
            ("/.well-known/security.txt", "security.txt"),
            ("/security.txt", "security.txt"),
            ("/humans.txt", "humans.txt"),
            ("/crossdomain.xml", "crossdomain.xml"),
            ("/clientaccesspolicy.xml", "clientaccesspolicy.xml"),
        )
        for path, label in extras:
            if self._cancel.is_set():
                raise StrikeError("cancelled")
            url = target.base_url + path
            self._log(f"$ GET {url}")
            try:
                response = _fetch(url, max_body=1)
            except StrikeError:
                continue
            if response.status in (200, 204):
                if _is_html(response) and label not in ("robots.txt", "sitemap.xml"):
                    continue
                self._add(Finding(f"{label} present", "info", url,
                                  f"HTTP {response.status}; content not stored",
                                  [f"GET {url}", f"status: {response.status}",
                                   f"content-type: {response.header('content-type') or '?'}"],
                                  kind="discovery"))
            elif label == "security.txt" and path == "/security.txt":
                self._add(Finding("security.txt missing", "low", url,
                                  f"HTTP {response.status}",
                                  [f"GET {url}", f"status: {response.status}"],
                                  kind="discovery"))
        favicon = target.base_url + "/favicon.ico"
        self._log(f"$ GET {favicon}")
        try:
            response = _fetch(favicon, max_body=65536)
            if (response.status == 200 and response.body
                    and "image" in response.header("content-type").lower()):
                digest = hashlib.sha256(response.body).hexdigest()
                self._add(Finding("Favicon hash", "info", favicon,
                                  f"sha256 {digest}",
                                  [f"GET {favicon}", "status: 200",
                                   f"sha256: {digest}"], kind="discovery"))
        except StrikeError:
            pass
        self._log("  extras complete")

    def risk_summary(self) -> tuple[str, int, dict[str, int]]:
        counts = {key: 0 for key in ("critical", "high", "medium", "low", "info")}
        for finding in self.findings:
            counts[finding.severity] = counts.get(finding.severity, 0) + 1
        score = (counts["critical"] * 10 + counts["high"] * 6 +
                 counts["medium"] * 3 + counts["low"])
        if counts["critical"] or score >= 25:
            rating = "CRITICAL"
        elif counts["high"] or score >= 15:
            rating = "HIGH"
        elif counts["medium"] or score >= 8:
            rating = "MEDIUM"
        elif counts["low"]:
            rating = "LOW"
        else:
            rating = "INFO"
        return rating, score, counts

    def _write_report(self) -> None:
        target = self.target
        assert target is not None
        rating, score, severity = self.risk_summary()
        ended = dt.datetime.now()
        elapsed = max(0.0, (self.finished or time.monotonic()) - self.started)
        top = sorted(self.findings, key=lambda row: -_severity_rank(row.severity))[:5]
        lines = [
            f"# Cinder Strike report — {target.base_url}",
            "",
            f"- generated: {ended.isoformat(timespec='seconds')}",
            f"- duration: {elapsed:.0f}s",
            f"- risk: **{rating}** (score {score})",
            f"- findings: {len(self.findings)}",
            "- mode: non-destructive validation",
            "- credential use: operator-initiated only",
            "",
            "## Executive summary",
            "",
            f"The target exposed **{len(self.findings)} finding(s)** across the "
            f"recon, web, exposure and discovery phases. The overall risk rating "
            f"is **{rating}**.",
            "",
        ]
        if top:
            lines += ["Priority findings:", ""]
            for finding in top:
                lines.append(f"- **{finding.severity.upper()}** {finding.title} — "
                             f"`{finding.asset}`")
            lines.append("")
        lines += [
            "## Coverage",
            "",
            "| Phase | Checks |",
            "|---|---|",
            "| Recon | DNS resolution, common TCP ports, target port |",
            "| Web | HTTP status, title, headers, cookies, CORS, CSP, HSTS, TLS certificate, technology |",
            "| Exposure | Admin/login, VCS metadata, environment files, backups, manifests, actuator, API docs |",
            "| Extras | robots.txt, sitemap.xml, security.txt, humans.txt, crossdomain, favicon hash |",
            "| Report | Findings, evidence, graph, Markdown/JSON/HTML |",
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
                f"- category: {finding.category or finding.kind}",
                f"- confidence: {finding.confidence}",
                f"- asset: `{finding.asset}`",
                f"- detail: {finding.detail}",
                "",
                f"**Remediation:** {finding.remediation}",
                "",
                "Evidence:",
                "",
            ]
            lines += [f"- `{row}`" for row in finding.evidence]
            if finding.references:
                lines += ["", "References:", ""]
                lines += [f"- {row}" for row in finding.references]
            lines.append("")
        lines += [
            "## Assets",
            "",
            f"- host: `{target.host}`",
            f"- base URL: `{target.base_url}`",
            f"- target port: {target.port}",
        ]
        port_finding = next((f for f in self.findings
                             if f.title == "Open TCP services"), None)
        if port_finding:
            lines.append("- open ports: " + ", ".join(port_finding.evidence))
        lines += [
            "",
            "## Attack graph",
            "",
            "```text",
            *self.graph_lines(),
            "```",
            "",
            "## Method and limits",
            "",
            "- The port scan is a fixed common-port connect scan, not a full sweep.",
            "- HTTP redirects are not followed automatically.",
            "- TLS certificates are parsed but not trusted by the scanner.",
            "- Exposure bodies are not stored; `.env` and backup findings require manual review.",
            "- This run did not dump credential stores, capture authentication traffic,",
            "  open a remote session, or change target state.",
            "",
            "## Safety note",
            "",
            "Any credential use requires a separate operator decision and explicit",
            "authorization. Findings are evidence, not automatic actions.",
        ]
        self.report_lines = lines
        if self.paths is not None:
            root = self.paths.data / "loot" / "strike"
            root.mkdir(parents=True, exist_ok=True)
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            base = root / f"strike-{stamp}"
            try:
                base.with_suffix(".md").write_text(
                    "\n".join(lines) + "\n", encoding="utf-8")
                base.with_suffix(".json").write_text(
                    json.dumps(self.report_json(), indent=2) + "\n",
                    encoding="utf-8")
                base.with_suffix(".html").write_text(
                    self.report_html(), encoding="utf-8")
                self._log(f"+ report {base.with_suffix('.md')}", "accent")
                self._log(f"+ json   {base.with_suffix('.json')}", "accent")
                self._log(f"+ html   {base.with_suffix('.html')}", "accent")
            except OSError as exc:
                self._log(f"! report: {exc}", "red")

    def report_json(self) -> dict:
        target = self.target
        rating, score, counts = self.risk_summary()
        return {
            "product": "cinder-strike",
            "target": target.base_url if target else "",
            "host": target.host if target else "",
            "generated": dt.datetime.now().isoformat(timespec="seconds"),
            "risk": rating,
            "score": score,
            "counts": counts,
            "findings": [finding.as_dict() for finding in self.findings],
            "graph": self.graph_lines(),
        }

    def report_html(self) -> str:
        target = self.target
        rating, score, counts = self.risk_summary()
        cards = []
        for finding in sorted(self.findings,
                              key=lambda row: -_severity_rank(row.severity)):
            evidence = "".join(
                f"<li><code>{html_escape(row)}</code></li>"
                for row in finding.evidence)
            cards.append(
                f"<article class='finding {html_escape(finding.severity)}'>"
                f"<div class='sev'>{html_escape(finding.severity.upper())}</div>"
                f"<h3>{html_escape(finding.id)} — {html_escape(finding.title)}</h3>"
                f"<p class='asset'>{html_escape(finding.asset)}</p>"
                f"<p>{html_escape(finding.detail)}</p>"
                f"<p><strong>Remediation:</strong> {html_escape(finding.remediation)}</p>"
                f"<ul>{evidence}</ul></article>")
        counts_html = "".join(
            f"<tr><td>{html_escape(key.title())}</td><td>{value}</td></tr>"
            for key, value in counts.items())
        graph = html_escape("\n".join(self.graph_lines()))
        return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Cinder Strike report</title>
<style>
:root{{color-scheme:dark;--bg:#080b0e;--panel:#10161b;--line:#24303a;
--text:#e7eef4;--dim:#8fa0ad;--accent:#38c9b2;--red:#ff4d5f;--amber:#d9a84a}}
body{{margin:0;background:var(--bg);color:var(--text);font:15px/1.55 system-ui,sans-serif}}
main{{max-width:1000px;margin:0 auto;padding:30px 22px 70px}}
h1{{font:800 34px/1 system-ui;letter-spacing:.04em;color:var(--accent);margin:0 0 8px}}
h2{{font:800 14px system-ui;letter-spacing:.14em;color:var(--accent);margin:32px 0 10px;text-transform:uppercase}}
.meta{{color:var(--dim)}}.risk{{font:900 46px/1 system-ui;color:var(--red);margin:18px 0}}
table{{border-collapse:collapse;width:100%;max-width:420px}}td{{padding:6px 10px;border-bottom:1px solid var(--line)}}
.finding{{border:1px solid var(--line);background:var(--panel);padding:16px;margin:12px 0;border-left:4px solid var(--dim)}}
.finding.high,.finding.critical{{border-left-color:var(--red)}}.finding.medium{{border-left-color:var(--amber)}}
.sev{{font:800 10px system-ui;letter-spacing:.14em;color:var(--dim)}}
.asset{{color:var(--dim);word-break:break-all}}code{{color:#ffc4ca}}pre{{background:#070a0d;padding:14px;overflow:auto;border:1px solid var(--line)}}
</style></head><body><main>
<h1>Cinder Strike report</h1>
<p class="meta">{html_escape(target.base_url if target else "")} · {html_escape(dt.datetime.now().isoformat(timespec='seconds'))}</p>
<div class="risk">{html_escape(rating)}</div>
<p>Score {score} · {len(self.findings)} findings · non-destructive validation</p>
<h2>Summary</h2><table>{counts_html}</table>
<h2>Findings</h2>{''.join(cards) or '<p>No findings.</p>'}
<h2>Attack graph</h2><pre>{graph}</pre>
<h2>Limits</h2><p>Port scanning is a fixed common-port connect scan. Redirects are not followed. Exposure bodies are not stored. No credential dumping, authentication capture, remote session or target change was performed.</p>
</main></body></html>"""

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
        rating, score, counts = self.risk_summary()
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
            "risk": rating,
            "score": score,
            "counts": counts,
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
                    str((query.get("token") or [""])[0]).encode("utf-8"),
                    str(token).encode("utf-8"))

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
                if path == "/report.html":
                    self._send(200, strike.report_html().encode(),
                               "text/html; charset=utf-8")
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
#reportlink{margin-left:auto;text-decoration:none;border:1px solid var(--line);
padding:3px 8px}#stats{color:var(--dim);margin-bottom:12px;line-height:1.7}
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
<span class="meta" id="clock"></span><a class="meta" id="reportlink" href="#">REPORT</a></header>
<main><aside><div id="stats"></div><div id="timeline"></div></aside>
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
  document.getElementById('reportlink').href='/report.html?token='+encodeURIComponent(token);
  document.getElementById('stats').innerHTML='<b style="color:var(--red)">'+s.risk+'</b> risk<br>'+s.score+' score<br>'+s.findings.length+' findings';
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
        f"category   {finding.category or finding.kind}",
        f"confidence {finding.confidence}",
        f"asset      {finding.asset}",
        "",
        finding.detail,
        "",
        "# remediation",
        finding.remediation,
        "",
        "# evidence",
    ]
    lines += [f"- {row}" for row in finding.evidence]
    if finding.references:
        lines += ["", "# references"] + [f"- {row}" for row in finding.references]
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
