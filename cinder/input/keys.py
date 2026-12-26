"""Linux keycode -> logical key / character mapping.

The TCA8418 driver switches keymap tables when Sym or Fn is held, so by the
time events reach userspace they are ordinary Linux keycodes (arrows, F-keys,
brackets, and so on).  Shift, Ctrl and Alt are reported as separate key
events, exactly as on a normal keyboard.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

KEY = {
    1: "esc", 2: "1", 3: "2", 4: "3", 5: "4", 6: "5", 7: "6", 8: "7", 9: "8",
    10: "9", 11: "0", 12: "minus", 13: "equal", 14: "backspace", 15: "tab",
    16: "q", 17: "w", 18: "e", 19: "r", 20: "t", 21: "y", 22: "u", 23: "i",
    24: "o", 25: "p", 26: "leftbrace", 27: "rightbrace", 28: "enter", 29: "ctrl",
    30: "a", 31: "s", 32: "d", 33: "f", 34: "g", 35: "h", 36: "j", 37: "k",
    38: "l", 39: "semicolon", 40: "apostrophe", 41: "grave", 42: "shift",
    43: "backslash", 44: "z", 45: "x", 46: "c", 47: "v", 48: "b", 49: "n",
    50: "m", 51: "comma", 52: "dot", 53: "slash", 54: "shift", 55: "kpasterisk",
    56: "alt", 57: "space", 58: "capslock", 59: "f1", 60: "f2", 61: "f3",
    62: "f4", 63: "f5", 64: "f6", 65: "f7", 66: "f8", 67: "f9", 68: "f10",
    69: "numlock", 70: "scrolllock", 71: "kp7", 72: "kp8", 73: "kp9",
    74: "kpminus", 75: "kp4", 76: "kp5", 77: "kp6", 78: "kpplus", 79: "kp1",
    80: "kp2", 81: "kp3", 82: "kp0", 83: "kpdot", 86: "102nd", 87: "f11",
    88: "f12", 96: "kpenter", 99: "screenshot", 102: "home", 103: "up",
    104: "pageup", 105: "left", 106: "right", 107: "end", 108: "down",
    109: "pagedown", 110: "insert", 111: "delete", 113: "mute",
    114: "volumedown", 115: "volumeup", 119: "pause", 128: "stop",
    138: "help", 139: "menu", 183: "f13", 184: "f14", 185: "f15",
    186: "f16", 187: "f17", 188: "f18", 189: "f19", 190: "f20",
    191: "f21", 192: "f22", 193: "f23", 194: "f24", 224: "brightnessdown",
    225: "brightnessup", 226: "media", 383: "sym", 389: "fn",
}

# Characters for the unshifted key names.  Sym already yields the symbol
# keycodes above, so this table only has to describe Shift.
BASE_CHAR = {
    "1": "1", "2": "2", "3": "3", "4": "4", "5": "5", "6": "6", "7": "7",
    "8": "8", "9": "9", "0": "0", "minus": "-", "equal": "=",
    "q": "q", "w": "w", "e": "e", "r": "r", "t": "t", "y": "y", "u": "u",
    "i": "i", "o": "o", "p": "p", "leftbrace": "[", "rightbrace": "]",
    "a": "a", "s": "s", "d": "d", "f": "f", "g": "g", "h": "h", "j": "j",
    "k": "k", "l": "l", "semicolon": ";", "apostrophe": "'", "grave": "`",
    "backslash": "\\", "z": "z", "x": "x", "c": "c", "v": "v", "b": "b",
    "n": "n", "m": "m", "comma": ",", "dot": ".", "slash": "/", "space": " ",
    "kpasterisk": "*", "kpminus": "-", "kpplus": "+", "kpdot": ".", "kp0": "0",
    "kp1": "1", "kp2": "2", "kp3": "3", "kp4": "4", "kp5": "5", "kp6": "6",
    "kp7": "7", "kp8": "8", "kp9": "9",
}

SHIFT_CHAR = {
    "1": "!", "2": "@", "3": "#", "4": "$", "5": "%", "6": "^", "7": "&",
    "8": "*", "9": "(", "0": ")", "minus": "_", "equal": "+", "leftbrace": "{",
    "rightbrace": "}", "semicolon": ":", "apostrophe": '"', "grave": "~",
    "backslash": "|", "comma": "<", "dot": ">", "slash": "?",
}

MODIFIERS = {"shift", "ctrl", "alt", "sym", "fn", "capslock"}

# Physical TCA8418 matrix positions.  The driver reports these as EV_MSC /
# MSC_SCAN immediately before each EV_KEY, so CINDER can build its own symbol
# layer instead of inheriting the stock keymap1 (which is a keypad/media layer).
# Scan code = (row << row_shift) | column, with 10 columns => row_shift 4.
SYM_BUTTON_SCAN = 67          # (row 4, col 3)
FN_BUTTON_SCAN = 66
SHIFT_BUTTON_SCAN = 65

BASE_SCAN = {
    68: "1", 0: "2", 1: "3", 2: "4", 3: "5", 4: "6", 5: "7", 6: "8", 7: "9",
    8: "0", 9: "backspace", 16: "q", 17: "w", 18: "e", 19: "r", 20: "t",
    21: "y", 22: "u", 23: "i", 24: "o", 25: "p", 32: "a", 33: "s", 34: "d",
    35: "f", 36: "g", 37: "h", 38: "j", 39: "k", 40: "l", 41: "enter",
    48: "ctrl", 49: "alt", 50: "z", 51: "x", 52: "c", 53: "v", 54: "b",
    55: "n", 56: "m", 57: "space", 64: "esc", 65: "shift", 66: "fn",
    67: "sym", 73: "tab",
}

# CINDER's symbol layer, matched to the blue legends printed on the
# CardputerZero keycaps.  The driver also emits its own symbol keycodes, but
# this matrix map keeps the meaning attached to the physical key even when the
# vendor keymap changes.
SYM_SCAN = {
    # number row: ! @ # $ % ^ & * ( )
    68: "!", 0: "@", 1: "#", 2: "$", 3: "%", 4: "^", 5: "&", 6: "*", 7: "(",
    8: ")",
    # q w e r t y u i o p
    16: "~", 17: "`", 18: "_", 19: "-", 20: "+", 21: "=", 22: "[", 23: "]",
    24: "{", 25: "}",
    # a s d f g h j k l
    32: ";", 33: ":", 34: ",", 36: '"', 37: "<", 38: ">", 39: "\\", 40: "|",
    # v b n m
    53: "'", 54: ".", 55: "/", 56: "?",
}

# The CardputerZero prints the arrow glyphs on Z/X/C/F and only emits real
# KEY_LEFT/DOWN/RIGHT/UP while Fn is held.  Navigation screens remap the plain
# letters so the arrow legends work without Fn.  Text-entry screens keep the
# letters and accept Alt+Z/X/C/F for cursor movement instead.
ARROW_ALIASES = {"z": "left", "x": "down", "c": "right", "f": "up"}


@dataclass
class KeyEvent:
    key: str
    ch: str = ""
    shift: bool = False
    ctrl: bool = False
    alt: bool = False
    repeat: bool = False
    raw: int = 0
    scan: int = -1

    def __str__(self) -> str:
        mods = "".join(m[0] for m in ("ctrl", "alt", "shift") if getattr(self, m))
        return f"{mods}+{self.key}" if mods else self.key


def key_name(code: int) -> str:
    return KEY.get(code, f"key{code}")


def base_for_scan(scan: int) -> str:
    return BASE_SCAN.get(scan, "")


def symbol_for_scan(scan: int) -> str:
    return SYM_SCAN.get(scan, "")


class SymLayer:
    """Tap / hold / lock state for the Sym key.

    The TCA8418 driver keeps its own layer state, including a 300 ms one-shot
    timer.  CINDER mirrors the useful behaviour in userspace so the layer can
    provide a full ASCII symbol set instead of the vendor keypad keymap.
    """

    def __init__(self, tap_seconds: float = 0.30, lock_seconds: float = 0.80):
        self.tap_seconds = tap_seconds
        self.lock_seconds = lock_seconds
        self.held = False
        self.armed = False
        self.locked = False
        self._down_at = 0.0
        self._last_tap = 0.0
        self._ignore_release = False

    @property
    def active(self) -> bool:
        return self.held or self.armed

    def handle(self, value: int, now: float) -> None:
        """Feed a KEY_SYM value (1 press, 0 release, 2 repeat)."""
        if value == 0:
            # Synthetic releases arrive when the driver leaves a layer; only a
            # physical release (while we believe the key is down) is relevant.
            if not self.held:
                return
            held_for = now - self._down_at
            self.held = False
            if self._ignore_release:
                self._ignore_release = False
            elif self.locked:
                self.armed = True
            elif held_for < self.tap_seconds:
                self.armed = True
                self._last_tap = now
            else:
                self.armed = False
            return
        if value != 1:
            return
        if not self.held and self.armed:
            if self.locked:
                # A tap while locked cancels the layer.
                self.locked = False
                self.armed = False
                self._ignore_release = True
            elif now - self._last_tap <= self.lock_seconds:
                self.locked = True
                self.armed = True
            else:
                # Re-arm a one-shot that was left waiting.
                self.armed = True
            self._down_at = now
            self.held = True
            return
        self.held = True
        self.armed = True
        self._down_at = now
        self._ignore_release = False

    def consume_on_release(self) -> None:
        """A one-shot layer is spent when its key is released."""
        if self.armed and not self.held and not self.locked:
            self.armed = False


def char_for(name: str, shift: bool) -> str:
    if shift:
        if name in SHIFT_CHAR:
            return SHIFT_CHAR[name]
        return BASE_CHAR.get(name, "").upper()
    return BASE_CHAR.get(name, "")


def normalize_symbol_event(event: KeyEvent) -> KeyEvent:
    """Map slash key names and Sym-layer /? to logical shortcut keys."""
    key = str(getattr(event, "key", "") or "")
    if key == "slash":
        logical = event.ch if event.ch in ("/", "?") else (
            "?" if event.shift else "/")
        return replace(event, key=logical, ch=event.ch or logical)
    if key in ("sym:/", "sym:?"):
        return replace(event, key=key[4:])
    return event


def arrow_alias(event: KeyEvent, allowed=None) -> KeyEvent:
    """Return the event with an unmodified Z/X/C/F letter mapped to an arrow."""
    if event.ctrl or event.alt or event.shift:
        return event
    if allowed is not None and event.key not in allowed:
        return event
    key = ARROW_ALIASES.get(event.key)
    if key is None:
        return event
    return replace(event, key=key, ch="")


def text_nav_alias(event: KeyEvent) -> KeyEvent:
    """Map Alt+Z/X/C/F to arrows for cursor movement inside text fields."""
    if not event.alt:
        return event
    key = ARROW_ALIASES.get(event.key)
    if key is None:
        return event
    return replace(event, key=key, ch="", alt=False)
