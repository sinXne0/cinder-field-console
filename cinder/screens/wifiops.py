"""Wi-Fi Ops: PineAP-style pool, cracking, WPS, EAP, chain, dashboard, Kismet."""

from __future__ import annotations

from pathlib import Path

from .. import privacy
from ..hardware import (attacklab, cracking, eap, evilportal, kismet, pineap,
                        radio, scalpel, wifi, wifiops, wps)
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_output


def _snapshot(app):
    scanner = getattr(app, "recon_scanner", None)
    try:
        return scanner.snapshot() if scanner is not None else None
    except Exception:
        return None


def _size(value: int) -> str:
    value = max(0, int(value or 0))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f}{unit}" if unit == "B" else f"{value:.1f}{unit}"
        value /= 1024
    return str(value)


def _onoff(value) -> str:
    return "on" if value else "off"


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _loot_rows(root: Path, limit: int = 40) -> list[str]:
    """Newest loot files with sizes, skipping anything that vanished."""
    if not root.is_dir():
        return []
    try:
        candidates = list(root.rglob("*"))
    except OSError:
        return []
    rows: list[Path] = []
    for path in candidates:
        try:
            if path.is_file():
                rows.append(path)
        except OSError:
            continue
    rows.sort(key=_mtime, reverse=True)
    out: list[str] = []
    for path in rows[:limit]:
        try:
            size = path.stat().st_size
        except OSError:
            continue
        out.append(f"{path.name}  {_size(size)}")
    return out


class WifiOpsScreen(ListScreen):
    title = "Wi-Fi Ops"
    breadcrumb = "Wi-Fi / Ops"
    subtitle = "PineAP-style pool, cracking, WPS, EAP, chains and dashboards."

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        pool = pineap.load_pool(self.app.paths)
        captures = cracking.discover_captures(self.app.paths)
        tools = cracking.available(self.app.paths)
        eap_ok = self.app.radio_sim or eap.available()
        kismet_ok = self.app.radio_sim or kismet.available()
        pcap = "on" if getattr(self.app, "recon_pcap", False) else "off"
        items = [
            MenuItem("PineAP SSID pool", f"{len(pool)} SSID(s)",
                     status="available" if pineap.available(self.app.radio_sim)[0]
                     else "degraded", icon="wifi", meta={"active": True}),
            MenuItem("Cracking queue", f"{len(captures)} capture(s)",
                     status="available" if (tools["aircrack-ng"] or tools["hashcat"])
                     else "unavailable",
                     reason="aircrack-ng/hashcat missing", icon="code"),
            MenuItem("WPS tools", "scan / PixieDust / PIN",
                     status="available", icon="usb"),
            MenuItem("EAP capture", "hostapd-mana" if eap_ok else "hostapd-mana missing",
                     status="available" if eap_ok else "unavailable",
                     enabled=eap_ok, reason="hostapd-mana is not installed",
                     icon="shield", meta={"active": True}),
            MenuItem("Attack chain", "capture -> portal", status="available",
                     icon="ir", meta={"active": True}),
            MenuItem("Recon PCAP + channels", f"PCAP {pcap}",
                     status="available", icon="logs"),
            MenuItem("Web dashboard", "token-gated LAN page", status="available",
                     icon="net", meta={"active": True}),
            MenuItem("Kismet capture", "separate engine" if kismet_ok else "kismet missing",
                     status="available" if kismet_ok else "unavailable",
                     enabled=kismet_ok, reason="kismet is not installed",
                     icon="net", meta={"active": True}),
            MenuItem("Rogue AP options", "NAT / MAC filters",
                     status="available", icon="settings"),
            MenuItem("Safety / legal", "authorized use", status="available",
                     icon="help"),
        ]
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "PineAP SSID pool":
            self.app.push(PineAPScreen(self.app))
        elif item.label == "Cracking queue":
            self.app.push(CrackingScreen(self.app))
        elif item.label == "WPS tools":
            self.app.push(WpsToolsScreen(self.app))
        elif item.label == "EAP capture":
            self.app.push(EapScreen(self.app))
        elif item.label == "Attack chain":
            self.app.push(AttackChainScreen(self.app))
        elif item.label == "Recon PCAP + channels":
            from .recon import ReconSettingsScreen
            self.app.push(ReconSettingsScreen(self.app))
        elif item.label == "Web dashboard":
            self.app.push(WifiOpsWebScreen(self.app))
        elif item.label == "Kismet capture":
            self.app.push(KismetScreen(self.app))
        elif item.label == "Rogue AP options":
            self.app.push(RogueAPOptionsScreen(self.app))
        elif item.label == "Safety / legal":
            self.app.push(TextScreen(self.app, "Wi-Fi Ops / Safety", _safety_lines(),
                                     "Wi-Fi / Ops / Safety"))


