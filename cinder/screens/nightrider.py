"""Nightrider: live Wi-Fi + BLE wardriving dashboard."""

from __future__ import annotations

import datetime as dt
import time

from .. import theme
from ..hardware import nightrider, upload_queue, wardrive
from ..ui.canvas import Canvas
from ..ui.widgets import MenuItem, draw_bottom_bar, draw_top_bar
from .base import ListScreen, Screen, TextScreen
from .run import run_job_output
from .wardrive import WardriveQRCodeScreen

_HELP = """# Nightrider

Wi-Fi + BLE wardriving with phone GPS.

## Start

Press s. Cinder starts a Wi-Fi scan,
a BLE scan, the local HTTPS page and
a WiGLE CSV.

## Wi-Fi mode

With a monitor-capable USB adapter,
Nightrider passively captures beacons,
hidden SSIDs, assoc/data frames,
clients and probes while hopping
channels. Without one it falls back
to a managed iw scan.

## Phone GPS

Press q and scan the QR code.
Tap START GPS, allow location and
keep the page open and awake. A
stale or backgrounded tab is
ignored, so observations are never
tagged with an old position.

## GPS source

Press g to cycle Auto / Phone /
LoRa cap / USB dongle. Auto uses
the phone while fresh, then gpsd.
The LoRa cap uses its ttyS0 GPS.
The USB dongle uses gpsd on its
CH340; the Glytch/Pager LC86 mod
is this type. Press r to restart
gpsd on the selected source after
plugging it in. LC86L is 9600,
LC86G is 115200; gpsd autobauds.

## Web UI and keys

Press w for the Cinder web UI:
enter WiGLE and WDGWars API
keys, then upload. The same page
links to the Nightrider live
dashboard and phone GPS page.

## Files and queue

Press f on the dashboard to pick a
saved CSV. Enter uploads it to
WiGLE + WDGWars; d deletes it. The
active recording file is protected.
Press l for the upload queue. A
failed upload with rows is queued
and retried when internet returns.

CSV files live under:
  /var/lib/cinder/wardrive
Uploads need your own WiGLE and
WDGWars keys and a separate confirm.

Only record where you are allowed
to be. A wardrive stores MAC
addresses and your location history.
"""


def _upload_result(job):
    result = job.result or (False, "")
    return result if isinstance(result, tuple) else (bool(result), "")


def _upload_summary(ok: bool, message: str) -> str:
    parts = [line.split(" — ", 1)[0]
             for line in str(message).splitlines() if line.strip()]
    return " · ".join(parts) or ("upload OK" if ok else "upload failed")


