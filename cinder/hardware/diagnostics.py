"""Redacted diagnostics bundle for troubleshooting.

Builds a local ZIP containing versions, toolchain status, capabilities, system
health, radio/upload/wardrive state and redacted tails of recent session logs.
Credentials and API keys are never included.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import platform
import re
import tempfile
import zipfile
from dataclasses import asdict
from pathlib import Path

from ..version import BUILD_DATE, CODENAME, __version__

HEX64_RE = re.compile(r"\b[0-9a-fA-F]{64}\b")
SECRET_KV_RE = re.compile(
    r"""(?ix)(["']?)\b(password|passwd|pass|passphrase|psk|token|secret|"""
    r"""creds?|credential|api[_-]?key|key|authorization|webui_password_hash)"""
    r"""\b\1(\s*[:=]\s*)("(?:\\.|[^"\\])*"|'[^']*'|[^\s,;]+)""")
SECRET_SPACE_RE = re.compile(
    r"""(?ix)\b(password|passwd|passphrase|psk|token|secret|api[_-]?key|"""
    r"""creds?|credential)\s+("(?:\\.|[^"\\])*"|'[^']*'|[A-Za-z0-9._~+/=-]{6,})""")
KEY_FOUND_RE = re.compile(
    r"""(?i)\b(key)\b(\s+found\s*[:=]\s*)([^\s,;]+)""")
AUTH_SCHEME_RE = re.compile(
    r"(?i)\b(authorization\s*[:=]\s*)(basic|digest|bearer|token)\s+"
    r"[A-Za-z0-9._~+/=-]+")
BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
URL_USERINFO_RE = re.compile(r"(?i)\b(https?://)([^/@\s:]+):([^/@\s]+)@")
WEBHOOK_RE = re.compile(
    r"(?i)(https?://(?:discord|discordapp)\.com/api/webhooks/)\S+")
SENSITIVE_KEYS = ("password", "passwd", "secret", "token", "api_key",
                  "api-key", "apikey", "authorization", "credential", "hash")


def redact_text(text) -> str:
    value = str(text or "")
    value = HEX64_RE.sub("<redacted-64hex>", value)
    value = BEARER_RE.sub("Bearer <redacted>", value)
    value = AUTH_SCHEME_RE.sub(lambda m: f"{m.group(1)}<redacted>", value)
    value = URL_USERINFO_RE.sub(lambda m: f"{m.group(1)}<redacted>@", value)
    value = WEBHOOK_RE.sub(lambda m: m.group(1) + "<redacted>", value)
    value = KEY_FOUND_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}<redacted>",
                             value)
    value = SECRET_KV_RE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(1)}{m.group(3)}"
                  "<redacted>", value)
    value = SECRET_SPACE_RE.sub(
        lambda m: f"{m.group(1)} <redacted>", value)
    return value


def _sensitive_key(key: str) -> bool:
    lower = str(key or "").lower()
    return any(token in lower for token in SENSITIVE_KEYS)


