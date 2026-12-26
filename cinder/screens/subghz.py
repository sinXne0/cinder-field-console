"""Sub-GHz screens: CC1101 capture, capture library, replay and band picker."""

from __future__ import annotations

import dataclasses
import itertools
from .. import theme
from ..hardware import subghz, subghz_packs
from ..ui.canvas import Canvas
from ..ui.widgets import MenuItem, draw_bottom_bar, draw_top_bar
from .base import ListScreen, Screen, TextScreen

_HELP = [
    "# Sub-GHz (Cap CC1101)",
    "Raw ASK/OOK capture and replay.",
    "",
    "The cap shares the top expansion",
    "slot with the LoRa cap. Power the",
    "device OFF before swapping caps.",
    "",
    "# Capture",
    "Select a band matching the antenna",
    "screwed onto the cap, start Listen,",
    "then press the remote once.  Cinder",
    "keeps the strongest burst.",
    "",
    "# Replay",
    "Open a capture and choose Transmit.",
    "One confirm click sends it once.",
    "Replay only signals you own or are",
    "authorized to test.",
    "",
    "# Limits",
    "This is fixed-code capture/replay.",
    "It does not jam, generate noise, or",
    "defeat rolling codes.  Check local",
    "radio regulations before transmitting.",
    "",
    "# Pack store",
    "Field → Sub-GHz → Pack store.",
    "Host your own packs.json and ZIP",
    "on GitHub, then install from there.",
    "Cinder verifies SHA-256 and dedupes.",
    "",
    "# Bands",
    "315/433/868/915 MHz.  Use the",
    "matching RP-SMA antenna; the wrong",
    "antenna gives very short range.",
]


