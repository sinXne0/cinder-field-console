"""Pager-style passive recon: traffic graph and live device lists."""

from __future__ import annotations

import contextlib

import datetime as dt
import math
import time
from pathlib import Path

from .. import theme
from ..hardware import recon, wifi
from ..ui.canvas import Canvas
from ..ui.widgets import MenuItem
from .base import ListScreen, Screen, TextScreen

WIDTH = theme.WIDTH
BOTTOM_Y = theme.HEIGHT - theme.BOTTOM_H

METRICS = [
    ("pps", "Packets per second", "pps"),
    ("aps", "Access points", "aps"),
    ("clients", "Clients", "clients"),
    ("probes", "Probes per second", "probe_pps"),
]

BAND_SETS = [
    ({"2.4", "5"}, "2.4/5"),
    ({"2.4"}, "2.4"),
    ({"2.4", "5", "5dfs"}, "2.4/5/DFS"),
]


def _scanner(app):
    return getattr(app, "recon_scanner", None)


def _snapshot(app) -> dict | None:
    scanner = _scanner(app)
    return scanner.snapshot() if scanner is not None else None


def _bands(app) -> set[str]:
    return getattr(app, "recon_bands", {"2.4", "5"})


def _bands_label(app) -> str:
    current = _bands(app)
    for values, label in BAND_SETS:
        if values == current:
            return label
    return "2.4/5"


def _stamp(epoch: float) -> str:
    try:
        return dt.datetime.fromtimestamp(epoch).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, ValueError):
        return "?"


def _signal_bars(c: Canvas, x: int, y: int, percent: int, colour) -> None:
    for index in range(4):
        height = 2 + index * 2
        fill = colour if percent >= (index + 1) * 20 else theme.LINE_SOFT
        c.rect((x + index * 3, y + 8 - height, x + index * 3 + 2, y + 8), fill=fill)


def _top_bar(c: Canvas, app, title: str) -> None:
    c.rect((0, 0, WIDTH, theme.TOP_H), fill=theme.BLACK)
    c.text((theme.PAD, 10), title, 11, theme.TEXT_DIM, anchor="lm", bold=True)
    try:
        clock = dt.datetime.fromtimestamp(app.time_now).strftime("%H:%M")
    except (OSError, ValueError):
        clock = "--:--"
    battery = app.battery_text() or "--"
    status = f"GPS-  LOG+  PCAP-  {_bands_label(app)}  {battery}  {clock}"
    c.text((WIDTH - theme.PAD, 10),
           c.fit(status, WIDTH - 58, 8), 8, theme.TEXT_FAINT, anchor="rm")
    c.rect((0, theme.TOP_H, WIDTH, theme.TOP_H), fill=theme.ACCENT_DIM)


def _refresh_icon(c: Canvas, x: int, y: int, live: bool) -> None:
    colour = theme.ACID if live else theme.AMBER
    c.draw.arc((x - 6, y - 6, x + 6, y + 6), 35, 320, fill=colour, width=2)
    c.draw.polygon([(x + 4, y - 7), (x + 8, y - 4), (x + 3, y - 2)], fill=colour)


def _bottom_bar(c: Canvas, app, hints: list[tuple[str, str]]) -> None:
    c.rect((0, BOTTOM_Y, WIDTH, theme.HEIGHT), fill=theme.BLACK)
    x = theme.PAD
    for key, label in hints:
        text = f"{key} {label}"
        width = c.text_width(text, 9)
        if x + width > WIDTH - theme.PAD:
            break
        c.text((x, BOTTOM_Y + 8), key, 9, theme.ACID, anchor="lm", bold=True)
        x += c.text_width(key, 9) + 6
        c.text((x, BOTTOM_Y + 8), label, 9, theme.TEXT_DIM, anchor="lm")
        x += c.text_width(label, 9) + 10


def _nice_peak(value: int) -> int:
    value = max(1, int(value))
    step = 5 if value <= 50 else (25 if value <= 250 else 50)
    return max(step, int(math.ceil(value / step) * step))


