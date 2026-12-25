"""WiGLE wardriving screens."""

from __future__ import annotations

from .. import theme
from ..hardware import upload_queue, wardrive
from ..ui.canvas import Canvas
from ..ui.widgets import MenuItem, draw_bottom_bar, draw_top_bar
from .base import ListScreen, Screen, TextScreen
from .run import run_job_output
from .wardrive_files import WardriveFilesScreen


def _session(app):
    return getattr(app, "wardrive_session", None)


class WardriveScreen(ListScreen):
    title = "Wardrive"
    breadcrumb = "Recon / Wardrive"
    subtitle = "WiGLE CSV, Cap GPS or phone GPS, and WiGLE upload."

    def __init__(self, app):
        super().__init__(app)
        self._last = 0.0

    def on_enter(self) -> None:
        self._build()

    def _build(self) -> None:
        session = _session(self.app)
        running = bool(session and session.running)
        scanner = getattr(self.app, "recon_scanner", None)
        recon_ok = scanner is not None and scanner.running
        files = wardrive.files(self.app.paths)
        if running and session:
            status = session.status()
            gps = session.gps.status()
            items = [
                MenuItem("Recording", f"{status['records']} rows / "
                         f"{status['networks']} networks", status="available",
                         icon="wifi", meta={"active": True}),
                MenuItem("GPS", gps, status="available", icon="net"),
                MenuItem("Phone GPS QR", "scan to hand off location",
                         status="available", icon="ir"),
                MenuItem("WiGLE keys / upload UI", "open web UI",
                         status="available", icon="net"),
                MenuItem("Upload latest", "WiGLE + WDGWars", status="available",
                         icon="net", meta={"active": True}),
                MenuItem("Stop wardriving", status["file"] or "-",
                         status="available", icon="power"),
                MenuItem("Wardrive files", f"{len(files)} CSV · manage", status="available", icon="logs"),
            ]
        else:
            items = [
                MenuItem("Start wardriving", "Recon must be running",
                         status="available" if recon_ok else "unavailable",
                         enabled=recon_ok, reason="start Recon live capture first",
                         icon="wifi", meta={"active": True}),
                MenuItem("Phone GPS QR", "available while recording",
                         status="unavailable", enabled=False,
                         reason="start wardriving first", icon="ir"),
                MenuItem("WiGLE keys / upload UI", "available while recording",
                         status="unavailable", enabled=False,
                         reason="start wardriving first", icon="net"),
                MenuItem("Upload latest", f"{len(files)} CSV" if files else "no CSV",
                         status="available" if files else "unavailable",
                         enabled=bool(files), reason="no wardrive CSV yet", icon="net",
                         meta={"active": True}),
                MenuItem("Wardrive files", f"{len(files)} CSV · manage", status="available", icon="logs"),
                MenuItem("How wardriving works", "WiGLE CSV v1.6", status="available",
                         icon="help"),
            ]
        self.set_items(items, keep=True)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_tick(self, now: float) -> bool:
        if super().on_tick(now):
            return True
        if _session(self.app) is not None and now - self._last >= 2.0:
            self._last = now
            self._build()
            return True
        return False

    def on_activate(self, item: MenuItem) -> None:
        session = _session(self.app)
        if item.label == "Start wardriving":
            scanner = getattr(self.app, "recon_scanner", None)
            if scanner is None or not scanner.running:
                self.app.toast("start Recon live capture first")
                return
            self.app.require_active(
                "", "Start WiGLE wardriving. It opens a local HTTPS page for "
                    "WiGLE API keys and phone GPS, records AP observations to a "
                    "local WiGLE CSV while Recon runs, and never uploads without "
                    "a separate confirmation.", self._start)
        elif item.label == "Stop wardriving":
            file_name = ""
            if session is not None:
                try:
                    file_name = str(session.status().get("file") or "")
                except Exception:  # noqa: BLE001 - stop must still work
                    file_name = ""
                session.stop()
            self.app.wardrive_session = None
            auto = upload_queue.auto_queue_on_stop(
                self.app.paths, file_name, self.app.settings, self.app.log)
            message = "wardriving stopped"
            if auto != "disabled":
                message += " · auto-upload " + auto
            self.app.toast(message[:64])
            self._build()
        elif item.label == "Phone GPS QR":
            if session and session.web:
                self.app.push(WardriveQRCodeScreen(
                    self.app, "Phone GPS", session.web.gps_url(),
                    "Scan with a phone, allow location, and keep the page open."))
        elif item.label == "WiGLE keys / upload UI":
            if session and session.web:
                self.app.push(WardriveQRCodeScreen(
                    self.app, "WiGLE keys", session.web.keys_url(),
                    "Scan or open this HTTPS page to save API keys and upload."))
        elif item.label == "Upload latest":
            self.app.require_active(
                "", "Upload the latest wardrive CSV to api.wigle.net. This sends "
                    "your SSID/BSSID/GPS observations to WiGLE using the saved "
                    "API key.", self._upload)
        elif item.label == "Wardrive files":
            self.app.push(WardriveFilesScreen(
                self.app, breadcrumb="Recon / Wardrive / Files"))
        elif item.label == "How wardriving works":
            self.app.push(TextScreen(self.app, "Wardriving", [
                "# WiGLE wardriving",
                "Recon captures APs; each observation is",
                "written as a WiGLE CSV v1.6 row with the",
                "current latitude, longitude, altitude and",
                "accuracy.",
                "",
                "GPS comes from gpsd (Cap LoRa-1262 GPS on",
                "/dev/serial0) or the phone page over HTTPS.",
                "",
                "API keys live at:",
                f"  {wardrive.credentials_path(self.app.paths)}",
                "",
                "Uploads go to api.wigle.net/api/v2/file/upload",
                "with your API name/token. Nothing uploads",
                "without a separate confirmation.",
            ], "Wardrive / Help"))

    def _start(self) -> None:
        scanner = getattr(self.app, "recon_scanner", None)
        if scanner is None:
            self.app.toast("start Recon live capture first")
            return
        session = wardrive.WardriveSession(self.app.paths, scanner)
        if not session.start():
            self.app.toast(f"wardrive failed: {session.error}")
            return
        self.app.wardrive_session = session
        self.app.toast("wardriving started")
        self._build()

    def _upload_target(self):
        target = wardrive.latest_file(self.app.paths)
        if target is None:
            self.app.toast("no wardrive CSV to upload")
            return None
        session = _session(self.app)
        if session is not None and session.running:
            active = str(session.status().get("file") or "")
            if target.name == active:
                self.app.toast("stop wardriving before uploading the active file")
                return None
        return target

    def _upload(self) -> None:
        target = self._upload_target()
        if target is None:
            return
        keys = wardrive.upload_key_status(self.app.paths)
        if not keys["wigle"] and not keys["wdgwars"]:
            self.app.toast("set WiGLE + WDGWars keys in web UI")
            return
        body = (
            f"Upload {target.name} to WiGLE and WDGWars using the saved API "
            "keys. This sends your SSID/BSSID/GPS observations to the "
            "selected services.")
        missing = [name for name, ready in (("WiGLE", keys["wigle"]),
                                            ("WDGWars", keys["wdgwars"]))
                   if not ready]
        if missing:
            body += ("\n\n" + missing[0] + " has no key saved, so only the "
                     "other service will receive this file.")
        self.app.require_active("", body, lambda: self._do_upload(target),
                                confirm_label="Upload")

    def _do_upload(self, target=None) -> None:
        target = target or self._upload_target()
        if target is None:
            return
        keys = wardrive.upload_key_status(self.app.paths)

        size = target.stat().st_size
        max_time = wardrive.upload_max_time(size)
        timeout = wardrive.upload_job_timeout(size)

        def work(job):
            job.log(f"+ upload {target.name} ({size} bytes)")
            job.log(f"+ WiGLE {'key set' if keys['wigle'] else 'key missing'} · "
                    f"WDGWars {'key set' if keys['wdgwars'] else 'key missing'}")
            job.log(f"+ {size / (1024 * 1024):.1f} MB · up to {max_time}s per "
                    "service · live curl progress")
            job.log("+ connecting to WiGLE / WDGWars...")
            job.progress(0.0, "connecting...")
            ok, message = wardrive.upload_both(self.app.paths, target, job)
            if upload_queue.record_upload(self.app.paths, target, ok, message):
                message += "\nQueued for retry when online."
                job.log("! queued for retry when online")
            self.app.log.event(
                "wardrive", "upload", file=target.name, ok=ok,
                detail=str(message)[:160])
            job.log(("+ " if ok else "! ") + "upload finished")
            job.progress(1.0, "done")
            return ok, message

        def done(job):
            if job.error:
                self.app.toast("upload failed: " + job.error[:40])
                return
            result = job.result or (False, "")
            ok, message = result if isinstance(result, tuple) else (bool(result), "")
            parts = [line.split(" — ", 1)[0]
                     for line in str(message).splitlines() if line.strip()]
            summary = " · ".join(parts) or ("upload OK" if ok else "upload failed")
            self.app.toast(summary[:64])

        run_job_output(self.app, f"Upload {target.name}", work,
                       "Wardrive / Upload", timeout=timeout, on_done=done)


