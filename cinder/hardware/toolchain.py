"""Toolchain health: audit installed security tools and update them.

Cinder's OTA feed updates Cinder itself, not the Kali packages underneath it.
This module reports versions of the external tools Cinder drives, flags
missing or outdated packages (for example hcxtools 8.x / hashcat 8.x for
FT-PSK hashes), and builds confirmed apt install/upgrade commands.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from . import hctools
from .capability import run, tool

GROUPS = ("Wireless", "Cracking", "Network", "RF / Sensors", "Bluetooth")


@dataclass(frozen=True)
class ToolSpec:
    key: str
    name: str
    binary: str
    package: str
    group: str
    purpose: str
    version_argv: tuple[str, ...] = ("--version",)
    minimum: tuple[int, ...] | None = None
    note: str = ""

    def minimum_text(self) -> str:
        return hctools.version_text(self.minimum, "") if self.minimum else ""


SPECS: tuple[ToolSpec, ...] = (
    ToolSpec("hcxdumptool", "hcxdumptool", "hcxdumptool", "hcxdumptool",
             "Wireless", "PMKID/EAPOL capture and WPA3/FT-PSK frames",
             ("--version",), (8, 1, 0),
             "8.x produces WPA*03/WPA*04 FT-PSK hashes"),
    ToolSpec("hcxpcapngtool", "hcxpcapngtool", "hcxpcapngtool", "hcxtools",
             "Cracking", "Convert pcapng captures to hashcat 22000",
             ("--version",), (8, 1, 0),
             "match hcxdumptool/hashcat 8.x"),
    ToolSpec("hashcat", "hashcat", "hashcat", "hashcat",
             "Cracking", "GPU/CPU WPA hash recovery",
             ("--version",), (8, 0, 0),
             "8+ required for WPA*03/WPA*04 FT-PSK hashes"),
    ToolSpec("aircrack-ng", "aircrack-ng", "aircrack-ng", "aircrack-ng",
             "Wireless", "Handshake verification and CPU cracking",
             ("--help",), (1, 7, 0)),
    ToolSpec("reaver", "reaver", "reaver", "reaver",
             "Wireless", "WPS PixieDust/PIN helper",
             ("-v",), None),
    ToolSpec("hostapd", "hostapd", "hostapd", "hostapd",
             "Wireless", "Rogue AP, Evil Portal and EAP lab AP",
             ("-v",), (2, 10, 0)),
    ToolSpec("dnsmasq", "dnsmasq", "dnsmasq", "dnsmasq",
             "Wireless", "DHCP/DNS for rogue AP and NetPoison labs",
             ("--version",), (2, 89, 0)),
    ToolSpec("bettercap", "bettercap", "bettercap", "bettercap",
             "Network", "Maintained Pwnagotchi runtime transport",
             ("--version",), (2, 32, 0)),
    ToolSpec("nmap", "nmap", "nmap", "nmap",
             "Network", "LAN host and service discovery",
             ("--version",), (7, 90, 0)),
    ToolSpec("tshark", "tshark", "tshark", "tshark",
             "Network", "Passive capture intel and http/DNS/SNI parsing",
             ("--version",), (4, 0, 0)),
    ToolSpec("tcpdump", "tcpdump", "tcpdump", "tcpdump",
             "Network", "Wired and monitor capture recording",
             ("--version",), (4, 99, 0)),
    ToolSpec("responder", "Responder", "Responder", "responder",
             "Network", "LLMNR/NBT-NS/mDNS poisoning lab",
             ("--version",), None),
    ToolSpec("nxc", "NetExec", "nxc", "netexec",
             "Network", "SMB/SSH credential tests",
             ("--version",), (1, 3, 0)),
    ToolSpec("arp-scan", "arp-scan", "arp-scan", "arp-scan",
             "Network", "Layer-2 host discovery on Ethernet",
             ("--version",), None),
    ToolSpec("rtl_433", "rtl_433", "rtl_433", "rtl-433",
             "RF / Sensors", "315/433/915 MHz sensor and remote decoding",
             ("--version",), (23, 11, 0)),
    ToolSpec("rtl_power", "rtl_power", "rtl_power", "rtl-sdr",
             "RF / Sensors", "RTL-SDR spectrum power scans",
             ("--help",), None),
    ToolSpec("bluetoothctl", "BlueZ tools", "bluetoothctl", "bluez",
             "Bluetooth", "BLE/Classic scan, inventory and GATT",
             ("--version",), (5, 64, 0)),
    ToolSpec("btmgmt", "btmgmt", "btmgmt", "bluez",
             "Bluetooth", "Raw HCI management and LE discovery",
             ("--version",), None),
)

SPEC_BY_KEY = {spec.key: spec for spec in SPECS}


@dataclass
class ToolStatus:
    key: str
    name: str
    group: str
    package: str
    purpose: str
    binary: str
    path: str = ""
    present: bool = False
    version: tuple[int, ...] | None = None
    version_text: str = ""
    minimum_text: str = ""
    status: str = "missing"  # ok | present | outdated | missing
    line: str = ""
    note: str = ""

    @property
    def detail(self) -> str:
        if not self.present:
            return f"missing · {self.package}"
        version = self.version_text or "present"
        if self.status == "outdated":
            return f"{version} · needs {self.minimum_text}+"
        return f"{version} · {self.package}"

    @property
    def status_word(self) -> str:
        return {"ok": "ok", "present": "present", "outdated": "update",
                "missing": "missing"}.get(self.status, self.status)

    def as_dict(self) -> dict:
        data = asdict(self)
        data["version"] = list(self.version) if self.version else None
        return data


def parse_status(spec: ToolSpec, path: str | None) -> ToolStatus:
    status = ToolStatus(
        key=spec.key, name=spec.name, group=spec.group, package=spec.package,
        purpose=spec.purpose, binary=spec.binary,
        minimum_text=spec.minimum_text(), note=spec.note,
    )
    if not path:
        return status
    status.path = path
    status.present = True
    version = None
    line = ""
    if spec.version_argv:
        _rc, out, err = run([spec.binary, *spec.version_argv], timeout=4)
        text = ((out or "") + "\n" + (err or "")).strip()
        line = next((row.strip() for row in text.splitlines() if row.strip()), "")
        if text:
            version = hctools.parse_version(text)
    status.version = version
    status.version_text = hctools.version_text(version, "")
    status.line = line[:120]
    if version is not None and spec.minimum and not hctools.version_at_least(
            version, spec.minimum):
        status.status = "outdated"
    elif version is not None:
        status.status = "ok"
    else:
        status.status = "present"
    return status


def scan_statuses() -> list[ToolStatus]:
    return [parse_status(spec, tool(spec.binary)) for spec in SPECS]


def sim_statuses() -> list[ToolStatus]:
    rows: list[ToolStatus] = []
    for spec in SPECS:
        row = ToolStatus(
            key=spec.key, name=spec.name, group=spec.group,
            package=spec.package, purpose=spec.purpose,
            binary=spec.binary, path=f"/usr/bin/{spec.binary}", present=True,
            minimum_text=spec.minimum_text(), note=spec.note,
        )
        if spec.key == "hashcat":
            row.version = (7, 1, 2)
            row.version_text = "7.1.2"
            row.status = "outdated"
            row.line = "v7.1.2"
        elif spec.key in ("hcxdumptool", "hcxpcapngtool"):
            row.version = (8, 1, 1)
            row.version_text = "8.1.1"
            row.status = "ok"
            row.line = f"{spec.binary} 8.1.1"
        elif spec.key == "rtl_433":
            row.status = "missing"
            row.present = False
            row.path = ""
        elif spec.minimum:
            row.version = spec.minimum
            row.version_text = spec.minimum_text()
            row.status = "ok"
        else:
            row.status = "present"
        rows.append(row)
    return rows


def summary(rows: list[ToolStatus]) -> dict:
    present = sum(1 for row in rows if row.present)
    missing = [row for row in rows if row.status == "missing"]
    outdated = [row for row in rows if row.status == "outdated"]
    return {
        "total": len(rows),
        "present": present,
        "missing": len(missing),
        "outdated": len(outdated),
        "ok": sum(1 for row in rows if row.status in ("ok", "present")),
        "missing_packages": sorted({row.package for row in missing}),
        "outdated_packages": sorted({row.package for row in outdated}),
    }


def missing_packages(rows: list[ToolStatus]) -> list[str]:
    return summary(rows)["missing_packages"]


def outdated_packages(rows: list[ToolStatus]) -> list[str]:
    return summary(rows)["outdated_packages"]


def apt_argv(packages: list[str], upgrade: bool = False) -> list[str]:
    """Build the apt-get install/upgrade command for package names."""
    names = sorted({str(name).strip() for name in packages
                    if str(name).strip()})
    if not names:
        return []
    argv = ["apt-get", "install", "-y", "--no-install-recommends"]
    if upgrade:
        argv += ["--only-upgrade"]
    return argv + names


def run_apt_update(job) -> int:
    job.log("$ apt-get update")
    rc, out, err = run(["apt-get", "update"], timeout=120)
    for line in ((out or "") + "\n" + (err or "")).splitlines():
        if line.strip():
            job.log(line.rstrip())
    job.log(f"{'+' if rc == 0 else '!'} apt-get update exited {rc}")
    return rc


def run_install(job, packages: list[str], upgrade: bool = False) -> int:
    argv = apt_argv(packages, upgrade=upgrade)
    if not argv:
        job.log("! no packages selected")
        return 1
    job.log("$ " + " ".join(argv))
    # apt-get in the Cinder service should not stop for debconf prompts.
    import os
    import subprocess
    import time
    env = os.environ.copy()
    env["DEBIAN_FRONTEND"] = "noninteractive"
    try:
        proc = subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, text=True, bufsize=1, errors="replace",
            env=env, start_new_session=True,
        )
    except OSError as exc:
        job.log(f"!apt-get: {exc}")
        return 127
    start = time.monotonic()
    try:
        if proc.stdout is not None:
            for raw in proc.stdout:
                line = raw.rstrip()
                if line:
                    job.log(line)
                if job.cancel_event.is_set():
                    proc.terminate()
                    job.log("!cancelled")
                    break
                if time.monotonic() - start > 600:
                    proc.terminate()
                    job.log("!apt-get timed out after 600s")
                    break
        try:
            rc = proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = -1
        job.log(f"{'+' if rc == 0 else '!'} apt-get exited {rc}")
        return rc
    finally:
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except OSError:
            pass


def lines(rows: list[ToolStatus]) -> list[str]:
    stats = summary(rows)
    out = [
        "# Toolchain health",
        (f"installed {stats['present']}/{stats['total']} · "
         f"outdated {stats['outdated']} · missing {stats['missing']}"),
        "",
    ]
    for group in GROUPS:
        group_rows = [row for row in rows if row.group == group]
        if not group_rows:
            continue
        out.append(f"## {group}")
        for row in group_rows:
            marker = {"ok": "+", "present": "+", "outdated": "!",
                      "missing": "-"}.get(row.status, "?")
            version = row.version_text or ("present" if row.present else "missing")
            line = (f" {marker} {row.name:<14} {version:<10} {row.package}")
            if row.status == "outdated" and row.minimum_text:
                line += f" (needs {row.minimum_text}+)"
            out.append(line)
        out.append("")
    if stats["missing_packages"]:
        out += ["# missing packages", " ".join(stats["missing_packages"]), ""]
    if stats["outdated_packages"]:
        out += ["# packages to upgrade", " ".join(stats["outdated_packages"]), ""]
    compat = hctools.compatibility()
    if compat["warnings"]:
        out += ["# hash tool compatibility"]
        out += ["! " + warning for warning in compat["warnings"]]
    return out


def short_status() -> str:
    return "versions + apt"
