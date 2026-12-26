"""Font loading and text measurement."""

from __future__ import annotations

from pathlib import Path

from PIL import ImageFont

from ..config import Paths

#: UI text is proportional; logs, source and editors stay monospaced.
FACES = {
    (False, False): "DejaVuSans.ttf",
    (True, False): "DejaVuSans-Bold.ttf",
    (False, True): "DejaVuSansMono.ttf",
    (True, True): "DejaVuSansMono-Bold.ttf",
}


#: Text is measured constantly while drawing.  ``getbbox`` is surprisingly
#: expensive on the device (about half a millisecond per call), so identical
#: strings are memoised.  The cap keeps the cache bounded while still covering
#: a full screen of labels plus a few seconds of changing counters.
_MEASURE_CACHE_LIMIT = 4096
#: Rendered glyph masks are reused whenever the same text is drawn again.
#: Colours are applied at blit time, so animated tints do not invalidate them.
_MASK_CACHE_LIMIT = 1024
_MASK_TEXT_LIMIT = 200


class FontBook:
    def __init__(self, app_root: Path | None = None):
        root = (app_root or Paths.resolve().app) / "assets" / "fonts"
        self._dir = root
        self._cache: dict[tuple[bool, bool, int], ImageFont.FreeTypeFont] = {}
        self._fallback: dict[int, ImageFont.ImageFont] = {}
        self._measure_cache: dict[tuple[bool, bool, int, str], tuple[int, int]] = {}
        self._advance_cache: dict[tuple[bool, bool, int], int] = {}
        self._mask_cache: dict[tuple[int, str, str, tuple[float, float]], tuple] = {}

    def get(self, size: int, bold: bool = False, mono: bool = False
            ) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        key = (bool(bold), bool(mono), size)
        if key in self._cache:
            return self._cache[key]
        path = self._dir / FACES[(bool(bold), bool(mono))]
        try:
            font = ImageFont.truetype(str(path), size=size)
        except OSError:
            # Pull the proportional face first, then mono, before the bitmap
            # fallback.  A missing asset must not make the console unreadable.
            for alt in ((True, False), (False, True)):
                alt_path = self._dir / FACES[(bool(bold), alt[1])]
                try:
                    font = ImageFont.truetype(str(alt_path), size=size)
                    break
                except OSError:
                    continue
            else:
                if size not in self._fallback:
                    try:
                        self._fallback[size] = ImageFont.load_default(size=size)
                    except TypeError:  # Pillow < 10.1 has no size parameter
                        self._fallback[size] = ImageFont.load_default()
                return self._fallback[size]
        self._cache[key] = font
        return font

    def measure(self, text: str, size: int, bold: bool = False,
                mono: bool = False) -> tuple[int, int]:
        key = (bool(bold), bool(mono), int(size), text)
        cached = self._measure_cache.get(key)
        if cached is not None:
            return cached
        font = self.get(size, bold, mono)
        box = font.getbbox(text)
        result = (box[2] - box[0], box[3] - box[1])
        if len(self._measure_cache) >= _MEASURE_CACHE_LIMIT:
            self._measure_cache.clear()
        self._measure_cache[key] = result
        return result

    def mask(self, text: str, size: int, bold: bool = False, mono: bool = False,
             anchor: str = "la", start: tuple[float, float] = (0.0, 0.0)) -> tuple:
        """Return a cached ``(glyph_mask, offset)`` for one line of text.

        ``ImageDraw.text`` rasterises every string on every call, which is the
        most expensive part of a frame on the device.  The mask is independent
        of colour for an ``L`` font mode, so it can be reused and tinted at
        blit time.
        """
        font = self.get(size, bold, mono)
        key = (id(font), text, anchor, start)
        cached = self._mask_cache.get(key)
        if cached is not None:
            return cached
        getter = getattr(font, "getmask2", None)
        if getter is None:
            raise AttributeError("font has no getmask2")
        result = getter(text, "L", anchor=anchor, start=start)
        if len(text) <= _MASK_TEXT_LIMIT:
            if len(self._mask_cache) >= _MASK_CACHE_LIMIT:
                self._mask_cache.clear()
            self._mask_cache[key] = result
        return result

    def advance(self, size: int, bold: bool = False, mono: bool = False) -> int:
        key = (bool(bold), bool(mono), int(size))
        cached = self._advance_cache.get(key)
        if cached is not None:
            return cached
        font = self.get(size, bold, mono)
        try:
            result = int(round(font.getlength("M")))
        except AttributeError:
            result = size // 2 + 1
        self._advance_cache[key] = result
        return result
