"""Cinder Pet: an ember-fox companion with care, training and progression."""

from __future__ import annotations

from .. import theme
from ..hardware.pet import PetService
from ..hardware.pet_wardrive import PetWardrive
from ..ui.canvas import Canvas
from ..ui.widgets import MenuItem, draw_bottom_bar, draw_top_bar
from .base import ListScreen, Screen, TextScreen
from .run import run_job_output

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
        self.wardrive = PetWardrive(app.paths, app.settings, app)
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
        running = self.wardrive.status(max_age=1.0)["running"]
        return [("w", "Stop" if running else "Wardrive"), ("u", "Upload"),
                ("e", "Feed"), ("m", "Menu")]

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
        if event.key == "w":
            self._toggle_wardrive()
            return True
        if event.key == "u":
            self._upload_wardrive()
            return True
        if event.key == "g":
            self._cycle_gps()
            return True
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

    # -- wardriving ------------------------------------------------------
    def _toggle_wardrive(self) -> None:
        if self.wardrive.status(max_age=0.0)["running"]:
            self._stop_wardrive()
            return
        self.app.require_active(
            "",
            "Start wardriving from Cinder Pet. It performs active Wi-Fi and "
            "BLE scans, records a local WiGLE CSV using the selected GPS "
            "source, and opens the local phone-GPS page. Nothing is uploaded "
            "until you press Upload and confirm.",
            self._start_wardrive, confirm_label="Start")

    def _start_wardrive(self) -> None:
        def work(job):
            ok, message = self.wardrive.start()
            job.progress(1.0, "done")
            return ok, message

        def done(job):
            if job.error:
                self.app.toast("wardrive failed: " + job.error[:44])
                return
            result = job.result or (False, "")
            ok, message = result if isinstance(result, tuple) else (bool(result), "")
            self.app.toast(str(message)[:64] if ok else "wardrive failed: "
                           + str(message)[:44])
            self.app.invalidate()

        self.app.start_job("Pet wardrive start", work, timeout=40, on_done=done)

    def _stop_wardrive(self) -> None:
        def work(job):
            ok, message = self.wardrive.stop()
            job.progress(1.0, "done")
            return ok, message

        def done(job):
            if job.error:
                self.app.toast("stop failed: " + job.error[:48])
                return
            result = job.result or (False, "")
            _ok, message = result if isinstance(result, tuple) else (bool(result), "")
            self.app.toast(str(message)[:64])
            self.app.invalidate()

        self.app.start_job("Pet wardrive stop", work, timeout=20, on_done=done)

    def _upload_wardrive(self) -> None:
        status = self.wardrive.status(max_age=0.0)
        if not status["latest_name"]:
            self.app.toast("no wardrive CSV to upload")
            return
        if status["running"] and status["file"] == status["latest_name"]:
            self.app.toast("stop wardriving before uploading the active CSV")
            return
        missing = [name for name, ready in (("WiGLE", status["wigle"]),
                                            ("WDGWars", status["wdgwars"]))
                   if not ready]
        if len(missing) == 2:
            self.app.toast("set WiGLE + WDGWars keys in the Cinder web UI")
            return
        body = (
            "Upload " + status["latest_name"] + " to WiGLE and WDGWars?\n\n"
            "This sends the recorded Wi-Fi rows (SSID, BSSID/MAC, encryption, "
            "channel/frequency, RSSI, first-seen time and GPS latitude, "
            "longitude, altitude and accuracy) to WiGLE and to WDGWars. BLE "
            "rows, if any, go to WiGLE only; WDGWars receives a Wi-Fi-only "
            "subset. Nothing else leaves the device.")
        if missing:
            body += ("\n\n" + missing[0] + " has no key saved, so only the "
                     "other service will receive this file.")
        self.app.require_active("", body, self._do_upload_wardrive,
                                confirm_label="Upload")

    def _do_upload_wardrive(self) -> None:
        status = self.wardrive.status(max_age=0.0)
        target_name = str(status.get("latest_name") or "wardrive CSV")
        wigle = bool(status.get("wigle"))
        wdg = bool(status.get("wdgwars"))

        def work(job):
            job.log(f"+ upload {target_name}")
            job.log(f"+ WiGLE {'key set' if wigle else 'key missing'} · "
                    f"WDGWars {'key set' if wdg else 'key missing'}")
            job.log("+ connecting to WiGLE / WDGWars...")
            ok, message = self.wardrive.upload(job)
            job.log(("+ " if ok else "! ") + "upload finished")
            job.progress(1.0, "done")
            return ok, message

        def done(job):
            if job.error:
                self.app.toast("upload failed: " + job.error[:44])
                return
            result = job.result or (False, "")
            ok, message = result if isinstance(result, tuple) else (bool(result), "")
            parts = [line.split(" — ", 1)[0]
                     for line in str(message).splitlines() if line.strip()]
            summary = " · ".join(parts) or ("upload OK" if ok else "upload failed")
            self.app.toast(summary[:64])
            self.app.invalidate()

        run_job_output(self.app, f"Upload {target_name}", work,
                       "Pet / Wardrive / Upload", timeout=420, on_done=done)

    def _cycle_gps(self) -> None:
        def work(job):
            ok, message = self.wardrive.cycle_gps()
            job.progress(1.0, "done")
            return ok, message

        def done(job):
            if job.error:
                self.app.toast("GPS change failed: " + job.error[:40])
                return
            result = job.result or (False, "")
            _ok, message = result if isinstance(result, tuple) else (bool(result), "")
            self.app.toast(str(message)[:64])
            self.app.invalidate()

        self.app.start_job("Pet GPS source", work, timeout=30, on_done=done)

    # ------------------------------------------------------------------
    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        snap = self.service.status()
        if snap["training"]:
            self._draw_training(c, snap)
            draw_bottom_bar(c, self, "TRAINING")
            return
        self._draw_pet(c, snap)
        wardrive = self.wardrive.status(max_age=0.45)
        right = f"Lv {snap['level']} · GPS {self.wardrive.gps_short(wardrive['gps_source'])}"
        draw_bottom_bar(c, self, right)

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
        wardrive = self.wardrive.status(max_age=0.45)

        c.text((PANEL_X, 22), "Cinder", 14,
               theme.TEXT, bold=True)
        c.text((PANEL_X, 35), snap["mood"].upper(), 9,
               theme.AMBER, bold=True)
        c.text((PANEL_X + 60, 35), snap["personality"], 8,
               theme.TEXT_FAINT)
        _bar(c, 51, "HUNGER", snap["hunger"], theme.AMBER, high)
        _bar(c, 63, "ENERGY", snap["energy"], theme.ACID, high)
        _bar(c, 75, "BOND", snap["bond"], theme.RED, high)
        _bar(c, 87, "CURIO", snap["curiosity"], theme.BLUE, high)

        xp = snap["xp_to_next"]
        level = snap["level"]
        c.text((PANEL_X, 100), f"LV {level} · {snap['ember_bits']}e", 7,
               theme.TEXT_DIM, bold=True)
        xp_w = BAR_W - 20
        c.rect((BAR_X - 36, 100, BAR_X - 36 + xp_w, 106), fill=theme.PANEL_HI)
        fill = int(xp_w * max(0, min(1, snap["xp"] / max(1, xp)))) if xp else 0
        if fill:
            c.rect((BAR_X - 36, 100, BAR_X - 36 + fill, 106), fill=theme.ACID)
        c.text((theme.WIDTH - 7, 103), f"{snap['xp']}/{xp}", 7,
               theme.TEXT_FAINT, anchor="rm")
        c.text((PANEL_X, 111),
               c.fit(snap["message"], theme.WIDTH - PANEL_X - 7, 8), 8,
               theme.TEXT_DIM)
        status = self.wardrive.summary()
        c.text((PANEL_X, 122), c.fit(status, theme.WIDTH - PANEL_X - 7, 7),
               7, theme.ACID if wardrive["running"] else theme.TEXT_FAINT)
        self._draw_wardrive_buttons(c, wardrive)

    def _draw_wardrive_buttons(self, c: Canvas, wardrive: dict) -> None:
        x = PANEL_X
        y = 134
        running = bool(wardrive["running"])
        self._wardrive_button(
            c, x, y, 55, "W STOP" if running else "W START",
            theme.RED if running else theme.ACCENT)
        upload_ready = bool(wardrive["uploadable"])
        upload_colour = (theme.ACID if wardrive["keys_ok"]
                         else theme.AMBER if upload_ready else theme.TEXT_FAINT)
        self._wardrive_button(
            c, x + 59, y, 55, "U UPLOAD",
            upload_colour if upload_ready else theme.TEXT_FAINT,
            enabled=upload_ready)
        self._wardrive_button(
            c, x + 118, y, 43,
            "G " + self.wardrive.gps_short(wardrive["gps_source"]),
            theme.ACCENT)

    @staticmethod
    def _wardrive_button(c: Canvas, x: int, y: int, w: int, label: str,
                         colour, enabled: bool = True) -> None:
        fill = theme.PANEL_HI if enabled else theme.PANEL
        c.draw.rounded_rectangle((x, y, x + w, y + 16), radius=3,
                                 fill=fill, outline=colour)
        c.text((x + w // 2, y + 8), label, 8,
               colour if enabled else theme.TEXT_FAINT,
               bold=True, anchor="mm")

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
            MenuItem("Wardrive & uploads", "start, stop, GPS, WiGLE",
                     status="available", icon="wifi"),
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
        elif item.label == "Wardrive & uploads":
            wardrive = PetWardrive(self.app.paths, self.app.settings, self.app)
            self.app.push(TextScreen(self.app, "Cinder wardrive",
                                     _wardrive_help_lines(wardrive),
                                     "Pet / Wardrive"))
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


def _wardrive_help_lines(wardrive: PetWardrive) -> list[str]:
    status = wardrive.status(max_age=0.0)
    source = status["gps_source"]
    keys = ("WiGLE + WDGWars keys saved" if status["keys_ok"]
            else "one or both API keys are missing")
    fix = "GPS fix" if status["gps_fix"] else "no GPS fix yet"
    if status["running"]:
        state = (f"Recording {status['rows']} rows · "
                 f"{status['wifi']} Wi-Fi / {status['ble']} BLE · {fix}")
    else:
        state = ("Idle · " + (status["latest_name"]
                              or "no wardrive CSV yet"))
    return [
        "# Wardrive from Cinder Pet",
        "W  start / stop recording",
        "U  upload the latest CSV to WiGLE + WDGWars",
        "G  cycle Auto / Phone / LoRa cap / USB dongle",
        "",
        "# Current",
        state,
        "GPS source: " + source,
        "Credentials: " + keys,
        "",
        "# What is uploaded",
        "The WiGLE CSV contains each observed Wi-Fi",
        "SSID, BSSID/MAC, encryption, channel/frequency,",
        "RSSI, first-seen timestamp and GPS latitude,",
        "longitude, altitude and accuracy. BLE rows also",
        "contain device name, address, RSSI and position.",
        "",
        "WiGLE receives the whole CSV. WDGWars receives a",
        "Wi-Fi-only subset and rejects BLE-only files.",
        "Recording uses active Wi-Fi and BLE scans; only",
        "record where you are allowed to be.",
        "",
        "Keys are entered in the Cinder web UI under",
        "Nightrider keys and are stored root-only.",
    ]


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
        "Hunger and energy fall gently while awake.",
        "A nap refills energy in about five minutes.",
        "Training earns XP and levels; levels unlock foods,",
        "pet cosmetics and four practice-drone skins.",
        "Every completed training round finds a snack:",
        "kibble each round, berries every 2nd round,",
        "fish every 5th. If food runs out, nap then train.",
        "Offline progress is capped at eight hours and",
        "leaves a small care floor. There is no death.",
        "",
        "# Wardriving",
        "W  start / stop the wardrive (also the W button)",
        "U  upload the latest CSV (also the U button)",
        "G  cycle Auto / Phone / Cap / USB dongle GPS",
        "A drive records Wi-Fi + BLE rows with GPS and",
        "writes a local WiGLE CSV. Upload is a separate,",
        "confirmed action to WiGLE and WDGWars.",
        "WiGLE gets all rows; WDGWars gets Wi-Fi only.",
        "",
        "# Privacy",
        "Pet state stays local under /var/lib/cinder/pet.",
        "The journal stores category-only milestones, never",
        "task contents. The only network requests are the",
        "wardrive uploads you explicitly confirm.",
    ]
