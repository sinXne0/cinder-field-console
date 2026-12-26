"""Home dashboard: a one-card carousel over the module deck."""

from __future__ import annotations

import time

from .. import theme
from ..ui.canvas import Canvas
from ..ui.static_bg import StaticBackground
from ..ui.widgets import draw_bottom_bar, draw_top_bar
from .base import Screen

CENTER_W = 164
CENTER_H = 86
SIDE_W = 58
SIDE_H = 64
CENTER_X = theme.WIDTH // 2
CAROUSEL_CY = 82
SPACING = 123
INDICATOR_Y = 130

CATEGORY_ORDER = ("field", "pet", "network", "tools", "system")
CATEGORY_LABELS = {
    "field": "FIELD",
    "pet": "PET",
    "network": "NETWORK",
    "tools": "TOOLS",
    "system": "SYSTEM",
}
CATEGORY_PALETTE_NAMES = {
    "field": "accent",
    "pet": "amber",
    "network": "blue",
    "tools": "amber",
    "system": "acid",
}

MODULES = [
    # Field
    ("mission", "Mission Control", "shield", "GPS + radios + queue", "field"),
    ("missionreport", "Mission & Report", "logs", "redacted report ZIP", "field"),
    ("wifi", "Wi-Fi", "wifi", "passive scan", "field"),
    ("bluetooth", "Bluetooth", "bt", "recon", "field"),
    ("recon", "Recon", "net", "APs + clients", "field"),
    ("posture", "Wi-Fi Posture", "shield", "WPA3 / PMF audit", "field"),
    ("wids", "Rogue AP / WIDS", "shield", "evil twin + deauth", "field"),
    ("pwnagotchi", "Pwnagotchi", "wifi", "auto handshakes", "field"),
    ("nightrider", "Nightrider", "wifi", "WiFi + BLE wardrive", "field"),
    ("gps", "GPS", "net", "receiver + satellites", "field"),
    # Companion
    ("pet", "Cinder Pet", "media", "care + training", "pet"),
    ("lora", "LoRa", "net", "APRS", "field"),
    ("rfops", "RF Ops", "net", "2 field tools", "field"),
    ("rfsensors", "RF Sensors", "wifi", "rtl_433", "field"),
    ("wififinder", "Wi-Fi Radar", "wifi", "signal + clicks", "field"),
    ("subghz", "Sub-GHz", "wifi", "CC1101 OOK", "field"),
    ("nfc", "NFC Ghost", "nfc", "read · clone · emulate", "field"),
    ("spectrum", "Wi-Fi Spectrum", "wifi", "live waterfall", "field"),
    ("planes", "Planes", "net", "aircraft", "field"),
    # Network
    ("net", "Network", "net", "tools", "network"),
    ("lanops", "LAN Ops", "net", "ethernet", "network"),
    ("netpoison", "NetPoison", "shield", "IPv6 RA + relay", "network"),
    ("mitm", "MITM", "shield", "ARP poison", "network"),
    ("plug", "Plug", "usb", "USB implant", "network"),
    ("strike", "Strike", "shield", "web workflow", "network"),
    ("onslaught", "Onslaught", "skull", "login storm", "network"),
    ("aftermath", "Aftermath", "web", "auth web map", "network"),
    ("iot", "IoT / Matter", "net", "mDNS + Thread", "network"),
    ("zerodesk", "ZeroDesk", "code", "browser", "network"),
    ("apps", "Apps", "code", "installed", "network"),
    ("store", "Store", "net", "install", "network"),
    # Tools
    ("terminal", "Terminal", "code", "kali bash", "tools"),
    ("payloads", "Payloads", "code", "python", "tools"),
    ("ir", "Infrared", "ir", "LIRC", "tools"),
    ("bluekey", "BlueKey", "bt", "BLE HID", "tools"),
    ("gatt", "BLE GATT", "bt", "services + read/write", "tools"),
    ("usb", "USB", "usb", "serial", "tools"),
    ("adapters", "Adapters", "wifi", "Wi-Fi + BT + USB serial", "tools"),
    ("gpio", "GPIO", "gpio", "read-only", "tools"),
    ("media", "Media", "media", "media", "tools"),
    # System
    ("logs", "Logs", "logs", "session", "system"),
    ("loot", "Loot", "logs", "browse + clear", "system"),
    ("doctor", "Cinder Doctor", "shield", "self-check + fixes", "system"),
    ("jobs", "Jobs centre", "power", "running + history", "system"),
    ("vault", "Encrypted vault", "shield", "AES-256 loot", "system"),
    ("licenses", "Licenses / SBOM", "help", "components + notices", "system"),
    ("toolchain", "Toolchain", "settings", "versions + updates", "system"),
    ("settings", "Settings", "settings", "policy", "system"),
    ("help", "Help", "help", "recovery", "system"),
]


