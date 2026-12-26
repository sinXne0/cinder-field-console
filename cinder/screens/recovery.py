"""Help, first aid, diagnostics and recovery guidance."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from ..hardware.capability import run
from ..hardware import system
from ..version import __version__
from ..ui.widgets import MenuItem
from .base import HelpScreen, ListScreen, TextScreen
from .run import run_output


class RecoveryScreen(ListScreen):
    title = "Help / Recovery"
    breadcrumb = "Help"
    subtitle = "Keyboard guide, live diagnostics and reflash instructions."

    def on_enter(self) -> None:
        items = [
            MenuItem("Quick start", "keys and flow", status="available", icon="help"),
            MenuItem("Key map", "built-in keyboard", status="available", icon="help"),
            MenuItem("Run diagnostics", "live checks", status="available", icon="shield"),
            MenuItem("First aid", "common failures", status="available", icon="shield"),
            MenuItem("Recovery / reflash", "SD card", status="available", icon="power"),
            MenuItem("Project docs", "what was tested", status="available", icon="logs"),
        ]
        self.set_items(items, keep=True)

    def refresh(self) -> None:
        self.on_enter()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Quick start":
            self.app.push(TextScreen(self.app, "Quick start", QUICK_START, "Help / Quick start"))
        elif item.label == "Key map":
            self.app.push(HelpScreen(self.app))
        elif item.label == "Run diagnostics":
            run_output(self.app, "Diagnostics", lambda job: _diagnostics(self.app, job),
                       "Help / Diagnostics", timeout=20)
        elif item.label == "First aid":
            self.app.push(TextScreen(self.app, "First aid", FIRST_AID, "Help / First aid"))
        elif item.label == "Recovery / reflash":
            self.app.push(TextScreen(self.app, "Recovery", RECOVERY, "Help / Recovery"))
        elif item.label == "Project docs":
            self.app.push(TextScreen(self.app, "Project docs", DOCS, "Help / Docs"))


def _diagnostics(app, job) -> int:
    job.log("# CINDER diagnostics")
    job.log(f"version      {__version__}")
    job.log(f"python       {sys.version.split()[0]}")
    job.log(f"board        {system.board_model()}")
    job.log(f"kernel       {system.kernel()}")
    job.log(f"data         {app.paths.data}")
    job.log(f"logs         {app.paths.logs}")
    job.progress(0.15, "paths")
    checks = [
        ("display node", Path("/dev/fb0")),
        ("keyboard node", Path("/dev/input")),
        ("settings dir", app.paths.data),
        ("log dir", app.paths.logs),
    ]
    for name, path in checks:
        job.log(("+ " if path.exists() else "! ") + f"{name:<14} {path} "
                + ("present" if path.exists() else "missing"))
    job.progress(0.3, "hardware")
    for key in ("display", "keyboard", "wifi", "bluetooth", "net", "ir",
                "gpio", "usb", "audio", "camera", "power", "payloads"):
        cap = app.caps.get(key)
        if cap is None:
            continue
        mark = "+" if cap.ok else "!"
        job.log(f"{mark} {cap.label:<14} {cap.status:<12} {cap.detail}")
    job.progress(0.55, "tools")
    tools = ["nmcli", "iw", "bluetoothctl", "ping", "curl", "traceroute", "nmap",
             "tcpdump", "mode2", "irsend", "lircd", "gpiodetect", "gpioinfo",
             "gpioget", "i2cdetect", "lsusb", "lsblk", "aplay", "arecord",
             "rpicam-still", "libcamera-still", "python3"]
    for name in tools:
        job.log(("+ " if shutil.which(name) else "- ") + name)
    job.progress(0.8, "storage")
    try:
        import shutil as _shutil
        usage = _shutil.disk_usage("/")
        job.log(f"root free    {usage.free // (1024**3)} GiB of {usage.total // (1024**3)} GiB")
        job.log(f"data writable {_writable(app.paths.data)}")
    except OSError as exc:
        job.log(f"!storage check: {exc}")
    rc, out, _ = run(["ip", "-br", "addr"], timeout=3)
    job.log("")
    job.log("# addresses")
    for line in (out.splitlines() if rc == 0 else ["ip unavailable"]):
        job.log(line)
    job.log("")
    job.log("Diagnostics never transmit. Physical paths still")
    job.log("need a hardware run before they can be called ready.")
    job.progress(1.0, "done")
    return 0


def _writable(path: Path) -> str:
    probe = path / ".cinder-write-test"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return "yes"
    except OSError:
        return "no"


QUICK_START = [
    "# home",
    "The dashboard is a category carousel.",
    "Left/right picks a module card, up/down",
    "changes category; Enter opens it.",
    "",
    "# inside a module",
    "up/down   move the selection",
    "enter     open or run",
    "esc       go back",
    "r         refresh a list or scan",
    "/         filter the current list",
    "?         key help",
    "",
    "# active actions",
    "Anything labelled ACTIVE transmits or",
    "changes hardware. CINDER asks first and",
    "the target must be inside the scope",
    "allowlist in Settings.",
    "",
    "# stop something",
    "Inside a running job, Esc cancels it.",
    "Payloads also honour a short stop grace",
    "period and are killed by process group.",
]

FIRST_AID = [
    "# panel is black",
    "1. Hold the power key, release after 2s.",
    "2. Charge USB-C2 for 20 minutes.",
    "3. Reflash the SD image (see Recovery).",
    "",
    "# keys do nothing",
    "The UI reads /dev/input/event* directly.",
    "Run Help / Recovery / Diagnostics and",
    "confirm the keyboard node is present.",
    "If you are at a console, check dmesg for",
    "tca8418 probe errors.",
    "",
    "# Wi-Fi tools unavailable",
    "Confirm nmcli and iw exist and that the",
    "interface is not rfkill-blocked:",
    "  rfkill list",
    "  nmcli dev status",
    "",
    "# Bluetooth unavailable",
    "Check bluetooth.service and rfkill.",
    "CINDER only reads the adapter and runs",
    "confirmed discovery; it does not pair.",
    "",
    "# payload fails to start",
    "Check the manifest risk field, entry",
    "name and requires list. Try Dry run.",
    "Missing tools are reported by name.",
    "",
    "# no space left",
    "Delete old logs and captures from the",
    "Logs and Media modules, then reboot.",
]

RECOVERY = [
    "# before you reflash",
    "Back up anything you created under:",
    "  /var/lib/cinder",
    "  /var/log/cinder",
    "",
    "# reflash from a computer",
    "1. Power the device off.",
    "2. Remove the microSD card.",
    "3. Write the CINDER image to the card",
    "   with Raspberry Pi Imager, balenaEtcher",
    "   or:",
    "   sudo dd if=cinder-cardputerzero.img \\",
    "     of=/dev/sdX bs=4M conv=fsync status=progress",
    "4. Eject, insert, power on.",
    "",
    "# if the image will not boot",
    "Check the checksum published with the",
    "image. Re-download rather than reuse a",
    "partial file.  Try a different, good",
    "quality card (8 GB or larger).",
    "",
    "# what reflashing erases",
    "The whole card, including user payloads",
    "and logs. Copy them off first.",
]

DOCS = [
    "# project",
    "CINDER -- Field Console",
    "An independent handheld security-testing",
    "interface for the M5Stack CardputerZero.",
    "",
    "# documents",
    "docs/research.md       hardware sources",
    "docs/compatibility.md  tested / unverified",
    "docs/payload-api.md    payload SDK",
    "docs/install.md        host install",
    "docs/flashing.md       SD card image",
    "docs/recovery.md       recovery steps",
    "docs/testing.md        test results",
    "docs/troubleshooting.md",
    "CHANGELOG.md",
    "",
    "# honesty",
    "This build has not been run on physical",
    "CardputerZero hardware. Every hardware",
    "path is marked UNVERIFIED until it is.",
]
