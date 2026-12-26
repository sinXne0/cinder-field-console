"""Confirmation, prompt and text-editor screens."""

from __future__ import annotations

from typing import Callable

from .. import theme
from ..input.keys import text_nav_alias
from ..ui.canvas import Canvas
from ..ui.widgets import chip, draw_bottom_bar, draw_top_bar, progress
from .base import Screen, TextScreen, centered_panel


class DialogScreen(Screen):
    """Two-choice modal.  The safe choice is selected first."""

    def __init__(self, app, title: str, body: str, confirm_label: str = "Confirm",
                 on_confirm: Callable[[], None] | None = None,
                 on_cancel: Callable[[], None] | None = None,
                 danger: bool = False, confirm_key: str = ""):
        super().__init__(app)
        self.title = title
        self.body = body
        self.confirm_label = confirm_label
        self.on_confirm = on_confirm
        self.on_cancel = on_cancel
        self.danger = danger
        self.confirm_key = confirm_key
        self.choice = 0  # 0 = cancel, 1 = confirm
        self.scroll = 0
        self._wrapped: list[str] = []
        self._scrollable = False

    def hints(self):
        return [("left/right", "Choose"), ("up/down", "Scroll"),
                ("enter", "Select"), ("esc", "Cancel")]

    def on_key(self, event) -> bool:
        if event.key in ("left", "right", "tab"):
            self.choice = 1 - self.choice
            self.app.invalidate()
            return True
        if event.key in ("up", "down"):
            if self._scrollable:
                limit = max(0, len(self._wrapped) - 5)
                if event.key == "up":
                    self.scroll = max(0, self.scroll - 1)
                else:
                    self.scroll = min(limit, self.scroll + 1)
            else:
                self.choice = 1 - self.choice
            self.app.invalidate()
            return True
        if event.key == "esc":
            self._cancel()
            return True
        if event.key in ("enter", "space"):
            if self.choice == 1:
                # One click is enough.  Kept for API compatibility; typed
                # acknowledgement is no longer required.
                self._confirm()
            else:
                self._cancel()
            return True
        return False

    def _confirm(self) -> None:
        self.app.pop()
        if self.on_confirm:
            self.on_confirm()

    def _cancel(self) -> None:
        self.app.pop()
        if self.on_cancel:
            self.on_cancel()

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        w, h = 292, 130
        x, y, w, h = centered_panel(c, w, h)
        c.text((x + 13, y + theme.PANEL_TITLE_H // 2),
               c.fit(self.title, w - 64, 11, bold=True), 11, theme.TEXT, bold=True, anchor="lm")
        if self.danger:
            chip(c, x + w - 62, y + 3, "ACTIVE", theme.RED)
        self._wrapped = c.wrap(self.body, w - 26, theme.TEXT_FONT)
        self._scrollable = len(self._wrapped) > 5
        limit = max(0, len(self._wrapped) - 5)
        self.scroll = max(0, min(self.scroll, limit))
        yy = y + 27
        for line in self._wrapped[self.scroll:self.scroll + 5]:
            c.text((x + 13, yy), line, theme.TEXT_FONT, theme.TEXT_DIM)
            yy += theme.LINE_H
        if self._scrollable:
            c.text((x + w - 10, y + 27),
                   "\u25b2" if self.scroll > 0 else " ", 8,
                   theme.TEXT_FAINT, anchor="ra")
            c.text((x + w - 10, y + h - 44),
                   "\u25bc" if self.scroll < limit else " ", 8,
                   theme.TEXT_FAINT, anchor="ra")
        by = y + h - 26
        buttons = [("Cancel", 0), (self.confirm_label, 1)]
        bx = x + 13
        for label, idx in buttons:
            bw = c.text_width(label, 10, True) + 22
            selected = self.choice == idx
            col = theme.RED if (idx == 1 and self.danger) else theme.ACCENT
            if selected:
                c.rect((bx, by, bx + bw, by + 18), fill=theme.PANEL_HI, outline=col)
            else:
                c.rect((bx, by, bx + bw, by + 18), fill=theme.PANEL, outline=theme.LINE)
            c.text((bx + bw // 2, by + 9), label, 10,
                   col if selected else theme.TEXT_DIM, bold=selected, anchor="mm")
            bx += bw + 9
        draw_bottom_bar(c, self)


class PromptScreen(Screen):
    """Single-line text input."""

    arrow_aliases = False

    def __init__(self, app, title: str, label: str, initial: str = "",
                 on_submit: Callable[[str], None] | None = None,
                 on_cancel: Callable[[], None] | None = None,
                 max_len: int = 120, secret: bool = False):
        super().__init__(app)
        self.title = title
        self.label = label
        self.text = initial
        self.on_submit = on_submit
        self.on_cancel = on_cancel
        self.max_len = max_len
        self.secret = secret
        self.cursor = len(initial)

    def hints(self):
        return [("enter", "Accept"), ("esc", "Cancel")]

    def on_key(self, event) -> bool:
        event = text_nav_alias(event)
        if event.key == "esc":
            self.app.pop()
            if self.on_cancel:
                self.on_cancel()
            return True
        if event.key in ("enter", "kpenter"):
            value = self.text
            self.app.pop()
            if self.on_submit:
                self.on_submit(value)
            return True
        if event.key == "backspace":
            if self.cursor > 0:
                self.text = self.text[:self.cursor - 1] + self.text[self.cursor:]
                self.cursor -= 1
        elif event.key == "delete":
            self.text = self.text[:self.cursor] + self.text[self.cursor + 1:]
        elif event.key == "left":
            self.cursor = max(0, self.cursor - 1)
        elif event.key == "right":
            self.cursor = min(len(self.text), self.cursor + 1)
        elif event.key == "home":
            self.cursor = 0
        elif event.key == "end":
            self.cursor = len(self.text)
        elif event.ctrl and event.key == "u":
            self.text = ""
            self.cursor = 0
        elif event.ch and len(self.text) < self.max_len and not event.ctrl:
            self.text = self.text[:self.cursor] + event.ch + self.text[self.cursor:]
            self.cursor += 1
        else:
            return False
        self.app.invalidate()
        return True

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        w, h = 292, 112
        x, y, w, h = centered_panel(c, w, h)
        c.text((x + 13, y + theme.PANEL_TITLE_H // 2),
               c.fit(self.title, w - 26, 11, bold=True), 11, theme.TEXT, bold=True, anchor="lm")
        c.text((x + 13, y + 27), c.fit(self.label, w - 26, theme.SMALL_FONT),
               theme.SMALL_FONT, theme.TEXT_DIM)
        c.rect((x + 13, y + 39, x + w - 13, y + 61), fill=theme.BLACK, outline=theme.LINE)
        shown = ("*" * len(self.text)) if self.secret else self.text
        max_chars = max(1, (w - 36) // max(1, c.fonts.advance(12, mono=True)))
        start = max(0, self.cursor - max_chars + 1)
        visible = shown[start:start + max_chars]
        c.text((x + 18, y + 50), visible, 12, theme.TEXT, mono=True, anchor="lm")
        caret_x = x + 18 + c.text_width(shown[start:self.cursor], 12, mono=True)
        if int(self.app.time_now * 2) % 2 == 0:
            c.rect((caret_x, y + 43, caret_x + 1, y + 57), fill=theme.ACCENT)
        c.text((x + 13, y + 68), f"{len(self.text)}/{self.max_len}   enter accept   esc cancel",
               theme.SMALL_FONT, theme.TEXT_FAINT)
        draw_bottom_bar(c, self)


class EditorScreen(Screen):
    """Multiline editor used for payload source and manifest files."""

    arrow_aliases = False

    def __init__(self, app, title: str, text: str, on_save: Callable[[str], bool],
                 breadcrumb: str = "", note: str = ""):
        super().__init__(app)
        self.title = title
        self.breadcrumb = breadcrumb or title
        self.lines = text.split("\n") if text else [""]
        self.on_save = on_save
        self.note = note
        self.row = 0
        self.col = 0
        self.top = 0
        self.dirty = False
        self.status = ""

    def hints(self):
        return [("ctrl+s", "Save"), ("esc", "Back"), ("arrows", "Move")]

    def on_key(self, event) -> bool:
        event = text_nav_alias(event)
        if event.ctrl and event.key == "s":
            result = self.on_save("\n".join(self.lines))
            if result is False:
                self.status = "not saved"
                return True
            self.dirty = False
            self.status = "saved"
            self.app.toast("Saved")
            return True
        if event.key == "esc":
            if self.dirty:
                self.app.confirm(
                    "Discard changes?",
                    "The editor has unsaved changes.",
                    "Discard", lambda: self.app.back(), danger=True,
                )
            else:
                self.app.back()
            return True
        if event.key == "up":
            self.row = max(0, self.row - 1)
            self.col = min(self.col, len(self.lines[self.row]))
        elif event.key == "down":
            self.row = min(len(self.lines) - 1, self.row + 1)
            self.col = min(self.col, len(self.lines[self.row]))
        elif event.key == "left":
            if self.col == 0 and self.row > 0:
                self.row -= 1
                self.col = len(self.lines[self.row])
            else:
                self.col = max(0, self.col - 1)
        elif event.key == "right":
            if self.col >= len(self.lines[self.row]) and self.row < len(self.lines) - 1:
                self.row += 1
                self.col = 0
            else:
                self.col = min(len(self.lines[self.row]), self.col + 1)
        elif event.key == "home":
            self.col = 0
        elif event.key == "end":
            self.col = len(self.lines[self.row])
        elif event.key in ("enter", "kpenter"):
            line = self.lines[self.row]
            self.lines[self.row] = line[:self.col]
            self.lines.insert(self.row + 1, line[self.col:])
            self.row += 1
            self.col = 0
            self.dirty = True
        elif event.key == "backspace":
            line = self.lines[self.row]
            if self.col > 0:
                self.lines[self.row] = line[:self.col - 1] + line[self.col:]
                self.col -= 1
            elif self.row > 0:
                prev = self.lines[self.row - 1]
                self.col = len(prev)
                self.lines[self.row - 1] = prev + line
                del self.lines[self.row]
                self.row -= 1
            self.dirty = True
        elif event.key == "delete":
            line = self.lines[self.row]
            if self.col < len(line):
                self.lines[self.row] = line[:self.col] + line[self.col + 1:]
            elif self.row < len(self.lines) - 1:
                self.lines[self.row] = line + self.lines[self.row + 1]
                del self.lines[self.row + 1]
            self.dirty = True
        elif event.ch and not event.ctrl:
            line = self.lines[self.row]
            self.lines[self.row] = line[:self.col] + event.ch + line[self.col:]
            self.col += 1
            self.dirty = True
        elif event.key == "tab":
            line = self.lines[self.row]
            self.lines[self.row] = line[:self.col] + "    " + line[self.col:]
            self.col += 4
            self.dirty = True
        else:
            return False
        self._scroll()
        self.app.invalidate()
        return True

    def _scroll(self) -> None:
        visible = self.visible()
        if self.row < self.top:
            self.top = self.row
        elif self.row >= self.top + visible:
            self.top = self.row - visible + 1

    def visible(self) -> int:
        return max(1, (theme.CONTENT_BOTTOM - theme.BODY_TOP) // theme.LINE_H)

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        y = theme.CONTENT_TOP + 2
        c.text((theme.PAD, y), self.title, theme.TITLE_FONT, theme.TEXT, bold=True)
        hint = "modified   ctrl+s save" if self.dirty else "ctrl+s save"
        c.text((theme.WIDTH - theme.PAD, y + 7), hint, theme.SMALL_FONT,
               theme.AMBER if self.dirty else theme.TEXT_FAINT, anchor="ra")
        c.rect((theme.PAD, theme.HEADER_RULE_Y, theme.WIDTH - theme.PAD,
                theme.HEADER_RULE_Y), fill=theme.ACCENT_DIM)
        c.rect((theme.PAD, theme.HEADER_RULE_Y, theme.PAD + 26, theme.HEADER_RULE_Y),
               fill=theme.ACCENT)
        top = theme.BODY_TOP
        v = self.visible()
        gutter = 27
        c.rect((0, top, theme.WIDTH, theme.CONTENT_BOTTOM), fill=theme.BLACK)
        for i in range(v):
            idx = self.top + i
            if idx >= len(self.lines):
                break
            ly = top + i * theme.LINE_H + 1
            c.text((theme.PAD, ly), f"{idx + 1:>3}", theme.SMALL_FONT, theme.TEXT_FAINT,
                   mono=True)
            line = self.lines[idx]
            max_chars = max(1, (theme.WIDTH - theme.PAD - gutter - 4)
                            // max(1, c.fonts.advance(theme.TEXT_FONT, mono=True)))
            start = 0
            if idx == self.row and self.col > max_chars - 4:
                start = self.col - max_chars + 4
            c.text((theme.PAD + gutter, ly), line[start:start + max_chars],
                   theme.TEXT_FONT, theme.TEXT, mono=True)
            if idx == self.row:
                cx = theme.PAD + gutter + c.text_width(line[start:self.col],
                                                       theme.TEXT_FONT, mono=True)
                if int(self.app.time_now * 2) % 2 == 0:
                    c.rect((cx, ly - 1, cx + 1, ly + 11), fill=theme.ACCENT)
        draw_bottom_bar(c, self)


class OutputScreen(TextScreen):
    """Live text output that can follow a running job."""

    def __init__(self, app, title: str, breadcrumb: str = "Output"):
        super().__init__(app, title, [], breadcrumb)
        self.running = False
        self.status = ""
        self.job = None
        self._last_progress = None
        self._last_log_total = -1

    def _failed(self) -> bool:
        return (self.status == "error"
                or any(line.startswith("!") for line in self.lines[-4:]))

    @staticmethod
    def _result_failed(result) -> bool:
        if result is False:
            return True
        if isinstance(result, int) and not isinstance(result, bool):
            return result != 0
        return False

    def hints(self):
        hints = [("up/down", "Scroll"), ("esc", "Back")]
        if self.running:
            hints.insert(0, ("esc", "Cancel job"))
        elif self._failed():
            hints.append(("d", "Diagnostics"))
        return hints

    def on_key(self, event) -> bool:
        if event.key == "esc" and self.running and self.job is not None:
            self.job.cancel()
            self.running = False
            self.set_lines(self.lines + ["!", "cancelled by operator"])
            return True
        if event.key == "d" and not self.running and self._failed():
            self._diagnostics()
            return True
        return super().on_key(event)

    def _diagnostics(self) -> None:
        from ..hardware import diagnostics

        def work(job):
            job.log("# generating redacted diagnostics bundle")
            target = diagnostics.collect(self.app.paths, app=self.app,
                                         log=self.app.log)
            job.log("+ saved " + str(target))
            job.progress(1.0, "done")
            return target

        def done(job):
            if job.error:
                self.app.toast("diagnostics failed: " + job.error[:40])
            else:
                target = job.result
                self.app.toast(
                    f"saved {getattr(target, 'name', 'diagnostics zip')}"[:64])

        self.app.toast("collecting diagnostics…")
        self.app.start_job("Diagnostics bundle", work, timeout=25,
                           on_done=done)

    def on_tick(self, now: float) -> bool:
        self.app.drain_ui()
        if self.job is not None:
            changed = False
            new = self.job.lines
            total = getattr(self.job, "log_total", len(new))
            if total != self._last_log_total or len(new) != len(self.lines):
                self._last_log_total = total
                self.set_lines(list(new))
                changed = True
            progress_state = (round(float(self.job.progress_value), 3),
                              str(self.job.progress_text))
            if progress_state != self._last_progress:
                self._last_progress = progress_state
                changed = True
            if self.job.done:
                job = self.job
                self.running = False
                if job.error:
                    self.status = "error"
                elif getattr(job, "cancelled", False):
                    self.status = "cancelled"
                elif self._result_failed(getattr(job, "result", None)):
                    self.status = "error"
                else:
                    self.status = "done"
                self.job = None
                self._last_progress = None
                return True
            return changed
        return False

    def draw_body(self, c: Canvas) -> None:
        super().draw_body(c)
        x0, _y0, x1, y1 = self.body_rect()
        if self.running and self.job is not None:
            bar_y = y1 - 7
            progress(c, x0, bar_y, x1 - x0, self.job.progress_value)
            label = self.job.progress_text or f"{int(self.job.progress_value * 100)}%"
            c.text((x1, bar_y - 11), c.fit(label, 130, theme.SMALL_FONT), theme.SMALL_FONT,
                   theme.ACCENT, anchor="ra")
        if self.status:
            col = (theme.RED if self.status == "error" else
                   theme.AMBER if self.status == "cancelled" else theme.ACID)
            c.text((theme.WIDTH - theme.PAD, theme.CONTENT_BOTTOM - 10), self.status.upper(),
                   theme.SMALL_FONT, col, anchor="ra")
