"""Local activity feed for the notification centre.

Session logs are detailed and append-only; this feed is the short, human-facing
stream the operator sees on the console.  It stores only a summary, never
credentials, packet contents or API keys, and lives under the normal Cinder
data directory.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

MAX_ITEMS = 100

TITLES = {
    "nightrider": "Wardrive",
    "wardrive": "Wardrive",
    "update": "Update",
    "storage": "Storage",
    "pwnagotchi": "Pwnagotchi",
    "recon": "Recon",
    "loot": "Loot",
    "mitm": "MITM",
    "payload": "Payload",
    "scalpel": "SCALPEL",
    "ir": "Infrared",
    "bluekey": "BlueKey",
    "badusb": "BadUSB",
    "plug": "Plug",
    "subghz": "Sub-GHz",
    "strike": "Strike",
    "onslaught": "Onslaught",
    "aftermath": "Aftermath",
    "nfc": "NFC Ghost",
    "peopleradar": "People Radar",
    "radio": "Radio",
    "system": "System",
    "app": "App",
    "webui": "Web UI",
    "gps": "GPS",
    "health": "Health",
    "wids": "WIDS",
    "gatt": "BLE GATT",
    "posture": "Wi-Fi Posture",
    "toolchain": "Toolchain",
    "iot": "IoT Discovery",
    "rfsensors": "RF Sensors",
    "diagnostics": "Diagnostics",
}

# Messages that are worth surfacing.  Filter/refresh noise stays in the log.
NOTIFY_MESSAGES = {
    "upload", "uploaded", "started", "reconnected", "stopped", "start",
    "stop", "finish", "breach", "scanned", "cloned", "written", "emulating",
    "profile_saved",
    "exit", "apply", "rollback", "check", "clean", "cleaned", "prune",
    "pruned", "purge", "purged", "error", "fail", "failed", "start_failed",
    "launch_failed", "capture", "handshake", "import", "export", "delete",
    "clear", "cleared", "panic_stop", "command", "changed",
    "downloaded", "verified", "warning", "low_disk", "hot", "throttled",
}
IGNORE_KINDS = {"session", "settings", "theme", "scope", "job"}


@dataclass
class ActivityItem:
    id: str
    ts: float
    kind: str
    title: str
    detail: str = ""
    severity: str = "info"
    read: bool = False
    message: str = ""
    fields: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict) -> "ActivityItem | None":
        try:
            return cls(
                id=str(raw.get("id") or ""),
                ts=float(raw.get("ts") or 0),
                kind=str(raw.get("kind") or "event"),
                title=str(raw.get("title") or "Activity"),
                detail=str(raw.get("detail") or ""),
                severity=str(raw.get("severity") or "info"),
                read=bool(raw.get("read", False)),
                message=str(raw.get("message") or ""),
                fields=raw.get("fields") if isinstance(raw.get("fields"), dict) else {},
            )
        except (TypeError, ValueError):
            return None

    @property
    def when(self) -> str:
        try:
            return time.strftime("%m-%d %H:%M", time.localtime(self.ts))
        except (OSError, ValueError):
            return "?"


class ActivityFeed:
    """Bounded, persistent, thread-safe notification stream."""

    def __init__(self, paths):
        self.path = Path(paths.data) / "activity.json"
        self._lock = threading.RLock()
        self._items: list[ActivityItem] = []
        self._load()

    # -- persistence -----------------------------------------------------
    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        rows = raw.get("items") if isinstance(raw, dict) else raw
        if not isinstance(rows, list):
            return
        items = []
        for row in rows[:MAX_ITEMS]:
            if isinstance(row, dict):
                item = ActivityItem.from_dict(row)
                if item is not None:
                    items.append(item)
        self._items = items[:MAX_ITEMS]

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        payload = {"schema": 1, "items": [item.to_dict()
                                          for item in self._items[:MAX_ITEMS]]}
        try:
            tmp.write_text(json.dumps(payload, separators=(",", ":")) + "\n",
                           encoding="utf-8")
            os.replace(tmp, self.path)
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    # -- reading ---------------------------------------------------------
    @property
    def unread(self) -> int:
        with self._lock:
            return sum(1 for item in self._items if not item.read)

    def recent(self, limit: int = 60) -> list[ActivityItem]:
        with self._lock:
            return list(self._items[:max(1, int(limit))])

    def all(self) -> list[ActivityItem]:
        with self._lock:
            return list(self._items)

    # -- writing ---------------------------------------------------------
    def record(self, title: str, detail: str = "", kind: str = "event",
               severity: str = "info", message: str = "",
               fields: dict | None = None) -> ActivityItem:
        item = ActivityItem(
            id=secrets.token_hex(5),
            ts=time.time(),
            kind=kind or "event",
            title=str(title)[:64],
            detail=str(detail)[:220],
            severity=str(severity or "info")[:12],
            read=False,
            message=str(message)[:32],
            fields=fields or {},
        )
        with self._lock:
            self._items.insert(0, item)
            self._items = self._items[:MAX_ITEMS]
            self._save()
        return item

    def mark_all_read(self) -> int:
        changed = 0
        with self._lock:
            for item in self._items:
                if not item.read:
                    item.read = True
                    changed += 1
            if changed:
                self._save()
        return changed

    def clear(self) -> int:
        with self._lock:
            removed = len(self._items)
            self._items = []
            self._save()
        return removed

    # -- session log listener -------------------------------------------
    def listener(self, kind: str, message: str, fields: dict) -> None:
        item = summarize(kind, message, fields)
        if item is not None:
            self.record(*item[:2], kind=item[2], severity=item[3],
                        message=message, fields={
                            key: fields[key]
                            for key in ("file", "ok", "version", "error",
                                        "target", "count", "detail")
                            if key in fields
                        })


def _severity(kind: str, message: str, fields: dict) -> str:
    if kind == "onslaught":
        if message == "breach":
            return "success"
        if message == "finish":
            state = str(fields.get("state") or "")
            return {"breached": "success", "failed": "error"}.get(state, "info")
    if kind == "aftermath" and message == "finish":
        state = str(fields.get("state") or "")
        return {"done": "success", "failed": "error"}.get(state, "info")
    if kind == "nfc":
        if fields.get("ok") is False:
            return "error"
        if message in ("cloned", "written", "profile_saved"):
            return "success"
        return "info"
    if fields.get("ok") is False:
        return "error"
    lower = f"{message} {fields.get('error', '')} {fields.get('detail', '')}".lower()
    if any(word in lower for word in (
            "fail", "error", "denied", "panic", "invalid", "missing",
            "low disk", "hot", "throttled")):
        return "error"
    if fields.get("ok") is True or message in (
            "finish", "exit", "started", "upload", "uploaded", "apply",
            "rollback", "cleaned", "pruned", "purged", "tx", "capture"):
        return "success" if fields.get("ok") is not False else "info"
    return "info"


def summarize(kind: str, message: str, fields: dict) -> tuple[str, str, str, str] | None:
    """Return (title, detail, kind, severity) for an important event."""
    if kind in IGNORE_KINDS or message not in NOTIFY_MESSAGES:
        return None
    # A few events are useful but too chatty at their generic wording.
    if kind == "webui" and message in ("start", "stopped"):
        return None
    title = TITLES.get(kind, kind.replace("_", " ").title())
    severity = _severity(kind, message, fields)
    detail = ""
    if kind in ("wardrive", "nightrider") and message in ("upload", "uploaded"):
        file_name = str(fields.get("file") or "latest")
        detail = f"{file_name} · {'OK' if fields.get('ok') else 'FAILED'}"
        title = "Wardrive upload"
    elif kind == "update":
        version = str(fields.get("version") or "")
        state = {"apply": "applied", "rollback": "rolled back",
                 "check": "checked"}.get(message, message)
        detail = " ".join(part for part in (version, state) if part)
        title = "Update"
    elif kind == "onslaught":
        target = str(fields.get("target") or "target")
        tries = int(fields.get("attempts") or 0)
        if message == "breach":
            title = "Onslaught breach"
            detail = f"{target} · {fields.get('username') or '?'} · {tries} tries"
        elif message == "start":
            detail = f"{target} · {tries} tries"
        elif message == "finish":
            state = str(fields.get("state") or "stopped")
            detail = f"{target} · {state} · {tries} tries"
        else:
            detail = target
    elif kind == "aftermath":
        target = str(fields.get("target") or "target")
        if message == "start":
            detail = f"{target} · as {fields.get('username') or '?'}"
        elif message == "finish":
            state = str(fields.get("state") or "stopped")
            if state == "failed":
                detail = (f"{target} · failed · "
                          f"{fields.get('error') or 'error'}")
            else:
                detail = (f"{target} · {int(fields.get('pages') or 0)} pages"
                          f" · {int(fields.get('risky') or 0)} risky")
        else:
            detail = target
    elif kind == "nfc":
        uid = str(fields.get("uid") or "card")
        ok = fields.get("ok") is not False
        if message == "profile_saved":
            title = "NFC profile"
            detail = str(fields.get("file") or "saved card")
        elif message == "scanned":
            title = "NFC scan"
            detail = (f"{uid} · {fields.get('card_type') or 'NFC-A'}" if ok
                      else str(fields.get("error") or "no card found"))
        elif message == "cloned":
            title = "NFC clone"
            detail = (f"{uid} · {int(fields.get('pages') or 0)} pages" if ok
                      else str(fields.get("error") or "clone failed"))
        elif message == "written":
            title = "NFC NDEF write"
            detail = (f"{uid} · {fields.get('label') or 'NDEF'} · "
                      f"{int(fields.get('pages') or 0)} pages" if ok
                      else str(fields.get("error") or "write failed"))
        elif message == "emulating":
            title = "NFC emulation"
            detail = (f"{uid} · passive Type 2" if ok
                      else str(fields.get("error") or "emulation failed"))
        else:
            detail = uid
    elif kind == "storage":
        detail = str(fields.get("detail") or message)
        title = "Storage"
    elif kind == "health":
        detail = str(fields.get("detail") or message)
        title = "Health"
    else:
        detail = str(
            fields.get("detail") or fields.get("error") or fields.get("file")
            or fields.get("target") or message.replace("_", " ")
        )
    if fields.get("ok") is not None and kind not in (
            "wardrive", "nightrider", "onslaught", "aftermath", "nfc"):
        detail = (detail + (" · OK" if fields.get("ok") else " · FAILED")).strip(" ·")
    if len(detail) > 220:
        detail = detail[:217] + "..."
    return title, detail, kind, severity