def _draw_graph(c: Canvas, snap: dict, metric: str, top: int, bottom: int,
                x0: int, x1: int) -> None:
    history = snap["history"][-45:]
    if not history:
        history = [{"pps": 0, "aps": 0, "clients": 0, "probe_pps": 0, "cpu": 0}]
    peak = _nice_peak(max(int(item.get(metric, 0)) for item in history))
    chart_w = max(1, x1 - x0 - 30)
    bar_w = max(1, chart_w // max(1, len(history)))
    c.hatch((x0, top, x0 + chart_w, bottom), theme.PANEL, 12)
    c.line((x0, top, x0, bottom), fill=theme.LINE_SOFT)
    c.line((x0, bottom, x0 + chart_w, bottom), fill=theme.LINE_SOFT)
    for fraction in (0.5, 1.0):
        y = bottom - int((bottom - top) * fraction)
        c.line((x0, y, x0 + chart_w, y), fill=theme.LINE_SOFT)
        c.text((x0 + chart_w + 4, y), str(int(peak * fraction)), 8,
               theme.TEXT_FAINT, anchor="lm")
    for index, item in enumerate(history):
        value = int(item.get(metric, 0))
        height = int((bottom - top) * value / peak)
        x = x0 + index * bar_w
        colour = theme.ACID if index % 2 else theme.BLUE
        if index == len(history) - 1:
            colour = theme.ACID
        c.rect((x, bottom - height, x + max(1, bar_w - 1), bottom), fill=colour)
    # CPU load line, like the Pager's red trace.
    cpu_points = []
    for index, item in enumerate(history):
        load = min(1.0, float(item.get("cpu") or 0) / 4.0)
        y = bottom - int((bottom - top) * load)
        cpu_points.append((x0 + index * bar_w, y))
    if len(cpu_points) > 1:
        c.line(cpu_points, fill=theme.RED)
    c.text((x0, bottom + 3), "-45s", 8, theme.TEXT_FAINT)
    c.text((x0 + chart_w, bottom + 3), "NOW", 8, theme.TEXT_FAINT,
           anchor="ra")


class ReconScreen(Screen):
    arrow_aliases = "zxf"  # keep c = Cached
    title = "Recon"
    breadcrumb = "Recon"

    def __init__(self, app):
        super().__init__(app)
        self.metric_index = 0
        self.selected = 0
        self.top = 0
        self._job = None
        self._starting = False
        self._last_revision = -1
        if app.radio_sim and _scanner(app) is None:
            app.recon_scanner = recon.sim_scanner()

    # ------------------------------------------------------------------
    def on_tick(self, now: float) -> bool:
        if self._job is not None and self._job.done:
            job, self._job = self._job, None
            self._starting = False
            if job.error:
                self.app.toast(f"recon: {job.error[:40]}")
            elif job.result is None:
                reason = next((line.lstrip("!").strip() for line in reversed(job.lines)
                               if line.strip()), "")
                self.app.toast((reason or "recon failed to start")[:70])
            else:
                self._install(job.result)
            return True
        snap = _snapshot(self.app)
        revision = snap["revision"] if snap else -1
        if revision != self._last_revision:
            self._last_revision = revision
            return True
        return self._starting

    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.app.back()
            return True
        if event.key == "left":
            self.metric_index = (self.metric_index - 1) % len(METRICS)
            return True
        if event.key == "right":
            self.metric_index = (self.metric_index + 1) % len(METRICS)
            return True
        snap = _snapshot(self.app)
        rows = snap["aps"] if snap else []
        if event.key == "up":
            self.selected = max(0, self.selected - 1)
            self._clamp(rows)
            return True
        if event.key == "down":
            self.selected = min(max(0, len(rows) - 1), self.selected + 1)
            self._clamp(rows)
            return True
        if event.key == "enter":
            if rows and self.selected < len(rows):
                self.app.push(ReconAPDetailScreen(self.app, rows[self.selected]))
            return True
        if event.key == "a":
            self._toggle()
            return True
        if event.key == "s":
            self.app.push(ReconSettingsScreen(self.app))
            return True
        if event.key == "d":
            self.app.push(ReconAPScreen(self.app))
            return True
        if event.key == "c":
            self._cached()
            return True
        if event.key == "w":
            from .wardrive import WardriveScreen
            self.app.push(WardriveScreen(self.app))
            return True
        if event.key == "p":
            from .pwnagotchi import PwnagotchiScreen
            self.app.push(PwnagotchiScreen(self.app))
            return True
        return False

    def _clamp(self, rows) -> None:
        self.selected = min(self.selected, max(0, len(rows) - 1))
        visible = 3
        if self.selected < self.top:
            self.top = self.selected
        elif self.selected >= self.top + visible:
            self.top = self.selected - visible + 1

    # ------------------------------------------------------------------
    def _toggle(self) -> None:
        scanner = _scanner(self.app)
        if scanner is not None and scanner.running:
            _stop_scanner(self.app)
            self.app.log.event("recon", "stop", ok=True)
            self.app.toast("recon stopped")
            return
        self.app.require_active(
            "", "Start Wi-Fi recon. With a monitor adapter it captures APs, "
                "clients and probes passively. Without one it runs a managed "
                "AP scan on the built-in Wi-Fi chip; that scan sends probes "
                "but never deauth or data.",
            self._start_job)

    def _start_job(self) -> None:
        self._starting = True
        self._job = self.app.start_job(
            "Recon start", lambda job: _scan_start_work(self.app, job), timeout=90)

    def on_removed(self) -> None:
        job, self._job = self._job, None
        self._starting = False
        if job is not None and not job.done:
            with contextlib.suppress(Exception):
                job.cancel()
        elif (job is not None and job.done and job.result is not None
              and job.result is not self.app.recon_scanner):
            with contextlib.suppress(Exception):
                job.result.stop()
                self.app.recon_scanner = None

    def _install(self, scanner) -> None:
        old = _scanner(self.app)
        if old is not None and old is not scanner:
            try:
                old.stop()
            except Exception:
                pass
        self.app.recon_scanner = scanner
        if getattr(scanner, "mode", "") == "managed":
            self.metric_index = 1
        self.app.log.event("recon", "start", ok=True,
                           detail=getattr(scanner, "mode", "recon"))
        self.app.toast("recon running")

    def _cached(self) -> None:
        rows = wifi.sim_networks() if self.app.radio_sim else wifi.cached_networks()
        if not rows:
            self.app.toast("no cached scan results")
            return
        scanner = recon.ReconScanner("cache")
        scanner.load_cached(rows)
        _stop_scanner(self.app)
        self.app.recon_scanner = scanner
        self.selected = 0
        self.top = 0
        self.app.toast(f"{len(rows)} cached APs")

    # ------------------------------------------------------------------
    def draw(self, c: Canvas) -> None:
        _top_bar(c, self.app, self.title)
        snap = _snapshot(self.app)
        if snap is None:
            c.text((WIDTH // 2, 70), "NO RECON DATA", 15, theme.TEXT_FAINT,
                   anchor="mm", bold=True)
            c.text((WIDTH // 2, 88),
                   "a start   c cached   p pwnagotchi   s settings", 9,
                   theme.TEXT_DIM, anchor="mm")
            _bottom_bar(c, self.app, [("a", "Start"), ("c", "Cached"),
                                      ("p", "Pwng"), ("s", "Settings"),
                                      ("esc", "Back")])
            return
        key, label, history_key = METRICS[self.metric_index]
        value = snap["pps"] if key == "pps" else (
            len(snap["aps"]) if key == "aps" else (
                len(snap["clients"]) if key == "clients" else snap["probe_pps"]))
        c.text((theme.PAD, 24), f"{label}: {value}", 13, theme.ACID, bold=True)
        c.text((theme.PAD, 37),
               c.fit(f"Total: {snap['packets']:,}   Avg: {snap['avg_pps']}   "
                     f"CPU {snap['cpu']:.2f}   {snap['mode']} {snap['iface']}",
                     WIDTH - 2 * theme.PAD, 8), 8, theme.TEXT_DIM)
        _draw_graph(c, snap, history_key, 44, 76, theme.PAD, WIDTH - theme.PAD)
        self._draw_devices(c, snap)
        hints = [("a", "Run"), ("d", "List"), ("p", "Pwng"),
                 ("s", "Menu"), ("esc", "Back")]
        _bottom_bar(c, self.app, hints)

    def _draw_devices(self, c: Canvas, snap: dict) -> None:
        rows = snap["aps"]
        y = 92
        c.rect((theme.PAD - 2, y - 5, theme.PAD + 38, y + 5), fill=theme.PANEL,
               outline=theme.LINE_SOFT)
        c.text((theme.PAD + 4, y), f"{self.selected + 1}/{max(1, len(rows))}",
               9, theme.ACID, anchor="lm", bold=True)
        c.text((theme.PAD + 44, y),
               f"Access points  ({snap.get('mode', '?')})", 9,
               theme.TEXT_FAINT, anchor="lm")
        y += 8
        if not rows:
            if snap.get("mode") == "managed":
                message = ("Managed scan error; open Adapter / status."
                           if snap.get("errors")
                           else "Managed scan in progress; APs appear after the first scan.")
            elif snap.get("raw_frames", 0) == 0:
                message = "No 802.11 frames; check monitor interface/channel."
            elif snap.get("parse_failures", 0) and not snap.get("packets", 0):
                message = "Frames received but parse failed; open Adapter / status."
            else:
                message = "No access points yet."
            c.text((theme.PAD, y + 6), c.fit(message, WIDTH - 2 * theme.PAD, 9),
                   9, theme.TEXT_FAINT)
            return
        for index in range(self.top, min(len(rows), self.top + 3)):
            row = rows[index]
            ry = y + (index - self.top) * 16
            selected = index == self.selected
            if selected:
                c.rect((theme.PAD - 2, ry - 1, WIDTH - theme.PAD, ry + 14),
                       fill=theme.PANEL_HI)
                c.rect((theme.PAD - 2, ry - 1, theme.PAD, ry + 14),
                       fill=theme.ACID)
            _signal_bars(c, theme.PAD, ry + 2, row.signal,
                         theme.ACID if selected else theme.ACCENT)
            c.text((theme.PAD + 17, ry + 4),
                   c.fit(row.ssid or "<hidden>", 150, 9, bold=True), 9,
                   theme.TEXT if selected else theme.TEXT_DIM,
                   anchor="lm", bold=selected)
            c.text((theme.PAD + 17, ry + 12),
                   f"{row.bssid}  {row.dbm if row.dbm is not None else '?'}  "
                   f"ch{row.channel or '?'}  {row.security}", 8,
                   theme.TEXT_FAINT, anchor="lm")
            c.text((WIDTH - theme.PAD, ry + 8),
                   f"{len(row.clients)}c", 9, theme.TEXT_DIM, anchor="rm")


def _monitor_alive(scanner, job, seconds: float = 5.0) -> bool:
    """Check that the monitor path is actually producing parsed 802.11 frames."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if _cancelled(job):
            return False
        snap = scanner.snapshot()
        if snap.get("packets", 0) > 0:
            return True
        time.sleep(0.25)
    snap = scanner.snapshot()
    if snap.get("raw_frames", 0) == 0:
        job.log("!monitor received no frames")
    elif snap.get("parse_failures", 0):
        job.log(f"!monitor received {snap['raw_frames']} frames but parsed none")
    else:
        job.log("!monitor received no beacons")
    return False


def _cancelled(job) -> bool:
    event = getattr(job, "cancel_event", None)
    return bool(event is not None and event.is_set())


def _start_monitor_scan(app, job, mon, created):
    if _cancelled(job):
        if created:
            try:
                recon.restore_monitor_to_managed()
            except Exception:
                pass
        return None
    scanner = recon.ReconScanner(mon, created_from=created, bands=_bands(app))
    try:
        scanner.start()
    except Exception as exc:  # noqa: BLE001 - hardware failure
        job.log("!" + str(exc))
        if created:
            try:
                recon.run(["airmon-ng", "stop", mon], timeout=25)
            except Exception:
                pass
        return None
    if _cancelled(job):
        try:
            scanner.stop()
        except Exception:
            pass
        if created:
            try:
                recon.restore_monitor_to_managed()
            except Exception:
                pass
        return None
    job.log("+ hopping " + ", ".join(str(c) for c in scanner.channels))
    job.log("+ passive capture running; no frames are transmitted")
    job.log("+ waiting for the first 802.11 frames...")
    if _monitor_alive(scanner, job):
        if _cancelled(job):
            try:
                scanner.stop()
            except Exception:
                pass
            return None
        if getattr(app, "recon_pcap", False):
            scanner.start_pcap(app.paths, job)
        return scanner
    try:
        scanner.stop()
    except Exception:
        pass
    recon.radio.release("recon")
    return None


def _scan_start_work(app, job):
    if app.radio_sim:
        job.log("+ simulator recon started")
        return recon.sim_scanner()

    if _cancelled(job):
        return None
    recon.ensure_driver_ready()
    if _cancelled(job):
        return None
    mon, created, error = recon.ensure_monitor()
    if _cancelled(job):
        if mon and created:
            try:
                recon.restore_monitor_to_managed()
            except Exception:
                pass
        return None
    if mon:
        job.log(f"+ monitor interface {mon}")
        scanner = _start_monitor_scan(app, job, mon, created)
        if scanner is not None:
            return scanner
        if _cancelled(job):
            return None
        # The RTL8811AU can enumerate and enter monitor mode but stay deaf
        # until the USB device is rebound once.  Try that before giving up.
        base = created or mon
        job.log("+ monitor produced no usable frames; resetting USB adapter")
        if _cancelled(job):
            return None
        if recon.reset_usb_device(base):
            mon2, created2, _error2 = recon.ensure_monitor()
            if _cancelled(job):
                if mon2 and created2:
                    try:
                        recon.restore_monitor_to_managed()
                    except Exception:
                        pass
                return None
            if mon2:
                job.log(f"+ monitor interface {mon2} after USB reset")
                scanner = _start_monitor_scan(app, job, mon2, created2)
                if scanner is not None:
                    return scanner
        if _cancelled(job):
            return None
        job.log("+ monitor still silent; using managed fallback")

    if mon:
        recon.restore_monitor_to_managed()

    # No usable monitor: a managed adapter (preferred) or the internal
    # radio can still scan for APs.
    iface = recon.managed_iface()
    if not iface:
        job.log("!" + (error or "no monitor or managed Wi-Fi interface"))
        return None
    job.log(f"+ no monitor adapter; using managed scan on {iface}")
    if _cancelled(job):
        return None
    scanner = recon.ManagedReconScanner(iface, bands=_bands(app))
    try:
        scanner.start()
    except Exception as exc:  # noqa: BLE001 - hardware failure
        job.log("!" + str(exc))
        return None
    if _cancelled(job):
        try:
            scanner.stop()
        except Exception:
            pass
        return None
    job.log("+ managed AP scan running; access points only")
    job.log("+ clients and probes need a monitor-capable USB adapter")
    return scanner


def _stop_scanner(app) -> None:
    scanner = _scanner(app)
    if scanner is None:
        return
    try:
        scanner.stop()
    except Exception:
        pass
    app.recon_scanner = None


class ReconSettingsScreen(ListScreen):
    title = "Recon Settings"
    breadcrumb = "Recon / Settings"
    subtitle = "Capture controls, bands and stored data."

    def on_enter(self) -> None:
        self._build()

    def _build(self) -> None:
        snap = _snapshot(self.app)
        running = bool(snap and snap["running"])
        monitor_ok, monitor_note = (True, "simulator") if self.app.radio_sim else recon.monitor_status()
        items = [
            MenuItem("Stop recon" if running else "Start recon",
                     "passive" if running else "monitor / managed",
                     status="available", icon="wifi", meta={"active": True}),
            MenuItem("Prepare monitor", "ready" if monitor_ok else "enable adapter",
                     status="available" if monitor_ok else "degraded",
                     reason=monitor_note, icon="wifi", meta={"active": True}),
            MenuItem("PCAP recording",
                     "on" if getattr(self.app, "recon_pcap", False) else "off",
                     status="available", icon="logs"),
            MenuItem("Channels",
                     f"{len(snap.get('channel_stats', [])) if snap else 0} active",
                     status="available", icon="net"),
            MenuItem("Bands", _bands_label(self.app), status="available", icon="settings"),
            MenuItem("Cached AP snapshot", "no monitor",
                     status="available", icon="logs"),
            MenuItem("Access points", f"{len(snap['aps']) if snap else 0}",
                     status="available", icon="wifi"),
            MenuItem("Clients", f"{len(snap['clients']) if snap else 0}",
                     status="available", icon="usb"),
            MenuItem("Probed SSIDs", f"{len(snap['ssids']) if snap else 0}",
                     status="available", icon="net"),
            MenuItem("Export snapshot", "JSON", status="available", icon="logs"),
            MenuItem("Nightrider wardrive", "WiFi + BLE + phone GPS",
                     status="available", icon="net"),
            MenuItem("Pwnagotchi", "autonomous WPA handshakes",
                     status="available", icon="wifi", meta={"active": True}),
            MenuItem("Adapter / status", "monitor / managed",
                     status="available", icon="shield"),
        ]
        self.set_items(items, keep=True)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label in ("Start recon", "Stop recon"):
            if item.label == "Stop recon":
                _stop_scanner(self.app)
                self.app.toast("recon stopped")
                self._build()
            else:
                self.app.require_active(
                    "", "Start Wi-Fi recon. It prefers a monitor adapter for "
                        "passive AP/client/probe capture; without one it uses a "
                        "managed AP scan on the built-in chip.",
                    self._start)
        elif item.label == "Prepare monitor":
            self._prepare_monitor()
        elif item.label == "PCAP recording":
            self.app.recon_pcap = not getattr(self.app, "recon_pcap", False)
            self.app.toast("PCAP on next monitor run" if self.app.recon_pcap
                           else "PCAP off next run")
            self._build()
        elif item.label == "Channels":
            self.app.push(TextScreen(self.app, "Channel activity",
                                     _channel_lines(self.app),
                                     "Recon / Channels"))
        elif item.label == "Bands":
            snap = _snapshot(self.app)
            if snap and snap["running"]:
                self.app.toast("stop recon before changing bands")
                return
            current = _bands(self.app)
            index = next((i for i, (values, _label) in enumerate(BAND_SETS)
                          if values == current), 0)
            self.app.recon_bands = BAND_SETS[(index + 1) % len(BAND_SETS)][0]
            self._build()
            self.app.toast(_bands_label(self.app))
        elif item.label == "Cached AP snapshot":
            self._cached()
        elif item.label == "Access points":
            self.app.push(ReconAPScreen(self.app))
        elif item.label == "Clients":
            self.app.push(ReconClientScreen(self.app))
        elif item.label == "Probed SSIDs":
            self.app.push(ReconSSIDScreen(self.app))
        elif item.label == "Export snapshot":
            self._export()
        elif item.label == "Nightrider wardrive":
            from .nightrider import NightriderScreen
            self.app.push(NightriderScreen(self.app))
        elif item.label == "Pwnagotchi":
            from .pwnagotchi import PwnagotchiScreen
            self.app.push(PwnagotchiScreen(self.app))
        elif item.label == "Adapter / status":
            self.app.push(TextScreen(self.app, "Recon status",
                                     _status_lines(self.app), "Recon / Status"))

    def on_removed(self) -> None:
        pending = self.job
        super().on_removed()
        if (pending is not None and pending.done
                and pending.result is not None
                and pending.result is not self.app.recon_scanner):
            with contextlib.suppress(Exception):
                pending.result.stop()
                self.app.recon_scanner = None

    def _start(self) -> None:
        self.start("Recon start", lambda job: _scan_start_work(self.app, job),
                   on_done=self._started, timeout=90)

    def _started(self, scanner) -> None:
        if scanner is None:
            self.app.toast("recon failed to start")
            self._build()
            return
        old = _scanner(self.app)
        if old is not None and old is not scanner:
            try:
                old.stop()
            except Exception:
                pass
        self.app.recon_scanner = scanner
        self.app.toast("recon running")
        self._build()

    def _prepare_monitor(self) -> None:
        self.app.require_active(
            "", "Enable monitor mode on the Wi-Fi adapter. This changes the "
                "adapter state and may briefly interrupt its connection.",
            self._start_prepare)

    def _start_prepare(self) -> None:
        self.start("Prepare monitor", self._prepare_work,
                   on_done=self._prepared, timeout=90)

    @staticmethod
    def _prepare_work(job):
        held = recon.radio.acquire("recon:prepare")
        if not held.ok:
            job.log(f"!radio busy with {held.holder}")
            job.progress(1.0, "failed")
            return None
        try:
            recon.ensure_driver_ready()
            mon, created, error = recon.ensure_monitor()
            if not mon:
                job.log("!" + (error or "monitor mode failed"))
                job.progress(1.0, "failed")
                return None
            job.log(f"+ monitor interface {mon}")
            if created:
                job.log(f"+ base interface {created}")
            job.log("+ monitor mode ready; start recon to receive frames")
            job.progress(1.0, "ready")
            return mon
        finally:
            recon.radio.release("recon:prepare")

    def _prepared(self, mon) -> None:
        if mon:
            self.app.toast("monitor ready")
        else:
            self.app.toast("monitor failed; see output/status")
        self._build()

    def _cached(self) -> None:
        rows = wifi.sim_networks() if self.app.radio_sim else wifi.cached_networks()
        if not rows:
            self.app.toast("no cached scan results")
            return
        scanner = recon.ReconScanner("cache")
        scanner.load_cached(rows)
        _stop_scanner(self.app)
        self.app.recon_scanner = scanner
        self.app.toast(f"{len(rows)} cached APs")
        self._build()

    def _export(self) -> None:
        scanner = _scanner(self.app)
        if scanner is None:
            self.app.toast("no recon data")
            return
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        path = Path(self.app.paths.data) / "recon" / f"recon-{stamp}.json"

        def work(job):
            target = scanner.export(path)
            job.log(f"+ wrote {target}")
            job.progress(1.0, "done")
            return target

        self.start("Recon export", work,
                   on_done=lambda target: self.app.toast(f"saved {Path(target).name}"),
                   timeout=20)


class ReconDeviceListScreen(Screen):
    title = "Access Points"
    kind = "ap"

    def __init__(self, app, bssid: str = ""):
        super().__init__(app)
        self.bssid = (bssid or "").lower()
        self.selected = 0
        self.top = 0
        self.paused = False
        self._last = 0.0
        self._revision = -1

    def _rows(self):
        snap = _snapshot(self.app)
        if not snap:
            return []
        rows = snap["aps"] if self.kind == "ap" else snap["clients"]
        if self.kind == "client" and self.bssid:
            rows = [row for row in rows if row.bssid == self.bssid]
        return rows

    def _clamp(self, total: int, visible: int) -> None:
        self.selected = min(self.selected, max(0, total - 1))
        if self.selected < self.top:
            self.top = self.selected
        elif self.selected >= self.top + visible:
            self.top = self.selected - visible + 1

    def on_tick(self, now: float) -> bool:
        if self.paused:
            return False
        if now - self._last < 1.0:
            return False
        self._last = now
        snap = _snapshot(self.app)
        revision = snap["revision"] if snap else -1
        if revision != self._revision:
            self._revision = revision
            self._clamp(len(self._rows()), 5)
            return True
        return False

    def on_key(self, event) -> bool:
        rows = self._rows()
        visible = 5
        if event.key == "esc":
            self.app.back()
            return True
        if event.key == "up":
            self.paused = True
            self.selected = max(0, self.selected - 1)
            self._clamp(len(rows), visible)
            return True
        if event.key == "down":
            self.paused = True
            self.selected = min(max(0, len(rows) - 1), self.selected + 1)
            self._clamp(len(rows), visible)
            return True
        if event.key == "p":
            self.paused = not self.paused
            return True
        if event.key == "enter":
            if rows and self.selected < len(rows):
                self._open(rows[self.selected])
            return True
        return False

    def _open(self, row) -> None:
        if self.kind == "ap":
            self.app.push(ReconAPDetailScreen(self.app, row))
        else:
            self.app.push(ReconClientDetailScreen(self.app, row))

    def draw(self, c: Canvas) -> None:
        _top_bar(c, self.app, self.title)
        rows = self._rows()
        c.rect((theme.PAD - 2, 22, theme.PAD + 54, 33), fill=theme.PANEL,
               outline=theme.LINE_SOFT)
        c.text((theme.PAD + 4, 27), f"{self.selected + 1}/{max(1, len(rows))}",
               10, theme.ACID, anchor="lm", bold=True)
        c.text((theme.PAD + 48, 27),
               f"{len(rows)} {'APs' if self.kind == 'ap' else 'clients'}", 9,
               theme.TEXT_FAINT, anchor="lm")
        _refresh_icon(c, WIDTH - theme.PAD - 27, 27, not self.paused)
        c.text((WIDTH - theme.PAD, 27), "HOLD" if self.paused else "LIVE", 8,
               theme.AMBER if self.paused else theme.ACID, anchor="rm")
        y = 38
        if not rows:
            message = "No data. Start recon or load cached APs."
            snap = _snapshot(self.app)
            if self.kind == "client" and snap and snap.get("mode") == "managed":
                message = ("Managed scan sees APs only. Attach a monitor "
                           "adapter for clients.")
            c.text((WIDTH // 2, 80), c.fit(message, WIDTH - 2 * theme.PAD, 9),
                   9, theme.TEXT_FAINT, anchor="mm")
        for index in range(self.top, min(len(rows), self.top + 5)):
            row = rows[index]
            ry = y + (index - self.top) * 19
            selected = index == self.selected
            if selected:
                c.rect((theme.PAD - 2, ry - 2, WIDTH - theme.PAD, ry + 14),
                       fill=theme.PANEL_HI)
                c.rect((theme.PAD - 2, ry - 2, theme.PAD, ry + 14),
                       fill=theme.ACID)
            _signal_bars(c, theme.PAD, ry, row.signal,
                         theme.ACID if selected else theme.ACCENT)
            if self.kind == "ap":
                title = row.ssid or "<hidden>"
                sub = (f"{row.bssid}  {row.dbm if row.dbm is not None else '?'}  "
                       f"ch{row.channel or '?'}  {len(row.clients)}c")
                right = row.security
            else:
                title = row.ssid or row.bssid or "unassociated"
                sub = (f"{row.mac}  {row.dbm if row.dbm is not None else '?'}  "
                       f"ch{row.channel or '?'}  {row.packets}p")
                right = "probe" if row.probes else ""
            c.text((theme.PAD + 17, ry + 5), c.fit(title, 190, 10, bold=True),
                   10, theme.TEXT if selected else theme.TEXT_DIM,
                   anchor="lm", bold=selected)
            c.text((theme.PAD + 17, ry + 15), c.fit(sub, 230, 8), 8,
                   theme.TEXT_FAINT, anchor="lm")
            if right:
                c.text((WIDTH - theme.PAD, ry + 8), right, 8,
                       theme.TEXT_DIM, anchor="rm")
        hints = [("up/dn", "Move"), ("p", "Live"), ("enter", "Open"),
                 ("esc", "Back")]
        _bottom_bar(c, self.app, hints)


class ReconAPScreen(ReconDeviceListScreen):
    title = "Access Points"
    kind = "ap"


class ReconClientScreen(ReconDeviceListScreen):
    title = "Clients"
    kind = "client"

    def __init__(self, app, bssid: str = ""):
        super().__init__(app, bssid=bssid)
        if bssid:
            self.subtitle = f"Clients on {bssid}"


class ReconAPDetailScreen(Screen):
    title = "Access Point Data"
    actions = ("Connected Clients", "Targeted Payload", "SCALPEL handshake",
               "Client probe SSIDs")

    def __init__(self, app, ap: recon.AP):
        super().__init__(app)
        self.ap = ap
        self.index = 0
        self._last = 0.0

    def _current(self) -> recon.AP:
        snap = _snapshot(self.app)
        if snap:
            for row in snap["aps"]:
                if row.bssid == self.ap.bssid:
                    return row
        return self.ap

    def on_tick(self, now: float) -> bool:
        if now - self._last >= 1.0:
            self._last = now
            return True
        return False

    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.app.back()
            return True
        if event.key == "up":
            self.index = (self.index - 1) % len(self.actions)
            return True
        if event.key == "down":
            self.index = (self.index + 1) % len(self.actions)
            return True
        if event.key == "enter":
            self._activate(self.actions[self.index])
            return True
        return False

    def _activate(self, action: str) -> None:
        ap = self._current()
        if action == "Connected Clients":
            self.app.push(ReconClientScreen(self.app, ap.bssid))
        elif action == "Targeted Payload":
            from .wifi_target import WifiTargetScreen
            self.app.push(WifiTargetScreen(self.app, _target(ap)))
        elif action == "SCALPEL handshake":
            from ..hardware import scalpel
            from .scalpel import ScalpelTargetScreen
            self.app.push(ScalpelTargetScreen(self.app, scalpel.Target(
                ap.ssid, ap.bssid, str(ap.channel), ap.security,
                ap.signal, len(ap.clients))))
        elif action == "Client probe SSIDs":
            self.app.push(ReconSSIDScreen(self.app, ap.clients))

    def draw(self, c: Canvas) -> None:
        _top_bar(c, self.app, self.title)
        ap = self._current()
        divider = 184
        c.text((theme.PAD, 26), c.fit(ap.ssid or "<hidden>", divider - 10, 12,
                                      bold=True), 12, theme.ACID,
               anchor="lm", bold=True)
        c.text((theme.PAD, 38), ap.bssid, 8, theme.TEXT_FAINT, anchor="lm")
        rows = [
            ("Signal", f"{ap.dbm if ap.dbm is not None else '?'} dBm"),
            ("Encryption", ap.security),
            ("Frequency", f"{ap.frequency or '?'}"),
            ("Channel", str(ap.channel or "?")),
            ("Packets", str(ap.packets)),
            ("Clients", str(len(ap.clients))),
            ("First seen", _stamp(ap.first_seen)),
        ]
        for index, (label, value) in enumerate(rows):
            y = 52 + index * 12
            c.text((theme.PAD, y), label, 9, theme.TEXT_FAINT, anchor="lm")
            c.text((theme.PAD + 76, y), c.fit(value, divider - 86, 9), 9,
                   theme.TEXT, anchor="lm")
        c.line((divider, 24, divider, BOTTOM_Y - 4), fill=theme.LINE_SOFT)
        for index, action in enumerate(self.actions):
            y = 28 + index * 16
            selected = index == self.index
            colour = theme.ACID if selected else theme.TEXT_DIM
            if selected:
                c.text((divider + 6, y), ">", 10, theme.ACID, anchor="lm",
                       bold=True)
            c.text((divider + 16, y), c.fit(action, WIDTH - divider - 22, 10),
                   10, colour, anchor="lm", bold=selected)

        snap = _snapshot(self.app)
        clients = recon.clients_for_bssid(snap, ap.bssid)
        if not clients and ap.clients:
            clients = [recon.Client(mac=mac, bssid=ap.bssid)
                       for mac in sorted(ap.clients)]
        c.line((divider, 86, WIDTH - theme.PAD, 86), fill=theme.LINE_SOFT)
        c.text((divider + 6, 94), f"Clients ({len(ap.clients)})", 9,
               theme.TEXT_DIM, bold=True, anchor="lm")
        if clients:
            for offset, row in enumerate(clients[:3]):
                y = 108 + offset * 13
                c.text((divider + 6, y), row.mac, 8, theme.TEXT, anchor="lm")
                c.text((WIDTH - theme.PAD, y),
                       f"{row.dbm if row.dbm is not None else '?'} dBm",
                       8, theme.TEXT_FAINT, anchor="rm")
            if len(clients) > 3:
                c.text((divider + 6, 145), f"+{len(clients) - 3} more", 8,
                       theme.TEXT_FAINT, anchor="lm")
        elif snap and snap.get("mode") in ("managed", "cached"):
            c.text((divider + 6, 110), "no client MACs", 8,
                   theme.TEXT_FAINT, anchor="lm")
            c.text((divider + 6, 122), "monitor mode needed", 8,
                   theme.TEXT_FAINT, anchor="lm")
        else:
            c.text((divider + 6, 110), "none seen yet", 8,
                   theme.TEXT_FAINT, anchor="lm")
        _bottom_bar(c, self.app, [("up/dn", "Move"), ("enter", "Select"),
                                  ("esc", "Back")])


class ReconClientDetailScreen(Screen):
    title = "Client Data"
    actions = ("Targeted Payload", "Probed SSIDs", "AP details")

    def __init__(self, app, row: recon.Client):
        super().__init__(app)
        self.row = row
        self.index = 0
        self._last = 0.0

    def _current(self) -> recon.Client:
        snap = _snapshot(self.app)
        if snap:
            for item in snap["clients"]:
                if item.mac == self.row.mac:
                    return item
        return self.row

    def _ap(self, row: recon.Client):
        snap = _snapshot(self.app)
        if not snap or not row.bssid:
            return None
        return next((ap for ap in snap["aps"] if ap.bssid == row.bssid), None)

    def on_tick(self, now: float) -> bool:
        if now - self._last >= 1.0:
            self._last = now
            return True
        return False

    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.app.back()
            return True
        if event.key == "up":
            self.index = (self.index - 1) % len(self.actions)
            return True
        if event.key == "down":
            self.index = (self.index + 1) % len(self.actions)
            return True
        if event.key == "enter":
            self._activate(self.actions[self.index])
            return True
        return False

    def _activate(self, action: str) -> None:
        row = self._current()
        ap = self._ap(row)
        if action == "Targeted Payload":
            if ap is None:
                self.app.toast("client has no observed AP")
                return
            from .wifi_target import WifiTargetScreen
            self.app.push(WifiTargetScreen(self.app, _target(ap)))
        elif action == "Probed SSIDs":
            self.app.push(ReconSSIDScreen(self.app, {row.mac}))
        elif action == "AP details":
            if ap is None:
                self.app.toast("AP not in the current snapshot")
                return
            self.app.push(ReconAPDetailScreen(self.app, ap))

    def draw(self, c: Canvas) -> None:
        _top_bar(c, self.app, self.title)
        row = self._current()
        ap = self._ap(row)
        divider = 184
        c.text((theme.PAD, 26), c.fit(row.mac, divider - 10, 12, bold=True),
               12, theme.ACID, anchor="lm", bold=True)
        c.text((theme.PAD, 38), c.fit(row.ssid or row.bssid or "unassociated",
                                     divider - 10, 8), 8, theme.ACID,
               anchor="lm")
        rows = [
            ("BSSID", row.bssid or "unassociated"),
            ("Signal", f"{row.dbm if row.dbm is not None else '?'} dBm"),
            ("Encryption", ap.security if ap else "?"),
            ("Frequency", f"{ap.frequency if ap else '?'}"),
            ("Channel", str(row.channel or "?")),
            ("Packets", str(row.packets)),
            ("Probes", str(row.probes)),
            ("First seen", _stamp(row.first_seen)),
        ]
        for index, (label, value) in enumerate(rows):
            y = 52 + index * 11
            c.text((theme.PAD, y), label, 9, theme.TEXT_FAINT, anchor="lm")
            c.text((theme.PAD + 76, y), c.fit(value, divider - 86, 9), 9,
                   theme.TEXT, anchor="lm")
        c.line((divider, 24, divider, BOTTOM_Y - 4), fill=theme.LINE_SOFT)
        for index, action in enumerate(self.actions):
            y = 28 + index * 16
            selected = index == self.index
            colour = theme.ACID if selected else theme.TEXT_DIM
            if selected:
                c.text((divider + 6, y), ">", 10, theme.ACID, anchor="lm",
                       bold=True)
            c.text((divider + 16, y), c.fit(action, WIDTH - divider - 22, 10),
                   10, colour, anchor="lm", bold=selected)
        _bottom_bar(c, self.app, [("up/dn", "Move"), ("enter", "Select"),
                                  ("esc", "Back")])


class ReconSSIDScreen(ListScreen):
    title = "Probed SSIDs"
    breadcrumb = "Recon / Probes"
    empty_text = "No probe requests observed yet."

    def __init__(self, app, clients: set[str] | None = None):
        super().__init__(app)
        self.clients = {c.lower() for c in clients} if clients else set()
        self._last = 0.0
        self._build()

    def on_enter(self) -> None:
        self.refresh()

    def _rows(self):
        snap = _snapshot(self.app)
        rows = snap["ssids"] if snap else []
        if self.clients:
            rows = [row for row in rows if row.clients & self.clients]
        return rows

    def _build(self) -> None:
        rows = self._rows()
        snap = _snapshot(self.app)
        if snap and snap.get("mode") == "managed":
            self.empty_text = ("Managed scan sees APs only; probe requests need "
                               "a monitor adapter.")
        else:
            self.empty_text = "No probe requests observed yet."
        self.subtitle = f"{len(rows)} networks requested by clients"
        self.set_items([
            MenuItem(row.display, row.detail, status="available", data=row, icon="net")
            for row in rows
        ], keep=True)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_tick(self, now: float) -> bool:
        if super().on_tick(now):
            return True
        if now - self._last >= 2.0:
            self._last = now
            self.refresh()
            return True
        return False

    def on_activate(self, item: MenuItem) -> None:
        row = item.data
        self.app.push(TextScreen(self.app, "Probed SSID", [
            "# probed network",
            f"ssid       {row.ssid or '<broadcast>'}",
            f"probes     {row.count}",
            f"clients    {len(row.clients)}",
            f"last seen  {_stamp(row.last_seen)}",
            "",
            "# clients",
        ] + sorted(row.clients), "Recon / Probe"))


class ReconGraphScreen(ReconScreen):
    """Compatibility alias: the main Recon screen is the graph view."""


def _target(ap: recon.AP) -> dict:
    return {
        "kind": "wifi", "source": "recon", "ssid": ap.ssid,
        "bssid": ap.bssid, "channel": ap.channel,
        "frequency": ap.frequency or "",
        "security": ap.security, "signal_dbm": ap.dbm,
        "signal_percent": ap.signal, "vendor": ap.vendor,
        "clients": len(ap.clients),
    }


def _channel_lines(app) -> list[str]:
    snap = _snapshot(app)
    if not snap:
        return ["No recon data.", "Start Recon or load cached APs first."]
    stats = snap.get("channel_stats") or []
    if not stats:
        return ["No channel activity yet.",
                "Managed scan mode has no per-frame channel counts."]
    total = sum(int(item.get("packets", 0)) for item in stats)
    lines = ["# channel activity", f"frames {total}", "",
             "ch    frames    aps"]
    for item in stats:
        lines.append(f"{str(item.get('channel', '?')):<5} "
                     f"{int(item.get('packets', 0)):>8} "
                     f"{int(item.get('aps', 0)):>5}")
    lines += ["", "# notes",
              "Monitor mode counts every parsed frame.",
              "Managed AP scans only report AP observations."]
    return lines


def _status_lines(app) -> list[str]:
    snap = _snapshot(app)
    mon_ok, mon_note = (True, "simulator") if app.radio_sim else recon.monitor_status()
    lines = [
        "# recon status",
        f"monitor    {mon_ok}  {mon_note}",
        f"managed    {recon.managed_iface() or '-'}",
        f"bands      {_bands_label(app)}",
        "",
        "# adapters",
    ]
    try:
        rows = recon.radio.interface_rows()
    except Exception:
        rows = []
    if not rows:
        lines.append("  none reported by iw")
    for row in rows:
        flags = []
        if row.get("default"):
            flags.append("default")
        if row.get("usb"):
            flags.append("usb")
        if row.get("monitor"):
            flags.append("monitor")
        if row.get("ap"):
            flags.append("ap")
        lines.append(f"  {row.get('name', '?'):<7} {row.get('driver', '?'):<12} "
                     f"{', '.join(flags) or '-'}")
    rc, usb, _ = recon.run(["lsusb"], timeout=4)
    if rc == 0 and usb.strip():
        lines += ["", "# usb"] + usb.splitlines()
    if snap:
        lines += [
            f"mode       {snap['mode']}",
            f"interface  {snap['iface']}",
            f"running    {snap['running']}",
            f"elapsed    {int(snap['elapsed'])}s",
            f"packets    {snap['packets']}",
            f"raw frames {snap.get('raw_frames', 0)}",
            f"parse fail {snap.get('parse_failures', 0)}",
            f"probes     {snap['probes']}",
            f"revision   {snap['revision']}",
        ]
        if snap.get("pcap"):
            lines.append(f"pcap       {snap['pcap']}")
        if snap.get("mode") == "managed":
            lines += [
                f"scans      {snap.get('scan_count', 0)}",
                f"last scan  {snap.get('last_scan_aps', 0)} APs",
            ]
        if snap["errors"]:
            lines += ["", "# errors"] + snap["errors"]
    else:
        lines += ["", "No recon data loaded."]
    lines += [
        "",
        "With a monitor adapter, Recon receives beacons,",
        "probe requests, association frames and data frames",
        "without transmitting.",
        "",
        "Without one, it falls back to a managed AP scan on",
        "the built-in Wi-Fi chip. Managed mode sees access",
        "points but not clients or probe requests, and the",
        "scan itself transmits probe requests.",
        "",
        "Use the Realtek 8812AU/8821AU or another monitor",
        "adapter for the full AP/client/probe view.",
    ]
    return lines