class NightriderScreen(Screen):
    title = "Nightrider"
    breadcrumb = "Field / Wardrive"
    arrow_aliases = False
    subtitle = "Wi-Fi + BLE wardrive · phone GPS · WiGLE CSV"

    def __init__(self, app):
        super().__init__(app)
        self.session = getattr(app, "nightrider_session", None)
        self._last = 0.0
        self._last_running = None
        self._stopping = False

    def on_enter(self) -> None:
        self.session = getattr(self.app, "nightrider_session", None)
        self._last_running = (self.session.running
                              if self.session is not None else False)
        self.app.invalidate()

    def on_tick(self, now: float) -> bool:
        if self.session is None:
            return False
        running = bool(self.session.running)
        if running != self._last_running:
            self._last_running = running
            self._last = now
            return True
        if not running:
            return False
        if now - self._last < 1.0:
            return False
        self._last = now
        return True

    def hints(self):
        start = "Stop" if (self.session is not None
                           and self.session.running) else "Start"
        return [("s", start), ("q", "QR"), ("w", "Web"), ("esc", "Back")]

    def on_key(self, event) -> bool:
        key = event.key
        if key == "esc":
            self.app.back()
            return True
        if key in ("s", "enter", " "):
            self._toggle()
            return True
        if key == "q":
            self._qr()
            return True
        if key == "w":
            self._web()
            return True
        if key == "u":
            self._upload()
            return True
        if key == "f":
            self._files()
            return True
        if key == "l":
            from .upload_queue import UploadQueueScreen
            self.app.push(UploadQueueScreen(self.app))
            return True
        if key == "g":
            self._cycle_gps()
            return True
        if key == "r":
            self._reconnect_gps()
            return True
        if key in ("h", "?"):
            self.app.push(TextScreen(self.app, "Nightrider help", _HELP,
                                     "Field / Nightrider / Help"))
            return True
        return False

    # -- actions ---------------------------------------------------------
    def _toggle(self) -> None:
        if self._stopping:
            return
        if self.session is not None and self.session.running:
            self._stop()
            return
        self.app.require_active(
            "",
            "Start Nightrider. It performs active Wi-Fi and BLE scans, opens a "
            "local HTTPS page for phone GPS and WiGLE keys, and records "
            "observations to a local WiGLE CSV. Nothing is uploaded without a "
            "separate confirmation.",
            self._start, confirm_label="Start")

    def _start(self) -> None:
        source = getattr(self.app.settings, "gps_source", "auto")
        if source in ("auto", "dongle", "cap"):
            ok, message = wardrive.ensure_gpsd(restart=True, source=source)
            if not ok and source != "auto":
                self.app.toast(message[:64])
                return
        self.session = nightrider.NightriderSession(
            self.app.paths, gps_source=source,
            wait_for_fix=getattr(self.app.settings, "wardrive_wait_fix", True),
            wifi_mode=("auto" if getattr(self.app.settings,
                                         "wardrive_monitor", True)
                       else "managed"))
        self._stopping = False
        if not self.session.start():
            self.app.toast(f"nightrider failed: {self.session.error}")
            self.app.nightrider_session = self.session
            self.app.invalidate()
            return
        self.app.nightrider_session = self.session
        self._last_running = True
        self.app.toast("Nightrider running · q for phone GPS")
        self.app.invalidate()

    def _stop(self) -> None:
        if self.session is None:
            return
        self._stopping = True
        self.app.invalidate()
        try:
            stats = self.session.status()
        except Exception:
            stats = {}
        file_name = str(stats.get("file") or "")
        elapsed = float(stats.get("elapsed") or 0.0)
        source = str(stats.get("gps_source") or
                     getattr(self.app.settings, "gps_source", "auto"))
        stopped_wall = time.time()
        path = (wardrive.find_file(self.app.paths, file_name)
                if file_name else None)

        def work(job):
            self.session.stop()
            summary = nightrider.summarize_file(
                path, duration=elapsed, stats=stats, source=source,
                started_at=stopped_wall - elapsed, stopped_at=stopped_wall)
            nightrider.save_summary(path, summary)
            queued = any(item.get("file") == file_name
                         for item in upload_queue.load(self.app.paths))
            self.app.log.event(
                "nightrider", "stop", ok=True,
                detail=file_name or "waiting for GPS fix")
            job.progress(1.0, "stopped")
            return summary, queued

        def done(job):
            self._stopping = False
            self._last_running = False
            if job.error:
                self.app.toast("stop failed: " + job.error[:44])
                self.app.invalidate()
                return
            summary, queued = (job.result if isinstance(job.result, tuple)
                               else ({}, False))
            self.app.toast("Nightrider stopped")
            if summary.get("file"):
                from .base import TextScreen
                self.app.push(TextScreen(
                    self.app, "Wardrive summary",
                    nightrider.summary_lines(summary, queued),
                    "Field / Nightrider / Summary"))
            else:
                self.app.toast("stopped before GPS fix; no CSV created")
            self.app.invalidate()

        self.app.start_job("Nightrider stop", work, timeout=30, on_done=done)

    def _cycle_gps(self) -> None:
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
        if self.session is not None:
            self.session.set_gps_source(value)
        self.app.toast(message[:72] if ok else message[:64])
        self.app.invalidate()

    def _reconnect_gps(self) -> None:
        source = getattr(self.app.settings, "gps_source", "auto")
        ok, message = wardrive.set_gps_source(
            self.app.paths, self.app.settings, source, restart=True)
        if self.session is not None:
            self.session.set_gps_source(source)
        self.app.toast(message[:72] if ok else message[:64])
        self.app.invalidate()

    def _qr(self) -> None:
        web = getattr(self.session, "web", None)
        if web is None:
            self.app.toast("start Nightrider first")
            return
        self.app.push(WardriveQRCodeScreen(
            self.app, "Phone GPS", web.gps_url(),
            "Tap START GPS, allow location, and keep this page open."))

    def _web(self) -> None:
        ui = getattr(self.app, "webui", None)
        if ui is None or not getattr(ui, "running", False):
            self.app.toast("start the Cinder web UI in Settings")
            return
        self.app.push(WardriveQRCodeScreen(
            self.app, "Cinder web UI", ui.primary_url,
            "Enter WiGLE + WDGWars keys and upload from the Nightrider panel."))

    def _upload_target(self):
        target = wardrive.latest_file(self.app.paths)
        if target is None:
            self.app.toast("no wardrive CSV to upload")
            return None
        session = getattr(self.app, "nightrider_session", None)
        if session is not None and session.running:
            active = str(session.status().get("file") or "")
            if target.name == active:
                self.app.toast("stop Nightrider before uploading the active file")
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
            f"Upload {target.name} to WiGLE and WDGWars using the API keys "
            "saved in the Nightrider web page. This sends SSID/BSSID/BLE/GPS "
            "observations to the selected services.")
        missing = [name for name, ready in (("WiGLE", keys["wigle"]),
                                            ("WDGWars", keys["wdgwars"]))
                   if not ready]
        if missing:
            body += ("\n\n" + missing[0] + " has no key saved, so only the "
                     "other service will receive this file.")
        self.app.require_active("", body, lambda: self._do_upload(target),
                                confirm_label="Upload")

    def _do_upload(self, path=None) -> None:
        target = path or self._upload_target()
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
                "nightrider", "upload", file=target.name, ok=ok,
                detail=str(message)[:160])
            job.log(("+ " if ok else "! ") + "upload finished")
            job.progress(1.0, "done")
            return ok, message

        def done(job):
            if job.error:
                self.app.toast("upload failed: " + job.error[:40])
                return
            ok, message = _upload_result(job)
            self.app.toast(_upload_summary(ok, message)[:64])

        run_job_output(self.app, f"Upload {target.name}", work,
                       "Field / Nightrider / Upload", timeout=timeout,
                       on_done=done)

    def _files(self) -> None:
        self.app.push(NightriderFilesScreen(self.app))

    # -- drawing ---------------------------------------------------------
    def _pill(self, c: Canvas, right: int, y: int, text: str, fill) -> None:
        width = c.text_width(text, 8, bold=True) + 12
        c.draw.rounded_rectangle((right - width, y, right, y + 14),
                                 radius=7, fill=fill)
        c.text((right - width // 2, y + 7), text, 8, theme.BLACK,
               bold=True, anchor="mm")

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        x0, x1 = theme.PAD, theme.WIDTH - theme.PAD
        top = theme.CONTENT_TOP
        session = self.session
        running = bool(session is not None and session.running)
        stats = session.status() if session is not None else {}
        web = getattr(session, "web", None) if session is not None else None

        # header ---------------------------------------------------------
        c.text((x0, top), "NIGHTRIDER", 12, theme.ACCENT, bold=True)
        if self._stopping:
            label, colour = "STOPPING", theme.AMBER
        elif running:
            label, colour = "LIVE", theme.ACID
        elif session is not None:
            label, colour = "IDLE", theme.TEXT_DIM
        else:
            label, colour = "READY", theme.AMBER
        self._pill(c, x1, top + 1, label, colour)

        source = getattr(self.app.settings, "gps_source", "auto")
        diag = session.gps.diagnostics() if session is not None else {}
        gps_text = "press q for phone GPS"
        gps_colour = theme.TEXT_FAINT
        if session is not None:
            age = session.gps.age()
            if session.gps.fresh():
                gps_text = "LOCK" + (f" · {age:.0f}s" if age is not None else "")
                gps_colour = theme.ACID
            elif age is not None:
                gps_text = "STALE" + (f" · {age:.0f}s" if age is not None else "")
                gps_colour = theme.AMBER
            else:
                hint = "r reconnect" if source in ("auto", "dongle", "cap") else "q phone"
                sats = diag.get("satellites")
                if sats is not None:
                    gps_text = f"NO FIX · {sats} SAT · {hint}"
                else:
                    gps_text = "NO FIX · " + hint
                gps_colour = theme.RED if running else theme.TEXT_FAINT
        c.text((x0, top + 17), "GPS", 7, theme.TEXT_FAINT, bold=True)
        source_label = {"auto": "auto", "phone": "phone",
                        "cap": "LoRa cap", "dongle": "USB dongle"}.get(
                            source, source)
        c.text((x0 + 24, top + 16), f"{gps_text} · {source_label}", 8,
               gps_colour)
        if web is not None:
            url = web.base("/").split("?", 1)[0].rstrip("/")
            c.text((x1, top + 16), c.fit(url, 120, 7), 7, theme.TEXT_FAINT,
                   anchor="ra", mono=True)

        # counters -------------------------------------------------------
        cards = [
            ("WI-FI", stats.get("wifi", 0), theme.ACCENT),
            ("BLE", stats.get("ble", 0), theme.BLUE),
            ("OPEN", stats.get("open", 0), theme.AMBER),
            ("ROWS", stats.get("rows", 0), theme.TEXT),
        ]
        gap = 5
        width = (x1 - x0 - gap * 3) // 4
        card_top = top + 26
        for index, (label, value, colour) in enumerate(cards):
            cx = x0 + index * (width + gap)
            c.draw.rounded_rectangle((cx, card_top, cx + width, card_top + 28),
                                     radius=5, fill=theme.PANEL,
                                     outline=theme.LINE_SOFT)
            c.text((cx + 7, card_top + 4), label, 7, theme.TEXT_FAINT,
                   bold=True)
            c.text((cx + 7, card_top + 12), str(value), 15, colour, bold=True)

        # live feed ------------------------------------------------------
        panel = (x0, top + 57, x1, top + 111)
        c.draw.rounded_rectangle(panel, radius=5, fill=theme.PANEL,
                                 outline=theme.LINE_SOFT)
        c.text((x0 + 8, top + 61), "LIVE FEED", 7, theme.TEXT_FAINT, bold=True)
        wifi_mode = str(stats.get("wifi_mode") or "managed")
        feed_label = ("MON · Wi-Fi + BLE" if wifi_mode == "monitor"
                      else "SCAN · Wi-Fi + BLE")
        feed_colour = theme.TEXT_FAINT
        if (session is not None and not session.gps.fresh()
                and source != "phone"):
            feed_label = f"{diag.get('satellites', 0)} SAT"
            antenna = str(diag.get("antenna") or "").upper()
            ant_label = wardrive.antenna_label(antenna)
            if ant_label:
                feed_label += " · " + ant_label
            if antenna == "SHORT":
                feed_colour = theme.RED
            elif antenna == "OK":
                feed_colour = theme.ACID
        c.text((x1 - 8, top + 61), feed_label, 7, feed_colour, anchor="ra")
        feed = stats.get("feed", []) if session is not None else []
        if not running and session is None:
            lines = [
                "1. press s to start",
                "2. press q and scan the phone QR",
                "3. keep the GPS page open",
                "rows save to a WiGLE CSV",
            ]
            for index, line in enumerate(lines):
                c.text((x0 + 10, top + 75 + index * 9), line, 8,
                       theme.TEXT_DIM)
        elif not feed:
            if session is not None and not session.gps.fresh():
                sats = diag.get("satellites", 0)
                antenna = str(diag.get("antenna") or "")
                if source == "phone":
                    text = "Waiting for phone GPS · press q"
                else:
                    label = {"auto": "GPS", "dongle": "USB GPS",
                             "cap": "LoRa GPS"}.get(source, "GPS")
                    text = f"Waiting for {label} fix · {sats} SAT"
                    ant_label = wardrive.antenna_label(antenna)
                    if ant_label:
                        text += " · " + ant_label
                    if stats.get("waiting_for_fix"):
                        text += " · starts on lock"
                    up = wardrive.gpsd_uptime_seconds()
                    if up >= 60:
                        text += f" · {up // 60}m"
                    text = c.fit(text, x1 - x0 - 20, 8)
                colour = (theme.RED if "SHORT" in text else
                          theme.AMBER if sats == 0 else theme.TEXT_DIM)
            else:
                text = "Scanning Wi-Fi and BLE…"
                colour = theme.TEXT_DIM
            c.text((x0 + 10, top + 80), text, 8, colour)
        else:
            for index, row in enumerate(feed[:4]):
                y = top + 75 + index * 9
                kind = row.get("type", "WIFI")
                badge_colour = (theme.BLUE if kind == "BLE" else theme.ACCENT)
                c.text((x0 + 9, y), "B" if kind == "BLE" else "W",
                       7, badge_colour, bold=True, anchor="lm")
                c.text((x0 + 19, y), c.fit(str(row.get("name", "")), 118, 8,
                                           bold=True), 8, theme.TEXT,
                       bold=True, anchor="lm")
                dbm = row.get("dbm")
                c.text((x0 + 145, y), f"{dbm} dBm" if dbm is not None else "--",
                       8, self._dbm_colour(dbm), anchor="lm", mono=True)
                self._bars(c, x0 + 196, y, int(row.get("signal", 0)))
                if kind == "BLE":
                    right = "BLE"
                else:
                    right = f"ch{row.get('channel', '')} {row.get('security', '')}"
                c.text((x1 - 8, y), c.fit(right, 72, 7), 7, theme.TEXT_FAINT,
                       anchor="rm")

        # status line ----------------------------------------------------
        y = top + 116
        error = stats.get("wifi_error") or stats.get("ble_error")
        if error:
            c.text((x0, y), c.fit(str(error), x1 - x0, 7), 7, theme.RED)
        elif self._stopping:
            c.text((x0, y), "stopping radios…", 7, theme.AMBER)
        elif session is not None:
            file_name = stats.get("file") or "-"
            mode = "mon" if stats.get("wifi_mode") == "monitor" else "scan"
            c.text((x0, y), c.fit(
                f"rows {stats.get('rows', 0)} · {mode} · {file_name}",
                x1 - x0 - 70, 7), 7, theme.TEXT_FAINT, mono=True)
        else:
            c.text((x0, y), "s start · q phone QR · w web dashboard", 7,
                   theme.TEXT_FAINT)
        c.text((x1, y), "u upload · f files", 7, theme.TEXT_FAINT, anchor="ra")
        draw_bottom_bar(c, self)

    @staticmethod
    def _bars(c: Canvas, x: int, y: int, signal: int) -> None:
        lit = max(0, min(4, 1 + int(signal // 25)))
        colour = (theme.ACID if signal >= 70 else
                  theme.AMBER if signal >= 35 else theme.RED)
        for index in range(4):
            c.rect((x + index * 4, y - 2, x + index * 4 + 3, y + 3),
                   fill=colour if index < lit else theme.PANEL_HI)

    @staticmethod
    def _dbm_colour(dbm):
        if dbm is None:
            return theme.TEXT_FAINT
        if dbm >= -55:
            return theme.ACID
        if dbm >= -75:
            return theme.AMBER
        return theme.RED


def _file_label(name: str) -> str:
    try:
        stamp = name[len("wardrive-"):-len(".csv")]
        return dt.datetime.strptime(stamp, "%Y%m%d-%H%M%S").strftime(
            "%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return name


def _file_size(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size} B"


class NightriderFilesScreen(ListScreen):
    title = "Wardrive files"
    breadcrumb = "Field / Nightrider / Files"
    empty_text = "No wardrive CSV files yet."

    def __init__(self, app):
        super().__init__(app)
        self.session = getattr(app, "nightrider_session", None)

    def on_enter(self) -> None:
        self.refresh()

    def hints(self):
        return [("enter", "Upload"), ("d", "Delete"), ("esc", "Back")]

    def _active(self) -> str:
        if self.session is None or not self.session.running:
            return ""
        try:
            return str(self.session.status().get("file") or "")
        except Exception:
            return ""

    def refresh(self) -> None:
        active = self._active()
        items = []
        for path in wardrive.files(self.app.paths):
            try:
                size = path.stat().st_size
            except OSError:
                continue
            detail = _file_size(size)
            if path.name == active:
                detail += " · recording"
            items.append(MenuItem(
                _file_label(path.name), detail,
                status="current" if path.name == active else "available",
                icon="logs", data=path))
        self.set_items(items, keep=True)

    def _selected(self):
        if not self.menu.items:
            return None
        index = max(0, min(self.menu.index, len(self.menu.items) - 1))
        return self.menu.items[index]

    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.app.back()
            return True
        if event.key == "d":
            item = self._selected()
            if item is not None:
                self._delete(item.data)
            return True
        if event.key == "u":
            item = self._selected()
            if item is not None:
                self._upload(item.data)
            return True
        return super().on_key(event)

    def on_activate(self, item: MenuItem) -> None:
        self._upload(item.data)

    def _upload(self, path) -> None:
        if path is None:
            return
        if path.name == self._active():
            self.app.toast("stop Nightrider before uploading the active file")
            return
        keys = wardrive.upload_key_status(self.app.paths)
        if not keys["wigle"] and not keys["wdgwars"]:
            self.app.toast("set WiGLE + WDGWars keys in web UI")
            return
        self.app.require_active(
            "", f"Upload {path.name} to WiGLE and WDGWars using the saved "
                "API keys. This sends the observations in this CSV to both "
                "services.", lambda: self._do_upload(path),
            confirm_label="Upload")

    def _do_upload(self, path) -> None:
        keys = wardrive.upload_key_status(self.app.paths)

        size = path.stat().st_size
        max_time = wardrive.upload_max_time(size)
        timeout = wardrive.upload_job_timeout(size)

        def work(job):
            job.log(f"+ upload {path.name} ({size} bytes)")
            job.log(f"+ WiGLE {'key set' if keys['wigle'] else 'key missing'} · "
                    f"WDGWars {'key set' if keys['wdgwars'] else 'key missing'}")
            job.log(f"+ {size / (1024 * 1024):.1f} MB · up to {max_time}s per "
                    "service · live curl progress")
            job.log("+ connecting to WiGLE / WDGWars...")
            job.progress(0.0, "connecting...")
            ok, message = wardrive.upload_both(self.app.paths, path, job)
            if upload_queue.record_upload(self.app.paths, path, ok, message):
                message += "\nQueued for retry when online."
                job.log("! queued for retry when online")
            self.app.log.event(
                "nightrider", "upload", file=path.name, ok=ok,
                detail=str(message)[:160])
            job.log(("+ " if ok else "! ") + "upload finished")
            job.progress(1.0, "done")
            return ok, message

        def done(job):
            if job.error:
                self.app.toast("upload failed: " + job.error[:40])
                return
            ok, message = _upload_result(job)
            self.app.toast(_upload_summary(ok, message)[:64])

        run_job_output(self.app, f"Upload {path.name}", work,
                       "Field / Nightrider / Upload", timeout=timeout,
                       on_done=done)

    def _delete(self, path) -> None:
        if path is None:
            return
        if path.name == self._active():
            self.app.toast("stop Nightrider before deleting the active file")
            return
        self.app.confirm(
            "Delete wardrive",
            f"Delete {path.name}? This cannot be undone.",
            "Delete", lambda: self._do_delete(path), danger=True)

    def _do_delete(self, path) -> None:
        try:
            path.unlink()
        except OSError as exc:
            self.app.toast(str(exc)[:60])
            return
        self.app.toast(f"deleted {path.name}")
        self.refresh()
