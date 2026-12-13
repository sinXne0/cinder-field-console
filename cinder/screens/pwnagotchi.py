"""Pwnagotchi screen: face, autonomous hunt and local loot."""

from __future__ import annotations

from .. import theme
from ..config import save_settings
from ..hardware import pwnagotchi
from ..ui.canvas import Canvas
from ..ui.widgets import MenuItem, draw_bottom_bar, draw_top_bar
from .base import ListScreen, Screen, TextScreen


def _mood_colour(mood: str):
    if mood in ("excited", "happy", "grateful", "awake"):
        return theme.ACID
    if mood in ("looking", "intense", "cool"):
        return theme.BLUE
    if mood in ("bored", "lonely"):
        return theme.AMBER
    if mood in ("sad", "angry", "broken"):
        return theme.RED
    return theme.TEXT_DIM


class PwnagotchiScreen(Screen):
    title = "Pwnagotchi"
    breadcrumb = "Recon / Pwnagotchi"

    def __init__(self, app):
        super().__init__(app)
        engine = getattr(app, "pwnagotchi", None)
        if engine is None or bool(getattr(engine, "sim", False)) != bool(app.radio_sim):
            engine = pwnagotchi.PwnagotchiEngine(
                app.paths, app.settings, sim=app.radio_sim)
            app.pwnagotchi = engine
        self.engine = engine
        self._last_draw = 0.0

    def on_enter(self) -> None:
        self.engine.reload_settings(self.app.settings)

    def hints(self):
        label = "DISARM" if self.engine.running else "ARM"
        return [("a", label), ("s", "Setup"), ("l", "Loot"), ("esc", "Back")]

    def on_tick(self, now: float) -> bool:
        interval = 0.25 if self.engine.running else 1.0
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
            self.app.push(PwnagotchiSettingsScreen(self.app, self.engine))
            return True
        if event.key == "l":
            self.app.push(TextScreen(
                self.app, "Pwnagotchi loot", self.engine.loot_lines(),
                "Recon / Pwnagotchi / Loot"))
            return True
        if event.key == "r":
            self.engine.reload_settings(self.app.settings)
            self.app.toast("Pwnagotchi settings reloaded")
            return True
        return False

    def _toggle(self) -> None:
        if self.engine.running:
            self.app.confirm(
                "Disarm Pwnagotchi",
                "Stop the autonomous hunt, restore the adapter to managed mode "
                "and release the radio? Captured handshakes stay in local loot.",
                "DISARM", self._disarm, danger=True)
            return
        ok, detail = self.engine.radio_status(refresh=True)
        if not ok:
            self.app.push(TextScreen(
                self.app, "Pwnagotchi / Adapter", _adapter_lines(detail),
                "Recon / Pwnagotchi / Adapter"))
            return
        self.app.require_active(
            "",
            "ARM Pwnagotchi. It will put the monitor adapter into monitor mode, "
            "hop channels, send 802.11 deauthentication frames to WPA/WPA2 "
            "clients, and capture handshakes and PMKIDs. Use only on networks "
            "you own or have explicit authorization to test.",
            self._arm, confirm_label="ARM")

    def _arm(self) -> None:
        ok, message = self.engine.start()
        self.app.toast(message, seconds=3.0)
        if not ok:
            self.app.push(TextScreen(
                self.app, "Pwnagotchi / Adapter", _adapter_lines(message),
                "Recon / Pwnagotchi / Adapter"))
        self.app.invalidate()

    def _disarm(self) -> None:
        self.engine.stop()
        self.app.toast("Pwnagotchi disarmed")
        self.app.invalidate()

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        snap = self.engine.status()
        colour = _mood_colour(snap["mood"])
        running = snap["running"]

        # face panel
        fx0, fy0, fx1, fy1 = theme.PAD, theme.TOP_H + 4, 137, 113
        c.rect((fx0, fy0, fx1, fy1), fill=theme.PANEL,
               outline=theme.LINE_SOFT)
        c.text(((fx0 + fx1) // 2, fy0 + 36), snap["face"], 23, colour,
               anchor="mm", bold=True, mono=True)
        c.text(((fx0 + fx1) // 2, fy0 + 67),
               c.fit(snap["mood"].upper(), fx1 - fx0 - 12, 9, bold=True),
               9, colour, anchor="mm", bold=True)
        c.text(((fx0 + fx1) // 2, fy0 + 80),
               c.fit(snap["state"].upper(), fx1 - fx0 - 12, 8),
               8, theme.TEXT_FAINT, anchor="mm")

        # counters panel
        px0, px1 = 143, theme.WIDTH - theme.PAD
        c.rect((px0, fy0, px1, fy1), fill=theme.PANEL,
               outline=theme.LINE_SOFT)
        self._counter(c, px0 + 8, fy0 + 6, "PWND", str(snap["pwnd"]),
                      theme.ACID)
        self._counter(c, px0 + 68, fy0 + 6, "HANDSHAKES",
                      str(snap["handshakes"]), theme.BLUE)
        self._counter(c, px0 + 8, fy0 + 32, "APS", str(snap["aps"]),
                      theme.TEXT)
        self._counter(c, px0 + 68, fy0 + 32, "CLIENTS", str(snap["clients"]),
                      theme.TEXT)
        self._counter(c, px0 + 8, fy0 + 58, "CH", snap["channel"] or "-",
                      theme.ACCENT)
        self._counter(c, px0 + 68, fy0 + 58, "EPOCH", str(snap["epoch"]),
                      theme.TEXT_DIM)

        # status band
        y = 117
        if snap["error"] and not running:
            line = snap["error"]
            line_colour = theme.RED
        elif not snap["radio"] and not running:
            line = "NO MONITOR ADAPTER · a for setup"
            line_colour = theme.AMBER
        elif running:
            line = f"{snap['state'].upper()} · {snap['radio_detail']}"
            line_colour = colour
        else:
            line = f"READY · {snap['radio_detail']}"
            line_colour = theme.TEXT_DIM
        c.text((theme.PAD, y), c.fit(line, theme.WIDTH - 2 * theme.PAD, 9),
               9, line_colour, bold=running)
        target = snap["target"] or "no target"
        c.text((theme.PAD, y + 12),
               c.fit("target  " + target, theme.WIDTH - 2 * theme.PAD, 8),
               8, theme.TEXT_FAINT)
        log = snap["logs"][-1] if snap["logs"] else "a to ARM · s setup · l loot"
        c.text((theme.PAD, y + 24),
               c.fit(log, theme.WIDTH - 2 * theme.PAD, 8), 8,
               theme.TEXT_FAINT)
        right = (f"{snap['band_label']} · ch {snap['channel']}"
                 if snap["channel"] else "")
        draw_bottom_bar(c, self, right)

    def _counter(self, c: Canvas, x: int, y: int, label: str, value: str,
                 colour) -> None:
        c.text((x, y), label, 8, theme.TEXT_FAINT, bold=True)
        c.text((x, y + 9), value, 14, colour, bold=True)


class PwnagotchiSettingsScreen(ListScreen):
    title = "Pwnagotchi Setup"
    breadcrumb = "Recon / Pwnagotchi / Setup"

    def __init__(self, app, engine=None):
        super().__init__(app)
        self.engine = engine or getattr(app, "pwnagotchi", None)
        self._build()

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        s = self.app.settings
        ok, detail = (True, "simulator") if self.app.radio_sim else (
            pwnagotchi.PwnagotchiEngine(self.app.paths, s).radio_status()
            if self.engine is None else self.engine.radio_status())
        entries = len(pwnagotchi._whitelist(s.pwnagotchi_whitelist))
        self.set_items([
            MenuItem("Whitelist", f"{entries} entries" if entries else
                     "home AP is auto-whitelisted", status="available",
                     icon="shield"),
            MenuItem("Bands", s.pwnagotchi_bands, status="available",
                     icon="wifi"),
            MenuItem("Auto deauth", "on" if s.pwnagotchi_deauth else "off",
                     status="available", icon="ir"),
            MenuItem("Epoch seconds", str(s.pwnagotchi_epoch_seconds),
                     status="available", icon="settings"),
            MenuItem("Capture seconds", str(s.pwnagotchi_capture_seconds),
                     status="available", icon="settings"),
            MenuItem("Max targets / epoch", str(s.pwnagotchi_max_targets),
                     status="available", icon="settings"),
            MenuItem("Adapter", detail, status="available" if ok else "degraded",
                     icon="wifi"),
            MenuItem("Handshake folder", "local loot", status="available",
                     icon="logs"),
            MenuItem("Safety / legal", "authorized use", status="available",
                     icon="help"),
        ], keep=False)

    def on_activate(self, item: MenuItem) -> None:
        s = self.app.settings
        if item.label == "Whitelist":
            self.app.prompt(
                "Whitelist", "SSIDs / BSSIDs, comma separated",
                s.pwnagotchi_whitelist,
                lambda text: self._save("pwnagotchi_whitelist", text))
        elif item.label == "Bands":
            s.pwnagotchi_bands = ("2.4" if s.pwnagotchi_bands == "2.4/5"
                                  else "2.4/5")
            self._save()
        elif item.label == "Auto deauth":
            s.pwnagotchi_deauth = not s.pwnagotchi_deauth
            self._save()
        elif item.label == "Epoch seconds":
            self.app.prompt("Epoch seconds", "10-180",
                            str(s.pwnagotchi_epoch_seconds),
                            lambda text: self._save_int(
                                "pwnagotchi_epoch_seconds", text, 10, 180))
        elif item.label == "Capture seconds":
            self.app.prompt("Capture seconds", "8-90",
                            str(s.pwnagotchi_capture_seconds),
                            lambda text: self._save_int(
                                "pwnagotchi_capture_seconds", text, 8, 90))
        elif item.label == "Max targets / epoch":
            self.app.prompt("Max targets", "1-5",
                            str(s.pwnagotchi_max_targets),
                            lambda text: self._save_int(
                                "pwnagotchi_max_targets", text, 1, 5))
        elif item.label == "Adapter":
            _ok, detail = (True, "simulator") if self.app.radio_sim else (
                self.engine.radio_status(refresh=True) if self.engine else
                (False, "no engine"))
            self.app.push(TextScreen(self.app, "Pwnagotchi / Adapter",
                                     _adapter_lines(detail),
                                     "Recon / Pwnagotchi / Adapter"))
        elif item.label == "Handshake folder":
            lines = (self.engine.loot_lines() if self.engine else
                     ["# no engine", "ARM Pwnagotchi once to create loot."])
            self.app.push(TextScreen(self.app, "Pwnagotchi loot", lines,
                                     "Recon / Pwnagotchi / Loot"))
        elif item.label == "Safety / legal":
            self.app.push(TextScreen(self.app, "Pwnagotchi / Safety",
                                     _safety_lines(),
                                     "Recon / Pwnagotchi / Safety"))

    def _save(self, key: str | None = None, value=None) -> None:
        if key is not None:
            setattr(self.app.settings, key, value)
        try:
            save_settings(self.app.paths, self.app.settings)
        except OSError as exc:
            self.app.toast(str(exc))
            return
        if self.engine is not None:
            self.engine.reload_settings(self.app.settings)
        self.app.toast("Pwnagotchi settings saved")
        self._build()
        self.app.invalidate()

    def _save_int(self, key: str, text: str, low: int, high: int) -> None:
        try:
            value = max(low, min(high, int(str(text).strip())))
        except ValueError:
            self.app.toast("enter a whole number")
            return
        self._save(key, value)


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
        "Pwnagotchi sends 802.11 deauthentication frames",
        "to force WPA/WPA2 clients to reconnect, then keeps",
        "the handshakes. That is disruptive radio traffic.",
        "",
        "Use it only on networks you own or have explicit",
        "written authorization to test. The operator must",
        "ARM it explicitly; DISARM stops it and restores the",
        "adapter to managed mode.",
        "",
        "Captures stay local:",
        "  /var/lib/cinder/loot/handshakes/pwnagotchi",
        "",
        "This is an independent native implementation of the",
        "Pwnagotchi behaviour, not the upstream bettercap/TF",
        "runtime. Captured handshakes can be opened from Loot.",
    ]
