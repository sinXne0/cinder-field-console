"""Shared power control for CardputerZero add-on caps.

Both the Cap LoRa-1262 (SX1262 + GNSS) and the Cap CC1101 draw from the
CardputerZero EXT 5 V rail, exposed as an LED-class brightness control.  The
stock CardputerZero cap apps enable the rail before touching their hardware;
CINDER must do the same, and must keep it on while GPS, LoRa or sub-GHz state
is live (turning it off would also power down the GNSS receiver behind gpsd).

``enable_cap_power`` is deliberately idempotent and never turns the rails off.
Power-down is left to system shutdown.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

#: LED-class brightness controls for the gated expansion rails.
LEDS = (
    "/sys/class/leds/ext_5v_out/brightness",
    "/sys/class/leds/grove_5v_out/brightness",
)

#: Time for the caps to power up before the first probe/reset.
SETTLE_SECONDS = 0.2

_lock = threading.Lock()


def _read(path: str) -> int | None:
    try:
        return int(Path(path).read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None


def _write(path: str, value: str) -> bool:
    try:
        Path(path).write_text(value + "\n", encoding="ascii")
        return True
    except OSError:
        return False


def led_paths() -> tuple[str, ...]:
    return tuple(LEDS)


def enable_cap_power() -> bool:
    """Ensure every present cap rail is on.  Returns True if any rail exists."""
    found = False
    wrote = False
    with _lock:
        for path in led_paths():
            if not Path(path).exists():
                continue
            found = True
            current = _read(path)
            if current is not None and current > 0:
                continue
            if _write(path, "1"):
                wrote = True
        if wrote and SETTLE_SECONDS > 0:
            time.sleep(SETTLE_SECONDS)
    return found


def cap_power_enabled() -> bool:
    """True when the main EXT 5 V cap rail exists and reports enabled."""
    path = led_paths()[0] if led_paths() else ""
    if not path:
        return False
    value = _read(path)
    return value is not None and value > 0


def cap_power_status() -> dict:
    rails = {}
    for path in led_paths():
        value = _read(path)
        if value is not None:
            rails[Path(path).parent.name] = value > 0
    return {"available": bool(rails), "on": cap_power_enabled(), "rails": rails}
