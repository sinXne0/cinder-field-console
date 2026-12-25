"""Live spectrum waterfall: Wi-Fi channels or an optional RTL-SDR sweep."""

from __future__ import annotations

from PIL import Image

from .. import theme
from ..hardware import spectrum
from ..ui.canvas import Canvas
from ..ui.widgets import MenuItem, draw_bottom_bar, draw_top_bar
from .base import ListScreen, Screen, TextScreen
from .run import run_output


#: Dark -> blue -> teal -> amber -> red, matching the Cinder palette.
_STOPS = (
    (0.00, (7, 9, 14)),
    (0.18, (12, 30, 52)),
    (0.40, (16, 92, 112)),
    (0.60, (30, 196, 170)),
    (0.78, (232, 178, 84)),
    (1.00, (240, 78, 66)),
)


def _ramp(value: float) -> tuple[int, int, int]:
    value = max(0.0, min(1.0, value))
    for index in range(1, len(_STOPS)):
        left, lrgb = _STOPS[index - 1]
        right, rrgb = _STOPS[index]
        if value <= right:
            span = right - left
            amount = (value - left) / span if span else 0.0
            return tuple(int(a + (b - a) * amount)
                         for a, b in zip(lrgb, rrgb))
    return _STOPS[-1][1]


#: One pre-computed RGB triple per level keeps a 320-pixel row cheap.
_LUT = [bytes(_ramp(index / 255.0)) for index in range(256)]


def waterfall_image(rows, width: int, height: int) -> Image.Image:
    """Render history rows into an RGB image, newest at the bottom."""
    width = max(1, int(width))
    height = max(1, int(height))
    selected = list(rows)[-height:]
    body = bytearray()
    for row in selected:
        bins = row.bins or (0.0,)
        if len(bins) == 1:
            bins = (bins[0], bins[0])
        count = len(bins)
        for x in range(width):
            position = (x / (width - 1)) * (count - 1) if width > 1 else 0.0
            low = int(position)
            high = min(low + 1, count - 1)
            amount = position - low
            value = bins[low] * (1.0 - amount) + bins[high] * amount
            level = max(0, min(255, int(value * 255)))
            body += _LUT[level]
    padding = height - len(selected)
    data = bytes(theme.BG) * width * max(0, padding) + bytes(body)
    return Image.frombytes("RGB", (width, height), data)