# ---------------------------------------------------------------------------
# PineAP
# ---------------------------------------------------------------------------


class PineAPScreen(ListScreen):
    title = "PineAP SSID pool"
    breadcrumb = "Wi-Fi / Ops / PineAP"
    subtitle = "Advertise probed or manual SSIDs as an open multi-BSSID AP."

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        pool = pineap.load_pool(self.app.paths)
        for value in pool:
            privacy.register_ssid(value)
        options = pineap.load_options(self.app.paths)
        ok, note = pineap.available(sim=self.app.radio_sim)
        items = [
            MenuItem("Start responder", f"{len(pool)} SSID(s) · ch6",
                     status="available" if (ok and pool) else "degraded",
                     enabled=ok and bool(pool),
                     reason=note if not ok else "pool is empty", icon="wifi",
                     meta={"active": True}),
            MenuItem("Import probed SSIDs", "from the current Recon snapshot",
                     status="available", icon="net"),
            MenuItem("Add SSID", "manual entry", status="available", icon="code"),
            MenuItem("Pool entries", f"{len(pool)} entries", status="available",
                     icon="logs"),
            MenuItem("NAT / filters",
                     f"NAT {_onoff(options.nat)} · "
                     f"{len(options.allow_macs) + len(options.deny_macs)} MAC rules",
                     status="available", icon="settings"),
            MenuItem("Status / loot", str(pineap.loot_root(self.app.paths)),
                     status="available", icon="logs"),
        ]
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Start responder":
            self._start()
        elif item.label == "Import probed SSIDs":
            added = pineap.merge_probes(self.app.paths, _snapshot(self.app))
            self.app.toast(f"+{added} SSIDs" if added else "no new probed SSIDs")
            self._build()
        elif item.label == "Add SSID":
            self.app.prompt("PineAP", "SSID", "", self._add, max_len=32)
        elif item.label == "Pool entries":
            self.app.push(PineAPPoolScreen(self.app))
        elif item.label == "NAT / filters":
            self.app.push(PineAPOptionsScreen(self.app))
        elif item.label == "Status / loot":
            self.app.push(TextScreen(self.app, "PineAP status",
                                     pineap.lines(self.app.paths),
                                     "Wi-Fi / Ops / PineAP"))

    def _add(self, ssid: str) -> None:
        value = " ".join(ssid.split())[:32]
        if not value:
            self.app.toast("SSID cannot be empty")
            return
        pool = pineap.load_pool(self.app.paths)
        if value not in pool:
            pool.append(value)
            pineap.save_pool(self.app.paths, pool)
        self._build()

    def _start(self) -> None:
        self.app.prompt("PineAP", "Channel 1-14", "6", self._channel)

    def _channel(self, text: str) -> None:
        try:
            channel = max(1, min(14, int(text)))
        except ValueError:
            self.app.toast("channel must be 1-14")
            return
        self.app.prompt("PineAP", "Duration seconds 15-3600", "120",
                        lambda value: self._duration(channel, value))

    def _duration(self, channel: int, text: str) -> None:
        try:
            duration = max(15, min(3600, int(text)))
        except ValueError:
            self.app.toast("duration must be a number")
            return
        options = pineap.load_options(self.app.paths)
        pool = pineap.load_pool(self.app.paths)
        if not pool:
            self.app.toast("the SSID pool is empty")
            return
        self.app.require_active(
            "", f"Advertise {len(pool)} pooled SSID(s) as an open AP on "
                f"channel {channel} for {duration}s. NAT {_onoff(options.nat)}, "
                "MAC filters active. Only use with written authorization.",
            lambda: self._run(channel, duration), confirm_key="PINEAP",
            confirm_label="Start")

    def _run(self, channel: int, duration: int) -> None:
        options = pineap.load_options(self.app.paths)
        pool = pineap.load_pool(self.app.paths)
        run_output(self.app, "PineAP responder",
                   lambda job: pineap.run(self.app.paths, pool, channel, duration,
                                          options, job),
                   "Wi-Fi / Ops / PineAP", timeout=duration + 120)


