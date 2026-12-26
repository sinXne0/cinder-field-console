"""Mission workspace and exportable evidence report."""

from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import math
import os
import tempfile
import time
import zipfile
from pathlib import Path

from ..version import __version__
from . import diagnostics, wardrive, wardrive_tools

MISSION_FILE = "mission.json"


def mission_dir(paths) -> Path:
    root = Path(paths.data) / "missions"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return root


def mission_path(paths) -> Path:
    return mission_dir(paths) / MISSION_FILE


MAX_TIMESTAMP = 253402300799  # 9999-12-31 UTC


def _safe_float(value, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number) or number <= 0 or number > MAX_TIMESTAMP:
        return default
    return number


def format_timestamp(value, fmt: str = "%Y-%m-%d %H:%M",
                     default: str = "-") -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number) or number <= 0 or number > MAX_TIMESTAMP:
        return default
    try:
        return dt.datetime.fromtimestamp(number).strftime(fmt)
    except (OverflowError, OSError, ValueError):
        return default


def _safe_notes(value) -> list[dict]:
    if not isinstance(value, list):
        return []
    rows: list[dict] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "")
        if not text:
            continue
        rows.append({"ts": _safe_float(item.get("ts"), 0.0),
                     "text": diagnostics.redact_text(text)[:400]})
    return rows


def load(paths) -> dict:
    try:
        data = json.loads(mission_path(paths).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {
        "name": str(data.get("name") or "")[:80],
        "client": str(data.get("client") or "")[:80],
        "note": str(data.get("note") or "")[:400],
        "active": bool(data.get("active", False)),
        "started": _safe_float(data.get("started")),
        "stopped": _safe_float(data.get("stopped")),
        "notes": _safe_notes(data.get("notes")),
    }


def save(paths, data: dict) -> Path:
    target = mission_path(paths)
    fd, name = tempfile.mkstemp(prefix=".mission-", suffix=".tmp",
                                dir=str(target.parent))
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, indent=2) + "\n")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, target)
        tmp = None
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
    return target


def start(paths, name: str = "", client: str = "") -> dict:
    data = load(paths)
    data["name"] = str(name or data.get("name") or "").strip()[:80] or dt.datetime.now().strftime(
        "Mission %Y-%m-%d %H:%M")
    data["client"] = str(client or "").strip()[:80]
    data["started"] = time.time()
    data["stopped"] = 0.0
    data["active"] = True
    data["notes"] = []
    data["note"] = ""
    save(paths, data)
    return data


def stop(paths) -> dict:
    data = load(paths)
    if data.get("active"):
        data["active"] = False
        data["stopped"] = time.time()
        save(paths, data)
    return data


def set_note(paths, note: str) -> dict:
    data = load(paths)
    data["note"] = str(note or "")[:400]
    save(paths, data)
    return data


def add_note(paths, note: str) -> dict:
    text = str(note or "").strip()[:400]
    if not text:
        return load(paths)
    data = load(paths)
    data.setdefault("notes", []).append(
        {"ts": time.time(), "text": diagnostics.redact_text(text)})
    save(paths, data)
    return data


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def build_context(paths, app=None) -> dict:
    mission = load(paths)
    started = mission.get("started") or 0.0
    events = []
    if app is not None and getattr(app, "activity", None) is not None:
        try:
            for item in app.activity.recent(500):
                if started and item.ts < started:
                    continue
                if mission.get("stopped") and item.ts > mission["stopped"]:
                    continue
                events.append({
                    "ts": item.ts, "kind": item.kind, "title": item.title,
                    "detail": diagnostics.redact_text(item.detail),
                    "message": item.message, "severity": item.severity,
                })
        except Exception:  # noqa: BLE001
            events = []
    events.sort(key=lambda row: row.get("ts", 0.0))
    ledger = wardrive.load_upload_ledger(paths)
    wardrive_rows = []
    for path in wardrive.files(paths):
        try:
            stat = path.stat()
        except OSError:
            continue
        state = wardrive.upload_state(paths, path.name, ledger=ledger)
        info = wardrive_tools.summarize(path)
        wardrive_rows.append({
            "name": path.name, "size": stat.st_size,
            "rows": info.get("rows", 0), "wifi": info.get("wifi", 0),
            "ble": info.get("ble", 0), "upload": state,
        })
    loot_index = []
    try:
        from . import loot
        for row in loot.files(paths, limit=500):
            loot_index.append({
                "rel": row.rel, "size": row.size, "mtime": row.mtime,
                "sha256": _hash_file(row.path),
            })
    except Exception:  # noqa: BLE001, S110
        pass
    context = diagnostics.redact_obj({
        "mission": mission,
        "generated": dt.datetime.now().isoformat(timespec="seconds"),
        "version": __version__,
        "timeline": events,
        "wardrive": wardrive_rows,
    })
    # Loot SHA-256 hashes are evidence, not secrets: keep them intact while
    # redacting the human-readable paths.
    context["loot"] = [{
        "rel": diagnostics.redact_text(row.get("rel", "")),
        "size": int(row.get("size") or 0),
        "mtime": float(row.get("mtime") or 0.0),
        "sha256": str(row.get("sha256") or ""),
    } for row in loot_index]
    return context


