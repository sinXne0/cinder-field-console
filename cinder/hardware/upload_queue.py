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
import tempfile
import threading
import time
from pathlib import Path

from . import wardrive

QUEUE_NAME = "upload-queue.json"
_LOCK = threading.RLock()
_BATCH = threading.Lock()
_STATE_KEYS = (
    "wigle_ok", "wdg_ok", "wigle_msg", "wdg_msg", "wigle_skip", "wdg_skip",
    "attempts", "last_ts",
)


def queue_path(paths) -> Path:
    return wardrive.wardrive_dir(paths) / QUEUE_NAME


def _read_locked(paths) -> list[dict]:
    try:
        raw = json.loads(queue_path(paths).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = raw.get("items") if isinstance(raw, dict) else raw
    if not isinstance(rows, list):
        return []
    return [dict(row) for row in rows
            if isinstance(row, dict) and row.get("file")]


def _write_locked(paths, items: list[dict]) -> bool:
    target = queue_path(paths)
    tmp: str | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(prefix=".upload-queue-", suffix=".tmp",
                                   dir=str(target.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"schema": 1, "items": items}, indent=2)
                         + "\n")
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, target)
        tmp = None
        return True
    except OSError:
        return False
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def load(paths) -> list[dict]:
    with _LOCK:
        return _read_locked(paths)


def save(paths, items: list[dict]) -> bool:
    with _LOCK:
        return _write_locked(paths, items)


def enqueue(paths, file_name: str) -> dict | None:
    name = str(file_name or "").strip()
    if not name:
        return None
    with _LOCK:
        items = _read_locked(paths)
        for item in items:
            if item.get("file") == name:
                return item
        item = {
            "file": name, "added": time.time(), "attempts": 0,
            "wigle_ok": False, "wdg_ok": False,
            "wigle_msg": "", "wdg_msg": "", "last_ts": 0.0,
        }
        items.append(item)
        if not _write_locked(paths, items):
            return None
        return dict(item)


def remove(paths, file_name: str) -> bool:
    with _LOCK:
        items = _read_locked(paths)
        kept = [item for item in items if item.get("file") != file_name]
        if len(kept) == len(items):
            return False
        return _write_locked(paths, kept)


def pending_count(paths) -> int:
    return len(load(paths))


def busy() -> bool:
    return _BATCH.locked()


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
    with _LOCK:
        if ok and wardrive.upload_succeeded(message):
            items = _read_locked(paths)
            kept = [row for row in items if row.get("file") != name]
            if len(kept) != len(items):
                _write_locked(paths, kept)
            return False
        try:
            has_obs = wardrive.has_observations(target)
        except OSError:
            has_obs = False
        if not has_obs:
            return False
        items = _read_locked(paths)
        item = next((row for row in items if row.get("file") == name), None)
        if item is None:
            item = {
                "file": name, "added": time.time(), "attempts": 0,
                "wigle_ok": False, "wdg_ok": False,
                "wigle_msg": "", "wdg_msg": "", "last_ts": 0.0,
            }
            items.append(item)
        parsed = _summary_results(message)
        if "wigle" in parsed:
            item["wigle_ok"], item["wigle_msg"] = parsed["wigle"]
        if "wdgwars" in parsed:
            item["wdg_ok"], item["wdg_msg"] = parsed["wdgwars"]
        if not _write_locked(paths, items):
            return False
        return True


def _apply_state(target: dict, source: dict) -> None:
    for key in _STATE_KEYS:
        if key in source:
            target[key] = source[key]


def _safe_attempts(item: dict) -> int:
    try:
        return max(0, int(item.get("attempts") or 0))
    except (TypeError, ValueError):
        return 0


