"""On-demand storage and host health facts for the console."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

from . import power, system, update

SERVICE_UNITS = (
    ("Cinder", "cinder.service"),
    ("NetworkManager", "NetworkManager.service"),
    ("Bluetooth", "bluetooth.service"),
    ("gpsd", "gpsd.service"),
    ("ZeroDesk", "zerodesk-cp0.service"),
    ("Desktop", "kali-desktop.service"),
)


def _short(value: int) -> str:
    value = max(0, int(value))
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value} B"


def directory_bytes(path: Path, deadline: float | None = None) -> tuple[int, int, bool]:
    """Return (bytes, files, complete) without following symlinks."""
    path = Path(path)
    if not path.exists():
        return 0, 0, True
    if deadline is None:
        deadline = time.monotonic() + 4.0
    total = 0
    count = 0
    complete = True
    try:
        stack = [path]
        while stack:
            if time.monotonic() > deadline:
                complete = False
                break
            folder = stack.pop()
            try:
                entries = list(os.scandir(folder))
            except OSError:
                complete = False
                continue
            for entry in entries:
                try:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False):
                        total += entry.stat(follow_symlinks=False).st_size
                        count += 1
                except OSError:
                    complete = False
    except OSError:
        return total, count, False
    return total, count, complete


def _du_total(paths: list[Path], timeout: float = 2.5) -> tuple[int, bool]:
    paths = [path for path in paths if path.exists()]
    if not paths:
        return 0, True
    try:
        result = subprocess.run(
            ["du", "-sb", "--", *[str(path) for path in paths]],
            capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        return 0, False
    total = 0
    found = 0
    for line in (result.stdout or "").splitlines():
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        try:
            total += int(parts[0])
            found += 1
        except ValueError:
            continue
    return total, result.returncode == 0 and found == len(paths)


def storage_report(paths) -> list[dict]:
    data = Path(paths.data)
    try:
        ota = update.download_dir(paths)
    except OSError:
        ota = Path(paths.cache) / "updates"
    rows = [
        ("Loot", data / "loot"),
        ("Wardrive CSVs", data / "wardrive"),
        ("Pwnagotchi", data / "pwnagotchi-runtime"),
        ("Logs", Path(paths.logs)),
        ("Cache", Path(paths.cache)),
        ("Payload data", data / "payload-data"),
        ("Pet", data / "pet"),
        ("Themes", data / "themes"),
        ("Wordlists", data / "wordlists"),
        ("OTA downloads", ota),
    ]
    report = []
    for name, path in rows:
        deadline = time.monotonic() + 1.5
        size, files, complete = directory_bytes(path, deadline=deadline)
        report.append({
            "name": name, "path": str(path), "bytes": size,
            "files": files, "complete": complete,
        })
    backups = sorted(Path("/opt").glob("cinder-backup-*"))
    backup_bytes, complete = _du_total(backups)
    row = {
        "name": "OTA backups", "path": "/opt/cinder-backup-*",
        "bytes": backup_bytes, "files": len(backups), "complete": complete,
    }
    if not complete:
        row["note"] = f"{len(backups)} backups · size not scanned"
    report.append(row)
    return report


def storage_total(report: list[dict]) -> int:
    return sum(int(row["bytes"]) for row in report)


def disk_usage() -> dict:
    try:
        usage = shutil.disk_usage("/")
    except OSError:
        return {"total": 0, "used": 0, "free": 0, "percent": 0}
    percent = int(round(usage.used * 100 / usage.total)) if usage.total else 0
    return {"total": usage.total, "used": usage.used,
            "free": usage.free, "percent": percent}


def _battery_runtime(name: str) -> float | None:
    base = Path("/sys/class/power_supply") / name
    def read(field: str) -> int | None:
        try:
            return int((base / field).read_text().strip())
        except (OSError, ValueError):
            return None
    charge = read("charge_now")
    current = read("current_now")
    if charge and current:
        hours = charge / abs(current)
        return hours if hours > 0 else None
    energy = read("energy_now")
    power = read("power_now")
    if energy and power:
        hours = energy / abs(power)
        return hours if hours > 0 else None
    return None


def battery_status() -> dict:
    rows = []
    for battery in power.batteries():
        if battery.kind != "battery" or not battery.present:
            continue
        runtime = _battery_runtime(battery.name)
        rows.append({
            "name": battery.name,
            "capacity": battery.capacity,
            "status": battery.status,
            "voltage": battery.voltage_uv,
            "current": battery.current_ua,
            "temp_c": battery.temp_c,
            "runtime_hours": runtime,
            "text": battery.text(),
        })
    return rows[0] if rows else {}


def throttled_status() -> str:
    try:
        result = subprocess.run(["vcgencmd", "get_throttled"],
                                capture_output=True, text=True, timeout=3,
                                check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    text = (result.stdout or "").strip()
    if not text:
        return ""
    try:
        value = int(text.split("=", 1)[1], 16)
    except (IndexError, ValueError):
        return text
    if value == 0:
        return "OK"
    flags = []
    for bit, label in (
        (0, "under-voltage"), (1, "freq capped"), (2, "throttled"),
        (3, "soft temp limit"), (16, "under-voltage now"),
        (17, "freq capped now"), (18, "throttled now"),
        (19, "soft temp limit now"),
    ):
        if value & (1 << bit):
            flags.append(label)
    return ", ".join(flags) or text


def service_status() -> dict:
    result = {}
    if not Path("/run/systemd/system").is_dir():
        return {label: "unavailable" for label, _unit in SERVICE_UNITS}
    try:
        proc = subprocess.run(
            ["systemctl", "is-active", *[unit for _label, unit in SERVICE_UNITS]],
            capture_output=True, text=True, timeout=8, check=False)
    except (OSError, subprocess.SubprocessError):
        return {label: "unknown" for label, _unit in SERVICE_UNITS}
    lines = (proc.stdout or "").splitlines()
    for index, (label, _unit) in enumerate(SERVICE_UNITS):
        result[label] = lines[index].strip() if index < len(lines) else "unknown"
    return result


def snapshot(paths) -> dict:
    total, available = system.memory()
    temp = system.temperature_c()
    load = os.getloadavg() if hasattr(os, "getloadavg") else (0.0, 0.0, 0.0)
    battery = battery_status()
    throttled = throttled_status()
    temp_state = "OK"
    if temp is not None and temp >= 82:
        temp_state = "CRITICAL"
    elif temp is not None and temp >= 75:
        temp_state = "HOT"
    disk = disk_usage()
    if disk["free"] < 1024 ** 3 or disk["percent"] >= 92:
        disk_state = "LOW"
    elif disk["percent"] >= 85:
        disk_state = "TIGHT"
    else:
        disk_state = "OK"
    return {
        "temp_c": temp,
        "temp_state": temp_state,
        "memory_total": total,
        "memory_available": available,
        "load": load,
        "uptime": system.uptime(),
        "disk": disk,
        "disk_state": disk_state,
        "battery": battery,
        "throttled": throttled,
        "services": service_status(),
    }


def snapshot_lines(data: dict) -> list[str]:
    temp = data.get("temp_c")
    disk = data.get("disk") or {}
    memory_total = int(data.get("memory_total") or 0)
    memory_available = int(data.get("memory_available") or 0)
    lines = [
        "# system",
        f"uptime      {data.get('uptime', 'unknown')}",
        "temperature " + (f"{temp:.1f} C ({data.get('temp_state')})"
                          if temp is not None else "not exposed"),
        f"memory      {(memory_total - memory_available) // (1024**2)} / "
        f"{memory_total // (1024**2)} MiB used",
        "load        " + ", ".join(f"{value:.2f}"
                                   for value in data.get("load", (0, 0, 0))),
        f"throttled   {data.get('throttled') or 'not exposed'}",
        "",
        "# disk",
        f"root        {_short(disk.get('used', 0))} used / "
        f"{_short(disk.get('total', 0))} total "
        f"({disk.get('percent', 0)}%)",
        f"free        {_short(disk.get('free', 0))} ({data.get('disk_state')})",
        "",
        "# power",
    ]
    battery = data.get("battery") or {}
    if battery:
        lines.append(battery.get("text") or "no battery")
        runtime = battery.get("runtime_hours")
        lines.append("runtime     " + (f"{runtime:.1f} h" if runtime else
                                       "not reported by this gauge"))
    else:
        lines.append("no battery exposed")
    lines += ["", "# services"]
    for label, state in (data.get("services") or {}).items():
        lines.append(f"{label:<14} {state}")
    return lines


def prune_ota(paths) -> tuple[bool, str]:
    try:
        dest = update.download_dir(paths)
    except OSError as exc:
        return False, str(exc)
    try:
        removed = update.cleanup_downloads(dest, keep=1)
    except OSError as exc:
        return False, str(exc)
    return True, f"removed {len(removed)} OTA file(s) from {dest}"


def prune_backups(keep: int = 1) -> tuple[bool, str]:
    removed = update.prune_backups(Path("/opt/cinder"), keep=keep)
    return True, f"removed {len(removed)} update backup(s)"


def purge_logs(log) -> tuple[bool, str]:
    removed = log.purge_old()
    return True, f"purged {removed} old log(s)"