class SubGhzScreen(ListScreen):
    title = "Sub-GHz"
    breadcrumb = "Field / Sub-GHz"
    subtitle = "Cap CC1101 raw OOK capture and replay."
    key_hints = (("up/down", "Move"), ("enter", "Select"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.session = getattr(app, "subghz", None)
        if self.session is None:
            self.session = subghz.SubGhzSession(app.paths)
            app.subghz = self.session

    def on_enter(self) -> None:
        self.refresh()

    def _import_path(self, text: str) -> None:
        from pathlib import Path as _Path
        path = _Path(text.strip()).expanduser()
        rate = self.RATES[self.rate_index]
        store = self.store
        try:
            if path.is_dir():
                result = store.import_directory(path, sample_rate=rate)
                self.app.toast(
                    f"{result['imported']} new · {result['duplicate']} dup · "
                    f"{result['failed']} failed")
            elif path.is_file():
                _saved, status = store.import_file(path, sample_rate=rate)
                self.app.toast(f"imported {path.name}" if status == "imported"
                               else status[:60])
            else:
                self.app.toast(f"not on device: {path}")
        except Exception as exc:
            self.app.toast(str(exc)[:60])
        self.refresh()

    def refresh(self) -> None:
        snap = self.session.snapshot()
        store = subghz.CaptureStore(self.app.paths)
        capture_count = len(store.list()) + sum(
            row["count"] for row in store.pack_bundles())
        status = ("ready" if snap["ready"] else
                  "degraded" if "seat the Cap" in (snap["error"] or "") else
                  "unverified")
        detail = (f"v0x{snap['version']:02X} · {snap['freq_mhz']:g} MHz"
                  if snap["ready"] else
                  (snap["error"] or "probe the cap")[:40])
        items = [
            MenuItem("Listen / capture", detail,
                     status=status, enabled=snap["ready"],
                     reason="seat the Cap CC1101 and retry", icon="wifi"),
            MenuItem("Captures / replay", f"{capture_count} signals",
                     status="available", icon="logs"),
            MenuItem("Import files", "Flipper .sub + HackRF IQ",
                     status="available", icon="usb"),
            MenuItem("Pack store", "your GitHub catalog",
                     status="available", icon="net"),
            MenuItem("Frequency", f"{snap['freq_mhz']:g} MHz · match antenna",
                     status="available", icon="settings"),
            MenuItem("Probe cap", "power + read CC1101 ID",
                     status="available", icon="power"),
            MenuItem("Official SubG Chat", "stock Cap CC1101 chat",
                     status="available", icon="net"),
            MenuItem("Official NFC reader", "stock Cap CC1101 NFC",
                     status="available", icon="shield"),
            MenuItem("How it works", "OOK, replay, legal limits",
                     status="available", icon="help"),
        ]
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Official SubG Chat":
            from ..hardware import apps
            apps.launch(self.app, "SubG Chat")
            return
        if item.label == "Official NFC reader":
            from ..hardware import apps
            apps.launch(self.app, "NFC")
            return
        if item.label == "Listen / capture":
            self.app.push(SubGhzListenScreen(self.app))
        elif item.label.startswith("Captures"):
            self.app.push(SubGhzCapturesScreen(self.app))
        elif item.label == "Import files":
            self.app.push(SubGhzImportScreen(self.app))
        elif item.label == "Pack store":
            self.app.push(SubGhzPacksScreen(self.app))
        elif item.label == "Frequency":
            self.app.push(SubGhzFrequencyScreen(self.app))
        elif item.label == "Probe cap":
            self.app.confirm(
                "Probe Cap CC1101",
                "Seat the Cap CC1101 with the device powered OFF. "
                "The Cap shares the slot with the LoRa cap. Probe now?",
                "Probe", self._probe)
        elif item.label == "How it works":
            self.app.push(TextScreen(self.app, "Sub-GHz help", _HELP,
                                     "Field / Sub-GHz / Help"))

    def _probe(self) -> None:
        result = self.session.probe()
        if result["ready"]:
            self.app.toast(f"CC1101 v0x{result['version']:02X} ready")
        else:
            self.app.toast((result["error"] or "CC1101 not found")[:60])
        self.refresh()


class SubGhzListenScreen(Screen):
    title = "Sub-GHz capture"
    breadcrumb = "Field / Sub-GHz / Listen"
    subtitle = "Press and hold the remote while listening."
    arrow_aliases = False

    def __init__(self, app):
        super().__init__(app)
        self.session = getattr(app, "subghz", None)
        self._last = 0.0
        self._last_status = None
        self._last_revision = None
        self._started = False

    def on_enter(self) -> None:
        # Only arm on first entry: returning from a child screen must not
        # erase a capture the operator is about to save.
        if self._started:
            return
        self._started = True
        self._last_revision = None
        if self.session is not None:
            self.session.start_listen(0.0)

    def on_removed(self) -> None:
        if self.session is not None:
            self.session.stop()

    def on_tick(self, now: float) -> bool:
        if self.session is None:
            return False
        snap = self.session.snapshot()
        revision = snap.get("revision")
        if revision != self._last_revision:
            self._last_revision = revision
            self._last = now
            return True
        status = snap.get("status")
        if status != self._last_status:
            self._last_status = status
            self._last = now
            return True
        if status != "listening":
            return False
        if now - self._last < 0.35:
            return False
        self._last = now
        return True

    def hints(self):
        return [("s", "Save"), ("r", "Again"), ("x", "Stop"),
                ("esc", "Back")]

    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.app.back()
            return True
        if event.key == "s":
            self._save()
            return True
        if event.key == "r":
            if self.session is None:
                self.app.toast("no CC1101 session")
                return True
            self.session.start_listen(0.0)
            self.app.toast("listening again · old signal ignored")
            self.app.invalidate()
            return True
        if event.key == "f":
            self.app.push(SubGhzFrequencyScreen(self.app))
            return True
        if event.key == "x":
            if self.session is not None:
                self.session.stop()
            self.app.toast("listening stopped")
            return True
        return False

    def _save(self) -> None:
        if self.session is None:
            self.app.toast("no CC1101 session")
            return
        try:
            path = self.session.save_latest()
        except (subghz.SubGhzError, OSError) as exc:
            self.app.toast(str(exc))
            return
        self.app.toast(f"saved {path.name}")
        stop = getattr(self.session, "stop", None)
        if callable(stop):
            try:
                stop()
            except Exception:
                pass
        self._started = False
        self._last_revision = None
        self.app.push(SubGhzCapturesScreen(self.app))

    # -- drawing ---------------------------------------------------------
    _STATES = {
        "listening": ("LIVE", theme.ACID),
        "detected": ("LOCK", theme.ACID),
        "idle": ("IDLE", theme.TEXT_DIM),
        "no signal": ("READY", theme.AMBER),
        "error": ("ERROR", theme.RED),
    }

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        if self.session is None:
            draw_bottom_bar(c, self)
            return
        snap = self.session.snapshot()
        x0, x1 = theme.PAD, theme.WIDTH - theme.PAD
        top = theme.TOP_H + 1

        # header: big frequency, state pill ------------------------------
        freq = f"{snap['freq_mhz']:g}"
        c.text((x0, top), freq, 20, theme.TEXT, bold=True)
        fw = c.text_width(freq, 20, bold=True)
        c.text((x0 + fw + 5, top + 9), "MHz", 9, theme.TEXT_DIM, mono=True)
        mw = c.text_width("MHz", 9, mono=True)
        power = snap.get("power_dbm")
        desc = "OOK" + (f" · {power:g} dBm" if power is not None else "")
        c.text((x0 + fw + mw + 13, top + 10), desc, 8, theme.TEXT_FAINT,
               mono=True)
        label, colour = self._STATES.get(snap["status"],
                                         (snap["status"].upper() or "IDLE",
                                          theme.AMBER))
        self._pill(c, x1, top, label, colour)
        c.text((x1, top + 18), f"CC1101 0x{snap['version']:02X}", 7,
               theme.TEXT_FAINT, anchor="ra", mono=True)
        c.rect((x0, top + 25, x1, top + 25), fill=theme.LINE_SOFT)

        detected = bool(snap.get("latest")) and snap["status"] != "error"
        if detected:
            self._draw_result(c, snap, top, x0, x1)
        else:
            self._draw_listening(c, snap, top, x0, x1)

        # status row -----------------------------------------------------
        elapsed = snap.get("elapsed", 0.0)
        if detected:
            live_age = snap.get("activity_age")
            live_now = (snap["status"] == "listening"
                        and live_age is not None and live_age < 1.0
                        and snap.get("rssi") is not None
                        and snap["rssi"] >= -78)
            if snap["status"] == "listening":
                if live_now:
                    state_label, detail, hint = "SIGNAL", "live · s saves", "hold remote"
                else:
                    state_label, detail, hint = "HELD", "s save · r again", "x stop"
            elif snap["status"] == "detected":
                state_label, detail, hint = "SIGNAL HELD", "s save · r again", "x stop"
            else:
                state_label, detail, hint = "STOPPED", "s save", "r again"
        elif snap["status"] == "listening":
            rssi_now = snap.get("rssi")
            strong_now = rssi_now is not None and rssi_now >= -78
            activity_now = (strong_now
                            and (snap.get("activity_age") or 99) < 1.0)
            if snap.get("recent_capture"):
                state_label, detail, hint = "SIGNAL", "s saves raw", "r again"
            elif activity_now:
                state_label, detail, hint = "SIGNAL", "analyzing", "hold remote"
            else:
                state_label, detail, hint = f"{elapsed:.1f} s", "", "hold remote"
        elif snap["status"] == "no signal":
            state_label, detail, hint = "NO SIGNAL", "r to retry", "r again"
        elif snap["status"] == "error":
            state_label = "ERROR"
            detail = (snap.get("error") or "")[:40]
            hint = "r retry"
        else:
            state_label, detail, hint = "STOPPED", "r to listen", "r again"
        mid = top + 126
        c.draw.ellipse((x0 + 2, mid - 2, x0 + 6, mid + 2), fill=colour)
        c.text((x0 + 11, mid), state_label, 9, colour, bold=True, anchor="lm")
        if detail:
            dx = x0 + 11 + c.text_width(state_label, 9, bold=True) + 8
            c.text((dx, mid + 1), c.fit(detail, x1 - dx - 78, 8),
                   8, theme.TEXT_DIM, anchor="lm")
        c.text((x1, mid + 1), hint, 7, theme.TEXT_FAINT, anchor="rm")
        draw_bottom_bar(c, self)

    def _draw_listening(self, c: Canvas, snap: dict, top: int,
                        x0: int, x1: int) -> None:
        box = (x0, top + 27, x1, top + 119)
        c.draw.rounded_rectangle(box, radius=5, fill=theme.PANEL,
                                 outline=theme.LINE_SOFT)
        mid = (x0 + x1) // 2
        status = snap["status"]
        rssi = snap.get("rssi")
        colour = self._rssi_colour(rssi)
        strong_now = rssi is not None and rssi >= -78
        activity_now = (strong_now
                        and (snap.get("activity_age") or 99) < 1.0)
        if status == "listening" and snap.get("recent_capture"):
            title = "SIGNAL READY"
            sub = "s saves this burst · r again"
            title_colour = theme.ACID
        elif status == "listening" and activity_now:
            title = "SIGNAL DETECTED"
            sub = "analyzing · hold it steady"
            title_colour = theme.ACID
        elif status == "listening":
            title, sub, title_colour = "LISTENING", "Hold the remote near the cap", theme.TEXT
        elif status == "error":
            title = "ERROR"
            sub = (snap.get("error") or "cap not responding")[:44]
            title_colour = theme.RED
        elif status == "idle":
            title, sub, title_colour = "STOPPED", "Press r to listen again", theme.TEXT_DIM
        else:
            title, sub, title_colour = "NO SIGNAL", "Press r to try again", theme.AMBER

        if status == "listening":
            c.draw.ellipse((mid - 3, top + 33, mid + 3, top + 39),
                           fill=theme.ACID)
        c.text((mid, top + 51), c.fit(title, x1 - x0 - 24, 16, bold=True),
               16, title_colour, bold=True, anchor="mm")
        c.text((mid, top + 68), c.fit(sub, x1 - x0 - 30, 9), 9,
               theme.TEXT_DIM, anchor="mm")
        base = top + 86
        c.line((x0 + 16, base, x1 - 16, base), fill=theme.ACCENT_DIM)
        if status == "listening":
            span = max(1, x1 - x0 - 32)
            sx = x0 + 16 + int((self.app.time_now * 55) % span)
            c.line((sx, base - 9, sx, base + 5), fill=theme.ACCENT)
        c.text((x0 + 16, top + 97), "RSSI", 7, theme.TEXT_FAINT, bold=True)
        c.text((x0 + 16, top + 104),
               f"{rssi if rssi is not None else '--'} dBm", 12, colour,
               bold=True)
        self._level_meter(c, x1 - 100, top + 104, 84, rssi)
        c.text((x1 - 16, top + 97), "LEVEL", 7, theme.TEXT_FAINT,
               bold=True, anchor="ra")

    def _draw_result(self, c: Canvas, snap: dict, top: int,
                     x0: int, x1: int) -> None:
        self._wave(c, snap, (x0, top + 27, x1, top + 79))
        live_age = snap.get("activity_age")
        live = (snap["status"] == "listening"
                and live_age is not None and live_age < 1.0)
        rssi = snap.get("rssi") if live else snap.get("latest_rssi")
        if rssi is None:
            rssi = snap.get("rssi")
        self._signal_card(c, (x0, top + 82, x0 + 112, top + 119),
                          rssi, self._rssi_colour(rssi))
        protocol = snap.get("latest_protocol") or "RAW"
        bits = snap.get("latest_bits", 0)
        code = snap.get("latest_code", "")
        self._chip(c, (x0 + 118, top + 82, x1, top + 98),
                   "PROTOCOL", protocol,
                   theme.ACCENT if snap.get("latest_protocol") else theme.TEXT,
                   f"{bits} bit" if bits else "")
        self._chip(c, (x0 + 118, top + 101, x1, top + 119),
                   "KEY", code or "raw pulse train",
                   theme.TEXT if code else theme.TEXT_DIM, "",
                   mono=bool(code))

    def _level_meter(self, c: Canvas, x: int, y: int, width: int,
                     rssi) -> None:
        segments, gap = 8, 2
        seg = (width - gap * (segments - 1)) // segments
        if seg < 2:
            return
        fraction = (0.0 if rssi is None
                    else max(0.0, min(1.0, (rssi + 95) / 70.0)))
        lit = int(round(fraction * segments))
        for index in range(segments):
            sx = x + index * (seg + gap)
            colour = (theme.RED if index < 3 else
                      theme.AMBER if index < 6 else theme.ACID)
            c.rect((sx, y, sx + seg, y + 5),
                   fill=colour if index < lit else theme.PANEL_HI)

    @staticmethod
    def _rssi_colour(rssi):
        if rssi is None:
            return theme.TEXT_DIM
        if rssi > -55:
            return theme.ACID
        if rssi > -75:
            return theme.AMBER
        return theme.RED

    def _pill(self, c: Canvas, right: int, y: int, text: str, fill) -> None:
        width = c.text_width(text, 9, bold=True) + 14
        x0 = right - width
        c.draw.rounded_rectangle((x0, y, right, y + 16), radius=8, fill=fill)
        c.text((x0 + width // 2, y + 8), text, 9, theme.BLACK, bold=True,
               anchor="mm")

    def _signal_card(self, c: Canvas, box, rssi, colour) -> None:
        x0, y0, x1, y1 = box
        c.draw.rounded_rectangle(box, radius=5, fill=theme.PANEL,
                                 outline=theme.LINE_SOFT)
        c.text((x0 + 8, y0 + 2), "SIGNAL", 7, theme.TEXT_FAINT, bold=True)
        value = f"{rssi}" if rssi is not None else "--"
        c.text((x0 + 8, y0 + 8), value, 20, colour, bold=True)
        vw = c.text_width(value, 20, bold=True)
        c.text((x0 + 8 + vw + 4, y0 + 20), "dBm", 8, theme.TEXT_DIM)
        c.icon("wifi", x1 - 19, y0 + 3, colour, 13)
        # Segmented level meter along the bottom edge of the card.
        segments = 10
        gap = 2
        seg_w = (x1 - x0 - 16 - gap * (segments - 1)) // segments
        if seg_w < 2:
            return
        fraction = 0.0 if rssi is None else max(0.0, min(1.0, (rssi + 95) / 70.0))
        lit = int(round(fraction * segments))
        for index in range(segments):
            sx = x0 + 8 + index * (seg_w + gap)
            seg_colour = (theme.RED if index < 4 else
                          theme.AMBER if index < 7 else theme.ACID)
            c.rect((sx, y1 - 5, sx + seg_w, y1 - 2),
                   fill=seg_colour if index < lit else theme.PANEL_HI)

    def _chip(self, c: Canvas, box, label: str, value: str, colour,
              right: str = "", mono: bool = False) -> None:
        x0, y0, x1, y1 = box
        c.draw.rounded_rectangle(box, radius=4, fill=theme.PANEL,
                                 outline=theme.LINE_SOFT)
        mid = (y0 + y1) // 2
        c.text((x0 + 8, mid), label, 7, theme.TEXT_FAINT, bold=True,
               anchor="lm")
        vx = x0 + 8 + c.text_width(label, 7, bold=True) + 9
        rw = (c.text_width(right, 8, mono=True) + 8) if right else 0
        c.text((vx, mid),
               c.fit(value, x1 - vx - 8 - rw, 10, bold=True, mono=mono),
               10, colour, bold=True, anchor="lm", mono=mono)
        if right:
            c.text((x1 - 8, mid), c.fit(right, rw + 20, 8), 8,
                   theme.TEXT_FAINT, anchor="rm", mono=True)

    def _wave(self, c: Canvas, snap: dict, box) -> None:
        x0, y0, x1, y1 = box
        c.draw.rounded_rectangle(box, radius=5, fill=theme.PANEL,
                                 outline=theme.LINE_SOFT)
        base = y1 - 8
        peak = y0 + 10
        length = snap.get("latest_length", 0.0) or 0.0
        # Coarse, stable timebase: small frames fill the panel, but the scale
        # only changes in steps so the trace does not jump on every burst.
        window = 25_000.0
        for candidate in (25_000.0, 50_000.0, 100_000.0, 200_000.0, 500_000.0):
            window = candidate
            if length <= candidate:
                break
        pad = 8
        span = (x1 - x0) - pad * 2
        for fraction in (0.25, 0.5, 0.75):
            gx = x0 + pad + int(span * fraction)
            c.line((gx, y0 + 4, gx, y1 - 4), fill=theme.LINE_SOFT)
        c.line((x0 + 6, base, x1 - 6, base), fill=theme.ACCENT_DIM)
        c.text((x1 - 7, y0 + 2), f"{window / 1000:g} ms", 7,
               theme.TEXT_FAINT, anchor="ra", mono=True)
        pulses = snap.get("latest_pulses") or []
        if not pulses:
            if snap["status"] == "listening":
                c.text(((x0 + x1) // 2, (y0 + y1) // 2 - 2),
                       "waiting for a burst\u2026", 9, theme.TEXT_DIM,
                       anchor="mm")
            else:
                c.text(((x0 + x1) // 2, (y0 + y1) // 2 - 2),
                       "no signal captured", 9, theme.TEXT_FAINT,
                       anchor="mm")
        else:
            scale = span / window
            fill = tuple(int(value * 0.34) for value in theme.ACCENT)
            cursor = 0.0
            prev_y = None
            for level, duration in pulses:
                xa = int(round(x0 + pad + cursor * scale))
                xb = int(round(x0 + pad + (cursor + duration) * scale))
                if xb <= xa:
                    xb = xa + 1
                if xa > x1 - pad:
                    break
                xb = min(xb, x1 - pad)
                y = peak if level else base
                if prev_y is not None and y != prev_y:
                    c.line((xa, prev_y, xa, y), fill=theme.ACCENT_DIM)
                if level:
                    c.rect((xa, peak, xb, base), fill=fill)
                    c.line((xa, peak, xb, peak), fill=theme.ACCENT, width=2)
                else:
                    c.line((xa, base, xb, base), fill=theme.ACCENT_DIM)
                prev_y = y
                cursor += duration
        if snap["status"] == "listening":
            inner = max(1, (x1 - x0) - 16)
            sx = x0 + 8 + int((self.app.time_now * 70) % inner)
            c.line((sx, y0 + 4, sx, y1 - 4), fill=theme.ACCENT_DIM)
            c.line((sx, y0 + 4, sx, y1 - 4), fill=theme.LINE)

class SubGhzCapturesScreen(ListScreen):
    title = "Sub-GHz captures"
    breadcrumb = "Field / Sub-GHz / Captures"
    empty_text = "No captures yet. Listen, import or install a pack."

    def __init__(self, app):
        super().__init__(app)
        self.search = ""
        self.session = getattr(app, "subghz", None)

    def on_enter(self) -> None:
        self.refresh()

    def hints(self):
        return [("t", "Replay"), ("/", "Search"),
                ("enter", "Open"), ("esc", "Back")]

    def _store(self):
        return subghz.CaptureStore(self.app.paths)

    def refresh(self) -> None:
        store = self._store()
        items: list[MenuItem] = []
        total = len(store.list())
        bundles = store.pack_bundles()
        pack_rows = [(row["path"], row) for row in bundles]
        total += sum(row["count"] for row in bundles)
        items.append(MenuItem(
            "Search all signals", f"{total} available · filter",
            status="available", icon="help", data={"search": True}))
        if self.search:
            items.append(MenuItem(
                "Clear search", f"matching \"{self.search}\"",
                status="available", icon="delete", data={"clear": True}))
        for path, header in pack_rows:
            items.append(MenuItem(
                str(header.get("name", path.stem)),
                f"{header.get('count', 0)} signals · open pack",
                status="available", icon="net", data={"pack": path}))
        if self.search:
            needle = self.search.lower()
            for ref, capture in store.entries():
                if not _matches(capture, needle):
                    continue
                items.append(_capture_item(capture, ref))
                if len(items) >= 80:
                    break
        else:
            for ref, capture in itertools.islice(store.entries(), 40):
                items.append(_capture_item(capture, ref))
        self.set_items(items, keep=True)
        if self.search:
            self.subtitle = f"search: {self.search}"
        else:
            self.subtitle = f"{total} signals · t replay · / search"

    def on_key(self, event) -> bool:
        if event.key == "t":
            selected = self.menu.selected
            if selected is not None and isinstance(selected.data, tuple):
                self._confirm_replay(selected.data)
                return True
        if event.key == "/":
            self.app.prompt("Search signals", "Name, code, protocol or MHz",
                            self.search, self._set_search, max_len=48)
            return True
        return super().on_key(event)

    def _set_search(self, text: str) -> None:
        self.search = text.strip()
        self.refresh()

    def on_activate(self, item: MenuItem) -> None:
        data = item.data
        if isinstance(data, dict):
            if data.get("search"):
                self.app.prompt("Search signals", "Name, code, protocol or MHz",
                                self.search, self._set_search, max_len=48)
            elif data.get("clear"):
                self.search = ""
                self.refresh()
            elif data.get("pack"):
                self.app.push(SubGhzPackScreen(self.app, data["pack"]))
            return
        if isinstance(data, tuple):
            ref, capture = data
            self.app.push(SubGhzCaptureScreen(self.app, ref, capture))

    def _confirm_replay(self, data) -> None:
        ref, capture = data
        if not capture.replayable:
            self.app.toast("capture is not replayable (FSK or key-only)")
            return
        bits = f"{capture.bits}-bit " if capture.bits else ""
        self.app.require_active(
            "", f"Replay {bits}OOK capture at {capture.freq_mhz:g} MHz",
            lambda: self._replay(capture), confirm_label="Replay")

    def _replay(self, capture) -> None:
        session = self.session
        if session is None:
            self.app.toast("open Sub-GHz first")
            return

        def work(job):
            session.replay(capture)
            job.progress(1.0, "sent")
            return True

        self.start("Replay signal", work,
                   on_done=lambda _r: self.app.toast("signal replayed"),
                   timeout=15)


def _matches(capture, needle: str) -> bool:
    return (needle in capture.label.lower()
            or needle in capture.protocol.lower()
            or needle in capture.code.lower()
            or needle in f"{capture.freq_mhz:g}")


def _capture_item(capture, ref) -> MenuItem:
    label = capture.label or "capture"
    return MenuItem(
        f"{capture.freq_mhz:g} MHz · {label}",
        capture.summary() + " · t replay",
        status="available", icon="wifi", data=(ref, capture))


class SubGhzPackScreen(ListScreen):
    title = "Sub-GHz pack"
    breadcrumb = "Field / Sub-GHz / Captures / Pack"
    empty_text = "No signals in this pack."
    key_hints = (("up/down", "Move"), ("enter", "Open"), ("esc", "Back"))

    def __init__(self, app, pack_path):
        super().__init__(app)
        self.pack_path = pack_path
        self.search = ""
        self.session = getattr(app, "subghz", None)

    def on_enter(self) -> None:
        self.refresh()

    def hints(self):
        return [("t", "Replay"), ("/", "Search"),
                ("enter", "Open"), ("esc", "Back")]

    def refresh(self) -> None:
        store = subghz.CaptureStore(self.app.paths)
        needle = self.search.lower()
        items: list[MenuItem] = [MenuItem(
            "Search pack", "name, code, protocol or MHz",
            status="available", icon="help", data={"search": True})]
        if self.search:
            items.append(MenuItem("Clear search", self.search,
                                  status="available", icon="delete",
                                  data={"clear": True}))
        shown = 0
        for ref, capture in store.entries():
            if ref.kind != "pack" or ref.path != self.pack_path:
                continue
            if needle and not _matches(capture, needle):
                continue
            items.append(_capture_item(capture, ref))
            shown += 1
            if shown >= 100:
                break
        self.set_items(items, keep=True)
        self.subtitle = (f"search: {self.search}" if self.search
                         else f"{shown} shown · t replay · / search")

    def on_key(self, event) -> bool:
        if event.key == "t":
            selected = self.menu.selected
            if selected is not None and isinstance(selected.data, tuple):
                self._confirm_replay(selected.data)
                return True
        if event.key == "/":
            self.app.prompt("Search pack", "Name, code, protocol or MHz",
                            self.search, self._set_search, max_len=48)
            return True
        return super().on_key(event)

    def _set_search(self, text: str) -> None:
        self.search = text.strip()
        self.refresh()

    def on_activate(self, item: MenuItem) -> None:
        data = item.data
        if isinstance(data, dict):
            if data.get("search"):
                self.app.prompt("Search pack", "Name, code, protocol or MHz",
                                self.search, self._set_search, max_len=48)
            elif data.get("clear"):
                self.search = ""
                self.refresh()
            return
        if isinstance(data, tuple):
            ref, capture = data
            self.app.push(SubGhzCaptureScreen(self.app, ref, capture))

    def _confirm_replay(self, data) -> None:
        ref, capture = data
        if not capture.replayable:
            self.app.toast("capture is not replayable (FSK or key-only)")
            return
        bits = f"{capture.bits}-bit " if capture.bits else ""
        self.app.require_active(
            "", f"Replay {bits}OOK capture at {capture.freq_mhz:g} MHz",
            lambda: self._replay(capture), confirm_label="Replay")

    def _replay(self, capture) -> None:
        session = self.session
        if session is None:
            self.app.toast("open Sub-GHz first")
            return

        def work(job):
            session.replay(capture)
            job.progress(1.0, "sent")
            return True

        self.start("Replay signal", work,
                   on_done=lambda _r: self.app.toast("signal replayed"),
                   timeout=15)


class SubGhzCaptureScreen(Screen):
    title = "Capture"
    breadcrumb = "Field / Sub-GHz / Capture"
    subtitle = "Raw OOK timings."
    arrow_aliases = False

    def __init__(self, app, ref, capture):
        super().__init__(app)
        self.ref = ref
        self.path = ref.path
        self.capture = capture
        self.session = getattr(app, "subghz", None)

    def hints(self):
        return [("w", "Waveform"), ("t", "Replay"), ("c", "Compare"),
                ("esc", "Back")]

    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.app.back()
            return True
        if event.key == "w":
            self._waveform()
            return True
        if event.key == "c":
            self._compare()
            return True
        if event.key == "t":
            self._confirm_replay()
            return True
        if event.key == "e":
            self._export()
            return True
        if event.key == "d":
            name = self.capture.label or self.path.name
            self.app.confirm("Delete capture", f"Delete {name}?",
                             "Delete", self._delete, danger=True)
            return True
        return False

    def _confirm_replay(self) -> None:
        capture = self.capture
        if getattr(self.app, "subghz", None) is None:
            self.app.toast("open Sub-GHz first")
            return
        if not capture.replayable:
            self.app.toast("capture is not replayable (FSK or key-only)")
            return
        bits = f"{capture.bits}-bit " if capture.bits else ""
        self.app.require_active(
            "", f"Replay {bits}OOK capture at {capture.freq_mhz:g} MHz",
            self._replay, confirm_label="Replay")

    def _waveform(self) -> None:
        from .waveform import WaveformScreen, WaveformSweepScreen

        capture = self.capture

        def send_profile(profile, job):
            session = getattr(self.app, "subghz", None)
            if session is None:
                raise RuntimeError("open Sub-GHz first")
            session.replay(dataclasses.replace(capture, durations_us=profile))

        def compare():
            self._compare()

        def sweep():
            self.app.push(WaveformSweepScreen(self.app, capture))

        self.app.push(WaveformScreen(
            self.app, capture.durations_us,
            title=capture.label or "Sub-GHz capture",
            breadcrumb="Field / Sub-GHz / Waveform",
            capture=capture, send_callback=send_profile,
            compare_callback=compare, sweep_callback=sweep))

    def _compare(self) -> None:
        from .waveform import WaveformComparePickerScreen, WaveformCompareScreen
        store = subghz.CaptureStore(self.app.paths)
        entries = []
        for _ref, other in store.entries():
            if other.fingerprint == self.capture.fingerprint:
                continue
            entries.append((other.label or other.protocol or "capture",
                            other.durations_us))
            if len(entries) >= 30:
                break
        if not entries:
            self.app.toast("no other captures to compare")
            return
        current_label = self.capture.label or "current"
        current_durations = list(self.capture.durations_us)

        def picked(data):
            label, durations = data
            self.app.push(WaveformCompareScreen(
                self.app, current_label, current_durations, label, durations))

        self.app.push(WaveformComparePickerScreen(
            self.app, entries, picked, title="Compare current with",
            breadcrumb="Field / Sub-GHz / Compare"))

    def _export(self) -> None:
        try:
            path = subghz.CaptureStore(self.app.paths).export_sub(self.capture)
        except (subghz.SubGhzError, OSError) as exc:
            self.app.toast(str(exc))
            return
        self.app.toast(f"exported {path.name}")

    def _replay(self) -> None:
        session = getattr(self.app, "subghz", None)
        if session is None:
            self.app.toast("open Sub-GHz first")
            return
        capture = self.capture

        def work(job):
            session.replay(capture)
            job.progress(1.0, "sent")
            return True

        def done(job):
            if job.error:
                self.app.toast("replay failed: " + job.error[:40])
            else:
                self.app.log.event("subghz", "tx", freq=capture.freq_mhz,
                                   bits=capture.bits, code=capture.code)
                self.app.toast("signal replayed")

        self.app.start_job("Sub-GHz replay", work, timeout=10, on_done=done)

    def _delete(self) -> None:
        try:
            subghz.CaptureStore(self.app.paths).delete_ref(self.ref)
        except (subghz.SubGhzError, OSError) as exc:
            self.app.toast(str(exc))
            return
        self.app.toast("capture deleted")
        self.app.back()

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        x0, x1 = theme.PAD, theme.WIDTH - theme.PAD
        y0, y1 = theme.TOP_H + 2, theme.CONTENT_BOTTOM - 2
        c.rect((x0, y0, x1, y1), fill=theme.BG)
        capture = self.capture
        c.text((x0, y0), "OOK CAPTURE", 10, theme.ACCENT, bold=True)
        c.text((x1, y0), f"{capture.freq_mhz:g} MHz", 9, theme.ACID,
               anchor="ra", bold=True)
        lines = [
            ("protocol", capture.protocol or "raw OOK"),
            ("mod", capture.modulation or "OOK"),
            ("bits", str(capture.bits or "-")),
            ("code", capture.code or "-"),
            ("edges", str(capture.edges)),
            ("length", f"{capture.length_us / 1000:.2f} ms"),
            ("rssi", f"{capture.rssi} dBm" if capture.rssi is not None else "-"),
            ("source", capture.source or "capture"),
            ("label", capture.label or "-"),
        ]
        yy = y0 + 20
        for name, value in lines:
            c.text((x0, yy), name.upper(), 7, theme.TEXT_FAINT, bold=True)
            c.text((x0 + 68, yy), c.fit(value, x1 - x0 - 68, 9),
                   9, theme.TEXT, mono=True)
            yy += 13
        draw_bottom_bar(c, self)


class SubGhzFrequencyScreen(ListScreen):
    title = "Sub-GHz band"
    breadcrumb = "Field / Sub-GHz / Band"
    key_hints = (("up/down", "Move"), ("enter", "Select"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.session = getattr(app, "subghz", None)
        items = []
        for band in subghz.BANDS:
            detail = ("315 MHz antenna" if band < 374 else
                      "433 MHz antenna" if band < 650 else
                      "868/915 MHz antenna")
            items.append(MenuItem(f"{band:g} MHz", detail,
                                  status="available", icon="wifi"))
        self.set_items(items)

    def on_activate(self, item: MenuItem) -> None:
        if self.session is None:
            return
        try:
            band = float(item.label.split()[0])
        except (ValueError, IndexError):
            return
        self.session.set_frequency(band)
        self.app.toast(f"band {band:g} MHz")
        self.app.back()


class SubGhzImportScreen(ListScreen):
    title = "Import sub-GHz files"
    breadcrumb = "Field / Sub-GHz / Import"
    empty_text = ("Copy Flipper .sub or HackRF .raw/.iq files into "
                  "var/lib/cinder/subghz/import")
    key_hints = (("up/down", "Move"), ("enter", "Import"), ("esc", "Back"))

    RATES = (2_000_000.0, 1_000_000.0, 500_000.0)

    def __init__(self, app):
        super().__init__(app)
        self.rate_index = 0

    @property
    def store(self):
        return subghz.CaptureStore(self.app.paths)

    def on_enter(self) -> None:
        self.refresh()

    def _import_path(self, text: str) -> None:
        from pathlib import Path as _Path
        path = _Path(text.strip()).expanduser()
        rate = self.RATES[self.rate_index]
        store = self.store
        try:
            if path.is_dir():
                result = store.import_directory(path, sample_rate=rate)
                self.app.toast(
                    f"{result['imported']} new · {result['duplicate']} dup · "
                    f"{result['failed']} failed")
            elif path.is_file():
                _saved, status = store.import_file(path, sample_rate=rate)
                self.app.toast(f"imported {path.name}" if status == "imported"
                               else status[:60])
            else:
                self.app.toast(f"not on device: {path}")
        except Exception as exc:
            self.app.toast(str(exc)[:60])
        self.refresh()

    def refresh(self) -> None:
        store = self.store
        store._ensure()
        root = store.import_dir
        files = sorted(
            path for path in root.rglob("*")
            if path.is_file()
            and path.suffix.lower() in subghz._SUB_SUFFIXES + subghz._IQ_SUFFIXES)
        rate = self.RATES[self.rate_index]
        items = [
            MenuItem("Import folder", str(store.import_dir),
                     status="available", icon="logs"),
            MenuItem("Import all", f"recursive · {rate / 1e6:g} Ms/s for IQ",
                     status="available", icon="net"),
            MenuItem("Import from path", "path ON the Cardputer",
                     status="available", icon="usb"),
            MenuItem("HackRF sample rate", f"{rate / 1e6:g} Ms/s",
                     status="available", icon="settings"),
        ]
        for path in files[:40]:
            rel = path.relative_to(root)
            items.append(MenuItem(
                f"{rel.name}", f"{rel.parent if str(rel.parent) != '.' else ''} "
                f"{path.stat().st_size // 1024} KiB".strip(),
                status="available", icon="usb", data=path))
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "HackRF sample rate":
            self.rate_index = (self.rate_index + 1) % len(self.RATES)
            self.refresh()
            return
        if item.label == "Import folder":
            self.store._ensure()
            self.app.toast(str(self.store.import_dir))
            return
        rate = self.RATES[self.rate_index]
        if item.label == "Import from path":
            self.app.prompt("Import path", "Folder/file ON the Cardputer",
                            str(self.store.import_dir), self._import_path,
                            max_len=200)
            return
        if item.label == "Import all":
            result = self.store.import_directory(sample_rate=rate)
            self.app.toast(
                f"{result['imported']} new · {result['duplicate']} dup · "
                f"{result['failed']} failed")
            self.refresh()
            return
        path = item.data
        if path is None:
            return
        _saved, status = self.store.import_file(path, sample_rate=rate)
        if status == "imported":
            self.app.toast(f"imported {path.name}")
        elif status == "duplicate":
            self.app.toast("duplicate skipped")
        else:
            self.app.toast(status[:60])
        self.refresh()


class SubGhzPacksScreen(ListScreen):
    title = "Sub-GHz packs"
    breadcrumb = "Field / Sub-GHz / Packs"
    empty_text = "Set your pack catalog URL to list packs."
    key_hints = (("up/down", "Move"), ("enter", "Open"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.catalog = None
        self.packs = []

    def on_enter(self) -> None:
        if self.catalog is None and subghz_packs.catalog_url(self.app.settings):
            self._load()
        else:
            self._build()

    def _build(self) -> None:
        url = subghz_packs.catalog_url(self.app.settings)
        store = subghz.CaptureStore(self.app.paths)
        pack_rows = store.pack_bundles()
        bundles = {row["name"]: row for row in pack_rows}
        total = len(store.list()) + sum(row["count"] for row in pack_rows)
        items: list[MenuItem] = [
            MenuItem("Installed signals",
                     f"{total} captures · browse and replay",
                     status="available", icon="logs",
                     data={"action": "open_captures"}),
        ]
        for pack in self.packs:
            bundle = bundles.get(pack["name"])
            if bundle is not None:
                items.append(MenuItem(
                    pack["name"],
                    f"installed · {bundle['count']} signals · open",
                    status="available", icon="wifi",
                    data={**pack, "_action": "open_pack",
                          "_path": bundle["path"]}))
            else:
                items.append(MenuItem(
                    pack["name"], subghz_packs.pack_detail(pack),
                    status="available", icon="net",
                    data={**pack, "_action": "install"}))
        items.extend([
            MenuItem("Catalog URL", url or "not set",
                     status="available" if url else "unverified",
                     icon="settings", data={"action": "url"}),
            MenuItem("Refresh catalog", "download + verify",
                     status="available", icon="net", data={"action": "refresh"}),
            MenuItem("How packs work", "host JSON + ZIP on your GitHub",
                     status="available", icon="help", data={"action": "help"}),
        ])
        self.set_items(items, keep=True)
        if not url:
            self.subtitle = "Set your pack catalog URL to start."
        else:
            self.subtitle = f"{len(self.packs)} packs · SHA-256 verified"

    def refresh(self) -> None:
        if subghz_packs.catalog_url(self.app.settings):
            self._load()
        else:
            self._build()
            self.app.invalidate()

    def _load(self) -> None:
        if self.loading:
            return

        def work(job):
            return subghz_packs.load_catalog(self.app.settings, job)

        self.start("Pack catalog", work, on_done=self._on_catalog, timeout=60)

    def _on_catalog(self, catalog) -> None:
        self.catalog = catalog
        self.packs = list(catalog.get("packs", [])) if catalog else []
        self._build()

    def on_activate(self, item: MenuItem) -> None:
        data = item.data
        if isinstance(data, dict) and data.get("_action"):
            action = data["_action"]
            if action == "open_captures":
                self.app.push(SubGhzCapturesScreen(self.app))
            elif action == "open_pack":
                self.app.push(SubGhzPackScreen(self.app, data["_path"]))
            elif action == "install":
                self.app.confirm(
                    "Install pack",
                    f"{data['name']}\n\nDownload, SHA-256 verify and import? "
                    "Only install packs you trust.",
                    "Install", lambda: self._install(data))
            return
        if isinstance(data, dict) and data.get("action"):
            action = data["action"]
            if action == "url":
                self.app.prompt(
                    "Pack catalog URL", "HTTPS JSON catalog URL",
                    subghz_packs.catalog_url(self.app.settings),
                    self._set_url, max_len=240)
            elif action == "refresh":
                self._load()
            elif action == "help":
                self.app.push(TextScreen(
                    self.app, "Sub-GHz packs", _PACK_HELP,
                    "Field / Sub-GHz / Packs / Help"))
            return

    def _set_url(self, text: str) -> None:
        from ..config import save_settings
        self.app.settings.subghz_pack_url = text.strip()
        save_settings(self.app.paths, self.app.settings)
        self.packs = []
        self._build()
        if self.app.settings.subghz_pack_url:
            self._load()

    def _install(self, pack: dict) -> None:
        def work(job):
            return subghz_packs.install_pack(pack, self.app.paths, job)

        def done(result):
            self.app.toast(
                f"{result['imported']} new · {result['duplicate']} dup · "
                f"{result['failed']} failed")
            bundle = subghz.CaptureStore(self.app.paths).pack_by_name(
                pack.get("name", ""))
            if bundle is not None:
                self.app.push(SubGhzPackScreen(self.app, bundle["path"]))
            else:
                self._build()

        self.start("Install pack", work, on_done=done, timeout=360)


_PACK_HELP = [
    "# Sub-GHz packs",
    "Pack store is a catalog you host",
    "yourself. Cinder downloads only",
    "the pack you select, verifies its",
    "SHA-256, extracts safely and imports",
    "into the local Sub-GHz library.",
    "",
    "# Catalog format",
    "{",
    '  "packs": [',
    "    {",
    '      "name": "My pack",',
    '      "version": "1.0",',
    '      "url": "pack.zip",',
    '      "sha256": "<64 hex>",',
    '      "size": 123456,',
    '      "count": 42',
    "    }",
    "  ]",
    "}",
    "",
    "Relative URLs resolve against the",
    "catalog URL. Host the JSON and ZIP",
    "on GitHub Pages, raw GitHub or any",
    "HTTPS host.",
    "",
    "# Limits",
    "ZIP only; .sub/.raw/.iq files are",
    "imported recursively and duplicates",
    "are skipped. Install only packs you",
    "trust and are authorized to use.",
]
