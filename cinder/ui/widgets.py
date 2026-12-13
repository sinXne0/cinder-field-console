"""Small, keyboard-first widgets."""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import privacy, theme
from .canvas import Canvas


@dataclass
class MenuItem:
    label: str
    detail: str = ""
    status: str = ""
    enabled: bool = True
    reason: str = ""
    icon: str = ""
    data: object = None
    meta: dict = field(default_factory=dict)

    def right_text(self) -> str:
        if not self.enabled:
            return self.reason or "unavailable"
        return self.detail


class MenuList:
    def __init__(self, items: list[MenuItem] | None = None, row_h: int = theme.ROW_H):
        self.items: list[MenuItem] = items or []
        self.index = 0
        self.top = 0
        self.row_h = row_h
        self.visible = 1

    def set_items(self, items: list[MenuItem], keep: bool = True) -> None:
        old_item = (self.items[self.index]
                    if self.items and self.index < len(self.items) else None)
        old_key = None
        if old_item is not None:
            old_key = old_item.meta.get("key") or old_item.label
        self.items = items
        if keep and old_key is not None:
            for i, item in enumerate(items):
                if (item.meta.get("key") or item.label) == old_key:
                    self.index = i
                    break
            else:
                self.index = 0
        else:
            self.index = 0
        self.top = 0
        self._clamp()

    @property
    def selected(self) -> MenuItem | None:
        if 0 <= self.index < len(self.items):
            return self.items[self.index]
        return None

    def _clamp(self) -> None:
        if self.items:
            self.index = max(0, min(self.index, len(self.items) - 1))
        else:
            self.index = 0
        if self.index < self.top:
            self.top = self.index
        if self.index >= self.top + self.visible:
            self.top = self.index - self.visible + 1
        self.top = max(0, min(self.top, max(0, len(self.items) - self.visible)))

    def handle(self, key: str) -> str | None:
        if key == "up":
            self.index -= 1
        elif key == "down":
            self.index += 1
        elif key == "pageup":
            self.index -= max(1, self.visible - 1)
        elif key == "pagedown":
            self.index += max(1, self.visible - 1)
        elif key == "home":
            self.index = 0
        elif key == "end":
            self.index = len(self.items) - 1
        elif key in ("enter", "right"):
            return "activate"
        else:
            return None
        self._clamp()
        return "move"

    def draw(self, c: Canvas, x: int, y: int, w: int, h: int) -> None:
        self.visible = max(1, h // self.row_h)
        self._clamp()
        if not self.items:
            c.text((x + w // 2, y + h // 2), "nothing here", theme.BODY_FONT,
                   theme.TEXT_FAINT, anchor="mm")
            return
        mid = self.row_h // 2
        for row, item in enumerate(self.items[self.top:self.top + self.visible]):
            iy = y + row * self.row_h
            cy = iy + mid
            selected = (self.top + row) == self.index
            if selected:
                c.rect((x, iy, x + w - 1, iy + self.row_h - 1), fill=theme.PANEL_HI)
                c.rect((x, iy, x + 2, iy + self.row_h - 1), fill=theme.ACCENT)
            colour = theme.TEXT if item.enabled else theme.TEXT_FAINT
            tx = x + 10
            if item.icon:
                c.icon(item.icon, tx, cy - 7, theme.ACCENT if item.enabled else theme.TEXT_FAINT, 14)
                tx += 19
            right = item.right_text()
            right_colour = theme.TEXT_FAINT
            right_w = 0
            if right:
                right = c.fit(right, 82, theme.SMALL_FONT)
                right_w = c.text_width(right, theme.SMALL_FONT)
                if not item.enabled:
                    right_colour = theme.RED if "missing" in right else theme.TEXT_FAINT
                elif item.status:
                    right_colour = theme.status_colour(item.status)
            # Leave room for the right-hand value and the scroll markers.
            label_w = w - (tx - x) - 24 - right_w
            label = c.fit(item.label, max(20, label_w), theme.BODY_FONT, bold=selected)
            c.text((tx, cy), label, theme.BODY_FONT, colour, bold=selected, anchor="lm")
            if right:
                c.text((x + w - 14, cy), right, theme.SMALL_FONT, right_colour, anchor="rm")
            if row < self.visible - 1:
                c.line((x + 10, iy + self.row_h - 1, x + w - 1, iy + self.row_h - 1),
                       fill=theme.LINE_SOFT)
        # scroll indicators
        if self.top > 0:
            c.text((x + w - 4, y + 2), "\u25b2", theme.SMALL_FONT, theme.TEXT_FAINT, anchor="ra")
        if self.top + self.visible < len(self.items):
            c.text((x + w - 4, y + h - 2), "\u25bc", theme.SMALL_FONT, theme.TEXT_FAINT, anchor="rb")


def _privacy_chip(c: Canvas, mid: int) -> int:
    label = "PRIVACY ON"
    width = c.text_width(label, theme.SMALL_FONT, True) + 12
    x = theme.PAD - 3
    c.rect((x, mid - 8, x + width, mid + 8), fill=theme.BLACK,
           outline=theme.AMBER)
    c.text((x + 6, mid), label, theme.SMALL_FONT, theme.AMBER, bold=True,
           anchor="lm")
    return width + 3


def _privacy_bar(c: Canvas, screen, mid: int) -> None:
    """Draw the privacy chip and re-lay the breadcrumb around it.

    Themed status bars place the breadcrumb for the ``CINDER`` wordmark, which
    is narrower than the privacy chip.  Without this the chip covered the
    start of the breadcrumb.
    """
    # Keep clear of the themed clock, which is right-aligned at x=195.
    right = 162
    c.rect((0, 0, right, theme.TOP_H - 2), fill=theme.BLACK)
    brand_w = _privacy_chip(c, mid)
    crumb = getattr(screen, "breadcrumb", "") or ""
    if crumb:
        cx = theme.PAD + brand_w + 9
        c.text((cx, mid),
               c.fit(crumb.upper(), max(24, right - cx), theme.SMALL_FONT),
               theme.SMALL_FONT, theme.TEXT_DIM, anchor="lm")


def draw_top_bar(c: Canvas, app, screen) -> None:
    mid = theme.TOP_H // 2
    themed = getattr(app, "theme", None)
    if themed is not None:
        try:
            if themed.draw_status_bar(c, app, screen):
                if privacy.enabled():
                    _privacy_bar(c, screen, mid)
                return
        except Exception:
            pass
    c.rect((0, 0, theme.WIDTH, theme.TOP_H - 1), fill=theme.BLACK)
    if privacy.enabled():
        brand_w = _privacy_chip(c, mid)
    else:
        c.text((theme.PAD, mid), "CINDER", 12, theme.ACCENT, bold=True, anchor="lm")
        brand_w = c.text_width("CINDER", 12, True)
    crumb = getattr(screen, "breadcrumb", "") or ""
    if crumb:
        cx = theme.PAD + brand_w + 9
        c.text((cx, mid), c.fit(crumb.upper(), 80, theme.SMALL_FONT), theme.SMALL_FONT,
               theme.TEXT_DIM, anchor="lm")
    # right cluster
    rx = theme.WIDTH - theme.PAD
    source = getattr(app, "input", None)
    if getattr(source, "sym_active", False):
        sym = "SYM L" if getattr(source, "sym_locked", False) else "SYM"
        c.text((rx, mid), sym, theme.SMALL_FONT, theme.ACCENT, bold=True, anchor="rm")
        rx -= c.text_width(sym, theme.SMALL_FONT, True) + 8
    battery = app.battery_text()
    if battery:
        bcol = theme.ACID if battery.endswith("%") and _pct(battery) > 25 else theme.AMBER
        if _pct(battery) <= 10:
            bcol = theme.RED
        c.text((rx, mid), battery, theme.SMALL_FONT, bcol, anchor="rm")
        rx -= c.text_width(battery, theme.SMALL_FONT) + 8
    rf = getattr(app, "rf_state", "RF OFF")
    c.text((rx, mid), rf, theme.SMALL_FONT,
           theme.ACCENT if rf != "RF OFF" else theme.TEXT_FAINT, anchor="rm")
    rx -= c.text_width(rf, theme.SMALL_FONT) + 8
    tx = getattr(app, "tx_state", "TX 0")
    txcol = theme.RED if tx not in ("TX 0", "TX IDLE") else theme.TEXT_FAINT
    c.text((rx, mid), tx, theme.SMALL_FONT, txcol, anchor="rm")
    rx -= c.text_width(tx, theme.SMALL_FONT) + 8
    if app.settings.show_clock:
        clock = app.clock_text()
        c.text((rx, mid), clock, theme.SMALL_FONT, theme.TEXT_DIM, anchor="rm")
        rx -= c.text_width(clock, theme.SMALL_FONT) + 8
    activity = getattr(app, "activity", None)
    unread = int(getattr(activity, "unread", 0) or 0)
    if unread:
        badge = "!" + (str(unread) if unread < 10 else "9+")
        c.text((rx, mid), badge, theme.SMALL_FONT, theme.AMBER,
               bold=True, anchor="rm")
    c.line((0, theme.TOP_H - 1, theme.WIDTH, theme.TOP_H - 1), fill=theme.LINE)
    c.rect((0, theme.TOP_H, theme.WIDTH, theme.TOP_H), fill=theme.ACCENT_DIM)


def draw_bottom_bar(c: Canvas, screen, extra_right: str = "") -> None:
    y = theme.HEIGHT - theme.BOTTOM_H
    mid = y + theme.BOTTOM_H // 2
    c.rect((0, y, theme.WIDTH, theme.HEIGHT), fill=theme.BLACK)
    c.line((0, y, theme.WIDTH, y), fill=theme.LINE_SOFT)
    x = theme.PAD
    for key, label in screen.hints()[:4]:
        c.text((x, mid), key, theme.SMALL_FONT, theme.ACCENT, bold=True, anchor="lm")
        x += c.text_width(key, theme.SMALL_FONT, True) + 4
        c.text((x, mid), label, theme.SMALL_FONT, theme.TEXT_FAINT, anchor="lm")
        x += c.text_width(label, theme.SMALL_FONT) + 10
        if x > 224:
            break
    right = extra_right or getattr(screen, "right_hint", "")
    if right:
        c.text((theme.WIDTH - theme.PAD, mid), c.fit(right, 88, theme.SMALL_FONT),
               theme.SMALL_FONT, theme.TEXT_FAINT, anchor="rm")


def progress(c: Canvas, x: int, y: int, w: int, fraction: float, colour=None) -> None:
    colour = theme.ACCENT if colour is None else colour
    fraction = max(0.0, min(1.0, fraction))
    c.rect((x, y, x + w, y + 6), fill=theme.PANEL, outline=theme.LINE)
    if fraction > 0:
        c.rect((x + 1, y + 1, x + 1 + int((w - 2) * fraction), y + 5), fill=colour)


def chip(c: Canvas, x: int, y: int, text: str, colour=None) -> int:
    colour = theme.ACCENT if colour is None else colour
    h = theme.SMALL_FONT + 6
    w = c.text_width(text, theme.SMALL_FONT, True) + 10
    c.rect((x, y, x + w, y + h), fill=theme.PANEL, outline=colour)
    c.text((x + 5, y + h // 2), text, theme.SMALL_FONT, colour, bold=True, anchor="lm")
    return x + w + 4


def _pct(text: str) -> int:
    try:
        return int(text.strip().rstrip("%"))
    except ValueError:
        return 100
