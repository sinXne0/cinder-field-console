"""Cinder Pet: an ember-fox companion with care, training and progression."""

from __future__ import annotations

from .. import theme
from ..hardware.pet import PetService
from ..ui.canvas import Canvas
from ..ui.widgets import MenuItem, draw_bottom_bar, draw_top_bar
from .base import ListScreen, Screen, TextScreen

SPRITE_X = 1
SPRITE_Y = 10
PANEL_X = 152
BAR_X = 196
BAR_W = 108
BAR_H = 6


def _service(app) -> PetService:
    service = getattr(app, "pet", None)
    if service is None:
        service = PetService(app.paths, app)
        app.pet = service
    return service


def _bar(c: Canvas, y: int, label: str, value: int, colour,
         high_contrast: bool) -> None:
    track = theme.PANEL_HI if not high_contrast else theme.LINE
    c.text((PANEL_X, y - 3), label, 8,
           theme.TEXT if high_contrast else theme.TEXT_FAINT, bold=True)
    c.rect((BAR_X, y, BAR_X + BAR_W, y + BAR_H), fill=track)
    fill = max(0, min(BAR_W, int(BAR_W * max(0, min(100, value)) / 100)))
    if fill:
        c.rect((BAR_X, y, BAR_X + fill, y + BAR_H), fill=colour)
    c.text((BAR_X + BAR_W + 4, y + 3), str(int(value)), 7,
           theme.TEXT if high_contrast else theme.TEXT_DIM, anchor="lm")


