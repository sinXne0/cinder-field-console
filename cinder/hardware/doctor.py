"""Cinder Doctor: consolidated self-checks with actionable results."""

from __future__ import annotations

import shutil
from pathlib import Path

from . import hctools, health, upload_queue, wardrive


def _check(group, label, status, detail, action=""):
    return {"group": group, "label": label, "status": status,
            "detail": detail, "action": action}


def checks(paths, app=None) -> list[dict]:
    rows: list[dict] = []
    caps = getattr(app, "caps", {}) if app is not None else {}

    def cap_state(key):
        cap = caps.get(key)
        if cap is None:
            return None
        return cap.status, cap.detail

    # Display / input
    display = cap_state("display")
    rows.append(_check(
        "System", "Display", display[0] if display else "unverified",
        display[1] if display else "display capability not probed",
        "Open Diagnostics" if display and not display[0] in ("verified", "ready")
        else ""))
    keyboard = cap_state("keyboard")
    rows.append(_check(
        "System", "Keyboard", keyboard[0] if keyboard else "unverified",
        keyboard[1] if keyboard else "input capability not probed"))
    # Storage / power
    try:
        disk = shutil.disk_usage("/")
        free_mb = disk.free / (1024 * 1024)
        pct = int(disk.used * 100 / disk.total) if disk.total else 0
        status = "error" if free_mb < 300 else "degraded" if free_mb < 1024 else "verified"
        rows.append(_check("System", "Storage", status,
                           f"{free_mb:.0f} MiB free · {pct}% used",
                           "Retention" if status != "verified" else ""))
    except OSError as exc:
        rows.append(_check("System", "Storage", "error", str(exc)))
    try:
        snap = health.snapshot(paths)
        temp = snap.get("temp_c")
        temp_state = snap.get("temp_state", "?")
        rows.append(_check(
            "System", "Thermal",
            "error" if temp_state in ("HOT", "CRITICAL") else "verified",
            (f"{temp:.1f} C · {temp_state}" if temp is not None else "not exposed")))
        battery = snap.get("battery") or {}
        capacity = battery.get("capacity")
        status = "degraded" if capacity is not None and int(capacity) < 20 else "verified"
        rows.append(_check(
            "System", "Battery", status,
            (f"{capacity}% · {battery.get('status', '?')}"
             if capacity is not None else "not exposed")))
    except Exception as exc:  # noqa: BLE001
        rows.append(_check("System", "Health snapshot", "degraded", str(exc)))

    # Radios / caps
    for key, label in (("wifi", "Wi-Fi"), ("bluetooth", "Bluetooth"),
                       ("recon", "Monitor / Recon"), ("ir", "Infrared"),
                       ("lora", "LoRa / APRS"), ("subghz", "Sub-GHz CC1101")):
        state = cap_state(key)
        if state is None:
            continue
        status, detail = state
        mapped = ("verified" if status in ("verified", "ready") else
                  "degraded" if status in ("unverified", "degraded") else
                  "unavailable")
        rows.append(_check("Radios", label, mapped, detail,
                           "Adapters" if key in ("wifi", "recon", "bluetooth")
                           and mapped != "verified" else ""))
    gps_fix = False
    gps_detail = "not running"
    try:
        if wardrive.gpsd_running():
            status = wardrive.gpsd_status() if hasattr(wardrive, "gpsd_status") else {}
            gps_fix = bool(status.get("fix")) if isinstance(status, dict) else False
            gps_detail = "gpsd running" + (" · fix" if gps_fix else " · searching")
        elif wardrive.serial_gps_devices():
            gps_detail = "USB GPS present; gpsd not running"
        elif wardrive.cap_gps_present():
            gps_detail = "Cap GPS present; gpsd not running"
    except Exception:  # noqa: BLE001, S110
        pass
    rows.append(_check("Radios", "GPS", "verified" if gps_fix else "degraded",
                       gps_detail, "Restart GPS" if not gps_fix else ""))
    lora_cap = cap_state("lora")
    if lora_cap and lora_cap[0] in ("unavailable", "degraded"):
        rows.append(_check("Radios", "Caps", "degraded",
                           "LoRa cap not detected; reseat cap / check EXT 5V",
                           "Caps"))

    # Toolchain
    try:
        compat = hctools.compatibility()
        rows.append(_check(
            "Tools", "Hash tools", "verified" if compat.get("ok") else "degraded",
            compat.get("summary", "unknown"),
            "Toolchain" if not compat.get("ok") else ""))
    except Exception as exc:  # noqa: BLE001
        rows.append(_check("Tools", "Hash tools", "degraded", str(exc), "Toolchain"))

    # Uploads / network
    try:
        keys = wardrive.upload_key_status(paths)
        pending = upload_queue.pending_count(paths)
        valid = bool(keys.get("wigle")) or bool(
            keys.get("wdgwars") and keys.get("wdgwars_valid"))
        rows.append(_check(
            "Uploads", "API keys",
            "verified" if valid else "degraded",
            ("WiGLE set" if keys.get("wigle") else "WiGLE missing")
            + " · " + ("WDGWars set" if keys.get("wdgwars_valid")
                       else "WDGWars missing/invalid"),
            "Test keys" if valid else "Wardrive files"))
        rows.append(_check(
            "Uploads", "Retry queue",
            "degraded" if pending else "verified",
            f"{pending} queued upload" + ("" if pending == 1 else "s"),
            "Upload queue" if pending else ""))
        if app is not None and getattr(app, "sim", False):
            rows.append(_check("Uploads", "Internet", "unverified",
                               "simulator; network probe skipped"))
        else:
            online = upload_queue.online(timeout=0.6)
            rows.append(_check("Uploads", "Internet",
                               "verified" if online else "degraded",
                               "reachable" if online else "WiGLE/WDGWars unreachable"))
    except Exception as exc:  # noqa: BLE001
        rows.append(_check("Uploads", "Upload status", "degraded", str(exc)))
    webui = getattr(app, "webui", None) if app is not None else None
    if app is not None:
        rows.append(_check(
            "Services", "Web UI",
            "verified" if webui is not None and getattr(webui, "running", False)
            else "available",
            getattr(webui, "primary_url", "not running") if webui else "not running",
            "Open Web UI" if not (webui and getattr(webui, "running", False)) else ""))
    try:
        marker = None
        marker_file = Path(paths.data) / "update-health.json"
        if marker_file.exists():
            marker = "pending health check"
        rows.append(_check("Services", "OTA health", "degraded" if marker else "verified",
                           marker or "no pending update health marker"))
    except Exception:  # noqa: BLE001, S110
        pass
    if app is not None and getattr(app, "activity", None) is not None:
        try:
            errors = [item for item in app.activity.recent(60)
                      if item.severity == "error"]
            rows.append(_check(
                "Services", "Recent errors",
                "degraded" if errors else "verified",
                f"{len(errors)} recent error(s)",
                "Activity" if errors else ""))
        except Exception:  # noqa: BLE001, S110
            pass
    return rows


def summary(rows: list[dict]) -> dict:
    counts = {"verified": 0, "degraded": 0, "error": 0, "available": 0,
              "unverified": 0, "unavailable": 0}
    for row in rows:
        counts[row.get("status", "unverified")] = counts.get(
            row.get("status", "unverified"), 0) + 1
    issues = sum(1 for row in rows if row.get("status") in
                 ("degraded", "error", "unavailable"))
    return {"total": len(rows), "issues": issues, "counts": counts,
            "healthy": issues == 0}


def lines(rows: list[dict]) -> list[str]:
    out = ["# Cinder Doctor", ""]
    for row in rows:
        mark = {"verified": "+", "available": "+", "degraded": "!",
                "error": "x", "unavailable": "-"}.get(row.get("status"), "?")
        out.append(f"{mark} [{row.get('group', '')}] {row.get('label', '')}: "
                   f"{row.get('detail', '')}")
    return out
