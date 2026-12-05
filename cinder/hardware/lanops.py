"""Ethernet LAN operations.

Everything here is for an authorized LAN.  The module keeps the active work on
the wired interface, uses the same scope/confirmation policy as the Wi-Fi
tools, and writes output under ``/var/lib/cinder/loot/lanops``.
"""

from __future__ import annotations

import ipaddress
import json
import os
import time
from pathlib import Path

from ..jobs import stream_command
from .capability import run, tool

TOOLS = ("arp-scan", "nmap", "enum4linux", "responder", "tcpdump")
_VIRTUAL = ("lo", "docker", "br-", "veth", "virbr", "tailscale", "tun", "tap",
            "zt", "wg")


def _read(path: str, default: str = "") -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return default


def _ip_json(*args: str) -> list[dict]:
    rc, out, _ = run(["ip", "-j", *args], timeout=5)
    if rc != 0 or not out.strip():
        return []
    try:
        data = json.loads(out)
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def _wireless(name: str) -> bool:
    return (Path(f"/sys/class/net/{name}/wireless").exists()
            or name.startswith(("wlan", "wlp", "wlx")))


def _virtual(name: str) -> bool:
    return name in _VIRTUAL or name.startswith(_VIRTUAL)


def ethernet_ifaces() -> list[str]:
    """Wired interfaces, in preference order (carrier + IPv4 first)."""
    rows = []
    for row in _ip_json("link"):
        name = str(row.get("ifname", ""))
        if not name or row.get("link_type") != "ether":
            continue
        if _wireless(name) or _virtual(name):
            continue
        if not (Path(f"/sys/class/net/{name}/device").exists()
                or name.startswith("eth")):
            continue
        carrier = _read(f"/sys/class/net/{name}/carrier", "0") == "1"
        has_ip = any(info.get("family") == "inet"
                     for info in _addr_rows(name))
        rows.append((not carrier, not has_ip, not name.startswith("eth"), name))
    return [row[-1] for row in sorted(rows)]


def _addr_rows(name: str) -> list[dict]:
    for row in _ip_json("addr", "show", "dev", name):
        if row.get("ifname") == name:
            return list(row.get("addr_info") or [])
    return []


def _default_route() -> dict:
    rows = _ip_json("route", "show", "default")
    return rows[0] if rows else {}


def status(name: str | None = None) -> dict:
    names = ethernet_ifaces()
    if name is None:
        name = names[0] if names else ""
    route = _default_route()
    if not name:
        return {
            "name": "", "carrier": False, "operstate": "missing",
            "mac": "", "ipv4": "", "prefix": 0, "cidr": "",
            "network": "", "gateway": "", "default": False,
            "driver": "", "speed": "", "detail": "no Ethernet interface",
        }
    addr = next((row for row in _addr_rows(name)
                 if row.get("family") == "inet"), {})
    ipv4 = str(addr.get("local", ""))
    prefix = int(addr.get("prefixlen", 0) or 0)
    cidr = f"{ipv4}/{prefix}" if ipv4 else ""
    network = ""
    if ipv4:
        try:
            network = str(ipaddress.ip_interface(cidr).network)
        except ValueError:
            network = ""
    carrier = _read(f"/sys/class/net/{name}/carrier", "0") == "1"
    operstate = _read(f"/sys/class/net/{name}/operstate", "unknown")
    mac = _read(f"/sys/class/net/{name}/address")
    speed = _read(f"/sys/class/net/{name}/speed")
    driver = ""
    try:
        driver = Path(os.path.realpath(
            f"/sys/class/net/{name}/device/driver")).name
    except OSError:
        pass
    detail = f"{name} {ipv4}/{prefix}" if ipv4 else f"{name} no IPv4"
    if not carrier:
        detail = f"{name} no carrier"
    return {
        "name": name,
        "carrier": carrier,
        "operstate": operstate,
        "mac": mac,
        "ipv4": ipv4,
        "prefix": prefix,
        "cidr": cidr,
        "network": network,
        "gateway": str(route.get("gateway", "")) if route.get("dev") == name else "",
        "default": route.get("dev") == name,
        "driver": driver,
        "speed": speed,
        "detail": detail,
    }


