"""Cinder Plug: USB Ethernet implant control screen."""

from __future__ import annotations

from pathlib import Path

from ..hardware import badusb, plug
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen

_HELP = [
    "# What Cinder Plug does",
    "Plugging the CardputerZero into a target's",
    "USB port presents a USB Ethernet adapter.",
    "Cinder becomes the target's DHCP and DNS",
    "gateway on 10.55.0.1/24.",
    "",
    "# Modes",
    "Capture       records traffic to a pcap",
    "Share internet forwards the target through",
    "              Cinder's own Wi-Fi/Ethernet",
    "Captive page  answers DNS with the local",
    "              sign-in page and logs submits",
    "HID payload   plugs in as Ethernet plus a",
    "              USB keyboard and types a",
    "              selected DuckyScript",
    "WPAD proxy    advertises a PAC file and",
    "              proxies browser traffic via",
    "              mitmdump on port 8080",
    "",
    "# Before you start",
    "1. Move the left USB switch up/top",
    "   (DEVICE/SLAVE).",
    "2. Use the right USB-C port and a data",
    "   cable to the target.",
    "3. ECM works on Linux/macOS; RNDIS is",
    "   for Windows.",
    "",
    "# Safety",
    "Only plug into systems you own or have",
    "written authorization to test. Stop removes",
    "the interface, DHCP, capture and NAT rules.",
]

_ETHICS = (
    "Start the USB Ethernet implant on the target connected to the right "
    "USB-C port?\n\n"
    "The target will see a new network adapter and use Cinder as its DHCP, "
    "DNS and possibly internet gateway. Captured traffic and portal form "
    "submissions are stored locally.\n\n"
    "Use only on systems you own or have written authorization to test."
)


