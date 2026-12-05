"""Ethernet LAN Ops: discovery, scans, SMB, Responder and capture."""

from __future__ import annotations

from ..hardware import lanops
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .loot import LootScreen
from .run import run_output


class LanOpsScreen(ListScreen):
    title = "LAN Ops"
    breadcrumb = "Network / LAN Ops"
    subtitle = "Wired Ethernet tools. Active actions are scoped and confirmed."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        st = lanops.status()
        tools = lanops.available()
        link = st["carrier"] and bool(st["name"])
        target = st["cidr"] or st["network"]
        detail = st["detail"]
        reason = "" if link else "connect the Ethernet cable"
        items = [
            MenuItem("Ethernet status", detail,
                     status="available" if st["name"] else "unavailable",
                     icon="usb", data={"status": True}),
            MenuItem("Discover hosts", "arp-scan local subnet",
                     status="available" if link and target and tools["arp-scan"] else "unavailable",
                     enabled=link and bool(target) and tools["arp-scan"],
                     reason=reason or ("" if tools["arp-scan"] else "arp-scan missing"),
                     icon="net", data={"active": True}),
            MenuItem("Port scan", "nmap top 200 ports",
                     status="available" if link and tools["nmap"] else "unavailable",
                     enabled=link and tools["nmap"],
                     reason=reason or ("" if tools["nmap"] else "nmap missing"),
                     icon="shield", data={"active": True}),
            MenuItem("SMB / NetBIOS", "enum4linux",
                     status="available" if link and tools["enum4linux"] else "unavailable",
                     enabled=link and tools["enum4linux"],
                     reason=reason or ("" if tools["enum4linux"] else "enum4linux missing"),
                     icon="net", data={"active": True}),
            MenuItem("Responder poison", "LLMNR/NBT-NS/mDNS",
                     status="available" if link and tools["responder"] else "unavailable",
                     enabled=link and tools["responder"],
                     reason=reason or ("" if tools["responder"] else "responder missing"),
                     icon="shield", data={"active": True}),
            MenuItem("Responder analyze", "passive, no poisoning",
                     status="available" if link and tools["responder"] else "unavailable",
                     enabled=link and tools["responder"],
                     reason=reason or ("" if tools["responder"] else "responder missing"),
                     icon="logs", data={"analyze": True}),
            MenuItem("Packet capture", "tcpdump to loot",
                     status="available" if link and tools["tcpdump"] else "unavailable",
                     enabled=link and tools["tcpdump"],
                     reason=reason or ("" if tools["tcpdump"] else "tcpdump missing"),
                     icon="ir", data={"active": True}),
            MenuItem("Loot", "LAN output + captures",
                     status="available", icon="logs", data={"loot": True}),
            MenuItem("Safety notes", "scope + confirmation", status="available",
                     icon="help", data={"safety": True}),
        ]
        self.subtitle = st["detail"] if st["name"] else "No Ethernet interface"
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        data = item.data if isinstance(item.data, dict) else {}
        st = lanops.status()
        if data.get("status"):
            self.app.push(TextScreen(self.app, "Ethernet status",
                                     lanops.status_lines(), "Network / LAN Ops"))
            return
        if data.get("loot"):
            self.app.push(LootScreen(self.app))
            return
        if data.get("safety"):
            self.app.push(TextScreen(self.app, "LAN Ops safety", SAFETY,
                                     "Network / LAN Ops"))
            return
        if data.get("analyze"):
            self._analyze(st)
            return
        if item.label == "Discover hosts":
            self._discover(st)
        elif item.label == "Port scan":
            self._port_scan(st)
        elif item.label == "SMB / NetBIOS":
            self._smb(st)
        elif item.label == "Responder poison":
            self._responder(st)
        elif item.label == "Packet capture":
            self._capture(st)

    def _discover(self, st: dict) -> None:
        target = st["cidr"] or st["network"]
        self.app.require_active(
            target,
            f"ARP-scan the local Ethernet subnet {target} on {st['name']}.",
            lambda: run_output(
                self.app, "LAN discovery",
                lambda job: lanops.discover(job, st["name"], self.app.paths),
                "Network / LAN Ops", timeout=95),
        )

    def _port_scan(self, st: dict) -> None:
        default = st["gateway"] or st["ipv4"]
        self.app.prompt("Port scan", "Target host or CIDR", default,
                        lambda text: self._start_port(text.strip(), st))

    def _start_port(self, target: str, st: dict) -> None:
        if not target:
            return
        self.app.require_active(
            target,
            f"SYN-scan {target} from {st['name']} (top 200 ports).",
            lambda: run_output(
                self.app, f"Ports {target}",
                lambda job: lanops.port_scan(job, target, st["name"],
                                             self.app.paths),
                "Network / LAN Ops", timeout=185),
        )

    def _smb(self, st: dict) -> None:
        default = st["gateway"] or st["ipv4"]
        self.app.prompt("SMB / NetBIOS", "Target host", default,
                        lambda text: self._start_smb(text.strip()))

    def _start_smb(self, target: str) -> None:
        if not target:
            return
        self.app.require_active(
            target,
            f"Enumerate SMB/NetBIOS on {target} with enum4linux.",
            lambda: run_output(
                self.app, f"SMB {target}",
                lambda job: lanops.smb_enum(job, target, self.app.paths),
                "Network / LAN Ops", timeout=245),
        )

    def _responder(self, st: dict) -> None:
        target = st["cidr"] or st["network"]
        self.app.require_active(
            target,
            f"Run Responder on {st['name']}: poison LLMNR/NBT-NS/mDNS and "
            f"capture NTLM hashes on {target}.",
            lambda: run_output(
                self.app, "Responder",
                lambda job: lanops.responder(job, st["name"], self.app.paths),
                "Network / LAN Ops", timeout=305),
            confirm_key="POISON",
        )

    def _analyze(self, st: dict) -> None:
        run_output(
            self.app, "Responder analyze",
            lambda job: lanops.responder(job, st["name"], self.app.paths,
                                         analyze=True),
            "Network / LAN Ops", timeout=305)

    def _capture(self, st: dict) -> None:
        self.app.prompt("Packet capture", "Seconds (5-600)", "60",
                        lambda text: self._start_capture(text.strip(), st))

    def _start_capture(self, text: str, st: dict) -> None:
        try:
            seconds = int(text)
        except ValueError:
            self.app.toast("seconds must be a number")
            return
        seconds = max(5, min(600, seconds))
        target = st["cidr"] or st["network"]
        self.app.require_active(
            target,
            f"Capture packets on {st['name']} for {seconds}s to local loot.",
            lambda: run_output(
                self.app, "Packet capture",
                lambda job: lanops.packet_capture(job, st["name"],
                                                  self.app.paths, seconds),
                "Network / LAN Ops", timeout=seconds + 6),
        )


SAFETY = [
    "# Ethernet only",
    "LAN Ops uses the wired interface and",
    "plain local tools. It does not touch",
    "the Wi-Fi monitor adapter.",
    "",
    "# active actions",
    "ARP discovery, SYN scan, SMB enum,",
    "Responder poisoning and packet capture",
    "send traffic. They need scope + a",
    "confirmation. Responder also needs the",
    "typed acknowledgement POISON.",
    "",
    "# output",
    "All output and captures stay under",
    "/var/lib/cinder/loot/lanops.",
    "",
    "# authorization",
    "Use only on networks you own or have",
    "written permission to test.",
]
