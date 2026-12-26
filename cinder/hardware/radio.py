"""Radio adapter selection, leases and emergency cleanup.

CINDER can drive the same USB Wi-Fi adapter from Recon, SCALPEL, the RF survey
and the Attack Lab.  This module gives every active path one place to choose
the right interface, refuse to touch the default-route link, and release the
adapter cleanly when a job ends or the operator hits the panic stop.
"""

from __future__ import annotations

import functools
import json
import os
import re
import threading
from contextlib import contextmanager
from pathlib import Path

from . import wifi
from .capability import run, tool

PREFERRED = Path("radio.json")
_lock = threading.Lock()
_bt_lock = threading.Lock()
_owner = ""
_bt_owner = ""


class Lease:
    def __init__(self, ok: bool, holder: str):
        self.ok = ok
        self.holder = holder

    def __bool__(self) -> bool:
        return self.ok


def default_iface() -> str:
    rc, out, _ = run(["ip", "route", "get", "1.1.1.1"], timeout=4)
    if rc == 0:
        match = re.search(r"\bdev\s+(\S+)", out)
        if match:
            return match.group(1)
    return ""


def _readlink(path: str) -> str:
    try:
        return os.path.realpath(path)
    except OSError:
        return ""


def _phy_for(iface: str) -> str:
    rc, out, _ = run(["iw", "dev", iface, "info"], timeout=3)
    if rc != 0:
        return ""
    match = re.search(r"wiphy\s+(\d+)", out)
    return f"phy{match.group(1)}" if match else ""


def monitor_capable(iface: str) -> bool:
    phy = _phy_for(iface)
    if not phy:
        return False
    rc, out, _ = run(["iw", "phy", phy, "info"], timeout=4)
    return bool(rc == 0 and re.search(r"(?m)^\s*\*\s*monitor\s*$", out))


def ap_capable(iface: str) -> bool:
    phy = _phy_for(iface)
    if not phy:
        return False
    rc, out, _ = run(["iw", "phy", phy, "info"], timeout=4)
    return bool(rc == 0 and re.search(r"(?m)^\s*\*\s*AP\s*$", out))


def interface_rows() -> list[dict]:
    default = default_iface()
    rows = []
    for name in wifi.interfaces():
        path = _readlink(f"/sys/class/net/{name}")
        usb = "/usb" in path
        driver = Path(os.path.realpath(f"/sys/class/net/{name}/device/driver")).name
        rc, info, _ = run(["iw", "dev", name, "info"], timeout=3)
        kind = ""
        addr = ""
        if rc == 0:
            match = re.search(r"type\s+(\S+)", info)
            kind = match.group(1) if match else ""
            match = re.search(r"addr\s+(\S+)", info)
            addr = match.group(1) if match else ""
        rows.append({
            "name": name,
            "mac": addr,
            "type": kind,
            "usb": usb,
            "driver": driver,
            "default": name == default,
            "monitor": monitor_capable(name),
            "ap": ap_capable(name),
        })
    return rows


def preferred_path(data_root) -> Path:
    return Path(data_root) / PREFERRED


def load_preferred(data_root) -> str:
    try:
        data = json.loads(preferred_path(data_root).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return ""
    if not isinstance(data, dict):
        return ""
    return str(data.get("monitor", "") or "")


def save_preferred(data_root, name: str) -> Path:
    target = preferred_path(data_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"monitor": name}, indent=2) + "\n",
                      encoding="utf-8")
    return target


def monitor_iface(data_root=None) -> str:
    rows = interface_rows()
    if data_root is not None:
        preferred = load_preferred(data_root)
        for row in rows:
            if row["name"] == preferred and row["monitor"]:
                return row["name"]
    candidates = [row for row in rows if row["monitor"] and not row["default"]]
    candidates.sort(key=lambda row: (not row["usb"], row["name"]))
    if candidates:
        return candidates[0]["name"]
    return ""


def ap_iface(data_root=None) -> str:
    rows = interface_rows()
    if data_root is not None:
        preferred = load_preferred(data_root)
        for row in rows:
            if row["name"] == preferred and row["ap"] and not row["default"]:
                return row["name"]
    candidates = [row for row in rows if row["ap"] and not row["default"]]
    candidates.sort(key=lambda row: (not row["usb"], row["name"]))
    if candidates:
        return candidates[0]["name"]
    return ""


def acquire(owner: str) -> Lease:
    global _owner
    with _lock:
        if _owner and _owner != owner:
            return Lease(False, _owner)
        _owner = owner
        return Lease(True, owner)


def release(owner: str) -> None:
    global _owner
    with _lock:
        if _owner == owner:
            _owner = ""


@contextmanager
def lease(owner: str):
    held = acquire(owner)
    try:
        yield held
    finally:
        if held.ok:
            release(owner)


