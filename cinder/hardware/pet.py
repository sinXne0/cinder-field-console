"""Cinder Pet: care, timed training, progression, goals and local state.

The behavior core is the portable ``pwnagachi_pet.py`` reference supplied with
the companion asset pack.  ``PetService`` adds the Cinder renderer, asset cache,
animation clock, training cues, goals, journal, optional sound and persistence.
"""

from __future__ import annotations

import functools
import json
import math
import os
import random
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from PIL import Image

FOOD = {
    "paw_treat": {"hunger": 18, "energy": 2},
    "ember_fish_strip": {"hunger": 24, "energy": 3},
    "heat_berries": {"hunger": 16, "energy": 2},
    "ember_bowl": {"hunger": 34, "energy": 6},
    "moon_cookie": {"hunger": 22, "energy": 4},
    "honeycomb": {"hunger": 26, "energy": 4},
    "glow_mushroom": {"hunger": 20, "energy": 3},
    "firefruit": {"hunger": 28, "energy": 4},
    "ember_elixir": {"hunger": 12, "energy": 18},
    "water_flask": {"hunger": 4, "energy": 8},
    "snack_sack": {"hunger": 30, "energy": 5},
    "fish_treat": {"hunger": 24, "energy": 3},
    "golden_paw_cookie": {"hunger": 40, "energy": 8, "bond": 5},
    "comet_berries": {"hunger": 26, "energy": 8},
    "charcoal_kibble": {"hunger": 20, "energy": 2},
    "levelup_feast": {"hunger": 50, "energy": 10, "bond": 8},
}
#: Needs are tuned so a healthy pet lasts roughly 3.5 hours awake, and a nap
#: refills energy in about five minutes.  Training is the repeatable food loop:
#: every completed round finds a snack, with better food on streaks.
HUNGER_DECAY = 0.008
BOND_DECAY = 0.008
CURIOSITY_DECAY = 0.01
ENERGY_DECAY = 0.008
NAP_RESTORE = 0.35
OFFLINE_RATE_CAP = 0.08
OFFLINE_FLOORS = {"hunger": 20.0, "energy": 15.0, "bond": 20.0}
BALANCE_REV = 1
CARE_PACKAGE = {"charcoal_kibble": 2, "heat_berries": 1,
                "water_flask": 1}
TRAINING_FOOD_NAMES = {"charcoal_kibble": "kibble",
                       "heat_berries": "berries",
                       "ember_fish_strip": "fish"}
STARTING_FOOD = {"paw_treat": 3, "ember_fish_strip": 1,
                 "heat_berries": 2, "water_flask": 1}
DEFAULT_SETTINGS = {
    "sound_enabled": False, "reduce_motion": False,
    "high_contrast": False, "event_reactions_enabled": True,
    "care_reminders_enabled": False, "offline_progress_enabled": True,
    "offline_time_cap_seconds": 28800, "offline_rate_multiplier": 0.08,
    "care_reminder_cooldown_seconds": 1800,
    "personality": "curious", "glow": "standard", "key_preset": "ftz",
}
LEVEL_REWARDS = {
    2: ("pet_cosmetic", "scarf", 0),
    3: ("food", "ember_bowl", 1),
    4: ("drone_skin", "verdant", 0),
    5: ("pet_cosmetic", "goggles", 0),
    6: ("food", "moon_cookie", 2),
    8: ("pet_cosmetic", "crown", 0),
    10: ("drone_skin", "frost", 0),
    12: ("food", "ember_elixir", 1),
    15: ("pet_cosmetic", "headset", 0),
    18: ("drone_skin", "nova", 0),
    20: ("badge", "ember_master", 0),
    25: ("food", "levelup_feast", 1),
}
EVENTS = {
    "task_complete": ("task_complete", "Cinder task complete."),
    "new_alert": ("alert_reaction", "A new Cinder alert arrived."),
    "task_failed": ("task_failed", "That task did not complete. Try again when ready."),
    "discovery": ("discovery", "New activity discovered."),
}