class PetScreen(Screen):
    title = "Cinder Pet"
    breadcrumb = "Pet / Cinder"
    # f/t/n/p/m must be literal; arrows still work.
    arrow_aliases = False

    def __init__(self, app):
        super().__init__(app)
        self.service = _service(app)
        self._last_draw = 0.0

    def on_enter(self) -> None:
        self.service.resume()

    def on_removed(self) -> None:
        if self.service._training_active:
            self.service.stop_training()
        self.service.save()

    def hints(self):
        if self.service._training_active:
            return [("space", "Strike"), ("x", "Dodge"), ("esc", "Stop")]
        return [("e", "Feed"), ("p", "Pet"), ("n", "Nap"), ("m", "Menu")]

    def on_tick(self, now: float) -> bool:
        self.service.tick(now)
        if now - self._last_draw < 0.08:
            return False
        self._last_draw = now
        return True

    def on_key(self, event) -> bool:
        training = self.service._training_active
        if event.key == "esc":
            if training:
                self.service.stop_training()
                self.app.invalidate()
            else:
                self.app.back()
            return True
        if training:
            if event.key in ("space", "enter"):
                self.service.strike()
                self.app.invalidate()
                return True
            if event.key == "x":
                self.service.dodge()
                self.app.invalidate()
                return True
            return False
        if event.key == "f":
            self.app.push(PetFoodScreen(self.app, self.service))
            return True
        if event.key == "e":
            result = self.service.feed_favourite()
            self.app.toast(result.get("message") or "Fed")
            self.app.invalidate()
            return True
        if event.key == "t":
            self.service.start_training()
            self.app.invalidate()
            return True
        if event.key == "p":
            self.service.petting()
            self.app.invalidate()
            return True
        if event.key == "n":
            self.service.nap()
            self.app.invalidate()
            return True
        if event.key == "m":
            self.app.push(PetMenuScreen(self.app, self.service))
            return True
        return False

    # ------------------------------------------------------------------
    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        snap = self.service.status()
        if snap["training"]:
            self._draw_training(c, snap)
            draw_bottom_bar(c, self, "TRAINING")
            return
        self._draw_pet(c, snap)
        draw_bottom_bar(c, self, f"esc back · Lv {snap['level']}")

    def _glow(self, c: Canvas, snap: dict) -> None:
        level = {"low": 1, "standard": 2, "high": 3}.get(snap.get("glow"), 2)
        colours = ((60, 34, 15), (92, 48, 18), (132, 68, 24))
        for step in range(level, 0, -1):
            pad = step * 2
            c.draw.ellipse((14 - pad, 32 - pad, 142 + pad, 146 + pad),
                           outline=colours[step - 1], width=1)

    def _draw_pet(self, c: Canvas, snap: dict) -> None:
        high = bool(snap.get("high_contrast"))
        c.rect((0, theme.TOP_H, theme.WIDTH, theme.CONTENT_BOTTOM - 1),
               fill=theme.BLACK)
        self._glow(c, snap)
        image = self.service.visual()
        if image is not None:
            c.image.paste(image, (SPRITE_X, SPRITE_Y), image)

        c.text((PANEL_X, 25), "Cinder", 14,
               theme.TEXT, bold=True)
        c.text((PANEL_X, 41), snap["mood"].upper(), 9,
               theme.AMBER, bold=True)
        c.text((PANEL_X + 60, 41), snap["personality"], 8,
               theme.TEXT_FAINT)
        _bar(c, 58, "HUNGER", snap["hunger"], theme.AMBER, high)
        _bar(c, 74, "ENERGY", snap["energy"], theme.ACID, high)
        _bar(c, 90, "BOND", snap["bond"], theme.RED, high)
        _bar(c, 106, "CURIO", snap["curiosity"], theme.BLUE, high)

        xp = snap["xp_to_next"]
        level = snap["level"]
        c.text((PANEL_X, 122), f"LV {level} · {snap['ember_bits']}e", 7,
               theme.TEXT_DIM, bold=True)
        c.rect((BAR_X - 36, 122, BAR_X + BAR_W, 128), fill=theme.PANEL_HI)
        fill = int(BAR_W * max(0, min(1, snap["xp"] / max(1, xp)))) if xp else 0
        if fill:
            c.rect((BAR_X - 36, 122, BAR_X - 36 + fill, 128), fill=theme.ACID)
        c.text((BAR_X + BAR_W + 4, 125), f"{snap['xp']}/{xp}", 7,
               theme.TEXT_FAINT, anchor="lm")
        c.text((PANEL_X, 136),
               c.fit(snap["message"], theme.WIDTH - PANEL_X - 7, 8), 8,
               theme.TEXT_DIM)
        c.text((PANEL_X, 145), f"{snap['training_wins']} wins · "
               f"{snap['hits_required']} hits/round", 7, theme.TEXT_FAINT)

    def _draw_training(self, c: Canvas, snap: dict) -> None:
        c.rect((0, theme.TOP_H, theme.WIDTH, theme.CONTENT_BOTTOM - 1),
               fill=theme.BLACK)
        self._glow(c, snap)
        image = self.service.visual()
        if image is not None:
            c.image.paste(image, (SPRITE_X, SPRITE_Y), image)
        drone = self.service.drone_visual()
        dx, dy = 230, 42
        if drone is not None:
            c.image.paste(drone, (dx, dy), drone)
        if snap["cue"] == "strike":
            c.draw.ellipse((dx - 5, dy - 5, dx + 81, dy + 81),
                           outline=theme.ACID, width=2)
        c.text((PANEL_X, 24), "TRAINING", 12, theme.ACID, bold=True)
        if snap["cue"] == "result":
            cue = {"hit": "HIT", "miss": "MISS",
                   "dodge": "DODGE"}.get(self.service._last_result, "MISS")
        else:
            cue = {"waiting": "WAIT", "strike": "STRIKE!",
                   "done": "ROUND"}.get(snap["cue"], "READY")
        colour = theme.ACID if snap["cue"] == "strike" else theme.TEXT_DIM
        c.text((PANEL_X, 42), cue, 18, colour, bold=True)
        c.text((PANEL_X, 68), f"HITS {snap['hits']}/{snap['hits_required']}",
               9, theme.TEXT_DIM)
        c.text((PANEL_X, 84), f"LV {snap['level']}", 9, theme.TEXT_FAINT)
        c.text((PANEL_X, 100), c.fit(snap["message"], 160, 8), 8,
               theme.TEXT_FAINT)
        c.text((PANEL_X, 118), "SPACE strike   X dodge", 8, theme.AMBER)
        if snap["cue"] == "strike":
            c.text((PANEL_X, 136), "NOW", 15, theme.ACID, bold=True)


