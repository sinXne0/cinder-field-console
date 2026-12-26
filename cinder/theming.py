"""Pager-style theme folders for Cinder.

A theme is a folder containing ``theme.json``, ``components/*.json`` and
``assets/*``.  The manifest registers components, names the palette and points
the home dashboard and status bar at JSON files.  Components are built from
layers: text, image, variable, rect and line.  Variables use templates, and the
home dashboard can also supply Cinder-specific carousel geometry.

The Pager itself renders these files in its Go UI at 480x222.  Cinder adapts the
same structure to its 320x170 Python/Pillow UI: the palette is applied to the
global Cinder theme, the dashboard background and status bar are rendered from
JSON, and the dynamic home carousel reads its geometry/style from the dashboard
component.  Existing screens keep their code layout and pick up the palette.

Theme folders live in:
    /var/lib/cinder/themes/<name>/
and built-in themes live in:
    <app>/assets/themes/<name>/
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

from . import theme as theme_module

MANIFEST = "theme.json"
DEFAULT_THEME = "cinder-default"
SIZE_MAP = {
    "small": theme_module.SMALL_FONT,
    "medium": theme_module.BODY_FONT,
    "large": theme_module.TITLE_FONT,
}

_STRUCTURAL_LAYER_KEYS = {
    "variable_name", "image_path", "use_template", "string_template",
    "toggle_template", "radio_template", "signal_template", "recolor_palette",
    "recolor_rgb", "rect", "line", "_comment", "text", "fill", "fill_palette",
    "fill_color", "outline", "outline_palette", "outline_color", "width",
    "radius", "visible",
}


class ThemeError(Exception):
    """A theme manifest could not be loaded."""


@dataclass(frozen=True)
class ThemeInfo:
    name: str
    display_name: str
    author: str
    version: str
    framework: str
    root: Path
    builtin: bool

    @property
    def detail(self) -> str:
        parts = []
        if self.author:
            parts.append(self.author)
        if self.version:
            parts.append(f"v{self.version}")
        if not parts:
            parts.append("built-in" if self.builtin else "user")
        return " · ".join(parts)


def _rgb(value: Any) -> tuple[int, int, int] | None:
    if isinstance(value, dict):
        try:
            return tuple(max(0, min(255, int(value[k]))) for k in ("r", "g", "b"))
        except (KeyError, TypeError, ValueError):
            return None
    if isinstance(value, (list, tuple)) and len(value) == 3:
        try:
            return tuple(max(0, min(255, int(v))) for v in value)
        except (TypeError, ValueError):
            return None
    if isinstance(value, str) and value.startswith("#") and len(value) == 7:
        try:
            return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))
        except ValueError:
            return None
    return None


def font_size(value: Any, default: int) -> int:
    if isinstance(value, (int, float)):
        size = int(value)
    else:
        size = SIZE_MAP.get(str(value or ""), default)
    return max(1, min(200, int(size)))


def _is_relative(path: Path, root: Path) -> bool:
    try:
        return path.is_relative_to(root)
    except AttributeError:  # Python < 3.9
        return str(path).startswith(str(root))


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value or "").strip().lower() in (
        "1", "true", "on", "yes", "enabled", "active",
    )


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _screen_body(component: Any) -> dict:
    """Unwrap the ``template`` wrapper used by list/dialog components."""
    if not isinstance(component, dict):
        return {}
    body = component.get("template")
    if not isinstance(body, dict):
        return component
    merged = dict(body)
    for key, value in component.items():
        if key != "template":
            merged.setdefault(key, value)
    return merged


def theme_roots(paths) -> list[tuple[Path, bool]]:
    return [
        (Path(paths.app) / "assets" / "themes", True),
        (Path(paths.data) / "themes", False),
    ]


def discover_themes(paths) -> list[ThemeInfo]:
    """List built-in and user themes, with user themes overriding by folder name."""
    found: dict[str, ThemeInfo] = {}
    for root, builtin in theme_roots(paths):
        if not root.is_dir():
            continue
        try:
            children = sorted(root.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        for child in children:
            manifest_path = child / MANIFEST
            if not child.is_dir() or not manifest_path.is_file():
                continue
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(manifest, dict):
                continue
            name = child.name
            display = str(manifest.get("theme_name") or manifest.get("name") or name)
            info = ThemeInfo(
                name=name,
                display_name=display,
                author=str(manifest.get("author") or ""),
                version=str(manifest.get("theme_version") or ""),
                framework=str(manifest.get("theme_framework_version") or ""),
                root=child,
                builtin=builtin,
            )
            found[name] = info
    return sorted(found.values(), key=lambda item: item.display_name.lower())


def load_theme(paths, name: str | None = None) -> "Theme":
    themes = discover_themes(paths)
    if not themes:
        raise ThemeError("no theme folders found")
    info = next((row for row in themes if row.name == name), None)
    if info is None:
        info = next((row for row in themes if row.name == DEFAULT_THEME), themes[0])
    try:
        manifest = json.loads((info.root / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ThemeError(f"{info.name}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ThemeError(f"{info.name}: theme.json is not an object")
    return Theme(info, manifest)


class Theme:
    def __init__(self, info: ThemeInfo, manifest: dict):
        self.info = info
        self.manifest = manifest
        self.root = info.root.resolve()
        self.palette = self._read_palette(manifest.get("color_palette"))
        self.errors: list[str] = []
        self._images: dict[tuple[str, tuple[int, int, int] | None], Image.Image | None] = {}
        self._component_cache: dict[str, dict] = {}
        self.templates: dict[str, dict] = {}
        self.status_bar_failed = False
        self.background_failed = False
        self._load_templates()
        generic = manifest.get("generic_menus")
        self.generic_menus = generic if isinstance(generic, dict) else {}
        bars = manifest.get("status_bars")
        self.status_bars = bars if isinstance(bars, dict) else {}
        dashboard_path = self.generic_menus.get("dashboard_path")
        self.dashboard = self.component(dashboard_path) if dashboard_path else {}
        body = _screen_body(self.dashboard)
        home = body.get("home") if isinstance(body, dict) else None
        self.home_style = home if isinstance(home, dict) else {}

    # -- manifest helpers ------------------------------------------------
    @staticmethod
    def _read_palette(raw: Any) -> dict[str, tuple[int, int, int]]:
        if not isinstance(raw, dict):
            return {}
        out = {}
        for name, value in raw.items():
            colour = _rgb(value)
            if colour is not None:
                out[str(name).lower()] = colour
        return out

    def _load_templates(self) -> None:
        for section in ("string_templates", "toggle_templates",
                        "radio_templates", "signal_templates"):
            entries = self.manifest.get(section)
            if not isinstance(entries, dict):
                continue
            for name, path in entries.items():
                template = self.component(path)
                if template:
                    self.templates[str(name)] = template

    def color(self, name: Any, fallback=None):
        if name is None:
            return fallback
        if isinstance(name, (tuple, list)):
            return _rgb(name) or fallback
        text = str(name)
        if text.startswith("#"):
            return _rgb(text) or fallback
        if text in self.palette:
            return self.palette[text]
        lowered = text.lower()
        if lowered in self.palette:
            return self.palette[lowered]
        return fallback

    def component(self, path: Any) -> dict:
        if not path:
            return {}
        key = str(path)
        if key in self._component_cache:
            return self._component_cache[key]
        target = (self.root / key).resolve()
        if not _is_relative(target, self.root) or not target.is_file():
            self.errors.append(f"missing component: {key}")
            self._component_cache[key] = {}
            return {}
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            self.errors.append(f"{key}: {exc}")
            self._component_cache[key] = {}
            return {}
        if not isinstance(data, dict):
            self.errors.append(f"{key}: component is not an object")
            data = {}
        self._component_cache[key] = data
        return data

    # -- backgrounds -----------------------------------------------------
    def render_background(self, c, component: Any = None, context: dict | None = None) -> None:
        if self.background_failed:
            return
        body = _screen_body(self.dashboard if component is None else component)
        try:
            self._draw_background(c, body, context or {})
        except Exception as exc:  # a broken theme must not kill the UI
            self.background_failed = True
            self.errors.append(f"background: {exc}")

    def _draw_background(self, c, body: dict, context: dict) -> None:
        background = body.get("background")
        if not isinstance(background, dict):
            return
        colour = _rgb(background.get("background_color"))
        if colour:
            c.rect((0, 0, theme_module.WIDTH, theme_module.HEIGHT), fill=colour)
        layers = background.get("layers")
        if isinstance(layers, list):
            self.render_layers(c, layers, context)

    # -- status bar ------------------------------------------------------
    def draw_status_bar(self, c, app, screen) -> bool:
        if self.status_bar_failed:
            return False
        path = self.status_bars.get("default")
        if not path:
            return False
        component = self.component(path)
        if not component:
            return False
        body = _screen_body(component)
        context = status_context(app, screen)
        states = status_states(app)
        try:
            self._draw_background(c, body, context)
            items = body.get("status_bar_items")
            if not isinstance(items, dict):
                return True
            for name, item in items.items():
                if not isinstance(item, dict):
                    continue
                layers = item.get("layers")
                if isinstance(layers, dict):
                    current = states.get(str(name), "default")
                    selected = layers.get(current)
                    if selected is None:
                        selected = layers.get("default", [])
                elif isinstance(layers, list):
                    selected = layers
                else:
                    selected = []
                if not isinstance(selected, list):
                    continue
                origin = (int(item.get("x", 0)), int(item.get("y", 0)))
                self.render_layers(c, selected, context, origin=origin)
            return True
        except Exception as exc:
            self.status_bar_failed = True
            self.errors.append(f"status bar: {exc}")
            return False

    # -- layer rendering -------------------------------------------------
    def render_layers(self, c, layers: list, context: dict,
                      origin: tuple[int, int] = (0, 0)) -> None:
        ox, oy = origin
        for layer in layers or []:
            if not isinstance(layer, dict) or layer.get("visible") is False:
                continue
            if "rect" in layer:
                self._draw_rect(c, layer, ox, oy)
            elif "line" in layer:
                self._draw_line(c, layer, ox, oy)
            elif "image_path" in layer:
                self._draw_image(c, layer, ox, oy)
            elif "variable_name" in layer:
                self._draw_variable(c, layer, context, ox, oy)
            elif "text" in layer:
                self._draw_text(c, layer, str(layer.get("text") or ""), ox, oy)

    def _draw_rect(self, c, layer: dict, ox: int, oy: int) -> None:
        coords = layer.get("rect")
        if isinstance(coords, (list, tuple)) and len(coords) == 4:
            x0, y0, x1, y1 = (int(v) for v in coords)
        else:
            x0 = int(layer.get("x", 0))
            y0 = int(layer.get("y", 0))
            x1 = x0 + int(layer.get("width", 0))
            y1 = y0 + int(layer.get("height", 0))
        fill = self._layer_colour(layer, "fill", None)
        outline = self._layer_colour(layer, "outline", None)
        c.rect((x0 + ox, y0 + oy, x1 + ox, y1 + oy), fill=fill, outline=outline,
               width=int(layer.get("outline_width", 1)) if outline else 1)

    def _draw_line(self, c, layer: dict, ox: int, oy: int) -> None:
        coords = layer.get("line")
        if not isinstance(coords, (list, tuple)) or len(coords) != 4:
            return
        x0, y0, x1, y1 = (int(v) for v in coords)
        fill = self._layer_colour(layer, "fill", theme_module.LINE)
        c.line((x0 + ox, y0 + oy, x1 + ox, y1 + oy), fill=fill,
               width=int(layer.get("width", 1)))

    def _draw_image(self, c, layer: dict, ox: int, oy: int) -> None:
        recolour = self.color(layer.get("recolor_palette"))
        if recolour is None:
            recolour = _rgb(layer.get("recolor_rgb"))
        image = self._image(str(layer.get("image_path") or ""), recolour)
        if image is None:
            return
        x = int(layer.get("x", 0)) + ox
        y = int(layer.get("y", 0)) + oy
        c.image.paste(image, (x, y), image)

    def _draw_variable(self, c, layer: dict, context: dict,
                       ox: int, oy: int) -> None:
        name = str(layer.get("variable_name") or "")
        if name.startswith("$_"):
            name = name[2:]
        value = context.get(name, "")
        style = self._style(layer)
        toggle = layer.get("toggle_template") or style.get("toggle_template")
        if isinstance(toggle, dict):
            key = "enabled" if _truthy(value) else "disabled"
            self.render_layers(c, toggle.get(key, []), context,
                               origin=(ox + int(layer.get("x", 0)),
                                       oy + int(layer.get("y", 0))))
            return
        radio = layer.get("radio_template") or style.get("radio_template")
        if isinstance(radio, dict):
            key = "enabled" if _truthy(value) else "disabled"
            self.render_layers(c, radio.get(key, []), context,
                               origin=(ox + int(layer.get("x", 0)),
                                       oy + int(layer.get("y", 0))))
            return
        signal = layer.get("signal_template") or style.get("signal_template")
        if isinstance(signal, dict):
            self._draw_signal(c, signal, value, ox + int(layer.get("x", 0)),
                              oy + int(layer.get("y", 0)))
            return
        self._draw_text(c, style, "" if value is None else str(value), ox, oy)

    def _draw_signal(self, c, template: dict, value: Any, ox: int, oy: int) -> None:
        number = _number(value, 0.0)
        minimum = _number(template.get("min_threshold"), -100)
        weak = _number(template.get("weak_threshold"), -80)
        strong = _number(template.get("strong_threshold"), -60)
        maximum = _number(template.get("max_threshold"), -40)
        if number <= minimum:
            key = "minimum_signal"
        elif number <= weak:
            key = "weak_signal"
        elif number <= strong:
            key = "strong_signal"
        elif number <= maximum:
            key = "max_signal"
        else:
            key = "max_signal"
        layers = template.get(key)
        if isinstance(layers, list):
            self.render_layers(c, layers, {}, origin=(ox, oy))

    def _style(self, layer: dict) -> dict:
        style: dict = {}
        template = self.templates.get(str(layer.get("use_template") or ""))
        if isinstance(template, dict):
            style.update(template)
        inline = layer.get("string_template")
        if isinstance(inline, dict):
            style.update(inline)
        for key, value in layer.items():
            if key not in _STRUCTURAL_LAYER_KEYS:
                style[key] = value
        return style

    def _draw_text(self, c, style: dict, text: str, ox: int, oy: int) -> None:
        if style.get("visible") is False:
            return
        size = font_size(style.get("text_size"), theme_module.BODY_FONT)
        colour = self._layer_colour(style, "text", theme_module.TEXT)
        bold = bool(style.get("bold", False))
        mono = bool(style.get("mono", False))
        max_chars = style.get("max_chars")
        if max_chars is not None:
            try:
                text = text[:max(0, int(max_chars))]
            except (TypeError, ValueError):
                pass
        x = int(style.get("x", 0)) + ox
        y = int(style.get("y", 0)) + oy
        anchor = style.get("anchor")
        box = style.get("center_text_within")
        if isinstance(box, dict):
            start_x = int(box.get("start_x", x))
            end_x = int(box.get("end_x", x))
            start_y = int(box.get("start_y", y))
            end_y = int(box.get("end_y", y))
            x = (start_x + end_x) // 2 + ox
            y = (start_y + end_y) // 2 + oy
            anchor = anchor or "mm"
        wrap = bool(style.get("wrap_text", False))
        max_lines = int(style.get("max_lines", 0) or 0)
        if wrap:
            width = int(style.get("wrap_width", 0) or 0)
            if not width and isinstance(box, dict):
                width = int(box.get("end_x", 0)) - int(box.get("start_x", 0))
            if not width:
                width = theme_module.WIDTH - x - theme_module.PAD
            lines = c.wrap(text, width, size, bold, mono)
            if max_lines:
                lines = lines[:max_lines]
            line_h = int(style.get("line_height", theme_module.LINE_H))
            for index, line in enumerate(lines):
                c.text((x, y + index * line_h), line, size, colour, bold=bold,
                       anchor=anchor, mono=mono)
            return
        if not text:
            return
        c.text((x, y), text, size, colour, bold=bold, anchor=anchor, mono=mono)

    def _layer_colour(self, layer: dict, prefix: str, fallback):
        for key in (f"{prefix}_palette", f"{prefix}_color", prefix):
            value = layer.get(key)
            if value is None:
                continue
            colour = self.color(value)
            if colour is not None:
                return colour
        return fallback

    # -- images ----------------------------------------------------------
    def _image(self, relative: str, recolour: tuple[int, int, int] | None):
        if not relative:
            return None
        target = (self.root / relative).resolve()
        key = (str(target), recolour)
        if key in self._images:
            return self._images[key]
        if not _is_relative(target, self.root) or not target.is_file():
            self.errors.append(f"missing image: {relative}")
            self._images[key] = None
            return None
        try:
            image = Image.open(target).convert("RGBA")
        except Exception as exc:
            self.errors.append(f"{relative}: {exc}")
            self._images[key] = None
            return None
        if recolour is not None:
            alpha = image.getchannel("A")
            solid = Image.new("RGBA", image.size, (*recolour, 255))
            solid.putalpha(alpha)
            image = solid
        self._images[key] = image
        return image


# ---------------------------------------------------------------------------
# Live values
# ---------------------------------------------------------------------------

def status_context(app, screen) -> dict[str, str]:
    source = getattr(app, "input", None)
    sym = ""
    if getattr(source, "sym_active", False):
        sym = "SYM L" if getattr(source, "sym_locked", False) else "SYM"
    return {
        "BRAND": "CINDER",
        "BREADCRUMB": (getattr(screen, "breadcrumb", "") or "").upper(),
        "CLOCK": app.clock_text() if getattr(app.settings, "show_clock", True) else "",
        "BATTERY": app.battery_text() or "",
        "RF": getattr(app, "rf_state", "RF OFF"),
        "TX": getattr(app, "tx_state", "TX 0"),
        "SYM": sym,
    }


def status_states(app) -> dict[str, str]:
    battery = app.battery_text() or ""
    percent = 100
    if battery.endswith("%"):
        try:
            percent = int(battery.rstrip("%"))
        except ValueError:
            percent = 100
    if percent <= 10:
        battery_state = "critical"
    elif percent <= 25:
        battery_state = "low"
    else:
        battery_state = "ok"
    rf = getattr(app, "rf_state", "RF OFF")
    tx = getattr(app, "tx_state", "TX 0")
    source = getattr(app, "input", None)
    return {
        "battery": battery_state,
        "rf": "on" if rf != "RF OFF" else "off",
        "tx": "active" if tx not in ("TX 0", "TX IDLE") else "idle",
        "sym": "on" if getattr(source, "sym_active", False) else "off",
    }


def palette_preview(theme: Theme, names: list[str]) -> list[tuple[str, tuple[int, int, int]]]:
    out = []
    for name in names:
        colour = theme.color(name)
        if colour is not None:
            out.append((name, colour))
    return out
