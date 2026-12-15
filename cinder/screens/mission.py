"""Mission Control: one live view of GPS, radios, queue and health."""

from __future__ import annotations

import time

from .. import theme
from ..hardware import health, power, radio, system, upload_queue, wardrive
from ..ui.canvas import Canvas
from ..ui.widgets import draw_bottom_bar, draw_top_bar
from .base import Screen


class MissionControlScreen(Screen):
    title = "Mission Control"
    breadcrumb = "Field / Mission Control"
    arrow_aliases = False

    def __init__(self, app):
        super().__init__(app)
        self.reader = None
        self._last = 0.0
        self._adapter_at = 0.0
        self._adapters: list[dict] = []
        self._boot_at = time.monotonic()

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
        return [("g", "GPS"), ("a", "Adapters"), ("q", "Queue"),
                ("n", "Nightrider")]

    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.app.back()
            return True
        if event.key == "g":
            from .gps import GpsScreen
            self.app.push(GpsScreen(self.app))
            return True
        if event.key == "a":
            from .adapters import AdapterScreen
            self.app.push(AdapterScreen(self.app))
            return True
        if event.key == "q":
            from .upload_queue import UploadQueueScreen
            self.app.push(UploadQueueScreen(self.app))
            return True
        if event.key == "n":
            from .nightrider import NightriderScreen
            self.app.push(NightriderScreen(self.app))
            return True
        if event.key == "h":
            from .health import HealthScreen
            self.app.push(HealthScreen(self.app))
            return True
        if event.key == "r":
            self._adapter_at = 0.0
            self.app.toast("mission control refreshed")
            self.app.invalidate()
            return True
        return False

    def on_tick(self, now: float) -> bool:
        if now - self._last < 1.0:
            return False
        self._last = now
        return True

    def _row(self, c: Canvas, y: int, label: str, value: str,
             colour=None) -> None:
        c.text((theme.PAD, y), label, 8, theme.TEXT_FAINT, bold=True)
        c.text((theme.PAD + 70, y), c.fit(value, theme.WIDTH - theme.PAD * 2 - 70, 9),
               9, colour or theme.TEXT)

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        self._sync_reader()
        now = time.monotonic()
        if now - self._adapter_at > 5.0:
            try:
                self._adapters = radio.interface_rows()
            except Exception:
                self._adapters = []
            self._adapter_at = now
        diag = self.reader.diagnostics() if self.reader is not None else {}
        source = getattr(self.app.settings, "gps_source", "auto")
        devices = wardrive.serial_gps_devices()
        identity = wardrive.gps_device_identity(devices[0]) if devices else {}
        device = str(diag.get("device") or identity.get("device") or "")
        driver = str(diag.get("driver") or "")
        bps = diag.get("bps")
        mode = int(diag.get("mode") or 0)
        sats = int(diag.get("satellites") or 0)
        antenna = wardrive.antenna_label(str(diag.get("antenna") or ""))
        fix = mode >= 2 and diag.get("lat") is not None
        c.text((theme.PAD, theme.CONTENT_TOP + 2), "MISSION CONTROL", 13,
               theme.ACCENT, bold=True)
        c.text((theme.WIDTH - theme.PAD, theme.CONTENT_TOP + 5),
               time.strftime("%H:%M:%S"), 8, theme.TEXT_DIM, anchor="ra")
        y = theme.CONTENT_TOP + 20

        if fix:
            gps_line = f"LOCK · {sats} SAT · {source}"
            gps_colour = theme.ACID
        elif device:
            gps_line = f"SEARCH {wardrive.gpsd_uptime_seconds()}s · {sats} SAT"
            if antenna:
                gps_line += f" · {antenna}"
            gps_line += f" · {source}"
            gps_colour = theme.AMBER
        elif source == "phone":
            gps_line = "phone GPS only · press q in Nightrider"
            gps_colour = theme.TEXT_DIM
        else:
            gps_line = "NO RECEIVER · plug USB GPS"
            gps_colour = theme.RED
        self._row(c, y, "GPS", gps_line, gps_colour)
        y += 13

        receiver = "none"
        if device:
            receiver = device
            if driver:
                receiver += " · " + driver
            if bps:
                receiver += f" · {bps}"
            if identity.get("by_id"):
                receiver += " · by-id"
        self._row(c, y, "RECEIVER", receiver,
                  theme.ACID if device else theme.TEXT_FAINT)
        y += 13

        default = next((row.get("name") for row in self._adapters
                        if row.get("default")), "-")
        monitors = sum(1 for row in self._adapters if row.get("monitor"))
        self._row(c, y, "WI-FI",
                  f"{len(self._adapters)} iface · {monitors} monitor · "
                  f"default {default}", theme.TEXT)
        y += 13

        session = getattr(self.app, "nightrider_session", None)
        running = bool(session is not None and getattr(session, "running", False))
        if running:
            try:
                stats = session.status()
            except Exception:
                stats = {}
            file_name = str(stats.get("file") or "")
            if stats.get("waiting_for_fix") or not file_name:
                nr = f"WAITING FOR GPS FIX · {stats.get('wifi', 0)} AP"
                nr_colour = theme.AMBER
            else:
                mode = "mon" if stats.get("wifi_mode") == "monitor" else "scan"
                nr = f"LIVE {stats.get('rows', 0)} rows · {mode} · {file_name}"
                nr_colour = theme.ACID
        else:
            nr = "idle"
            nr_colour = theme.TEXT_DIM
        self._row(c, y, "NIGHTRIDER", nr, nr_colour)
        y += 13

        scanner = getattr(self.app, "recon_scanner", None)
        recon_running = bool(scanner is not None and getattr(scanner, "running", False))
        recon_text = "stopped"
        if recon_running:
            recon_text = "running · " + str(getattr(scanner, "mode", "recon"))
        self._row(c, y, "RECON", recon_text,
                  theme.ACID if recon_running else theme.TEXT_DIM)
        y += 13

        pwn = getattr(self.app, "pwnagotchi", None)
        pwn_running = bool(pwn is not None and getattr(pwn, "running", False))
        pwn_text = "off"
        if pwn_running:
            try:
                handshakes = len(pwn.handshake_files())
            except Exception:
                handshakes = 0
            pwn_text = f"ARMED · {handshakes} handshakes"
        self._row(c, y, "PWNAGOTCHI", pwn_text,
                  theme.ACID if pwn_running else theme.TEXT_DIM)
        y += 13

        queued = upload_queue.pending_count(self.app.paths)
        last_upload = ""
        for item in self.app.activity.recent(20):
            if item.kind in ("nightrider", "wardrive") and item.message == "upload":
                last_upload = item.detail
                break
        if queued:
            upload_text = f"{queued} queued · waiting for internet"
            upload_colour = theme.AMBER
        elif last_upload:
            upload_text = "last: " + last_upload
            upload_colour = theme.TEXT_DIM
        else:
            upload_text = "no queued uploads"
            upload_colour = theme.TEXT_DIM
        self._row(c, y, "UPLOADS", upload_text, upload_colour)
        y += 13

        temp = system.temperature_c()
        battery = next((b for b in power.batteries() if b.present), None)
        disk = health.disk_usage()
        health_text = []
        health_text.append(f"{temp:.0f}C" if temp is not None else "temp ?")
        health_text.append(f"{battery.capacity}%" if battery and battery.capacity is not None else "batt ?")
        health_text.append(f"{disk['free'] // (1024**3)}GB free")
        self._row(c, y, "HEALTH", " · ".join(health_text), theme.TEXT_DIM)
        draw_bottom_bar(c, self, f"src {source}")