class PlugScreen(ListScreen):
    title = "Cinder Plug"
    breadcrumb = "Network / Plug"
    subtitle = "USB Ethernet implant: DHCP, DNS, capture, NAT and portal."
    key_hints = (("up/down", "Move"), ("enter", "Select"),
                 ("r", "Refresh"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.mode = "ecm"

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        status, detail = plug.capability()
        state = plug.status(self.app.paths)
        running = bool(state["active"])
        iface = str(state["iface"] or "not attached")
        ip = str(state["ip"] or "no address")
        pcap = state["pcap"]
        pcap_text = f"{pcap.name} · {state['pcap_size']} B" if pcap else "not recording"
        self.subtitle = ("Implant active on " + iface if running else detail)
        items = [
            MenuItem("Status", f"{iface} · {ip}" if running else "idle",
                     status="available" if running else "unverified", icon="usb"),
            MenuItem("Mode", plug.MODES.get(self.mode, self.mode),
                     status="available", icon="settings"),
            MenuItem("Start capture", "USB Ethernet + pcap",
                     status=status, enabled=status == "ready" and not running,
                     reason=detail if status != "ready" else "already active",
                     icon="ir", data={"start": "capture"}),
            MenuItem("Start + share internet", "NAT the target through Cinder",
                     status=status, enabled=status == "ready" and not running,
                     reason=detail if status != "ready" else "already active",
                     icon="net", data={"start": "nat"}),
            MenuItem("Start + captive page", "DNS redirect + sign-in page",
                     status=status, enabled=status == "ready" and not running,
                     reason=detail if status != "ready" else "already active",
                     icon="shield", data={"start": "portal"}),
            MenuItem("Start + WPAD proxy", "PAC + mitmdump on 8080",
                     status=status, enabled=status == "ready" and not running,
                     reason=detail if status != "ready" else "already active",
                     icon="net", data={"start": "proxy"}),
            MenuItem("Start + HID payload", "Ethernet + USB keyboard",
                     status=status, enabled=status == "ready" and not running,
                     reason=detail if status != "ready" else "already active",
                     icon="code", data={"start": "drop"}),
            MenuItem("Stop and clean up", "remove interface, DHCP, NAT",
                     status="available" if running else "unavailable",
                     enabled=running, reason="not active", icon="power"),
            MenuItem("Captured traffic", str(pcap_text), status="available", icon="logs"),
            MenuItem("Clients / leases", f"{len(state['leases'])} seen",
                     status="available", icon="net"),
            MenuItem("How it works", "wiring + modes", status="available", icon="help"),
        ]
        if not running and status != "ready":
            for item in items[2:5]:
                item.enabled = False
                item.reason = detail
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Mode":
            self.mode = "rndis" if self.mode == "ecm" else "ecm"
            self.app.toast(plug.MODES[self.mode])
            self._build()
            return
        if isinstance(item.data, dict) and item.data.get("start"):
            kind = str(item.data["start"])
            if kind == "drop":
                self.app.push(PlugScriptsScreen(self.app, self._confirm_drop))
                return
            self.app.require_active(
                "", _ETHICS, lambda: self._start(kind,
                                                 portal=kind == "portal",
                                                 nat=kind == "nat",
                                                 proxy=kind == "proxy"),
                confirm_key="PLUG", confirm_label="Start Plug")
            return
        if item.label == "Stop and clean up":
            plug.stop()
            self.app.toast("Cinder Plug stopped")
            self.refresh()
            return
        if item.label == "Status":
            state = plug.status(self.app.paths)
            lines = [
                "# Cinder Plug status",
                f"active    {state['active']}",
                f"interface {state['iface'] or 'none'}",
                f"address   {state['ip'] or 'none'}",
                f"mode      {state['mode'] or self.mode}",
                f"portal    {'yes' if state['portal'] else 'no'}",
                f"NAT       {state['nat'] or 'off'}",
                "",
                "# leases",
            ] + (list(state["leases"]) or ["none"])
            self.app.push(TextScreen(self.app, "Plug status", lines,
                                     "Network / Plug"))
            return
        if item.label == "Captured traffic":
            state = plug.status(self.app.paths)
            pcap = state["pcap"]
            lines = [
                "# captured traffic",
                f"file   {pcap}" if pcap else "file   no capture",
                f"size   {state['pcap_size']} bytes",
                "",
                "Open the pcap in Wireshark on a laptop.",
                "The file is under /var/lib/cinder/loot/plug.",
                "Use System → Loot to preview or delete it.",
            ]
            self.app.push(TextScreen(self.app, "Plug capture", lines,
                                     "Network / Plug"))
            return
        if item.label == "Clients / leases":
            state = plug.status(self.app.paths)
            lines = ["# clients"] + (list(state["leases"]) or ["none connected"])
            self.app.push(TextScreen(self.app, "Plug clients", lines,
                                     "Network / Plug"))
            return
        if item.label == "How it works":
            self.app.push(TextScreen(self.app, "Cinder Plug help", _HELP,
                                     "Network / Plug / Help"))

    def _confirm_drop(self, script: Path) -> None:
        self.app.require_active(
            "", _ETHICS + f"\n\nHID payload: {script.name}",
            lambda: self._start("drop", script=script),
            confirm_key="PLUG", confirm_label="Start Drop")

    def _start(self, kind: str, portal: bool = False, nat: bool = False,
               proxy: bool = False, script: Path | None = None) -> None:
        if self.app.radio_sim:
            self.app.toast("virtual device: USB gadget disabled")
            return

        def work(job):
            job.log("# starting Cinder Plug")
            iface = plug.start(self.app.paths, mode=self.mode, portal=portal,
                               nat=nat, proxy=proxy, hid=kind == "drop",
                               script=script, job=job)
            job.progress(1.0, "done")
            self.app.log.event("plug", "start", iface=iface, mode=self.mode,
                               portal=portal, nat=nat, proxy=proxy,
                               hid=kind == "drop", script=script.name if script else "")
            return iface

        self.start("Cinder Plug", work, on_done=self._started, timeout=30)

    def _started(self, result) -> None:
        iface = str(result or "")
        self.app.toast(f"Plug active on {iface}" if iface else "Plug failed")
        self.refresh()


class PlugScriptsScreen(ListScreen):
    title = "Plug HID payload"
    breadcrumb = "Network / Plug / HID"
    empty_text = "No DuckyScript files. Add one under Payloads → BadUSB."

    def __init__(self, app, on_pick):
        super().__init__(app)
        self.on_pick = on_pick

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        items = []
        for path, builtin, category in badusb.script_entries(self.app.paths):
            items.append(MenuItem(
                path.stem,
                f"{badusb.category_label(category)} · "
                f"{'example' if builtin else 'user'}",
                status="available", icon="code", data=path,
            ))
        self.set_items(items, keep=False)

    def on_activate(self, item: MenuItem) -> None:
        if isinstance(item.data, Path):
            self.app.pop()
            self.on_pick(item.data)
