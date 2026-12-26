"""Crash handling: local redacted report, diagnostics bundle and recovery."""

from __future__ import annotations

import datetime as dt
import json
import os
import platform
import traceback
from pathlib import Path

from .hardware import diagnostics
from .version import __version__


def crash_dir(paths) -> Path:
    root = Path(paths.logs) / "crash"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return root


def crash_reports(paths) -> list[Path]:
    root = Path(paths.logs) / "crash"
    if not root.is_dir():
        return []
    rows = [path for path in root.glob("crash-*.txt") if path.is_file()]
    rows.sort(key=lambda path: path.name, reverse=True)
    return rows


def write_crash_report(paths, exc: BaseException | None = None,
                       app=None, tb_text: str = "") -> Path:
    """Write a redacted crash report and attempt a diagnostics bundle."""
    root = crash_dir(paths)
    now = dt.datetime.now()
    stamp = now.strftime("%Y%m%d-%H%M%S")
    target = root / f"crash-{stamp}.txt"
    suffix = 1
    while target.exists():
        suffix += 1
        target = root / f"crash-{stamp}-{suffix}.txt"
    if not tb_text:
        if exc is not None:
            tb_text = "".join(traceback.format_exception(
                type(exc), exc, exc.__traceback__))
        else:
            tb_text = "no traceback supplied"
    name = type(exc).__name__ if exc is not None else "Crash"
    message = str(exc) if exc is not None else ""
    lines = [
        "# CINDER crash report",
        f"time       {now.isoformat(timespec='seconds')}",
        f"version    {__version__}",
        f"platform   {platform.platform()}",
        f"python     {platform.python_version()}",
        f"error      {name}: {diagnostics.redact_text(message)}",
        "",
        "# traceback (redacted)",
        diagnostics.redact_text(tb_text).rstrip(),
        "",
    ]
    bundle_line = "not collected"
    try:
        bundle = diagnostics.collect(paths, app=app,
                                     log=getattr(app, "log", None))
        bundle_line = str(bundle)
    except Exception as collect_exc:  # noqa: BLE001 - crash path must finish
        bundle_line = "failed: " + diagnostics.redact_text(collect_exc)
    lines += [
        "# diagnostics bundle",
        bundle_line,
        "",
        "API keys, passwords and credential files are redacted.",
    ]
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(target)
    try:
        if getattr(app, "log", None) is not None:
            app.log.event("crash", "report", report=target.name,
                          error=name, detail=diagnostics.redact_text(message)[:160])
    except Exception:  # noqa: BLE001, S110
        pass
    return target


def check_recovery(paths, activity=None, log=None) -> Path | None:
    """Record a recovery activity when a newer crash report exists."""
    reports = crash_reports(paths)
    if not reports:
        return None
    latest = reports[0]
    state_path = Path(paths.logs) / "crash" / "seen.json"
    try:
        seen = json.loads(state_path.read_text(encoding="utf-8"))
        last_name = (str(seen.get("last") or "")
                     if isinstance(seen, dict) else "")
    except (OSError, ValueError):
        last_name = ""
    if latest.name == last_name:
        return None
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = state_path.with_name(f".seen.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"last": latest.name}) + "\n",
                       encoding="utf-8")
        os.replace(tmp, state_path)
    except OSError:
        pass
    if activity is not None:
        try:
            activity.record(
                "Recovered from crash",
                f"{latest.name} · report in logs/crash",
                kind="crash", severity="error")
        except Exception:  # noqa: BLE001, S110
            pass
    if log is not None:
        try:
            log.event("crash", "recovered", report=latest.name)
        except Exception:  # noqa: BLE001, S110
            pass
    return latest
