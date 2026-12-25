"""Target-aware Wi-Fi payload menu.

A live scan or saved-network entry opens this screen.  It carries the selected
BSSID/channel/security context into native actions (SCALPEL) and into Python
payloads that declare ``targets: ["wifi"]`` in their manifest.
"""

from __future__ import annotations

from ..hardware import recon, scalpel, wifi
from ..payloads.store import Payload, PayloadStore
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .payloads import PayloadDetailScreen, PayloadsScreen, missing_requirements
from .scalpel import ScalpelTargetScreen


def target_from_scan(entry: wifi.ScanEntry) -> dict:
    return {
        "kind": "wifi",
        "source": "live_scan",
        "ssid": entry.ssid,
        "bssid": entry.bssid,
        "channel": entry.channel,
        "frequency": entry.freq,
        "security": entry.security,
        "signal_dbm": entry.dbm,
        "signal_percent": entry.signal,
        "vendor": entry.vendor,
        "clients": entry.clients,
    }


def target_from_network(network: wifi.WifiNetwork) -> dict:
    return {
        "kind": "wifi",
        "source": "saved_scan",
        "ssid": network.ssid,
        "bssid": network.bssid,
        "channel": network.channel,
        "security": network.security,
        "signal_percent": network.signal,
        "clients": 0,
    }


def _clients_for(app, bssid: str) -> list:
    scanner = getattr(app, "recon_scanner", None)
    if scanner is None:
        return []
    try:
        snapshot = scanner.snapshot()
    except Exception:
        return []
    return recon.clients_for_bssid(snapshot, bssid)


def target_label(target: dict) -> str:
    ssid = str(target.get("ssid") or "<hidden>")
    bssid = str(target.get("bssid") or "")
    channel = str(target.get("channel") or "?")
    security = str(target.get("security") or "open")
    return f"{ssid}  {bssid}  ch{channel}  {security}"


class WifiTargetScreen(ListScreen):
    title = "Target Payloads"
    breadcrumb = "Wi-Fi / Target"

    def __init__(self, app, target: dict):
        super().__init__(app)
        self.target = target
        self.subtitle = target_label(target)[:78]
        self.store = PayloadStore(app.paths)
        self.payloads: list[Payload] = []

    def on_enter(self) -> None:
        self._build()

    def _clients(self) -> None:
        bssid = str(self.target.get("bssid") or "")
        clients = _clients_for(self.app, bssid)
        if clients:
            from .recon import ReconClientScreen
            self.app.push(ReconClientScreen(self.app, bssid))
            return
        self.app.push(TextScreen(self.app, "Connected clients", [
            "# no client MACs",
            f"bssid {bssid or '?'}",
            f"bss-load count {self.target.get('clients') or 0}",
            "",
            "The internal radio can report how many clients",
            "an AP says are associated, but not their MAC",
            "addresses.",
            "",
            "To see the client list:",
            "1. attach a monitor-capable USB adapter",
            "2. start Recon in monitor mode",
            "3. open this AP again",
            "",
            "Cinder does not guess client identities.",
        ], "Wi-Fi / Target / Clients"))

    def _build(self) -> None:
        if self.app.radio_sim:
            monitor_ok, monitor_note = True, "simulator: monitor adapter assumed"
        else:
            monitor_ok, monitor_note = scalpel.monitor_status()
        self.payloads = self.store.for_target("wifi")
        clients = _clients_for(self.app, str(self.target.get("bssid") or ""))
        bss_clients = int(self.target.get("clients") or 0)
        if clients:
            client_detail = f"{len(clients)} MACs"
        elif bss_clients:
            client_detail = f"{bss_clients} associated · no MACs"
        else:
            client_detail = "monitor mode needed"
        items = [
            MenuItem("SCALPEL handshake",
                     "native / WPA2" if monitor_ok else "monitor adapter required",
                     status="available" if monitor_ok else "unavailable",
                     icon="wifi", meta={"active": True}),
            MenuItem("Connected clients", client_detail,
                     status="available" if clients else "degraded",
                     icon="ir"),
        ]
        for payload in self.payloads:
            missing = missing_requirements(payload, self.app.radio_sim)
            status = "available"
            reason = ""
            detail = f"{payload.risk} v{payload.version}"
            if payload.manifest_error:
                status, reason = "error", "bad manifest"
            elif payload.error:
                status, reason = "error", payload.error
            elif missing:
                status, reason = "unavailable", "missing " + ",".join(missing)
            items.append(MenuItem(
                payload.name, reason or detail, status=status, icon="code", data=payload,
                enabled=not payload.manifest_error and not payload.error,
                reason=reason,
            ))
        if not self.payloads:
            items.append(MenuItem("No Wi-Fi payloads installed", "generic browser",
                                  status="unavailable", icon="code"))
        items += [
            MenuItem("All payloads", "generic browser", status="available", icon="code"),
            MenuItem("Target details", "BSSID / channel", status="available", icon="net"),
            MenuItem("Safety / legal", "authorized testing", status="available", icon="shield"),
        ]
        if not monitor_ok:
            items[0].enabled = False
            items[0].status = "unavailable"
            items[0].detail = monitor_note or items[0].detail
            items[0].reason = monitor_note or "monitor adapter required"
        self.set_items(items, keep=False)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def hints(self):
        return [("up/down", "Move"), ("enter", "Run"), ("r", "Reload"), ("esc", "Back")]

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "SCALPEL handshake":
            target = self.target
            self.app.push(ScalpelTargetScreen(self.app, scalpel.Target(
                str(target.get("ssid") or ""),
                str(target.get("bssid") or ""),
                str(target.get("channel") or ""),
                str(target.get("security") or ""),
                int(target.get("signal_percent") or 0),
                int(target.get("clients") or 0),
            )))
        elif item.label == "Connected clients":
            self._clients()
        elif item.data is not None:
            self.app.push(PayloadDetailScreen(self.app, self.store, item.data,
                                              target=self.target))
        elif item.label == "All payloads":
            self.app.push(PayloadsScreen(self.app))
        elif item.label == "Target details":
            self.app.push(TextScreen(self.app, "Wi-Fi Target",
                                     _target_lines(self.app, self.target),
                                     "Wi-Fi / Target"))
        elif item.label == "Safety / legal":
            self.app.push(TextScreen(self.app, "Target / Safety", _safety_lines(),
                                     "Wi-Fi / Target"))