class PetMenuScreen(ListScreen):
    title = "Cinder Pet"
    breadcrumb = "Pet / Menu"

    def __init__(self, app, service: PetService):
        super().__init__(app)
        self.service = service
        self._build()

    def _build(self) -> None:
        snap = self.service.status()
        self.set_items([
            MenuItem("Feed", f"{sum(snap['food_inventory'].values())} items",
                     status="available", icon="media"),
            MenuItem("Train", "timed strike drill", status="available", icon="wifi"),
            MenuItem("Pet", "build bond", status="available", icon="shield"),
            MenuItem("Play", "burn energy, gain bond", status="available", icon="media"),
            MenuItem("Nap", "restore energy" if not snap["napping"] else "wake up",
                     status="available", icon="logs"),
            MenuItem("Goals", "no deadlines", status="available", icon="net"),
            MenuItem("Journal", f"{len(snap['journal'])} local entries",
                     status="available", icon="logs"),
            MenuItem("Looks", "cosmetics + drones", status="available", icon="settings"),
            MenuItem("Animation gallery", "all loops + one-shots",
                     status="available", icon="media"),
            MenuItem("Settings", "personality, glow, sound", status="available",
                     icon="settings"),
            MenuItem("Back", "return to Cinder", status="available", icon="power"),
        ], keep=False)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Feed":
            self.app.push(PetFoodScreen(self.app, self.service))
        elif item.label == "Train":
            self.service.start_training()
            self.app.back()
        elif item.label == "Pet":
            self.service.petting()
            self.app.back()
        elif item.label == "Play":
            self.service.play()
            self.app.back()
        elif item.label == "Nap":
            self.service.nap()
            self.app.back()
        elif item.label == "Goals":
            self.app.push(TextScreen(self.app, "Cinder goals",
                                     self.service.goal_lines(),
                                     "Pet / Goals"))
        elif item.label == "Journal":
            self.app.push(TextScreen(self.app, "Cinder journal",
                                     self.service.journal_lines(),
                                     "Pet / Journal"))
        elif item.label == "Looks":
            self.app.push(PetLooksScreen(self.app, self.service))
        elif item.label == "Animation gallery":
            self.app.push(PetGalleryScreen(self.app, self.service))
        elif item.label == "Settings":
            self.app.push(PetSettingsScreen(self.app, self.service))
        elif item.label == "Back":
            self.app.back()


