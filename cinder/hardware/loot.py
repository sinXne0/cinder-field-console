"""Read-only helpers for the local loot tree plus guarded deletion.

Loot lives under ``<data>/loot``.  Everything a capture, payload or portal
writes is local; this module only exposes safe browsing, bounded previews and
explicit deletion.  It never follows a symlink out of the tree.
"""

from __future__ import annotations

import shutil
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class LootFile:
    path: Path
    rel: str
    size: int
    mtime: float

    @property
    def detail(self) -> str:
        return f"{size_text(self.size)} · {time.strftime('%m-%d %H:%M', time.localtime(self.mtime))}"

    @property
    def icon(self) -> str:
        suffix = self.path.suffix.lower()
        if suffix in (".pcap", ".pcapng", ".cap", ".22000", ".hc22000"):
            return "ir"
        if suffix in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
            return "media"
        if suffix in (".csv", ".json", ".jsonl", ".xml", ".html", ".md"):
            return "code"
        return "logs"


def root(paths) -> Path:
    return Path(paths.data) / "loot"


def size_text(value: int) -> str:
    value = max(0, int(value))
    if value < 1024:
        return f"{value} B"
    if value < 1024 * 1024:
        return f"{value / 1024:.1f} KiB"
    if value < 1024 * 1024 * 1024:
        return f"{value / (1024 * 1024):.1f} MiB"
    return f"{value / (1024 * 1024 * 1024):.1f} GiB"


def files(paths, limit: int = 500) -> list[LootFile]:
    base = root(paths)
    if not base.is_dir():
        return []
    rows: list[LootFile] = []
    try:
        candidates = sorted(base.rglob("*"))
    except OSError:
        return []
    for path in candidates:
        try:
            if not path.is_file() or path.is_symlink():
                continue
            stat = path.stat()
            rel = path.relative_to(base).as_posix()
        except (OSError, ValueError):
            continue
        rows.append(LootFile(path=path, rel=rel, size=stat.st_size,
                             mtime=stat.st_mtime))
    rows.sort(key=lambda row: row.mtime, reverse=True)
    return rows[:limit]


def summary(paths) -> dict:
    rows = files(paths, limit=5000)
    return {
        "root": root(paths),
        "files": len(rows),
        "bytes": sum(row.size for row in rows),
        "latest": rows[0].rel if rows else "",
    }


def _within(path: Path, base: Path) -> bool:
    try:
        resolved = path.resolve()
        base_resolved = base.resolve()
    except OSError:
        return False
    return resolved == base_resolved or base_resolved in resolved.parents


def preview(path: Path, paths, max_bytes: int = 64 * 1024,
            max_lines: int = 900) -> tuple[list[str], bool]:
    """Return display lines and a binary flag.  Never reads past ``max_bytes``."""
    base = root(paths)
    path = Path(path)
    if not _within(path, base) or not path.is_file() or path.is_symlink():
        return ["!path is outside the loot folder"], True
    try:
        with path.open("rb") as handle:
            data = handle.read(max_bytes)
    except OSError as exc:
        return [f"!{exc}"], True
    if not data:
        return ["(empty file)"], False
    binary = b"\x00" in data[:4096] or _mostly_binary(data)
    if binary:
        lines = _hexdump(data[:512])
        lines.insert(0, f"binary file · {size_text(path.stat().st_size)}")
        return lines, True
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines() or ["(empty file)"]
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"!truncated ({len(lines) - max_lines} more lines)"]
    return lines, False


def _mostly_binary(data: bytes) -> bool:
    if not data:
        return False
    printable = sum(1 for byte in data
                    if byte in (9, 10, 13) or 32 <= byte < 127)
    return printable / len(data) < 0.75


def _hexdump(data: bytes) -> list[str]:
    lines = []
    for offset in range(0, len(data), 16):
        chunk = data[offset:offset + 16]
        hex_part = " ".join(f"{byte:02x}" for byte in chunk)
        text_part = "".join(chr(byte) if 32 <= byte < 127 else "."
                            for byte in chunk)
        lines.append(f"{offset:08x}  {hex_part:<47}  |{text_part}|")
    return lines


def active_capture(app) -> str:
    """Return a human label for an active capture that owns loot, if any."""
    for attr, label in (
        ("pwnagotchi", "Pwnagotchi"),
        ("wardrive_session", "Wardrive"),
        ("nightrider_session", "Nightrider"),
        ("rfsurvey_session", "RF survey"),
        ("spectrum_session", "Wi-Fi Spectrum"),
        ("rf_sensor_session", "RTL-433 sensors"),
        ("people_radar", "People Radar"),
        ("wifi_finder", "Wi-Fi Radar"),
        ("tracker_monitor", "BLE tracker"),
        ("lora_session", "LoRa"),
        ("onslaught_session", "Onslaught"),
        ("aftermath_session", "Aftermath"),
    ):
        obj = getattr(app, attr, None)
        if obj is not None and getattr(obj, "running", False):
            return label
    for attr, label in (("gatt_session", "GATT session"),
                        ("nfc_session", "NFC session")):
        if getattr(app, attr, None) is not None:
            return label
    for attr, label in (("wids_monitor", "WIDS monitor"),
                        ("strike_session", "Strike")):
        obj = getattr(app, attr, None)
        if obj is not None and getattr(obj, "running", True):
            return label
    scanner = getattr(app, "recon_scanner", None)
    if scanner is not None and getattr(scanner, "running", False):
        if getattr(scanner, "pcap_proc", None) is not None:
            return "Recon PCAP"
        return "Recon"
    jobs = getattr(app, "jobs", None) or []
    for job in jobs:
        if not getattr(job, "done", True):
            return "running job"
    return ""


def clear(paths) -> tuple[bool, str]:
    """Empty the loot tree without removing the loot directory itself."""
    base = root(paths)
    if not base.exists():
        return True, "loot is already empty"
    if base.is_symlink() or not base.is_dir():
        return False, "loot path is not a directory"
    try:
        children = list(base.iterdir())
    except OSError as exc:
        return False, str(exc)
    removed = 0
    errors: list[str] = []
    for child in children:
        try:
            if child.is_symlink() or not child.is_dir():
                child.unlink()
            else:
                shutil.rmtree(child)
            removed += 1
        except OSError as exc:
            errors.append(f"{child.name}: {exc}")
    if errors:
        return False, (f"cleared {removed} entries; " + "; ".join(errors[:3]))
    return True, f"cleared {removed} loot entries"


def delete(path: Path, paths) -> tuple[bool, str]:
    """Delete one file or directory, only inside the loot tree."""
    base = root(paths)
    path = Path(path)
    if path == base or not _within(path, base):
        return False, "refusing to delete outside the loot folder"
    if not path.exists():
        return False, "file no longer exists"
    if path.is_symlink():
        return False, "refusing to follow a symlink"
    try:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    except OSError as exc:
        return False, str(exc)
    return True, "deleted"
