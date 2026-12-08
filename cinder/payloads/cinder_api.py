"""CINDER payload SDK.

This module is imported by payloads as ``cinder_api``.  It gives a payload a
small, auditable surface: logging, progress, confined file access, scope
checks, and a few network helpers.  Active helpers refuse to transmit unless
the operator explicitly confirmed the run and the target is inside scope.

Environment provided by the runner:
  CINDER_PAYLOAD_ID     current payload id
  CINDER_DRY_RUN        "1" in dry-run
  CINDER_ALLOW_ACTIVE   "1" only after explicit confirmation
  CINDER_SCOPE_JSON     {"enabled": bool, "allow": ["..."]}
  CINDER_SCOPES         signed Hub scopes: radio, net, fs
  CINDER_HUB            "1" for a payload installed from the signed Hub
  CINDER_DATA_DIR       per-payload writable directory
  CINDER_TARGET         JSON target context from a target-aware screen
  CINDER_LOG_FILE       session log path (append-only)
"""

from __future__ import annotations

import datetime as _dt
import ipaddress
import json
import os
import signal
import socket
import ssl
import subprocess
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path


class ScopeError(RuntimeError):
    pass


class ActiveDenied(RuntimeError):
    pass


@dataclass
class CommandResult:
    code: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.code == 0


_stop = False


def _on_signal(signum, frame):
    global _stop
    _stop = True


for _sig in (signal.SIGTERM, signal.SIGINT):
    try:
        signal.signal(_sig, _on_signal)
    except (OSError, ValueError):
        pass


def stop_requested() -> bool:
    return _stop


def payload_id() -> str:
    return os.environ.get("CINDER_PAYLOAD_ID", "unknown")


def target() -> dict:
    """Target context supplied by a target-aware screen (for example Wi-Fi).

    Returns an empty dict when the payload was launched from the generic
    Payloads browser rather than from a scanned target.
    """
    try:
        value = json.loads(os.environ.get("CINDER_TARGET", "{}"))
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def target_value(name: str, default=None):
    """Read one field from :func:`target`."""
    return target().get(name, default)


def dry_run() -> bool:
    return os.environ.get("CINDER_DRY_RUN") == "1"


def allow_active() -> bool:
    return os.environ.get("CINDER_ALLOW_ACTIVE") == "1"


def log(message: str) -> None:
    stamp = _dt.datetime.now().strftime("%H:%M:%S")
    print(f"[{stamp}] {message}", flush=True)


def progress(percent: float, message: str = "") -> None:
    value = max(0.0, min(100.0, float(percent)))
    print(f"@@PROGRESS {value:.0f} {message}", flush=True)


