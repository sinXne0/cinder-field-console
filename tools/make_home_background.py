#!/usr/bin/env python3
"""Build the static Cinder dashboard background.

The animated rain field was replaced by this single 320x170 image so the
dashboard does not repaint a particle system several times a second.  Run this
script after changing the art direction; the committed PNG is what Cinder
loads at runtime.
"""

from __future__ import annotations

import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "ui" / "home_background.png"
FOX = ROOT / "assets" / "pet" / "moods" / "idle_00.png"

W, H = 320, 170
SCALE = 3
CW, CH = W * SCALE, H * SCALE


def lerp(a, b, t: float) -> tuple[int, int, int]:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def gradient() -> Image.Image:
    image = Image.new("RGB", (CW, CH))
    draw = ImageDraw.Draw(image)
    top = (4, 5, 7)
    bottom = (12, 17, 20)
    for y in range(CH):
        draw.line((0, y, CW, y), fill=lerp(top, bottom, y / max(1, CH - 1)))
    return image


def glow(image: Image.Image) -> None:
    layer = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    cx, cy = int(CW * 0.78), int(CH * 0.62)
    radius = int(CW * 0.40)
    for step in range(8, 0, -1):
        r = radius * step // 8
        alpha = 12 + (8 - step) * 4
        draw.ellipse((cx - r, cy - r, cx + r, cy + r),
                     fill=(138, 47, 16, alpha))
    layer = layer.filter(ImageFilter.GaussianBlur(18))
    image.alpha_composite(layer) if image.mode == "RGBA" else image.paste(
        layer, (0, 0), layer)


def grid(image: Image.Image) -> None:
    layer = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    step = 32 * SCALE
    for x in range(0, CW, step):
        draw.line((x, 0, x, CH), fill=(34, 94, 91, 26), width=1)
    for y in range(18 * SCALE, CH, step):
        draw.line((0, y, CW, y), fill=(34, 94, 91, 22), width=1)
    # A brighter circuit trace entering from the left edge.
    draw.line((0, 54 * SCALE, 150 * SCALE, 54 * SCALE),
              fill=(55, 146, 137, 36), width=1)
    draw.line((150 * SCALE, 54 * SCALE, 150 * SCALE, 92 * SCALE),
              fill=(55, 146, 137, 30), width=1)
    draw.line((150 * SCALE, 92 * SCALE, CW, 92 * SCALE),
              fill=(55, 146, 137, 24), width=1)
    image.alpha_composite(layer) if image.mode == "RGBA" else image.paste(
        layer, (0, 0), layer)


def contours(image: Image.Image) -> None:
    layer = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for band in range(5):
        points = []
        base_y = (112 + band * 12) * SCALE
        for x in range(0, CW + 8, 8):
            wave = math.sin(x / (54 * SCALE) + band * 0.7) * (5 * SCALE)
            points.append((x, base_y + wave))
        draw.line(points, fill=(63, 143, 134, 16 + band * 4), width=1)
    image.alpha_composite(layer) if image.mode == "RGBA" else image.paste(
        layer, (0, 0), layer)


def fox(image: Image.Image) -> None:
    if not FOX.is_file():
        return
    source = Image.open(FOX).convert("RGBA")
    size = int(178 * SCALE)
    source = source.resize((size, size), Image.Resampling.LANCZOS)
    # Dim the character so foreground cards and text stay dominant.
    alpha = source.getchannel("A").point(lambda value: int(value * 0.58))
    fox_layer = source.copy()
    fox_layer.putalpha(alpha)
    # Warm halo behind the fox.
    halo = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    halo.putalpha(source.getchannel("A").filter(
        ImageFilter.GaussianBlur(16)).point(lambda value: int(value * 0.30)))
    halo = Image.composite(Image.new("RGBA", (size, size), (255, 93, 34, 255)),
                           Image.new("RGBA", (size, size), (0, 0, 0, 0)),
                           halo.getchannel("A"))
    x = int(CW * 0.67)
    y = int(CH * 0.16)
    image.alpha_composite(halo, (x, y)) if image.mode == "RGBA" else image.paste(
        halo, (x, y), halo)
    image.alpha_composite(fox_layer, (x, y)) if image.mode == "RGBA" else image.paste(
        fox_layer, (x, y), fox_layer)


def sparks(image: Image.Image) -> None:
    rng = random.Random(0xC1DE2)
    layer = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for _ in range(70):
        x = rng.randint(int(CW * 0.55), CW - 2)
        y = rng.randint(int(CH * 0.10), int(CH * 0.92))
        radius = rng.choice((1, 1, 1, 2))
        colour = rng.choice(((232, 120, 48, 90), (255, 168, 76, 110),
                             (62, 224, 194, 55)))
        draw.ellipse((x - radius, y - radius, x + radius, y + radius),
                     fill=colour)
    image.alpha_composite(layer) if image.mode == "RGBA" else image.paste(
        layer, (0, 0), layer)


def vignette(image: Image.Image) -> None:
    mask = Image.new("L", (CW, CH), 0)
    draw = ImageDraw.Draw(mask)
    draw.ellipse((int(-CW * 0.10), int(-CH * 0.20),
                  int(CW * 1.10), int(CH * 1.20)), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(36))
    # Invert: dark corners, clear centre.
    mask = Image.eval(mask, lambda value: 255 - value)
    shade = Image.new("RGBA", (CW, CH), (2, 3, 5, 0))
    shade.putalpha(mask.point(lambda value: int(value * 0.55)))
    image.alpha_composite(shade) if image.mode == "RGBA" else image.paste(
        shade, (0, 0), shade)


def main() -> int:
    image = gradient().convert("RGBA")
    glow(image)
    grid(image)
    contours(image)
    fox(image)
    sparks(image)
    # A faint horizon/scanline hint, not an animated sweep.
    draw = ImageDraw.Draw(image)
    draw.line((0, int(CH * 0.88), CW, int(CH * 0.88)),
              fill=(133, 33, 32, 46), width=1)
    draw.line((0, int(CH * 0.885), CW, int(CH * 0.885)),
              fill=(36, 74, 70, 28), width=1)
    vignette(image)
    image = image.convert("RGB").resize((W, H), Image.Resampling.LANCZOS)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    image.save(OUT, "PNG", optimize=True)
    print(OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
