"""MITM Console: ARP poisoning, capture and live session status."""

from __future__ import annotations

import ipaddress
import time

from ..hardware import capture_intel, hits, loot, mitm
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .loot import LootScreen


class MitmScreen(ListScreen):
    title = "MITM Console"
    breadcrumb = "Network / MITM"
    subtitle = "ARP poison a target through its gateway. Authorized testing only."

    def __init__(self, app, target: str = "", iface: str = "", gateway: str = ""):
        super().__init__(app)
        self.iface = iface
        self.target = target
        self.gateway = gateway
        self.capture = True
        self.dns = False
        self.dns_domain = "*"
        self.dns_ip = ""
        self.harvest = False
        self._defaults()

    def _defaults(self) -> None:
        rows = mitm.interfaces()
        names = [row["name"] for row in rows]
        if self.iface not in names:
            self.iface = names[0] if names else ""
            self.gateway = mitm.gateway(self.iface) if self.iface else ""
            self.dns_ip = ""
        elif not self.gateway:
            self.gateway = mitm.gateway(self.iface) if self.iface else ""
        if not self._valid_ip(self.dns_ip):
            row = mitm.interface(self.iface) if self.iface else {}
            if row.get("ipv4"):
                self.dns_ip = row["ipv4"]

    @staticmethod
    def _valid_ip(value: str) -> bool:
        try:
            ipaddress.IPv4Address(value)
        except ValueError:
            return False
        return True

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        self._defaults()
        running = mitm.running()
        sess = mitm.session()
        tools = mitm.available()
        row = mitm.interface(self.iface)
        target_mac = mitm.mac_for(self.iface, self.target) if self.target else ""
        reason = ""
        if running:
            reason = "stop the active session first"
        elif not self.iface:
            reason = "no interface with IPv4"
        elif not self.target:
            reason = "pick a target"
        elif not self.gateway:
            reason = "set the gateway"
        elif not tools["arpspoof"]:
            reason = "arpspoof missing (install dsniff)"
        start_ok = not reason
        detail = (f"{self.target} via {self.gateway}" if self.target and self.gateway
                  else reason)
        if self.target and target_mac:
            detail = f"{self.target} {target_mac[-5:]} via {self.gateway}"
        if running and sess is not None:
            detail = f"{sess.target_ip} via {sess.gateway_ip} · {sess.iface}"
        capture = "on · pcap to loot" if self.capture else "off"
        if not tools["tcpdump"]:
            capture = "off · tcpdump missing"
        dns_ready = bool(tools.get("dnsspoof"))
        harvest_ready = bool(tools.get("dsniff") or tools.get("urlsnarf")
                             or tools.get("tcpdump"))
        harvest_logs = mitm.harvest_files(self.app.paths)
        intel_ready = bool(tools.get("tshark"))
        pcap_count = len(capture_intel.captures(self.app.paths)) if intel_ready else 0
        if running and sess is not None:
            dns_detail = (f"{sess.dns_domains} -> {sess.dns_ip}"
                          if sess.dns else "off")
            if sess.harvest:
                harvest_detail = (
                    f"live · {mitm.harvest_total()} lines"
                    if mitm.harvest_active() else
                    f"{mitm.harvest_total()} lines · stopped")
            else:
                harvest_detail = "off"
        else:
            dns_detail = (f"{self.dns_domain or '*'} -> {self.dns_ip or 'no IP'}"
                          if self.dns else "off")
            harvest_detail = "on · start to capture" if self.harvest else "off"
        chain = mitm.chain_defaults()
        if running:
            chain_ready, chain_reason = False, "a session is already running"
        elif not chain["ready"]:
            chain_ready = False
            chain_reason = ("run Discover hosts first; no ARP neighbour"
                            if chain["iface"] and chain["gateway"]
                            else "no default interface/gateway")
        elif not tools["arpspoof"]:
            chain_ready, chain_reason = False, "arpspoof missing (install dsniff)"
        else:
            chain_ready, chain_reason = True, ""
        chain_detail = (
            f"{chain['iface']} · {chain['target']} via {chain['gateway']}"
            if chain["ready"] else chain_reason)
        items = [
            MenuItem("One-tap MITM chain", chain_detail,
                     status="available" if chain_ready else "unavailable",
                     enabled=chain_ready, reason=chain_reason, icon="shield",
                     meta={"active": True}),
            MenuItem("Start ARP poison", detail,
                     status="available" if start_ok else "unavailable",
                     enabled=start_ok, reason=reason, icon="shield",
                     meta={"active": True}),
            MenuItem("Stop session",
                     "restore forwarding and stop arpspoof" if running else "nothing running",
                     status="available" if running else "unavailable",
                     enabled=running,
                     reason="" if running else "no active session",
                     icon="power"),
            MenuItem("Session", "live status and processes" if running else "stopped",
                     status="available", icon="logs"),
            MenuItem("Interface", row.get("cidr", "none") if row else "none",
                     status="available" if row.get("carrier") else "degraded",
                     icon="usb"),
            MenuItem("Target", f"{self.target} {target_mac}" if self.target else "pick a host",
                     status="available" if self.target else "degraded",
                     icon="net"),
            MenuItem("Gateway", self.gateway or "not set",
                     status="available" if self.gateway else "degraded",
                     icon="net"),
            MenuItem("Capture traffic", capture, status="available", icon="ir"),
            MenuItem("Live traffic",
                     f"{mitm.traffic_total()} packets · on screen"
                     if running and sess and sess.traffic else
                     "start a session to watch packets",
                     status="available" if running and sess and sess.traffic
                     else "unavailable",
                     enabled=bool(running and sess and sess.traffic),
                     reason="" if running and sess and sess.traffic
                     else "no live feed",
                     icon="logs"),
            MenuItem("Harvest creds/URLs", harvest_detail,
                     status="available" if (not running and harvest_ready)
                     else "unavailable",
                     enabled=bool(not running and harvest_ready),
                     reason=("stop the session first" if running else
                             "install tcpdump or dsniff"),
                     icon="logs"),
            MenuItem("Harvest feed",
                     f"{mitm.harvest_total()} lines · on screen"
                     if running and sess and sess.harvest else
                     "start a session with harvest on",
                     status="available" if running and sess and sess.harvest
                     else "unavailable",
                     enabled=bool(running and sess and sess.harvest),
                     reason="" if running and sess and sess.harvest
                     else "no harvest feed",
                     icon="logs"),
            MenuItem("Harvest hits",
                     (f"{len(harvest_logs)} log(s) · search creds and URLs"
                      if harvest_logs else "search creds and URLs"),
                     status="available" if (harvest_ready or harvest_logs)
                     else "degraded",
                     icon="shield"),
            MenuItem("Capture intel",
                     (f"{pcap_count} pcap(s) · DNS/SNI/HTTP/JA3"
                      if intel_ready else "tshark missing"),
                     status="available" if intel_ready else "unavailable",
                     enabled=intel_ready,
                     reason="" if intel_ready else "install tshark",
                     icon="logs"),
            MenuItem("DNS spoof", dns_detail,
                     status="available" if (not running and dns_ready)
                     else "unavailable",
                     enabled=bool(not running and dns_ready),
                     reason=("stop the session first" if running else
                             "dnsspoof missing (install dsniff)"),
                     icon="net"),
            MenuItem("DNS domain", self.dns_domain or "*",
                     status="available" if (not running and self.dns)
                     else "degraded",
                     enabled=bool(not running and self.dns),
                     reason="enable DNS spoof first",
                     icon="code"),
            MenuItem("DNS answer", self.dns_ip or "not set",
                     status="available" if (not running and self.dns)
                     else "degraded",
                     enabled=bool(not running and self.dns),
                     reason="enable DNS spoof first",
                     icon="net"),
            MenuItem("Traffic filter",
                     sess.traffic_filter if running and sess else
                     "change it while running",
                     status="available" if running and sess and sess.traffic
                     else "unavailable",
                     enabled=bool(running and sess and sess.traffic),
                     reason="" if running and sess and sess.traffic
                     else "no live feed",
                     icon="logs"),
            MenuItem("ARP neighbors", f"hosts seen on {self.iface or 'no interface'}",
                     status="available", icon="logs"),
            MenuItem("Loot folder", str(mitm.loot_dir(self.app.paths)),
                     status="available", icon="logs"),
            MenuItem("Safety / legal", "scope + confirmation", status="available",
                     icon="help"),
        ]
        self.subtitle = (f"Active: {sess.target_ip} via {sess.gateway_ip}"
                         if running and sess else
                         "Pick a target, then poison both directions.")
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "One-tap MITM chain":
            self.app.push(MitmChainScreen(self.app))
        elif item.label == "Start ARP poison":
            self._start()
        elif item.label == "Stop session":
            self._stop()
        elif item.label == "Session":
            self.app.push(MitmRunScreen(self.app))
        elif item.label == "Interface":
            self.app.push(MitmInterfacesScreen(self.app, self._pick_iface))
        elif item.label == "Target":
            self.app.push(MitmTargetsScreen(self.app, self.iface, self._pick_target))
        elif item.label == "Gateway":
            self.app.prompt("MITM gateway", "Gateway IPv4", self.gateway,
                            self._set_gateway, max_len=15)
        elif item.label == "Capture traffic":
            if mitm.running():
                self.app.toast("Stop the session to change capture")
                return
            self.capture = not self.capture
            self.refresh()
            self.app.invalidate()
        elif item.label == "Live traffic":
            self.app.push(MitmTrafficScreen(self.app))
        elif item.label == "Harvest creds/URLs":
            if mitm.running():
                self.app.toast("Stop the session to change harvest")
                return
            self.harvest = not self.harvest
            self.refresh()
            self.app.invalidate()
        elif item.label == "Harvest feed":
            self.app.push(MitmHarvestScreen(self.app))
        elif item.label == "Harvest hits":
            self.app.push(MitmHitsScreen(self.app))
        elif item.label == "Capture intel":
            self.app.push(MitmIntelScreen(self.app))
        elif item.label == "DNS spoof":
            if mitm.running():
                self.app.toast("Stop the session to change DNS spoof")
                return
            self.dns = not self.dns
            self.refresh()
            self.app.invalidate()
        elif item.label == "DNS domain":
            self.app.prompt("DNS spoof domain", "Domain or *",
                            self.dns_domain, self._set_dns_domain, max_len=64)
        elif item.label == "DNS answer":
            self.app.prompt("DNS answer IP", "Answer IPv4",
                            self.dns_ip, self._set_dns_ip, max_len=15)
        elif item.label == "Traffic filter":
            if not mitm.running():
                self.app.toast("Start a session first")
                return
            sess = mitm.session()
            current = sess.traffic_filter if sess else ""
            self.app.prompt("Traffic filter", "BPF (empty = all)",
                            current, self._set_filter, max_len=120)
        elif item.label == "ARP neighbors":
            self.app.push(MitmNeighborsScreen(self.app, self.iface))
        elif item.label == "Loot folder":
            self.app.push(LootScreen(self.app))
        elif item.label == "Safety / legal":
            self.app.push(TextScreen(self.app, "MITM / Safety", SAFETY,
                                     "Network / MITM / Safety"))

    def _pick_iface(self, name: str) -> None:
        self.iface = name
        self.target = ""
        self.gateway = mitm.gateway(name)
        row = mitm.interface(name)
        if row.get("ipv4"):
            self.dns_ip = row["ipv4"]
        self.refresh()
        self.app.invalidate()

    def _set_dns_domain(self, text: str) -> None:
        value = " ".join(text.replace(",", " ").split())
        if not value:
            self.app.toast("enter a domain or *")
            return
        self.dns_domain = value
        self.refresh()
        self.app.invalidate()

    def _set_dns_ip(self, text: str) -> None:
        value = text.strip()
        if not self._valid_ip(value):
            self.app.toast("enter an IPv4 address")
            return
        self.dns_ip = value
        self.refresh()
        self.app.invalidate()

    def _set_filter(self, text: str) -> None:
        try:
            label = mitm.set_traffic_filter(text)
        except mitm.MitmError as exc:
            self.app.toast(str(exc))
            return
        self.app.log.event("mitm", "filter", detail=label)
        self.app.toast(f"Traffic filter: {label[:40]}")
        self.refresh()
        self.app.invalidate()

    def _pick_target(self, ip: str) -> None:
        self.target = ip
        self.refresh()
        self.app.invalidate()

    def _set_gateway(self, text: str) -> None:
        value = text.strip()
        try:
            ipaddress.IPv4Address(value)
        except ValueError:
            self.app.toast("enter an IPv4 address")
            return
        self.gateway = value
        self.refresh()
        self.app.invalidate()

    def _start(self) -> None:
        if mitm.running():
            self.app.toast("a session is already running")
            return
        gateway_decision = self.app.scope.check(self.gateway)
        if not gateway_decision.allowed:
            self.app.confirm(
                "Blocked by scope",
                f"The gateway {self.gateway} is outside the configured scope.\n\n"
                f"{gateway_decision.reason}\n\nAdd it in Settings \u2192 Scope before "
                "poisoning.",
                "Close", lambda: None, danger=True,
            )
            return
        if self.dns:
            answer = self.app.scope.check(self.dns_ip)
            if not answer.allowed:
                self.app.confirm(
                    "Blocked by scope",
                    f"The DNS answer {self.dns_ip} is outside the configured "
                    f"scope.\n\n{answer.reason}\n\nAdd it in Settings \u2192 Scope "
                    "before spoofing DNS.",
                    "Close", lambda: None, danger=True,
                )
                return
        tools = mitm.available()
        purpose = (
            f"ARP-poison {self.target} and {self.gateway} on {self.iface} so "
            f"their IPv4 traffic passes through this device"
            + (", capture it to a pcap in loot"
               if self.capture and tools["tcpdump"] else "")
            + (" and show the packet summary live on screen"
               if tools["tcpdump"] else "")
            + (", capture cleartext credentials and URLs"
               if self.harvest and (tools["dsniff"] or tools["urlsnarf"]) else "")
            + (f", and forge DNS for {self.dns_domain} to {self.dns_ip}"
               if self.dns else "")
            + ". This breaks connectivity for the pair until stopped."
        )
        self.app.require_active(self.target, purpose, self._run,
                                confirm_key="MITM", confirm_label="Poison")

    def _run(self) -> None:
        try:
            mitm.start(self.app.paths, self.iface, self.target, self.gateway,
                       capture=self.capture, harvest=self.harvest,
                       dns=self.dns, dns_domains=self.dns_domain,
                       dns_ip=self.dns_ip)
        except mitm.MitmError as exc:
            self.app.log.event("mitm", "error", detail=str(exc))
            self.app.toast(str(exc))
            self.refresh()
            return
        self.app.log.event("mitm", "start", target=self.target,
                           detail=f"{self.iface} via {self.gateway}"
                                  + (f" dns {self.dns_domain}->{self.dns_ip}"
                                     if self.dns else "")
                                  + (" harvest" if self.harvest else ""))
        self.refresh()
        self.app.push(MitmRunScreen(self.app))

    def _stop(self) -> None:
        mitm.stop()
        self.app.log.event("mitm", "stop", target=self.target)
        self.app.toast("MITM stopped; IPv4 forwarding restored")
        self.refresh()
        self.app.invalidate()