class SpectrumScreen(Screen):
    arrow_aliases = "zxc"  # keep f = Freeze
    title = "Wi-Fi Spectrum"
    breadcrumb = "Field / Wi-Fi"

    def __init__(self, app):
        super().__init__(app)
        session = getattr(app, "spectrum_session", None)
        if session is None:
            session = spectrum.SpectrumSession(app.paths, sim=app.radio_sim)
            app.spectrum_session = session
        self.session = session
        self._last_tick = 0.0
        self._child = False
        self._start_job = None
        self.cursor = 0
        self._sync_subtitle()

    def _sync_subtitle(self) -> None:
        source = "WI-FI" if self.session.source == "wifi" else "RTL-SDR"
        if self._start_job is not None:
            state = "starting"
        elif self.session.frozen:
            state = "frozen"
        elif self.session.running():
            state = "live"
        elif self.session.rows:
            state = "live history" if self.session.live_seen else "cached"
        else:
            state = "stopped"
        mode = self.session.wifi.mode if self.session.source == "wifi" else "sdr"
        self.subtitle = f"{source} {self.session.band} · {state} · {mode}"

    def hints(self):
        return [("s", "Live"), ("←/→", "Channel"),
                ("a", "APs"), ("?", "More")]

    def on_enter(self) -> None:
        if self.session.source == "wifi" and not self.session.running():
            self.session.preview()
        self._sync_subtitle()

    def on_exit(self) -> None:
        if self._child:
            # A detail/help/export screen is on top. Keep the live scan going
            # so returning does not wipe the waterfall.
            self._child = False
            return
        if self._start_job is not None:
            try:
                self._start_job.cancel()
            except Exception:
                pass
            self._start_job = None
        self.session.stop()

    def _push_child(self, screen) -> None:
        self._child = True
        self.app.push(screen)

    def _start(self) -> None:
        if self.session.source == "wifi":
            self.app.require_active(
                "",
                "Start a Wi-Fi channel spectrum. It performs local Wi-Fi scans "
                "(probe requests) and writes nothing until you export.",
                self._do_start)
        else:
            self._do_start()

    def _do_start(self) -> None:
        self._start_job = self.app.start_job(
            "Spectrum start", lambda job: self.session.start(), timeout=60)
        self.app.toast("starting monitor/scan…")
        self._sync_subtitle()
        self.app.invalidate()

    def on_key(self, event) -> bool:
        key = event.key
        if key == "esc":
            self.app.back()
            return True
        if key == "?" or key == "help":
            self._push_child(TextScreen(
                self.app, "Spectrum", _help_lines(), "Spectrum / Help"))
            return True
        if key in ("left", "right"):
            latest = self.session.latest()
            channels = list((latest.meta.get("channels") if latest else []) or [])
            if channels:
                step = -1 if key == "left" else 1
                self.cursor = max(0, min(len(channels) - 1, self.cursor + step))
                self.app.invalidate()
            return True
        if key == "enter":
            latest = self.session.latest()
            channels = list((latest.meta.get("channels") if latest else []) or [])
            if latest is None or not channels:
                self.app.toast("no Wi-Fi channel data yet")
                return True
            channel = channels[min(self.cursor, len(channels) - 1)]
            self._push_child(TextScreen(
                self.app, f"Channel {channel}",
                _selected_lines(latest, self.cursor),
                "Spectrum / Channel"))
            return True
        if key == "l":
            latest = self.session.latest()
            if latest is None or latest.meta.get("kind") != "wifi":
                self.app.toast("no Wi-Fi channel data yet")
                return True
            self._push_child(TextScreen(
                self.app, "Channels", _channel_lines(latest),
                "Spectrum / Channels"))
            return True
        if key == "s":
            if self._start_job is not None:
                self.app.toast("already starting")
                return True
            if self.session.running():
                self.session.stop()
                self.app.toast("spectrum stopped")
            else:
                self._start()
            self._sync_subtitle()
            self.app.invalidate()
            return True
        if key == "i":
            running = self.session.running()
            if running:
                self.session.stop()
            mode = self.session.toggle_wifi_mode()
            self.app.toast(f"Wi-Fi mode: {mode}" + (" · press S" if running else ""))
            self._sync_subtitle()
            self.app.invalidate()
            return True
        if key == "h":
            dwell = self.session.cycle_dwell()
            self.app.toast(f"hop dwell {dwell:.2f}s")
            self.app.invalidate()
            return True
        if key == "a":
            latest = self.session.latest()
            if latest is None or latest.meta.get("kind") != "wifi":
                self.app.toast("no Wi-Fi APs yet")
                return True
            self._push_child(SpectrumAPScreen(self.app, self.session))
            return True
        if key == "m":
            before = self.session.source
            after = self.session.cycle_source()
            if after == before:
                ok, why = self.session.sdr.available()
                self.app.toast(f"SDR unavailable: {why}" if not ok else "no other source")
            else:
                self.app.toast(f"source: {after}")
            self.cursor = 0
            if after == "wifi" and not self.session.running():
                self.session.preview()
            self._sync_subtitle()
            self.app.invalidate()
            return True
        if key == "b":
            self.cursor = 0
            band = self.session.cycle_band()
            if self.session.source == "wifi" and not self.session.running():
                self.session.preview()
            self.app.toast(f"band: {band}")
            self._sync_subtitle()
            self.app.invalidate()
            return True
        if key == "f":
            self.session.frozen = not self.session.frozen
            self.app.toast("frozen" if self.session.frozen else "live")
            self._sync_subtitle()
            self.app.invalidate()
            return True
        if key == "e":
            if not self.session.rows:
                self.app.toast("nothing to export yet")
                return True
            self._child = True
            run_output(self.app, "Spectrum export",
                       lambda job: self.session.export(job),
                       "Spectrum / Export", timeout=30)
            return True
        return False

    def on_tick(self, now: float) -> bool:
        if self._start_job is not None:
            if not self._start_job.done:
                return True
            job, self._start_job = self._start_job, None
            if job.error:
                self.app.toast(job.error[:70])
            else:
                result = job.result if isinstance(job.result, tuple) else (False, "")
                _ok, why = result
                self.app.toast(str(why)[:70])
            self._sync_subtitle()
            self.app.invalidate()
            return True
        if now - self._last_tick < 0.55:
            return False
        self._last_tick = now
        if not self.session.running() or self.session.frozen:
            return False
        self.session.sample()
        self._sync_subtitle()
        self.app.invalidate()
        return True

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        self._sync_subtitle()
        self.draw_header(c)
        x0, y0, x1, y1 = self.body_rect()
        stats = self.session.status()

        image_h = max(20, (y1 - y0) - 40)
        latest = self.session.latest()
        cached_only = (latest is not None and not stats["running"]
                       and latest.meta.get("cached")
                       and len(self.session.rows) <= 2)
        if cached_only:
            self._draw_cached(c, latest, x0, y0, x1, image_h)
            if latest.meta.get("aps", 0) == 0:
                c.text(((x0 + x1) // 2, y0 + image_h // 2),
                       "no cached APs · S to scan live", theme.SMALL_FONT,
                       theme.TEXT_FAINT, anchor="mm")
        else:
            image = waterfall_image(self.session.rows, x1 - x0 + 1, image_h)
            c.image.paste(image, (x0, y0))
            self._draw_hold(c, x0, y0, x1, image_h)
        c.rect((x0 - 1, y0 - 1, x1 + 1, y0 + image_h), outline=theme.LINE)

        if latest is None:
            c.text(((x0 + x1) // 2, y0 + image_h // 2),
                   "waiting for a scan" if stats["running"] else "press S to start",
                   theme.BODY_FONT, theme.TEXT_FAINT, anchor="mm")
        else:
            if (latest.meta.get("kind") == "wifi"
                    and latest.meta.get("aps", 0) == 0 and not cached_only):
                message = ("monitor warming up · managed fallback follows"
                           if stats["running"] and stats["mode"] == "monitor"
                           else "no APs seen · press S for a live scan")
                c.text(((x0 + x1) // 2, y0 + image_h // 2),
                       c.fit(message, x1 - x0 - 10, theme.SMALL_FONT),
                       theme.SMALL_FONT, theme.TEXT_FAINT, anchor="mm")
            bins = latest.bins or (0.0,)
            if len(bins) > 1:
                peak_x = x0 + int((latest.peak_index / (len(bins) - 1)) *
                                  max(1, x1 - x0))
                c.rect((peak_x - 1, y0, peak_x + 1, y0 + 3), fill=theme.AMBER)
            tick_y = y0 + image_h + 2
            for fraction, label in latest.ticks:
                tx = x0 + int(fraction * max(1, x1 - x0))
                c.text((tx, tick_y), label, theme.SMALL_FONT,
                       theme.TEXT_FAINT, anchor="ma" if fraction > 0.05 else "la")
            channels = list(latest.meta.get("channels") or [])
            if channels:
                self.cursor = max(0, min(self.cursor, len(channels) - 1))
                if len(channels) > 1:
                    cx = x0 + int(self.cursor / (len(channels) - 1)
                                  * max(1, x1 - x0))
                else:
                    cx = x0
                c.line((cx, y0, cx, y0 + image_h - 1),
                       fill=theme.ACID, width=1)
                c.rect((cx - 1, y0, cx + 1, y0 + 2), fill=theme.ACID)

        stat_y = y1 - 6
        if latest is not None:
            channels = list(latest.meta.get("channels") or [])
            if channels:
                self.cursor = max(0, min(self.cursor, len(channels) - 1))
                index = self.cursor
                counts = list(latest.meta.get("counts") or [])
                values = list(latest.values)
                left = (f"ch {channels[index]} · "
                        f"{counts[index] if index < len(counts) else 0} APs · "
                        f"{values[index]:.0f} dBm")
                colour = theme.ACID
            else:
                left = f"peak {latest.peak_label}  {latest.peak_dbm:.0f} dBm"
                colour = theme.AMBER
            c.text((x0, stat_y), left, theme.SMALL_FONT, colour, anchor="lm")
            if latest.meta.get("kind") == "wifi":
                right = (f"{latest.meta.get('aps', 0)} APs · best ch "
                         f"{latest.meta.get('best_channel', '-')}")
            else:
                right = f"{len(latest.values)} bins · {latest.band}"
            c.text((x1, stat_y), right, theme.SMALL_FONT,
                   theme.TEXT_DIM, anchor="rm")
            metric_y = y1 - 18
            if latest.meta.get("kind") == "wifi":
                if latest.meta.get("metric") == "airtime":
                    interference = latest.meta.get("interference") or []
                    congested = latest.meta.get("congested") or []
                    text = (f"noise {stats['noise']} dBm · "
                            f"busy {stats['busy']:.0f}% · "
                            f"best ch {stats['best']}")
                    colour = theme.TEXT_DIM
                    if interference:
                        text += " · interference ch " + ",".join(
                            str(ch) for ch in interference[:3])
                        colour = theme.RED
                    elif congested:
                        text += " · congested ch " + ",".join(
                            str(ch) for ch in congested[:3])
                        colour = theme.AMBER
                else:
                    text = "signal only · no survey counters"
                    colour = theme.TEXT_FAINT
                c.text((x0, metric_y), c.fit(text, x1 - x0, theme.SMALL_FONT),
                       theme.SMALL_FONT, colour, anchor="lm")
        if stats["frozen"]:
            c.text((x1, y0 + 2), "FROZEN", theme.SMALL_FONT, theme.AMBER,
                   bold=True, anchor="ra")
        elif stats["running"]:
            c.text((x1, y0 + 2), "LIVE", theme.SMALL_FONT, theme.ACID,
                   bold=True, anchor="ra")
        elif self.session.rows:
            label = "PAUSED" if stats["live_seen"] else "CACHED"
            c.text((x1, y0 + 2), label, theme.SMALL_FONT, theme.TEXT_DIM,
                   bold=True, anchor="ra")
        if stats["error"]:
            c.text((x0, y0 + 12), c.fit(stats["error"], x1 - x0 - 8,
                                       theme.SMALL_FONT),
                   theme.SMALL_FONT, theme.RED)
        if stats["source"] == "wifi":
            self.right_hint = (f"{stats['mode']} {stats['iface']} "
                               f"{stats['dwell']:.2f}s")
        else:
            self.right_hint = f"{stats['source']} {stats['band']}"
        draw_bottom_bar(c, self)


    def _draw_hold(self, c: Canvas, x0: int, y0: int, x1: int,
                   height: int) -> None:
        """Amber max-hold envelope across the visible history."""
        rows = list(self.session.rows)
        if len(rows) < 2:
            return
        count = len(rows[-1].bins)
        if count < 2:
            return
        for index in range(count):
            peak = max((row.bins[index] if index < len(row.bins) else 0.0)
                       for row in rows)
            x = x0 + int(index / (count - 1) * max(1, x1 - x0))
            y = y0 + height - 1 - int(peak * max(1, height - 2))
            c.rect((x - 1, y - 1, x + 1, y + 1), fill=theme.AMBER)

    def _draw_cached(self, c: Canvas, row: spectrum.SpectrumRow,
                     x0: int, y0: int, x1: int, height: int) -> None:
        """A cached scan is a snapshot, so draw bars instead of fake history."""
        c.rect((x0, y0, x1, y0 + height), fill=theme.PANEL)
        bins = row.bins or (0.0,)
        count = len(bins)
        width = x1 - x0 + 1
        gap = 2 if count <= 16 else 0
        bar_w = max(1, (width - (count - 1) * gap) // max(1, count))
        base = y0 + height - 1
        for index, value in enumerate(bins):
            bx = x0 + index * (bar_w + gap)
            bar_h = max(1, int(value * (height - 2)))
            c.rect((bx, base - bar_h, bx + bar_w - 1, base),
                   fill=_ramp(value))
        c.line((x0, base, x1, base), fill=theme.LINE)


def _selected_lines(row: spectrum.SpectrumRow, index: int) -> list[str]:
    meta = row.meta
    channels = list(meta.get("channels") or [])
    if not channels:
        return ["# no channel data"]
    index = max(0, min(index, len(channels) - 1))
    channel = channels[index]
    counts = list(meta.get("counts") or [])
    noise = list(meta.get("noise") or [])
    busy = list(meta.get("busy") or [])
    bss_load = list(meta.get("bss_load") or [])
    clients = list(meta.get("clients") or [])
    widths = list(meta.get("widths") or [])
    width = "/".join(str(value) for value in
                     (widths[index] if index < len(widths) else []) if value)
    lines = [
        f"# channel {channel}",
        f"APs       {counts[index] if index < len(counts) else 0}",
        f"strongest {row.values[index]:.0f} dBm",
        f"noise     {noise[index] if index < len(noise) else '?'} dBm",
        f"busy      {busy[index]:.0f}%" if index < len(busy) else "busy      ?",
        f"BSS load  {bss_load[index]:.0f}%" if index < len(bss_load) else "BSS load  ?",
        f"clients   {clients[index] if index < len(clients) else 0}",
        f"width     {width or '-'}",
        "",
        "# APs on this channel",
    ]
    rows = [ap for ap in meta.get("ap_rows") or []
            if int(ap.get("channel") or -1) == int(channel)]
    if not rows:
        lines.append("none")
    for ap in rows[:16]:
        lines.append(f"{ap.get('dbm', 0):>5.0f}  {ap.get('bssid', '')}  "
                     f"{str(ap.get('security', 'open')):<8}  "
                     f"{str(ap.get('ssid', ''))[:18]}")
    lines += ["", "Left/right changes channels; Enter opens", "the selected one."]
    return lines


class SpectrumAPScreen(ListScreen):
    title = "Access points"
    breadcrumb = "Spectrum / APs"
    empty_text = "No APs in the current scan."

    def __init__(self, app, session):
        super().__init__(app)
        self.session = session
        self._last = 0.0

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        row = self.session.latest()
        aps = list((row.meta.get("ap_rows") if row else []) or [])
        items = []
        for ap in aps:
            detail = (f"ch{ap.get('channel', '?')} "
                      f"{ap.get('dbm', 0):.0f}dBm "
                      f"{ap.get('security', 'open')} "
                      f"{ap.get('clients', 0)}c")
            items.append(MenuItem(
                str(ap.get("ssid") or "<hidden>"), detail,
                status="available", icon="wifi", data=ap))
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        self.app.push(TextScreen(
            self.app, str(item.data.get("ssid") or "<hidden>"),
            _ap_detail_lines(item.data), "Spectrum / AP"))

    def on_tick(self, now: float) -> bool:
        if self.session.running() and now - self._last >= 1.0:
            self._last = now
            self.refresh()
            return True
        return False


def _ap_detail_lines(ap: dict) -> list[str]:
    util = int(ap.get("utilization") or 0)
    width = f"{ap.get('width')} MHz" if ap.get("width") else "unknown"
    return [
        "# access point",
        f"ssid       {ap.get('ssid') or '<hidden>'}",
        f"bssid      {ap.get('bssid') or '?'}",
        f"channel    {ap.get('channel') or '?'}",
        f"frequency  {ap.get('frequency') or '?'} MHz",
        f"signal     {ap.get('dbm', 0):.0f} dBm",
        f"security   {ap.get('security') or 'open'}",
        f"width      {width}",
        f"clients    {ap.get('clients', 0)} (AP BSS Load)",
        f"BSS load   {util * 100 / 255.0:.0f}%" if util else "BSS load   -",
        f"vendor     {ap.get('vendor') or 'unknown'}",
        "",
        "Left/right in Spectrum selects a channel.",
        "A lists all APs; L lists channels.",
    ]


def _ap_lines(row: spectrum.SpectrumRow) -> list[str]:
    meta = row.meta
    rows = meta.get("ap_rows") or []
    lines = [
        f"# {row.band} access points ({len(rows)})",
        f"source {meta.get('iface', '-')} · mode {meta.get('mode', '-')}",
        "",
        "  dBm ch  security width cli ssid",
    ]
    if not rows:
        lines.append("  no APs visible")
    for ap in rows:
        width = f"{ap.get('width')}M" if ap.get("width") else "-"
        lines.append(
            f"{ap.get('dbm', 0):>5.0f} {str(ap.get('channel', '?')):<3} "
            f"{str(ap.get('security', 'open')):<8} {width:<5} "
            f"{ap.get('clients', 0):>3} {str(ap.get('ssid', ''))[:17]}")
        if ap.get("bssid"):
            lines.append(f"      {ap['bssid']}")
    lines += [
        "",
        "A monitor adapter shows every AP it hears.",
        "The internal radio is 2.4 GHz only and uses",
        "a managed scan; it cannot hop in monitor mode.",
    ]
    return lines


def _channel_lines(row: spectrum.SpectrumRow) -> list[str]:
    meta = row.meta
    channels = list(meta.get("channels") or [])
    counts = list(meta.get("counts") or [])
    noise = list(meta.get("noise") or [])
    busy = list(meta.get("busy") or [])
    bss_load = list(meta.get("bss_load") or [])
    clients = list(meta.get("clients") or [])
    widths = list(meta.get("widths") or [])
    lines = [
        f"# {row.band}",
        f"source {meta.get('iface', '-')} · mode {meta.get('mode', '-')}",
        ("airtime from iw survey dump" if meta.get("metric") == "airtime"
         else "signal only; driver did not report survey counters"),
        f"best ch {meta.get('best_channel', '-')}  "
        f"score {meta.get('best_score', '-')}",
        "interference: " + (", ".join(
            f"ch{channel}" for channel in meta.get("interference") or [])
            or "none detected"),
        "congested: " + (", ".join(
            f"ch{channel}" for channel in meta.get("congested") or [])
            or "none"),
        "",
        "ch  APs   dBm  noise  busy  util  cli width",
    ]
    for index, channel in enumerate(channels):
        width = "/".join(str(value) for value in
                         (widths[index] if index < len(widths) else []) if value)
        lines.append(
            f"{channel:>3} {counts[index]:>4} {row.values[index]:>5.0f} "
            f"{noise[index]:>5} {busy[index]:>4.0f}% "
            f"{bss_load[index]:>4.0f}% {clients[index]:>4} {width or '-':>5}")
    lines += [
        "",
        "# security",
    ]
    security = meta.get("security") or {}
    if security:
        for label, count in sorted(security.items()):
            lines.append(f"  {label:<10} {count}")
    else:
        lines.append("  no APs in this snapshot")
    lines += ["", "# APs"]
    rows = meta.get("ap_rows") or []
    if rows:
        for ap in rows[:12]:
            width = f"{ap.get('width')}MHz" if ap.get("width") else "-"
            lines.append(
                f"{ap.get('dbm', 0):>5.0f} ch{ap.get('channel', '?'):<3} "
                f"{str(ap.get('security', 'open')):<8} {width:<6} "
                f"{str(ap.get('ssid', ''))[:18]}")
    else:
        lines.append("  no APs cached/visible")
    lines += [
        "",
        "Columns: APs, strongest dBm, noise dBm,",
        "survey busy %, AP BSS Load %, clients,",
        "channel width.  Lower best score is better.",
    ]
    return lines


def _help_lines() -> list[str]:
    return [
        "# Wi-Fi Spectrum",
        "A live view of nearby Wi-Fi activity.",
        "",
        "# Wi-Fi source",
        "Each column is a 2.4/5 GHz channel.",
        "Colour blends AP signal with real airtime",
        "busy from the driver survey counters, so a",
        "busy channel with weak APs still shows up.",
        "",
        "Opening the screen loads a cached scan and",
        "survey snapshot, so you see Wi-Fi immediately.",
        "S starts a live scan (active, confirmed).",
        "",
        "Managed scan is the default and uses the",
        "connected radio. Press I to try monitor mode",
        "with a monitor-capable USB adapter; press S",
        "to start again. A monitor adapter that sees no",
        "APs falls back to managed mode automatically.",
        "",
        "Left/right selects a channel; Enter opens",
        "that channel. L opens the full channel table;",
        "A opens the AP list; H changes hop dwell.",
        "The footer shows the selected channel's APs",
        "and signal; the metric line shows noise, busy",
        "and the best channel.",
        "",
        "# RTL-SDR source",
        "If rtl_power is installed and a compatible",
        "dongle is attached, M switches to a real",
        "frequency sweep. Presets: FM, AIR, 433,",
        "868, 915 and 2.4G. Receive-only.",
        "",
        "# Keys",
        "S live   I mode   B band   L channels   A APs",
        "H hop    F freeze  M source  E export",
        "? help   Esc back",
        "",
        "Exports go to /var/lib/cinder/spectrum.",
        "The built-in radio cannot show a true FFT;",
        "the Wi-Fi view is channel occupancy, AP",
        "load and airtime, not a raw SDR spectrum.",
    ]
