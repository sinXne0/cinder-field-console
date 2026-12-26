"""Wi-Fi recon and diagnostics, passive by default."""

from __future__ import annotations

from .. import theme
from ..hardware import evilportal, wifiscan, wifi
from ..ui.canvas import Canvas
from ..ui.widgets import MenuItem
from .base import ListScreen, Screen, TextScreen
from .run import run_output


class WifiScreen(ListScreen):
    title = "Wi-Fi Recon"
    breadcrumb = "Wi-Fi"
    subtitle = "Live scan, payloads, SCALPEL, Attack Lab, Evil Portal and Wi-Fi Ops."

    def on_enter(self) -> None:
        self._build()

    def _build(self) -> None:
        cap = self.app.caps["wifi"]
        portal_status, portal_detail = evilportal.readiness(sim=self.app.radio_sim)
        portal_summary = "captive portal + creds"
        if portal_status == "degraded":
            portal_summary = portal_detail
        link = wifi.current_connection() if not self.app.radio_sim else ""
        saved_count = 0
        if not self.app.radio_sim:
            try:
                saved_count = len(wifi.saved_networks())
            except Exception:
                saved_count = 0
        if link:
            self.subtitle = f"Connected to {link}. Live scan, payloads, SCALPEL and Wi-Fi Ops."
        else:
            self.subtitle = "No Wi-Fi link. Connect to a network or use the live scan."
        items = [
            MenuItem("Connect to network", link or "join Wi-Fi and enter password",
                     status="available", icon="wifi"),
            MenuItem("Live scan", "scan until you stop", status="available", icon="wifi",
                     meta={"active": True}),
            MenuItem("Saved networks",
                     f"{saved_count} saved · reconnect" if saved_count
                     else "none saved yet",
                     status="available", icon="logs"),
            MenuItem("Cached scan list", "text view", status="available", icon="logs"),
            MenuItem("AP posture audit", "WPA3 / PMF / WPS / Wi-Fi 7",
                     status="available", icon="shield"),
            MenuItem("Rogue AP / WIDS", "evil twin + deauth flood",
                     status="available", icon="shield", meta={"active": True}),
            MenuItem("Quick rescan", "one-shot", status="available", icon="ir",
                     meta={"active": True}),
            MenuItem("Wi-Fi Attack Lab", "deauth / PMKID / rogue AP",
                     status="available" if _attack_ready(self.app) else "degraded",
                     enabled=_attack_ready(self.app),
                     reason=_attack_reason(self.app), icon="ir",
                     meta={"active": True}),
            MenuItem("Evil Portal", portal_summary,
                     status=portal_status, enabled=portal_status != "unavailable",
                     reason=portal_detail, icon="net", meta={"active": True}),
            MenuItem("Wi-Fi Ops", "PineAP / crack / capture", status="available",
                     icon="ir", meta={"active": True}),
            MenuItem("Link diagnostics", "iw + NM", status="available", icon="net"),
            MenuItem("Interface details", "phy / link", status="available", icon="net"),
            MenuItem("Monitor capability", "report only", status="unverified", icon="shield"),
            MenuItem("Radio adapters", "picker + leases", status="available",
                     icon="wifi"),
            MenuItem("Adapter capability", cap.status, status=cap.status, icon="settings"),
        ]
        if not cap.ok:
            for item in items[:6]:
                item.enabled = False
                item.reason = cap.detail or "Wi-Fi tools unavailable"
        self.set_items(items, keep=False)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Connect to network":
            self.app.push(WifiConnectScreen(self.app))
        elif item.label == "Live scan":
            self.app.require_active("", "Start a live Wi-Fi scan (transmits probe requests "
                                    "until you stop it).", self._continuous)
        elif item.label == "Saved networks":
            self.app.push(KnownNetworksScreen(self.app))
        elif item.label == "Cached scan list":
            run_output(self.app, "Cached scan", lambda job: self._text_job(job, self._cached_text()),
                       "Wi-Fi")
        elif item.label == "AP posture audit":
            from .posture import PostureScreen
            self.app.push(PostureScreen(self.app))
        elif item.label == "Rogue AP / WIDS":
            from .wids import WidsScreen
            self.app.push(WidsScreen(self.app))
        elif item.label == "Quick rescan":
            self.app.require_active("", "Request a one-shot Wi-Fi rescan (transmits probe "
                                    "requests).", self._rescan)
        elif item.label == "Link diagnostics":
            run_output(self.app, "Link diagnostics",
                       lambda job: self._lines_job(job, wifi.diagnostics()), "Wi-Fi")
        elif item.label == "Interface details":
            self.app.push(TextScreen(self.app, "Interfaces",
                                     _interfaces_lines(), "Wi-Fi / Interfaces"))
        elif item.label == "Monitor capability":
            ok, why = wifi.monitor_capable()
            self.app.push(TextScreen(self.app, "Monitor mode", [
                "# capability",
                f"monitor advertised: {ok}",
                why,
                "",
                "CINDER does not enable monitor mode or inject frames.",
                "This screen only reports what the driver says.",
            ], "Wi-Fi / Monitor"))
        elif item.label == "Wi-Fi Attack Lab":
            from .attacklab import AttackLabScreen
            self.app.push(AttackLabScreen(self.app))
        elif item.label == "Evil Portal":
            from .evilportal import EvilPortalScreen
            self.app.push(EvilPortalScreen(self.app))
        elif item.label == "Wi-Fi Ops":
            from .wifiops import WifiOpsScreen
            self.app.push(WifiOpsScreen(self.app))
        elif item.label == "Radio adapters":
            from .radio import RadioScreen
            self.app.push(RadioScreen(self.app))
        elif item.label == "Adapter capability":
            self.app.push(TextScreen(self.app, "Adapter",
                                     [self.app.caps["wifi"].as_text(), ""] + _interfaces_lines(),
                                     "Wi-Fi / Adapter"))

    def _rescan(self) -> None:
        def work(job):
            ok, message = wifi.rescan()
            job.log(("+ " if ok else "!") + message)
            job.progress(1.0, "done")
            return ok

        self.start("Live rescan", work,
                   on_done=lambda ok: (self.app.toast("scan complete" if ok else "scan failed"),
                                       self._build()), timeout=20)

    def _continuous(self) -> None:
        self.app.push(WifiLiveScanScreen(self.app))

    @staticmethod
    def _text_job(job, lines):
        for line in lines:
            job.log(line)
        job.progress(1.0, "done")
        return 0

    @classmethod
    def _lines_job(cls, job, lines):
        return cls._text_job(job, lines)

    @staticmethod
    def _cached_text() -> list[str]:
        rows = wifi.cached_networks()
        if not rows:
            return ["No cached results.", "Use Live scan or Quick rescan to populate the cache."]
        out = ["# cached scan (no probes sent)"]
        for row in rows:
            out.append(f"{row.signal:>3}%  ch{row.channel:<3} {row.security:<6} "
                       f"{row.ssid or '<hidden>'}  {row.bssid}")
        return out


