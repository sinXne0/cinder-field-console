"""Waveform viewer, compare view and fixed-code sweep for RF/IR pulses."""

from __future__ import annotations

from .. import theme
from ..hardware import waveform
from ..ui.canvas import Canvas
from ..ui.widgets import MenuItem, draw_bottom_bar, draw_top_bar
from .base import ListScreen, Screen


def _waveform_box(c: Canvas, durations, x0: int, y0: int, x1: int, y1: int,
                  colour=None) -> None:
    colour = colour or theme.ACID
    c.rect((x0, y0, x1, y1), fill=theme.BLACK, outline=theme.LINE_SOFT)
    if not durations:
        c.text(((x0 + x1) // 2, (y0 + y1) // 2), "no timings",
               8, theme.TEXT_FAINT, anchor="mm")
        return
    y_hi = y0 + 10
    y_lo = y1 - 10
    c.line((x0 + 2, y_hi, x1 - 2, y_hi), fill=theme.PANEL_HI)
    c.line((x0 + 2, y_lo, x1 - 2, y_lo), fill=theme.PANEL_HI)
    total = sum(float(d) for _l, d in durations) or 1.0
    width = max(1, x1 - x0 - 4)
    t = 0.0
    previous_y = None
    for level, duration in durations:
        xa = x0 + 2 + int(t / total * width)
        t += float(duration)
        xb = x0 + 2 + max(0, int(t / total * width))
        if xb > x1 - 2:
            xb = x1 - 2
        xb = max(xa, xb)
        y = y_hi if level else y_lo
        c.draw.line((xa, y, max(xa, xb), y),
                    fill=colour if level else theme.TEXT_FAINT, width=1)
        if previous_y is not None and previous_y != y:
            c.draw.line((xa, min(previous_y, y), xa, max(previous_y, y)),
                        fill=theme.LINE, width=1)
        previous_y = y


class WaveformScreen(Screen):
    title = "Waveform"
    breadcrumb = "RF / Waveform"
    arrow_aliases = False

    def __init__(self, app, durations, title: str = "Waveform",
                 breadcrumb: str = "RF / Waveform", carrier: int | None = None,
                 capture=None, send_callback=None, compare_callback=None,
                 sweep_callback=None):
        super().__init__(app)
        self.title = title
        self.breadcrumb = breadcrumb
        self.durations = list(durations or [])
        self.carrier = carrier
        self.capture = capture
        self.send_callback = send_callback
        self.compare_callback = compare_callback
        self.sweep_callback = sweep_callback
        self.analysis = waveform.analyze(self.durations, carrier=carrier)
        self.frames = waveform.split_frames(self.durations)
        self.jitter = 0
        self.repeats = 1
        self.zoom = 0
        self._jitters = (0, 5, 10, 20)
        self._repeats = (1, 2, 3, 5)

    def hints(self):
        return [("t", "Send"), ("j", "Jitter"), ("r", "Repeat"),
                ("z", "Zoom")]

    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.app.back()
            return True
        if event.key == "j":
            index = self._jitters.index(self.jitter) if self.jitter in self._jitters else 0
            self.jitter = self._jitters[(index + 1) % len(self._jitters)]
            self.app.invalidate()
            return True
        if event.key == "r":
            index = self._repeats.index(self.repeats) if self.repeats in self._repeats else 0
            self.repeats = self._repeats[(index + 1) % len(self._repeats)]
            self.app.invalidate()
            return True
        if event.key == "z":
            self.zoom = (self.zoom + 1) % 3
            self.app.invalidate()
            return True
        if event.key == "t":
            self._confirm_send()
            return True
        if event.key == "c" and self.compare_callback is not None:
            self.compare_callback()
            return True
        if event.key == "b" and self.sweep_callback is not None:
            self.sweep_callback()
            return True
        return False

    def _visible(self):
        if not self.durations:
            return []
        if self.zoom == 1 and self.frames:
            return self.frames[0]
        if self.zoom == 2 and self.frames:
            shown = []
            for index, frame in enumerate(self.frames[:4]):
                if index:
                    shown.append((0, 15000.0))
                shown.extend(frame)
            return shown
        return self.durations

    def _confirm_send(self) -> None:
        if self.send_callback is None:
            self.app.toast("sending not available here")
            return
        target = ""
        if self.carrier:
            target = f" at {self.carrier} Hz"
        elif self.capture is not None:
            target = f" at {self.capture.freq_mhz:g} MHz"
        self.app.require_active(
            "",
            f"Transmit this waveform{target}: {self.repeats}x, "
            f"{self.jitter}% timing jitter. This drives the local RF/IR "
            "transmitter.",
            self._send, confirm_label="Send")

    def _send(self) -> None:
        profile = waveform.replay_profile(
            self.durations, jitter_pct=self.jitter, repeats=self.repeats)
        callback = self.send_callback
        if callback is None:
            return

        def work(job):
            job.log(f"# send replay={self.repeats} jitter={self.jitter}%")
            callback(profile, job)
            job.progress(1.0, "sent")
            return True

        def done(job):
            if job.error:
                self.app.toast("send failed: " + job.error[:44])
            else:
                self.app.toast("signal sent")

        self.app.start_job("Waveform send", work, timeout=15, on_done=done)

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        analysis = self.analysis
        c.text((theme.PAD, theme.CONTENT_TOP + 2), self.title.upper()[:26],
               12, theme.ACCENT, bold=True)
        if self.carrier:
            right = f"{self.carrier / 1000:g} kHz"
        elif self.capture is not None:
            right = f"{self.capture.freq_mhz:g} MHz"
        else:
            right = f"{analysis['duration_ms']:.1f} ms"
        c.text((theme.WIDTH - theme.PAD, theme.CONTENT_TOP + 5), right, 8,
               theme.ACID, anchor="ra", bold=True)
        _waveform_box(c, self._visible(), theme.PAD, theme.CONTENT_TOP + 20,
                      theme.WIDTH - theme.PAD, theme.CONTENT_TOP + 72,
                      colour=theme.AMBER if self.carrier else theme.ACID)
        y = theme.CONTENT_TOP + 78
        project = analysis["protocol"]
        if analysis.get("bits"):
            project += f" {analysis['bits']}b"
        if analysis.get("code"):
            project += f" 0x{analysis['code']}"
        c.text((theme.PAD, y), c.fit(project, theme.WIDTH - theme.PAD * 2, 8),
               8, theme.TEXT, bold=True)
        y += 11
        lines = [
            f"edges {analysis['edges']} · {analysis['duration_ms']:.1f}ms · "
            f"frames {analysis['frames']} (repeat {analysis['repeats']})",
            f"mark {analysis['mark_avg']:.0f}us · space "
            f"{analysis['space_min']:.0f}/{analysis['space_max']:.0f}us · "
            f"sync {analysis['sync_us']:.0f}us",
            f"duty {analysis['duty_pct']:.1f}% · profile {self.repeats}x "
            f"jitter {self.jitter}% · zoom {self.zoom + 1}/3",
        ]
        for line in lines:
            c.text((theme.PAD, y), c.fit(line, theme.WIDTH - theme.PAD * 2, 7),
                   7, theme.TEXT_DIM)
            y += 10
        draw_bottom_bar(c, self, "esc back")


class WaveformCompareScreen(Screen):
    title = "Compare waveforms"
    breadcrumb = "RF / Compare"
    arrow_aliases = False

    def __init__(self, app, first_label: str, first_durations,
                 second_label: str, second_durations):
        super().__init__(app)
        self.first_label = first_label
        self.first_durations = list(first_durations or [])
        self.second_label = second_label
        self.second_durations = list(second_durations or [])
        self.first = waveform.analyze(self.first_durations)
        self.second = waveform.analyze(self.second_durations)

    def hints(self):
        return [("esc", "Back")]

    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.app.back()
            return True
        return False

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        c.text((theme.PAD, theme.CONTENT_TOP + 2), "WAVEFORM COMPARE", 12,
               theme.ACCENT, bold=True)
        for index, (label, durations, data) in enumerate((
                (self.first_label, self.first_durations, self.first),
                (self.second_label, self.second_durations, self.second))):
            y = theme.CONTENT_TOP + 20 + index * 64
            c.text((theme.PAD, y), c.fit(label, theme.WIDTH - theme.PAD * 2, 8),
                   8, theme.TEXT, bold=True)
            _waveform_box(c, durations, theme.PAD, y + 10,
                          theme.WIDTH - theme.PAD, y + 46,
                          colour=theme.ACCENT if index == 0 else theme.AMBER)
            info = (f"{data['protocol']} {data['bits']}b 0x{data['code']} · "
                    f"{data['edges']}e · {data['duration_ms']:.1f}ms")
            c.text((theme.PAD, y + 49), c.fit(info, theme.WIDTH - theme.PAD * 2, 7),
                   7, theme.TEXT_DIM)
        draw_bottom_bar(c, self)


class WaveformSweepScreen(ListScreen):
    title = "Fixed-code sweep"
    breadcrumb = "RF / Waveform / Sweep"
    arrow_aliases = False
    key_hints = (("enter", "Send"), ("j", "Jitter"), ("n", "Repeat"),
                 ("esc", "Back"))

    def __init__(self, app, capture, start_code: int | None = None,
                 count: int = 32):
        super().__init__(app)
        self.capture = capture
        self.start_code = (start_code if start_code is not None
                           else self._base_code(capture))
        self.count = count
        self.candidates = []
        self.jitter = 0
        self.repeats = 1

    @staticmethod
    def _base_code(capture) -> int:
        try:
            return int(str(capture.code or "0"), 16)
        except ValueError:
            return 0

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        self.candidates = waveform.pwm_candidates(
            self.capture, self.start_code, self.count,
            jitter_pct=self.jitter, repeats=self.repeats)
        items = []
        for candidate in self.candidates:
            items.append(MenuItem(candidate.label,
                                  f"{candidate.freq_mhz:g} MHz · {candidate.code} · "
                                  f"{candidate.edges} edges",
                                  status="available", icon="wifi",
                                  data=candidate))
        self.set_items(items, keep=False)
        self.subtitle = (f"start 0x{self.start_code:X} · {self.count} codes · "
                         f"{self.repeats}x jitter {self.jitter}%")

    def on_key(self, event) -> bool:
        if event.key == "g":
            self.app.prompt("Sweep start code", "Hex code (no 0x needed)",
                            f"{self.start_code:X}", self._set_start, max_len=20)
            return True
        if event.key == "j":
            order = (0, 5, 10, 20)
            self.jitter = order[(order.index(self.jitter) + 1) % len(order)] \
                if self.jitter in order else 0
            self.refresh()
            return True
        if event.key == "n":
            order = (1, 2, 3, 5)
            self.repeats = order[(order.index(self.repeats) + 1) % len(order)] \
                if self.repeats in order else 1
            self.refresh()
            return True
        return super().on_key(event)

    def _set_start(self, text: str) -> None:
        try:
            self.start_code = int(text.strip().lower().removeprefix("0x"), 16)
        except ValueError:
            self.app.toast("invalid hex code")
            return
        self.refresh()

    def on_activate(self, item: MenuItem) -> None:
        candidate = item.data
        if candidate is None:
            return
        self.app.require_active(
            "", f"Transmit fixed-code variant {candidate.code} at "
                f"{candidate.freq_mhz:g} MHz ({self.repeats}x, jitter "
                f"{self.jitter}%). This sweeps a captured fixed-code family.",
            lambda: self._send(candidate), confirm_label="Send")

    def _send(self, candidate) -> None:
        session = getattr(self.app, "subghz", None)
        if session is None:
            self.app.toast("open Sub-GHz first")
            return

        def work(job):
            session.replay(candidate)
            job.progress(1.0, "sent")
            return True

        def done(job):
            self.app.toast("variant sent" if not job.error else
                           "send failed: " + job.error[:40])

        self.app.start_job("Sweep send", work, timeout=15, on_done=done)


class WaveformComparePickerScreen(ListScreen):
    title = "Compare with"
    breadcrumb = "RF / Compare"
    empty_text = "No other captures."
    arrow_aliases = False

    def __init__(self, app, entries, on_pick, title: str = "Compare with",
                 breadcrumb: str = "RF / Compare"):
        super().__init__(app)
        self.title = title
        self.breadcrumb = breadcrumb
        self.on_pick = on_pick
        items = []
        for label, durations in entries:
            total_ms = sum(float(d) for _l, d in durations) / 1000.0
            items.append(MenuItem(
                label, f"{len(durations)} edges · {total_ms:.1f}ms",
                status="available", icon="wifi",
                data=(label, list(durations))))
        self.set_items(items, keep=False)

    def on_activate(self, item: MenuItem) -> None:
        if item.data is not None:
            self.on_pick(item.data)