class MitmChainScreen(ListScreen):
    """One screen, one confirmation, automatic rollback.

    The chain only changes ``ip_forward`` and starts scoped sniffers.  It never
    edits routes or iptables, so rollback is stopping every process and putting
    forwarding back exactly as it was.  A watchdog does that even if arpspoof
    dies without an operator stop.
    """

    title = "MITM chain"
    breadcrumb = "Network / MITM / Chain"
    subtitle = "Detect, poison, capture and harvest in one confirmed step."

    def __init__(self, app):
        super().__init__(app)
        defaults = mitm.chain_defaults()
        self.iface = defaults["iface"]
        self.gateway = defaults["gateway"]
        self.target = defaults["target"]
        self.capture = True
        self.harvest = True
        self._build()

    def on_enter(self) -> None:
        self._build()

    def _build(self) -> None:
        sess = mitm.session()
        running = mitm.running()
        tools = mitm.available()
        if running and sess is not None:
            self.iface = sess.iface
            self.target = sess.target_ip
            self.gateway = sess.gateway_ip
            target_mac = sess.target_mac
        else:
            defaults = mitm.chain_defaults()
            if not self.iface:
                self.iface = defaults["iface"]
            if not self.gateway:
                self.gateway = defaults["gateway"]
            if not self.target:
                self.target = defaults["target"]
            target_mac = mitm.mac_for(self.iface, self.target) if self.target else ""
        reason = ""
        if running:
            reason = "stop the active chain first"
        elif not self.iface:
            reason = "no interface with IPv4"
        elif not self.gateway:
            reason = "no default gateway"
        elif not self.target:
            reason = "no ARP neighbour; run Discover hosts"
        elif not tools["arpspoof"]:
            reason = "arpspoof missing (install dsniff)"
        start_ok = not reason
        detail = (f"{self.target} via {self.gateway} on {self.iface}"
                  if start_ok else reason)
        if target_mac:
            detail = (f"{self.target} {target_mac[-5:]} via {self.gateway} "
                      f"on {self.iface}")
        capture = "on · pcap to loot" if self.capture else "off"
        if not tools["tcpdump"]:
            capture = "off · tcpdump missing"
        harvest = "on · creds/URLs/protocols" if self.harvest else "off"
        if not (tools["tcpdump"] or tools["dsniff"] or tools["urlsnarf"]):
            harvest = "off · no sniffer"
        items = [
            MenuItem("Start chain", detail,
                     status="available" if start_ok else "unavailable",
                     enabled=start_ok, reason=reason, icon="shield",
                     meta={"active": True}),
            MenuItem("Rollback / stop",
                     "stop processes and restore ip_forward" if running
                     else "nothing running",
                     status="available" if running else "unavailable",
                     enabled=running, reason="" if running else "no chain",
                     icon="power"),
            MenuItem("Target", f"{self.target} {target_mac}" if self.target
                     else "pick a host", status="available" if self.target
                     else "degraded", icon="net"),
            MenuItem("Gateway", self.gateway or "not set",
                     status="available" if self.gateway else "degraded",
                     icon="net"),
            MenuItem("Interface", self.iface or "none",
                     status="available" if self.iface else "degraded",
                     icon="usb"),
            MenuItem("Capture traffic", capture, status="available",
                     icon="ir"),
            MenuItem("Harvest creds/URLs", harvest, status="available",
                     icon="logs"),
            MenuItem("Live session", "status, feed and loot" if running
                     else "start the chain first",
                     status="available" if running else "unavailable",
                     enabled=running, reason="" if running else "no chain",
                     icon="logs"),
            MenuItem("Safety / cleanup", "what rollback changes",
                     status="available", icon="help"),
        ]
        self.subtitle = (
            f"Active: {sess.target_ip} via {sess.gateway_ip}"
            if running and sess else
            "Detects default interface and gateway; confirm once.")
        self.set_items(items, keep=True)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Start chain":
            self._start()
        elif item.label == "Rollback / stop":
            self._stop()
        elif item.label == "Target":
            self.app.push(MitmTargetsScreen(self.app, self.iface,
                                            self._pick_target))
        elif item.label == "Gateway":
            self.app.prompt("Chain gateway", "Gateway IPv4", self.gateway,
                            self._set_gateway, max_len=15)
        elif item.label == "Interface":
            self.app.push(MitmInterfacesScreen(self.app, self._pick_iface))
        elif item.label == "Capture traffic":
            if mitm.running():
                self.app.toast("Stop the chain to change capture")
                return
            self.capture = not self.capture
            self.refresh()
        elif item.label == "Harvest creds/URLs":
            if mitm.running():
                self.app.toast("Stop the chain to change harvest")
                return
            self.harvest = not self.harvest
            self.refresh()
        elif item.label == "Live session":
            self.app.push(MitmRunScreen(self.app))
        elif item.label == "Safety / cleanup":
            self.app.push(TextScreen(self.app, "Chain / cleanup", CHAIN_SAFETY,
                                     "Network / MITM / Chain"))

    def _pick_iface(self, name: str) -> None:
        self.iface = name
        self.gateway = mitm.gateway(name)
        defaults = mitm.chain_defaults()
        self.target = defaults["target"] if defaults["iface"] == name else ""
        self.refresh()

    def _pick_target(self, ip: str) -> None:
        self.target = ip
        self.refresh()

    def _set_gateway(self, text: str) -> None:
        value = text.strip()
        try:
            ipaddress.IPv4Address(value)
        except ValueError:
            self.app.toast("enter an IPv4 address")
            return
        self.gateway = value
        self.refresh()

    def _start(self) -> None:
        if mitm.running():
            self.app.toast("a session is already running")
            return
        for label, address in (("target", self.target),
                               ("gateway", self.gateway)):
            decision = self.app.scope.check(address)
            if not decision.allowed:
                self.app.confirm(
                    "Blocked by scope",
                    f"The {label} {address} is outside the configured scope.\n\n"
                    f"{decision.reason}\n\nAdd it in Settings \u2192 Scope first.",
                    "Close", lambda: None, danger=True)
                return
        purpose = (
            f"One-tap ARP poison of {self.target} via {self.gateway} on "
            f"{self.iface}, with IPv4 forwarding, capture and cleartext "
            "harvest. Rollback on stop or crash restores forwarding and stops "
            "every process; routes and iptables are not modified. This breaks "
            "connectivity for the pair until stopped.")
        self.app.require_active(self.target, purpose, self._run,
                                confirm_key="MITM chain",
                                confirm_label="Poison")

    def _run(self) -> None:
        try:
            mitm.start_chain(self.app.paths, self.iface, self.target,
                             self.gateway, capture=self.capture,
                             harvest=self.harvest)
        except mitm.MitmError as exc:
            self.app.log.event("mitm", "chain-error", detail=str(exc))
            self.app.toast(str(exc))
            self.refresh()
            return
        self.app.log.event("mitm", "chain", target=self.target,
                           detail=f"{self.iface} via {self.gateway}")
        self.app.push(MitmRunScreen(self.app))

    def _stop(self) -> None:
        mitm.stop()
        self.app.log.event("mitm", "chain-stop", target=self.target)
        self.app.toast("Chain rolled back; ip_forward restored")
        self.refresh()


