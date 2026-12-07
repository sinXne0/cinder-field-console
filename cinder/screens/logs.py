"""Local log review, deletion and retention."""

from __future__ import annotations

from pathlib import Path

from ..logging import read_log
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen


class LogsScreen(ListScreen):
    title = "Logs"
    breadcrumb = "Logs"
    subtitle = "Timestamped local events. Nothing is uploaded anywhere."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        sessions = self.app.log.list_sessions()
        items = [
            MenuItem("This session", "live", status="available", icon="logs",
                     data=self.app.log.path),
            MenuItem("Session history", f"{len(sessions)} files", status="available", icon="logs"),
            MenuItem("Payload artifacts", "local files", status="available", icon="code"),
            MenuItem("Purge old sessions", f"keep {self.app.settings.log_retention_days} days",
                     status="available", icon="delete"),
            MenuItem("Log policy", "privacy", status="available", icon="shield"),
        ]
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "This session":
            self.app.push(TextScreen(self.app, "This session",
                                     read_log(self.app.log.path, 600), "Logs / Current"))
        elif item.label == "Session history":
            self.app.push(SessionListScreen(self.app))
        elif item.label == "Payload artifacts":
            self.app.push(ArtifactsScreen(self.app, self.app.paths.data / "payload-data"))
        elif item.label == "Purge old sessions":
            self._purge()
        elif item.label == "Log policy":
            self.app.push(TextScreen(self.app, "Log policy", [
                "# where",
                f"directory  {self.app.paths.logs}",
                "one plain-text file per session",
                "",
                "# what is recorded",
                "session start/stop, scope decisions,",
                "active confirmations, payload runs,",
                "job starts and system actions.",
                "",
                "# what is not recorded",
                "No credentials, payload keystrokes,",
                "packet contents or personal data.",
                "",
                "# retention",
                f"purged after {self.app.settings.log_retention_days} days",
                "You can delete any session except the",
                "one currently being written.",
            ], "Logs / Policy"))

    def _purge(self) -> None:
        def do() -> None:
            removed = self.app.log.purge_old()
            self.app.toast(f"purged {removed} session(s)")
            self.refresh()

        self.app.confirm("Purge logs",
                         f"Delete sessions older than {self.app.settings.log_retention_days} days?",
                         "Purge", do, danger=True)


class SessionListScreen(ListScreen):
    title = "Session history"
    breadcrumb = "Logs / History"
    empty_text = "No session logs."
    key_hints = (("up/down", "Move"), ("enter", "View"), ("d", "Delete"),
                 ("r", "Refresh"))

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        items = []
        for path in self.app.log.list_sessions():
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            current = path.resolve() == self.app.log.path.resolve()
            items.append(MenuItem(path.name, f"{size // 1024} KiB" + ("  current" if current else ""),
                                  status="available", icon="logs", data=path))
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        path: Path = item.data
        self.app.push(TextScreen(self.app, path.name, read_log(path, 800), "Logs / Session"))

    def on_key(self, event) -> bool:
        if event.key == "d" and not event.ctrl:
            item = self.menu.selected
            if item is not None and item.data is not None:
                self._delete(item.data)
            return True
        return super().on_key(event)

    def _delete(self, path: Path) -> None:
        if path.resolve() == self.app.log.path.resolve():
            self.app.toast("Cannot delete the active session")
            return

        def do() -> None:
            self.app.toast("deleted" if self.app.log.delete(path) else "delete failed")
            self.refresh()

        self.app.confirm("Delete session", f"Delete {path.name}?", "Delete", do, danger=True)


class ArtifactsScreen(ListScreen):
    title = "Payload artifacts"
    breadcrumb = "Logs / Artifacts"
    empty_text = "No payload artifacts."
    key_hints = (("up/down", "Move"), ("enter", "View"), ("d", "Delete"),
                 ("r", "Refresh"))

    def __init__(self, app, root: Path):
        super().__init__(app)
        self.root = root

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        items = []
        try:
            files = sorted(self.root.rglob("*"))
        except OSError:
            files = []
        for path in files:
            if not path.is_file():
                continue
            try:
                size = path.stat().st_size
                rel = path.relative_to(self.root)
            except OSError:
                continue
            items.append(MenuItem(str(rel), f"{size // 1024} KiB", status="available",
                                  icon="code", data=path))
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        path: Path = item.data
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            self.app.toast(str(exc))
            return
        lines = text.splitlines()
        if len(lines) > 1000:
            lines = lines[:1000] + [f"!truncated ({len(lines) - 1000} more lines)"]
        if not lines:
            lines = ["(empty file)"]
        self.app.push(TextScreen(self.app, path.name, lines, "Logs / Artifact"))

    def on_key(self, event) -> bool:
        if event.key == "d" and not event.ctrl:
            item = self.menu.selected
            if item is not None and item.data is not None:
                self._delete(item.data)
            return True
        return super().on_key(event)

    def _delete(self, path: Path) -> None:
        def do() -> None:
            try:
                path.unlink()
                self.app.toast("deleted")
            except OSError as exc:
                self.app.toast(str(exc))
            self.refresh()

        self.app.confirm("Delete artifact", f"Delete {path.name}?", "Delete", do, danger=True)


