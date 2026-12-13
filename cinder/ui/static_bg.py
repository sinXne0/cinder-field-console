"""Static dashboard art for the Home screen.

The old ARASAKA rain simulated dozens of falling lines, ripples and a scanline
on every dashboard frame.  This class loads one pre-rendered 320x170 image and
pastes it as-is, so the Home screen costs the same whether it is idle or busy.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from .. import theme
from .canvas import Canvas

WIDTH, HEIGHT = 320, 170


class StaticBackground:
    """One cached image, no per-frame particles or timers."""

    def __init__(self, paths, filename: str = "home_background.png"):
        self.path = Path(paths.app) / "assets" / "ui" / filename
        self.error = ""
        self._image: Image.Image | None = None

    def image(self) -> Image.Image | None:
        if self._image is not None:
            return self._image
        try:
            image = Image.open(self.path).convert("RGB")
            if image.size != (WIDTH, HEIGHT):
                image = image.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
            self._image = image
            self.error = ""
        except (OSError, ValueError) as exc:
            self.error = str(exc)
            self._image = None
        return self._image

    def draw(self, c: Canvas, now: float | None = None) -> bool:
        image = self.image()
        if image is None:
            # A missing asset must not leave the dashboard blank.
            c.rect((0, 0, WIDTH - 1, HEIGHT - 1), fill=theme.BG)
            for x in range(0, WIDTH, 32):
                c.line((x, 0, x, HEIGHT), fill=theme.PANEL)
            for y in range(20, HEIGHT, 24):
                c.line((0, y, WIDTH, y), fill=theme.PANEL)
            return False
        c.image.paste(image, (0, 0))
        return True