class PineAPPoolScreen(ListScreen):
    title = "SSID pool"
    breadcrumb = "Wi-Fi / Ops / PineAP / Pool"
    empty_text = "The pool is empty."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        pool = pineap.load_pool(self.app.paths)
        for value in pool:
            privacy.register_ssid(value)
        items = [MenuItem(ssid, "select to remove", status="available",
                          icon="wifi", data=ssid) for ssid in pool]
        items.append(MenuItem("Add SSID", "manual entry", status="available",
                              icon="code", data=None))
        self.set_items(items, keep=False)
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.data is None:
            self.app.prompt("PineAP", "SSID", "", self._add, max_len=32)
            return
        self.app.confirm("Remove SSID", f"Remove {item.data!r} from the pool?",
                         "Remove", lambda: self._remove(item.data),
                         danger=True)
    def _add(self, text: str) -> None:
        value = " ".join(text.split())[:32]
        if value:
            pool = pineap.load_pool(self.app.paths)
            if value not in pool:
                pool.append(value)
                pineap.save_pool(self.app.paths, pool)
        self.refresh()

    def _remove(self, ssid: str) -> None:
        pool = [value for value in pineap.load_pool(self.app.paths) if value != ssid]
        pineap.save_pool(self.app.paths, pool)
        self.refresh()


class PineAPOptionsScreen(ListScreen):
    title = "PineAP options"
    breadcrumb = "Wi-Fi / Ops / PineAP / Options"
    subtitle = "NAT sharing and hostapd MAC/client filters."

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        options = pineap.load_options(self.app.paths)
        up = options.upstream or "auto"
        items = [
            MenuItem("NAT sharing", _onoff(options.nat), status="available",
                     icon="net"),
            MenuItem("Upstream interface", up, status="available", icon="wifi"),
            MenuItem("Allow MACs", f"{len(options.allow_macs)} entries",
                     status="available", icon="shield"),
            MenuItem("Deny MACs", f"{len(options.deny_macs)} entries",
                     status="available", icon="shield"),
            MenuItem("Max clients", str(options.max_clients or "unlimited"),
                     status="available", icon="usb"),
            MenuItem("Client isolation", _onoff(options.isolate),
                     status="available", icon="settings"),
        ]
        self.set_items(items, keep=True)

    def _save(self, options) -> None:
        pineap.save_options(self.app.paths, options)
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        options = pineap.load_options(self.app.paths)
        if item.label == "NAT sharing":
            options.nat = not options.nat
            self._save(options)
        elif item.label == "Upstream interface":
            choices = [""] + wifi.interfaces()
            try:
                index = choices.index(options.upstream)
            except ValueError:
                index = 0
            options.upstream = choices[(index + 1) % len(choices)]
            self._save(options)
        elif item.label == "Allow MACs":
            self.app.prompt("PineAP", "Comma-separated allow MACs",
                            ", ".join(options.allow_macs), self._set_allow, max_len=500)
        elif item.label == "Deny MACs":
            self.app.prompt("PineAP", "Comma-separated deny MACs",
                            ", ".join(options.deny_macs), self._set_deny, max_len=500)
        elif item.label == "Max clients":
            self.app.prompt("PineAP", "Max clients 0-128",
                            str(options.max_clients), self._set_max)
        elif item.label == "Client isolation":
            options.isolate = not options.isolate
            self._save(options)

    def _set_allow(self, text: str) -> None:
        options = pineap.load_options(self.app.paths)
        options.allow_macs = [v.strip() for v in text.split(",") if v.strip()]
        self._save(options)

    def _set_deny(self, text: str) -> None:
        options = pineap.load_options(self.app.paths)
        options.deny_macs = [v.strip() for v in text.split(",") if v.strip()]
        self._save(options)

    def _set_max(self, text: str) -> None:
        options = pineap.load_options(self.app.paths)
        try:
            options.max_clients = max(0, min(128, int(text)))
        except ValueError:
            self.app.toast("must be a number")
            return
        self._save(options)


# ---------------------------------------------------------------------------
# Cracking
# ---------------------------------------------------------------------------