def _mix(first, second, amount: float):
    """Blend two RGB tuples for the carousel depth effect."""
    amount = max(0.0, min(1.0, amount))
    return tuple(int(a + (b - a) * amount) for a, b in zip(first, second))


DEFAULT_HEADER = {
    "category": {"x": theme.PAD, "y": theme.CONTENT_TOP + 2, "size": "small",
                 "bold": True, "anchor": "la"},
    "index": {"y": theme.CONTENT_TOP + 2, "size": "small", "color": "text_faint",
              "gap": 6, "anchor": "la"},
    "scope": {"x": theme.WIDTH - theme.PAD, "y": theme.CONTENT_TOP + 2,
              "size": "small", "anchor": "ra", "color_on": "acid",
              "color_off": "amber"},
    "rule": {"visible": True, "y": theme.CONTENT_TOP + 14, "x0": theme.PAD,
             "x1": theme.WIDTH - theme.PAD, "color": "line_soft"},
}

DEFAULT_CAROUSEL = {
    "center_width": CENTER_W,
    "center_height": CENTER_H,
    "side_width": SIDE_W,
    "side_height": SIDE_H,
    "center_x": CENTER_X,
    "center_y": CAROUSEL_CY,
    "spacing": SPACING,
    "indicator_y": INDICATOR_Y,
    "indicator_gap": 2,
    "indicator_height": 4,
    "name_size": 16,
    "sub_size": 10,
    "status_size": 9,
    "side_name_size": 9,
    "side_status_size": 8,
    "rich_threshold": 120,
    "stripe_width": 3,
    "icon_size": 22,
    "side_icon_size": 14,
    "arrow_size": 14,
}


def _merge_style(defaults: dict, overrides: dict | None) -> dict:
    merged = {key: dict(value) if isinstance(value, dict) else value
              for key, value in defaults.items()}
    for key, value in (overrides or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key].update(value)
        else:
            merged[key] = value
    return merged


