"""GPS receiver diagnostics, search timer and NMEA monitor."""

from __future__ import annotations

import subprocess

from .. import theme
from ..hardware import apps, cappower, wardrive
from ..ui.canvas import Canvas
from ..ui.widgets import draw_bottom_bar, draw_top_bar
from .base import Screen, TextScreen


def _format_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes, secs = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {secs:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


class GpsScreen(Screen):
    title = "GPS"
    breadcrumb = "Field / GPS"
    arrow_aliases = False

    def __init__(self, app):
        super().__init__(app)
        self.reader: wardrive.GpsReader | None = None
        self._last = 0.0
        self._message = ""

    def on_enter(self) -> None:
        self._sync_reader()

    def on_removed(self) -> None:
        if self.reader is not None:
            self.reader.stop_diagnostics()

    def _sync_reader(self) -> None:
        source = wardrive.GpsReader.normalize_source(
            getattr(self.app.settings, "gps_source", "auto"))
        if self.reader is None or self.reader.source != source:
            if self.reader is not None:
                self.reader.stop_diagnostics()
            self.reader = wardrive.GpsReader(source=source)
            self.reader.start_diagnostics()

    def hints(self):
        return [("r", "Restart"), ("g", "Source"), ("o", "Stock app"),
                ("esc", "Back")]

    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.app.back()
            return True
        if event.key == "o":
            apps.launch(self.app, "GPS")
            return True
        if event.key == "r":
            source = getattr(self.app.settings, "gps_source", "auto")
            ok, message = wardrive.set_gps_source(
                self.app.paths, self.app.settings, source, restart=True)
            self._message = message
            self.app.toast(message[:64])
            self.app.invalidate()
            return True
        if event.key == "g":
            self._cycle_source()
            return True
        if event.key == "n":
            self.app.push(GpsNmeaScreen(self.app))
            return True
        if event.key == "f":
            settings = self.app.settings
            settings.wardrive_wait_fix = not getattr(
                settings, "wardrive_wait_fix", True)
            try:
                from ..config import save_settings
                save_settings(self.app.paths, settings)
            except OSError:
                pass
            self.app.toast("Wardrive start on fix " +
                           ("on" if settings.wardrive_wait_fix else "off"))
            self.app.invalidate()
            return True
        if event.key == "a":
            settings = self.app.settings
            settings.wardrive_auto_gpsd = not getattr(
                settings, "wardrive_auto_gpsd", True)
            try:
                from ..config import save_settings
                save_settings(self.app.paths, settings)
            except OSError:
                pass
            self.app.toast("Auto-start gpsd " +
                           ("on" if settings.wardrive_auto_gpsd else "off"))
            self.app.invalidate()
            return True
        return False

    def _cycle_source(self) -> None:
        order = ("auto", "phone", "cap", "dongle")
        current = getattr(self.app.settings, "gps_source", "auto")
        try:
            start = order.index(current)
        except ValueError:
            start = 0
        skipped = []
        value = "auto"
        for step in range(1, len(order) + 1):
            candidate = order[(start + step) % len(order)]
            if candidate == "cap" and not wardrive.cap_gps_present():
                skipped.append("cap")
                continue
            if candidate == "dongle" and not wardrive.serial_gps_devices():
                skipped.append("dongle")
                continue
            value = candidate
            break
        ok, message = wardrive.set_gps_source(
            self.app.paths, self.app.settings, value)
        if skipped:
            message += " · skipped " + "/".join(skipped)
        self._message = message
        self._sync_reader()
        self.app.toast(message[:64])
        self.app.invalidate()

    def on_tick(self, now: float) -> bool:
        if now - self._last < 1.0:
            return False
        self._last = now
        return True

    def _row(self, c: Canvas, y: int, label: str, value: str, colour=None) -> None:
        c.text((theme.PAD, y), label, 8, theme.TEXT_FAINT, bold=True)
        c.text((theme.PAD + 62, y), c.fit(value, theme.WIDTH - theme.PAD * 2 - 62, 9),
               9, colour or theme.TEXT)

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        self._sync_reader()
        diag = self.reader.diagnostics() if self.reader is not None else {}
        source = getattr(self.app.settings, "gps_source", "auto")
        devices = wardrive.serial_gps_details()
        identity = devices[0] if devices else {}
        device = str(diag.get("device") or identity.get("device") or "")
        if not device and source in ("auto", "cap"):
            # Before the diagnostics thread's first pass, show the receiver
            # already named on gpsd's command line (e.g. /dev/ttyS0).
            for path in wardrive.gpsd_device_paths():
                if "ttyS" in path or "serial" in path:
                    device = path
                    break
        by_id = str(identity.get("by_id") or "")
        driver = str(diag.get("driver") or "")
        bps = diag.get("bps")
        c.text((theme.PAD, theme.CONTENT_TOP + 2), "GPS DIAGNOSTICS", 13,
               theme.ACCENT, bold=True)
        c.text((theme.WIDTH - theme.PAD, theme.CONTENT_TOP + 5),
               f"source {source}", 8, theme.TEXT_DIM, anchor="ra")
        y = theme.CONTENT_TOP + 20
        power = cappower.cap_power_status()
        power_on = bool(power.get("on"))
        receiver = "no USB/cap GPS detected"
        if device:
            receiver = device
            if driver:
                receiver += " · " + driver
            if bps:
                receiver += f" · {bps}"
            if by_id:
                receiver += " · by-id"
            if power_on:
                receiver += " · cap pwr on"
            colour = theme.ACID
        elif source == "phone":
            receiver = "phone GPS only (open QR page)"
            colour = theme.TEXT_DIM
        else:
            if power.get("available") and not power_on:
                receiver = "cap power off · press r to restart"
            colour = theme.AMBER
        self._row(c, y, "RECEIVER", receiver, colour)
        y += 13

        mode = int(diag.get("mode") or 0)
        lat = diag.get("lat")
        lon = diag.get("lon")
        fresh = mode >= 2 and lat is not None and lon is not None
        up = wardrive.gpsd_uptime_seconds()
        if fresh:
            age = self.reader.age() if self.reader is not None else None
            age_text = f" · {int(age)}s" if age is not None else ""
            fix_text = f"LOCK · {float(lat):.5f}, {float(lon):.5f}{age_text}"
            fix_colour = theme.ACID
        elif device or source == "phone":
            fix_text = f"SEARCHING · {_format_duration(up) if device else 'phone page'}"
            fix_colour = theme.AMBER
        else:
            fix_text = "NO RECEIVER"
            fix_colour = theme.RED
        self._row(c, y, "FIX", fix_text, fix_colour)
        y += 13

        sats = int(diag.get("satellites") or 0)
        used = int(diag.get("used") or 0)
        consts = diag.get("constellations") or {}
        const_text = " ".join(f"{name}:{count}" for name, count in consts.items())
        sat_text = f"{sats} in view · {used} used"
        if const_text:
            sat_text += " · " + const_text
        self._row(c, y, "SATELLITES", sat_text,
                  theme.ACID if used else theme.TEXT_DIM)
        y += 13

        antenna = str(diag.get("antenna") or "")
        ant_label = wardrive.antenna_label(antenna)
        if antenna.upper() == "OPEN":
            ant_text = f"{ant_label} (internal patch)"
            ant_colour = theme.ACID
        elif antenna.upper() == "OK":
            ant_text = f"{ant_label} (active external)"
            ant_colour = theme.ACID
        elif antenna.upper() == "SHORT":
            ant_text = f"{ant_label} (check antenna)"
            ant_colour = theme.RED
        else:
            ant_text = ant_label or "not reported"
            ant_colour = theme.TEXT_DIM
        self._row(c, y, "ANTENNA", ant_text, ant_colour)
        y += 13

        alt = diag.get("alt")
        speed = diag.get("speed")
        track = diag.get("track")
        if fresh:
            position = f"alt {alt or 0:.0f}m"
            if speed is not None:
                position += f" · {speed * 3.6:.1f} km/h"
            if track is not None:
                position += f" · trk {track:.0f}°"
        elif alt is not None or speed is not None:
            position = f"alt {alt or 0:.0f}m · spd {speed or 0:.1f}m/s"
        else:
            position = "no position yet"
        self._row(c, y, "POSITION", position, theme.TEXT_DIM)
        y += 13

        wait_fix = bool(getattr(self.app.settings, "wardrive_wait_fix", True))
        auto_gpsd = bool(getattr(self.app.settings, "wardrive_auto_gpsd", True))
        self._row(c, y, "SETTINGS",
                  f"start-on-fix {'on' if wait_fix else 'off'} · "
                  f"auto-gpsd {'on' if auto_gpsd else 'off'}", theme.TEXT_DIM)
        y += 13

        if device and not fresh:
            if sats == 0:
                guide = ("Receiver connected; clear sky needed "
                         "(cold fix can take 15-30 min).")
            else:
                guide = f"{sats} satellites visible; still acquiring a fix."
            c.text((theme.PAD, y), c.fit(guide, theme.WIDTH - theme.PAD * 2, 8),
                   8, theme.AMBER)
        elif fresh:
            c.text((theme.PAD, y), "Fix is fresh; wardrive rows can be recorded.",
                   8, theme.ACID)
        else:
            c.text((theme.PAD, y),
                   "Cap GPS: press r · USB dongle: press g for source.",
                   8, theme.TEXT_FAINT)
        draw_bottom_bar(c, self, f"src {source}")


class GpsNmeaScreen(TextScreen):
    title = "GPS / NMEA"
    breadcrumb = "Field / GPS / NMEA"

    def __init__(self, app):
        super().__init__(app, "GPS / NMEA", [], "Field / GPS / NMEA")
        self.loading = False
        self.job = None

    def on_enter(self) -> None:
        self.reload()

    def on_removed(self) -> None:
        if self.job is not None and not self.job.done:
            try:
                self.job.cancel()
            except Exception:
                pass
        self.job = None

    def hints(self):
        return [("r", "Refresh"), ("up/down", "Scroll"), ("esc", "Back")]

    def on_key(self, event) -> bool:
        if event.key == "r" and not event.ctrl:
            self.reload()
            return True
        return super().on_key(event)

    def reload(self) -> None:
        if self.loading:
            return
        self.loading = True

        def work(job):
            source = wardrive.GpsReader.normalize_source(
                getattr(self.app.settings, "gps_source", "auto"))
            if source in ("auto", "cap", "dongle") and not wardrive.gpsd_running():
                wardrive.ensure_gpsd(restart=False, source=source)
            job.log("$ timeout 2 gpspipe -r")
            try:
                result = subprocess.run(
                    ["timeout", "2", "gpspipe", "-r"],
                    capture_output=True, text=True, timeout=4, check=False)
                lines = (result.stdout or "").splitlines()
            except (OSError, subprocess.SubprocessError) as exc:
                lines = [f"!{exc}"]
            if not lines:
                lines = ["!no NMEA data (is gpsd running?)"]
            return lines

        self.job = self.app.start_job("NMEA read", work, timeout=8)
        self.set_lines(["reading NMEA for 2 seconds..."])
        self.app.invalidate()

    def on_tick(self, now: float) -> bool:
        if self.job is not None and self.job.done:
            job, self.job = self.job, None
            self.loading = False
            if job.error:
                lines = [f"!{job.error}"]
            else:
                lines = job.result if isinstance(job.result, list) else []
            self.follow = False
            self.set_lines(lines)
            self.top = 0
            self.app.invalidate()
            return True
        return False