class CrackingScreen(ListScreen):
    title = "Cracking queue"
    breadcrumb = "Wi-Fi / Ops / Cracking"
    subtitle = "Run aircrack-ng or hashcat against local captures."

    def __init__(self, app):
        super().__init__(app)
        self.wordlist_index = 0

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        captures = cracking.discover_captures(self.app.paths)
        wordlists = cracking.discover_wordlists(self.app.paths)
        self.wordlist_index = min(self.wordlist_index, max(0, len(wordlists) - 1))
        current = wordlists[self.wordlist_index] if wordlists else None
        tools = cracking.available(self.app.paths)
        ready = bool(tools["aircrack-ng"] or tools["hashcat"]) and current is not None
        items = [
            MenuItem("Wordlist", current.name if current else "none",
                     status="available" if current else "unavailable",
                     reason="put .txt wordlists in /var/lib/cinder/wordlists",
                     icon="logs"),
            MenuItem("Cracked keys", "local results", status="available", icon="logs"),
        ]
        for path in captures:
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            items.append(MenuItem(path.name, f"{_size(size)} · {path.suffix[1:]}",
                                  status="available" if ready else "unavailable",
                                  enabled=ready,
                                  reason="need a capture, a wordlist and aircrack/hashcat",
                                  icon="code", data=path))
        if not captures:
            items.append(MenuItem("No captures", "run a handshake/PMKID capture first",
                                  status="unavailable", icon="code"))
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Wordlist":
            wordlists = cracking.discover_wordlists(self.app.paths)
            if not wordlists:
                self.app.toast("no wordlists found")
                return
            self.app.push(WordlistScreen(self.app, wordlists, self.wordlist_index,
                                         self._set_wordlist))
        elif item.label == "Cracked keys":
            self.app.push(CrackedKeysScreen(self.app))
        elif item.data is not None:
            self._crack(item.data)

    def _set_wordlist(self, index: int) -> None:
        self.wordlist_index = index
        self._build()

    def _crack(self, capture: Path) -> None:
        wordlists = cracking.discover_wordlists(self.app.paths)
        if not wordlists:
            self.app.toast("no wordlist selected")
            return
        wordlist = wordlists[min(self.wordlist_index, len(wordlists) - 1)]
        self.app.confirm(
            "Crack capture",
            f"Run {wordlist.name} against {capture.name}? This is local work "
            "and can take a long time.",
            "Crack", lambda: self._run(capture, wordlist),
        )

    def _run(self, capture: Path, wordlist: Path) -> None:
        run_output(self.app, "Cracking queue",
                   lambda job: cracking.crack(self.app.paths, capture, wordlist,
                                              job, "auto", 1800),
                   "Wi-Fi / Ops / Cracking", timeout=1900)


class WordlistScreen(ListScreen):
    title = "Wordlists"
    breadcrumb = "Wi-Fi / Ops / Cracking / Wordlists"

    def __init__(self, app, wordlists: list[Path], current: int, on_pick):
        super().__init__(app)
        self.on_pick = on_pick
        items = []
        for index, path in enumerate(wordlists):
            detail = "current" if index == current else _size(_file_size(path))
            items.append(MenuItem(path.name, detail, status="available",
                                  icon="logs", data=index))
        self.set_items(items, keep=False)

    def on_activate(self, item: MenuItem) -> None:
        self.on_pick(int(item.data))
        self.app.back()


