"""Scriptable input for host rendering and tests."""

from __future__ import annotations

import queue
import sys
import threading
import time

from .keys import KeyEvent, char_for

NAMED = {
    "up": "up", "down": "down", "left": "left", "right": "right",
    "enter": "enter", "ok": "enter", "esc": "esc", "back": "esc",
    "tab": "tab", "space": "space", "backspace": "backspace",
    "delete": "delete", "home": "home", "end": "end",
    "pageup": "pageup", "pagedown": "pagedown", "help": "help",
    "refresh": "r", "quit": "f10",
}


class SimInput:
    """Queue of logical events, fed by scripts or stdin.

    Commands accepted on stdin while running interactively:
      up/down/left/right/enter/esc/tab/space/backspace/delete
      text:hello world       (types each character)
      key:r                  (single character key)
      ctrl:s                 (modifier + key)
      sleep:0.2
    """

    def __init__(self, stdin: bool = False):
        self.queue: queue.Queue[KeyEvent] = queue.Queue()
        self._stop = threading.Event()
        self._thread = None
        if stdin:
            self._thread = threading.Thread(target=self._read_stdin,
                                            name="cinder-stdin", daemon=True)
            self._thread.start()

    def feed(self, event: KeyEvent) -> None:
        self.queue.put(event)

    def feed_name(self, name: str) -> None:
        if name in NAMED:
            logical = NAMED[name]
            ch = " " if logical == "space" else ""
            self.feed(KeyEvent(logical, ch))
            return
        if len(name) == 1:
            self.feed(KeyEvent(name, char_for(name, False)))
            return
        self.feed(KeyEvent(name))

    def feed_text(self, text: str) -> None:
        for ch in text:
            name = _name_for_char(ch)
            self.feed(KeyEvent(name, ch, shift=ch.isupper() or ch in "!@#$%^&*()_+{}|:\"<>?~"))

    def poll(self, timeout: float = 0.1) -> list[KeyEvent]:
        events: list[KeyEvent] = []
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            try:
                events.append(self.queue.get(timeout=max(0.0, min(remaining, 0.02))))
            except queue.Empty:
                if time.monotonic() >= deadline:
                    break
        return events

    def _read_stdin(self) -> None:
        try:
            for line in sys.stdin:
                if self._stop.is_set():
                    break
                cmd = line.rstrip("\r\n")
                if not cmd:
                    continue
                try:
                    if cmd.startswith("text:"):
                        self.feed_text(cmd[5:])
                    elif cmd.startswith("key:"):
                        self.feed_name(cmd[4:])
                    elif cmd.startswith("sleep:"):
                        time.sleep(max(0.0, float(cmd[6:] or "0.1")))
                    elif cmd.startswith("ctrl:"):
                        key = cmd[5:]
                        if key:
                            self.feed(KeyEvent(key, ctrl=True))
                    else:
                        self.feed_name(cmd)
                except (ValueError, KeyError):
                    continue
        except (OSError, ValueError):
            return

    def close(self) -> None:
        self._stop.set()


def _name_for_char(ch: str) -> str:
    if ch == " ":
        return "space"
    if ch.isalpha() or ch.isdigit():
        return ch.lower()
    return {
        "-": "minus", "=": "equal", "[": "leftbrace", "]": "rightbrace",
        ";": "semicolon", "'": "apostrophe", "`": "grave", "\\": "backslash",
        ",": "comma", ".": "dot", "/": "slash",
    }.get(ch, ch)