def _target_lines(app, target: dict) -> list[str]:
    bssid = str(target.get("bssid") or "")
    clients = _clients_for(app, bssid)
    lines = [
        "# selected target",
        f"ssid      {target.get('ssid') or '<hidden>'}",
        f"bssid     {target.get('bssid') or '?'}",
        f"channel   {target.get('channel') or '?'}",
        f"frequency {target.get('frequency') or '?'}",
        f"security  {target.get('security') or 'open'}",
        f"signal    {target.get('signal_percent') or 0}%"
        + (f"  ({target.get('signal_dbm')} dBm)" if target.get("signal_dbm") else ""),
        f"vendor    {target.get('vendor') or 'unknown'}",
        f"clients   {len(clients)} MAC(s)"
        if clients else f"clients   {target.get('clients') or 'none'} associated (BSS Load)",
        f"source    {target.get('source') or 'scan'}",
        "",
    ]
    if clients:
        lines.append("# connected clients")
        for row in clients[:20]:
            lines.append(f"{row.mac}  {row.dbm if row.dbm is not None else '?'} dBm  "
                         f"{row.vendor or 'unknown'}")
    else:
        lines += [
            "# client identities",
            "No client MACs in the current Recon snapshot.",
            "Client MACs need a monitor-capable adapter and",
            "Recon running in monitor mode. The internal",
            "radio can only report an AP's BSS Load count.",
        ]
    lines += [
        "",
        "Native SCALPEL and target-aware payloads",
        "receive this context. Payloads can call",
        "api.target() to read it.",
    ]
    return lines


def _safety_lines() -> list[str]:
    return [
        "# target actions",
        "Use only on networks you own or have written",
        "permission to test.",
        "",
        "SCALPEL active mode sends deauth frames and",
        "requires typing SCALPEL to authorize. It also",
        "needs a monitor-capable adapter; the internal",
        "radio is managed/AP/IBSS only.",
        "",
        "Python payloads run with the selected target in",
        "CINDER_TARGET and keep their usual scope and",
        "active-confirmation checks.",
        "",
        "All actions and payload runs are logged locally.",
    ]
