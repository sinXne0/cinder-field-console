"""Bluetooth inventory, active discovery and defensive baseline checks.

Offensive side: active BLE/Classic discovery, address type, RSSI and device
details.  Defensive side: adapter posture, paired-device inventory and a local
baseline so new devices are visible.  No jamming, spoofing or pairing bypass.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

from ..config import Paths
from . import radio, wifi
from .capability import run, tool

ADDR_RE = re.compile(r"^[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}$")


@dataclass
class BTDevice:
    address: str
    name: str = ""
    address_type: str = ""
    rssi: int | None = None
    flags: str = ""
    ad_flags: str = ""
    paired: bool = False
    connected: bool = False
    trusted: bool = False

    @property
    def display(self) -> str:
        return self.name or "<unnamed>"

    @property
    def detail(self) -> str:
        bits = [self.address]
        if self.rssi is not None:
            bits.append(f"{self.rssi}dBm")
        if self.address_type:
            bits.append(self.address_type)
        return "  ".join(bits)

    @property
    def signal(self) -> int:
        if self.rssi is None:
            return 0
        return max(0, min(100, int(round((self.rssi + 90) * 100 / 60))))

    @property
    def random_address(self) -> bool:
        return self.address_type.lower().endswith("random")


def _addr(value: str) -> str:
    return str(value).strip().upper()


def adapter_info() -> list[str]:
    if tool("bluetoothctl") is None:
        return ["!bluetoothctl is not installed"]
    rc, out, err = run(["bluetoothctl", "show"], timeout=5)
    if rc != 0:
        return ["!bluetooth service not reachable", (err or out).strip()]
    return out.splitlines()


def adapter_fields() -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in adapter_info():
        stripped = line.strip()
        if stripped.startswith("Controller "):
            fields["controller"] = stripped.split("Controller ", 1)[1].split(" ", 1)[0]
            continue
        if ":" not in stripped:
            continue
        key, value = stripped.split(":", 1)
        fields[key.strip().lower()] = value.strip()
    return fields


def _addresses(kind: str) -> set[str]:
    if tool("bluetoothctl") is None:
        return set()
    rc, out, _ = run(["bluetoothctl", "devices", kind], timeout=5)
    if rc != 0:
        return set()
    found = set()
    for line in out.splitlines():
        parts = line.split(" ", 2)
        if len(parts) >= 3 and parts[0] == "Device":
            found.add(_addr(parts[1]))
    return found


def paired_devices() -> list[BTDevice]:
    if tool("bluetoothctl") is None:
        return []
    rc, out, _ = run(["bluetoothctl", "devices", "Paired"], timeout=5)
    if rc != 0:
        return []
    rows = []
    for line in out.splitlines():
        parts = line.split(" ", 2)
        if len(parts) >= 3 and parts[0] == "Device":
            rows.append(BTDevice(_addr(parts[1]), parts[2], paired=True))
    connected = _addresses("Connected")
    trusted = _addresses("Trusted")
    for row in rows:
        row.connected = row.address in connected
        row.trusted = row.address in trusted
    return rows


def _device_names() -> dict[str, str]:
    if tool("bluetoothctl") is None:
        return {}
    rc, out, _ = run(["bluetoothctl", "devices"], timeout=5)
    names: dict[str, str] = {}
    if rc == 0:
        for line in out.splitlines():
            parts = line.split(" ", 2)
            if len(parts) >= 3 and parts[0] == "Device":
                names[_addr(parts[1])] = parts[2]
    return names


def parse_btmgmt_scan(text: str) -> list[BTDevice]:
    rows: list[BTDevice] = []
    seen: dict[str, BTDevice] = {}
    last: BTDevice | None = None
    for line in text.splitlines():
        match = re.search(
            r"dev_found:\s*([0-9A-Fa-f:]{17})\s+type\s+(.+?)\s+rssi\s+(-?\d+)"
            r"\s+flags\s+(\S+)",
            line,
        )
        if match:
            address, address_type, rssi, flags = match.groups()
            address = _addr(address)
            device = seen.get(address)
            if device is None:
                device = BTDevice(address=address, address_type=address_type,
                                  rssi=int(rssi), flags=flags)
                seen[address] = device
                rows.append(device)
            else:
                device.address_type = address_type
                device.rssi = int(rssi)
                device.flags = flags
            last = device
            continue
        ad = re.search(r"AD flags\s+(0x[0-9A-Fa-f]+)", line)
        if ad and last is not None:
            last.ad_flags = ad.group(1)
            continue
        name = re.search(r"^\s*name\s+(.+?)\s*$", line)
        if name and last is not None and not last.name:
            last.name = name.group(1)
    return rows


def _stop_discovery() -> None:
    """Best-effort cleanup so a killed scan cannot leave discovery busy."""
    if tool("bluetoothctl"):
        run(["bluetoothctl", "scan", "off"], timeout=3)


@radio.bt_leased("bluetooth")
def scan(seconds: int = 8, job=None) -> list[BTDevice]:
    """Active BLE/Classic discovery. Caller must confirm first."""
    seconds = max(2, min(30, int(seconds)))
    rows: list[BTDevice] = []
    if tool("btmgmt"):
        if job:
            job.log(f"$ btmgmt find ({seconds}s, LE + BR/EDR)")
        _stop_discovery()
        out = ""
        err = ""
        for attempt in range(3):
            _rc, out, err = run(["btmgmt", "--timeout", str(seconds), "find"],
                                timeout=seconds + 6)
            rows = parse_btmgmt_scan(out)
            if rows:
                break
            # BlueZ can report the previous scan as still busy for a moment.
            if "busy" not in out.lower() or attempt == 2:
                break
            time.sleep(0.8)
        _stop_discovery()
        if not rows and job and (err or out).strip():
            job.log("!" + (err or out).strip())
    if not rows and tool("bluetoothctl"):
        if job:
            job.log(f"$ bluetoothctl --timeout {seconds} scan on")
        _rc, out, _ = run(["bluetoothctl", "--timeout", str(seconds), "scan", "on"],
                         timeout=seconds + 4)
        for line in out.splitlines():
            if "Device " in line:
                rest = line.split("Device ", 1)[1]
                parts = rest.split(" ", 1)
                if len(parts) == 2 and ADDR_RE.match(parts[0]):
                    rows.append(BTDevice(_addr(parts[0]), parts[1]))
    merged: dict[str, BTDevice] = {}
    for device in rows:
        current = merged.get(device.address)
        if current is None:
            merged[device.address] = device
            continue
        if device.rssi is not None:
            current.rssi = device.rssi
        current.name = current.name or device.name
        current.address_type = current.address_type or device.address_type
        current.flags = device.flags or current.flags
    rows = list(merged.values())
    names = _device_names()
    paired = {d.address for d in paired_devices()}
    for device in rows:
        device.name = names.get(device.address, device.name)
        device.paired = device.address in paired
    rows.sort(key=lambda d: (d.rssi is None, -(d.rssi if d.rssi is not None else -999),
                             d.display.lower()))
    if job:
        for device in rows:
            job.log(f"{device.address}  {device.display}  {device.detail}")
    return rows


def vendor_address(address: str) -> str:
    try:
        return wifi.vendor_for(address)
    except Exception:
        return ""


def posture_lines(paths: Paths | None = None) -> list[str]:
    fields = adapter_fields()
    lines = ["# adapter posture", "Offensive capability: active discovery/recon only.",
             "No jamming, spoofing, pairing bypass or exploitation is performed.", ""]
    if not fields:
        lines.append("!adapter fields unavailable")
        return lines
    lines += [
        f"name         {fields.get('name', '?')}",
        f"address      {fields.get('controller', fields.get('address', '?'))}",
        f"powered      {fields.get('powered', '?')}",
        f"discoverable {fields.get('discoverable', '?')}",
        f"pairable     {fields.get('pairable', '?')}",
        f"discovering  {fields.get('discovering', '?')}",
        f"roles        {fields.get('roles', '?')}",
        "",
        "# warnings",
    ]
    warnings = []
    if fields.get("discoverable", "").lower() == "yes":
        warnings.append("adapter is discoverable")
    if fields.get("pairable", "").lower() == "yes":
        warnings.append("adapter is pairable")
    if fields.get("powered", "").lower() == "no":
        warnings.append("adapter is powered off")
    if fields.get("discovering", "").lower() == "yes":
        warnings.append("discovery is still running")
    lines += warnings or ["none"]
    lines += ["", "# paired devices"]
    devices = paired_devices()
    lines += [
        f"{d.address}  {d.display}"
        + ("  connected" if d.connected else "")
        + ("  trusted" if d.trusted else "")
        for d in devices
    ] or ["none"]
    if paths is not None:
        baseline = load_baseline(paths)
        lines += ["", f"baseline     {len(baseline)} known"]
    return lines


def device_lines(device: BTDevice) -> list[str]:
    return [
        "# device",
        f"name         {device.display}",
        f"address      {device.address}",
        f"type         {device.address_type or 'unknown'}",
        f"rssi         {device.rssi if device.rssi is not None else 'unknown'} dBm",
        f"signal       {device.signal}%",
        f"random addr  {device.random_address}",
        f"vendor       {vendor_address(device.address) or 'unknown'}",
        f"paired       {device.paired}",
        f"connected    {device.connected}",
        f"trusted      {device.trusted}",
        f"flags        {device.flags or '-'}",
    ]


def baseline_path(paths) -> Path:
    return Path(paths.data) / "bluetooth" / "baseline.json"


def load_baseline(paths) -> dict[str, str]:
    try:
        raw = json.loads(baseline_path(paths).read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {_addr(k): str(v) for k, v in raw.items()}
    except (OSError, ValueError):
        pass
    return {}


def save_baseline(paths, devices: list[BTDevice]) -> Path:
    target = baseline_path(paths)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = {_addr(d.address): d.display for d in devices}
    target.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target


def new_addresses(devices: list[BTDevice], baseline: dict[str, str]) -> set[str]:
    return {_addr(d.address) for d in devices if _addr(d.address) not in baseline}


def settings_lines() -> list[str]:
    lines = ["# adapter"] + adapter_info()
    lines += ["", "# paired devices"]
    devices = paired_devices()
    if devices:
        lines += [f"{d.address}  {d.display}" for d in devices]
    else:
        lines.append("none")
    return lines