CHAIN_SAFETY = [
    "# one-tap chain",
    "Detect the default interface and",
    "gateway, pick a cached ARP neighbour,",
    "poison both directions, enable IPv4",
    "forwarding, then start capture and",
    "cleartext harvest.",
    "",
    "# rollback",
    "Stop, exit or a dead arpspoof all run",
    "the same teardown: every sniffing",
    "process is stopped and ip_forward is",
    "restored to its previous value.",
    "",
    "The chain does not edit routes or",
    "iptables, so there is nothing else to",
    "restore. Loot stays under",
    "/var/lib/cinder/loot/mitm.",
    "",
    "# crash safety",
    "A watchdog checks the core processes",
    "once a second. If they disappear, it",
    "rolls back immediately. If the whole",
    "process is killed, the next start",
    "re-reads state.json and cleans up.",
    "",
    "# authorization",
    "Target and gateway must be inside",
    "Settings -> Scope and the action needs",
    "a single confirm click.",
]


class MitmInterfacesScreen(ListScreen):
    title = "MITM interface"
    breadcrumb = "Network / MITM / Interface"
    subtitle = "Managed Ethernet or Wi-Fi with an IPv4 address."

    def __init__(self, app, on_pick):
        super().__init__(app)
        self.on_pick = on_pick
        self._build()

    def _build(self) -> None:
        items = []
        for row in mitm.interfaces():
            flags = []
            if row["default"]:
                flags.append("default")
            if row["wireless"]:
                flags.append("wifi")
            if not row["carrier"]:
                flags.append("no carrier")
            detail = row["cidr"] + (" · " + ", ".join(flags) if flags else "")
            items.append(MenuItem(row["name"], detail,
                                  status="available" if row["carrier"] else "degraded",
                                  enabled=bool(row["carrier"]), icon="usb",
                                  data=row["name"]))
        items.append(MenuItem("Refresh", "rescan interfaces", status="available",
                              icon="logs", data="__refresh"))
        self.set_items(items, keep=False)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.data == "__refresh":
            self.refresh()
            return
        self.on_pick(str(item.data))
        self.app.back()


