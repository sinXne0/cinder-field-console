"""Battery gauge, charger and thermal facts (read-only)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .capability import run


@dataclass
class Battery:
    name: str
    present: bool
    status: str
    capacity: int | None
    voltage_uv: int | None
    current_ua: int | None
    temp_c: float | None
    kind: str = "battery"

    def text(self) -> str:
        if self.capacity is None:
            return f"{self.name}: no capacity"
        extra = f" {self.voltage_uv / 1e6:.2f}V" if self.voltage_uv else ""
        cur = f" {self.current_ua / 1e6:+.2f}A" if self.current_ua is not None else ""
        temp = f" {self.temp_c:.0f}C" if self.temp_c is not None else ""
        return f"{self.name}: {self.capacity}% {self.status}{extra}{cur}{temp}"


def _read(path: Path, cast=int):
    try:
        text = path.read_text().strip()
        return cast(text)
    except (OSError, ValueError):
        return None


def batteries() -> list[Battery]:
    out: list[Battery] = []
    for base in sorted(Path("/sys/class/power_supply").glob("*")):
        if not (base / "type").exists():
            continue
        try:
            kind = (base / "type").read_text().strip()
        except OSError:
            continue
        if kind.lower() not in ("battery", "mains", "usb"):
            continue
        present_raw = _read(base / "present", lambda s: s == "1")
        present = (kind == "battery") if present_raw is None else present_raw
        out.append(Battery(
            name=base.name,
            present=present,
            status=(_read(base / "status", str) or "unknown"),
            capacity=_read(base / "capacity", int),
            voltage_uv=_read(base / "voltage_now", int),
            current_ua=_read(base / "current_now", int),
            temp_c=(_read(base / "temp", int) / 10.0 if _read(base / "temp", int) is not None else None),
            kind=kind.lower(),
        ))
    return out


def battery() -> Battery | None:
    """Return the first present battery gauge (never a mains/USB supply)."""
    return next((row for row in batteries()
                 if row.kind == "battery" and row.present), None)


def lines() -> list[str]:
    rows = batteries()
    out = ["# power supplies"]
    if rows:
        out += ["+ " + b.text() for b in rows]
    else:
        out.append("no /sys/class/power_supply entries")
    out += ["", "# charger / thermal"]
    for base in sorted(Path("/sys/class/power_supply").glob("*")):
        for key in ("online", "status"):
            val = _read(base / key, str)
            if val is not None:
                out.append(f"{base.name}.{key:<8} {val}")
    from .system import temperature_c
    temp = temperature_c()
    out.append(f"thermal_zone0  {temp:.1f} C" if temp is not None else "thermal_zone0  not exposed")
    rc, throttled, _ = run(["vcgencmd", "get_throttled"], timeout=1)
    if rc == 0:
        out.append("throttled      " + throttled.strip())
    return out
