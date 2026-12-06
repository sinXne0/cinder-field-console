"""MITM Console: ARP poisoning, capture and live session status."""

from __future__ import annotations

import ipaddress

from ..hardware import mitm
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .loot import LootScreen


class MitmScreen(ListScreen):
    title = "MITM Console"
    breadcrumb = "Network / MITM"
    subtitle = "ARP poison a target through its gateway. Authorized testing only."

    def __init__(self, app):
        super().__init__(app)
        self.iface = ""
        self.target = ""
        self.gateway = ""
        self.capture = True
        self._defaults()

    def _defaults(self) -> None:
        rows = mitm.interfaces()
        names = [row["name"] for row in rows]
        if self.iface not in names:
            self.iface = names[0] if names else ""
            self.gateway = mitm.gateway(self.iface) if self.iface else ""
        elif not self.gateway:
            self.gateway = mitm.gateway(self.iface) if self.iface else ""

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
        items = [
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
        if item.label == "Start ARP poison":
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
        purpose = (
            f"ARP-poison {self.target} and {self.gateway} on {self.iface} so "
            f"their IPv4 traffic passes through this device"
            + (", capture it to a pcap in loot"
               if self.capture and mitm.available()["tcpdump"] else "")
            + (" and show the packet summary live on screen"
               if mitm.available()["tcpdump"] else "")
            + ". This breaks connectivity for the pair until stopped."
        )
        self.app.require_active(self.target, purpose, self._run,
                                confirm_key="MITM", confirm_label="Poison")

    def _run(self) -> None:
        try:
            mitm.start(self.app.paths, self.iface, self.target, self.gateway,
                       capture=self.capture)
        except mitm.MitmError as exc:
            self.app.log.event("mitm", "error", detail=str(exc))
            self.app.toast(str(exc))
            self.refresh()
            return
        self.app.log.event("mitm", "start", target=self.target,
                           detail=f"{self.iface} via {self.gateway}")
        self.refresh()
        self.app.push(MitmRunScreen(self.app))

    def _stop(self) -> None:
        mitm.stop()
        self.app.log.event("mitm", "stop", target=self.target)
        self.app.toast("MITM stopped; IPv4 forwarding restored")
        self.refresh()
        self.app.invalidate()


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

    def __init__(self, app, iface: str, on_pick):
        super().__init__(app)
        self.iface = iface
        self.on_pick = on_pick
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
        self.app.back()

    def _manual(self, text: str) -> None:
        value = text.strip()
        try:
            ipaddress.IPv4Address(value)
        except ValueError:
            self.app.toast("enter an IPv4 address")
            return
        self.on_pick(value)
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
        return [("t", "Traffic"), ("s", "Stop"), ("l", "Loot"), ("esc", "Back")]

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
        return super().on_key(event)


class MitmTrafficScreen(TextScreen):
    """Scrolling summary of the packets crossing the poisoned pair."""

    def __init__(self, app):
        super().__init__(app, "MITM traffic", [], "Network / MITM / Traffic")
        self._last = 0.0
        self._signature = None
        self._refresh_lines()

    def hints(self):
        return [("up/down", "Scroll"), ("c", "Clear"), ("s", "Stop"),
                ("esc", "Back")]

    def _refresh_lines(self) -> None:
        lines = mitm.traffic_copy()
        self._signature = (mitm.traffic_total(), len(lines))
        if lines:
            self.set_lines(lines)
            return
        if mitm.traffic_active():
            self.set_lines(["# waiting for traffic...",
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
        if now - self._last < 0.5:
            return False
        self._last = now
        signature = (mitm.traffic_total(), len(mitm.traffic_copy()))
        if signature == self._signature:
            return False
        self._refresh_lines()
        return False

    def on_key(self, event) -> bool:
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
    "# authorization",
    "Targets must be inside Settings -> Scope",
    "and the action needs a typed MITM",
    "confirmation. Use only on networks you",
    "own or have written permission to test.",
]