class MitmTargetsScreen(ListScreen):
    title = "MITM target"
    breadcrumb = "Network / MITM / Target"
    subtitle = "Hosts already in the ARP table; discover first if empty."

    def __init__(self, app, iface: str, on_pick, title: str = "",
                 breadcrumb: str = "", subtitle: str = ""):
        super().__init__(app)
        self.iface = iface
        self.on_pick = on_pick
        if title:
            self.title = title
        if breadcrumb:
            self.breadcrumb = breadcrumb
        if subtitle:
            self.subtitle = subtitle
        self._build()

    def _build(self) -> None:
        items = []
        for row in mitm.neighbors(self.iface) if self.iface else []:
            items.append(MenuItem(row["ip"], f"{row['mac']} · {row['state']}",
                                  status="available", icon="net",
                                  data=row["ip"]))
        items.append(MenuItem("Manual IP", "type an address", status="available",
                              icon="code", data="__manual"))
        items.append(MenuItem("Refresh", "re-read the ARP table", status="available",
                              icon="logs", data="__refresh"))
        self.set_items(items, keep=False)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.data == "__refresh":
            self.refresh()
            return
        if item.data == "__manual":
            self.app.prompt("MITM target", "Target IPv4", "", self._manual,
                            max_len=15)
            return
        self.on_pick(str(item.data))
        if self.app.screen is self:
            self.app.back()

    def _manual(self, text: str) -> None:
        value = text.strip()
        try:
            ipaddress.IPv4Address(value)
        except ValueError:
            self.app.toast("enter an IPv4 address")
            return
        self.on_pick(value)
        if self.app.screen is self:
            self.app.back()