def acquire_bt(owner: str) -> Lease:
    global _bt_owner
    with _bt_lock:
        if _bt_owner and _bt_owner != owner:
            return Lease(False, _bt_owner)
        _bt_owner = owner
        return Lease(True, owner)


def release_bt(owner: str) -> None:
    global _bt_owner
    with _bt_lock:
        if _bt_owner == owner:
            _bt_owner = ""


def busy() -> str:
    with _lock:
        return _owner


def busy_bt() -> str:
    with _bt_lock:
        return _bt_owner


def bt_leased(owner: str):
    """Decorator for BLE scan functions that returns [] when Bluetooth is busy."""
    def decorate(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            job = kwargs.get("job")
            if job is None:
                for arg in args:
                    if hasattr(arg, "cancel_event") and hasattr(arg, "log"):
                        job = arg
                        break
            held = acquire_bt(owner)
            if not held.ok:
                if job is not None:
                    job.log(f"!Bluetooth busy with {held.holder}")
                return []
            try:
                return fn(*args, **kwargs)
            finally:
                release_bt(owner)
        return wrapper
    return decorate


def _delete_iptables_redirect(log=None) -> None:
    if tool("iptables") is None:
        return
    rc, out, _ = run(["iptables", "-t", "nat", "-S", "PREROUTING"], timeout=8)
    if rc != 0:
        return
    for line in out.splitlines():
        if "--to-ports 8888" not in line or not line.startswith("-A "):
            continue
        argv = ["iptables", "-t", "nat"] + line.split()
        argv[argv.index("-A")] = "-D"
        run(argv, timeout=8)
        if log:
            log("removed rogue-AP iptables redirect")


def _remove_ip(addresses: tuple[str, ...] = ("10.0.0.1/24", "172.0.0.1/24",
                                             "192.168.4.1/24"), log=None) -> None:
    rc, out, _ = run(["ip", "-o", "addr", "show"], timeout=6)
    if rc != 0:
        return
    for line in out.splitlines():
        for address in addresses:
            match = re.match(r"\d+:\s+(\S+)\s+inet\s+" + re.escape(address), line)
            if not match:
                continue
            iface = match.group(1).split("@", 1)[0]
            run(["ip", "addr", "del", address, "dev", iface], timeout=6)
            if log:
                log(f"removed {address} from {iface}")


def _restore_monitor_interfaces(log=None) -> None:
    rc, out, _ = run(["iw", "dev"], timeout=5)
    names = []
    if rc == 0:
        names = re.findall(r"(?m)^\s*Interface\s+(\S+)", out)
    for name in names:
        rc, info, _ = run(["iw", "dev", name, "info"], timeout=3)
        if rc != 0 or not re.search(r"type\s+monitor", info):
            continue
        run(["ip", "link", "set", name, "down"], timeout=5)
        run(["iw", "dev", name, "set", "type", "managed"], timeout=6)
        run(["ip", "link", "set", name, "up"], timeout=5)
        if tool("nmcli"):
            run(["nmcli", "device", "set", name, "managed", "yes"], timeout=6)
        if log:
            log(f"restored {name} to managed mode")


def cleanup(log=None) -> None:
    """Best-effort emergency cleanup for a panic stop or service exit."""
    global _owner, _bt_owner
    with _lock:
        _owner = ""
    with _bt_lock:
        _bt_owner = ""
    if tool("pkill"):
        for pattern in ("hostapd .*cinder", "dnsmasq .*cinder"):
            rc, _, _ = run(["pkill", "-f", pattern], timeout=5)
            if rc == 0 and log:
                log(f"stopped {pattern}")
    _delete_iptables_redirect(log)
    _remove_ip(log=log)
    _restore_monitor_interfaces(log)


def status_lines(data_root=None) -> list[str]:
    rows = interface_rows()
    preferred = load_preferred(data_root) if data_root is not None else ""
    out = ["# radio adapters", ""]
    out.append(f"default      {default_iface() or '-'}")
    out.append(f"preferred    {preferred or 'auto'}")
    out.append(f"monitor      {monitor_iface(data_root) or '-'}")
    out.append(f"ap           {ap_iface(data_root) or '-'}")
    out.append(f"monitor lease {busy() or '-'}")
    out.append(f"bt lease      {busy_bt() or '-'}")
    out += ["", "# interfaces"]
    for row in rows:
        flags = []
        if row["default"]:
            flags.append("default")
        if row["usb"]:
            flags.append("usb")
        if row["monitor"]:
            flags.append("monitor")
        if row["ap"]:
            flags.append("ap")
        out.append(f"{row['name']:<6} {row['type']:<9} {', '.join(flags) or '-'}"
                   f"  {row['driver']}")
    return out