def _int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class HomeScreen(Screen):
    title = "Dashboard"
    breadcrumb = "Home"
    # The background is static and the clock ticks once a second.
    refresh_interval = 1.0

    def __init__(self, app):
        super().__init__(app)
        self.decks = {category: [i for i, row in enumerate(MODULES)
                                 if row[4] == category]
                      for category in CATEGORY_ORDER}
        self.category = 0
        self.local_index = 0
        self.visual_index = 0.0
        self.index = self.current_deck()[0]
        self.right_hint = f"{len(self.current_deck())} modules"
        self._status_cache: dict[str, tuple[float, str]] = {}
        background = getattr(app, "home_background", None)
        if background is None:
            background = StaticBackground(app.paths)
            app.home_background = background
        self.background = background
        self._load_style()

    def _load_style(self) -> None:
        themed = getattr(self.app, "theme", None)
        style = (themed.home_style if themed is not None else {}) or {}
        self.header_style = _merge_style(DEFAULT_HEADER, style.get("header"))
        carousel = _merge_style(DEFAULT_CAROUSEL, style.get("carousel"))
        self.carousel_style = carousel
        self.center_w = _int(carousel.get("center_width"), CENTER_W)
        self.center_h = _int(carousel.get("center_height"), CENTER_H)
        self.side_w = _int(carousel.get("side_width"), SIDE_W)
        self.side_h = _int(carousel.get("side_height"), SIDE_H)
        self.center_x = _int(carousel.get("center_x"), CENTER_X)
        self.center_y = _int(carousel.get("center_y"), CAROUSEL_CY)
        self.spacing = _int(carousel.get("spacing"), SPACING)
        self.indicator_y = _int(carousel.get("indicator_y"), INDICATOR_Y)
        self.indicator_gap = _int(carousel.get("indicator_gap"), 2)
        self.indicator_height = _int(carousel.get("indicator_height"), 4)
        def size(key, default, high=96):
            return max(1, min(high, _int(carousel.get(key), default)))

        self.name_size = size("name_size", 16)
        self.sub_size = size("sub_size", 10)
        self.status_size = size("status_size", 9)
        self.side_name_size = size("side_name_size", 9)
        self.side_status_size = size("side_status_size", 8)
        self.rich_threshold = max(1, _int(carousel.get("rich_threshold"), 120))
        self.stripe_width = max(0, min(32, _int(carousel.get("stripe_width"), 3)))
        self.icon_size = size("icon_size", 22)
        self.side_icon_size = size("side_icon_size", 14)
        self.arrow_size = size("arrow_size", 14)
        category_colours = style.get("category_colours")
        self.category_palette = dict(CATEGORY_PALETTE_NAMES)
        if isinstance(category_colours, dict):
            self.category_palette.update({
                str(key): str(value) for key, value in category_colours.items()
            })

    def _palette(self, name, fallback):
        themed = getattr(self.app, "theme", None)
        if themed is not None:
            return themed.color(name, fallback)
        return fallback

    def _size(self, value, default: int) -> int:
        if isinstance(value, int):
            return value
        return {"small": theme.SMALL_FONT, "medium": theme.BODY_FONT,
                "large": theme.TITLE_FONT}.get(str(value or ""), default)

    def current_deck(self) -> list[int]:
        return self.decks[CATEGORY_ORDER[self.category]]

    @property
    def category_key(self) -> str:
        return CATEGORY_ORDER[self.category]

    @property
    def category_label(self) -> str:
        return CATEGORY_LABELS[self.category_key]

    @property
    def category_colour(self):
        name = self.category_palette.get(self.category_key, "accent")
        fallback = getattr(theme, name.upper(), theme.ACCENT)
        return self._palette(name, fallback)

    def select_key(self, key: str) -> None:
        """Move the carousel to a module key, used by screenshots and tests."""
        for category_index, category in enumerate(CATEGORY_ORDER):
            deck = self.decks[category]
            for local_index, global_index in enumerate(deck):
                if MODULES[global_index][0] == key:
                    self.category = category_index
                    self.local_index = local_index
                    self.visual_index = float(local_index)
                    self.index = global_index
                    return

    def hints(self):
        return [("\u25c0 \u25b6", "Pick"), ("\u25b2 \u25bc", "Category"),
                ("enter", "Open"), ("s", "Search")]

    def on_enter(self) -> None:
        self._load_style()
        self.app.update_rf_state()

    def on_key(self, event) -> bool:
        if event.key == "left":
            self._move(-1)
        elif event.key == "right":
            self._move(1)
        elif event.key == "up":
            self._change_category(-1)
        elif event.key == "down":
            self._change_category(1)
        elif event.key in ("enter", "space"):
            self.open(self.index)
        elif event.key in ("s", "/"):
            from .search import SearchScreen
            self.app.push(SearchScreen(self.app))
        elif event.key == "t":
            from .terminal import TerminalScreen
            self.app.push(TerminalScreen(self.app))
        elif event.key in ("?", "help"):
            from .base import HelpScreen
            self.app.push(HelpScreen(self.app))
        elif event.key == "esc":
            self._power_menu()
        elif event.key == "f10":
            self.app.system_action("restart")
        else:
            return False
        self.app.invalidate()
        return True

    def _move(self, step: int) -> None:
        deck = self.current_deck()
        self.local_index = (self.local_index + step) % len(deck)
        self.index = deck[self.local_index]

    def _change_category(self, step: int) -> None:
        self.category = (self.category + step) % len(CATEGORY_ORDER)
        self.local_index = 0
        self.visual_index = 0.0
        self.index = self.current_deck()[0]

    def on_tick(self, now: float) -> bool:
        # The background is one cached image; only the carousel needs frames.
        changed = False
        count = len(self.current_deck())
        if count <= 1:
            self.visual_index = float(self.local_index)
            return changed
        delta = (self.local_index - self.visual_index + count / 2.0) % count - count / 2.0
        if abs(delta) < 0.02:
            target = float(self.local_index % count)
            if abs(self.visual_index - target) > 1e-6:
                self.visual_index = target
                return True
            return changed
        self.visual_index = (self.visual_index + delta * 0.34) % count
        return True

    def open(self, index: int) -> None:
        key = MODULES[index][0]
        if key == "store":
            from .store import launch_app_store
            launch_app_store(self.app)
            return
        if key == "planes":
            from ..hardware import apps
            entry = apps.find_app("planes")
            if entry is not None:
                argv = apps.launch_argv(entry)
                if argv and self.app.launch_fullscreen(
                        argv, entry.name, cwd=entry.path or None):
                    return
                self.app.toast("Planes did not start")
        screen = _make_screen(self.app, key)
        if screen is not None:
            self.app.push(screen)

    def _power_menu(self) -> None:
        items = [
            ("Restart CINDER", "reload the interface", lambda: self.app.system_action("restart")),
            ("Reboot", "restart the device", lambda: self.app.system_action("reboot")),
            ("Power off", "halt safely", lambda: self.app.system_action("poweroff")),
        ]
        from .base import ListScreen
        from ..ui.widgets import MenuItem

        class PowerScreen(ListScreen):
            title = "Session"
            breadcrumb = "Session"

            def __init__(self, app):
                super().__init__(app)
                self.set_items([MenuItem(label=a, detail=b) for a, b, _ in items])
                self.on_activate = lambda item: dict((a, c) for a, _, c in items)[item.label]()

            def hints(self):
                return [("up/down", "Move"), ("enter", "Select"), ("esc", "Back")]

        self.app.push(PowerScreen(self.app))

    def draw(self, c: Canvas) -> None:
        if getattr(self.app.settings, "home_background", True):
            self.background.draw(c)
        else:
            themed = getattr(self.app, "theme", None)
            if themed is not None:
                try:
                    themed.render_background(c)
                except Exception:
                    pass
        draw_top_bar(c, self.app, self)
        self._draw_header(c)
        self._draw_carousel(c)
        self._draw_indicator(c)
        self.right_hint = f"{self.local_index + 1:02d}/{len(self.current_deck())}"
        draw_bottom_bar(c, self, self.right_hint)

    def _draw_header(self, c: Canvas) -> None:
        cat = self.header_style.get("category", {})
        size = self._size(cat.get("size"), theme.SMALL_FONT)
        cat_x = _int(cat.get("x"), theme.PAD)
        cat_y = _int(cat.get("y"), theme.CONTENT_TOP + 2)
        bold = bool(cat.get("bold", True))
        anchor = cat.get("anchor") or "la"
        c.text((cat_x, cat_y), self.category_label, size,
               self.category_colour, bold=bold, anchor=anchor)
        index = self.header_style.get("index", {})
        index_x = index.get("x")
        if index_x is None:
            index_x = cat_x + c.text_width(self.category_label, size, bold) + _int(
                index.get("gap"), 6)
        c.text((_int(index_x, cat_x), _int(index.get("y"), cat_y)),
               f"{self.category + 1}/{len(CATEGORY_ORDER)}",
               self._size(index.get("size"), theme.SMALL_FONT),
               self._palette(index.get("color", "text_faint"), theme.TEXT_FAINT),
               anchor=index.get("anchor") or "la")
        scope = self.header_style.get("scope", {})
        scope_on = self.app.scope.enabled
        scope_colour = self._palette(
            scope.get("color_on" if scope_on else "color_off",
                      "acid" if scope_on else "amber"),
            theme.ACID if scope_on else theme.AMBER,
        )
        c.text((_int(scope.get("x"), theme.WIDTH - theme.PAD),
                _int(scope.get("y"), theme.CONTENT_TOP + 2)),
               "SCOPE ON" if scope_on else "SCOPE OFF",
               self._size(scope.get("size"), theme.SMALL_FONT),
               scope_colour, anchor=scope.get("anchor") or "ra")
        activity = getattr(self.app, "activity", None)
        unread = int(getattr(activity, "unread", 0) or 0)
        if unread:
            badge = "!" + (str(unread) if unread < 10 else "9+")
            c.text((theme.WIDTH // 2, cat_y), badge, self._size(
                index.get("size"), theme.SMALL_FONT),
                self._palette("amber", theme.AMBER), bold=True, anchor="ma")
        rule = self.header_style.get("rule", {})
        if rule.get("visible", True):
            rule_y = _int(rule.get("y"), theme.CONTENT_TOP + 14)
            c.line((_int(rule.get("x0"), theme.PAD), rule_y,
                    _int(rule.get("x1"), theme.WIDTH - theme.PAD), rule_y),
                   fill=self._palette(rule.get("color", "line_soft"), theme.LINE_SOFT))

    def _draw_carousel(self, c: Canvas) -> None:
        deck = self.current_deck()
        count = len(deck)
        cards = []
        for position, global_index in enumerate(deck):
            delta = (position - self.visual_index) % count
            if delta > count / 2.0:
                delta -= count
            if abs(delta) > 1.35:
                continue
            t = max(0.0, min(1.0, 1.0 - abs(delta)))
            t = t * t * (3.0 - 2.0 * t)
            cards.append((global_index, delta, t))
        for global_index, delta, t in sorted(cards, key=lambda row: row[2]):
            self._draw_card(c, global_index, delta, t)

    def _draw_pet_icon(self, c: Canvas, key: str, x: int, y: int,
                       size: int, t: float) -> bool:
        if key != "pet":
            return False
        service = getattr(self.app, "pet", None)
        if service is None:
            from ..hardware.pet import PetService
            service = PetService(self.app.paths, self.app)
            self.app.pet = service
        image = service.visual(size=size)
        if image is None:
            return False
        c.image.paste(image, (x, y), image)
        return True

    def _draw_card(self, c: Canvas, index: int, delta: float, t: float) -> None:
        key, label, icon, sub, _category = MODULES[index]
        accent = self.category_colour
        w = int(round(self.side_w + (self.center_w - self.side_w) * t))
        h = int(round(self.side_h + (self.center_h - self.side_h) * t))
        cx = int(round(self.center_x + delta * self.spacing))
        x0, y0 = cx - w // 2, self.center_y - h // 2
        x1, y1 = x0 + w, y0 + h
        fill = _mix(theme.PANEL, theme.PANEL_HI, t)
        outline = _mix(theme.LINE_SOFT, accent, t)
        c.rect((x0, y0, x1, y1), fill=fill, outline=outline,
               width=2 if t > 0.85 else 1)
        c.rect((x0, y0, x0 + self.stripe_width, y1),
               fill=_mix(theme.LINE, accent, t))
        status = self._module_status(key, sub)
        status_colour = _mix(theme.TEXT_FAINT,
                             theme.status_colour(self._module_colour(key)), t)
        if w >= self.rich_threshold:
            pet_card = key == "pet"
            if not self._draw_pet_icon(c, key, x0 + 6, y0 + 7,
                                       40 if pet_card else 30, t):
                c.icon(icon, x0 + 12, y0 + 11,
                       _mix(theme.TEXT_DIM, accent, t), self.icon_size)
            c.text((x0 + (50 if pet_card else 42), y0 + 17),
                   c.fit(label, max(20, w - 54), self.name_size, bold=True),
                   self.name_size, _mix(theme.TEXT_DIM, theme.TEXT, t),
                   bold=True, anchor="lm")
            c.text((x0 + 12, y0 + 49), c.fit(sub, w - 24, self.sub_size),
                   self.sub_size, _mix(theme.TEXT_FAINT, theme.TEXT_DIM, t),
                   anchor="lm")
            c.text((x0 + 12, y0 + 65), c.fit(status, w - 38, self.status_size),
                   self.status_size, status_colour, anchor="lm")
            if t > 0.7:
                c.text((x1 - 12, y0 + 65), "\u203a", self.arrow_size,
                       _mix(theme.TEXT_FAINT, accent, t), anchor="rm")
        else:
            if not self._draw_pet_icon(c, key, cx - (self.side_icon_size + 4) // 2,
                                       y0 + 6, self.side_icon_size + 4, t):
                c.icon(icon, cx - self.side_icon_size // 2, y0 + 8,
                       _mix(theme.TEXT_FAINT, accent, t), self.side_icon_size)
            c.text((cx, y0 + 33),
                   c.fit(label, w - 8, self.side_name_size, bold=True),
                   self.side_name_size,
                   _mix(theme.TEXT_FAINT, theme.TEXT_DIM, t), bold=True, anchor="ma")
            c.text((cx, y0 + 47),
                   c.fit(status, w - 8, self.side_status_size),
                   self.side_status_size, status_colour, anchor="ma")

    def _draw_indicator(self, c: Canvas) -> None:
        count = len(self.current_deck())
        gap = self.indicator_gap
        usable = theme.WIDTH - 2 * theme.PAD
        seg_w = max(6, (usable - gap * (count - 1)) // count)
        total = seg_w * count + gap * (count - 1)
        sx = theme.PAD + (usable - total) // 2
        for i in range(count):
            x = sx + i * (seg_w + gap)
            if i == self.local_index:
                c.rect((x, self.indicator_y - 1, x + seg_w,
                        self.indicator_y + self.indicator_height + 1),
                       fill=self.category_colour)
            else:
                c.rect((x, self.indicator_y, x + seg_w,
                        self.indicator_y + self.indicator_height),
                       fill=theme.LINE_SOFT)

    _STATUS_TTL = {
        "zerodesk": 10.0, "lanops": 5.0, "netpoison": 5.0, "loot": 5.0,
        "vault": 5.0, "missionreport": 3.0, "apps": 5.0, "planes": 5.0,
        "toolchain": 5.0, "store": 5.0,
    }

    def _module_status(self, key: str, fallback: str) -> str:
        ttl = self._STATUS_TTL.get(key)
        if ttl:
            now = time.monotonic()
            cached = self._status_cache.get(key)
            if cached is not None and now - cached[0] < ttl:
                return cached[1]
            value = self._module_status_live(key, fallback)
            self._status_cache[key] = (now, value)
            return value
        return self._module_status_live(key, fallback)

    def _module_status_live(self, key: str, fallback: str) -> str:
        if key == "missionreport":
            from ..hardware import mission_report
            data = mission_report.load(self.app.paths)
            if data.get("active"):
                return "ACTIVE · " + (data.get("name") or "mission")[:18]
            return f"{(data.get('name') or 'no mission')[:18]}"
        if key == "jobs":
            active = sum(1 for job in getattr(self.app, "jobs", []) or []
                         if not job.done)
            return f"{active} active" if active else "idle"
        if key == "vault":
            from ..hardware import vault
            count = len(vault.entries(self.app.paths))
            return f"{count} locked" if count else "empty"
        if key == "doctor":
            return "self-check"
        if key == "licenses":
            return "MIT + notices"
        if key == "help":
            return "recovery"
        if key == "settings":
            return "policy"
        if key == "logs":
            return "session"
        if key == "loot":
            from ..hardware import loot as loot_hw
            info = loot_hw.summary(self.app.paths)
            return f"{info['files']} files"
        if key == "recon":
            scanner = getattr(self.app, "recon_scanner", None)
            if scanner is None:
                return "start recon"
            snap = scanner.snapshot()
            return f"{len(snap['aps'])}a {len(snap['clients'])}c"
        if key == "pet":
            service = getattr(self.app, "pet", None)
            if service is None:
                from ..hardware.pet import PetService
                service = PetService(self.app.paths, self.app)
                self.app.pet = service
            snap = service.status()
            return f"Lv {snap['level']} · {snap['mood']}"
        if key == "pwnagotchi":
            engine = getattr(self.app, "pwnagotchi", None)
            if engine is None:
                from ..hardware.pwnagotchi import PwnagotchiService
                engine = PwnagotchiService(
                    self.app.paths, self.app.settings,
                    sim=self.app.radio_sim)
                self.app.pwnagotchi = engine
            snap = engine.status()
            if snap["running"]:
                return f"{snap['handshakes']} hs · {snap['state']}"
            if snap.get("missing"):
                return "runtime setup"
            if snap["error"]:
                return "adapter needed"
            return "auto handshakes"
        if key == "lora":
            session = getattr(self.app, "lora_session", None)
            if session is not None and session.running:
                status = session.status()
                return f"{status['rx']} rx" if status["rx"] else "APRS"
            cap = self.app.caps.get("lora")
            if cap is not None and cap.status == "degraded":
                return "cap missing"
            return "APRS" if cap is None or cap.ok else "unavailable"
        if key == "wififinder":
            session = getattr(self.app, "wifi_finder", None)
            if session is not None and session.running:
                value = (session.filtered if session.filtered is not None
                         else session.rssi)
                return f"{value:.0f} dBm" if value is not None else "searching"
            return "signal + clicks"
        if key == "subghz":
            from ..hardware import subghz
            return subghz.short_status()
        if key == "nfc":
            session = getattr(self.app, "nfc_session", None)
            if session is not None:
                snap = session.snapshot()
                if snap.get("running"):
                    return str(snap.get("mode") or "active")
                if snap.get("state") == "failed":
                    error = str(snap.get("error") or "")
                    if "ST25R3916" in error or "spi" in error.lower():
                        return "cap needed"
            if getattr(self.app, "nfc_card", None):
                return "card ready"
            return "card cloner"
        if key == "rfops":
            tracker = getattr(self.app, "tracker_monitor", None)
            survey = getattr(self.app, "rfsurvey_session", None)
            if tracker is not None and tracker.running:
                return "tracking"
            if survey is not None and survey.running:
                return "surveying"
            return "2 tools"
        if key == "lanops":
            from ..hardware import lanops
            return lanops.short_status()
        if key == "netpoison":
            from ..hardware import netpoison
            return netpoison.short_status()
        if key == "mitm":
            from ..hardware import mitm
            return mitm.short_status()
        if key == "plug":
            from ..hardware import plug
            return plug.short_status()
        if key == "strike":
            session = getattr(self.app, "strike_session", None)
            if session is not None and session.running:
                return session.phase.lower()
            return "workflow"
        if key == "onslaught":
            session = getattr(self.app, "onslaught_session", None)
            if session is not None:
                snap = session.snapshot()
                if snap.get("running"):
                    return f"{snap['attempts']}/{snap['total']}"
                if snap.get("found"):
                    return "breached"
            return "login storm"
        if key == "aftermath":
            session = getattr(self.app, "aftermath_session", None)
            if session is not None:
                snap = session.snapshot()
                if snap.get("running"):
                    return f"{snap.get('pages', 0)} pages"
                if snap.get("state") == "done":
                    risky = int(snap.get("risky") or 0)
                    return f"{risky} risky" if risky else "mapped"
            return "auth web map"
        if key == "bluekey":
            from ..hardware import bluekey
            return bluekey.short_status()
        if key == "gatt":
            session = getattr(self.app, "gatt_session", None)
            if session is not None and getattr(session, "state", "") == "connected":
                return f"{len(session.services)} services"
            return "read/write/notify"
        if key == "toolchain":
            from ..hardware import toolchain
            return toolchain.short_status()
        if key == "wids":
            monitor = getattr(self.app, "wids_monitor", None)
            if monitor is not None and getattr(monitor, "running", False):
                return str(monitor.snapshot().get("frames", 0)) + " frames"
            return "baseline + deauth"
        if key == "rfsensors":
            session = getattr(self.app, "rf_sensor_session", None)
            if session is not None and getattr(session, "running", False):
                return f"{session.snapshot().get('packets', 0)} packets"
            return "rtl_433"
        if key == "iot":
            return "mDNS + Thread"
        if key == "zerodesk":
            from ..hardware import zerodesk
            if self.app.sim:
                return "simulator"
            if not zerodesk.installed():
                return "not installed"
            return "running" if zerodesk.active() else "stopped"
        if key == "apps":
            from ..hardware import apps
            cached = getattr(self, "_apps_count", None)
            if cached is None:
                cached = len(apps.installed_apps())
                self._apps_count = cached
            return f"{cached} apps"
        if key == "store":
            return "browser"
        if key == "planes":
            from ..hardware import apps
            cached = getattr(self, "_planes_installed", None)
            if cached is None:
                cached = any("planes" in app.name.lower()
                             for app in apps.installed_apps())
                self._planes_installed = cached
            return "installed" if cached else "not installed"
        if key == "terminal":
            return "kali bash"
        if key == "system":
            return "diagnostics"
        if key == "media":
            camera = self.app.caps.get("camera")
            audio = self.app.caps.get("audio")
            if camera and audio and camera.ok and audio.ok:
                return "ready"
            if camera and not camera.ok and audio and audio.ok:
                return "audio"
            if audio and not audio.ok and camera and camera.ok:
                return "camera"
            if camera and not camera.ok and audio and not audio.ok:
                return "unavailable"
            return fallback
        if key == "payloads":
            try:
                from ..payloads.store import PayloadStore
                count = len(PayloadStore(self.app.paths).scan())
                return f"{count} items"
            except Exception:
                return fallback
        if key == "ir":
            ir = self.app.caps.get("ir")
            if ir is not None and ir.status == "degraded":
                return "receive"
        cap = self.app.caps.get(key)
        if cap is None:
            return fallback
        if not cap.ok:
            return "unavailable"
        if cap.status == "verified":
            return "verified"
        if cap.status == "degraded":
            return "partial"
        if cap.status == "unverified":
            return "unverified"
        if cap.status == "ready":
            return "ready"
        return fallback

    def _module_colour(self, key: str) -> str:
        cap = self.app.caps.get(key)
        if cap is None:
            return "available"
        return cap.status


def _make_screen(app, key: str):
    if key == "mission":
        from .mission import MissionControlScreen
        return MissionControlScreen(app)
    if key == "missionreport":
        from .mission_report import MissionReportScreen
        return MissionReportScreen(app)
    if key == "doctor":
        from .doctor import DoctorScreen
        return DoctorScreen(app)
    if key == "setup":
        from .doctor import SetupWizardScreen
        return SetupWizardScreen(app)
    if key == "caps":
        from .doctor import CapsScreen
        return CapsScreen(app)
    if key == "jobs":
        from .jobs import JobsScreen
        return JobsScreen(app)
    if key == "vault":
        from .vault import VaultScreen
        return VaultScreen(app)
    if key == "licenses":
        from .licenses import screen as licenses_screen
        return licenses_screen(app)
    if key == "backup":
        from .backup import BackupScreen
        return BackupScreen(app)
    if key == "gps":
        from .gps import GpsScreen
        return GpsScreen(app)
    if key == "adapters":
        from .adapters import AdapterScreen
        return AdapterScreen(app)
    if key == "wifi":
        from .wifi import WifiScreen
        return WifiScreen(app)
    if key == "bluetooth":
        from .bluetooth import BluetoothScreen
        return BluetoothScreen(app)
    if key == "posture":
        from .posture import PostureScreen
        return PostureScreen(app)
    if key == "wids":
        from .wids import WidsScreen
        return WidsScreen(app)
    if key == "rfsensors":
        from .rfsensors import RfSensorsScreen
        return RfSensorsScreen(app)
    if key == "recon":
        from .recon import ReconScreen
        return ReconScreen(app)
    if key == "pwnagotchi":
        from .pwnagotchi import PwnagotchiScreen
        return PwnagotchiScreen(app)
    if key == "pet":
        from .pet import PetScreen
        return PetScreen(app)
    if key == "nightrider":
        from .nightrider import NightriderScreen
        return NightriderScreen(app)
    if key == "lora":
        from .lora import LoraScreen
        return LoraScreen(app)
    if key == "rfops":
        from .rfops import RFOpsScreen
        return RFOpsScreen(app)
    if key == "peopleradar":
        from .peopleradar import PeopleRadarScreen
        return PeopleRadarScreen(app)
    if key == "wififinder":
        from .wififinder import WifiFinderScreen
        return WifiFinderScreen(app)
    if key == "subghz":
        from .subghz import SubGhzScreen
        return SubGhzScreen(app)
    if key == "spectrum":
        from .spectrum import SpectrumScreen
        return SpectrumScreen(app)
    if key == "nfc":
        from .nfc import NfcGhostScreen
        return NfcGhostScreen(app)
    if key == "zerodesk":
        from .zerodesk import ZeroDeskScreen
        return ZeroDeskScreen(app)
    if key == "apps":
        from .apps import AppsScreen
        return AppsScreen(app)
    if key == "store":
        from .apps import StoreScreen
        return StoreScreen(app)
    if key == "planes":
        from ..hardware import apps as app_store
        from .apps import AppDetailScreen
        from .base import TextScreen
        entry = app_store.find_app("planes")
        if entry is None:
            return TextScreen(app, "Planes Overhead", [
                "# not installed",
                "Install Planes Overhead from the Store.",
                "It is a live ADS-B radar with routes and alerts.",
            ], "Planes")
        return AppDetailScreen(app, entry)
    if key == "net":
        from .network import NetworkScreen
        return NetworkScreen(app)
    if key == "lanops":
        from .lanops import LanOpsScreen
        return LanOpsScreen(app)
    if key == "netpoison":
        from .netpoison import NetPoisonScreen
        return NetPoisonScreen(app)
    if key == "mitm":
        from .mitm import MitmScreen
        return MitmScreen(app)
    if key == "plug":
        from .plug import PlugScreen
        return PlugScreen(app)
    if key == "strike":
        from .strike import StrikeScreen
        return StrikeScreen(app)
    if key == "onslaught":
        from .onslaught import OnslaughtScreen
        return OnslaughtScreen(app)
    if key == "aftermath":
        from .aftermath import AftermathScreen
        return AftermathScreen(app)
    if key == "iot":
        from .iot import IotScreen
        return IotScreen(app)
    if key == "terminal":
        from .terminal import TerminalScreen
        return TerminalScreen(app)
    if key == "payloads":
        from .payloads import PayloadsScreen
        return PayloadsScreen(app)
    if key == "ir":
        from .ir import IRScreen
        return IRScreen(app)
    if key == "bluekey":
        from .bluekey import BlueKeyScreen
        return BlueKeyScreen(app)
    if key == "gatt":
        from .gatt import GattScreen
        return GattScreen(app)
    if key == "usb":
        from .usb import USBScreen
        return USBScreen(app)
    if key == "gpio":
        from .gpio import GPIOScreen
        return GPIOScreen(app)

    if key == "media":
        from .media import MediaScreen
        return MediaScreen(app)
    if key == "logs":
        from .logs import LogsScreen
        return LogsScreen(app)
    if key == "loot":
        from .loot import LootScreen
        return LootScreen(app)
    if key == "system":
        from .system_screen import SystemScreen
        return SystemScreen(app)
    if key == "settings":
        from .settings import SettingsScreen
        return SettingsScreen(app)
    if key == "toolchain":
        from .toolchain import ToolchainScreen
        return ToolchainScreen(app)
    if key == "help":
        from .recovery import RecoveryScreen
        return RecoveryScreen(app)
    return None
