"""Pwnagotchi screen: drives the vendored upstream runtime."""

from __future__ import annotations

from .. import theme
from ..hardware import pwnagotchi
from ..ui.canvas import Canvas
from ..ui.widgets import MenuItem, draw_bottom_bar, draw_top_bar
from .base import ListScreen, Screen, TextScreen


class PwnagotchiScreen(Screen):
    title = "Pwnagotchi"
    breadcrumb = "Recon / Pwnagotchi"

    def __init__(self, app):
        super().__init__(app)
        service = getattr(app, "pwnagotchi", None)
        if service is None or bool(getattr(service, "sim", False)) != bool(app.radio_sim):
            service = pwnagotchi.PwnagotchiService(
                app.paths, app.settings, sim=app.radio_sim)
            app.pwnagotchi = service
        self.service = service
        self._last_draw = 0.0

    def on_enter(self) -> None:
        self.service.reload_settings(self.app.settings)

    def hints(self):
        label = "DISARM" if self.service.running else "ARM"
        return [("a", label), ("s", "Setup"), ("l", "Loot"), ("esc", "Back")]

    def on_tick(self, now: float) -> bool:
        interval = 0.5 if self.service.running else 1.0
        if now - self._last_draw < interval:
            return False
        self._last_draw = now
        return True

    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.app.back()
            return True
        if event.key == "a":
            self._toggle()
            return True
        if event.key == "s":
            self.app.push(PwnagotchiSettingsScreen(self.app, self.service))
            return True
        if event.key == "l":
            self.app.push(TextScreen(
                self.app, "Pwnagotchi loot", self.service.loot_lines(),
                "Recon / Pwnagotchi / Loot"))
            return True
        if event.key == "w":
            self.app.push(TextScreen(
                self.app, "Pwnagotchi web UI", _web_lines(self.service),
                "Recon / Pwnagotchi / Web UI"))
            return True
        if event.key == "r":
            self.service.reload_settings(self.app.settings)
            self.app.toast("Pwnagotchi state refreshed")
            return True
        return False

    def _toggle(self) -> None:
        if self.service.running:
            self.app.confirm(
                "Disarm Pwnagotchi",
                "Stop the real Pwnagotchi runtime and bettercap, then restore "
                "the adapter to managed mode? Handshakes stay in local loot.",
                "DISARM", self._disarm, danger=True)
            return
        missing = self.service.deps_missing()
        if missing:
            self.app.push(TextScreen(
                self.app, "Pwnagotchi runtime", _runtime_lines(self.service),
                "Recon / Pwnagotchi / Runtime"))
            return
        ok, detail = self.service.radio_status(refresh=True)
        if not ok:
            self.app.push(TextScreen(
                self.app, "Pwnagotchi adapter", _adapter_lines(detail),
                "Recon / Pwnagotchi / Adapter"))
            return
        self.app.require_active(
            "",
            "ARM the real Pwnagotchi. Cinder will put the monitor adapter into "
            "monitor mode, start bettercap, then start the upstream Pwnagotchi "
            "runtime. Pwnagotchi will autonomously deauthenticate WPA/WPA2 "
            "clients and capture handshakes. Use only on networks you own or "
            "have explicit authorization to test.",
            self._arm, confirm_label="ARM")

    def _arm(self) -> None:
        ok, message = self.service.start()
        self.app.log.event("pwnagotchi", "start", ok=ok,
                           detail=str(message)[:160])
        self.app.toast(message, seconds=3.0)
        if not ok:
            self.app.push(TextScreen(
                self.app, "Pwnagotchi runtime", _runtime_lines(self.service),
                "Recon / Pwnagotchi / Runtime"))
        self.app.invalidate()

    def _disarm(self) -> None:
        self.service.stop()
        self.app.log.event("pwnagotchi", "stop", ok=True)
        self.app.toast("Pwnagotchi disarmed")
        self.app.invalidate()

    # ------------------------------------------------------------------
    def draw(self, c: Canvas) -> None:
        if self.service.running:
            image = self.service.screenshot()
            if image is not None:
                # Pwnagotchi renders its own 320x153 UI.  Show it unmodified.
                c.image.paste(image, (0, 0))
                draw_bottom_bar(c, self)
                return
            draw_top_bar(c, self.app, self)
            self._running_without_frame(c)
            draw_bottom_bar(c, self)
            return
        draw_top_bar(c, self.app, self)
        self._idle(c)
        draw_bottom_bar(c, self)

    def _running_without_frame(self, c: Canvas) -> None:
        snap = self.service.status()
        c.text((theme.WIDTH // 2, 58), "Pwnagotchi is starting",
               15, theme.ACID, anchor="mm", bold=True)
        c.text((theme.WIDTH // 2, 78),
               "waiting for bettercap / Pwnagotchi frame",
               theme.BODY_FONT, theme.TEXT_DIM, anchor="mm")
        c.text((theme.WIDTH // 2, 98),
               f"monitor {snap['iface'] or '-'}  ·  web {snap['web_port']}",
               theme.SMALL_FONT, theme.TEXT_FAINT, anchor="mm")
        if snap["error"]:
            c.text((theme.PAD, 118),
                   c.fit(snap["error"], theme.WIDTH - 2 * theme.PAD, 9),
                   9, theme.RED)
        if snap["log"]:
            c.text((theme.PAD, 134),
                   c.fit(snap["log"][-1], theme.WIDTH - 2 * theme.PAD, 8),
                   8, theme.TEXT_FAINT)

    def _idle(self, c: Canvas) -> None:
        snap = self.service.status()
        c.text((theme.PAD, theme.CONTENT_TOP + 3), "Pwnagotchi",
               theme.TITLE_FONT, theme.TEXT, bold=True)
        c.text((theme.PAD, theme.CONTENT_TOP + 23),
               c.fit("maintained upstream runtime · bettercap", 250,
                     theme.SMALL_FONT),
               theme.SMALL_FONT, theme.TEXT_DIM)
        y = 58
        if snap["missing"]:
            colour = theme.AMBER
            line = "runtime missing: " + ", ".join(snap["missing"][:3])
        elif not snap["radio"]:
            colour = theme.AMBER
            line = snap["radio_detail"]
        elif snap["error"]:
            colour = theme.RED
            line = snap["error"]
        else:
            colour = theme.ACID
            line = "READY · a to ARM"
        c.text((theme.PAD, y), c.fit(line, theme.WIDTH - 2 * theme.PAD, 11),
               11, colour, bold=True)
        c.text((theme.PAD, y + 20),
               c.fit("version " + (snap["version"] or "?") +
                     "  ·  commit " + (snap["commit"] or "?"),
                     theme.WIDTH - 2 * theme.PAD, 9),
               9, theme.TEXT_DIM)
        c.text((theme.PAD, y + 36),
               c.fit("adapter " + snap["radio_detail"],
                     theme.WIDTH - 2 * theme.PAD, 9),
               9, theme.TEXT_FAINT)
        c.text((theme.PAD, y + 52),
               c.fit(f"bettercap {snap['bettercap_port']}  ·  "
                     f"web UI {snap['web_port']}  ·  "
                     f"handshakes {snap['handshakes']}",
                     theme.WIDTH - 2 * theme.PAD, 9),
               9, theme.TEXT_FAINT)
        note = snap["notes"][-1] if snap.get("notes") else "ready to ARM"
        c.text((theme.PAD, y + 70),
               c.fit(note, theme.WIDTH - 2 * theme.PAD, 8), 8,
               theme.TEXT_FAINT)


class PwnagotchiSettingsScreen(ListScreen):
    title = "Pwnagotchi Setup"
    breadcrumb = "Recon / Pwnagotchi / Setup"

    def __init__(self, app, service=None):
        super().__init__(app)
        self.service = service or getattr(app, "pwnagotchi", None)
        self._build()

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        service = self.service
        status = service.status() if service is not None else {}
        missing = status.get("missing", [])
        user = service.user if service is not None else {}
        self.set_items([
            MenuItem("Name", str(user.get("name", "Cinder")),
                     status="available", icon="settings"),
            MenuItem("Theme", str(user.get("theme", "green")),
                     status="available", icon="code"),
            MenuItem("Whitelist", f"{len(user.get('whitelist', []))} entries"
                     if user.get("whitelist") else "home AP is auto-added",
                     status="available", icon="shield"),
            MenuItem("Deauth", "on" if user.get("deauth", True) else "off",
                     status="available", icon="ir"),
            MenuItem("Associate", "on" if user.get("associate", True) else "off",
                     status="available", icon="wifi"),
            MenuItem("Channels", _channels_text(user.get("channels", [])),
                     status="available", icon="net"),
            MenuItem("Runtime", "missing " + ", ".join(missing[:3]) if missing
                     else "ready", status="degraded" if missing else "available",
                     icon="shield"),
            MenuItem("Web UI", f"http://<cinder-ip>:{pwnagotchi.PWN_WEB_PORT}/",
                     status="available", icon="net"),
            MenuItem("Upstream", f"{status.get('version', '?')} "
                     f"{status.get('commit', '')}", status="available",
                     icon="code"),
            MenuItem("Config file", str(service.config_path) if service else "-",
                     status="available", icon="logs"),
            MenuItem("Clear Pwnagotchi loot",
                     f"{status.get('handshakes', 0)} captures",
                     status="available", icon="delete"),
            MenuItem("Safety / legal", "authorized use", status="available",
                     icon="help"),
        ], keep=False)

    def on_activate(self, item: MenuItem) -> None:
        service = self.service
        if service is None:
            return
        user = service.user
        if item.label == "Name":
            self.app.prompt("Pwnagotchi name", "Name", str(user.get("name", "Cinder")),
                            lambda text: self._save("name", text.strip()[:32]))
        elif item.label == "Theme":
            self.app.prompt(
                "Pwnagotchi theme",
                "green, amber, cyan, white or red",
                str(user.get("theme", "green")),
                self._save_theme)
        elif item.label == "Whitelist":
            current = ", ".join(str(value) for value in user.get("whitelist", []))
            self.app.prompt("Pwnagotchi whitelist", "SSIDs / BSSIDs, comma separated",
                            current, self._save_whitelist)
        elif item.label == "Deauth":
            self._save("deauth", not bool(user.get("deauth", True)))
        elif item.label == "Associate":
            self._save("associate", not bool(user.get("associate", True)))
        elif item.label == "Channels":
            current = ",".join(str(value) for value in user.get("channels", []))
            self.app.prompt("Pwnagotchi channels", "1,6,11 (blank = all)",
                            current, self._save_channels)
        elif item.label == "Runtime":
            self.app.push(TextScreen(self.app, "Pwnagotchi runtime",
                                     _runtime_lines(service),
                                     "Recon / Pwnagotchi / Runtime"))
        elif item.label == "Web UI":
            self.app.push(TextScreen(self.app, "Pwnagotchi web UI",
                                     _web_lines(service),
                                     "Recon / Pwnagotchi / Web UI"))
        elif item.label == "Config file":
            self.app.push(TextScreen(self.app, "Pwnagotchi config", [
                "# generated config",
                str(service.config_path),
                "",
                "Cinder regenerates this on every ARM:",
                "  main.iface = the monitor interface",
                "  bettercap.port = " + str(pwnagotchi.BETTERCAP_PORT),
                "  ui.web.port = " + str(pwnagotchi.PWN_WEB_PORT),
                "  ui.display = 320x153 dummydisplay",
                "  handshakes = " + str(service.handshake_dir),
                "",
                "Edit Name/Whitelist/Channels here. For advanced",
                "Pwnagotchi options use the upstream config format",
                "and restart from the Pwnagotchi screen.",
            ], "Recon / Pwnagotchi / Config"))
        elif item.label == "Upstream":
            self.app.push(TextScreen(self.app, "Pwnagotchi upstream", [
                "# upstream runtime",
                "project   github.com/jayofelony/pwnagotchi",
                "version   " + (service.upstream_version() or "?"),
                "commit    " + (service.upstream_commit() or "?"),
                "license   GPL-3.0",
                "root      " + str(service.upstream_root),
                "",
                "This is the maintained Pwnagotchi, not a",
                "reimplementation. It runs as its own process and",
                "drives bettercap. Cinder only prepares the adapter,",
                "starts the processes and mirrors the real /ui frame.",
            ], "Recon / Pwnagotchi / Upstream"))
        elif item.label == "Clear Pwnagotchi loot":
            self._clear_loot()
        elif item.label == "Safety / legal":
            self.app.push(TextScreen(self.app, "Pwnagotchi / Safety",
                                     _safety_lines(),
                                     "Recon / Pwnagotchi / Safety"))

    def _clear_loot(self) -> None:
        service = self.service
        if service is None:
            return
        if service.running:
            self.app.toast("DISARM Pwnagotchi before clearing loot")
            return
        count = service.status().get("handshakes", 0)
        self.app.confirm(
            "Clear Pwnagotchi loot",
            f"Delete {count} captured handshake files and Pwnagotchi session "
            "loot?\n\nConfig, runtime and logs are kept. This cannot be undone.",
            "CLEAR", self._do_clear_loot, danger=True, confirm_key="CLEAR")

    def _do_clear_loot(self) -> None:
        if self.service is None:
            return
        ok, message = self.service.clear_loot()
        self.app.toast(message)
        if ok:
            self._build()
            self.app.invalidate()

    def _save(self, key: str, value) -> None:
        if self.service is None:
            return
        self.service.save_user(**{key: value})
        self.service.reload_settings(self.app.settings)
        note = ""
        if self.service.running and key != "theme":
            note = " · restart to apply"
        self.app.toast("Pwnagotchi setting saved" + note)
        self._build()
        self.app.invalidate()

    def _save_theme(self, text: str) -> None:
        value = text.strip().lower()
        if value not in pwnagotchi.SCREEN_THEMES:
            self.app.toast("theme must be green, amber, cyan, white or red")
            return
        self._save("theme", value)

    def _save_whitelist(self, text: str) -> None:
        values = [part.strip() for part in text.replace(";", ",").split(",")
                  if part.strip()]
        self._save("whitelist", values)

    def _save_channels(self, text: str) -> None:
        channels = []
        for part in text.replace(";", ",").split(","):
            part = part.strip()
            if part.isdigit():
                channels.append(int(part))
        self._save("channels", channels)


def _channels_text(channels) -> str:
    return ",".join(str(value) for value in channels) if channels else "all"


def _runtime_lines(service: pwnagotchi.PwnagotchiService) -> list[str]:
    status = service.status()
    lines = [
        "# Pwnagotchi runtime",
        f"upstream   {service.upstream_root}",
        f"version    {status['version'] or '?'}",
        f"commit     {status['commit'] or '?'}",
        f"bettercap  {'ready' if status['bettercap'] else 'not running'}",
        f"web UI     port {status['web_port']}",
        f"monitor    {status['radio_detail']}",
        "",
    ]
    if status["missing"]:
        lines += [
            "! missing dependencies:",
            "  " + ", ".join(status["missing"]),
            "",
            "Install once from Terminal:",
            "  sudo " + service.install_hint(),
            "",
            "Then reopen this screen and ARM.",
        ]
    else:
        lines += ["runtime dependencies are present.", ""]
    if status["log"]:
        lines += ["# pwnagotchi log"] + status["log"]
    return lines


def _web_lines(service: pwnagotchi.PwnagotchiService) -> list[str]:
    return [
        "# Pwnagotchi web UI",
        f"port       {pwnagotchi.PWN_WEB_PORT}",
        f"address    http://<cinder-ip>:{pwnagotchi.PWN_WEB_PORT}/",
        f"bettercap  http://127.0.0.1:{pwnagotchi.BETTERCAP_PORT}/",
        "",
        "While armed, the upstream Pwnagotchi web UI is live",
        "on port 8080. It shows the same rendered face as this",
        "screen and lets you inspect peers, plugins and session",
        "stats. Cinder itself stays on port 8081.",
        "",
        "Open it from a phone or computer on the same network.",
        "The Pwnagotchi runtime must be armed first.",
    ]


def _adapter_lines(detail: str) -> list[str]:
    return [
        "# monitor adapter required",
        detail,
        "",
        "Attach the ALFA AWUS036ACS (RTL8811AU).",
        "The image's rtl88XXau driver supports monitor",
        "mode and frame injection.",
        "",
        "The internal CardputerZero wlan0 cannot monitor",
        "or inject, so it cannot run Pwnagotchi.",
        "",
        "Check from Terminal:",
        "  iw dev",
        "  iw phy phy1 info | grep -A2 monitor",
    ]


def _safety_lines() -> list[str]:
    return [
        "# Pwnagotchi / authorized use",
        "",
        "The real Pwnagotchi sends 802.11 deauthentication",
        "frames through bettercap to force WPA/WPA2 clients",
        "to reconnect, then keeps the handshakes.",
        "",
        "Use it only on networks you own or have explicit",
        "written authorization to test. The operator must",
        "ARM it explicitly; DISARM stops Pwnagotchi and",
        "bettercap and restores the adapter to managed mode.",
        "",
        "Captures stay local:",
        "  /var/lib/cinder/loot/handshakes/pwnagotchi",
        "",
        "Pwnagotchi is GPL-3.0 software by evilsocket and the",
        "jayofelony maintainers, vendored as a separate program.",
        "Cinder does not reimplement its Wi-Fi engine.",
    ]