class MitmNeighborsScreen(ListScreen):
    title = "ARP neighbors"
    breadcrumb = "Network / MITM / Neighbors"
    subtitle = "Cached ARP entries. Use LAN Ops discovery to repopulate."

    def __init__(self, app, iface: str):
        super().__init__(app)
        self.iface = iface
        self._build()

    def _build(self) -> None:
        rows = mitm.neighbors(self.iface) if self.iface else []
        items = [MenuItem(row["ip"], f"{row['mac']} · {row['state']}",
                          status="available", icon="net")
                 for row in rows]
        if not items:
            items = [MenuItem("No neighbors", "run Discover hosts in LAN Ops",
                              status="degraded", enabled=False,
                              reason="empty ARP table", icon="logs")]
        items.append(MenuItem("Refresh", "re-read the ARP table", status="available",
                              icon="logs"))
        self.set_items(items, keep=False)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Refresh":
            self.refresh()


class MitmRunScreen(TextScreen):
    """Live status; the session keeps running when this screen is closed."""

    def __init__(self, app):
        super().__init__(app, "MITM live", mitm.status_lines(app.paths),
                         "Network / MITM")
        self._last = 0.0
        self._was_running = mitm.running()

    def hints(self):
        return [("t", "Traffic"), ("h", "Harvest"), ("s", "Stop"), ("l", "Loot"),
                ("esc", "Back")]

    def on_tick(self, now: float) -> bool:
        if now - self._last < 1.0:
            return False
        self._last = now
        self.set_lines(mitm.status_lines(self.app.paths))
        running = mitm.running()
        if self._was_running and not running:
            self._was_running = False
            self.app.toast("MITM session stopped")
        return False

    def on_key(self, event) -> bool:
        if event.key == "s":
            mitm.stop()
            self.app.log.event("mitm", "stop", detail="live screen")
            self.app.toast("MITM stopped; IPv4 forwarding restored")
            self.set_lines(mitm.status_lines(self.app.paths))
            return True
        if event.key == "l":
            self.app.push(LootScreen(self.app))
            return True
        if event.key == "t":
            self.app.push(MitmTrafficScreen(self.app))
            return True
        if event.key == "h":
            self.app.push(MitmHarvestScreen(self.app))
            return True
        return super().on_key(event)


