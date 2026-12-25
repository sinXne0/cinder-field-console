"""Read-only host and board facts."""

from __future__ import annotations

import datetime as dt
import platform
import socket
from pathlib import Path

from .capability import run


def uptime() -> str:
    try:
        seconds = float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError):
        return "unknown"
    hours, rem = divmod(int(seconds), 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours}h {minutes:02d}m {secs:02d}s"


def kernel() -> str:
    return platform.release()


def hostname() -> str:
    return socket.gethostname()


def temperature_c() -> float | None:
    for path in sorted(Path("/sys/class/thermal").glob("thermal_zone*/temp")):
        try:
            raw = float(path.read_text().strip())
            return raw / 1000.0 if raw > 200 else raw
        except (OSError, ValueError):
            continue
    return None


def memory() -> tuple[int, int]:
    total = available = 0
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                total = int(line.split()[1]) * 1024
            elif line.startswith("MemAvailable:"):
                available = int(line.split()[1]) * 1024
    except (OSError, ValueError):
        pass
    return total, available


def addresses() -> list[tuple[str, str]]:
    rc, out, _ = run(["ip", "-o", "addr", "show", "scope", "global"], timeout=2)
    result: list[tuple[str, str]] = []
    if rc != 0:
        return result
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[2] == "inet":
            result.append((parts[1], parts[3].split("/")[0]))
    return result


def default_route() -> str:
    rc, out, _ = run(["ip", "route", "show", "default"], timeout=2)
    if rc == 0 and out.strip():
        return out.strip().splitlines()[0]
    return "no default route"


def rtc_text() -> str:
    try:
        return Path("/sys/class/rtc/rtc0/date").read_text().strip() + " " + \
            Path("/sys/class/rtc/rtc0/time").read_text().strip()
    except OSError:
        return "RTC not exposed"


def board_model() -> str:
    try:
        for line in Path("/proc/device-tree/model").read_bytes().split(b"\0"):
            if line.strip():
                return line.decode("utf-8", "replace").strip()
    except OSError:
        pass
    return "unknown board"


def summary_lines() -> list[str]:
    total, avail = memory()
    temp = temperature_c()
    lines = [
        f"# host        {hostname()}",
        f"board         {board_model()}",
        f"kernel        {kernel()}",
        f"time          {dt.datetime.now().astimezone().isoformat(timespec='seconds')}",
        f"rtc           {rtc_text()}",
        f"uptime        {uptime()}",
        f"memory        {avail // (1024*1024)} / {total // (1024*1024)} MiB available",
        "temperature   " + (f"{temp:.1f} C" if temp is not None else "not exposed"),
        f"default route {default_route()}",
        "",
        "# addresses",
    ]
    rows = addresses()
    for iface, addr in rows:
        lines.append(f"{iface:<14} {addr}")
    if not rows:
        lines.append("no global addresses")
    lines += ["", "# interfaces", ]
    rc, out, _ = run(["ip", "-br", "link"], timeout=2)
    lines.extend(out.splitlines() if rc == 0 else ["ip link unavailable"])
    return lines