def _safe_ts(item: dict) -> float:
    try:
        value = float(item.get("last_ts") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return value if value >= 0 else 0.0


def process_item(paths, item: dict, job=None,
                 force: bool = True) -> tuple[str, bool, str]:
    attempts = _safe_attempts(item)
    item["attempts"] = attempts
    item["last_ts"] = _safe_ts(item)
    if not force:
        attempts = _safe_attempts(item)
        last = _safe_ts(item)
        wait = min(300.0, 30.0 * max(1, attempts))
        if attempts and time.time() - last < wait:
            return "pending", False, "waiting for retry backoff"
    target = wardrive.find_file(paths, str(item.get("file") or ""))
    if target is None:
        return "missing", False, "file no longer exists"
    if not wardrive.has_observations(target):
        return "empty", False, "CSV has no observations"
    keys = wardrive.upload_key_status(paths)
    wigle_on = bool(keys.get("wigle"))
    wdg_on = bool(keys.get("wdgwars") and keys.get("wdgwars_valid"))

    def missing_key(message: str) -> bool:
        text = str(message or "").lower()
        return ("key not set" in text or "api name/token not set" in text
                or "key is missing" in text or "invalid api key" in text)

    all_ok = True
    attempted_any = False
    no_keys = not wigle_on and not wdg_on
    if not item.get("wigle_ok"):
        if not wigle_on and not no_keys:
            item["wigle_skip"] = True
            item["wigle_msg"] = "key not set"
        else:
            ok, message = wardrive.upload(paths, target, job)
            if not ok and wardrive.is_duplicate_response(message):
                ok, message = True, "already uploaded (duplicate skipped)"
            if not ok and missing_key(message):
                item["wigle_skip"] = True
                item["wigle_msg"] = str(message)[:180]
            else:
                attempted_any = True
                item["wigle_ok"] = bool(ok)
                item["wigle_msg"] = str(message)[:180]
                item.pop("wigle_skip", None)
                wardrive.record_upload_result(paths, target, "wigle", ok,
                                              message, attempted=True)
                if not ok:
                    all_ok = False
    if not item.get("wdg_ok"):
        if not wdg_on and not no_keys:
            item["wdg_skip"] = True
            item["wdg_msg"] = "key not set"
        else:
            ok, message = wardrive.upload_wdgwars(paths, target, job)
            if not ok and wardrive.is_duplicate_response(message):
                ok, message = True, "already uploaded (duplicate skipped)"
            if not ok and missing_key(message):
                item["wdg_skip"] = True
                item["wdg_msg"] = str(message)[:180]
            elif not ok and "needs a CSV with Wi-Fi rows" in str(message):
                attempted_any = True
                item["wdg_ok"] = True
                item["wdg_skip"] = True
                item["wdg_msg"] = str(message)[:180]
                wardrive.record_upload_result(paths, target, "wdgwars", True,
                                              message, attempted=True)
            else:
                attempted_any = True
                item["wdg_ok"] = bool(ok)
                item["wdg_msg"] = str(message)[:180]
                item.pop("wdg_skip", None)
                wardrive.record_upload_result(paths, target, "wdgwars", ok,
                                              message, attempted=True)
                if not ok:
                    all_ok = False
    item["attempts"] = _safe_attempts(item) + 1
    item["last_ts"] = time.time()
    if not attempted_any and not item.get("wigle_ok") and not item.get("wdg_ok"):
        return "pending", False, "no upload keys configured"
    wigle_state = "OK" if item.get("wigle_ok") else (
        "SKIP" if item.get("wigle_skip") else "FAIL")
    wdg_state = "OK" if item.get("wdg_ok") else (
        "SKIP" if item.get("wdg_skip") else "FAIL")
    summary = f"WiGLE {wigle_state} · WDGWars {wdg_state}"
    return ("done" if all_ok else "pending"), all_ok, summary


def process_pending(paths, job=None, log=None, log_results: bool = False,
                    force: bool = True) -> list[dict]:
    if not _BATCH.acquire(blocking=False):
        return []
    try:
        items = load(paths)
        results: list[dict] = []
        for item in items:
            name = str(item.get("file") or "")
            try:
                state, ok, message = process_item(paths, item, job,
                                                  force=force)
            except Exception as exc:  # noqa: BLE001 - one bad row must not
                # stop the rest of the queue from being processed.
                state, ok, message = "pending", False, str(exc)[:180]
                item["attempts"] = _safe_attempts(item) + 1
                item["last_ts"] = time.time()
            result = dict(item)
            result["state"] = state
            result["summary"] = message
            results.append(result)
            with _LOCK:
                current = _read_locked(paths)
                match = next((row for row in current
                              if row.get("file") == name), None)
                if state == "pending":
                    # Never re-add an entry the operator removed while the
                    # network call was in flight; merge only our own fields.
                    if match is not None:
                        _apply_state(match, item)
                        _write_locked(paths, current)
                else:
                    kept = [row for row in current
                            if row.get("file") != name]
                    if len(kept) != len(current):
                        _write_locked(paths, kept)
            if log is not None and state != "pending" and (
                    log_results or state in ("missing", "empty")):
                log.event("nightrider", "upload", file=name, ok=ok,
                          detail=message[:160])
        return results
    finally:
        _BATCH.release()


def _auto_upload_item(paths, file_name: str, log=None) -> None:
    if not _BATCH.acquire(blocking=False):
        return
    try:
        items = load(paths)
        item = next((row for row in items if row.get("file") == file_name),
                    None)
        if item is None:
            return
        try:
            state, ok, message = process_item(paths, item, force=True)
        except Exception as exc:  # noqa: BLE001 - background worker boundary
            state, ok, message = "pending", False, str(exc)
            item["attempts"] = _safe_attempts(item) + 1
            item["last_ts"] = time.time()
        with _LOCK:
            current = _read_locked(paths)
            match = next((row for row in current
                          if row.get("file") == file_name), None)
            if state in ("done", "missing", "empty"):
                kept = [row for row in current
                        if row.get("file") != file_name]
                if len(kept) != len(current):
                    _write_locked(paths, kept)
            elif match is not None:
                _apply_state(match, item)
                _write_locked(paths, current)
        if log is not None:
            log.event("wardrive", "upload", file=file_name, ok=ok,
                      detail=str(message)[:160])
    finally:
        _BATCH.release()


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
