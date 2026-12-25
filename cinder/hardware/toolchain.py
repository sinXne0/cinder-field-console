"""Toolchain health: audit installed security tools and update them.

Cinder's OTA feed updates Cinder itself, not the Kali packages underneath it.
This module reports versions of the external tools Cinder drives, flags
missing or outdated packages (for example hcxtools 8.x / hashcat 8.x for
FT-PSK hashes), and builds confirmed apt install/upgrade commands.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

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


# -- self-test and source-build helpers -------------------------------------

SOURCE_RECIPES: dict[str, dict] = {
    "hashcat": {
        "name": "hashcat", "repo": "https://github.com/hashcat/hashcat.git",
        "deps": ["git", "build-essential", "libssl-dev", "zlib1g-dev",
                 "opencl-headers", "ocl-icd-opencl-dev"],
        "build": [["make", "-j2"]],
        "install": [["make", "install"]],
        "note": "Builds the latest hashcat (8.x) from the official repository.",
    },
    "hcxdumptool": {
        "name": "hcxdumptool",
        "repo": "https://github.com/ZerBea/hcxdumptool.git",
        "deps": ["git", "build-essential", "libcurl4-openssl-dev",
                 "libssl-dev"],
        "build": [["make", "-j2"]],
        "install": [["make", "install"]],
        "note": "Builds hcxdumptool 8.x; produces WPA*03/WPA*04 frames.",
    },
    "hcxpcapngtool": {
        "name": "hcxtools", "binary": "hcxpcapngtool",
        "repo": "https://github.com/ZerBea/hcxtools.git",
        "deps": ["git", "build-essential", "libcurl4-openssl-dev",
                 "libssl-dev", "zlib1g-dev"],
        "build": [["make", "-j2"]],
        "install": [["make", "install"]],
        "note": "Builds hcxtools (hcxpcapngtool and friends) 8.x.",
    },
    "rtl_433": {
        "name": "rtl_433",
        "repo": "https://github.com/merbanan/rtl_433.git",
        "deps": ["git", "cmake", "build-essential", "librtlsdr-dev",
                 "libusb-1.0-0-dev"],
        "build": [["cmake", "-B", "build"], ["cmake", "--build", "build", "-j2"]],
        "install": [["cmake", "--install", "build"]],
        "note": "Builds rtl_433 from upstream with RTL-SDR support.",
    },
    "bettercap": {
        "name": "bettercap",
        "repo": "https://github.com/bettercap/bettercap.git",
        "deps": ["git", "golang-go", "libpcap-dev", "libusb-1.0-0-dev"],
        "build": [["make", "build"]],
        "install": [["make", "install"]],
        "note": "Builds bettercap with Go; needs network for Go modules.",
    },
}


def selftest(key: str) -> tuple[bool, list[str]]:
    """Run a focused version/behaviour probe for one selected tool."""
    spec = SPEC_BY_KEY.get(str(key))
    if spec is None:
        return False, [f"# self-test: {key}", "!unknown tool"]
    path = tool(spec.binary)
    lines = [
        f"# self-test: {spec.name}",
        f"package    {spec.package}",
        f"binary     {path or 'missing'}",
        f"purpose    {spec.purpose}",
        f"minimum    {spec.minimum_text() or 'none'}",
        "",
    ]
    if not path:
        lines.append(f"! {spec.binary} is not installed")
        lines.append(f"  install with: apt-get install {spec.package}")
        return False, lines
    if not spec.version_argv:
        lines.append("+ binary present (no version probe defined)")
        return True, lines
    argv = [spec.binary, *spec.version_argv]
    rc, out, err = run(argv, timeout=8)
    text = ((out or "") + "\n" + (err or "")).strip()
    first = next((row.strip() for row in text.splitlines() if row.strip()), "")
    version = hctools.parse_version(text) if text else None
    version_text = hctools.version_text(version, "") if version else ""
    lines += [
        f"command    {' '.join(argv)}",
        f"exit       {rc}",
        f"output     {first[:120] or '(no output)'}",
        f"version    {version_text or 'not reported'}",
    ]
    if spec.minimum and version is not None and not hctools.version_at_least(
            version, spec.minimum):
        lines += ["", (f"! version {version_text} is below the required "
                       f"{spec.minimum_text()}+"),
                  "  build from source (press b) or upgrade via apt."]
        return False, lines
    if not text and rc != 0:
        lines += ["", f"! probe exited {rc} without output"]
        return False, lines
    if rc != 0:
        lines += ["", f"! probe exited {rc} (output captured above)"]
        return False, lines
    lines += ["", "+ self-test passed"]
    return True, lines


def source_recipes_lines() -> list[str]:
    lines = [
        "# Source-build helper",
        "Some tools need a newer release than the",
        "distro package (hashcat 8, hcxtools 8,",
        "rtl_433). Cinder can clone the official",
        "repository and build it as a confirmed",
        "active action.",
        "",
        "Select a tool in Toolchain and press b,",
        "or pick one of the supported builds:",
        "",
    ]
    for key, recipe in SOURCE_RECIPES.items():
        lines.append(f"- {recipe['name']} ({key})")
        lines.append(f"  {recipe['repo']}")
        lines.append(f"  {recipe['note']}")
    lines += [
        "",
        "Builds run as the Cinder service user and",
        "stream on the Output screen. apt-get",
        "installs build dependencies first; the",
        "source tree is removed after install.",
        "Network access is required and each",
        "build asks for confirmation.",
    ]
    return lines


def source_recipe_lines(key: str) -> list[str]:
    recipe = SOURCE_RECIPES.get(str(key))
    if recipe is None:
        return [f"# Source build: {key}", "", "No source recipe for this tool."]
    lines = [
        f"# Source build: {key}",
        f"repository  {recipe['repo']}",
        f"packages    {' '.join(recipe['deps'])}",
        f"note        {recipe['note']}",
        "",
        "# steps",
        "apt-get update",
        f"apt-get install -y --no-install-recommends {' '.join(recipe['deps'])}",
        f"git clone --depth 1 {recipe['repo']} <tmp>/{recipe['name']}",
    ]
    for argv in recipe["build"] + recipe["install"]:
        lines.append(" ".join(argv))
    lines += ["", "Select the tool in Toolchain and press b to run."]
    return lines


def _stream_step(job, argv: list[str], cwd) -> int:
    from ..jobs import stream_command
    env = dict(os.environ)
    env["DEBIAN_FRONTEND"] = "noninteractive"
    return stream_command(job, argv, timeout=1800, env=env,
                          cwd=str(cwd) if cwd else None)


def run_source_build(job, key: str, work_dir: str | Path | None = None,
                     runner=None) -> int:
    """Clone and build a supported tool from its official repository."""
    recipe = SOURCE_RECIPES.get(str(key))
    if recipe is None:
        job.log(f"! no source recipe for {key}")
        job.progress(1.0, "unsupported")
        return 2
    runner = runner or _stream_step
    if tool("git") is None:
        job.log("! git is not installed")
        job.progress(1.0, "failed")
        return 127
    created = work_dir is None
    root = Path(work_dir) if work_dir is not None else Path(
        tempfile.mkdtemp(prefix="cinder-src-"))
    root.mkdir(parents=True, exist_ok=True)
    dest = root / recipe["name"]
    rc = 0
    try:
        job.log(f"# source build: {key} ({recipe['repo']})")
        job.progress(0.05, "dependencies")
        if tool("apt-get") is not None:
            rc = runner(job, ["apt-get", "update"], None)
            if rc != 0:
                job.log("! apt-get update failed")
                job.progress(1.0, "failed")
                return rc
            rc = runner(job, ["apt-get", "install", "-y",
                              "--no-install-recommends", *recipe["deps"]],
                        None)
            if rc != 0:
                job.log("! build dependencies failed to install")
                job.progress(1.0, "failed")
                return rc
        else:
            job.log("! apt-get missing; relying on already-installed deps")
        job.progress(0.25, "cloning")
        clone_argv = ["git", "clone", "--depth", "1", recipe["repo"],
                      str(dest)]
        rc = runner(job, clone_argv, root)
        if rc != 0:
            job.log("! git clone failed")
            job.progress(1.0, "failed")
            return rc
        total = len(recipe["build"]) + len(recipe["install"])
        done = 0
        for argv in recipe["build"]:
            job.progress(0.3 + 0.5 * done / max(1, total),
                         "building " + argv[0])
            rc = runner(job, list(argv), dest)
            done += 1
            if rc != 0:
                job.log(f"! build failed: {' '.join(argv)}")
                job.progress(1.0, "failed")
                return rc
        for argv in recipe["install"]:
            job.progress(0.8, "installing")
            rc = runner(job, list(argv), dest)
            done += 1
            if rc != 0:
                job.log(f"! install failed: {' '.join(argv)}")
                job.progress(1.0, "failed")
                return rc
        job.log(f"+ source build complete: {recipe.get('binary', key)}")
        job.progress(1.0, "done")
        return 0
    finally:
        if created:
            shutil.rmtree(root, ignore_errors=True)
