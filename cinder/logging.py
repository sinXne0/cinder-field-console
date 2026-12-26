"""Local, timestamped session logs.

Every action that touches hardware or runs a payload is recorded.  Logs are
plain text, one event per line, and never leave the device.
"""

from __future__ import annotations

import datetime as _dt
import os
from pathlib import Path


def _stamp() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


class SessionLog:
    def __init__(self, directory: Path, retention_days: int = 30):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
        self.directory = directory
        self.retention_days = retention_days
        name = _dt.datetime.now().strftime("session-%Y%m%d-%H%M%S.log")
        self.path = directory / name
        self.listener = None
        self.listeners = []
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND,
                     0o600)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        self._fh = os.fdopen(fd, "a", encoding="utf-8", buffering=1)
        self.event("session", "started", pid=os.getpid())

    def event(self, kind: str, message: str, **fields: object) -> None:
        extra = " ".join(f"{k}={_quote(v)}" for k, v in fields.items())
        line = f"{_stamp()} | {kind:<12} | {message}"
        if extra:
            line += " | " + extra
        try:
            self._fh.write(line + "\n")
        except (OSError, ValueError):
            pass
        listeners = []
        if self.listener is not None:
            listeners.append(self.listener)
        listeners.extend(self.listeners)
        for listener in listeners:
            if listener is None:
                continue
            try:
                listener(kind, message, fields)
            except Exception:
                pass

    def add_listener(self, listener) -> None:
        if listener is not None and listener not in self.listeners:
            self.listeners.append(listener)

    def remove_listener(self, listener) -> None:
        try:
            self.listeners.remove(listener)
        except ValueError:
            pass

    def close(self) -> None:
        try:
            self.event("session", "stopped")
            self._fh.close()
        except (OSError, ValueError):
            pass

    def recent(self, limit: int = 200) -> list[str]:
        try:
            with open(self.path, "r", encoding="utf-8", errors="replace") as fh:
                return [ln.rstrip("\n") for ln in fh.readlines()[-limit:]]
        except OSError:
            return []

    def list_sessions(self) -> list[Path]:
        try:
            return sorted(self.directory.glob("session-*.log"), reverse=True)
        except OSError:
            return []

    def purge_old(self, keep_days: int | None = None) -> int:
        keep = self.retention_days if keep_days is None else keep_days
        cutoff = _dt.datetime.now().timestamp() - keep * 86400
        removed = 0
        for path in self.list_sessions():
            try:
                if path.stat().st_mtime < cutoff and path != self.path:
                    path.unlink()
                    removed += 1
            except OSError:
                continue
        if removed:
            self.event("logs", "purged", count=removed, keep_days=keep)
        return removed

    def delete(self, path: Path) -> bool:
        if path.resolve() == self.path.resolve():
            return False
        try:
            path.unlink()
            self.event("logs", "deleted", file=path.name)
            return True
        except OSError:
            return False


def _quote(value: object) -> str:
    text = str(value).replace("\n", "\\n")
    if not text or any(ch.isspace() for ch in text):
        return '"' + text.replace('"', '\\"') + '"'
    return text


def read_log(path: Path, limit: int = 400) -> list[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return [ln.rstrip("\n") for ln in fh.readlines()[-limit:]]
    except OSError:
        return []
