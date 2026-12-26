"""KTOX bridge: detect the suite, control its WebUI and browse its loot.

KTOX (https://github.com/wickednull/KTOX_Pi) is a separate MIT-licensed
network/purple-team suite.  Cinder does not vendor its 80k-line codebase.  This
module detects an installed copy, starts/stops its own systemd WebUI services,
shows the token URL and lists loot.

KTOX runs *outside* Cinder's radio arbiter.  The bridge refuses to start it
while Cinder owns the radio, and the UI warns that starting a KTOX attack can
conflict with Cinder's own Wi-Fi jobs.  All active use remains the operator's
responsibility and must be authorized.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import socket
import time
from dataclasses import dataclass
from pathlib import Path

from ..jobs import stream_command
from ..webui import local_addresses
from . import radio
from .capability import Capability, run, tool

WEB_PORT = 8080
SERVICE_NAMES = ("ktox-device", "ktox-webui", "ktox", "ktox-with-m5", "ktox-sdr")
TEXT_SUFFIXES = {
    ".txt", ".log", ".md", ".json", ".csv", ".conf", ".ini", ".yaml", ".yml",
    ".xml", ".out", ".sh", ".py", ".pcapng.txt",
}
CANDIDATE_DIRS = (
    "/root/KTOx",
    "/opt/KTOx",
    "/root/KTOX_Pi",
    "/opt/KTOX_Pi",
    "/usr/local/share/KTOX_Pi",
    "/home/kali/KTOX_Pi",
    "/home/kali/KTOx",
)
KTOX_REPO = "https://github.com/wickednull/KTOX_Pi.git"
KTOX_SOURCE = Path("/root/KTOX_Pi")
KTOX_TARGET = Path("/root/KTOx")
UNIT_DIR = Path("/etc/systemd/system")
CORE_APT = (
    "python3-pip", "python3-scapy", "python3-numpy", "python3-pil",
    "python3-requests", "python3-websockets", "python3-flask",
    "python3-serial", "nmap", "aircrack-ng", "iw", "wireless-tools",
    "hostapd", "dnsmasq", "hashcat", "john", "php", "procps", "tcpdump",
    "arp-scan", "dsniff", "ettercap-text-only", "hcxtools", "hcxdumptool",
    "mdk4", "net-tools", "git", "fonts-dejavu-core",
)
MODULE_CATALOG = (
    ("ktox.py", "Full TUI: ARP, MITM, recon, host scanning and NDJSON logs"),
    ("ktox_mitm.py", "DNS/DHCP spoof, HTTP sniffing, SSL strip, captive portal"),
    ("ktox_advanced.py", "HTML/JS injection, protocol sniffer, PCAP, NTLMv2 relay"),
    ("ktox_extended.py", "LLMNR/WPAD/NBT-NS, rogue SMB, topology, hash cracking"),
    ("ktox_defense.py", "Purple-team hardening and cleartext-protocol audit"),
    ("ktox_stealth.py", "IoT fingerprinter, stealth profiles and MAC rotation"),
    ("ktox_netattack.py", "ICMP redirect, IPv6 NDP/DHCPv6 and RA attacks"),
    ("ktox_wifi.py", "Monitor mode, scan, deauth, handshake, PMKID, evil twin"),
    ("ktox_dashboard.py", "Live Flask dashboard on port 9999"),
    ("ktox_repl.py", "Interactive module REPL and plugin system"),
    ("ktox_config.py", "Persistent configuration for all modules"),
    ("scan.py", "Nmap scanner helper"),
    ("spoof.py", "ARP packet crafting and injection engine"),
)


@dataclass
class Install:
    root: Path
    version: str = ""

    @property
    def entry(self) -> Path:
        for name in ("ktox.py", "ktox_device_root.py", "web_server.py"):
            path = self.root / name
            if path.is_file():
                return path
        return self.root

    @property
    def web_server(self) -> Path | None:
        path = self.root / "web_server.py"
        return path if path.is_file() else None

    @property
    def device_server(self) -> Path | None:
        for name in ("device_server.py", "ktox_device_root.py"):
            path = self.root / name
            if path.is_file():
                return path
        return None

    @property
    def loot(self) -> Path:
        return self.root / "loot"

    @property
    def token_file(self) -> Path:
        return self.root / ".webui_token"


def _version(root: Path) -> str:
    for name in ("ktox.py", "ktox_device_root.py"):
        path = root / name
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                head = fh.read(200_000)
        except OSError:
            continue
        match = re.search(r"""VERSION\s*=\s*["']([^"']+)["']""", head)
        if match:
            return match.group(1)
    return "installed"


def discover(root: Path | str | None = None) -> Install | None:
    candidates: list[Path] = []
    env = os.environ.get("KTOX_HOME", "").strip()
    if root is not None:
        candidates = [Path(root)]
    else:
        candidates = [Path(env)] if env else []
        candidates += [Path(value) for value in CANDIDATE_DIRS]
    seen: set[str] = set()
    for entry in candidates:
        try:
            candidate = entry.expanduser().resolve()
            is_dir = candidate.is_dir()
        except OSError:
            continue
        key = str(candidate)
        if key in seen or not is_dir:
            continue
        seen.add(key)
        names = ("ktox.py", "web_server.py", "ktox_device_root.py",
                 "ktox_device.py")
        if any((candidate / name).is_file() for name in names):
            return Install(root=candidate, version=_version(candidate))
    return None


def web_port() -> int:
    for name in ("RJ_WEB_PORT", "KTOX_WEB_PORT"):
        try:
            value = int(os.environ.get(name, "") or 0)
        except ValueError:
            value = 0
        if 1 <= value <= 65535:
            return value
    return WEB_PORT


def webui_token(install: Install | None) -> str:
    if install is None:
        return ""
    candidates = [install.token_file]
    if install.root != Path("/root/KTOx"):
        candidates.append(Path("/root/KTOx/.webui_token"))
    if install.root != Path("/root/KTOX_Pi"):
        candidates.append(Path("/root/KTOX_Pi/.webui_token"))
    for candidate in candidates:
        try:
            for line in candidate.read_text(
                    encoding="utf-8", errors="replace").splitlines():
                value = line.strip()
                if value and not value.startswith("#"):
                    return value
        except OSError:
            continue
    return ""


def urls() -> list[str]:
    addresses = local_addresses() or ["127.0.0.1"]
    return [f"http://{address}:{web_port()}/" for address in addresses]


def primary_url() -> str:
    return urls()[0]


def webui_running(port: int | None = None) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port or web_port()),
                                      timeout=0.4):
            return True
    except OSError:
        return False


def unit_exists(name: str) -> bool:
    if tool("systemctl") is None:
        return False
    rc, _, _ = run(["systemctl", "cat", f"{name}.service"], timeout=4)
    return rc == 0


def service_states() -> dict[str, str]:
    states = {name: "unknown" for name in SERVICE_NAMES}
    if tool("systemctl") is None:
        return states
    _rc, out, _ = run(["systemctl", "is-active"] + list(SERVICE_NAMES),
                      timeout=6)
    lines = (out or "").splitlines()
    for name, state in zip(SERVICE_NAMES, lines):
        states[name] = state.strip() or "unknown"
    return states


def start_services(install: Install | None, job) -> bool:
    if install is None:
        job.log("!KTOX is not installed")
        return False
    busy = radio.busy()
    if busy:
        job.log(f"!Cinder radio is busy with {busy}; stop it first")
        return False
    units = [name for name in ("ktox-device", "ktox-webui") if unit_exists(name)]
    if not units:
        fallback = [name for name in ("ktox-with-m5",) if unit_exists(name)]
        units = fallback
    if not units:
        job.log("!KTOX web services are not installed")
        job.log("!run: sudo bash install.sh (or scripts/install_m5_service.sh)")
        return False
    started_units: list[str] = []

    def rollback() -> None:
        for started in reversed(started_units):
            job.log(f"!rolling back {started}")
            try:
                run(["systemctl", "stop", started], timeout=20)
            except Exception:
                pass

    for name in units:
        job.log(f"$ systemctl start {name}")
        rc, out, err = run(["systemctl", "start", name], timeout=25)
        for line in ((out or "") + "\n" + (err or "")).splitlines():
            if line.strip():
                job.log(line.rstrip())
        if rc != 0:
            job.log(f"!{name} failed to start")
            rollback()
            return False
        started_units.append(name)
    port = web_port()
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if webui_running(port):
            break
        job.progress(0.5, "waiting for the WebUI")
        time.sleep(0.4)
    if not webui_running(port):
        job.log(f"!KTOX WebUI did not open on port {port}")
        rollback()
        return False
    job.log(f"+ KTOX WebUI {primary_url()}")
    token = webui_token(install)
    if token:
        job.log(f"+ token {token}")
    job.log("+ KTOX runs outside Cinder's radio arbiter")
    job.log("+ stop it before starting Cinder Wi-Fi jobs")
    job.progress(1.0, "running")
    return True


def stop_services(job) -> bool:
    if tool("systemctl") is None:
        job.log("!systemctl is missing")
        return False
    stopped = False
    for name in SERVICE_NAMES:
        if not unit_exists(name):
            continue
        job.log(f"$ systemctl stop {name}")
        rc, out, err = run(["systemctl", "stop", name], timeout=20)
        for line in ((out or "") + "\n" + (err or "")).splitlines():
            if line.strip():
                job.log(line.rstrip())
        if rc == 0:
            stopped = True
    if not stopped:
        job.log("!no KTOX services were running")
        return False
    job.log("+ KTOX services stopped")
    return True


def loot_files(install: Install | None, limit: int = 200) -> list[dict]:
    if install is None or not install.loot.is_dir():
        return []
    rows: list[dict] = []
    try:
        paths = [path for path in install.loot.rglob("*") if path.is_file()]
    except OSError:
        return []

    def mtime(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    paths.sort(key=mtime, reverse=True)
    for path in paths[:limit]:
        try:
            rel = path.relative_to(install.loot).as_posix()
            size = path.stat().st_size
        except (OSError, ValueError):
            continue
        rows.append({"path": path, "rel": rel, "size": size,
                     "name": path.name})
    return rows


def read_loot(install: Install | None, path: Path, limit: int = 64_000) -> str:
    if install is None:
        return ""
    try:
        target = Path(path).resolve()
        root = install.loot.resolve()
        if root not in target.parents and target != root:
            return ""
        if not target.is_file() or target.suffix.lower() not in TEXT_SUFFIXES:
            return ""
        with target.open("r", encoding="utf-8", errors="replace") as fh:
            return fh.read(limit)
    except OSError:
        return ""


def tool_status() -> dict[str, bool]:
    names = ("nmap", "aircrack-ng", "hostapd", "dnsmasq", "php",
             "hashcat", "tshark", "Responder")
    found = {name: tool(name) is not None for name in names}
    try:
        import importlib.util
        found["scapy"] = importlib.util.find_spec("scapy") is not None
    except Exception:
        found["scapy"] = False
    return found


APP_LAUNCHER = Path("/usr/local/bin/ktox-app")
APP_DESKTOP_DIRS = (
    Path("/usr/share/APPLaunch/applications"),
    Path("/usr/share/applications"),
)


def install_app_shortcut() -> tuple[bool, str]:
    """Create the KTOX launcher and desktop entry used by Apps/APPLaunch."""
    root = Path(__file__).resolve().parents[2]
    try:
        APP_LAUNCHER.parent.mkdir(parents=True, exist_ok=True)
        APP_LAUNCHER.write_text(
            "#!/bin/sh\n"
            f'export PYTHONPATH="{root}${{PYTHONPATH:+:$PYTHONPATH}}"\n'
            'exec /usr/bin/python3 -m cinder.ktox_app "$@"\n',
            encoding="utf-8",
        )
        APP_LAUNCHER.chmod(0o755)
        desktop_dir = next(
            (path for path in APP_DESKTOP_DIRS if path.parent.exists()),
            APP_DESKTOP_DIRS[-1],
        )
        desktop_dir.mkdir(parents=True, exist_ok=True)
        target = desktop_dir / "ktox.desktop"
        target.write_text(
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=KTOX\n"
            "Comment=KTOX network and purple-team suite\n"
            f"Exec={APP_LAUNCHER}\n"
            "Icon=utilities-terminal\n"
            "Terminal=false\n"
            "Categories=Network;Security;\n",
            encoding="utf-8",
        )
        target.chmod(0o644)
        return True, f"KTOX added to Apps ({desktop_dir.name})"
    except OSError as exc:
        return False, f"app shortcut: {exc}"


def _write_units(root: Path) -> None:
    UNIT_DIR.mkdir(parents=True, exist_ok=True)
    env = (
        f"Environment=RJ_FRAME_PATH=/dev/shm/ktox_last.jpg\n"
        f"Environment=RJ_WS_TOKEN_FILE={root}/.webui_token\n"
        f"Environment=RJ_WEB_AUTH_SECRET_FILE={root}/.webui_session_secret\n"
        f"Environment=RJ_WEB_AUTH_FILE={root}/.webui_auth.json\n"
        "Environment=PYTHONUNBUFFERED=1\n"
    )
    device = (
        "[Unit]\n"
        "Description=KTOX device WebSocket server\n"
        "After=network.target\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={root}\n"
        f"ExecStart=/usr/bin/python3 {root}/device_server.py\n"
        "Restart=on-failure\n"
        "User=root\n"
        + env
        + "[Install]\nWantedBy=multi-user.target\n"
    )
    web = (
        "[Unit]\n"
        "Description=KTOX WebUI HTTP server\n"
        "After=ktox-device.service network-online.target\n"
        "Wants=network-online.target\n"
        "Requires=ktox-device.service\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={root}\n"
        f"ExecStart=/usr/bin/python3 {root}/web_server.py\n"
        "Restart=on-failure\n"
        "User=root\n"
        + env
        + "[Install]\nWantedBy=multi-user.target\n"
    )
    (UNIT_DIR / "ktox-device.service").write_text(device, encoding="utf-8")
    (UNIT_DIR / "ktox-webui.service").write_text(web, encoding="utf-8")


def _write_tokens(root: Path) -> None:
    for name in (".webui_token", ".webui_session_secret"):
        path = root / name
        try:
            if path.is_file() and path.stat().st_size:
                continue
            path.write_text(secrets.token_urlsafe(48) + "\n", encoding="utf-8")
            path.chmod(0o600)
        except OSError:
            pass


def install(job) -> bool:
    """Clone and install KTOX's runtime on this device.

    This is a tailored headless install: it does not enable KTOX's Waveshare
    LCD unit, SSH/root changes, Nexmon or autologin.  It installs the device
    server, WebUI units, core packages, tokens and the native Apps shortcut.
    """
    if os.geteuid() != 0:
        job.log("!run Cinder as root to install KTOX")
        return False
    busy = radio.busy()
    if busy:
        job.log(f"!Cinder radio is busy with {busy}; stop it first")
        return False
    existing = discover()
    try:
        already = (existing is not None
                   and existing.root.resolve() == KTOX_TARGET.resolve())
    except OSError:
        already = False
    if already:
        ok, message = install_app_shortcut()
        job.log(("+" if ok else "!") + message)
        job.log(f"+ KTOX already installed at {existing.root}")
        job.progress(1.0, "already installed")
        return True

    if not (KTOX_SOURCE / "ktox.py").is_file():
        if tool("git") is None:
            job.log("!git is not installed; cannot download KTOX")
            return False
        job.progress(0.05, "cloning KTOX")
        rc = stream_command(
            job, ["git", "clone", "--depth", "1", KTOX_REPO, str(KTOX_SOURCE)],
            timeout=900,
        )
        if rc != 0 or not (KTOX_SOURCE / "ktox.py").is_file():
            job.log("!KTOX download failed")
            return False
    else:
        job.log(f"+ using source {KTOX_SOURCE}")

    job.progress(0.2, "copying files")
    try:
        KTOX_TARGET.mkdir(parents=True, exist_ok=True)
        if KTOX_SOURCE.resolve() != KTOX_TARGET.resolve():
            shutil.copytree(
                KTOX_SOURCE, KTOX_TARGET, dirs_exist_ok=True,
                ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"),
            )
        for name in ("loot", "loot/MITM", "loot/Nmap", "loot/payloads"):
            (KTOX_TARGET / name).mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        job.log(f"!copy failed: {exc}")
        return False
    if str(KTOX_TARGET).startswith("/root/"):
        try:
            compat = Path("/root/Raspyjack")
            if not compat.exists():
                compat.symlink_to(KTOX_TARGET)
                job.log("+ /root/Raspyjack payload-compat symlink")
        except OSError:
            pass

    if tool("apt-get"):
        job.progress(0.3, "installing packages")
        env = os.environ.copy()
        env["DEBIAN_FRONTEND"] = "noninteractive"
        stream_command(job, ["apt-get", "update", "-qq"], timeout=300, env=env)
        rc = stream_command(
            job, ["apt-get", "install", "-y", "--no-install-recommends",
                  *CORE_APT], timeout=1200, env=env,
        )
        if rc != 0:
            job.log("!some packages failed; KTOX will report missing tools")
    if tool("pip3"):
        job.progress(0.65, "installing Python modules")
        rc = stream_command(
            job, ["pip3", "install", "--break-system-packages", "-r",
                  str(KTOX_TARGET / "requirements.txt")], timeout=1200,
        )
        if rc != 0:
            job.log("!some Python modules failed; KTOX will report them")

    job.progress(0.85, "configuring")
    _write_tokens(KTOX_TARGET)
    try:
        _write_units(KTOX_TARGET)
    except OSError as exc:
        job.log(f"!could not write services: {exc}")
    if tool("systemctl"):
        run(["systemctl", "daemon-reload"], timeout=20)
    ok, message = install_app_shortcut()
    job.log(("+" if ok else "!") + message)
    installed = discover(Path(KTOX_TARGET))
    if installed is None:
        job.log("!KTOX install did not produce a usable tree")
        return False
    job.log(f"+ KTOX {installed.version} at {installed.root}")
    job.log("+ KTOX is now in Apps; use KTOX WebUI from Settings if wanted")
    job.progress(1.0, "installed")
    return True


def ensure_app_entry() -> bool:
    """Make sure the KTOX app entry exists, without reinstalling KTOX."""
    try:
        desktop = next(
            (path / "ktox.desktop" for path in APP_DESKTOP_DIRS
             if (path / "ktox.desktop").is_file()),
            None,
        )
        if desktop is not None and APP_LAUNCHER.is_file():
            return True
    except OSError:
        pass
    ok, _ = install_app_shortcut()
    return ok


def capability() -> Capability:
    install = discover()
    if install is None:
        return Capability("ktox", "KTOX", "unavailable",
                          "not installed; see docs/ktox.md", [])
    missing = [name for name, ok in tool_status().items() if not ok]
    if missing:
        return Capability("ktox", "KTOX", "degraded",
                          f"{install.root}; missing " + ", ".join(missing[:4]),
                          missing)
    return Capability("ktox", "KTOX", "ready",
                      f"{install.root}; WebUI services and tools present", [])


def status_lines(install: Install | None) -> list[str]:
    if install is None:
        return [
            "# KTOX",
            "status   not installed",
            "",
            "Install KTOX from GitHub:",
            "github.com/wickednull/KTOX_Pi",
            "",
            "KTOX targets Kali ARM64. The Cardputer",
            "Zero can run its headless WebUI and",
            "payloads, but not the Waveshare LCD HAT",
            "or its GPIO joystick.",
            "",
            "See Install / update for commands.",
        ]
    states = service_states()
    lines = [
        "# KTOX",
        f"path     {install.root}",
        f"version  {install.version or 'installed'}",
        f"webui    {primary_url()}",
        f"port     {web_port()}",
        f"token    {webui_token(install) or 'set on first login'}",
        f"loot     {install.loot}",
        "",
        "# services",
    ]
    for name in SERVICE_NAMES:
        state = states.get(name, "unknown")
        lines.append(f"{name:<14} {state}")
    lines += ["", "# tools"]
    for name, ok in tool_status().items():
        lines.append(f"{name:<14} {'ready' if ok else 'missing'}")
    lines += [
        "",
        "KTOX runs outside Cinder's radio",
        "arbiter. Stop Cinder Recon/Attack Lab",
        "before starting a KTOX radio attack,",
        "and stop KTOX before resuming them.",
    ]
    return lines


def install_lines() -> list[str]:
    return [
        "# Install KTOX",
        "",
        "KTOX is a separate MIT-licensed suite by",
        "wickednull. Cinder does not bundle it.",
        "",
        "git clone https://github.com/wickednull/KTOX_Pi",
        "cd KTOX_Pi",
        "sudo bash install.sh",
        "",
        "For only the headless WebUI on a",
        "Cardputer Zero, use the M5 service helper:",
        "",
        "sudo bash scripts/install_m5_service.sh",
        "",
        "The installer expects Kali ARM64 and",
        "installs nmap, aircrack-ng, hostapd,",
        "dnsmasq, hashcat, scapy and friends.",
        "",
        "KTOX's WebUI is port 8080. Cinder's",
        "virtual Cardputer is port 8081, so they",
        "can run together.",
        "",
        "If 8080 is already used by darkcard-web,",
        "stop that service first.",
    ]


def safety_lines() -> list[str]:
    return [
        "# KTOX / authorized testing only",
        "",
        "KTOX contains ARP/MITM, Wi-Fi, Bluetooth,",
        "DoS, credential-capture and evil-portal",
        "tools. Use it only on networks and clients",
        "you own or have written permission to test.",
        "",
        "Cinder's scope checks and radio lease do",
        "not automatically cover KTOX. The bridge:",
        "",
        "- refuses to start while Cinder owns the radio",
        "- requires an explicit confirmation",
        "- shows the KTOX WebUI token",
        "- never starts a KTOX attack itself",
        "",
        "Stop Cinder Recon/Attack Lab before using",
        "KTOX Wi-Fi tools, and stop KTOX before",
        "resuming Cinder Wi-Fi work.",
        "",
        "KTOX WebUI: 8080",
        "Cinder WebUI: 8081",
        "Wi-Fi Ops dashboard: 8090",
    ]


def module_lines() -> list[str]:
    lines = ["# KTOX modules", "", "Installed suite entry points:"]
    for script, detail in MODULE_CATALOG:
        lines += [f"  {script}", f"    {detail}"]
    lines += [
        "",
        "The full interactive TUI is:",
        "  sudo python3 <ktox>/ktox.py",
        "over SSH or the device terminal.",
        "The WebUI is the touch-friendly path.",
    ]
    return lines
