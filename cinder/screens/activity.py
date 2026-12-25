"""Recent Cinder activity: uploads, updates, radio and storage events."""

from __future__ import annotations

from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen


class ActivityScreen(ListScreen):
    arrow_aliases = "xf"  # keep c = Clear
    title = "Activity"
    breadcrumb = "Activity"
    empty_text = "No activity yet."
    key_hints = (("enter", "Open"), ("r", "Read"), ("c", "Clear"),
                 ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self._unread_ids: set[str] = set()

    def on_enter(self) -> None:
        self.refresh(mark_read=True)

    def refresh(self, mark_read: bool = False) -> None:
        items = self.app.activity.recent(80)
        self._unread_ids = {item.id for item in items if not item.read}
        rows = []
        for item in items:
            unread = item.id in self._unread_ids
            status = {"error": "error", "success": "verified"}.get(
                item.severity, "available")
            detail = item.when
            if item.detail:
                detail += " · " + item.detail
            rows.append(MenuItem(
                ("● " if unread else "") + item.title,
                detail,
                status=status,
                icon="logs",
                data=item,
            ))
        self.set_items(rows, keep=False)
        if mark_read and self._unread_ids:
            self.app.activity.mark_all_read()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        entry = item.data
        lines = [
            "# " + entry.title,
            f"when      {entry.when}",
            f"kind      {entry.kind}",
            f"severity  {entry.severity}",
        ]
        if entry.message:
            lines.append(f"event     {entry.message}")
        if entry.detail:
            lines.extend(["", entry.detail])
        if entry.fields:
            lines.extend(["", "# fields"])
            for key in sorted(entry.fields):
                lines.append(f"{key:<10} {entry.fields[key]}")
        self.app.push(TextScreen(self.app, entry.title, lines, "Activity / Detail"))

    def on_key(self, event) -> bool:
        if event.key == "r" and not event.ctrl:
            count = self.app.activity.mark_all_read()
            self._unread_ids.clear()
            self.refresh()
            self.app.toast(f"marked {count} read" if count else "already read")
            return True
        if event.key == "c" and not event.ctrl:
            self._clear()
            return True
        return super().on_key(event)

    def _clear(self) -> None:
        if not self.app.activity.all():
            self.app.toast("activity is already empty")
            return

        def do() -> None:
            removed = self.app.activity.clear()
            self.refresh()
            self.app.toast(f"cleared {removed} entries")

        self.app.confirm(
            "Clear activity",
            "Delete the local activity history?\n\n"
            "Session logs and loot are not affected.",
            "Clear", do, danger=True)