class MitmTrafficScreen(TextScreen):
    arrow_aliases = "x"  # keep f = Filter and c = Clear; Fn+Down/Up scroll
    """Scrolling summary of the packets crossing the poisoned pair."""

    def __init__(self, app):
        super().__init__(app, "MITM traffic", [], "Network / MITM / Traffic")
        self._last = 0.0
        self._signature = None
        self._paused = False
        self._refresh_lines()

    def hints(self):
        return [("up/down", "Scroll"), ("p", "Pause" if not self._paused else "Resume"),
                ("f", "Filter"), ("c", "Clear"), ("s", "Stop"), ("esc", "Back")]

    def _refresh_lines(self) -> None:
        lines = mitm.traffic_copy()
        self._signature = (mitm.traffic_total(), len(lines))
        header = []
        sess = mitm.session()
        if sess is not None and sess.traffic_filter:
            header = [f"# filter {sess.traffic_filter}",
                      "# p pause · f filter · c clear", ""]
        if lines:
            self.set_lines(header + lines)
            return
        if mitm.traffic_active():
            self.set_lines(header + ["# waiting for traffic...",
                                     "The pair is poisoned; the feed starts when",
                                     "the target sends or receives IPv4 packets."])
        elif mitm.running():
            self.set_lines(["!traffic feed unavailable",
                            "tcpdump is missing or the feed stopped.",
                            "Read the session log in Loot."])
        else:
            self.set_lines(["# no session",
                            "Start ARP poison first."])

    def on_tick(self, now: float) -> bool:
        if self._paused or now - self._last < 0.5:
            return False
        self._last = now
        signature = (mitm.traffic_total(), len(mitm.traffic_copy()))
        if signature == self._signature:
            return False
        self._refresh_lines()
        return False

    def on_key(self, event) -> bool:
        if event.key == "p":
            self._paused = not self._paused
            self.app.toast("Traffic feed paused" if self._paused
                           else "Traffic feed resumed")
            if not self._paused:
                self._signature = None
                self._refresh_lines()
            return True
        if event.key == "f":
            if not mitm.running():
                self.app.toast("Start a session first")
                return True
            sess = mitm.session()
            current = sess.traffic_filter if sess else ""
            self.app.prompt("Traffic filter", "BPF (empty = all)",
                            current, self._set_filter, max_len=120)
            return True
        if event.key == "c":
            mitm.traffic_clear()
            self._signature = None
            self._refresh_lines()
            self.app.toast("Traffic feed cleared; loot log kept")
            return True
        if event.key == "s":
            mitm.stop()
            self.app.log.event("mitm", "stop", detail="traffic screen")
            self.app.toast("MITM stopped; IPv4 forwarding restored")
            self._refresh_lines()
            return True
        return super().on_key(event)

    def _set_filter(self, text: str) -> None:
        try:
            label = mitm.set_traffic_filter(text)
        except mitm.MitmError as exc:
            self.app.toast(str(exc))
            return
        self.app.log.event("mitm", "filter", detail=label)
        self.app.toast(f"Traffic filter: {label[:40]}")
        self._signature = None
        self._refresh_lines()