class CrackedKeysScreen(TextScreen):
    def __init__(self, app):
        lines = ["# cracked keys", str(cracking.cracked_dir(app.paths)), ""]
        root = cracking.cracked_dir(app.paths)
        files = sorted(root.glob("*.txt")) if root.is_dir() else []
        if not files:
            lines.append("No cracked keys yet.")
        for path in files[-20:]:
            try:
                lines += [f"# {path.name}"] + path.read_text(
                    encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
        super().__init__(app, "Cracked keys", lines, "Wi-Fi / Ops / Cracking")


# ---------------------------------------------------------------------------
# WPS
# ---------------------------------------------------------------------------


class WpsToolsScreen(ListScreen):
    title = "WPS tools"
    breadcrumb = "Wi-Fi / Ops / WPS"
    subtitle = "wash survey and reaver/bully PixieDust or PIN attack."

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        tools = wps.available()
        capable, detail = scalpel.monitor_status()
        items = [
            MenuItem("WPS scan", "wash survey",
                     status="available" if tools["wash"] and capable else "unavailable",
                     enabled=tools["wash"] and capable,
                     reason="wash or monitor adapter missing", icon="wifi",
                     meta={"active": True}),
            MenuItem("WPS attack targets", "PixieDust then PIN",
                     status="available" if (tools["reaver"] or tools["bully"]) and capable
                     else "unavailable",
                     enabled=(tools["reaver"] or tools["bully"]) and capable,
                     reason="reaver/bully or monitor adapter missing", icon="ir",
                     meta={"active": True}),
            MenuItem("WPS loot", str(wps.loot_dir(self.app.paths)),
                     status="available", icon="logs"),
            MenuItem("What is WPS?", "PIN / PixieDust explainer",
                     status="available", icon="help"),
            MenuItem("Capability", detail, status="available", icon="shield"),
        ]
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "WPS scan":
            self.app.require_active(
                "", "Run an active WPS survey. It uses wash on the monitor "
                    "adapter and sends probe requests.", self._scan,
                confirm_key="WPS", confirm_label="Scan")
        elif item.label == "WPS attack targets":
            from .attacklab import AttackTargetsScreen
            self.app.push(AttackTargetsScreen(self.app))
        elif item.label == "WPS loot":
            root = wps.loot_dir(self.app.paths)
            self.app.push(TextScreen(self.app, "WPS loot", [
                "# WPS loot", str(root), "",
            ] + (_loot_rows(root) or ["empty"]), "Wi-Fi / Ops / WPS"))
        elif item.label == "What is WPS?":
            self.app.push(TextScreen(self.app, "What is WPS?",
                                     _WPS_HELP, "Wi-Fi / Ops / WPS / Help"))
        elif item.label == "Capability":
            self.app.push(TextScreen(self.app, "WPS capability", [
                "# WPS tools",
                f"wash   {_onoff(wps.available()['wash'])}",
                f"reaver {_onoff(wps.available()['reaver'])}",
                f"bully  {_onoff(wps.available()['bully'])}",
                "", "WPS attacks need a monitor-capable adapter.",
                "PixieDust runs first; PIN runs if time remains.",
            ], "Wi-Fi / Ops / WPS"))

    def _scan(self) -> None:
        run_output(self.app, "WPS scan",
                   lambda job: attacklab.wps_scan(job, timeout=25,
                                                  data_root=self.app.paths.data),
                   "Wi-Fi / Ops / WPS", timeout=45)


# ---------------------------------------------------------------------------
# EAP
# ---------------------------------------------------------------------------


class EapScreen(ListScreen):
    title = "EAP capture"
    breadcrumb = "Wi-Fi / Ops / EAP"
    subtitle = "hostapd-mana WPA-Enterprise credential capture."

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        ok = self.app.radio_sim or eap.available()
        iface = radio.ap_iface() if not self.app.radio_sim else "wlan0"
        items = [
            MenuItem("Start EAP capture", iface or "no AP interface",
                     status="available" if ok and iface else "unavailable",
                     enabled=ok and bool(iface),
                     reason="hostapd-mana or AP interface missing", icon="shield",
                     meta={"active": True}),
            MenuItem("Loot", str(eap.loot_root(self.app.paths)),
                     status="available", icon="logs"),
            MenuItem("Capability", "hostapd-mana " + _onoff(eap.available()),
                     status="available", icon="shield"),
        ]
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Start EAP capture":
            self.app.prompt("EAP capture", "SSID", "Corporate Wi-Fi",
                            self._ssid, max_len=32)
        elif item.label == "Loot":
            root = eap.loot_root(self.app.paths)
            self.app.push(TextScreen(self.app, "EAP loot", [
                "# EAP loot", str(root), "",
            ] + (_loot_rows(root) or ["empty"]), "Wi-Fi / Ops / EAP"))
        elif item.label == "Capability":
            self.app.push(TextScreen(self.app, "EAP capability", [
                "# WPA-Enterprise",
                f"hostapd-mana {_onoff(eap.available())}",
                "", "This feature needs hostapd-mana and an",
                "AP-capable adapter. The AP is open and",
                "captures EAP identities/credentials in",
                "the local loot directory.",
            ], "Wi-Fi / Ops / EAP"))

    def _ssid(self, ssid: str) -> None:
        self.app.prompt("EAP capture", "Channel 1-14", "6",
                        lambda value: self._channel(ssid, value))

    def _channel(self, ssid: str, text: str) -> None:
        try:
            channel = max(1, min(14, int(text)))
        except ValueError:
            self.app.toast("channel must be 1-14")
            return
        self.app.prompt("EAP capture", "Duration seconds 15-1800", "120",
                        lambda value: self._duration(ssid, channel, value))

    def _duration(self, ssid: str, channel: int, text: str) -> None:
        try:
            duration = max(15, min(1800, int(text)))
        except ValueError:
            self.app.toast("duration must be a number")
            return
        iface = radio.ap_iface() if not self.app.radio_sim else "wlan0"
        if not iface:
            self.app.toast("no AP-capable interface")
            return
        self.app.require_active(
            "", f"Start an EAP capture AP {ssid!r} on ch{channel} for "
                f"{duration}s. It may capture enterprise credentials. Use only "
                "with written authorization.",
            lambda: run_output(
                self.app, "EAP capture",
                lambda job: eap.run(self.app.paths, iface, ssid, channel,
                                    duration, job),
                "Wi-Fi / Ops / EAP", timeout=duration + 120),
            confirm_key="EAP", confirm_label="Start")


# ---------------------------------------------------------------------------
# Attack chain
# ---------------------------------------------------------------------------


class AttackChainScreen(ListScreen):
    title = "Attack chain"
    breadcrumb = "Wi-Fi / Ops / Chain"
    subtitle = "Target -> deauth/capture -> Evil Portal."

    def __init__(self, app):
        super().__init__(app)
        self.target = None

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _targets(self):
        return (attacklab.sim_targets() if self.app.radio_sim else
                attacklab.targets(getattr(self.app, "recon_scanner", None)))

    def _build(self) -> None:
        target = self.target
        label = (f"{target.ssid or '<hidden>'} {target.bssid} ch{target.channel}"
                 if target else "select a target")
        items = [
            MenuItem("Target", label, status="available", icon="wifi"),
            MenuItem("Deauth burst", "force a reconnect",
                     status="available" if target else "unavailable",
                     enabled=target is not None, reason="select a target",
                     icon="ir", meta={"active": True}),
            MenuItem("Capture handshake", "active deauth + capture",
                     status="available" if target else "unavailable",
                     enabled=target is not None, reason="select a target",
                     icon="wifi", meta={"active": True}),
            MenuItem("Capture PMKID", "hcxdumptool",
                     status="available" if target else "unavailable",
                     enabled=target is not None, reason="select a target",
                     icon="wifi", meta={"active": True}),
            MenuItem("Open Evil Portal", "seed target SSID/channel",
                     status="available" if target else "unavailable",
                     enabled=target is not None, reason="select a target",
                     icon="net", meta={"active": True}),
            MenuItem("Refresh targets", "Recon + cache", status="available",
                     icon="settings"),
        ]
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Target":
            self.app.push(ChainTargetsScreen(self.app, self._targets(),
                                             self._set_target))
        elif item.label == "Refresh targets":
            self._build()
            self.app.toast("targets refreshed")
        elif self.target is None:
            return
        elif item.label == "Deauth burst":
            self.app.prompt("Chain", "Frame count 1-128", "8",
                            self._deauth)
        elif item.label == "Capture handshake":
            self.app.require_active(
                self.target.bssid,
                f"Active handshake capture for {self.target.bssid}. It sends "
                "scoped deauth frames to force a reconnect.",
                self._handshake, confirm_key="SCALPEL", confirm_label="Capture")
        elif item.label == "Capture PMKID":
            self.app.require_active(
                self.target.bssid,
                f"Capture PMKID for {self.target.bssid}.",
                self._pmkid, confirm_key="PMKID", confirm_label="Capture")
        elif item.label == "Open Evil Portal":
            from .evilportal import EvilPortalScreen
            self.app.push(EvilPortalScreen(self.app, seed={
                "ap_name": self.target.ssid or "Free Wifi",
                "channel": self.target.channel,
                "target_ssid": self.target.ssid,
                "target_bssid": self.target.bssid,
                "deauth": True,
            }))

    def _set_target(self, target) -> None:
        self.target = target
        self._build()
        self.app.invalidate()

    def _deauth(self, text: str) -> None:
        try:
            count = max(1, min(attacklab.MAX_DEAUTH, int(text)))
        except ValueError:
            self.app.toast("count must be a number")
            return
        target = self.target
        self.app.require_active(
            target.bssid, f"Send {count} deauth frames to clients of "
                          f"{target.bssid}.",
            lambda: run_output(
                self.app, "Chain deauth",
                lambda job: attacklab.deauth(target, "", count, job,
                                             self.app.paths.data),
                "Wi-Fi / Ops / Chain", timeout=90),
            confirm_key="DEAUTH", confirm_label="Send")

    def _handshake(self) -> None:
        target = self.target
        run_output(self.app, "Chain handshake",
                   lambda job: attacklab.handshake(self.app.paths, target,
                                                   "active", job),
                   "Wi-Fi / Ops / Chain", timeout=420)

    def _pmkid(self) -> None:
        target = self.target
        run_output(self.app, "Chain PMKID",
                   lambda job: attacklab.pmkid(self.app.paths, target, 120, job),
                   "Wi-Fi / Ops / Chain", timeout=240)


class ChainTargetsScreen(ListScreen):
    title = "Chain target"
    breadcrumb = "Wi-Fi / Ops / Chain / Target"
    empty_text = "No targets in Recon or cache."

    def __init__(self, app, rows, on_pick):
        super().__init__(app)
        self.on_pick = on_pick
        items = []
        for row in rows:
            detail = f"{row.bssid}  ch{row.channel}  {row.security}  {row.signal}%"
            items.append(MenuItem(row.display, detail, status="available",
                                  icon="wifi", data=row))
        self.set_items(items, keep=False)

    def on_activate(self, item: MenuItem) -> None:
        self.on_pick(item.data)
        self.app.back()


# ---------------------------------------------------------------------------
# Web dashboard / Kismet
# ---------------------------------------------------------------------------


class WifiOpsWebScreen(ListScreen):
    title = "Wi-Fi Ops dashboard"
    breadcrumb = "Wi-Fi / Ops / Dashboard"
    subtitle = "Token-gated LAN page for Recon state and loot."

    def __init__(self, app):
        super().__init__(app)
        items = [
            MenuItem("Start dashboard", "port 8090 · token in output",
                     status="available", icon="net", meta={"active": True}),
            MenuItem("Loot folder", str(wifiops.loot_root(app.paths)),
                     status="available", icon="logs"),
            MenuItem("Help", "URL/token details", status="available", icon="help"),
        ]
        self.set_items(items, keep=False)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Start dashboard":
            self.app.require_active(
                "", "Start a token-gated Wi-Fi Ops dashboard on all LAN "
                    "interfaces at port 8090. It exposes Recon counts and "
                    "loot downloads to anyone with the token.",
                self._start, confirm_key="OPS", confirm_label="Start")
        elif item.label == "Loot folder":
            root = wifiops.loot_root(self.app.paths)
            rows = wifiops.loot_files(self.app.paths)
            self.app.push(TextScreen(self.app, "Wi-Fi Ops loot", [
                "# loot", str(root), "",
            ] + ([f"{row['path']}  {_size(row['size'])}" for row in rows[-60:]]
                 or ["empty"]), "Wi-Fi / Ops / Dashboard"))
        elif item.label == "Help":
            self.app.push(TextScreen(self.app, "Wi-Fi Ops help", [
                "# dashboard",
                "Start it from the previous screen.",
                "The job output prints a URL with a random",
                "token, for example:",
                "",
                "http://192.168.1.50:8090/?token=...",
                "",
                "Open it from a phone or laptop on the same",
                "authorized network. The token is required",
                "for the API and loot downloads.",
                "Stop the job with esc to shut it down.",
            ], "Wi-Fi / Ops / Dashboard"))

    def _start(self) -> None:
        provider = lambda: _snapshot(self.app)  # noqa: E731
        run_output(self.app, "Wi-Fi Ops dashboard",
                   lambda job: wifiops.run(self.app.paths, 8090, provider, job),
                   "Wi-Fi / Ops / Dashboard", timeout=None)


class KismetScreen(ListScreen):
    title = "Kismet capture"
    breadcrumb = "Wi-Fi / Ops / Kismet"
    subtitle = "Optional Kismet engine on a monitor adapter."

    def __init__(self, app):
        super().__init__(app)
        ok = app.radio_sim or kismet.available()
        items = [
            MenuItem("Start Kismet", "monitor adapter",
                     status="available" if ok else "unavailable",
                     enabled=ok, reason="kismet is not installed", icon="net",
                     meta={"active": True}),
            MenuItem("Loot / status", str(kismet.loot_root(app.paths)),
                     status="available", icon="logs"),
        ]
        self.set_items(items, keep=False)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Start Kismet":
            self.app.prompt("Kismet", "Duration seconds (0 = until stopped)",
                            "300", self._duration)
        elif item.label == "Loot / status":
            self.app.push(TextScreen(self.app, "Kismet", kismet.lines(self.app.paths),
                                     "Wi-Fi / Ops / Kismet"))

    def _duration(self, text: str) -> None:
        try:
            duration = max(0, min(86400, int(text)))
        except ValueError:
            self.app.toast("duration must be a number")
            return
        self.app.require_active(
            "", "Start Kismet on a monitor interface. It will write its own "
                "logs and PCAP under the loot directory; stop with esc.",
            lambda: run_output(
                self.app, "Kismet capture",
                lambda job: kismet.run(self.app.paths, "", duration, job),
                "Wi-Fi / Ops / Kismet",
                timeout=(duration + 120) if duration else None),
            confirm_key="KISMET", confirm_label="Start")


# ---------------------------------------------------------------------------
# Rogue AP options (Evil Portal)
# ---------------------------------------------------------------------------


class RogueAPOptionsScreen(ListScreen):
    title = "Rogue AP options"
    breadcrumb = "Wi-Fi / Ops / Rogue AP"
    subtitle = "NAT sharing and hostapd filters for Evil Portal."

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        options = evilportal.load_options(self.app.paths)
        items = [
            MenuItem("NAT sharing", _onoff(options.nat), status="available",
                     icon="net"),
            MenuItem("Upstream interface", options.upstream or "auto",
                     status="available", icon="wifi"),
            MenuItem("Allow MACs", f"{len(options.allow_macs)} entries",
                     status="available", icon="shield"),
            MenuItem("Deny MACs", f"{len(options.deny_macs)} entries",
                     status="available", icon="shield"),
            MenuItem("Max clients", str(options.max_clients or "unlimited"),
                     status="available", icon="usb"),
            MenuItem("Client isolation", _onoff(options.isolate),
                     status="available", icon="settings"),
            MenuItem("Open Evil Portal", "uses these options", status="available",
                     icon="net"),
        ]
        self.set_items(items, keep=True)

    def _save(self, options) -> None:
        evilportal.save_options(self.app.paths, options)
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        options = evilportal.load_options(self.app.paths)
        if item.label == "NAT sharing":
            options.nat = not options.nat
            self._save(options)
        elif item.label == "Upstream interface":
            choices = [""] + wifi.interfaces()
            try:
                index = choices.index(options.upstream)
            except ValueError:
                index = 0
            options.upstream = choices[(index + 1) % len(choices)]
            self._save(options)
        elif item.label == "Allow MACs":
            self.app.prompt("Rogue AP", "Comma-separated allow MACs",
                            ", ".join(options.allow_macs), self._set_allow,
                            max_len=500)
        elif item.label == "Deny MACs":
            self.app.prompt("Rogue AP", "Comma-separated deny MACs",
                            ", ".join(options.deny_macs), self._set_deny,
                            max_len=500)
        elif item.label == "Max clients":
            self.app.prompt("Rogue AP", "Max clients 0-128",
                            str(options.max_clients), self._set_max)
        elif item.label == "Client isolation":
            options.isolate = not options.isolate
            self._save(options)
        elif item.label == "Open Evil Portal":
            from .evilportal import EvilPortalScreen
            self.app.push(EvilPortalScreen(self.app))

    def _set_allow(self, text: str) -> None:
        options = evilportal.load_options(self.app.paths)
        options.allow_macs = [v.strip() for v in text.split(",") if v.strip()]
        self._save(options)

    def _set_deny(self, text: str) -> None:
        options = evilportal.load_options(self.app.paths)
        options.deny_macs = [v.strip() for v in text.split(",") if v.strip()]
        self._save(options)

    def _set_max(self, text: str) -> None:
        options = evilportal.load_options(self.app.paths)
        try:
            options.max_clients = max(0, min(128, int(text)))
        except ValueError:
            self.app.toast("must be a number")
            return
        self._save(options)


_WPS_HELP = [
    "# What is WPS?",
    "",
    "Wi-Fi Protected Setup is an easy-pairing",
    "feature on many routers. Instead of typing",
    "the Wi-Fi password, a device can join with",
    "an 8-digit WPS PIN or a physical button.",
    "",
    "# What a WPS attack does",
    "",
    "reaver/bully try WPS PINs against an AP.",
    "PixieDust is an offline attack against weak",
    "WPS random-number generation; it can recover",
    "the WPS PIN or WPA/WPA2 passphrase quickly",
    "on some chipsets. PIN mode can take hours and",
    "may lock or rate-limit the AP.",
    "",
    "# Why it asks for a time limit",
    "",
    "The prompt after 'WPS attack' is the attack",
    "time limit in seconds, not a WPS PIN. Cinder",
    "does not ask you for the router's PIN; it",
    "discovers or cracks it on the target.",
    "",
    "# Requirements",
    "",
    "A monitor-capable adapter, wash for scanning,",
    "and reaver or bully. Only use this on an AP",
    "you own or are explicitly authorized to test.",
]


def _safety_lines() -> list[str]:
    return [
        "# Wi-Fi Ops / authorized testing only",
        "",
        "PineAP responder: advertises a pool of SSIDs.",
        "Cracking queue: local aircrack-ng/hashcat runs.",
        "WPS tools: wash plus PixieDust/PIN attempts.",
        "EAP capture: hostapd-mana enterprise capture.",
        "Attack chain: deauth/capture then Evil Portal.",
        "Web dashboard: token-gated LAN page.",
        "Kismet: separate monitor-mode capture engine.",
        "Rogue AP options: NAT sharing + MAC filters.",
        "",
        "Every active radio action is confirmed and",
        "scope-checked where a target is involved.",
        "Loot stays under /var/lib/cinder/loot.",
        "",
        "Use only on networks and clients you own or",
        "have written permission to test.",
    ]