def short_status() -> str:
    st = status()
    if not st["name"]:
        return "no ethernet"
    if not st["carrier"]:
        return "no carrier"
    return st["detail"]


def available() -> dict[str, bool]:
    return {name: tool(name) is not None for name in TOOLS}


def loot_dir(paths) -> Path:
    root = Path(paths.data) / "loot" / "lanops"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _save(job, paths, stem: str) -> Path:
    target = loot_dir(paths) / f"{stem}-{_stamp()}.txt"
    try:
        target.write_text("\n".join(str(line) for line in job.lines) + "\n",
                          encoding="utf-8")
    except OSError:
        pass
    return target


def discover_argv(iface: str) -> list[str]:
    return ["arp-scan", "--interface", iface, "--retry=2",
            "--timeout=500", "--localnet"]


def port_scan_argv(target: str, iface: str) -> list[str]:
    return ["nmap", "-sS", "-Pn", "-e", iface, "-T4", "--top-ports", "200",
            "--open", target]


def smb_enum_argv(target: str) -> list[str]:
    return ["enum4linux", "-a", target]


def responder_argv(iface: str, analyze: bool = False) -> list[str]:
    argv = ["responder", "-I", iface, "-v"]
    if analyze:
        argv.append("-A")
    else:
        argv.append("-w")
    return argv


def capture_argv(iface: str, path: Path) -> list[str]:
    return ["tcpdump", "-i", iface, "-nn", "-s0", "-w", str(path)]


def discover(job, iface: str, paths, timeout: float = 90) -> int:
    if tool("arp-scan") is None:
        job.log("!arp-scan is not installed")
        return 127
    code = stream_command(job, discover_argv(iface), timeout=timeout)
    job.log(f"+ saved {_save(job, paths, 'discovery')}")
    return code


def port_scan(job, target: str, iface: str, paths, timeout: float = 180) -> int:
    if tool("nmap") is None:
        job.log("!nmap is not installed")
        return 127
    code = stream_command(job, port_scan_argv(target, iface), timeout=timeout)
    job.log(f"+ saved {_save(job, paths, 'ports')}")
    return code


def smb_enum(job, target: str, paths, timeout: float = 240) -> int:
    if tool("enum4linux") is None:
        job.log("!enum4linux is not installed")
        return 127
    code = stream_command(job, smb_enum_argv(target), timeout=timeout)
    job.log(f"+ saved {_save(job, paths, 'smb')}")
    return code


def responder(job, iface: str, paths, timeout: float = 300,
              analyze: bool = False) -> int:
    if tool("responder") is None:
        job.log("!responder is not installed")
        return 127
    cwd = loot_dir(paths)
    job.log(f"# responder logs and hashes: {cwd}")
    code = stream_command(job, responder_argv(iface, analyze),
                          timeout=timeout, cwd=str(cwd))
    job.log(f"+ saved {_save(job, paths, 'responder-analyze' if analyze else 'responder')}")
    return code


def packet_capture(job, iface: str, paths, seconds: int = 60) -> int:
    if tool("tcpdump") is None:
        job.log("!tcpdump is not installed")
        return 127
    seconds = max(5, min(600, int(seconds)))
    path = loot_dir(paths) / f"capture-{_stamp()}.pcap"
    job.log(f"+ writing {path}")
    code = stream_command(job, capture_argv(iface, path), timeout=seconds + 3)
    job.log(f"+ capture stopped ({code}); file kept even if tcpdump was interrupted")
    return code


def status_lines() -> list[str]:
    st = status()
    rows = [
        "# Ethernet",
        f"interface  {st['name'] or '-'}",
        f"carrier    {'up' if st['carrier'] else 'down'}",
        f"state      {st['operstate']}",
        f"mac        {st['mac'] or '-'}",
        f"ipv4       {st['cidr'] or '-'}",
        f"gateway    {st['gateway'] or '-'}",
        f"driver     {st['driver'] or '-'}",
        f"speed      {st['speed'] + ' Mb/s' if st['speed'] else '-'}",
        "",
        "# tools",
    ]
    for name, ok in available().items():
        rows.append(f"{name:<12} {'yes' if ok else 'missing'}")
    return rows