class MitmHarvestScreen(TextScreen):
    arrow_aliases = "xf"  # keep c = Clear
    """Cleartext credentials and HTTP URLs sniffed from the target."""

    def __init__(self, app):
        super().__init__(app, "MITM harvest", [], "Network / MITM / Harvest")
        self._last = 0.0
        self._signature = None
        self._paused = False
        self._refresh_lines()

    def hints(self):
        return [("up/down", "Scroll"), ("p", "Pause" if not self._paused else "Resume"),
                ("c", "Clear"), ("s", "Stop"), ("esc", "Back")]

    def _refresh_lines(self) -> None:
        lines = mitm.harvest_copy()
        self._signature = (mitm.harvest_total(), len(lines))
        if lines:
            self.set_lines(lines)
            return
        if mitm.harvest_active():
            self.set_lines(["# waiting for cleartext...",
                            "dsniff/urlsnarf log generic logins and",
                            "HTTP requests; the protocol reader parses",
                            "FTP, mail, Telnet, IRC, SNMP and HTTP auth",
                            "into clean [cred] entries under loot."])
        elif mitm.running():
            self.set_lines(["!harvest unavailable",
                            "dsniff/urlsnarf are missing or the sniffer",
                            "exited. Read the session log in Loot."])
        else:
            self.set_lines(["# no session",
                            "Start ARP poison with harvest on."])

    def on_tick(self, now: float) -> bool:
        if self._paused or now - self._last < 0.5:
            return False
        self._last = now
        signature = (mitm.harvest_total(), len(mitm.harvest_copy()))
        if signature == self._signature:
            return False
        self._refresh_lines()
        return False

    def on_key(self, event) -> bool:
        if event.key == "p":
            self._paused = not self._paused
            self.app.toast("Harvest feed paused" if self._paused
                           else "Harvest feed resumed")
            if not self._paused:
                self._signature = None
                self._refresh_lines()
            return True
        if event.key == "c":
            mitm.harvest_clear()
            self._signature = None
            self._refresh_lines()
            self.app.toast("Harvest feed cleared; loot log kept")
            return True
        if event.key == "s":
            mitm.stop()
            self.app.log.event("mitm", "stop", detail="harvest screen")
            self.app.toast("MITM stopped; IPv4 forwarding restored")
            self._refresh_lines()
            return True
        return super().on_key(event)


class MitmIntelScreen(ListScreen):
    """Pick a loot pcap and extract DNS/SNI/HTTP/JA3 intelligence from it."""

    title = "Capture intel"
    breadcrumb = "Network / MITM / Intel"
    subtitle = "tshark reads a loot pcap; nothing is decrypted or sent."
    empty_text = "No pcap yet. Start a session with capture on."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        rows = capture_intel.captures(self.app.paths)
        sess = mitm.session()
        live = sess.capture_path if sess and sess.running else ""
        items = []
        for path in rows:
            try:
                size = loot.size_text(path.stat().st_size)
                changed = time.strftime("%m-%d %H:%M",
                                        time.localtime(path.stat().st_mtime))
            except OSError:
                size = "?"
                changed = "?"
            detail = f"{size} · {changed}"
            if live and str(path) == live:
                detail += " · live"
            items.append(MenuItem(path.name, detail, status="available",
                                  icon="ir", data=path))
        if not items:
            items.append(MenuItem("No captures", "start a session with capture on",
                                  status="degraded", enabled=False,
                                  reason="empty loot", icon="logs"))
        items.append(MenuItem("Analyze newest", "most recent pcap",
                              status="available" if rows else "degraded",
                              enabled=bool(rows),
                              reason="" if rows else "no pcap in loot",
                              icon="ir", data="__newest"))
        items.append(MenuItem("Refresh", "rescan loot/mitm", status="available",
                              icon="logs", data="__refresh"))
        self.subtitle = (f"{len(rows)} capture(s) · tshark "
                         f"{'ready' if capture_intel.available() else 'missing'}")
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.data == "__refresh":
            self.refresh()
            return
        if item.data == "__newest":
            rows = capture_intel.captures(self.app.paths)
            if not rows:
                self.app.toast("No pcap in loot")
                return
            path = rows[0]
        else:
            path = item.data
        self._analyze(path)

    def _analyze(self, path) -> None:
        self.start(
            "Capture intel",
            lambda job: capture_intel.analyze(job, path, self.app.paths),
            self._done, timeout=125,
        )

    def _done(self, result) -> None:
        if result is None:
            return
        self.app.log.event("mitm", "intel", detail=str(result.get("file", "")))
        self.app.push(MitmIntelResultScreen(self.app, result))


