"""System → Loot: browse, preview and delete local capture output."""

from __future__ import annotations

from pathlib import Path

from ..hardware import loot
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen


class LootScreen(ListScreen):
    title = "Loot"
    # Keep c/d/p as real commands; Z/X/C/F are arrow aliases on the keyboard.
    arrow_aliases = "zxf"  # keep c/d/p; Z/X/F still navigate
    breadcrumb = "System / Loot"
    subtitle = "Local captures, handshakes, portal logs and payload output."
    empty_text = "No loot yet. Run a capture, portal or payload."
    key_hints = (("up/down", "Move"), ("enter", "View"),
                 ("d", "Delete"), ("c", "Clear all"), ("p", "Path"),
                 ("r", "Refresh"))

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        info = loot.summary(self.app.paths)
        self.subtitle = (f"{info['files']} files · {loot.size_text(info['bytes'])}"
                         " · local only")
        items = []
        for row in loot.files(self.app.paths):
            items.append(MenuItem(
                row.rel,
                row.detail,
                status="available",
                icon=row.icon,
                data=row.path,
                meta={"rel": row.rel},
            ))
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        path: Path = item.data
        lines, binary = loot.preview(path, self.app.paths)
        title = "Loot preview" if binary else path.name
        self.app.push(TextScreen(
            self.app, title, lines, "System / Loot / View"))

    def on_key(self, event) -> bool:
        if event.key == "d" and not event.ctrl:
            item = self.menu.selected
            if item is not None and item.data is not None:
                self._delete(item.data)
            return True
        if event.key == "p":
            self._policy()
            return True
        if event.key == "c" and not event.ctrl:
            self._clear()
            return True
        return super().on_key(event)

    def _delete(self, path: Path) -> None:
        def do() -> None:
            ok, message = loot.delete(path, self.app.paths)
            self.app.toast(message)
            if ok:
                self.refresh()

        self.app.confirm(
            "Delete loot", f"Delete {path.name}?\n\nThis cannot be undone.",
            "Delete", do, danger=True)

    def _clear(self) -> None:
        active = loot.active_capture(self.app)
        if active:
            self.app.toast(f"stop {active} before clearing loot")
            return
        info = loot.summary(self.app.paths)
        if not info["files"]:
            self.app.toast("loot is already empty")
            return
        self.app.confirm(
            "Clear all loot",
            f"Delete every one of the {info['files']} files under\n"
            f"{info['root']}?\n\nThis cannot be undone.",
            "CLEAR", self._do_clear, danger=True, confirm_key="CLEAR")

    def _do_clear(self) -> None:
        ok, message = loot.clear(self.app.paths)
        self.app.toast(message)
        if ok:
            self.refresh()

    def _policy(self) -> None:
        info = loot.summary(self.app.paths)
        latest = info["latest"] or "none"
        self.app.push(TextScreen(self.app, "Loot path", [
            "# loot folder",
            str(info["root"]),
            "",
            f"files   {info['files']}",
            f"size    {loot.size_text(info['bytes'])}",
            f"latest  {latest}",
            "",
            "# what is here",
            "Handshakes, PCAPs, portal captures,",
            "payload artifacts, Ducky transcripts,",
            "Recon exports and KTOX loot.",
            "",
            "# preview",
            "Text files open directly. Binary files",
            "show a bounded hex dump. Nothing is",
            "executed or uploaded.",
            "",
            "# delete",
            "D deletes the selected file after a",
            "confirmation. Deletion is permanent.",
            "Only paths inside the loot folder are",
            "accepted; symlinks are refused.",
            "",
            "# clear all",
            "C empties the entire loot folder after an",
            "explicit danger confirmation. Stop active captures",
            "first; the screen refuses while one is",
            "running. The loot directory itself is",
            "kept and will be repopulated by new runs.",
            "",
            "# export",
            "The web UI's SETTINGS panel can export",
            "the whole tree as a ZIP for a laptop.",
        ], "System / Loot / Path"))
