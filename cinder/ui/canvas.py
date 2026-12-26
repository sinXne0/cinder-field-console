"""Drawing surface plus Linux framebuffer / virtual output."""

from __future__ import annotations

import fcntl
import os
import struct
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from .. import privacy, theme
from .fonts import FontBook

try:  # numpy is present on the target image; it is optional for the simulator.
    import numpy as _np
except Exception:  # pragma: no cover - exercised on minimal hosts
    _np = None


class Canvas:
    def __init__(self, fonts: FontBook):
        self.fonts = fonts
        self.image = Image.new("RGB", (theme.WIDTH, theme.HEIGHT), theme.BG)
        self.draw = ImageDraw.Draw(self.image)

    def reset(self) -> None:
        self.draw.rectangle((0, 0, theme.WIDTH, theme.HEIGHT), fill=theme.BG)

    def rect(self, box, fill=None, outline=None, width=1) -> None:
        self.draw.rectangle(box, fill=fill, outline=outline, width=width)

    def line(self, xy, fill=None, width=1) -> None:
        self.draw.line(xy, fill=theme.LINE if fill is None else fill, width=width)

    def text(self, xy, text: str, size: int = theme.BODY_FONT, fill=None,
             bold: bool = False, anchor: str | None = None, mono: bool = False) -> None:
        if isinstance(text, str):
            text = privacy.redact(text)
        colour = theme.TEXT if fill is None else fill
        font = self.fonts.get(size, bold, mono)
        if not text or not isinstance(text, str) or "\n" in text:
            self.draw.text(xy, text, font=font, fill=colour, anchor=anchor)
            return
        # Rasterise once and reuse the mask; drawing the mask is much cheaper
        # than asking FreeType to render the glyphs again on every frame.
        x, y = xy
        ix, iy = int(x), int(y)
        start = (x - ix, y - iy)
        try:
            mask, offset = self.fonts.mask(text, size, bold, mono,
                                           anchor or "la", start)
        except Exception:
            self.draw.text(xy, text, font=font, fill=colour, anchor=anchor)
            return
        ink, _fill = self.draw._getink(colour)
        if ink is None:
            return
        self.draw.draw.draw_bitmap(
            (ix + offset[0], iy + offset[1]), mask, ink)

    def _raw_width(self, text: str, size: int = theme.BODY_FONT,
                   bold: bool = False, mono: bool = False) -> int:
        return self.fonts.measure(str(text), size, bold, mono)[0]

    def text_width(self, text: str, size: int = theme.BODY_FONT, bold: bool = False,
                   mono: bool = False) -> int:
        return self._raw_width(privacy.redact(text), size, bold, mono)

    def fit(self, text: str, width: int, size: int = theme.BODY_FONT, bold: bool = False,
            ellipsis: str = "\u2026", mono: bool = False) -> str:
        # Redact the whole string before splitting so a secret straddling the
        # truncation boundary cannot leak through as an unmatched prefix.
        text = privacy.redact(text)
        measure = self._raw_width
        if measure(text, size, bold, mono) <= width:
            return text
        # Find the longest prefix that fits with the ellipsis.  A binary search
        # avoids the old character-by-character loop, which measured O(n)
        # prefixes on every call (very visible for long, changing labels).
        low, high, best = 0, len(text), -1
        while low <= high:
            mid = (low + high) // 2
            if measure(text[:mid] + ellipsis, size, bold, mono) <= width:
                best = mid
                low = mid + 1
            else:
                high = mid - 1
        if best < 0:
            return ellipsis
        return text[:best] + ellipsis

    def wrap(self, text: str, width: int, size: int = theme.BODY_FONT,
             bold: bool = False, mono: bool = False) -> list[str]:
        out: list[str] = []
        measure = self._raw_width
        text = privacy.redact(str(text))
        for paragraph in text.split("\n"):
            words = paragraph.split(" ")
            line = ""
            for chunk in words:
                word = chunk
                trial = word if not line else line + " " + word
                if measure(trial, size, bold, mono) <= width:
                    line = trial
                else:
                    if line:
                        out.append(line)
                    while measure(word, size, bold, mono) > width and len(word) > 1:
                        # Longest prefix of this word that fits, at least one
                        # character so a narrow column always makes progress.
                        low, high, cut = 1, len(word), 1
                        while low <= high:
                            mid = (low + high) // 2
                            if measure(word[:mid], size, bold, mono) <= width:
                                cut = mid
                                low = mid + 1
                            else:
                                high = mid - 1
                        out.append(word[:cut])
                        word = word[cut:]
                    line = word
            out.append(line)
        return out

    def hatch(self, box, colour=None, step: int = 6) -> None:
        colour = theme.LINE_SOFT if colour is None else colour
        x0, y0, x1, y1 = box
        for x in range(x0 - (y1 - y0), x1, step):
            self.draw.line((x, y1, x + (y1 - y0), y0), fill=colour)

    # icons ---------------------------------------------------------------
    def icon(self, name: str, x: int, y: int, colour=None, size: int = 12) -> None:
        colour = theme.ACCENT if colour is None else colour
        d = self.draw
        r = size // 2
        cx, cy = x + r, y + r
        if name == "wifi":
            for i, rr in enumerate((r - 1, r - 4, r - 7)):
                if rr > 0:
                    d.arc((cx - rr, cy - rr, cx + rr, cy + rr), 200, 340, fill=colour, width=1)
            d.ellipse((cx - 1, cy + r - 3, cx + 1, cy + r - 1), fill=colour)
        elif name == "bt":
            d.line((cx - 2, cy - r + 2, cx - 2, cy + r - 2), fill=colour)
            d.line((cx - 2, cy - r + 2, cx + 3, cy - 3, cx - 2, cy, cx + 3, cy + 3, cx - 2, cy + r - 2),
                   fill=colour)
        elif name == "net":
            d.ellipse((x + 1, y + 1, x + size - 1, y + size - 1), outline=colour)
            d.line((x + 1, cy, x + size - 1, cy), fill=colour)
            d.arc((cx - 3, y + 1, cx + 3, y + size - 1), 0, 360, fill=colour)
        elif name == "code":
            d.line((x + 3, y + 3, x, cy, x + 3, y + size - 3), fill=colour)
            d.line((x + size - 3, y + 3, x + size, cy, x + size - 3, y + size - 3), fill=colour)
        elif name == "ir":
            d.line((x + 1, cy, x + size - 4, cy), fill=colour)
            for i in range(3):
                d.arc((x + size - 7 - i * 2, cy - 3 - i, x + size - 1, cy + 3 + i), 300, 60, fill=colour)
        elif name == "usb":
            d.rectangle((x + 2, y + 3, x + size - 2, y + size - 3), outline=colour)
            d.line((cx, y + 1, cx, y + 3), fill=colour)
            d.rectangle((cx - 1, cy - 1, cx + 1, cy + 2), fill=colour)
        elif name == "gpio":
            for i in range(3):
                yy = y + 2 + i * 4
                d.rectangle((x + 1, yy, x + size - 3, yy + 2), outline=colour)
                d.line((x + size - 3, yy + 1, x + size - 1, yy + 1), fill=colour)
        elif name == "media":
            d.rectangle((x + 1, y + 3, x + size - 1, y + size - 1), outline=colour)
            d.ellipse((cx - 2, cy - 1, cx + 2, cy + 3), outline=colour)
            d.rectangle((x + size - 4, y + 1, x + size - 1, y + 3), fill=colour)
        elif name == "logs":
            for i in range(4):
                d.line((x + 1, y + 2 + i * 3, x + size - 2 - (i % 2) * 3, y + 2 + i * 3), fill=colour)
        elif name == "settings":
            d.ellipse((x + 2, y + 2, x + size - 2, y + size - 2), outline=colour)
            d.ellipse((cx - 2, cy - 2, cx + 2, cy + 2), fill=colour)
            for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                d.line((cx + dx * 5, cy + dy * 5, cx + dx * 6, cy + dy * 6), fill=colour)
        elif name == "help":
            d.ellipse((x + 1, y + 1, x + size - 1, y + size - 1), outline=colour)
            d.text((cx, cy - 1), "?", font=self.fonts.get(9, True), fill=colour, anchor="mm")
        elif name == "nfc":
            d.rounded_rectangle((x + 1, y + 2, x + size - 5, y + size - 2),
                                radius=2, outline=colour)
            d.line((x + 3, y + 5, x + 5, y + 5), fill=colour)
            d.line((x + 3, y + 7, x + 4, y + 7), fill=colour)
            d.arc((x + size - 8, cy - 5, x + size - 2, cy + 5), 300, 60,
                  fill=colour)
            d.arc((x + size - 6, cy - 3, x + size, cy + 3), 300, 60,
                  fill=colour)
        elif name == "web":
            cx, cy = x + r, y + r
            satellites = ((cx - r + 2, cy - r + 2),
                          (cx + r - 2, cy - r + 2),
                          (cx, cy + r - 2))
            for px, py in satellites:
                d.line((cx, cy, px, py), fill=colour)
            d.ellipse((cx - 2, cy - 2, cx + 2, cy + 2), fill=colour)
            for px, py in satellites:
                d.ellipse((px - 1, py - 1, px + 1, py + 1), fill=colour)
        elif name == "skull":
            d.ellipse((x + 1, y, x + size - 1, cy + 3), outline=colour)
            d.rectangle((cx - 3, cy + 2, cx + 3, y + size - 2), outline=colour)
            d.rectangle((cx - 4, cy - 1, cx - 2, cy + 1), fill=colour)
            d.rectangle((cx + 2, cy - 1, cx + 4, cy + 1), fill=colour)
            d.line((cx, cy + 2, cx, cy + 4), fill=colour)
            d.line((cx - 1, y + size - 4, cx - 1, y + size - 2), fill=colour)
            d.line((cx + 1, y + size - 4, cx + 1, y + size - 2), fill=colour)
        elif name == "shield":
            d.polygon([(cx, y + 1), (x + size - 2, y + 4), (cx, y + size - 1), (x + 2, y + 4)],
                      outline=colour)
        elif name == "power":
            d.arc((x + 2, y + 2, x + size - 2, y + size - 2), 40, 320, fill=colour)
            d.line((cx, y + 1, cx, cy + 1), fill=colour)
        elif name == "clock":
            d.ellipse((x + 1, y + 1, x + size - 1, y + size - 1), outline=colour)
            d.line((cx, cy, cx, y + 3), fill=colour)
            d.line((cx, cy, x + size - 3, cy), fill=colour)
        else:
            d.rectangle((x + 2, y + 2, x + size - 2, y + size - 2), outline=colour)