class NetworkListScreen(ListScreen):
    title = "Cached Networks"
    breadcrumb = "Wi-Fi / Cached"
    empty_text = "No cached scan results."

    def refresh(self) -> None:
        rows = wifi.sim_networks() if self.app.radio_sim else wifi.cached_networks()
        items = []
        for row in rows:
            detail = row.detail
            if self.app.radio_sim:
                detail += "  SIM"
            items.append(MenuItem(row.display, detail, status="available", data=row))
        self.set_items(items, keep=True)

    def on_enter(self) -> None:
        self.refresh()

    def on_activate(self, item: MenuItem) -> None:
        from .wifi_target import WifiTargetScreen, target_from_network
        self.app.push(WifiTargetScreen(self.app, target_from_network(item.data)))

    def hints(self):
        return [("up/down", "Move"), ("enter", "Payloads"), ("r", "Refresh"), ("esc", "Back")]


class WifiConnectScreen(ListScreen):
    """Join a Wi-Fi network from the device using NetworkManager."""

    title = "Connect to Wi-Fi"
    breadcrumb = "Wi-Fi / Connect"
    empty_text = "No networks in the cache. Press r to rescan."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        sim = self.app.radio_sim
        link = "" if sim else wifi.current_connection()
        saved = [] if sim else wifi.saved_networks()
        rows = wifi.sim_networks() if sim else wifi.cached_networks()
        if link:
            self.subtitle = f"Connected to {link}."
        elif saved:
            self.subtitle = "Pick a saved network to reconnect, or scan for a new one."
        else:
            self.subtitle = "Pick a network or enter an SSID. Saved by NetworkManager."
        items = [
            MenuItem("Scan for networks", "active probe, refreshes this list",
                     status="unavailable" if sim else "available",
                     enabled=not sim, reason="virtual device",
                     icon="ir", meta={"active": True}, data={"scan": True}),
            MenuItem("Enter network name", "hidden SSID or not in the list",
                     status="available", icon="code", data={"manual": True}),
        ]
        visible: dict[str, wifi.WifiNetwork] = {}
        for row in rows:
            name = row.ssid.strip()
            if name and name not in visible:
                visible[name] = row
        seen: set[str] = set()
        for net in saved:
            name = net.ssid.strip()
            if not name or name in seen:
                continue
            seen.add(name)
            row = visible.get(name)
            detail = net.detail
            if row is not None and not net.active:
                detail += f" · {row.signal}% ch{row.channel}"
            items.append(MenuItem(
                name, detail, status="connected" if net.active else "available",
                icon="wifi", data={"kind": "saved", "net": net}))
        for row in rows:
            name = row.ssid.strip()
            if not name or name in seen:
                continue
            seen.add(name)
            security = row.security or "open"
            detail = f"{row.signal}% · ch{row.channel} · {security}"
            items.append(MenuItem(name, detail,
                                  status="connected" if row.in_use == "*" else "available",
                                  icon="wifi", data=row))
        if sim:
            self.subtitle = "Virtual device: network changes are disabled."
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        data = item.data
        if isinstance(data, dict) and data.get("scan"):
            self.app.require_active(
                "", "Send probe requests to refresh the Wi-Fi network list.",
                self._scan)
            return
        if isinstance(data, dict) and data.get("manual"):
            self.app.prompt("Connect to Wi-Fi", "Network name (SSID)", "",
                            self._manual_ssid, max_len=32)
            return
        if isinstance(data, dict) and data.get("kind") == "saved":
            self._start_saved(data.get("net"))
            return
        if data is None:
            return
        ssid = str(getattr(data, "ssid", "") or "").strip()
        saved = None if self.app.radio_sim else wifi.find_saved(ssid)
        if saved is not None:
            self._start_saved(saved)
            return
        self._start_join(data.ssid, _open_network(data.security))

    def _scan(self) -> None:
        def work(job):
            ok, message = wifi.rescan()
            job.log(("+ " if ok else "!") + message)
            job.progress(1.0, "done")
            return ok, message

        self.start("Wi-Fi scan", work, on_done=self._scanned, timeout=25)

    def _scanned(self, result) -> None:
        ok, message = result if isinstance(result, tuple) else (bool(result), "")
        self.app.toast("networks refreshed" if ok else "scan failed: " + message[:40])
        self.refresh()
        self.app.invalidate()

    def _manual_ssid(self, text: str) -> None:
        if self.app.radio_sim:
            self.app.toast("virtual device: network changes disabled")
            return
        ssid = text.strip()
        if not ssid:
            self.app.toast("SSID cannot be empty")
            return
        if not self.app.radio_sim:
            saved = wifi.find_saved(ssid)
            if saved is not None:
                self._start_saved(saved)
                return
        self.app.prompt("Connect to Wi-Fi", "Password (blank if open)", "",
                        lambda password: self._join(ssid, password),
                        secret=True, max_len=63)

    def _start_saved(self, net) -> None:
        if net is None:
            return
        if self.app.radio_sim:
            self.app.toast("virtual device: network changes disabled")
            return
        if bool(getattr(net, "active", False)):
            self.app.toast(f"already connected to {net.ssid}")
            return
        def work(job):
            ok, message = wifi.connect_saved(net.uuid or net.name)
            job.log(("+ " if ok else "!") + message)
            job.progress(1.0, "done")
            return ok, message

        self.start(f"Wi-Fi {net.ssid}", work, on_done=self._joined, timeout=75)

    def _start_join(self, ssid: str, open_network: bool) -> None:
        name = str(ssid or "").strip()
        if not name:
            self.app.toast("SSID cannot be empty")
            return
        if self.app.radio_sim:
            self.app.toast("virtual device: network changes disabled")
            return
        if open_network:
            self._join(name, "")
            return
        self.app.prompt("Connect to Wi-Fi", f"Password for {name}", "",
                        lambda password: self._join(name, password) if password
                        else self.app.toast("password required for this network"),
                        secret=True, max_len=63)

    def _join(self, ssid: str, password: str) -> None:
        if self.app.radio_sim:
            self.app.toast("virtual device: network changes disabled")
            return
        def work(job):
            ok, message = wifi.connect_network(ssid, password)
            job.log(("+ " if ok else "!") + message)
            job.progress(1.0, "done")
            return ok, message

        self.start("Wi-Fi connect", work, on_done=self._joined, timeout=75)

    def _joined(self, result) -> None:
        ok, message = result if isinstance(result, tuple) else (bool(result), "")
        if ok:
            try:
                (self.app.paths.data / ".provisioned").touch()
            except OSError:
                pass
            self.app.toast(message or "connected")
            self.app.back()
            return
        self.app.toast("failed: " + (message or "connection failed")[:48])
        self.refresh()
        self.app.invalidate()

    def hints(self):
        return [("up/down", "Move"), ("enter", "Connect"), ("r", "Refresh"),
                ("esc", "Back")]