class Pet:
    MAX_LEVEL = 50

    def __init__(self):
        self.hunger = 72.0
        self.energy = 76.0
        self.bond = 64.0
        self.curiosity = 35.0
        self.level = 1
        self.xp = 0
        self.ember_bits = 0
        self.training_wins = 0
        self.drone_hits = 0
        self.food_inventory = dict(STARTING_FOOD)
        self.unlocked_cosmetics = []
        self.equipped_cosmetic = "none"
        self.unlocked_drone_skins = ["ember"]
        self.drone_skin = "ember"
        self.unlocked_badges = []
        self.settings = dict(DEFAULT_SETTINGS)
        self.mood = "idle"
        self.last_animation = None
        self.last_unlocks = []
        self._last_levels_gained = 0
        self._mood_lock = 0.0
        self._napping = False
        self._alert = False
        self._alert_remaining = 0.0
        self._last_saved_at = time.time()
        self.display_name = "Cinder"
        self.personality = "curious"
        self.training_attempts = 0
        self.training_successes = 0
        self.goal_progress = {"hits": 0, "feeds": 0, "wins": 0}
        self.completed_goals = []
        self.journal = []
        self.rare_moments = 0

    @staticmethod
    def xp_to_next(level):
        return 50 + 25 * max(1, int(level))

    @property
    def hits_required(self):
        return min(6, 3 + max(0, self.level - 1) // 8)

    @staticmethod
    def _clamp(value):
        return max(0.0, min(100.0, float(value)))

    def tick(self, elapsed_seconds):
        """Advance needs; a caller can pass a capped offline interval too."""
        dt = max(0.0, min(float(elapsed_seconds), 28800.0))
        mellow = 0.75 if self.personality == "mellow" else 1.0
        curious = 0.65 if self.personality == "curious" else 1.0
        self.hunger = self._clamp(self.hunger - HUNGER_DECAY * mellow * dt)
        self.bond = self._clamp(self.bond - BOND_DECAY * mellow * dt)
        self.curiosity = self._clamp(self.curiosity - CURIOSITY_DECAY * curious * dt)
        self._mood_lock = max(0.0, self._mood_lock - dt)
        self._alert_remaining = max(0.0, self._alert_remaining - dt)
        if self._alert_remaining == 0:
            self._alert = False
        if self._napping:
            self.energy = self._clamp(self.energy + NAP_RESTORE * dt)
        else:
            self.energy = self._clamp(self.energy - ENERGY_DECAY * dt)
        self.mood = self._choose_mood()
        return self.mood

    def set_personality(self, personality):
        """Select Curious, Bold, or Mellow behavior for future ticks and drills."""
        if personality not in ("curious", "bold", "mellow"):
            raise ValueError("personality must be curious, bold, or mellow")
        self.personality = personality
        self.settings["personality"] = personality

    def record_milestone(self, category):
        """Keep a short local category-only journal; never pass task content here."""
        allowed = {"task_complete", "new_alert", "task_failed", "discovery",
                   "level_up", "rare_moment", "goal_complete"}
        if category not in allowed:
            raise ValueError("unknown milestone category")
        self.journal.append({"category": category, "at": time.time()})
        self.journal = self.journal[-10:]

    def _choose_mood(self):
        if self.energy < 18 or self._napping:
            return "sleepy"
        if self.hunger < 22:
            return "hungry"
        if self.bond < 20:
            return "lonely"
        if self._alert:
            return "alert"
        if self._mood_lock > 0:
            return self.mood
        if self.curiosity > 68:
            return "curious"
        if self.hunger > 62 and self.energy > 42 and self.bond > 55:
            return "happy"
        return "idle"

    def interact(self, action, item_id="paw_treat"):
        """Apply feed/play/pet/train/nap actions and return UI event data."""
        action = action.lower().strip()
        self.last_animation = None
        self.last_unlocks = []
        result = {"action": action, "animation": None, "xp_gained": 0,
                  "opponent_animation": None, "leveled_up": False,
                  "levels_gained": 0, "unlocks": [],
                  "message": ""}

        if action == "feed":
            if item_id not in FOOD:
                raise ValueError("unknown food item: " + item_id)
            if self.food_inventory.get(item_id, 0) <= 0:
                result["message"] = "No " + item_id.replace("_", " ") + " left."
                result["mood"] = self.mood
                return result
            item = FOOD[item_id]
            self.food_inventory[item_id] -= 1
            self.hunger = self._clamp(self.hunger + item.get("hunger", 0))
            self.energy = self._clamp(self.energy + item.get("energy", 0))
            self.bond = self._clamp(self.bond + item.get("bond", 0))
            self._napping = False
            self._mood_lock = 8
            self.mood = "happy"
            self.goal_progress["feeds"] = self.goal_progress.get("feeds", 0) + 1
            message = "Cinder enjoyed the treat."
            if item.get("energy"):
                message += f" +{item['energy']} energy."
            result.update(animation="feeding", message=message)

        elif action == "train":
            if self.energy < 10:
                self.mood = "sleepy"
                result.update(animation="exhausted", message="Too tired. Let Cinder rest.", mood=self.mood)
                self.last_animation = result["animation"]
                return result
            if self.hunger < 8:
                result.update(animation="hungry", message="Too hungry to train. Feed Cinder first.", mood="hungry")
                self.last_animation = result["animation"]
                return result
            # Begin the timed drill. Call resolve_training(hit=True/False) when
            # the user's strike lands inside/outside the telegraph window.
            result.update(animation="drone_spar", message="Watch for the spark, then strike.", training_started=True)
            self.last_animation = result["animation"]
            return result

        elif action in ("train_hit", "train_miss"):
            hit = action == "train_hit"
            self.training_attempts += 1
            if not hit:
                self.energy = self._clamp(self.energy - 1)
                self.hunger = self._clamp(self.hunger - 1)
                result.update(animation="miss", opponent_animation="drone_spar", message="Missed the cue. No XP lost.")
                self.last_animation = result["animation"]
                return result
            self.training_successes += 1
            self.energy = self._clamp(self.energy - 3)
            self.hunger = self._clamp(self.hunger - 2)
            self.bond = self._clamp(self.bond + 2)
            self.curiosity = self._clamp(self.curiosity + 7)
            self.drone_hits += 1
            self.goal_progress["hits"] = self.goal_progress.get("hits", 0) + 1
            xp = 18 + (2 if self.personality == "bold" else 0)
            animation = "training_target"
            result["opponent_animation"] = "drone_hit"
            message = "+18 XP. Practice hit landed."
            if self.drone_hits >= self.hits_required:
                self.drone_hits = 0
                self.training_wins += 1
                self.goal_progress["wins"] = self.goal_progress.get("wins", 0) + 1
                xp += 12
                self.energy = self._clamp(self.energy + 3)
                animation = "victory"
                result["opponent_animation"] = "drone_reboot"
                drops = self._award_training_food()
                message = "+30 XP · round complete"
                if drops:
                    message = "+30 XP · " + " + ".join(drops)
                if self.training_wins == 1 and "first_round" not in self.unlocked_badges:
                    self.unlocked_badges.append("first_round")
                    self.last_unlocks.append({"type": "badge", "id": "first_round"})
            result["xp_gained"] = self._award_xp(xp)
            result["leveled_up"] = self._last_levels_gained > 0
            result["levels_gained"] = self._last_levels_gained
            result["unlocks"] = list(self.last_unlocks)
            if result["leveled_up"]:
                animation = "level_up"
                message = "Level up! New reward unlocked."
            self.mood = "happy"
            self._mood_lock = 5
            result.update(animation=animation, message=message)

        elif action == "play":
            self.energy = self._clamp(self.energy - 10)
            self.bond = self._clamp(self.bond + 9)
            self.curiosity = self._clamp(self.curiosity + 18)
            self._napping = False
            self._mood_lock = 7
            self.mood = "happy"
            result.update(animation="happy", message="Play session logged.")

        elif action == "pet":
            self.bond = self._clamp(self.bond + 15)
            self.energy = self._clamp(self.energy + 3)
            self._napping = False
            self._mood_lock = 6
            self.mood = "affectionate"
            result.update(animation="affectionate", message="Cinder leans into your hand.")

        elif action in ("nap", "sleep"):
            self._napping = True
            self._alert = False
            self.mood = "sleepy"
            result.update(animation="sleepy", message="Napping; energy restores over time.")

        elif action == "wake":
            self._napping = False
            self.mood = "curious"
            self._mood_lock = 3
            result.update(animation="curious", message="Awake again. Ears up.")

        elif action == "equip_cosmetic":
            if item_id not in self.unlocked_cosmetics:
                raise ValueError("cosmetic is not unlocked: " + item_id)
            self.equipped_cosmetic = item_id
            result.update(animation=item_id, message="Cosmetic equipped.")

        elif action == "equip_drone_skin":
            if item_id not in self.unlocked_drone_skins:
                raise ValueError("drone skin is not unlocked: " + item_id)
            self.drone_skin = item_id
            result["message"] = "Practice target skin equipped."

        elif action == "alert":
            self._alert = True
            self.mood = "alert"
            self._mood_lock = 4
            result.update(animation="alert", message="New activity caught Cinder's attention.")

        elif action == "dismiss":
            self._alert = False
            self._alert_remaining = 0.0
            result["message"] = "Alert dismissed."

        else:
            raise ValueError("unknown pet action: " + action)

        self.last_animation = result["animation"]
        result["mood"] = self.mood
        result["unlocks"] = list(self.last_unlocks)
        return result

    def handle_event(self, event_name):
        """Route a local Cinder UI event to an optional pet reaction."""
        if not self.settings.get("event_reactions_enabled", True):
            return {"ignored": True, "message": "Cinder event reactions are disabled."}
        if event_name not in EVENTS:
            return {"ignored": True, "message": "No pet reaction is mapped to this event."}
        animation, message = EVENTS[event_name]
        self.last_animation = animation
        self.mood = "alert" if event_name == "new_alert" else "happy"
        self._alert = event_name == "new_alert"
        self._alert_remaining = 8.0 if self._alert else 0.0
        self.record_milestone(event_name)
        return {"ignored": False, "event": event_name,
                "animation": animation, "mood": self.mood, "message": message}

    def _award_xp(self, amount):
        self.xp += int(amount)
        gained = int(amount)
        self._last_levels_gained = 0
        while self.level < self.MAX_LEVEL and self.xp >= self.xp_to_next(self.level):
            self.xp -= self.xp_to_next(self.level)
            self.level += 1
            self._last_levels_gained += 1
            self.energy = self._clamp(self.energy + 2)
            self.bond = self._clamp(self.bond + 1)
            self.ember_bits += 5
            reward = LEVEL_REWARDS.get(self.level)
            if not reward:
                continue
            kind, item_id, count = reward
            if kind == "food":
                self.add_food(item_id, count)
            elif kind == "pet_cosmetic" and item_id not in self.unlocked_cosmetics:
                self.unlocked_cosmetics.append(item_id)
            elif kind == "drone_skin" and item_id not in self.unlocked_drone_skins:
                self.unlocked_drone_skins.append(item_id)
            elif kind == "badge" and item_id not in self.unlocked_badges:
                self.unlocked_badges.append(item_id)
            self.last_unlocks.append({"type": kind, "id": item_id, "count": count})
        return gained

    def _award_training_food(self) -> list[str]:
        """Give every won round a snack, with better drops on longer streaks."""
        drops = [("charcoal_kibble", 1)]
        if self.training_wins % 2 == 0:
            drops.append(("heat_berries", 1))
        if self.training_wins % 5 == 0:
            drops.append(("ember_fish_strip", 1))
        labels = []
        for item_id, count in drops:
            self.add_food(item_id, count)
            name = TRAINING_FOOD_NAMES.get(item_id,
                                           item_id.replace("_", " "))
            labels.append(name if count == 1 else f"{count}× {name}")
        return labels

    def add_food(self, item_id, count=1):
        if item_id not in FOOD:
            raise ValueError("unknown food item: " + item_id)
        self.food_inventory[item_id] = max(0, self.food_inventory.get(item_id, 0) + int(count))

    def save_state(self, now=None):
        now = float(time.time() if now is None else now)
        self._last_saved_at = now
        return {
            "schema_version": 2, "saved_at": now,
            "hunger": self.hunger, "energy": self.energy,
            "bond": self.bond, "curiosity": self.curiosity,
            "level": self.level, "xp": self.xp, "ember_bits": self.ember_bits,
            "training_wins": self.training_wins, "drone_hits": self.drone_hits,
            "food_inventory": dict(self.food_inventory),
            "unlocked_cosmetics": list(self.unlocked_cosmetics),
            "equipped_cosmetic": self.equipped_cosmetic,
            "unlocked_drone_skins": list(self.unlocked_drone_skins),
            "drone_skin": self.drone_skin,
            "unlocked_badges": list(self.unlocked_badges),
            "settings": dict(self.settings), "napping": self._napping,
            "display_name": "Cinder", "personality": self.personality,
            "training_attempts": self.training_attempts,
            "training_successes": self.training_successes,
            "goal_progress": dict(self.goal_progress),
            "completed_goals": list(self.completed_goals),
            "journal": list(self.journal[-10:]),
            "rare_moments": self.rare_moments,
        }

    def restore_state(self, state, now=None):
        """Restore saved data and apply a capped, gentle offline decay."""
        now = float(time.time() if now is None else now)
        if not isinstance(state, dict):
            state = {}

        def _float(value, default: float = 0.0) -> float:
            try:
                number = float(value)
                return number if math.isfinite(number) else default
            except (TypeError, ValueError):
                return default

        def _int(value, default: int = 0) -> int:
            try:
                return int(float(value))
            except (TypeError, ValueError, OverflowError):
                return default

        def _list(value) -> list:
            return list(value) if isinstance(value, list) else []

        def _str_list(value) -> list[str]:
            return [str(item) for item in _list(value)
                    if isinstance(item, str) and item.strip()][:128]

        for key in ("hunger", "energy", "bond", "curiosity"):
            setattr(self, key, self._clamp(_float(state.get(key), getattr(self, key))))
        for key in ("level", "xp", "ember_bits", "training_wins", "drone_hits"):
            setattr(self, key, max(0, _int(state.get(key), getattr(self, key))))
        self.level = min(self.MAX_LEVEL, max(1, self.level))
        raw_food = state.get("food_inventory")
        if isinstance(raw_food, dict):
            self.food_inventory = {str(k): max(0, _int(v))
                                   for k, v in raw_food.items() if k in FOOD}
        self.unlocked_cosmetics = _str_list(state.get("unlocked_cosmetics"))
        self.equipped_cosmetic = str(state.get("equipped_cosmetic", "none") or "none")
        self.unlocked_drone_skins = _str_list(
            state.get("unlocked_drone_skins")) or ["ember"]
        self.drone_skin = str(state.get("drone_skin", "ember") or "ember")
        self.unlocked_badges = _str_list(state.get("unlocked_badges"))
        raw_settings = state.get("settings")
        if isinstance(raw_settings, dict):
            self.settings.update(raw_settings)
        if _float(self.settings.get("offline_rate_multiplier", OFFLINE_RATE_CAP),
                  OFFLINE_RATE_CAP) > OFFLINE_RATE_CAP:
            self.settings["offline_rate_multiplier"] = OFFLINE_RATE_CAP
        if _int(self.settings.get("balance_rev", 0)) < BALANCE_REV:
            if sum(self.food_inventory.values()) == 0:
                for item_id, count in CARE_PACKAGE.items():
                    self.add_food(item_id, count)
            self.settings["balance_rev"] = BALANCE_REV
        self.personality = str(state.get(
            "personality", self.settings.get("personality", "curious")))
        if self.personality not in ("curious", "bold", "mellow"):
            self.personality = "curious"
        self.settings["personality"] = self.personality
        self.training_attempts = max(0, _int(state.get("training_attempts")))
        self.training_successes = max(0, _int(state.get("training_successes")))
        goal_progress = state.get("goal_progress")
        if isinstance(goal_progress, dict):
            clean_progress = {}
            for key, value in goal_progress.items():
                if isinstance(key, str):
                    clean_progress[key] = max(0, _int(value, 0))
            self.goal_progress.update(clean_progress)
        self.completed_goals = _str_list(state.get("completed_goals"))
        journal = []
        for entry in _list(state.get("journal")):
            if not isinstance(entry, dict):
                continue
            category = entry.get("category")
            if not isinstance(category, str):
                continue
            stamp = _float(entry.get("at"), 0.0)
            journal.append({"at": stamp, "category": category[:64]})
        self.journal = journal[-10:]
        self.rare_moments = max(0, _int(state.get("rare_moments")))
        self._napping = bool(state.get("napping", False))
        self._alert = False
        self._alert_remaining = 0.0
        self._last_saved_at = _float(state.get("saved_at"), now)
        offline = max(0.0, now - self._last_saved_at)
        if self.settings.get("offline_progress_enabled", True):
            cap = max(0.0, _float(self.settings.get("offline_time_cap_seconds", 28800), 28800))
            rate = max(0.0, min(1.0, _float(self.settings.get(
                "offline_rate_multiplier", OFFLINE_RATE_CAP), OFFLINE_RATE_CAP)))
            applied = min(offline, cap) * rate
            before = {key: getattr(self, key) for key in OFFLINE_FLOORS}
            self.tick(applied)
            # Never return to a zeroed pet after a long absence.  The floor
            # cannot raise a pet that was already below it before the break.
            for key, floor in OFFLINE_FLOORS.items():
                setattr(self, key, max(getattr(self, key),
                                       min(floor, before[key])))
        self._last_saved_at = now
        return {"offline_seconds": int(offline),
                "cap_seconds": int(_float(
                    self.settings.get("offline_time_cap_seconds", 28800), 28800))}

    def save_to_file(self, path, now=None):
        """Atomically save state as JSON so interrupted writes don't corrupt it."""
        payload = self.save_state(now)
        folder = os.path.dirname(os.path.abspath(path))
        os.makedirs(folder, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(prefix="pwnagachi_", suffix=".tmp", dir=folder)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, path)
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    def load_from_file(self, path, now=None):
        if not os.path.exists(path):
            return {"offline_seconds": 0, "cap_seconds": self.settings["offline_time_cap_seconds"]}
        with open(path, "r", encoding="utf-8") as stream:
            state = json.load(stream)
        return self.restore_state(state, now)

    def status(self):
        return {
            "display_name": "Cinder", "personality": self.personality,
            "mood": self.mood, "hunger": round(self.hunger),
            "energy": round(self.energy), "bond": round(self.bond),
            "curiosity": round(self.curiosity), "level": self.level,
            "xp": self.xp, "xp_to_next": self.xp_to_next(self.level),
            "ember_bits": self.ember_bits, "training_wins": self.training_wins,
            "drone_hits": self.drone_hits, "hits_required": self.hits_required,
            "training_accuracy": (self.training_successes / self.training_attempts
                                   if self.training_attempts else None),
            "goal_progress": dict(self.goal_progress),
            "completed_goals": list(self.completed_goals),
            "journal_entries": len(self.journal),
            "food_inventory": dict(self.food_inventory),
            "unlocked_cosmetics": list(self.unlocked_cosmetics),
            "equipped_cosmetic": self.equipped_cosmetic,
            "unlocked_drone_skins": list(self.unlocked_drone_skins),
            "drone_skin": self.drone_skin,
            "unlocked_badges": list(self.unlocked_badges), "napping": self._napping,
        }




# ---------------------------------------------------------------------------
# Cinder rendering, timing and persistence


def _serialized(fn):
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return fn(self, *args, **kwargs)
    return wrapper


class PetAssets:
    """Lazy cache for the 320x170 copies of the companion art."""

    def __init__(self, paths):
        self.root = Path(paths.app) / "assets" / "pet"
        self.data_dir = self.root / "data"
        self._images: dict[tuple, Image.Image] = {}
        self._json: dict[str, dict] = {}
        self.manifest = self.json("manifest.json") or {}
        self.food_catalog = self.json("food_catalog.json") or {"items": []}
        self.features = self.json("companion_features.json") or {}
        self.progression = self.json("progression.json") or {}
        self.unlocks = self.json("unlocks.json") or {"rewards": []}
        self._meta: dict[str, dict] = {}
        for key in ("animations", "action_animations", "training_outcomes",
                    "rare_idle_moments"):
            for name, value in (self.manifest.get(key) or {}).items():
                if isinstance(value, dict):
                    self._meta[name] = value
        self._meta.setdefault("drone_idle", {"frames": 4, "frame_ms": 340, "loop": True})
        self._meta.setdefault("drone_spar", {"frames": 4, "frame_ms": 260, "loop": True})
        self._meta.setdefault("drone_hit", {"frames": 4, "frame_ms": 180, "loop": False})
        self._meta.setdefault("drone_reboot", {"frames": 4, "frame_ms": 240, "loop": False})
        self.food_items = {
            str(item.get("id")): item
            for item in self.food_catalog.get("items", [])
            if item.get("id")
        }
        self.goals = list(self.features.get("goals") or [])
        self.cosmetic_names = ["scarf", "goggles", "crown", "headset"]
        self.drone_skins = ["ember", "verdant", "frost", "nova"]

    def json(self, name: str) -> dict:
        if name in self._json:
            return self._json[name]
        try:
            value = json.loads((self.data_dir / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            value = {}
        self._json[name] = value if isinstance(value, dict) else {}
        return self._json[name]

    def _load(self, path: Path, size: int | None = None) -> Image.Image | None:
        if not path.is_file():
            return None
        key = (str(path), size)
        cached = self._images.get(key)
        if cached is not None:
            return cached
        try:
            image = Image.open(path).convert("RGBA")
            if size and image.size != (size, size):
                image = image.resize((size, size), Image.Resampling.LANCZOS)
            image.load()
        except (OSError, ValueError):
            return None
        self._images[key] = image
        return image

    def mood(self, name: str, index: int = 0, size: int | None = None):
        index = max(0, min(3, int(index)))
        return self._load(self.root / "moods" / f"{name}_{index:02d}.png", size)

    def action(self, name: str, index: int = 0, size: int | None = None):
        index = max(0, min(3, int(index)))
        return self._load(self.root / "actions" / name / f"{name}_{index:02d}.png", size)

    def cosmetic(self, name: str, index: int = 0, size: int | None = None):
        index = max(0, min(3, int(index)))
        return self._load(self.root / "cosmetics" / f"{name}_{index:02d}.png", size)

    def drone(self, skin: str, action: str, index: int = 0,
              size: int | None = None):
        index = max(0, min(3, int(index)))
        return self._load(self.root / "training" / skin /
                          f"{action}_{index:02d}.png", size)

    def icon(self, name: str, size: int = 20):
        return self._load(self.root / "icons" / f"{name}.png", size)

    def food_icon(self, item_id: str, size: int = 20):
        return self._load(self.root / "food" / f"{item_id}.png", size)

    def meta(self, name: str) -> dict:
        return self._meta.get(name, {})

    def frame_ms(self, name: str, default: int = 240) -> int:
        try:
            return max(40, int(self.meta(name).get("frame_ms", default)))
        except (TypeError, ValueError):
            return default

    def loops(self, name: str) -> bool:
        return bool(self.meta(name).get("loop", name in (
            "idle", "happy", "curious", "alert", "hungry", "sleepy",
            "lonely", "affectionate", "training", "drone_idle", "drone_spar")))

    def has_action(self, name: str) -> bool:
        return (self.root / "actions" / name).is_dir()


class PetService:
    """The running companion: reference Pet + animation clock + Cinder glue."""

    def __init__(self, paths, app=None):
        self.paths = paths
        self.app = app
        self._lock = threading.RLock()
        self.assets = PetAssets(paths)
        self.save_path = Path(paths.data) / "pet" / "pet.json"
        self.pet = Pet()
        self.message = "Cinder is ready."
        self._anim_name = ""
        self._anim_started = 0.0
        self._anim_until = 0.0
        self._anim_loop = False
        self._drone_name = "idle"
        self._drone_started = 0.0
        self._drone_until = 0.0
        self._drone_loop = True
        self._last_tick = time.monotonic()
        self._last_save = time.time()
        self._last_saved_wall = time.time()
        self._rare_next = time.monotonic() + random.uniform(28, 50)
        self._reminder_next = 0.0
        self._training_active = False
        self._cue_state = ""
        self._cue_at = 0.0
        self._cue_until = 0.0
        self._cue_window = 1.15
        self._next_cue = 0.0
        self._last_result = ""
        self._training_misses = 0
        self._watch_stop = threading.Event()
        self._watch_thread: threading.Thread | None = None
        self._watch_handshakes: set[str] = set()
        self._watch_handshakes_ready = False
        self._watch_aps: set[str] = set()
        self._watch_aps_ready = False
        self._watch_alert_at = 0.0
        self._load()
        self._log = getattr(app, "log", None) if app is not None else None
        if self._log is not None:
            if hasattr(self._log, "add_listener"):
                self._log.add_listener(self.log_event)
            else:
                self._log.listener = self.log_event
            self._watch_thread = threading.Thread(
                target=self._watch_loop, name="cinder-pet-watch",
                daemon=True)
            self._watch_thread.start()

    # -- persistence -----------------------------------------------------
    def _load(self) -> None:
        try:
            result = self.pet.load_from_file(str(self.save_path))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            result = {"offline_seconds": 0}
        self._last_tick = time.monotonic()
        self._last_saved_wall = time.time()
        offline = int(result.get("offline_seconds", 0) or 0)
        if offline >= 60:
            minutes = max(1, offline // 60)
            self.message = f"Welcome back after {minutes} min. Cinder missed you."
            self._set_animation("recovery", now=self._last_tick)
        else:
            self.message = "Cinder is awake. Feed, train or just say hi."
        self._last_save = time.time()

    @_serialized
    def save(self) -> None:
        try:
            self.pet.save_to_file(str(self.save_path))
            self._last_save = time.time()
            self._last_saved_wall = time.time()
        except OSError:
            pass

    def close(self) -> None:
        self._watch_stop.set()
        log, self._log = getattr(self, "_log", None), None
        if log is not None:
            if hasattr(log, "remove_listener"):
                log.remove_listener(self.log_event)
            elif getattr(log, "listener", None) == self.log_event:
                log.listener = None
        thread = self._watch_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        self._watch_thread = None
        self.save()

    @_serialized
    def resume(self) -> None:
        self.save()
        self._load()

    # -- the pet loop ----------------------------------------------------
    @_serialized
    def tick(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        delta = max(0.0, now - self._last_tick)
        self._last_tick = now
        if delta > 0:
            self.pet.tick(delta)
        self._tick_training(now)
        self._tick_rare(now)
        self._tick_reminder(now)
        if time.time() - self._last_save >= 20.0:
            self.save()

    def _set_animation(self, name: str, now: float | None = None,
                       loop: bool | None = None) -> None:
        if not name:
            return
        now = time.monotonic() if now is None else now
        self._anim_name = name
        self._anim_started = now
        self._anim_loop = self.assets.loops(name) if loop is None else loop
        frames = max(1, int(self.assets.meta(name).get("frames", 4)))
        duration = frames * self.assets.frame_ms(name) / 1000.0
        self._anim_until = now + duration
        self.pet.last_animation = name

    def _set_drone(self, name: str, now: float | None = None,
                   loop: bool | None = None) -> None:
        now = time.monotonic() if now is None else now
        self._drone_name = name or "idle"
        self._drone_started = now
        self._drone_loop = self.assets.loops(self._drone_name) if loop is None else loop
        frames = max(1, int(self.assets.meta(self._drone_name).get("frames", 4)))
        self._drone_until = now + frames * self.assets.frame_ms(
            self._drone_name, 220) / 1000.0

    @staticmethod
    def _frame_index(now: float, started: float, frame_ms: int,
                     frames: int = 4, loop: bool = True) -> int:
        if frame_ms <= 0:
            return 0
        index = int(max(0.0, now - started) * 1000 / frame_ms)
        if loop:
            return index % max(1, frames)
        return min(frames - 1, index)

    @_serialized
    def visual(self, now: float | None = None,
               size: int = 144) -> Image.Image | None:
        now = time.monotonic() if now is None else now
        still = bool(self.pet.settings.get("reduce_motion", False))
        if self._anim_name and (self._anim_loop or now < self._anim_until):
            name = self._anim_name
            index = 0 if still else self._frame_index(
                now, self._anim_started, self.assets.frame_ms(name),
                4, self._anim_loop)
            image = self.assets.action(name, index, size)
            if image is None and name in (
                    self.assets.manifest.get("moods") or []):
                image = self.assets.mood(name, index, size)
            if image is not None:
                return image
        mood = self.pet.mood or "idle"
        if mood not in self.assets.manifest.get("moods", []):
            mood = "idle"
        frame_ms = self.assets.frame_ms(mood)
        cycle = max(1, frame_ms * 4)
        index = 0 if still else int((now * 1000) % cycle // frame_ms)
        if self.pet.equipped_cosmetic != "none":
            image = self.assets.cosmetic(self.pet.equipped_cosmetic, index, size)
            if image is not None:
                return image
        return self.assets.mood(mood, index, size)

    @_serialized
    def drone_visual(self, now: float | None = None) -> Image.Image | None:
        now = time.monotonic() if now is None else now
        name = self._drone_name
        if not self._drone_loop and now >= self._drone_until:
            name = "idle"
        index = 0 if self.pet.settings.get("reduce_motion", False) else (
            self._frame_index(now, self._drone_started,
                              self.assets.frame_ms(name, 240), 4,
                              self.assets.loops(name)))
        return self.assets.drone(self.pet.drone_skin, name, index, 76)

    # -- actions ---------------------------------------------------------
    @_serialized
    def action(self, action: str, item_id: str = "paw_treat"):
        if self._training_active and action != "dismiss":
            self.stop_training()
        try:
            result = self.pet.interact(action, item_id)
        except ValueError as exc:
            self.message = str(exc)
            return {"message": self.message, "ignored": True}
        self.message = result.get("message") or ""
        if action == "feed" and not result.get("animation"):
            result["ignored"] = True
        name = result.get("animation")
        if name:
            self._set_animation(name)
        if name in ("feeding", "level_up", "happy", "affectionate"):
            self._sound("feed" if name == "feeding" else
                        ("level_up" if name == "level_up" else "train"))
        if name in ("exhausted", "sleepy"):
            self._sound("nap")
        if result.get("leveled_up"):
            self.pet.record_milestone("level_up")
        self._check_goals()
        self.save()
        return result

    def feed(self, item_id: str):
        return self.action("feed", item_id)

    def petting(self):
        return self.action("pet")

    def play(self):
        return self.action("play")

    def nap(self):
        if self.pet._napping:
            return self.action("wake")
        return self.action("nap")

    def set_personality(self, personality: str) -> None:
        try:
            self.pet.set_personality(personality)
        except ValueError:
            return
        self.message = f"Personality set to {personality}."
        self.save()

    def set_glow(self, glow: str) -> None:
        if glow not in ("low", "standard", "high"):
            return
        self.pet.settings["glow"] = glow
        self.message = f"Ember glow: {glow}."
        self.save()

    def set_flag(self, key: str, value) -> None:
        allowed = {
            "sound_enabled", "reduce_motion", "high_contrast",
            "event_reactions_enabled", "care_reminders_enabled",
            "offline_progress_enabled",
        }
        if key not in allowed:
            return
        self.pet.settings[key] = bool(value)
        self.message = f"{key.replace('_', ' ')}: {'on' if value else 'off'}."
        self.save()

    def equip_cosmetic(self, name: str) -> None:
        if name == "none":
            self.pet.equipped_cosmetic = "none"
            self.message = "Cosmetic removed."
            self.save()
            return
        if name not in self.pet.unlocked_cosmetics:
            self.message = "That look is still locked."
            return
        self.pet.equipped_cosmetic = name
        self.message = f"{name.title()} equipped."
        self.save()

    def play_preview(self, kind: str, name: str) -> None:
        if kind == "mood":
            self._set_animation(name, loop=True)
        else:
            self._set_animation(name)
        self.message = f"Preview: {name.replace('_', ' ')}"
        self.save()

    def favourite_food(self) -> str:
        for item_id in ("paw_treat", "ember_fish_strip", "heat_berries",
                        "water_flask"):
            if self.pet.food_inventory.get(item_id, 0) > 0:
                return item_id
        for item_id, count in self.pet.food_inventory.items():
            if count > 0:
                return item_id
        return ""

    def feed_favourite(self):
        item_id = self.favourite_food()
        if not item_id:
            self.message = "No food left. Nap, then train to earn a snack."
            return {"ignored": True, "message": self.message}
        return self.feed(item_id)

    def equip_drone(self, name: str) -> None:
        if name not in self.pet.unlocked_drone_skins:
            self.message = "That drone is still locked."
            return
        self.pet.drone_skin = name
        self.message = f"{name.title()} practice drone equipped."
        self.save()

    # -- training --------------------------------------------------------
    @_serialized
    def start_training(self) -> None:
        if self._training_active:
            return
        if self.pet._napping:
            self.pet.interact("wake")
        result = self.pet.interact("train")
        self.message = result.get("message", "Training.")
        if not result.get("training_started"):
            if result.get("animation"):
                self._set_animation(result["animation"])
            return
        self._training_active = True
        self._cue_state = "waiting"
        self._cue_at = time.monotonic() + random.uniform(1.0, 2.2)
        self._cue_window = 1.15 + (0.20 if self.pet.personality == "bold" else 0)
        self._last_result = ""
        self._training_misses = 0
        self._set_animation("training", loop=True)
        self._set_drone("idle", loop=True)

    @_serialized
    def stop_training(self) -> None:
        if not self._training_active:
            return
        self._training_active = False
        self._cue_state = ""
        self._training_misses = 0
        self.message = "Training stopped."
        self._set_animation(self.pet.mood or "idle", loop=True)
        self._set_drone("idle", loop=True)

    @_serialized
    def strike(self) -> None:
        if not self._training_active:
            return
        now = time.monotonic()
        if self._cue_state == "strike":
            self._resolve_training(True, now)
        elif self._cue_state == "waiting":
            self._resolve_training(False, now, "Too early. Wait for the spark.")

    @_serialized
    def dodge(self) -> None:
        if not self._training_active or self._cue_state not in ("waiting", "strike"):
            return
        now = time.monotonic()
        result = self.pet.interact("train_miss")
        self._set_animation("dodge")
        self._set_drone("spar", loop=False)
        self._cue_state = "result"
        self._last_result = "dodge"
        self._next_cue = now + 0.9
        self.message = "Dodged the drone. No XP lost."
        self._sound("train")
        self._check_goals()
        self.save()
        if result.get("animation") == "victory":
            self._training_active = False

    @_serialized
    def _resolve_training(self, hit: bool, now: float,
                          message: str | None = None) -> None:
        result = self.pet.interact("train_hit" if hit else "train_miss")
        animation = result.get("animation") or ("training" if hit else "miss")
        if result.get("leveled_up"):
            animation = "level_up"
            self._sound("level_up")
        elif hit and result.get("opponent_animation") == "drone_reboot":
            self._sound("level_up")
        else:
            self._sound("train")
        self._set_animation(animation)
        self._set_drone(result.get("opponent_animation") or
                        ("hit" if hit else "spar"), loop=False)
        self._last_result = "hit" if hit else "miss"
        if hit:
            self._training_misses = 0
        else:
            self._training_misses += 1
        self.message = message or result.get("message") or ""
        self._check_goals()
        self.save()
        if result.get("animation") == "victory" or (
                hit and animation == "level_up"
                and self.pet.drone_hits == 0):
            self._training_active = False
            self._cue_state = "done"
            self._set_drone("reboot", loop=False)
            return
        if not hit and self._training_misses >= 2:
            self._training_active = False
            self._cue_state = "done"
            self.message = "Two misses. Training paused; try again when ready."
            self._set_animation("exhausted")
            return
        self._cue_state = "result"
        self._next_cue = now + 0.9

    @_serialized
    def _tick_training(self, now: float) -> None:
        if not self._training_active:
            return
        if self._cue_state == "waiting" and now >= self._cue_at:
            self._cue_state = "strike"
            self._cue_until = now + self._cue_window
            self.message = "STRIKE NOW!"
            self._set_animation("training", loop=True)
            self._set_drone("spar", loop=True)
            self._sound("train")
            return
        if self._cue_state == "strike" and now >= self._cue_until:
            self._resolve_training(False, now, "Too slow. No XP lost.")
            return
        if self._cue_state == "result" and now >= self._next_cue:
            self._cue_state = "waiting"
            self._last_result = ""
            self._cue_at = now + random.uniform(0.9, 1.9)
            self.message = "Watch the drone..."
            self._set_animation("training", loop=True)
            self._set_drone("idle", loop=True)

    # -- Cinder integration watcher --------------------------------------
    def _watch_loop(self) -> None:
        while not self._watch_stop.wait(3.0):
            try:
                self._watch_step()
            except Exception:
                pass

    @_serialized
    def _watch_step(self) -> None:
        if not self.pet.settings.get("event_reactions_enabled", True):
            return
        app = self.app
        if app is None:
            return
        pwn = getattr(app, "pwnagotchi", None)
        if pwn is not None and getattr(pwn, "running", False):
            try:
                files = {path.name for path in pwn.handshake_files()}
            except Exception:
                files = set()
            if not self._watch_handshakes_ready:
                self._watch_handshakes = files
                self._watch_handshakes_ready = True
            else:
                new = files - self._watch_handshakes
                if new:
                    self._watch_handshakes |= files
                    self.message = "New Pwnagotchi handshake: " + sorted(new)[-1]
                    self.route_event("discovery")
        else:
            self._watch_handshakes_ready = False

        scanner = getattr(app, "recon_scanner", None)
        if scanner is not None and getattr(scanner, "running", False):
            try:
                snapshot = scanner.snapshot()
                bssids = {str(ap.bssid).lower() for ap in snapshot.get("aps", [])
                          if getattr(ap, "bssid", "")}
            except Exception:
                bssids = set()
            if bssids:
                if not self._watch_aps_ready:
                    self._watch_aps = bssids
                    self._watch_aps_ready = True
                else:
                    new = bssids - self._watch_aps
                    now = time.monotonic()
                    if new and now >= self._watch_alert_at:
                        self._watch_alert_at = now + 60.0
                        self.message = "New AP: " + sorted(new)[0]
                        self.route_event("new_alert")
                    self._watch_aps |= bssids
        else:
            self._watch_aps_ready = False

    # -- goals, journal, events and rare moments -------------------------
    @_serialized
    def _check_goals(self) -> None:
        completed = set(self.pet.completed_goals)
        for goal in self.assets.goals:
            gid = str(goal.get("id") or "")
            target = int(goal.get("target", 0) or 0)
            if not gid or gid in completed or target <= 0:
                continue
            try:
                progress = int(float(self.pet.goal_progress.get(gid, 0)))
            except (TypeError, ValueError, OverflowError):
                progress = 0
            if progress < target:
                continue
            completed.add(gid)
            self.pet.completed_goals.append(gid)
            reward = goal.get("reward") or {}
            ember = int(reward.get("ember", 0) or 0)
            if ember:
                self.pet.ember_bits += ember
            for item_id, count in (reward.items() if isinstance(reward, dict) else []):
                if item_id == "ember":
                    continue
                if item_id in FOOD:
                    self.pet.add_food(item_id, int(count or 0))
            self.pet.record_milestone("goal_complete")
            self.message = f"Goal complete: {goal.get('name', gid)}"
            self._set_animation("task_complete")

    def journal_lines(self) -> list[str]:
        lines = ["# Local milestone journal", "Categories only; never task content.", ""]
        if not self.pet.journal:
            lines.append("(empty)")
        for entry in reversed(self.pet.journal[-10:]):
            if not isinstance(entry, dict):
                continue
            try:
                stamp = time.strftime(
                    "%m-%d %H:%M",
                    time.localtime(float(entry.get("at", 0) or 0)))
            except (OSError, ValueError, OverflowError, TypeError):
                stamp = "?"
            lines.append(f"{stamp}  {entry.get('category', '?')}")
        return lines

    def goal_lines(self) -> list[str]:
        lines = ["# Cinder goals", "No deadlines. Progress is local.", ""]
        completed = set(self.pet.completed_goals)
        for goal in self.assets.goals:
            gid = str(goal.get("id") or "")
            target = int(goal.get("target", 0) or 0)
            done = gid in completed
            try:
                progress = int(float(self.pet.goal_progress.get(gid, 0)))
            except (TypeError, ValueError, OverflowError):
                progress = 0
            mark = "✓" if done else "·"
            lines.append(f"{mark} {goal.get('name', gid)}  {min(progress, target)}/{target}")
            if done:
                lines.append("   reward claimed")
        return lines

    def food_items(self) -> list[dict]:
        rows = []
        for item_id, count in self.pet.food_inventory.items():
            if count <= 0:
                continue
            meta = self.assets.food_items.get(item_id, {})
            rows.append({
                "id": item_id,
                "name": meta.get("name", item_id.replace("_", " ").title()),
                "count": count,
                "hunger": meta.get("hunger_restore", FOOD.get(item_id, {}).get("hunger", 0)),
            })
        return rows

    @_serialized
    def route_event(self, event_name: str) -> dict:
        if self._training_active:
            return {"ignored": True}
        result = self.pet.handle_event(event_name)
        if result.get("ignored"):
            return result
        self.message = result.get("message", "")
        self._set_animation(result.get("animation") or "alert")
        if event_name == "new_alert":
            self._sound("alert")
        self.save()
        return result

    @_serialized
    def log_event(self, kind: str, message: str, fields: dict) -> None:
        event = ""
        if kind == "payload" and message == "exit":
            event = "task_complete" if int(fields.get("code", 1) or 0) == 0 else "task_failed"
        elif kind == "scalpel" and message == "finish":
            event = "task_complete" if fields.get("path") else "task_failed"
        elif kind in ("wardrive", "nightrider", "pet") and message in (
                "upload", "uploaded"):
            event = "task_complete" if fields.get("ok", True) else "task_failed"
        if event and self.pet.settings.get("event_reactions_enabled", True):
            self.route_event(event)

    @_serialized
    def _tick_rare(self, now: float) -> None:
        if self._training_active or self.pet._napping or now < self._rare_next:
            return
        if self._anim_name and not self._anim_loop and now < self._anim_until:
            return
        if self.pet.mood not in ("idle", "curious", "happy", "affectionate"):
            self._rare_next = now + 6.0
            return
        name = random.choice(("rare_tail", "rare_sneeze", "rare_play"))
        self._set_animation(name)
        self.pet.rare_moments += 1
        self.pet.record_milestone("rare_moment")
        self.message = "Cinder has a rare ember moment."
        low, high = ((24, 44) if self.pet.personality == "curious" else (60, 120))
        self._rare_next = now + random.uniform(low, high)
        self.save()

    @_serialized
    def _tick_reminder(self, now: float) -> None:
        if not self.pet.settings.get("care_reminders_enabled", False):
            return
        if now < self._reminder_next or self._training_active:
            return
        if self.pet.hunger >= 25 and self.pet.energy >= 20:
            return
        self.message = ("Cinder is hungry." if self.pet.hunger < 25
                        else "Cinder is tired. A nap would help.")
        self._set_animation("alert")
        cooldown = float(self.pet.settings.get(
            "care_reminder_cooldown_seconds", 1800) or 1800)
        self._reminder_next = now + cooldown

    def _sound(self, name: str) -> None:
        if not self.pet.settings.get("sound_enabled", False):
            return
        path = self.assets.root / "audio" / f"{name}.wav"
        if not path.is_file():
            return
        try:
            subprocess.Popen(["aplay", "-q", str(path)],
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,
                             stdin=subprocess.DEVNULL)
        except OSError:
            pass

    # -- status ----------------------------------------------------------
    @_serialized
    def status(self) -> dict:
        data = self.pet.status()
        data.update({
            "message": self.message,
            "training": self._training_active,
            "cue": self._cue_state,
            "hits": self.pet.drone_hits,
            "hits_required": self.pet.hits_required,
            "glow": self.pet.settings.get("glow", "standard"),
            "goals": list(self.assets.goals),
            "journal": list(self.pet.journal[-10:]),
            "reduce_motion": bool(self.pet.settings.get("reduce_motion", False)),
            "high_contrast": bool(self.pet.settings.get("high_contrast", False)),
            "sound_enabled": bool(self.pet.settings.get("sound_enabled", False)),
        })
        return data
