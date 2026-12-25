"""Wi-Fi attack lab screens: target, run and loot."""

from __future__ import annotations

from ..hardware import attacklab, evilportal, scalpel
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_output


class AttackLabScreen(ListScreen):
    title = "Wi-Fi Attack Lab"
    breadcrumb = "Wi-Fi / Attack Lab"
    subtitle = "Authorized testing only. Target-specific, confirmed and logged."

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        status = attacklab.available()
        capable, detail = scalpel.monitor_status()
        portal_status, portal_detail = evilportal.readiness(sim=self.app.radio_sim)
        portal_summary = "captive portal + credential capture"
        if portal_status == "degraded":
            portal_summary = portal_detail
        targets = (attacklab.sim_targets() if self.app.radio_sim else
                   attacklab.targets(getattr(self.app, "recon_scanner", None)))
        items = [
            MenuItem("Choose target", f"{len(targets)} WPA/WPA2 cached",
                     status="available" if capable else "unavailable",
                     enabled=bool(targets) and capable,
                     reason=detail if not capable else "no WPA target in cache",
                     icon="wifi", meta={"active": True}),
            MenuItem("Rogue AP", "open AP + landing portal",
                     status="available" if status["rogue"] and capable
                     else "unavailable",
                     enabled=status["rogue"] and capable,
                     reason="hostapd/dnsmasq or monitor adapter missing",
                     icon="net", meta={"active": True}),
            MenuItem("Evil Portal", portal_summary,
                     status=portal_status,
                     enabled=portal_status != "unavailable",
                     reason=portal_detail, icon="net",
                     meta={"active": True}),
            MenuItem("Wi-Fi Ops", "PineAP / crack / capture",
                     status="available", icon="ir", meta={"active": True}),
            MenuItem("Beacon flood", "SSID noise",
                     status="available" if status["beacon"] and capable
                     else "unavailable",
                     enabled=status["beacon"] and capable,
                     reason="scapy or monitor adapter missing",
                     icon="ir", meta={"active": True}),
            MenuItem("Radio adapters", "monitor / AP picker",
                     status="available", icon="wifi"),
            MenuItem("WPS scan", "wash survey",
                     status="available" if status["wps_scan"] and capable
                     else "unavailable",
                     enabled=status["wps_scan"] and capable,
                     reason="wash or monitor adapter missing",
                     icon="wifi", meta={"active": True}),
            MenuItem("Loot", "captures + logs", status="available", icon="logs"),
            MenuItem("Capability", f"{sum(status.values())}/{len(status)} ready",
                     status="available", icon="shield"),
            MenuItem("Safety / legal", "authorized use", status="available",
                     icon="help"),
        ]
        self.set_items(items, keep=False)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Choose target":
            self.app.push(AttackTargetsScreen(self.app))
        elif item.label == "Rogue AP":
            self.app.prompt("Rogue AP", "SSID", "CINDER-TEST",
                            lambda ssid: self._rogue_ssid(ssid))
        elif item.label == "Evil Portal":
            from .evilportal import EvilPortalScreen
            self.app.push(EvilPortalScreen(self.app))
        elif item.label == "Wi-Fi Ops":
            from .wifiops import WifiOpsScreen
            self.app.push(WifiOpsScreen(self.app))
        elif item.label == "Beacon flood":
            self.app.prompt("Beacon flood", "SSID prefix", "CINDER-FLOOD",
                            lambda text: self._flood(text))
        elif item.label == "Radio adapters":
            from .radio import RadioScreen
            self.app.push(RadioScreen(self.app))
        elif item.label == "WPS scan":
            self.app.require_active(
                "", "Run an active WPS survey with wash. It sends probe "
                    "requests and listens for WPS information elements.",
                self._wps_scan, confirm_key="WPS", confirm_label="Scan")
        elif item.label == "Loot":
            self.app.push(TextScreen(self.app, "Attack loot",
                                     _loot_lines(self.app),
                                     "Wi-Fi / Attack Lab / Loot"))
        elif item.label == "Capability":
            self.app.push(TextScreen(self.app, "Attack capability",
                                     attacklab.lines(self.app.paths),
                                     "Wi-Fi / Attack Lab / Capability"))
        elif item.label == "Safety / legal":
            self.app.push(TextScreen(self.app, "Attack Lab / Safety",
                                     _safety_lines(),
                                     "Wi-Fi / Attack Lab / Safety"))

    def _rogue_ssid(self, ssid: str) -> None:
        self.app.prompt("Rogue AP", "Channel 1-14", "6",
                        lambda channel: self._rogue_channel(ssid, channel))

    def _rogue_channel(self, ssid: str, channel: str) -> None:
        self.app.prompt("Rogue AP", "Duration seconds", "120",
                        lambda duration: self._rogue_start(ssid, channel, duration))

    def _rogue_start(self, ssid: str, channel: str, duration: str) -> None:
        try:
            ch = max(1, min(14, int(channel)))
            secs = max(15, min(900, int(duration)))
        except ValueError:
            self.app.toast("channel/duration must be numbers")
            return
        self.app.require_active(
            "", f"Start an open rogue AP named {ssid!r} on channel {ch} for "
                f"{secs}s. It will use a spare Wi-Fi interface, run DHCP/DNS "
                "and serve a landing page that logs visits only.",
            lambda: self._run_rogue(ssid, ch, secs),
            confirm_key="ROGUE", confirm_label="Start")

    def _run_rogue(self, ssid: str, channel: int, duration: int) -> None:
        def work(job):
            ok = attacklab.rogue_ap(self.app.paths, ssid, channel, duration, job)
            job.progress(1.0, "done" if ok else "failed")
            return ok

        run_output(self.app, "Rogue AP", work, "Wi-Fi / Attack Lab",
                   timeout=duration + 60)

    def _flood(self, ssid: str) -> None:
        self.app.prompt("Beacon flood", "Frame count 1-256", "64",
                        lambda count: self._flood_start(ssid, count))

    def _flood_start(self, ssid: str, count: str) -> None:
        try:
            frames = max(1, min(attacklab.MAX_BEACONS, int(count)))
        except ValueError:
            self.app.toast("count must be a number")
            return
        self.app.require_active(
            "", f"Send {frames} beacon frames with SSIDs based on {ssid!r}. "
                "This creates visible fake networks and is noisy.",
            lambda: self._run_flood(ssid, frames),
            confirm_key="FLOOD", confirm_label="Send")

    def _run_flood(self, ssid: str, count: int) -> None:
        def work(job):
            ok = attacklab.beacon_flood(ssid, count, 6, job, self.app.paths.data)
            job.progress(1.0, "done" if ok else "failed")
            return ok

        run_output(self.app, "Beacon flood", work, "Wi-Fi / Attack Lab",
                   timeout=90)

    def _wps_scan(self) -> None:
        def work(job):
            ok = attacklab.wps_scan(job, timeout=25, data_root=self.app.paths.data)
            job.progress(1.0, "done" if ok else "failed")
            return ok

        run_output(self.app, "WPS scan", work, "Wi-Fi / Attack Lab",
                   timeout=45)