def redact_obj(value):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if _sensitive_key(key) and not isinstance(item, bool):
                out[str(key)] = "<redacted>"
            else:
                out[str(key)] = redact_obj(item)
        return out
    if isinstance(value, (list, tuple)):
        return [redact_obj(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def _dump(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _tail_lines(path: Path, max_lines: int = 250,
                max_bytes: int = 128 * 1024) -> str:
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - max_bytes))
            data = handle.read()
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()[-max_lines:]
    return "\n".join(lines)


def _system_snapshot(paths) -> dict:
    out: dict = {
        "time": dt.datetime.now().isoformat(timespec="seconds"),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "pid": os.getpid(),
        "uptime": "",
        "memory": {},
        "disk": {},
        "battery": {},
        "temperature_c": None,
        "throttled": "",
        "version": __version__,
    }
    try:
        from . import health
        snap = health.snapshot(paths)
        out["uptime"] = snap.get("uptime", "")
        out["memory"] = {"total": snap.get("memory_total"),
                         "available": snap.get("memory_available")}
        out["disk"] = snap.get("disk") or {}
        out["battery"] = snap.get("battery") or {}
        out["temperature_c"] = snap.get("temp_c")
        out["throttled"] = snap.get("throttled", "")
    except Exception as exc:  # noqa: BLE001 - diagnostics must still bundle
        out["health_error"] = redact_text(exc)
    return out


def _tool_snapshot() -> dict:
    data: dict = {"compatibility": {}, "tools": []}
    try:
        from . import hctools
        comp = hctools.compatibility()
        data["compatibility"] = {
            "summary": comp.get("summary", ""),
            "ok": comp.get("ok"),
            "warnings": list(comp.get("warnings") or []),
            "ft_hash_supported": comp.get("ft_hash_supported"),
        }
    except Exception as exc:  # noqa: BLE001
        data["compatibility"] = {"error": redact_text(exc)}
    try:
        from . import toolchain
        for row in toolchain.scan_statuses():
            data["tools"].append({
                "key": row.key, "name": row.name, "group": row.group,
                "package": row.package, "present": row.present,
                "version": row.version_text, "status": row.status,
                "minimum": row.minimum_text, "purpose": row.purpose,
            })
    except Exception as exc:  # noqa: BLE001
        data["tools_error"] = redact_text(exc)
    return data


def _capability_snapshot(app) -> list[dict]:
    rows = []
    if app is None:
        return rows
    for key, cap in sorted(getattr(app, "caps", {}).items()):
        rows.append({
            "key": key, "label": getattr(cap, "label", key),
            "status": getattr(cap, "status", ""),
            "detail": getattr(cap, "detail", ""),
            "tools": list(getattr(cap, "tools", []) or []),
        })
    return rows


def _radio_snapshot(paths) -> dict:
    data: dict = {"adapters": [], "radio": [], "bluetooth": []}
    try:
        from . import radio
        data["adapters"] = radio.interface_rows()
        data["radio"] = radio.status_lines(data_root=paths.data)
    except Exception as exc:  # noqa: BLE001
        data["radio_error"] = redact_text(exc)
    try:
        from . import bluetooth
        data["bluetooth"] = bluetooth.posture_lines(paths)
    except Exception as exc:  # noqa: BLE001
        data["bluetooth_error"] = redact_text(exc)
    return redact_obj(data)


def _upload_snapshot(paths, app=None) -> dict:
    from . import upload_queue, wardrive
    keys = wardrive.upload_key_status(paths)
    ledger = wardrive.load_upload_ledger(paths)
    queue = upload_queue.load(paths)
    files = []
    queue_map = {str(row.get("file")): row for row in queue}
    for path in wardrive.files(paths):
        try:
            stat = path.stat()
        except OSError:
            continue
        state = wardrive.upload_state(
            paths, path.name, queue_row=queue_map.get(path.name),
            ledger=ledger)
        files.append({
            "name": path.name, "size": stat.st_size, "mtime": stat.st_mtime,
            "upload": state,
        })
    settings = {}
    try:
        from ..config import load_settings
        loaded = (getattr(app, "settings", None) if app is not None
                  else None) or load_settings(paths)
        settings = {
            "wardrive_auto_upload": loaded.wardrive_auto_upload,
            "wardrive_retention_days": loaded.wardrive_retention_days,
            "wardrive_storage_cap_mb": loaded.wardrive_storage_cap_mb,
            "wardrive_monitor": loaded.wardrive_monitor,
            "wardrive_wait_fix": loaded.wardrive_wait_fix,
            "wardrive_auto_gpsd": loaded.wardrive_auto_gpsd,
        }
    except Exception:  # noqa: BLE001
        settings = {}
    return redact_obj({
        "keys": {
            "wigle_set": bool(keys.get("wigle")),
            "wdgwars_set": bool(keys.get("wdgwars")),
            "wdgwars_valid": bool(keys.get("wdgwars_valid")),
        },
        "settings": settings,
        "files": files,
        "ledger": ledger,
        "queue": queue,
    })


def _settings_snapshot(paths, app=None) -> dict:
    try:
        from ..config import load_settings
        loaded = (getattr(app, "settings", None) if app is not None
                  else None) or load_settings(paths)
        raw = asdict(loaded)
    except Exception:  # noqa: BLE001
        raw = {}
    # Scope list and URLs are useful; passwords/hashes are redacted by key.
    return redact_obj(raw)


def _logs_snapshot(paths) -> tuple[dict, str]:
    log_dir = Path(paths.logs)
    texts = []
    manifest = {"directory": str(log_dir), "files": []}
    try:
        candidates = sorted(
            [path for path in log_dir.glob("*") if path.is_file()],
            key=lambda path: path.stat().st_mtime, reverse=True)[:4]
    except OSError:
        candidates = []
    for path in candidates:
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        manifest["files"].append({"name": path.name, "size": size})
        tail = _tail_lines(path)
        texts.append(f"===== {path.name} (tail) =====\n{redact_text(tail)}\n")
    return manifest, "\n".join(texts)


def collect(paths, app=None, log=None) -> Path:
    """Create a redacted diagnostics ZIP under loot/diagnostics."""
    root = Path(paths.data) / "loot" / "diagnostics"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    target = root / f"cinder-diagnostics-{stamp}.zip"
    suffix = 1
    while target.exists():
        suffix += 1
        target = root / f"cinder-diagnostics-{stamp}-{suffix}.zip"
    manifest = {
        "product": "cinder",
        "version": __version__,
        "codename": CODENAME,
        "build_date": BUILD_DATE,
        "created": dt.datetime.now().isoformat(timespec="seconds"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "redaction": ("Wi-Fi/API keys, passwords, tokens, 64-hex secrets and "
                      "Authorization values are redacted; credential files are "
                      "not included."),
    }
    logs_manifest, logs_text = _logs_snapshot(paths)
    payloads = {
        "manifest.json": redact_obj(manifest),
        "system.json": redact_obj(_system_snapshot(paths)),
        "tools.json": redact_obj(_tool_snapshot()),
        "capabilities.json": redact_obj(_capability_snapshot(app)),
        "radios.json": _radio_snapshot(paths),
        "uploads.json": _upload_snapshot(paths, app),
        "settings.json": _settings_snapshot(paths, app),
        "logs-manifest.json": redact_obj(logs_manifest),
    }
    try:
        activity = []
        if app is not None and getattr(app, "activity", None) is not None:
            activity = [
                {"ts": item.ts, "kind": item.kind, "title": item.title,
                 "detail": item.detail, "message": item.message,
                 "severity": item.severity}
                for item in app.activity.recent(60)
            ]
        payloads["activity.json"] = redact_obj(activity)
    except Exception:  # noqa: BLE001
        payloads["activity.json"] = []
    fd, tmp_name = tempfile.mkstemp(prefix=".diagnostics-", suffix=".tmp",
                                    dir=str(root))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED,
                             compresslevel=6) as archive:
            for name, data in payloads.items():
                archive.writestr(name, json.dumps(data, indent=2) + "\n")
            archive.writestr("logs.txt", redact_text(logs_text) + "\n")
            archive.writestr("README.txt", (
                "CINDER diagnostics bundle\n"
                f"version: {__version__}\n"
                "This archive is redacted: API keys, tokens, passwords and "
                "credential files are not included.\n"
                "Contents: manifest, system health, tool versions, "
                "capabilities, radio state, upload ledger/queue, settings, "
                "recent activity and session log tails.\n"))
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, target)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    if log is not None:
        with contextlib.suppress(Exception):
            log.event("diagnostics", "export", ok=True, file=target.name)
    return target
