"""Screen stack primitives and the shared list/text layouts."""

from __future__ import annotations


from .. import theme
from ..input.keys import arrow_alias, normalize_symbol_event
from ..ui.canvas import Canvas
from ..ui.widgets import MenuItem, MenuList, draw_bottom_bar, draw_top_bar


class Screen:
    title = ""
    breadcrumb = ""
    subtitle = ""
    # Text-entry screens set this to False so Z/X/C/F still type letters.
    # A string (for example "xf") enables only those letter aliases, which
    # lets screens keep a command mapped to one of Z/X/C/F.
    arrow_aliases = True
    #: Maximum time between idle redraws.  Screens with motion return True from
    #: ``on_tick`` more often; static screens can stretch this out.
    refresh_interval = 0.5

    def __init__(self, app):
        self.app = app
        self.right_hint = ""

    # lifecycle ---------------------------------------------------------
    def on_enter(self) -> None:
        pass

    def on_exit(self) -> None:
        pass

    def on_removed(self) -> None:
        """Called when the screen is popped or replaced, not merely hidden."""
        pass

    def on_tick(self, now: float) -> bool:
        """Return True when the screen needs a redraw."""
        return False

    def normalize_key(self, event):
        """Apply the no-Fn arrow aliases unless this screen takes text."""
        event = normalize_symbol_event(event)
        aliases = self.arrow_aliases
        if not aliases:
            return event
        if aliases is True:
            return arrow_alias(event)
        return arrow_alias(event, allowed=aliases)

    def on_key(self, event) -> bool:
        """Return True when handled."""
        return False

    def hints(self) -> list[tuple[str, str]]:
        return [("esc", "Back")]

    # drawing -----------------------------------------------------------
    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        self.draw_header(c)
        self.draw_body(c)
        draw_bottom_bar(c, self)

    def draw_header(self, c: Canvas) -> None:
        y = theme.CONTENT_TOP + 2
        c.text((theme.PAD, y), self.title, theme.TITLE_FONT, theme.TEXT, bold=True)
        if self.subtitle:
            c.text((theme.PAD, y + 18), c.fit(self.subtitle, theme.WIDTH - 2 * theme.PAD,
                                             theme.SMALL_FONT),
                   theme.SMALL_FONT, theme.TEXT_DIM)
        c.rect((theme.PAD, theme.HEADER_RULE_Y, theme.WIDTH - theme.PAD,
                theme.HEADER_RULE_Y), fill=theme.ACCENT_DIM)
        c.rect((theme.PAD, theme.HEADER_RULE_Y, theme.PAD + 26, theme.HEADER_RULE_Y),
               fill=theme.ACCENT)

    def body_rect(self):
        return (theme.PAD, theme.BODY_TOP, theme.WIDTH - theme.PAD, theme.CONTENT_BOTTOM - 4)

    def draw_body(self, c: Canvas) -> None:
        pass