class AttackTargetsScreen(ListScreen):
    title = "Attack targets"
    breadcrumb = "Wi-Fi / Attack Lab / Targets"
    empty_text = "No WPA/WPA2 targets in the scan cache."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        rows = (attacklab.sim_targets() if self.app.radio_sim else
                attacklab.targets(getattr(self.app, "recon_scanner", None)))
        items = []
        for row in rows:
            detail = row.detail
            if row.clients:
                detail += f"  {row.clients}c"
            items.append(MenuItem(row.display, detail, status="available",
                                  icon="wifi", data=row))
        self.set_items(items, keep=False)
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        self.app.push(AttackTargetScreen(self.app, item.data))


class AttackTargetScreen(ListScreen):
    breadcrumb = "Wi-Fi / Attack Lab / Target"

    def __init__(self, app, target: scalpel.Target):
        super().__init__(app)
        self.target = target
        self.title = f"Attack: {target.ssid or '<hidden>'}"
        self._build()

    def _build(self) -> None:
        supported, reason = scalpel.security_supported(self.target.security)
        capable, detail = (True, "simulator") if self.app.radio_sim else scalpel.monitor_status()
        deauth_ok = capable
        wpa_ok = supported and capable
        deauth_why = "" if deauth_ok else detail
        wpa_why = reason if not supported else ("" if capable else detail)
        items = [
            MenuItem("Deauth burst", "client/all, rate-limited",
                     status="available" if deauth_ok else "unavailable",
                     enabled=deauth_ok, reason=deauth_why, icon="ir",
                     meta={"active": True}),
            MenuItem("PMKID capture", "hcxdumptool + hcxpcapngtool",
                     status="available" if wpa_ok else "unavailable",
                     enabled=wpa_ok, reason=wpa_why, icon="wifi",
                     meta={"active": True}),
            MenuItem("Passive handshake", f"wait {scalpel.PASSIVE_TIMEOUT}s",
                     status="available" if wpa_ok else "unavailable",
                     enabled=wpa_ok, reason=wpa_why, icon="wifi",
                     meta={"active": True}),
            MenuItem("Active handshake", "deauth + capture",
                     status="available" if wpa_ok else "unavailable",
                     enabled=wpa_ok, reason=wpa_why, icon="ir",
                     meta={"active": True}),
            MenuItem("WPS attack", "reaver",
                     status="available" if wpa_ok else "unavailable",
                     enabled=wpa_ok, reason=wpa_why, icon="net",
                     meta={"active": True}),
            MenuItem("Target details", "BSSID / channel",
                     status="available", icon="net"),
        ]
        self.set_items(items, keep=False)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Deauth burst":
            self.app.prompt("Deauth", "Client MAC or blank for all", "",
                            lambda client: self._deauth(client))
        elif item.label == "PMKID capture":
            self.app.prompt("PMKID", "Timeout seconds", "90",
                            lambda text: self._pmkid(text))
        elif item.label == "Passive handshake":
            self.app.require_active(
                self.target.bssid,
                f"Capture a passive WPA handshake for {self.target.bssid}.",
                lambda: self._handshake("passive", ""))
        elif item.label == "Active handshake":
            self.app.require_active(
                self.target.bssid,
                f"Capture a WPA handshake for {self.target.bssid} and "
                    "send scoped deauth bursts to force a reconnect.",
                lambda: self._handshake("active", "SCALPEL"),
                confirm_key="SCALPEL", confirm_label="Capture")
        elif item.label == "WPS attack":
            self.app.prompt("WPS attack", "Attack time limit (seconds)", "300",
                            lambda text: self._wps(text))
        elif item.label == "Target details":
            self.app.push(TextScreen(self.app, "Attack target", [
                "# target",
                f"ssid      {self.target.ssid or '<hidden>'}",
                f"bssid     {self.target.bssid}",
                f"channel   {self.target.channel}",
                f"security  {self.target.security or 'open'}",
                f"signal    {self.target.signal}%",
                "",
                "Every action is scoped to this BSSID.",
                "Deauth is rate-limited and requires confirmation.",
                "PMKID/handshake captures stay local.",
            ], "Wi-Fi / Attack Lab / Target"))

    def _deauth(self, client: str) -> None:
        self.app.prompt("Deauth", "Frame count 1-128", "8",
                        lambda text: self._deauth_start(client, text))

    def _deauth_start(self, client: str, text: str) -> None:
        try:
            count = max(1, min(attacklab.MAX_DEAUTH, int(text)))
        except ValueError:
            self.app.toast("count must be a number")
            return
        who = client.strip() or "all clients"
        self.app.require_active(
            self.target.bssid,
            f"Send {count} deauth frames to {who} on {self.target.bssid}.",
            lambda: self._run_deauth(client, count),
            confirm_key="DEAUTH", confirm_label="Send")

    def _run_deauth(self, client: str, count: int) -> None:
        def work(job):
            ok = attacklab.deauth(self.target, client, count, job, self.app.paths.data)
            job.progress(1.0, "done" if ok else "failed")
            return ok

        run_output(self.app, "Deauth burst", work, "Wi-Fi / Attack Lab",
                   timeout=90)

    def _pmkid(self, text: str) -> None:
        try:
            timeout = max(20, min(300, int(text)))
        except ValueError:
            self.app.toast("timeout must be a number")
            return
        self.app.require_active(
            self.target.bssid,
            f"Capture PMKID for {self.target.bssid} for up to {timeout}s. "
                "This uses hcxdumptool on the monitor-capable adapter.",
            lambda: self._run_pmkid(timeout),
            confirm_key="PMKID", confirm_label="Capture")

    def _run_pmkid(self, timeout: int) -> None:
        def work(job):
            path = attacklab.pmkid(self.app.paths, self.target, timeout, job)
            job.progress(1.0, "done" if path else "failed")
            return path

        run_output(self.app, "PMKID capture", work, "Wi-Fi / Attack Lab",
                   timeout=timeout + 120)

    def _handshake(self, mode: str, key: str) -> None:
        def work(job):
            path = attacklab.handshake(self.app.paths, self.target, mode, job)
            job.progress(1.0, "done" if path else "failed")
            return path

        run_output(self.app, f"{mode.title()} handshake", work,
                   "Wi-Fi / Attack Lab", timeout=420)

    def _wps(self, text: str) -> None:
        try:
            timeout = max(30, min(900, int(text)))
        except ValueError:
            self.app.toast("timeout must be a number")
            return
        self.app.require_active(
            self.target.bssid,
            f"Run reaver against {self.target.bssid} for up to {timeout}s. "
                "WPS attacks can lock the access point and take a long time.",
            lambda: self._run_wps(timeout),
            confirm_key="WPS", confirm_label="Attack")

    def _run_wps(self, timeout: int) -> None:
        def work(job):
            ok = attacklab.wps_attack(self.target, timeout, job, self.app.paths.data)
            job.progress(1.0, "done" if ok else "failed")
            return ok

        run_output(self.app, "WPS attack", work, "Wi-Fi / Attack Lab",
                   timeout=timeout + 60)


