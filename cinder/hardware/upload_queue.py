"""Persistent retry queue for WiGLE + WDGWars uploads.

Wardriving usually happens away from Wi-Fi.  A failed upload stays in this
local queue and is retried when network access returns; each service is
tracked independently so a later retry does not resend a file to the service
that already accepted it.
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
from pathlib import Path

from . import wardrive

QUEUE_NAME = "upload-queue.json"


def queue_path(paths) -> Path:
    return wardrive.wardrive_dir(paths) / QUEUE_NAME


def load(paths) -> list[dict]:
    try:
        raw = json.loads(queue_path(paths).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = raw.get("items") if isinstance(raw, dict) else raw
    if not isinstance(rows, list):
        return []
    return [dict(row) for row in rows
            if isinstance(row, dict) and row.get("file")]


def save(paths, items: list[dict]) -> None:
    target = queue_path(paths)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps({"schema": 1, "items": items}, indent=2) + "\n",
                       encoding="utf-8")
        os.replace(tmp, target)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    except OSError:
        pass


def enqueue(paths, file_name: str) -> dict | None:
    name = str(file_name or "").strip()
    if not name:
        return None
    items = load(paths)
    for item in items:
        if item.get("file") == name:
            return item
    item = {
        "file": name, "added": time.time(), "attempts": 0,
        "wigle_ok": False, "wdg_ok": False,
        "wigle_msg": "", "wdg_msg": "", "last_ts": 0.0,
    }
    items.append(item)
    save(paths, items)
    return item


def remove(paths, file_name: str) -> bool:
    items = load(paths)
    kept = [item for item in items if item.get("file") != file_name]
    if len(kept) == len(items):
        return False
    save(paths, kept)
    return True


def pending_count(paths) -> int:
    return len(load(paths))


def online(timeout: float = 2.0) -> bool:
    for host in ("api.wigle.net", "wdgwars.pl"):
        try:
            with socket.create_connection((host, 443), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def _summary_results(message: str) -> dict[str, tuple[bool, str]]:
    """Parse upload_both summary lines into per-service (ok, message)."""
    parsed: dict[str, tuple[bool, str]] = {}
    for line in str(message or "").splitlines():
        line = line.strip()
        if ":" not in line:
            continue
        service, rest = line.split(":", 1)
        service = service.strip().lower()
        if service not in ("wigle", "wdgwars"):
            continue
        rest = rest.strip()
        if rest.startswith("OK"):
            ok = True
        elif rest.startswith("FAIL"):
            ok = False
        else:
            continue
        detail = rest.split("—", 1)[1].strip() if "—" in rest else rest
        parsed[service] = (ok, detail[:180])
    return parsed


def record_upload(paths, target, ok: bool, message: str) -> bool:
    """Update the retry queue after a manual upload; return True if queued."""
    name = str(getattr(target, "name", "") or "")
    if not name:
        return False
    if ok and wardrive.upload_succeeded(message):
        remove(paths, name)
        return False
    try:
        has_obs = wardrive.has_observations(target)
    except OSError:
        has_obs = False
    if not has_obs:
        return False
    enqueue(paths, name)
    parsed = _summary_results(message)
    if parsed:
        items = load(paths)
        changed = False
        for item in items:
            if item.get("file") != name:
                continue
            if "wigle" in parsed:
                item["wigle_ok"], item["wigle_msg"] = parsed["wigle"]
                changed = True
            if "wdgwars" in parsed:
                item["wdg_ok"], item["wdg_msg"] = parsed["wdgwars"]
                changed = True
        if changed:
            save(paths, items)
    return True


def process_item(paths, item: dict, job=None,
                 force: bool = True) -> tuple[str, bool, str]:
    if not force:
        attempts = int(item.get("attempts") or 0)
        last = float(item.get("last_ts") or 0.0)
        wait = min(300.0, 30.0 * max(1, attempts))
        if attempts and time.time() - last < wait:
            return "pending", False, "waiting for retry backoff"
    target = wardrive.find_file(paths, str(item.get("file") or ""))
    if target is None:
        return "missing", False, "file no longer exists"
    if not wardrive.has_observations(target):
        return "empty", False, "CSV has no observations"
    all_ok = True
    keys = wardrive.upload_key_status(paths)
    if not item.get("wigle_ok"):
        ok, message = wardrive.upload(paths, target, job)
        if not ok and wardrive.is_duplicate_response(message):
            ok, message = True, "already uploaded (duplicate skipped)"
        item["wigle_ok"] = bool(ok)
        item["wigle_msg"] = str(message)[:180]
        wardrive.record_upload_result(paths, target, "wigle", ok, message,
                                      attempted=keys["wigle"])
        if not ok:
            all_ok = False
    if not item.get("wdg_ok"):
        ok, message = wardrive.upload_wdgwars(paths, target, job)
        if not ok and wardrive.is_duplicate_response(message):
            ok, message = True, "already uploaded (duplicate skipped)"
        attempted = bool(keys["wdgwars"] and keys["wdgwars_valid"])
        if not ok and "needs a CSV with Wi-Fi rows" in str(message):
            item["wdg_ok"] = True
            item["wdg_skip"] = True
            item["wdg_msg"] = str(message)[:180]
            ok = True
        else:
            item["wdg_ok"] = bool(ok)
            item["wdg_msg"] = str(message)[:180]
            if not ok:
                all_ok = False
        wardrive.record_upload_result(paths, target, "wdgwars", ok, message,
                                      attempted=attempted)
    item["attempts"] = int(item.get("attempts") or 0) + 1
    item["last_ts"] = time.time()
    summary = (f"WiGLE {'OK' if item.get('wigle_ok') else 'FAIL'} · "
               f"WDGWars {'OK' if item.get('wdg_ok') else 'FAIL'}")
    return ("done" if all_ok else "pending"), all_ok, summary


def process_pending(paths, job=None, log=None, log_results: bool = False,
                    force: bool = True) -> list[dict]:
    items = load(paths)
    remaining: list[dict] = []
    results: list[dict] = []
    for item in items:
        state, ok, message = process_item(paths, item, job, force=force)
        item["state"] = state
        item["summary"] = message
        results.append(dict(item))
        if state == "pending":
            remaining.append(item)
        elif log is not None and (log_results or state in ("missing", "empty")):
            log.event("nightrider", "upload", file=item.get("file", ""),
                      ok=ok, detail=message[:160])
    if items:
        save(paths, remaining)
    return results


def _auto_upload_item(paths, file_name: str, log=None) -> None:
    items = load(paths)
    item = next((row for row in items if row.get("file") == file_name), None)
    if item is None:
        return
    try:
        state, ok, message = process_item(paths, item, force=True)
    except Exception as exc:  # noqa: BLE001 - background worker boundary
        state, ok, message = "pending", False, str(exc)
    if state == "done":
        remove(paths, file_name)
    else:
        current = load(paths)
        for row in current:
            if row.get("file") == file_name:
                row.update(item)
                break
        save(paths, current)
    if log is not None:
        log.event("wardrive", "upload", file=file_name, ok=ok,
                  detail=str(message)[:160])


def auto_queue_on_stop(paths, file_name: str, settings, log=None) -> str:
    """Queue a completed recording on stop and auto-upload if ready."""
    if not getattr(settings, "wardrive_auto_upload", False):
        return "disabled"
    target = wardrive.find_file(paths, str(file_name or ""))
    if target is None:
        return "missing"
    keys = wardrive.upload_key_status(paths)
    if not keys["wigle"] and not (keys["wdgwars"] and keys["wdgwars_valid"]):
        return "no keys"
    if enqueue(paths, target.name) is None:
        return "missing"
    ready, reason = wardrive.auto_upload_ready(settings)
    if not ready:
        if log is not None:
            log.event("wardrive", "queued", file=target.name, detail=reason)
        return f"queued ({reason})"
    threading.Thread(
        target=_auto_upload_item, args=(paths, target.name, log),
        name="cinder-auto-upload", daemon=True).start()
    return "started"


def run_retention_if_configured(paths, log=None):
    try:
        from ..config import load_settings
        if not hasattr(paths, "settings"):
            return None
        settings = load_settings(paths)
        if not (getattr(settings, "wardrive_retention_days", 0)
                or getattr(settings, "wardrive_storage_cap_mb", 0)):
            return None
        return wardrive.apply_retention(paths, settings, log=log)
    except Exception:  # noqa: BLE001 - background maintenance
        return None


def worker_loop(paths, log=None, stop_event: threading.Event | None = None,
                interval: float = 30.0) -> None:
    stop = stop_event or threading.Event()
    while not stop.wait(interval):
        try:
            run_retention_if_configured(paths, log)
            try:
                from ..config import load_settings
                from . import update
                settings = load_settings(paths)
                if getattr(settings, "ota_apply_on_charge", False):
                    update.auto_apply_if_ready(paths, settings, log=log)
            except Exception:  # noqa: BLE001 - optional OTA housekeeping
                pass
            if not load(paths):
                continue
            if not online():
                continue
            process_pending(paths, log=log, log_results=True, force=False)
        except Exception:
            continue


def start_worker(paths, log=None, stop_event: threading.Event | None = None):
    stop = stop_event or threading.Event()
    thread = threading.Thread(
        target=worker_loop, args=(paths, log, stop), name="cinder-upload-queue",
        daemon=True)
    thread.start()
    return stop, thread