def _markdown(ctx: dict) -> str:
    m = ctx["mission"]
    started = m.get("started")
    lines = [
        f"# Cinder field report — {m.get('name') or 'Untitled mission'}",
        "",
        f"- Generated: {ctx['generated']}",
        f"- Cinder: {ctx['version']}",
        f"- Client/case: {m.get('client') or '-'}",
        f"- Started: {format_timestamp(started, '%Y-%m-%dT%H:%M:%S', '-')}",
        f"- Stopped: {format_timestamp(m.get('stopped'), '%Y-%m-%dT%H:%M:%S', 'active')}",
        "",
        "## Notes",
        m.get("note") or "(none)",
        "",
    ]
    for note in m.get("notes") or []:
        ts = format_timestamp(note.get("ts"), "%Y-%m-%d %H:%M:%S", "")
        lines.append(f"- {ts} {note.get('text', '')}")
    lines += ["", f"## Activity timeline ({len(ctx['timeline'])} events)", ""]
    for event in ctx["timeline"]:
        ts = format_timestamp(event.get("ts", 0), "%Y-%m-%d %H:%M:%S", "?")
        detail = f" — {event.get('detail')}" if event.get("detail") else ""
        lines.append(f"- {ts} [{event.get('severity', 'info')}] **{event.get('title', '')}**{detail}")
    lines += ["", f"## Wardrive files ({len(ctx['wardrive'])})", ""]
    for row in ctx["wardrive"]:
        up = row.get("upload") or {}
        state = ("uploaded" if up.get("complete") else
                 "partial" if up.get("partial") else
                 "queued" if up.get("queued") else "not uploaded")
        lines.append(f"- {row['name']} · {wardrive_tools.wardrive_size(row['size'])} · "
                     f"{row.get('rows', 0)} rows · {state}")
    lines += ["", f"## Loot index ({len(ctx['loot'])} files)", ""]
    for row in ctx["loot"]:
        lines.append(f"- {row['rel']} · {row['size']} bytes · `{row.get('sha256', '')[:16]}`")
    lines += ["", "## Redaction",
              "Secrets are redacted; API keys, passwords and credential files are excluded."]
    return "\n".join(lines) + "\n"


def _html(ctx: dict, markdown: str) -> str:
    escaped = html.escape(markdown)
    return ("<!doctype html><html><head><meta charset='utf-8'>"
            "<title>Cinder report</title><style>"
            "body{background:#0d0f12;color:#eef2ee;font:14px system-ui;padding:24px}"
            "pre{white-space:pre-wrap;background:#15191d;border:1px solid #2a333a;"
            "border-radius:8px;padding:16px}</style></head><body>"
            "<h1>Cinder field report</h1><pre>" + escaped + "</pre></body></html>")


def export_report(paths, app=None, log=None) -> tuple[Path | None, str]:
    ctx = build_context(paths, app)
    root = Path(paths.data) / "loot" / "reports"
    try:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(root, 0o700)
        except OSError:
            pass
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        target = root / f"mission-report-{stamp}.zip"
        suffix = 1
        while target.exists():
            suffix += 1
            target = root / f"mission-report-{stamp}-{suffix}.zip"
        markdown = _markdown(ctx)
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED,
                             compresslevel=6) as archive:
            archive.writestr("report.md", markdown)
            archive.writestr("report.html", _html(ctx, markdown))
            archive.writestr("manifest.json", json.dumps(ctx, indent=2) + "\n")
            archive.writestr("timeline.json",
                             json.dumps(ctx["timeline"], indent=2) + "\n")
            archive.writestr("loot-index.json",
                             json.dumps(ctx["loot"], indent=2) + "\n")
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    except OSError as exc:
        return None, str(exc)
    if log is not None:
        try:
            log.event("mission", "export", ok=True, file=target.name)
        except Exception:  # noqa: BLE001, S110
            pass
    return target, f"report saved: {target.name}"
