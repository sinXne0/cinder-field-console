"""Wi-Fi signal finder screens: target picker, live strength gauge."""

from __future__ import annotations

import math
import time

from .. import theme
from ..hardware import wifi, wififinder
from ..ui.canvas import Canvas
from ..ui.widgets import MenuItem, draw_bottom_bar, draw_top_bar
from .base import ListScreen, Screen, TextScreen

_HELP = [
    "# Wi-Fi radar",
    "Lock an SSID/BSSID and walk.  The",
    "signal strength peaks when you are",
    "closest to the transmitter.",
    "",
    "A single omnidirectional antenna has",
    "no bearing.  This is a signal-strength",
    "hunt, not a 360-degree direction finder.",
    "The hotter/colder trend only changes on",
    "a sustained move, not packet noise.",
    "",
    "Geiger clicks speed up as the signal",
    "gets stronger, so you can hunt eyes-free.",
    "",
    "# Alpha adapter",
    "Plug in a monitor-capable adapter",
    "(Alfa/RTL8812AU) and Cinder captures",
    "every frame from the target BSSID.",
    "That gives ~10-50 RSSI readings/s with",
    "no scan gaps, while the internal radio",
    "stays connected.",
    "With a directional antenna, rotate it",
    "and follow the peak: that is a real",
    "bearing. One adapter still cannot",
    "measure distance on its own.",
    "",
    "# Recording",
    "After you pick a target, its name and",
    "BSSID are hidden on the radar screens.",
    "Turn **Hide target name** off to show",
    "them again.  The target picker still",
    "lists networks so you can choose one.",
    "",
    "# Offline",
    "Everything is local: iw/scan dump plus",
    "aplay for the clicks.  No internet or",
    "server is needed.",
    "",
    "# Tips",
    "Walk slowly.  Hold the device the same",
    "way.  Use Calibrate at 1m and at a",
    "second known distance for a fitted",
    "path-loss range estimate.",
    "",
    "# Accuracy",
    "RSSI is noisy and changes with bodies,",
    "walls and antenna orientation.  The",
    "peak is more reliable than the distance.",
]


def _hide_target(app) -> bool:
    return bool(getattr(getattr(app, "settings", None), "radar_hide_target", True))


def _target_label(app, name: str, empty: str = "not selected") -> str:
    if _hide_target(app):
        return "target locked"
    return name or empty


