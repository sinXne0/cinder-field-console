"""Animated ARASAKA rain for the dashboard background.

The boot splash owns the panel before Cinder starts.  This is the same visual
language at dashboard intensity: dark grid, red rain, ground ripples, a moving
scanline and a faint wordmark.  It draws into the shared Canvas, so the normal
carousel, header and footer simply render on top.
"""

from __future__ import annotations

import math
import random
import time

from .canvas import Canvas

W, H = 320, 170
GROUND = 146
BLACK = (4, 2, 5)
RED = (116, 10, 25)
RED_HI = (190, 34, 52)
RED_DEEP = (58, 5, 12)
RED_DIM = (38, 4, 10)
GRID = (15, 3, 7)
FAINT = (28, 5, 10)


class _Drop:
    def __init__(self, x: float, speed: float, trail: int, y: float):
        self.x = int(x)
        self.speed = speed
        self.trail = trail
        self.y = y


class _Ripple:
    def __init__(self, x: int, y: int):
        self.x = x
        self.y = y
        self.age = 0.0


class ArasaBackground:
    """A small, deterministic rain field that can be drawn every dashboard frame."""

    def __init__(self, seed: int = 0xA2A5A4A):
        self.rng = random.Random(seed)
        self.drops = []
        for x in range(0, W, 4):
            if self.rng.random() < 0.34:
                continue
            self.drops.append(_Drop(
                x, self.rng.uniform(34, 96), self.rng.randint(3, 13),
                self.rng.uniform(-H, GROUND)))
        self.ripples: list[_Ripple] = []
        self.last = 0.0
        self.elapsed = 0.0
        self._base = None

    def draw(self, c, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        dt = 0.0 if self.last == 0.0 else max(0.0, min(0.12, now - self.last))
        self.last = now
        self.elapsed += dt
        d = c.draw

        if self._base is None:
            base = Canvas(c.fonts)
            bd = base.draw
            bd.rectangle((0, 0, W, H), fill=BLACK)
            for x in range(0, W, 32):
                bd.line((x, 0, x, GROUND), fill=GRID)
            for y in range(20, GROUND, 24):
                bd.line((0, y, W, y), fill=GRID)
            bd.line((0, GROUND, W, GROUND), fill=RED_DEEP)
            base.text((W // 2, 145), "A R A S A K A", 9, (63, 5, 13),
                      anchor="mm", bold=True)
            self._base = base.image.copy()
        c.image.paste(self._base, (0, 0))

        for drop in self.drops:
            drop.y += drop.speed * dt
            if drop.y - drop.trail > GROUND:
                drop.y = -self.rng.uniform(4, 40)
                drop.speed = self.rng.uniform(34, 104)
                drop.trail = self.rng.randint(3, 13)
            elif drop.y >= GROUND >= drop.y - drop.speed * dt:
                self.ripples.append(_Ripple(drop.x, GROUND))
                if len(self.ripples) > 36:
                    del self.ripples[:12]
            y = int(drop.y)
            top = max(0, y - drop.trail)
            if y < 0:
                continue
            d.line((drop.x, top, drop.x, min(y, GROUND - 1)), fill=RED_DIM)
            if 0 <= y < GROUND:
                d.line((drop.x, max(top, y - 2), drop.x, y), fill=RED)
                d.point((drop.x, y), fill=RED_HI)

        for ripple in self.ripples:
            ripple.age += dt
        self.ripples = [r for r in self.ripples if r.age < 0.7]
        for ripple in self.ripples:
            phase = ripple.age / 0.7
            radius = 2 + int(phase * 14)
            colour = (
                int(RED[0] + (RED_DIM[0] - RED[0]) * phase),
                int(RED[1] + (RED_DIM[1] - RED[1]) * phase),
                int(RED[2] + (RED_DIM[2] - RED[2]) * phase),
            )
            d.arc((ripple.x - radius, GROUND - 3, ripple.x + radius, GROUND + 3),
                  200, 340, fill=colour, width=1)

        # A slow red scanline, like the splash, but very low contrast.
        sweep = 24 + int((math.sin(self.elapsed * 1.6) + 1) * 42)
        d.line((0, sweep, W, sweep), fill=(24, 4, 9))