class ListScreen(Screen):
    """A selectable menu with optional filtering, refresh and async loading."""

    empty_text = "No entries."
    key_hints = (("up/down", "Move"), ("enter", "Open"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.menu = MenuList()
        self.all_items: list[MenuItem] = []
        self.filter_text = ""
        self.loading = False
        self.job = None
        self.error = ""

    def hints(self):
        hints = list(self.key_hints)
        if self.filter_text:
            hints.append(("/", "Filter: " + self.filter_text))
        return hints

    def on_enter(self) -> None:
        if not self.all_items and not self.loading:
            self.refresh()

    def on_removed(self) -> None:
        if self.job is not None and not self.job.done:
            try:
                self.job.cancel()
            except Exception:
                pass
        self.job = None
        self.loading = False
        self._on_done = None

    def refresh(self) -> None:
        pass

    def set_items(self, items: list[MenuItem], keep: bool = True) -> None:
        self.all_items = items
        self._apply_filter(keep)

    def _apply_filter(self, keep: bool = True) -> None:
        if not self.filter_text:
            self.menu.set_items(list(self.all_items), keep=keep)
            return
        needle = self.filter_text.lower()
        self.menu.set_items(
            [i for i in self.all_items if needle in i.label.lower() or needle in i.detail.lower()],
            keep=keep,
        )

    def on_activate(self, item: MenuItem) -> None:
        pass

    def on_key(self, event) -> bool:
        if event.key == "?" or event.key == "help":
            self.app.push(HelpScreen(self.app))
            return True
        if event.key == "/":
            self.app.prompt("Filter", "Match text", self.filter_text,
                            lambda text: self._set_filter(text))
            return True
        if event.key == "r" and not event.ctrl:
            self.refresh()
            return True
        if event.key == "esc":
            self.app.back()
            return True
        action = self.menu.handle(event.key)
        if action == "activate":
            item = self.menu.selected
            if item is None:
                return True
            if not item.enabled:
                self.app.toast(item.reason or "Unavailable")
            else:
                self.on_activate(item)
            return True
        return action == "move"

    def _set_filter(self, text: str) -> None:
        self.filter_text = text
        self._apply_filter(keep=False)
        self.app.invalidate()

    def on_tick(self, now: float) -> bool:
        if self.job is not None and self.job.done:
            job, self.job = self.job, None
            self.loading = False
            if job.error:
                self.error = job.error
                self.app.toast("Failed: " + job.error[:38])
            else:
                callback = getattr(self, "_on_done", None)
                if callback is not None:
                    callback(job.result)
                    self._on_done = None
                else:
                    self.on_loaded(job.result)
            return True
        return self.loading and int(now * 4) % 2 == 0

    def on_loaded(self, result) -> None:
        pass

    def start(self, label: str, fn, on_done=None, timeout: float | None = None) -> None:
        if self.job is not None and not self.job.done:
            try:
                self.job.cancel()
            except Exception:
                pass
        self.loading = True
        self.error = ""
        self._on_done = on_done
        self.job = self.app.start_job(label, fn, timeout=timeout)
        self.app.invalidate()

    def draw_body(self, c: Canvas) -> None:
        x0, y0, x1, y1 = self.body_rect()
        if self.loading:
            c.text(((x0 + x1) // 2, y0 + 18), self._spinner(), 15, theme.ACCENT,
                   anchor="mm", mono=True)
            c.text(((x0 + x1) // 2, y0 + 40), "working\u2026", theme.BODY_FONT,
                   theme.TEXT_DIM, anchor="mm")
            return
        if self.error:
            c.text((x0, y0), c.fit(self.error, x1 - x0, theme.BODY_FONT), theme.BODY_FONT,
                   theme.RED)
            c.text((x0, y0 + 20), "r retry   esc back", theme.SMALL_FONT, theme.TEXT_FAINT)
            return
        self.menu.visible = max(1, (y1 - y0) // theme.ROW_H)
        if not self.menu.items:
            c.text(((x0 + x1) // 2, y0 + 14), self.empty_text, theme.BODY_FONT,
                   theme.TEXT_FAINT, anchor="ma")
            return
        self.menu.draw(c, x0, y0, x1 - x0, y1 - y0)

    def _spinner(self) -> str:
        frames = "|/-\\"
        return frames[self.app.frame_count % len(frames)]


class TextScreen(Screen):
    """Scrollable monospaced text, used for logs, output and help."""

    def __init__(self, app, title: str, lines: list[str] | None = None, breadcrumb: str = ""):
        super().__init__(app)
        self.title = title
        self.breadcrumb = breadcrumb or title
        self.lines = lines or []
        self.top = 0
        self.follow = True

    def set_lines(self, lines: list[str]) -> None:
        self.lines = lines
        limit = max(0, len(lines) - self.visible())
        if self.follow:
            self.top = limit
        else:
            self.top = max(0, min(self.top, limit))
        self.app.invalidate()

    def visible(self) -> int:
        _x0, y0, _x1, y1 = self.body_rect()
        return max(1, (y1 - y0) // theme.LINE_H)

    def hints(self):
        return [("up/down", "Scroll"), ("esc", "Back")]

    def on_key(self, event) -> bool:
        v = self.visible()
        if event.key == "up":
            self.top = max(0, self.top - 1)
            self.follow = False
        elif event.key == "down":
            self.top = min(max(0, len(self.lines) - v), self.top + 1)
            self.follow = self.top >= len(self.lines) - v
        elif event.key == "pageup":
            self.top = max(0, self.top - v)
            self.follow = False
        elif event.key == "pagedown":
            self.top = min(max(0, len(self.lines) - v), self.top + v)
        elif event.key == "home":
            self.top = 0
            self.follow = False
        elif event.key == "end":
            self.top = max(0, len(self.lines) - v)
            self.follow = True
        elif event.key == "esc":
            self.app.back()
        else:
            return False
        return True

    def draw_body(self, c: Canvas) -> None:
        x0, y0, x1, y1 = self.body_rect()
        v = self.visible()
        self.top = max(0, min(self.top, max(0, len(self.lines) - v)))
        for i, line in enumerate(self.lines[self.top:self.top + v]):
            colour = theme.TEXT
            if line.startswith("!"):
                colour = theme.RED
            elif line.startswith("+") or line.startswith("\u2713"):
                colour = theme.ACID
            elif line.startswith("#"):
                colour = theme.ACCENT
            c.text((x0, y0 + i * theme.LINE_H), c.fit(line, x1 - x0 - 6, theme.TEXT_FONT,
                                                      mono=True),
                   theme.TEXT_FONT, colour, mono=True)
        if len(self.lines) > v:
            fraction = self.top / max(1, len(self.lines) - v)
            bar_h = max(8, int((y1 - y0) * v / len(self.lines)))
            by = y0 + int((y1 - y0 - bar_h) * fraction)
            c.rect((x1 - 3, by, x1, by + bar_h), fill=theme.ACCENT_DIM)
        self.right_hint = f"{min(self.top + v, len(self.lines))}/{len(self.lines)}"


class HelpScreen(TextScreen):
    def __init__(self, app):
        super().__init__(app, "Help / Keys", [], "Help")
        self.lines = [
            "# CINDER quick keys",
            "up/down      move or scroll",
            "left/right   change a choice",
            "enter        open / confirm",
            "esc          back",
            "tab          next field",
            "/            filter the current list",
            "ctrl+k / F2  command palette (not terminal)",
            "ctrl+n / F3  activity / notifications",
            "ctrl+j       jobs centre (not terminal)",
            "r            refresh a scan",
            "t            Kali Linux terminal",
            "?            this help",
            "",
            "# Hardware keys",
            "Z X C F      arrows (no Fn needed)",
            "Fn + Z/X/C/F real arrow keycodes",
            "Alt + Z/X/C/F cursor in text fields",
            "Fn + H       help (KEY_HELP)",
            "Fn + J       screenshot (KEY_SYSRQ)",
            "Fn + Y/U     brightness down/up",
            "Sym          symbol layer, tap once",
            "             or hold; tap twice locks",
            "",
            "# Sym layer",
            "1..0         ! @ # $ % ^ & * ( )",
            "q w e r t    ~ ` _ - +",
            "y u i o p    = [ ] { }",
            "a s d f g    ; : ,   \"",
            "h j k l      < > \\ |",
            "z x c v      (no symbol)",
            "b n m        . / ?",
            "",
            "# Safety",
            "Passive by default. Active probes",
            "ask for confirmation and must be",
            "inside the configured scope.",
            "Active attacks ask for one",
            "confirm click; nothing is typed.",
            "All actions are logged locally.",
        ]


def centered_panel(c: Canvas, w: int, h: int):
    x = (theme.WIDTH - w) // 2
    # Centre inside the content area so panels never cover the top/bottom bars.
    y = theme.CONTENT_TOP + max(0, (theme.CONTENT_BOTTOM - theme.CONTENT_TOP - h) // 2)
    c.rect((x - 1, y - 1, x + w, y + h), fill=theme.BLACK, outline=theme.LINE)
    c.rect((x, y, x + w, y + theme.PANEL_TITLE_H), fill=theme.PANEL)
    c.rect((x, y, x + 3, y + theme.PANEL_TITLE_H), fill=theme.ACCENT)
    c.line((x, y + theme.PANEL_TITLE_H, x + w, y + theme.PANEL_TITLE_H), fill=theme.LINE)
    return x, y, w, h