class WardriveQRCodeScreen(Screen):
    breadcrumb = "Field / Wardrive / QR"

    def __init__(self, app, title: str, url: str, hint: str = ""):
        super().__init__(app)
        self.title = title
        self.subtitle = hint
        self.url = url
        self.qr = wardrive.qr_matrix(url)

    def hints(self):
        return [("esc", "Back")]

    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.app.back()
            return True
        return False

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        self.draw_header(c)
        x0, y0, x1, y1 = self.body_rect()
        if not self.qr:
            c.text((x0, y0 + 10), "qrcode module unavailable", theme.SMALL_FONT,
                   theme.RED)
        else:
            size = len(self.qr)
            box = min(x1 - x0, y1 - y0 - 18)
            scale = max(1, box // (size + 2))
            side = (size + 2) * scale
            bx = x0 + (x1 - x0 - side) // 2
            by = y0 + (y1 - y0 - side - 12) // 2
            c.rect((bx, by, bx + side, by + side), fill=(255, 255, 255))
            ox, oy = bx + scale, by + scale
            for row, values in enumerate(self.qr):
                for col, black in enumerate(values):
                    if black:
                        px, py = ox + col * scale, oy + row * scale
                        c.rect((px, py, px + scale - 1, py + scale - 1),
                               fill=(0, 0, 0))
        c.text((x0, y1 - 4), c.fit(self.url, x1 - x0, 7), 7,
               theme.TEXT_FAINT, anchor="lm")
        draw_bottom_bar(c, self)