def data_dir() -> Path:
    path = Path(os.environ.get("CINDER_DATA_DIR", "/tmp/cinder-payload"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def scopes() -> list[str]:
    """Scopes granted by a signed Hub install (empty for local payloads)."""
    raw = os.environ.get("CINDER_SCOPES")
    if raw is None:
        return []
    try:
        value = json.loads(raw)
    except ValueError:
        return []
    return [str(item) for item in value] if isinstance(value, list) else []


def hub_managed() -> bool:
    """True when the runner enforces signed Hub scopes."""
    return os.environ.get("CINDER_SCOPES") is not None


def require_scope_kind(kind: str) -> None:
    """Raise when a Hub payload tries a helper outside its granted scopes."""
    if not hub_managed():
        return
    if kind not in scopes():
        raise ScopeError(f"payload scope '{kind}' was not granted by the Hub")


def write_text(name: str, text: str) -> Path:
    require_scope_kind("fs")
    target = _confined(name)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    log(f"wrote {target}")
    return target


def read_text(name: str) -> str:
    require_scope_kind("fs")
    return _confined(name).read_text(encoding="utf-8")


def _confined(name: str) -> Path:
    base = data_dir().resolve()
    target = (base / name).resolve()
    if base not in target.parents and target != base:
        raise ValueError("path escapes the payload data directory")
    return target


def _scope() -> tuple[bool, list[str]]:
    try:
        raw = json.loads(os.environ.get("CINDER_SCOPE_JSON", "{}"))
    except ValueError:
        return True, []
    return bool(raw.get("enabled", True)), [str(a) for a in raw.get("allow", [])]


def scope_check(target: str) -> bool:
    enabled, allow = _scope()
    if not enabled:
        return True
    try:
        ip = ipaddress.ip_address(target)
    except ValueError:
        ip = None
    if ip is not None:
        for entry in allow:
            try:
                if ip.version == ipaddress.ip_network(entry, strict=False).version and \
                        ip in ipaddress.ip_network(entry, strict=False):
                    return True
            except ValueError:
                continue
        return False
    try:
        infos = socket.getaddrinfo(target, None, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    for info in infos:
        if scope_check(info[4][0]):
            return True
    return False


def require_scope(target: str) -> None:
    if not scope_check(target):
        raise ScopeError(f"{target} is outside the configured scope")


def require_active(target: str | None = None) -> None:
    if dry_run():
        raise ActiveDenied("dry-run: active operation blocked")
    if not allow_active():
        raise ActiveDenied("active operations were not confirmed by the operator")
    if target is not None:
        require_scope(target)


def run(argv: list[str], timeout: float = 10.0, active: bool = False,
        target: str | None = None, check: bool = False,
        scope: str | None = None) -> CommandResult:
    """Run a local command without a shell.

    ``active=True`` treats the command as transmitting and applies the same
    dry-run and confirmation policy as the network helpers.  Hub payloads can
    declare ``scope`` (radio, net or fs) so a command is checked against the
    signed grant.
    """
    if _stop:
        raise ActiveDenied("payload stop requested")
    if scope is not None:
        require_scope_kind(scope)
    if active:
        require_active(target)
        log("$ " + " ".join(argv))
    else:
        log("$ " + " ".join(argv))
    if dry_run():
        return CommandResult(0, "", "[dry-run] command not executed")
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                              errors="replace", check=False)
    except FileNotFoundError:
        return CommandResult(127, "", f"{argv[0]}: not found")
    except subprocess.TimeoutExpired:
        return CommandResult(124, "", f"timed out after {timeout:.0f}s")
    except OSError as exc:
        return CommandResult(126, "", str(exc))
    if check and proc.returncode != 0:
        raise RuntimeError(f"{argv[0]} exited {proc.returncode}: {proc.stderr.strip()}")
    return CommandResult(proc.returncode, proc.stdout, proc.stderr)


def http_get(url: str, timeout: float = 10.0, max_bytes: int = 65536,
             headers: dict[str, str] | None = None) -> tuple[int, str]:
    require_scope_kind("net")
    host = urllib.parse.urlparse(url).hostname or ""
    require_active(host)
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "CINDER/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as response:  # noqa: S310 - scoped
        body = response.read(max_bytes)
        return response.status, body.decode("utf-8", "replace")


def tcp_connect(host: str, port: int, timeout: float = 4.0) -> tuple[bool, str]:
    require_scope_kind("net")
    require_active(host)
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, f"{host}:{port} connected"
    except OSError as exc:
        return False, str(exc)


def tls_expiry(host: str, port: int = 443, timeout: float = 8.0) -> dict:
    require_scope_kind("net")
    require_active(host)
    context = ssl.create_default_context()
    with socket.create_connection((host, port), timeout=timeout) as sock:
        with context.wrap_socket(sock, server_hostname=host) as tls:
            cert = tls.getpeercert()
    not_after = cert.get("notAfter", "")
    expires = _dt.datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z")
    days = (expires - _dt.datetime.utcnow()).days
    return {"host": host, "not_after": not_after, "days": days,
            "subject": dict(x[0] for x in cert.get("subject", []))}


def wifi_networks() -> list[dict]:
    """Cached scan only, including a recent live scan snapshot.

    No probe requests are sent by this helper.  Reading the shared live cache
    means a scan started from Wi-Fi Recon is visible to payloads even when
    NetworkManager's own list is empty.
    """
    require_scope_kind("radio")
    try:
        from cinder.hardware import wifi as _wifi
        networks = _wifi.cached_networks()
    except Exception:
        return []
    return [
        {"in_use": net.in_use, "ssid": net.ssid, "bssid": net.bssid,
         "signal": net.signal, "channel": net.channel, "security": net.security}
        for net in networks
    ]


def bluetooth_devices() -> list[dict]:
    require_scope_kind("radio")
    result = run(["bluetoothctl", "devices"], timeout=5)
    rows = []
    for line in result.stdout.splitlines():
        parts = line.split(" ", 2)
        if len(parts) == 3 and parts[0] == "Device":
            rows.append({"address": parts[1], "name": parts[2]})
    return rows


def sleep(seconds: float) -> None:
    end = time.monotonic() + max(0.0, seconds)
    while time.monotonic() < end and not _stop:
        time.sleep(min(0.1, end - time.monotonic()))


def finish(code: int = 0) -> int:
    progress(100, "complete")
    log("payload finished")
    return code
