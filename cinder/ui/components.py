"""Shared UI component primitives for consistent Cinder screens."""

from __future__ import annotations

from .. import theme


def badge(c, x: int, y: int, text: str, colour=None, filled: bool = False) -> int:
    """Draw a compact status badge; returns its pixel width."""
    colour = colour or theme.ACCENT
    label = str(text or "").strip()
    if not label:
        return 0
    w = c.text_width(label, theme.SMALL_FONT, True) + 10
    if filled:
        c.draw.rounded_rectangle((x, y, x + w, y + 13), radius=5, fill=colour)
        c.text((x + w // 2, y + 7), label, theme.SMALL_FONT, theme.BLACK,
               bold=True, anchor="mm")
    else:
        c.draw.rounded_rectangle((x, y, x + w, y + 13), radius=5,
                                 outline=colour)
        c.text((x + w // 2, y + 7), label, theme.SMALL_FONT, colour,
               bold=True, anchor="mm")
    return w


def status_badge(c, x: int, y: int, status: str, label: str = "") -> int:
    colour = theme.status_colour(status)
    return badge(c, x, y, label or status.upper(), colour)


def section_label(c, x: int, y: int, text: str, width: int = 0) -> None:
    c.text((x, y), str(text).upper(), theme.SMALL_FONT, theme.TEXT_FAINT,
           bold=True)
    if width > 0:
        w = c.text_width(str(text).upper(), theme.SMALL_FONT, True)
        c.line((x + w + 6, y + 5, x + width, y + 5), fill=theme.LINE_SOFT)


def meter(c, x: int, y: int, width: int, fraction: float,
          colour=None) -> None:
    colour = colour or theme.ACCENT
    value = max(0.0, min(1.0, float(fraction or 0.0)))
    c.rect((x, y, x + width, y + 6), fill=theme.PANEL, outline=theme.LINE)
    if value > 0:
        c.rect((x + 1, y + 1, x + 1 + int((width - 2) * value), y + 5),
               fill=colour)


def key_value(c, x: int, y: int, key: str, value: str, max_w: int = 200,
              mono: bool = False) -> None:
    c.text((x, y), str(key), theme.SMALL_FONT, theme.TEXT_FAINT)
    c.text((x + 78, y), c.fit(str(value), max_w, theme.SMALL_FONT),
           theme.SMALL_FONT, theme.TEXT, mono=mono)