class WifiFinderScreen(ListScreen):
    title = "Wi-Fi Radar"
    breadcrumb = "Field / Radar"
    subtitle = "Signal-strength hunt with Geiger clicks."
    key_hints = (("up/down", "Move"), ("enter", "Select"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.session = getattr(app, "wifi_finder", None)
        if self.session is None:
            self.session = wififinder.SignalFinder(
                self.app.paths, sim=self.app.radio_sim,
                sound=bool(getattr(self.app.settings, "geiger_sound", True)))
            app.wifi_finder = self.session

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_tick(self, now: float) -> bool:
        return self.session.running

    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.session.stop()
            self.app.back()
            return True
        return super().on_key(event)

    def _build(self) -> None:
        snap = self.session.snapshot()
        target = snap.get("target") or {}
        if self.app.radio_sim:
            detail = "simulated signal"
        else:
            _status, detail = wififinder.capability()
        if self.session.running and target:
            name = _target_label(self.app, target.get("ssid") or "<hidden>")
            self.subtitle = (f"{name} · "
                             f"{snap.get('rssi') if snap.get('rssi') is not None else '--'} dBm")
        else:
            self.subtitle = detail
        hide = _hide_target(self.app)
        if target and hide:
            target_detail = f"locked · ch{target.get('channel') or '--'}"
        else:
            target_detail = target.get("ssid") or "not selected"
        points = snap.get("cal_points") or 0
        cal_detail = (f"{points} pts · n={snap.get('path_loss', 2.0):.1f}"
                      if points else "1m ref + 2nd point")
        mon_iface = snap.get("monitor_iface")
        if mon_iface:
            receiver = f"{mon_iface} · {snap.get('monitor_pps', 0):.0f}/s"
            receiver_status = "available"
        elif snap.get("monitor_error") and snap.get("monitor_error") != "no monitor adapter detected":
            receiver = "adapter error"
            receiver_status = "degraded"
        else:
            receiver = "internal · plug in adapter"
            receiver_status = "unverified"
        items = [
            MenuItem("Target", target_detail,
                     status="available" if target else "unverified",
                     icon="wifi"),
            MenuItem("Start hunt" if not self.session.running else "Stop hunt",
                     "walk toward the peak" if not self.session.running else "freeze samples",
                     status="available" if self.session.running or target else "unverified",
                     enabled=self.session.running or bool(target),
                     reason="choose a target first", icon="power"),
            MenuItem("Live signal", "gauge + trend",
                     status="available" if self.session.running else "unverified",
                     enabled=self.session.running, reason="start the hunt",
                     icon="net"),
            MenuItem("Receiver", receiver, status=receiver_status, icon="wifi"),
            MenuItem("Calibrate range", cal_detail,
                     status="available" if snap.get("rssi") is not None else "unverified",
                     enabled=snap.get("rssi") is not None,
                     reason="start the hunt", icon="settings"),
            MenuItem("Reset calibration", "back to n=2.0",
                     status="available" if points else "unverified",
                     enabled=bool(points), reason="nothing to reset",
                     icon="settings"),
            MenuItem("Geiger clicks",
                     (f"on · ~{snap.get('clicks', 0)}/min" if self.session.sound
                      else "off · silent hunt"),
                     status="available", icon="media"),
            MenuItem("Hide target name",
                     "on · safe to record" if hide else "off · shows SSID",
                     status="available", icon="shield"),
            MenuItem("How it works", "RSSI, peak, offline, limits",
                     status="available", icon="help"),
        ]
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Target":
            self.app.push(WifiFinderTargetsScreen(self.app))
        elif item.label in ("Start hunt", "Stop hunt"):
            if self.session.running:
                self.session.stop()
                self.app.toast("hunt stopped")
                self.refresh()
            else:
                self.app.require_active(
                    "",
                    "Start a Wi-Fi RSSI hunt. It performs local Wi-Fi scans "
                    "(probe requests) for non-connected targets and may play "
                    "Geiger clicks.",
                    self._start_hunt, confirm_label="Start")
        elif item.label == "Live signal":
            self.app.push(WifiFinderLiveScreen(self.app))
        elif item.label == "Calibrate range":
            self.app.prompt("Finder range", "Known distance (m)", "1.0",
                            self._calibrate, max_len=8)
        elif item.label == "Reset calibration":
            self.session.reset_calibration()
            self.app.toast("range model reset")
            self.refresh()
        elif item.label == "Receiver":
            snap = self.session.snapshot()
            if snap.get("monitor_iface"):
                self.app.toast(f"monitor {snap['monitor_iface']} · "
                               f"{snap.get('monitor_pps', 0):.0f} frames/s")
            elif snap.get("monitor_error"):
                self.app.toast(str(snap["monitor_error"])[:60])
            else:
                self.app.toast("internal radio; plug in a monitor adapter")
        elif item.label == "Geiger clicks":
            self._toggle_sound()
        elif item.label == "Hide target name":
            self._toggle_hidden()
        elif item.label == "How it works":
            self.app.push(TextScreen(self.app, "Wi-Fi Radar help", _HELP,
                                     "Field / Radar / Help"))

    def _start_hunt(self) -> None:
        try:
            self.session.start()
        except wififinder.FinderError as exc:
            self.app.toast(str(exc))
            return
        self.app.push(WifiFinderLiveScreen(self.app))

    def _toggle_hidden(self) -> None:
        self.app.settings.radar_hide_target = not _hide_target(self.app)
        try:
            from ..config import save_settings
            save_settings(self.app.paths, self.app.settings)
        except Exception:
            pass
        self.app.toast("target names " +
                       ("hidden" if _hide_target(self.app) else "shown"))
        self.refresh()

    def _toggle_sound(self) -> None:
        enabled = not self.session.sound
        self.session.set_sound(enabled)
        try:
            self.app.settings.geiger_sound = enabled
            from ..config import save_settings
            save_settings(self.app.paths, self.app.settings)
        except Exception:
            pass
        if self.session.sound:
            self.app.toast("Geiger clicks on")
        elif self.session.geiger.error:
            self.app.toast(self.session.geiger.error[:60])
        else:
            self.app.toast("Geiger clicks off")
        self.refresh()

    def _calibrate(self, text: str) -> None:
        try:
            distance = float(text)
            self.session.calibrate(distance)
        except (ValueError, wififinder.FinderError) as exc:
            self.app.toast(str(exc))
            return
        snap = self.session.snapshot()
        self.app.toast(f"cal {snap['cal_points']}pt · "
                       f"n={snap['path_loss']:.1f} · {distance:.1f}m")
        self.refresh()


class WifiFinderTargetsScreen(ListScreen):
    title = "Wi-Fi targets"
    breadcrumb = "Field / Finder / Targets"
    empty_text = "No cached networks. Press r to scan."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        rows = (wifi.sim_networks() if self.app.radio_sim
                else wifi.cached_networks())
        items = []
        seen = set()
        for row in rows:
            key = (row.ssid, row.bssid)
            if key in seen:
                continue
            seen.add(key)
            items.append(MenuItem(
                row.ssid or "<hidden>",
                f"{row.signal}% · ch{row.channel} · {row.security}",
                status="available", icon="wifi", data=row,
                meta={"key": row.bssid or row.ssid},
            ))
        self.set_items(items, keep=True)

    def on_key(self, event) -> bool:
        if event.key == "r":
            self.app.require_active(
                "", "Request a Wi-Fi scan (probe requests) for the target picker.",
                self._scan, confirm_label="Scan")
            return True
        return super().on_key(event)

    def _scan(self) -> None:
        if self.app.radio_sim:
            self.app.toast("virtual device: using simulator networks")
            self.refresh()
            return
        def work(job):
            session = getattr(self.app, "wifi_finder", None)
            iface = getattr(session, "iface", "") if session is not None else ""
            ok, message = wififinder._refresh_scan(iface)
            job.log(("+ " if ok else "!") + message)
            if ok and message == "scan triggered":
                time.sleep(1.6)
            job.progress(1.0, "done")
            return ok, message

        def done(result):
            if not result or not result[0]:
                message = (result[1] if isinstance(result, tuple)
                           and len(result) > 1 else "scan failed")
                self.app.toast(str(message)[:60])
            self.refresh()

        self.start("Wi-Fi scan", work, on_done=done, timeout=20)

    def on_activate(self, item: MenuItem) -> None:
        row = item.data
        if row is None:
            return
        session = getattr(self.app, "wifi_finder", None)
        if session is None:
            return
        session.set_target(wififinder.FinderTarget(
            row.ssid, row.bssid, row.channel, row.security, row.signal))
        if _hide_target(self.app):
            self.app.toast("target locked")
        else:
            self.app.toast(f"target {row.ssid or row.bssid}")
        self.app.pop()


class WifiFinderLiveScreen(Screen):
    title = "Wi-Fi radar"
    breadcrumb = "Field / Radar / Live"
    subtitle = "Signal strength, peak and Geiger clicks. No bearing from one antenna."
    arrow_aliases = False

    def __init__(self, app):
        super().__init__(app)
        self.session = getattr(app, "wifi_finder", None)
        self._last = 0.0

    def on_tick(self, now: float) -> bool:
        if self.session is None or not self.session.running:
            return False
        if now - self._last < 0.1:
            return False
        self._last = now
        return True

    def hints(self):
        return [("c", "Cal"), ("t", "Target"), ("g", "Clicks"), ("x", "Stop")]

    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.app.back()
            return True
        if event.key == "t":
            self.app.push(WifiFinderTargetsScreen(self.app))
            return True
        if event.key == "c":
            self.app.prompt("Finder range", "Known distance (m)", "1.0",
                            self._calibrate, max_len=8)
            return True
        if event.key == "g" and self.session is not None:
            self._toggle_sound()
            return True
        if event.key == "x":
            self.app.confirm("Stop hunt", "Stop the Wi-Fi signal hunt?", "Stop",
                             self._stop, danger=True)
            return True
        return False

    def _toggle_sound(self) -> None:
        enabled = not self.session.sound
        self.session.set_sound(enabled)
        try:
            self.app.settings.geiger_sound = enabled
            from ..config import save_settings
            save_settings(self.app.paths, self.app.settings)
        except Exception:
            pass
        if self.session.sound:
            self.app.toast("Geiger clicks on")
        elif self.session.geiger.error:
            self.app.toast(self.session.geiger.error[:60])
        else:
            self.app.toast("Geiger clicks off")
        self.app.invalidate()

    def _calibrate(self, text: str) -> None:
        try:
            self.session.calibrate(float(text))
        except (ValueError, wififinder.FinderError) as exc:
            self.app.toast(str(exc))
            return
        self.app.toast("range calibrated")

    def _stop(self) -> None:
        if self.session is not None:
            self.session.stop()
        self.app.toast("hunt stopped")
        self.app.back()

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        if self.session is None:
            draw_bottom_bar(c, self)
            return
        snap = self.session.snapshot()
        x0, x1 = theme.PAD, theme.WIDTH - theme.PAD
        y0, y1 = theme.TOP_H + 2, theme.CONTENT_BOTTOM - 2
        c.rect((x0, y0, x1, y1), fill=theme.BG)
        target = snap.get("target") or {}
        hide = _hide_target(self.app) and bool(target)
        header = "TARGET LOCKED" if hide else (target.get("ssid") or "no target")
        mon_iface = snap.get("monitor_iface")
        badge = (f"MON {snap.get('monitor_pps', 0):.0f}/s" if mon_iface
                 else "LIVE")
        c.text((x0, y0), "WI-FI RADAR", 10, theme.ACCENT, bold=True)
        c.text((x0 + 90, y0), c.fit(header, x1 - x0 - 150, 8), 8, theme.TEXT_DIM)
        c.text((x1, y0), badge, 9, theme.ACID, anchor="ra", bold=True)
        c.rect((x0, y0 + 14, x1, y0 + 14), fill=theme.LINE_SOFT)
        self._gauge(c, snap, x0 + 82, y1 - 26, 52)
        self._telemetry(c, snap, x0 + 180, y0 + 18, x1 - 4, y1)
        draw_bottom_bar(c, self)

    def _gauge(self, c: Canvas, snap: dict, cx: int, cy: int, radius: int) -> None:
        rssi = snap.get("rssi")
        value = -95 if rssi is None else max(-95, min(-25, float(rssi)))
        fraction = (value + 95) / 70.0
        start, end = 135, 405
        for index in range(30):
            a0 = math.radians(start + (end - start) * index / 30)
            a1 = math.radians(start + (end - start) * (index + 1) / 30)
            colour = (theme.RED if index < 10 else
                      theme.AMBER if index < 20 else theme.ACID)
            c.line((cx + math.cos(a0) * radius, cy + math.sin(a0) * radius,
                    cx + math.cos(a1) * radius, cy + math.sin(a1) * radius),
                   fill=colour, width=4)
        needle = math.radians(start + (end - start) * fraction)
        c.line((cx, cy, cx + math.cos(needle) * (radius - 2),
                cy + math.sin(needle) * (radius - 2)), fill=theme.TEXT,
               width=2)
        c.draw.ellipse((cx - 4, cy - 4, cx + 4, cy + 4), fill=theme.TEXT)
        c.text((cx, cy - 18), f"{rssi if rssi is not None else '--'}", 18,
               theme.ACID if fraction > 0.65 else theme.AMBER
               if fraction > 0.35 else theme.RED, anchor="mm", bold=True)
        c.text((cx, cy - 3), "dBm", 8, theme.TEXT_FAINT, anchor="mm")
        dist = snap.get("distance")
        c.text((cx, cy + 12), f"~{dist:.1f}m" if dist is not None else "range --",
               10, theme.TEXT_DIM, anchor="mm")

    def _telemetry(self, c: Canvas, snap: dict, x: int, y: int, right: int,
                   bottom: int) -> None:
        target = snap.get("target") or {}
        hide = _hide_target(self.app) and bool(target)
        name = "LOCKED" if hide else (target.get("ssid") or "no target")
        bssid = "bssid hidden" if hide else (target.get("bssid") or "no BSSID")
        c.text((x, y), "TARGET", 8, theme.TEXT_FAINT, bold=True)
        c.text((x, y + 10), c.fit(name, right - x, 10), 10, theme.TEXT, bold=True)
        c.text((x, y + 24), c.fit(bssid, right - x, 7), 7, theme.TEXT_FAINT, mono=True)
        c.text((x, y + 34), f"ch {target.get('channel') or '--'} · "
                            f"{target.get('security') or '--'} · "
                            f"n{snap.get('path_loss', 2.0):.1f}", 7,
               theme.TEXT_FAINT)
        trend = snap.get("trend", "steady")
        colour = theme.ACID if trend == "hotter" else theme.RED if trend == "colder" else theme.TEXT_DIM
        label = trend.upper()
        c.text((x, y + 48), label, 11, colour, bold=True)
        if trend != "steady":
            change = snap.get("delta")
            if change is not None:
                offset = c.text_width(label, 11, True) + 6
                c.text((x + offset, y + 51), f"{change:+.1f} dB", 8,
                       theme.TEXT_FAINT, mono=True)
        c.text((x, y + 62), f"PEAK {snap.get('peak') if snap.get('peak') is not None else '--'} dBm",
               7, theme.TEXT_FAINT, mono=True)
        uncertainty = snap.get("uncertainty")
        jitter = snap.get("jitter")
        band = (f"±{uncertainty:.1f}m · ±{jitter:.1f}dB"
                if uncertainty is not None else "±--")
        c.text((x, y + 72), band, 7, theme.TEXT_FAINT, mono=True)
        if snap.get("sound"):
            rate = snap.get("clicks", 0)
            colour = theme.ACID if snap.get("geiger_running") else theme.AMBER
            c.text((x, y + 82), f"CLICKS {rate}/min", 7, colour, mono=True)
        else:
            c.text((x, y + 82), "CLICKS off", 7, theme.TEXT_FAINT, mono=True)
        self._spark(c, snap, x, y + 96, right, y + 110)

    def _spark(self, c: Canvas, snap: dict, x: int, y: int, right: int,
               base: int) -> None:
        values = [row.get("rssi", -90) for row in snap.get("samples", [])][-40:]
        if len(values) < 2:
            return
        c.text((x, y - 8), "RSSI HISTORY", 7, theme.TEXT_FAINT)
        step = max(1, (right - x) / len(values))
        lo, hi = -90.0, -30.0
        for index, value in enumerate(values):
            norm = max(0.0, min(1.0, (float(value) - lo) / (hi - lo)))
            xx = int(x + index * step)
            yy = int(base - norm * (base - y))
            c.line((xx, base, xx, yy), fill=theme.ACCENT_DIM)
