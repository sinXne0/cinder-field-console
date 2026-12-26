"""Optional Kismet capture integration."""

from __future__ import annotations

import datetime as dt
import os
import subprocess
import threading
import time
from pathlib import Path

from . import radio, recon
from .capability import tool


def available() -> bool:
    return tool("kismet") is not None or tool("kismet_server") is not None


def loot_root(paths) -> Path:
    return Path(paths.data) / "loot" / "attacklab" / "kismet"


def build_argv(binary: str, iface: str, root: Path) -> list[str]:
    name = Path(binary).name
    if name == "kismet_server":
        return [binary, "-c", iface, "-n", str(root) + "/"]
    return [binary, "-c", iface, "--no-ncurses", "--log-prefix", str(root) + "/"]


def _pump(pipe, job) -> None:
    try:
        for line in pipe:
            text = line.rstrip()
            if text:
                job.log(text)
    except (OSError, ValueError):
        pass


def run(paths, iface: str, duration: int, job) -> bool:
    binary = tool("kismet") or tool("kismet_server")
    if not binary:
        job.log("!kismet is not installed")
        return False
    held = radio.acquire("kismet")
    if not held.ok:
        job.log(f"!radio busy with {held.holder}")
        return False
    created = ""
    proc = None
    root = loot_root(paths) / dt.datetime.now().strftime("kismet-%Y%m%d-%H%M%S")
    try:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(root, 0o700)
        except OSError:
            pass
        if not iface:
            iface, created, error = recon.ensure_monitor()
            if not iface:
                job.log("!" + (error or "no monitor interface"))
                return False
        argv = build_argv(binary, iface, root)
        job.log("$ " + " ".join(argv))
        try:
            proc = subprocess.Popen(
                argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, text=True, bufsize=1,
                errors="replace", start_new_session=True,
            )
        except OSError as exc:
            job.log(f"!kismet: {exc}")
            return False
        if proc.stdout is not None:
            threading.Thread(target=_pump, args=(proc.stdout, job), daemon=True).start()
        started = time.monotonic()
        limit = max(0, int(duration))
        while limit == 0 or time.monotonic() - started < limit:
            if job.cancel_event.is_set():
                break
            if proc.poll() is not None:
                job.log(f"!kismet exited {proc.returncode}")
                break
            if limit:
                remaining = max(0.0, limit - (time.monotonic() - started))
                job.progress(min(1.0, 1 - remaining / limit), f"{int(remaining)}s left")
            time.sleep(0.4)
        job.log(f"+ Kismet loot {root}")
        return True
    finally:
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                except OSError:
                    pass
        if created:
            try:
                recon.restore_monitor_to_managed()
            except Exception:
                pass
            try:
                recon.run(["ip", "link", "set", created, "up"], timeout=8)
                recon.run(["nmcli", "dev", "set", created, "managed", "yes"],
                          timeout=8)
            except Exception:
                pass
        radio.release("kismet")


def _files(root: Path) -> list[Path]:
    """List regular files under ``root``, skipping entries that vanish."""
    try:
        candidates = list(root.rglob("*"))
    except OSError:
        return []
    rows: list[Path] = []
    for path in candidates:
        try:
            if path.is_file():
                rows.append(path)
        except OSError:
            continue
    return rows


def lines(paths) -> list[str]:
    root = loot_root(paths)
    rows = ["# Kismet", f"tool    {'ready' if available() else 'missing'}",
            f"loot    {root}", ""]
    if root.is_dir():
        entries = []
        for path in _files(root)[-20:]:
            try:
                entries.append(f"{path.name}  {path.stat().st_size} bytes")
            except OSError:
                continue
        rows += entries
    if not rows[-1].startswith("/"):
        rows.append("")
    rows += ["Use a monitor-capable adapter. Kismet writes",
             "its own logs/PCAP under the loot directory.",
             "It is a separate capture engine; Recon can",
             "continue only after Kismet stops."]
    return rows