class MitmIntelResultScreen(TextScreen):
    """Readable summary of one capture-intel pass."""

    def __init__(self, app, result: dict):
        super().__init__(app, "Capture intel",
                         capture_intel.format_lines(result, limit=40),
                         "Network / MITM / Intel")
        self.result = result

    def hints(self):
        return [("up/down", "Scroll"), ("l", "Loot"), ("esc", "Back")]

    def on_key(self, event) -> bool:
        if event.key == "l":
            self.app.push(LootScreen(self.app))
            return True
        return super().on_key(event)


class MitmHitsScreen(ListScreen):
    """Deduplicated cleartext credentials and HTTP requests."""

    title = "Harvest hits"
    breadcrumb = "Network / MITM / Hits"
    subtitle = "Cleartext logins and HTTP requests, local only."
    empty_text = "No hits yet. Start a session with harvest on."

    def __init__(self, app):
        super().__init__(app)
        self.result = hits.Hits()
        self.source = ""
        self.target = ""

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        lines, source = mitm.harvest_text(self.app.paths)
        sess = mitm.session()
        self.target = sess.target_ip if sess else ""
        self.result = hits.parse(lines, target=self.target)
        self.source = source
        items = []
        for index, cred in enumerate(self.result.credentials):
            detail = " · ".join(part for part in (
                cred.protocol or "login",
                cred.endpoint,
                f"x{cred.count}" if cred.count > 1 else "",
            ) if part)
            items.append(MenuItem(f"{cred.user}:{cred.password}", detail,
                                  status="available", icon="shield",
                                  data=("cred", index)))
        for index, url in enumerate(self.result.urls):
            detail = " · ".join(part for part in (
                url.client,
                url.host,
                f"x{url.count}" if url.count > 1 else "",
            ) if part)
            items.append(MenuItem(f"{url.method} {url.url}", detail,
                                  status="available", icon="net",
                                  data=("url", index)))
        has_hits = bool(items)
        if not items:
            items.append(MenuItem("No hits",
                                  "cleartext logins and HTTP URLs appear here",
                                  status="degraded", enabled=False,
                                  reason="nothing parsed", icon="logs"))
        items.append(MenuItem("Raw harvest feed",
                              source or "no harvest log",
                              status="available", icon="logs",
                              data=("raw", 0)))
        items.append(MenuItem("Export hits JSON", "write triage under loot",
                              status="available" if has_hits else "degraded",
                              enabled=has_hits,
                              reason="" if has_hits else "nothing to export",
                              icon="code", data=("save", 0)))
        if has_hits:
            name = source.rsplit("/", 1)[-1] if source else "live feed"
            self.subtitle = f"{hits.summary(self.result)} · {name}"
        else:
            self.subtitle = "No harvest log or hits yet."
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        kind, index = item.data if isinstance(item.data, tuple) else ("", 0)
        if kind == "raw":
            self.app.push(MitmHarvestScreen(self.app))
            return
        if kind == "save":
            try:
                path = hits.save(self.app.paths, self.result, self.target)
            except OSError as exc:
                self.app.toast(f"Export failed: {exc}")
                return
            self.app.log.event("mitm", "hits", detail=str(path))
            self.app.toast(f"Saved {path.name}")
            return
        if kind in ("cred", "url"):
            lines = hits.detail_lines(self.result, kind, index)
            self.app.push(TextScreen(self.app, "Hit detail", lines,
                                     "Network / MITM / Hits"))


SAFETY = [
    "# active attack",
    "ARP poisoning tells the target that",
    "this device is the gateway, and tells",
    "the gateway that this device is the",
    "target. Their IPv4 traffic then flows",
    "through the CardputerZero.",
    "",
    "# what changes",
    "ip_forward is set to 1 for the session.",
    "On stop it is restored to its previous",
    "value and both arpspoof processes are",
    "terminated. If the pair loses network",
    "access, stop the session first.",
    "",
    "# capture",
    "With capture on, tcpdump writes a pcap",
    "under /var/lib/cinder/loot/mitm.",
    "Traffic is not decrypted; HTTPS stays",
    "encrypted unless the client is attacked",
    "separately.",
    "",
    "# harvest",
    "dsniff logs cleartext logins and",
    "urlsnarf logs HTTP requests from the",
    "target, both written to loot. A",
    "protocol reader also parses FTP,",
    "SMTP/POP3/IMAP, Telnet, IRC, SNMP",
    "and HTTP auth into de-duplicated",
    "credential lines in loot. TLS is not",
    "decrypted.",
    "",
    "# dns spoof",
    "dnsspoof forges A replies so chosen",
    "domains resolve to the answer IP.",
    "Wildcards such as * are allowed.",
    "",
    "# capture intel",
    "tshark reads a loot pcap for DNS,",
    "TLS SNI, HTTP hosts and JA3. It is",
    "passive and local; nothing is",
    "decrypted or uploaded.",
    "",
    "# harvest hits",
    "dsniff and urlsnarf text is parsed",
    "into credentials and URLs with",
    "counts. The JSON export stays under",
    "loot/mitm and is mode 0600.",
    "",
    "# authorization",
    "Targets must be inside Settings -> Scope",
    "and the action needs one confirm",
    "click. Use only on networks you",
    "own or have written permission to test.",
]