class KnownNetworksScreen(ListScreen):
    """Previously used Wi-Fi networks; reconnect with saved credentials."""

    title = "Saved Wi-Fi networks"
    breadcrumb = "Wi-Fi / Saved"
    empty_text = "No saved Wi-Fi networks. Connect once and Cinder remembers it."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        if self.app.radio_sim:
            rows = wifi.sim_networks()
            self.set_items([
                MenuItem(row.ssid, f"SIM saved · {row.detail}",
                         status="available", icon="wifi", data=row)
                for row in rows
            ], keep=True)
            return
        items = []
        for net in wifi.saved_networks():
            items.append(MenuItem(
                net.ssid, net.detail,
                status="connected" if net.active else "available",
                icon="wifi", data=net))
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        net = item.data
        if net is None:
            return
        if self.app.radio_sim:
            self.app.toast("virtual device: network changes disabled")
            return
        if bool(getattr(net, "active", False)):
            self.app.toast(f"already connected to {net.ssid}")
            return
        def work(job):
            ok, message = wifi.connect_saved(net.uuid or net.name)
            job.log(("+ " if ok else "!") + message)
            job.progress(1.0, "done")
            return ok, message

        def done(result):
            ok, message = result if isinstance(result, tuple) else (bool(result), "")
            self.app.toast(message[:64] if message else ("connected" if ok else "failed"))
            self.refresh()
            self.app.invalidate()

        self.start(f"Reconnect {net.ssid}", work, on_done=done, timeout=75)

    def hints(self):
        return [("up/down", "Move"), ("enter", "Reconnect"), ("r", "Refresh"),
                ("esc", "Back")]