FBIOBLANK = 0x4611
FB_BLANK_UNBLANK = 0

#: Preferred devices in order.  The CardputerZero panel shows up as fb0 on the
#: stock image (with /dev/fb_lcd as a compatibility alias), but other images
#: may enumerate a HDMI or vc4 framebuffer first, so the panel name is also
#: resolved through sysfs below.
FB_CANDIDATES = ("/dev/fb_lcd", "/dev/fb0")
PANEL_FB_NAMES = ("panel-mipi-dbid", "st7789", "fb_lcd")


class Display:
    """Writes a Canvas to the panel framebuffer or keeps frames for screenshots.

    The ST7789 fbdev is registered powered down (``blank=4``) and no text
    console is attached (``fbcon=map:99``), so the kernel never unblanks it.
    The backlight is a separate PWM rail, which is why a black-but-lit panel
    is the signature of this state.  Opening the device therefore always
    unblanks it explicitly, through sysfs and ``FBIOBLANK``.
    """

    def __init__(self, sim: bool = False, snapshot: Path | None = None):
        self.sim = sim
        self.snapshot = snapshot
        self.frame = 0
        self.invert = False
        self.last: Image.Image | None = None
        self.mirrors: list = []
        self.fd: int | None = None
        self.fb_path = Path("/dev/fb0")
        self.fb_node = "fb0"
        self.sysfs = Path("/sys/class/graphics/fb0")
        self.bpp = 32
        self.stride = theme.WIDTH * 4
        self.blank_level = -1
        if not sim:
            self._open()

    # -- lifecycle --------------------------------------------------------
    def _candidates(self) -> list[Path]:
        paths: list[Path] = []

        def add(candidate: str | os.PathLike[str]) -> None:
            path = Path(candidate)
            if path not in paths:
                paths.append(path)

        env = os.environ.get("CINDER_FB")
        if env:
            add(env)
        for candidate in FB_CANDIDATES:
            if Path(candidate).exists():
                add(candidate)
        graphics = Path("/sys/class/graphics")
        try:
            nodes = sorted(graphics.iterdir())
        except OSError:
            nodes = []
        for sysdir in nodes:
            try:
                name = (sysdir / "name").read_text().strip()
            except OSError:
                continue
            if name in PANEL_FB_NAMES:
                add(f"/dev/{sysdir.name}")
        return paths

    def _describe(self, path: Path) -> Path | None:
        """Resolve a framebuffer device to its sysfs directory, if any."""
        for candidate in (path, Path(os.path.realpath(path))):
            sysdir = Path("/sys/class/graphics") / candidate.name
            if (sysdir / "name").exists():
                return sysdir
        try:
            name = (Path("/sys/class/graphics") / path.name / "name").read_text().strip()
        except OSError:
            name = ""
        if not name:
            return None
        return Path("/sys/class/graphics") / path.name

    def _open(self) -> None:
        errors: list[str] = []
        for path in self._candidates():
            try:
                sysdir = self._describe(path)
                if sysdir is None:
                    errors.append(f"{path}: no sysfs entry")
                    continue
                fd = os.open(path, os.O_RDWR)
            except OSError as exc:
                errors.append(f"{path}: {exc}")
                continue
            self.fd = fd
            self.fb_path = path
            self.fb_node = sysdir.name
            self.sysfs = sysdir
            self.bpp = self._read_int(sysdir / "bits_per_pixel", 32)
            self.stride = self._read_int(sysdir / "stride", theme.WIDTH * (self.bpp // 8))
            self._unblank()
            return
        detail = "; ".join(errors) if errors else "no framebuffer device found"
        raise RuntimeError(f"no usable framebuffer: {detail}")

    def _read_int(self, path: Path, default: int) -> int:
        try:
            return int(Path(path).read_text().strip())
        except (OSError, ValueError):
            return default

    def _unblank(self) -> None:
        if self.fd is None:
            return
        try:
            (self.sysfs / "blank").write_text("0")
        except OSError:
            pass
        try:
            fcntl.ioctl(self.fd, FBIOBLANK, FB_BLANK_UNBLANK)
        except OSError:
            pass
        self.blank_level = self._read_int(self.sysfs / "blank", -1)

    def close(self) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    # -- mirrors ----------------------------------------------------------
    def add_mirror(self, callback) -> None:
        """Register a callback that receives every presented frame."""
        if callback not in self.mirrors:
            self.mirrors.append(callback)

    def remove_mirror(self, callback) -> None:
        try:
            self.mirrors.remove(callback)
        except ValueError:
            pass

    # -- output -----------------------------------------------------------
    def present(self, canvas: Canvas) -> None:
        self.frame += 1
        self.last = canvas.image.copy()
        for callback in tuple(self.mirrors):
            try:
                callback(self.last)
            except Exception:
                # A mirror must never take the panel down.
                pass
        if self.sim:
            if self.snapshot is not None:
                self.snapshot.parent.mkdir(parents=True, exist_ok=True)
                self.last.save(self.snapshot)
            return
        # Recover from anything (DPMS, a stray console) blanking the panel
        # mid-session.  Checking every 120 frames keeps sysfs traffic low.
        if self.frame % 120 == 1:
            self._unblank()
        self._write(self.last)

    def _write(self, image: Image.Image) -> None:
        if self.fd is None:
            return
        if self.invert:
            image = ImageOps.invert(image.convert("RGB"))
        if self.bpp == 16:
            data = _to_rgb565(image)
        else:
            # 32bpp is the other layout exposed by the DRM fbdev emulation.
            data = image.tobytes("raw", "BGRX")
        row = theme.WIDTH * (self.bpp // 8)
        if self.stride != row:
            padded = bytearray(self.stride * theme.HEIGHT)
            for y in range(theme.HEIGHT):
                padded[y * self.stride:y * self.stride + row] = data[y * row:(y + 1) * row]
            data = bytes(padded)
        offset = 0
        while offset < len(data):
            try:
                written = os.pwrite(self.fd, data[offset:], offset)
            except OSError:
                return
            if written <= 0:
                return
            offset += written


def _to_rgb565(image: Image.Image) -> bytes:
    if _np is not None:
        # Canvas frames are already RGB, so avoid ``convert`` (which copies the
        # whole image) and only widen the three channels we actually need.
        source = image if image.mode == "RGB" else image.convert("RGB")
        arr = _np.asarray(source)
        r = (arr[:, :, 0].astype(_np.uint16) >> 3) << 11
        g = (arr[:, :, 1].astype(_np.uint16) >> 2) << 5
        b = arr[:, :, 2].astype(_np.uint16) >> 3
        out = (r | g | b).astype("<u2")
        return out.tobytes()
    raw = image.convert("RGB").tobytes()
    out = bytearray(len(raw) // 3 * 2)
    j = 0
    for i in range(0, len(raw), 3):
        r, g, b = raw[i], raw[i + 1], raw[i + 2]
        v = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)
        struct.pack_into("<H", out, j, v)
        j += 2
    return bytes(out)
