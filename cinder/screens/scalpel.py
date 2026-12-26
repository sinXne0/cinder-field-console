"""SCALPEL screens: pick a WPA target and start a scoped capture."""

from __future__ import annotations

from ..hardware import scalpel
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_output


class ScalpelScreen(ListScreen):
    title = "SCALPEL"
    breadcrumb = "Wi-Fi / SCALPEL"
    subtitle = "Targeted WPA/WPA2 handshake capture. Authorized testing only."

    def on_enter(self) -> None:
        self._build()

    def _build(self) -> None:
        if self.app.radio_sim:
            capable, detail = True, "simulator: monitor adapter assumed"
        else:
            capable, detail = scalpel.monitor_status()
        targets = scalpel.sim_targets() if self.app.radio_sim else scalpel.cached_targets()
        out_dir = scalpel.handshake_dir(self.app.paths.data)
        files = scalpel.handshake_files(out_dir)
        items = []
        if not capable:
            items.append(MenuItem("Monitor adapter required", detail,
                                  status="unavailable", icon="wifi"))
        items.append(MenuItem("Choose access point", f"{len(targets)} cached WPA",
                              status="available" if capable else "unavailable",
                              enabled=capable, reason="monitor adapter required",
                              icon="wifi"))
        items += [
            MenuItem("Handshake folder", f"{len(files)} files", status="available",
                     icon="logs"),
            MenuItem("Safety / legal", "authorized use", status="available", icon="shield"),
        ]
        self.set_items(items, keep=False)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Monitor adapter required":
            self.app.push(TextScreen(self.app, "SCALPEL / Adapter", [
                "# monitor adapter required",
                scalpel.monitor_status()[1],
                "",
                "SCALPEL needs an interface whose phy advertises",
                "monitor mode. The internal CardputerZero radio",
                "reports managed, AP and IBSS only.",
                "",
                "Attach a monitor-capable USB Wi-Fi adapter,",
                "then reopen this screen. Check with:",
                "  iw list",
                "",
                "The capture also needs airmon-ng, airodump-ng,",
                "aireplay-ng and wpapcap2john (present in the image).",
            ], "Wi-Fi / SCALPEL"))
        elif item.label == "Choose access point":
            self.app.push(ScalpelTargetsScreen(self.app))
        elif item.label == "Handshake folder":
            self.app.push(TextScreen(self.app, "Handshakes", _handshake_lines(self.app),
                                     "Wi-Fi / SCALPEL"))
        elif item.label == "Safety / legal":
            self.app.push(TextScreen(self.app, "SCALPEL / Safety", _safety_lines(),
                                     "Wi-Fi / SCALPEL"))


class ScalpelTargetsScreen(ListScreen):
    title = "SCALPEL Targets"
    breadcrumb = "Wi-Fi / SCALPEL"
    empty_text = "No WPA/WPA2 targets in the scan cache."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        rows = scalpel.sim_targets() if self.app.radio_sim else scalpel.cached_targets()
        items = []
        for row in rows:
            detail = row.detail
            if row.clients:
                detail += f"  {row.clients}c"
            items.append(MenuItem(row.display, detail, status="available", data=row))
        self.set_items(items, keep=False)
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        self.app.push(ScalpelTargetScreen(self.app, item.data))