def _loot_lines(app) -> list[str]:
    roots = [
        attacklab.loot_root(app.paths),
        scalpel.handshake_dir(app.paths.data),
    ]
    lines = ["# attack loot", ""]
    for root in roots:
        lines.append(str(root))
        try:
            rows = sorted(root.rglob("*")) if root.exists() else []
        except OSError:
            rows = []
        files = [row for row in rows if row.is_file()]
        if not files:
            lines.append("  empty")
        for path in files[-40:]:
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            lines.append(f"  {path.name}  {size} bytes")
        lines.append("")
    return lines


def _safety_lines() -> list[str]:
    return [
        "# Authorized testing only",
        "The Attack Lab sends real 802.11 frames and",
        "changes the state of a monitor-capable adapter.",
        "",
        "Rules enforced by CINDER:",
        "  - scope check before every action",
        "  - one confirm click for attacks",
        "  - target-specific BSSID/channel only",
        "  - deauth/beacon counts are rate-limited",
        "  - captures and logs stay local",
        "  - the rogue AP landing page logs visits only",
        "  - Evil Portal capture needs a confirm click",
        "",
        "Do not use these tools on networks you do not own",
        "or have written permission to test.",
        "",
        "The rogue AP refuses the interface that carries",
        "the default route, so it cannot replace CINDER's",
        "own management link. Use a spare USB adapter.",
    ]