def _open_network(security: str) -> bool:
    value = (security or "").strip().lower()
    return value in ("", "open", "--", "none")


def _attack_ready(app) -> bool:
    cap = app.caps.get("attacklab")
    return bool(cap and cap.ok)


def _attack_reason(app) -> str:
    cap = app.caps.get("attacklab")
    return cap.detail if cap and not cap.ok else ""


def _interfaces_lines() -> list[str]:
    rows = wifi.interfaces()
    if not rows:
        return ["iw reported no wireless interfaces"]
    out = []
    for iface in rows:
        out.append(f"# {iface}")
        from ..hardware.capability import run
        rc, text, _ = run(["iw", "dev", iface, "info"], timeout=3)
        out += text.splitlines() if rc == 0 else ["!iw info failed"]
        rc, text, _ = run(["ip", "addr", "show", iface], timeout=3)
        out += ["", "# address"] + (text.splitlines() if rc == 0 else ["!ip addr failed"])
    return out


class WifiLiveScanScreen(Screen):
    """Continuous live scan.  Loops until the operator presses esc."""

    title = "Live Scan"
    breadcrumb = "Wi-Fi / Live"
    subtitle = "Runs until you stop it. Active: sends probe requests."

    HEADER_H = 28
    ROW_H = 17

    def __init__(self, app):
        super().__init__(app)
        self.index = 0
        self.top = 0
        self._entries: list[wifi.ScanEntry] = []
        self._revision = -1
        self.scanner: wifiscan.SharedWifiScanner | None = None
        if not app.radio_sim:
            self.scanner = wifiscan.shared()
        else:
            self._entries = wifi.sim_scan_entries()

    def on_enter(self) -> None:
        if self.scanner is not None:
            self.scanner.acquire("wifi-live")

    def on_exit(self) -> None:
        if self.scanner is not None:
            self.scanner.release("wifi-live")

    def hints(self):
        return [("up/down", "Scroll"), ("enter", "Payloads"), ("r", "Restart"), ("esc", "Stop")]

    # ----------------------------------------------------------------
    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.app.back()
            return True
        if event.key == "enter":
            if self._entries and self.index < len(self._entries):
                self._open_target(self._entries[self.index])
            return True
        if event.key == "r":
            if self.scanner is not None:
                self.scanner.restart()
            self.app.toast("scan restarted")
            return True
        if event.key == "up":
            self.index = max(0, self.index - 1)
            if self.index < self.top:
                self.top = self.index
            self.app.invalidate()
            return True
        if event.key == "down":
            if self._entries:
                self.index = min(len(self._entries) - 1, self.index + 1)
                v = self._visible()
                if self.index >= self.top + v:
                    self.top = self.index - v + 1
            self.app.invalidate()
            return True
        return False

    def on_tick(self, now: float) -> bool:
        if self.scanner is None:
            return False
        revision, _, entries = self.scanner.snapshot()
        if revision != self._revision:
            self._revision = revision
            self._entries = entries
            self._clamp()
            return True
        return False

    def _clamp(self) -> None:
        self.index = min(self.index, max(0, len(self._entries) - 1))
        v = self._visible()
        if self.top > max(0, len(self._entries) - v):
            self.top = max(0, len(self._entries) - v)
        if self.index < self.top:
            self.top = self.index

    def _visible(self) -> int:
        _x0, y0, _x1, y1 = self.body_rect()
        return max(1, (y1 - y0 - self.HEADER_H) // self.ROW_H)

    def _open_target(self, entry: wifi.ScanEntry) -> None:
        from .wifi_target import WifiTargetScreen, target_from_scan
        self.app.push(WifiTargetScreen(self.app, target_from_scan(entry)))

    # ----------------------------------------------------------------
    def draw_body(self, c: Canvas) -> None:
        x0, y0, x1, y1 = self.body_rect()
        # status header
        if self.scanner is not None:
            live = len(self._entries)
            total = self.scanner.total_seen
            state = (f"SCANNING  cycle {self.scanner.cycles}   "
                     f"{live} live / {total} seen   {_fmt(self.scanner.elapsed())}")
            mode = f"active probe (iw scan)  iface {self.scanner.iface}"
            if self.scanner.last_error:
                mode = "!" + self.scanner.last_error
        else:
            state = "SIMULATOR   4 sample networks   passive"
            mode = "no frames transmitted"
        c.text((x0, y0), c.fit(state, x1 - x0, theme.SMALL_FONT), theme.SMALL_FONT,
               theme.ACCENT, bold=True)
        c.text((x0, y0 + 12), c.fit(mode, x1 - x0, theme.SMALL_FONT), theme.SMALL_FONT,
               theme.TEXT_FAINT)
        c.rect((x0, y0 + 24, x1, y0 + 24), fill=theme.ACCENT_DIM)
        top = y0 + self.HEADER_H
        v = self._visible()
        if not self._entries:
            c.text(((x0 + x1) // 2, top + 12), "No networks yet\u2026", theme.BODY_FONT,
                   theme.TEXT_FAINT, anchor="ma")
            return
        row_h = self.ROW_H
        for i in range(v):
            idx = self.top + i
            if idx >= len(self._entries):
                break
            e = self._entries[idx]
            ry = top + i * row_h
            sel = idx == self.index
            if sel:
                c.rect((x0, ry, x1, ry + row_h - 1), fill=theme.PANEL_HI)
                c.rect((x0, ry, x0 + 2, ry + row_h - 1), fill=theme.ACCENT)
            mid = ry + row_h // 2
            bar = wifi.signal_bar(e.signal)
            bar_col = theme.ACID if e.signal >= 50 else theme.AMBER
            c.text((x0 + 4, mid), bar, theme.SMALL_FONT, bar_col, mono=True, anchor="lm")
            bx = x0 + 4 + c.text_width(bar, theme.SMALL_FONT, mono=True) + 4
            label = e.ssid or "<hidden>"
            if e.clients:
                label += f"  {e.clients}c"
            right = f"ch{e.channel} {e.security} {e.signal}%"
            rw = c.text_width(right, theme.SMALL_FONT)
            lw = (x1 - 6) - bx - rw - 8
            label = c.fit(label, max(20, lw), theme.BODY_FONT, bold=sel)
            c.text((bx, mid), label, theme.BODY_FONT,
                   theme.TEXT if sel else theme.TEXT_DIM, bold=sel, anchor="lm")
            c.text((x1 - 6, mid), right, theme.SMALL_FONT, theme.TEXT_FAINT, anchor="rm")
            if i < v - 1:
                c.line((x0 + 4, ry + row_h - 1, x1 - 1, ry + row_h - 1), fill=theme.LINE_SOFT)
        if self.top > 0:
            c.text((x1 - 2, top), "\u25b2", theme.SMALL_FONT, theme.TEXT_FAINT, anchor="ra")
        if self.top + v < len(self._entries):
            c.text((x1 - 2, y1 - 2), "\u25bc", theme.SMALL_FONT, theme.TEXT_FAINT, anchor="rb")
        self.right_hint = f"{min(self.top + v, len(self._entries))}/{len(self._entries)}"


def _fmt(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"