class ScalpelTargetScreen(ListScreen):
    title = "SCALPEL Target"
    breadcrumb = "Wi-Fi / SCALPEL"

    def __init__(self, app, target: scalpel.Target):
        super().__init__(app)
        self.target = target
        self.title = f"SCALPEL: {target.ssid or '<hidden>'}"

    def on_enter(self) -> None:
        self._build()

    def _build(self) -> None:
        supported, reason = scalpel.security_supported(self.target.security)
        if self.app.radio_sim:
            monitor_ok, monitor_note = True, "simulator: monitor adapter assumed"
        else:
            monitor_ok, monitor_note = scalpel.monitor_status()
        enabled = supported and monitor_ok
        if not supported:
            capture_reason = reason
        elif not monitor_ok:
            capture_reason = monitor_note
        else:
            capture_reason = ""
        items = [
            MenuItem("Passive capture", f"wait {scalpel.PASSIVE_TIMEOUT}s",
                     status="unverified" if enabled else "unavailable", icon="wifi",
                     meta={"active": True}, enabled=enabled, reason=capture_reason),
            MenuItem("Active deauth", f"up to {scalpel.MAX_DEAUTH} bursts",
                     status="unverified" if enabled else "unavailable", icon="ir",
                     meta={"active": True}, enabled=enabled, reason=capture_reason),
            MenuItem("Target details", "BSSID / channel", status="available", icon="net"),
            MenuItem("Handshake folder", "local captures", status="available", icon="logs"),
            MenuItem("Safety / legal", "authorized use", status="available", icon="shield"),
        ]
        self.set_items(items, keep=False)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Passive capture":
            self._start("passive", confirm_key="")
        elif item.label == "Active deauth":
            self._start("active", confirm_key="SCALPEL")
        elif item.label == "Target details":
            self.app.push(TextScreen(self.app, "SCALPEL / Target", [
                "# target",
                f"ssid      {self.target.ssid or '<hidden>'}",
                f"bssid     {self.target.bssid}",
                f"channel   {self.target.channel}",
                f"security  {self.target.security or 'open'}",
                f"signal    {self.target.signal}%",
                f"clients   {self.target.clients or 'unknown'}",
                "",
                "SCALPEL captures only this BSSID.",
                "It locks the monitor adapter to this channel.",
                "Active mode may deauthenticate one client or all",
                "clients of this BSSID to force a reconnect.",
            ], "Wi-Fi / SCALPEL"))
        elif item.label == "Handshake folder":
            self.app.push(TextScreen(self.app, "Handshakes", _handshake_lines(self.app),
                                     "Wi-Fi / SCALPEL"))
        elif item.label == "Safety / legal":
            self.app.push(TextScreen(self.app, "SCALPEL / Safety", _safety_lines(),
                                     "Wi-Fi / SCALPEL"))

    def _start(self, mode: str, confirm_key: str) -> None:
        target = self.target
        supported, reason = scalpel.security_supported(target.security)
        if not supported:
            self.app.toast(reason)
            return
        if mode == "active":
            purpose = (
                f"Start ACTIVE SCALPEL capture for {target.ssid or '<hidden>'} "
                f"({target.bssid}) on channel {target.channel}.\n\n"
                "This switches a monitor-capable adapter and sends deauth frames "
                "to force a WPA/WPA2 reconnect. It can disrupt the selected "
                "network. Use only with explicit authorization."
            )
        else:
            purpose = (
                f"Start PASSIVE SCALPEL capture for {target.ssid or '<hidden>'} "
                f"({target.bssid}) on channel {target.channel}.\n\n"
                "This switches a monitor-capable adapter and waits for a natural "
                "WPA/WPA2 reconnect. It does not send deauth frames."
            )
        self.app.require_active(target.bssid, purpose,
                                lambda: self._run(mode),
                                confirm_key=confirm_key)

    def _run(self, mode: str) -> None:
        target = self.target
        out_dir = scalpel.handshake_dir(self.app.paths.data)
        if self.app.radio_sim:
            self.app.push(TextScreen(self.app, "SCALPEL / Simulator", [
                "# simulator",
                f"target  {target.ssid} {target.bssid}",
                f"mode    {mode}",
                "",
                "No radio action was taken in simulator mode.",
                "On hardware SCALPEL uses airmon-ng, airodump-ng",
                "and (active mode) aireplay-ng.",
            ], "Wi-Fi / SCALPEL"))
            return
        self.app.log.event("scalpel", "start", target=target.bssid,
                           ssid=target.ssid, mode=mode, channel=target.channel)

        def work(job):
            path = scalpel.capture(target, mode, out_dir, job)
            cancelled = job.cancel_event.is_set()
            result = _result_message(path, cancelled, job.error)
            self.app.log.event("scalpel", "finish", target=target.bssid, mode=mode,
                               result=result, path=str(path) if path else "")
            if path:
                job.log(f"+ HANDSHAKE CAPTURED: {path}")
            else:
                job.log(f"!{result}")
            self.app.toast(result, seconds=5.0)
            return path

        limit = scalpel.ACTIVE_TIMEOUT if mode == "active" else scalpel.PASSIVE_TIMEOUT
        run_output(self.app, f"SCALPEL ({mode})", work, "Wi-Fi / SCALPEL",
                   timeout=limit + 90)


def _handshake_lines(app) -> list[str]:
    out_dir = scalpel.handshake_dir(app.paths.data)
    files = scalpel.handshake_files(out_dir)
    lines = ["# handshake loot", f"loot    {out_dir.parent}", f"folder  {out_dir}", ""]
    if not files:
        lines += ["No captures yet.", "Run a SCALPEL capture first."]
    else:
        for path in files:
            lines.append(f"{scalpel.human_size(path):>8}  {path.name}")
    lines += ["", "Raw .cap files and exports stay local.",
              "Exports may be .22000, .john or .hccapx."]
    return lines


def _result_message(path, cancelled: bool = False, error: str = "") -> str:
    if cancelled:
        return "CAPTURE CANCELLED"
    if path:
        return "HANDSHAKE CAPTURED"
    if error:
        return "CAPTURE FAILED"
    return "NO HANDSHAKE FOUND"


def _safety_lines() -> list[str]:
    return [
        "# SCALPEL safety",
        "Use only on networks you own or have written",
        "permission to test. Active mode sends deauth",
        "frames and can interrupt other people's traffic.",
        "",
        "SCALPEL rejects WPA3/SAE/OWE, WEP, open and",
        "enterprise/EAP targets. It captures one BSSID",
        "at a time and writes only to local storage.",
        "",
        "Active mode requires typing SCALPEL to authorize.",
        "Every start and finish is recorded in the local",
        "session log. Nothing is uploaded.",
        "",
        "The internal CardputerZero radio has no monitor",
        "mode. Use a monitor-capable USB adapter.",
    ]