class PetFoodScreen(Screen):
    title = "Feed Cinder"
    breadcrumb = "Pet / Feed"

    def __init__(self, app, service: PetService):
        super().__init__(app)
        self.service = service
        self.rows: list[dict] = []
        self.selected = 0
        self.top = 0
        self.on_enter()

    def on_enter(self) -> None:
        self.rows = self.service.food_items()
        self.selected = min(self.selected, max(0, len(self.rows) - 1))
        self.top = max(0, min(self.top, max(0, len(self.rows) - 5)))

    def hints(self):
        return [("up/down", "Move"), ("enter", "Feed"), ("esc", "Back")]

    def _clamp(self) -> None:
        self.selected = max(0, min(self.selected, max(0, len(self.rows) - 1)))
        if self.selected < self.top:
            self.top = self.selected
        elif self.selected >= self.top + 5:
            self.top = self.selected - 4

    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.app.back()
            return True
        if event.key == "up":
            self.selected -= 1
            self._clamp()
            return True
        if event.key == "down":
            self.selected += 1
            self._clamp()
            return True
        if event.key in ("enter", "space") and self.rows:
            item = self.rows[self.selected]
            result = self.service.feed(item["id"])
            self.app.toast(result.get("message") or "Fed")
            self.app.back()
            return True
        return False

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        c.text((theme.PAD, theme.CONTENT_TOP + 2), "Feed Cinder", 16,
               theme.TEXT, bold=True)
        c.line((theme.PAD, theme.HEADER_RULE_Y, theme.WIDTH - theme.PAD,
                theme.HEADER_RULE_Y), fill=theme.ACCENT_DIM)
        y0 = theme.BODY_TOP + 2
        if not self.rows:
            c.text((theme.WIDTH // 2, y0 + 20),
                   "No food left. Goals and level-ups earn more.",
                   10, theme.TEXT_FAINT, anchor="mm")
            draw_bottom_bar(c, self)
            return
        for slot, item in enumerate(self.rows[self.top:self.top + 5]):
            index = self.top + slot
            y = y0 + slot * 20
            selected = index == self.selected
            if selected:
                c.rect((theme.PAD - 2, y - 2, theme.WIDTH - theme.PAD, y + 18),
                       fill=theme.PANEL_HI)
                c.rect((theme.PAD - 2, y - 2, theme.PAD, y + 18),
                       fill=theme.AMBER)
            icon = self.service.assets.food_icon(item["id"], 24)
            if icon is not None:
                c.image.paste(icon, (theme.PAD + 1, y), icon)
            else:
                c.rect((theme.PAD + 2, y + 2, theme.PAD + 22, y + 22),
                       fill=theme.PANEL, outline=theme.LINE_SOFT)
            c.text((theme.PAD + 30, y + 10), c.fit(item["name"], 150, 10,
                   bold=selected), 10,
                   theme.TEXT if selected else theme.TEXT_DIM,
                   anchor="lm", bold=selected)
            c.text((theme.WIDTH - theme.PAD, y + 10),
                   f"x{item['count']}  +{item['hunger']} hunger", 9,
                   theme.ACID if selected else theme.TEXT_FAINT, anchor="rm")
        if len(self.rows) > 5:
            c.text((theme.WIDTH - theme.PAD, theme.CONTENT_BOTTOM - 4),
                   f"{self.selected + 1}/{len(self.rows)}", 8,
                   theme.TEXT_FAINT, anchor="rb")
        draw_bottom_bar(c, self)


class PetLooksScreen(ListScreen):
    title = "Cinder Looks"
    breadcrumb = "Pet / Looks"

    def __init__(self, app, service: PetService):
        super().__init__(app)
        self.service = service
        self._build()

    def _build(self) -> None:
        snap = self.service.status()
        self.set_items([
            MenuItem("No cosmetic", "plain ember fox",
                     status="available", icon="media",
                     data=("cosmetic", "none")),
            *[
                MenuItem(name.title(), "unlocked look",
                         status="available", icon="settings",
                         data=("cosmetic", name))
                for name in snap["unlocked_cosmetics"]
            ],
            *[
                MenuItem(f"Drone: {name}", "unlocked practice drone",
                         status="available", icon="wifi",
                         data=("drone", name))
                for name in snap["unlocked_drone_skins"]
            ],
        ], keep=False)

    def on_activate(self, item: MenuItem) -> None:
        kind, name = item.data
        if kind == "cosmetic":
            self.service.equip_cosmetic(name)
        else:
            self.service.equip_drone(name)
        self.app.toast(self.service.message)
        self._build()
        self.app.invalidate()


class PetGalleryScreen(ListScreen):
    title = "Cinder Animations"
    breadcrumb = "Pet / Animations"

    MOODS = ("idle", "happy", "curious", "alert", "hungry", "sleepy",
             "lonely", "affectionate")
    ACTIONS = ("feeding", "training", "training_target", "level_up",
               "miss", "exhausted", "victory", "recovery", "dodge",
               "task_complete", "task_failed", "alert_reaction", "discovery",
               "rare_tail", "rare_sneeze", "rare_play")

    def __init__(self, app, service: PetService):
        super().__init__(app)
        self.service = service
        self.set_items([
            *[MenuItem(f"Mood: {name}", "loop", status="available",
                       icon="media", data=("mood", name))
              for name in self.MOODS],
            *[MenuItem(f"Action: {name.replace('_', ' ')}", "one-shot",
                       status="available", icon="wifi",
                       data=("action", name))
              for name in self.ACTIONS],
        ], keep=False)

    def on_activate(self, item: MenuItem) -> None:
        kind, name = item.data
        self.service.play_preview(kind, name)
        self.app.back()
        self.app.back()


class PetSettingsScreen(ListScreen):
    title = "Cinder Pet Setup"
    breadcrumb = "Pet / Settings"

    def __init__(self, app, service: PetService):
        super().__init__(app)
        self.service = service
        self._build()

    def _build(self) -> None:
        snap = self.service.status()
        settings = self.service.pet.settings
        self.set_items([
            MenuItem("Personality", snap["personality"], status="available",
                     icon="settings"),
            MenuItem("Ember glow", snap["glow"], status="available", icon="media"),
            MenuItem("Sound", "on" if snap["sound_enabled"] else "off",
                     status="available", icon="media"),
            MenuItem("Reduced motion", "on" if snap["reduce_motion"] else "off",
                     status="available", icon="settings"),
            MenuItem("High contrast", "on" if snap["high_contrast"] else "off",
                     status="available", icon="settings"),
            MenuItem("Event reactions",
                     "on" if settings.get("event_reactions_enabled", True) else "off",
                     status="available", icon="net"),
            MenuItem("Care reminders",
                     "on" if settings.get("care_reminders_enabled", False) else "off",
                     status="available", icon="shield"),
            MenuItem("Offline progress",
                     "on" if settings.get("offline_progress_enabled", True) else "off",
                     status="available", icon="logs"),
            MenuItem("How to play", "keys + training", status="available",
                     icon="help"),
            MenuItem("Save now", "atomic local save", status="available",
                     icon="code"),
            MenuItem("Back", "", status="available", icon="power"),
        ], keep=False)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Personality":
            order = ("curious", "bold", "mellow")
            current = self.service.pet.personality
            nxt = order[(order.index(current) + 1) % len(order)]
            self.service.set_personality(nxt)
        elif item.label == "Ember glow":
            order = ("low", "standard", "high")
            current = self.service.pet.settings.get("glow", "standard")
            self.service.set_glow(order[(order.index(current) + 1) % len(order)])
        elif item.label in ("Sound", "Reduced motion", "High contrast",
                            "Event reactions", "Care reminders",
                            "Offline progress"):
            key = {
                "Sound": "sound_enabled",
                "Reduced motion": "reduce_motion",
                "High contrast": "high_contrast",
                "Event reactions": "event_reactions_enabled",
                "Care reminders": "care_reminders_enabled",
                "Offline progress": "offline_progress_enabled",
            }[item.label]
            self.service.set_flag(key, not bool(self.service.pet.settings.get(key)))
        elif item.label == "How to play":
            self.app.push(TextScreen(self.app, "Cinder Pet / Help", _help_lines(),
                                     "Pet / Help"))
            return
        elif item.label == "Save now":
            self.service.save()
            self.app.toast("Cinder saved")
            return
        elif item.label == "Back":
            self.app.back()
            return
        self.app.toast(self.service.message)
        self._build()
        self.app.invalidate()


def _help_lines() -> list[str]:
    return [
        "# Cinder Pet",
        "E  quick-feed favourite food",
        "F  full food inventory",
        "T  timed strike training",
        "P  pet",
        "N  nap / wake",
        "M  menu (goals, journal, looks, settings)",
        "ESC back",
        "",
        "# Training",
        "Wait for STRIKE, then press SPACE.",
        "Press X to dodge. A miss spends a little energy,",
        "but never removes XP.",
        "",
        "# Progress",
        "Hunger, energy, bond and curiosity change over time.",
        "Training earns XP and levels; levels unlock foods,",
        "pet cosmetics and four practice-drone skins.",
        "Offline progress is capped at eight hours at 20%.",
        "There is no death or permanent loss.",
        "",
        "# Privacy",
        "Everything is local under /var/lib/cinder/pet.",
        "The journal stores category-only milestones, never",
        "task contents. No network requests are made.",
    ]
