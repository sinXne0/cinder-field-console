"""Wardrive CSV manager: multi-select, upload, status and delete.

Shared by Wardrive and Nightrider.  Upload results persist in
``wardrive/uploads.json`` so the file list shows per-service WiGLE/WDGWars
status across reboots, and selected files can be uploaded or deleted as a
batch.
"""

from __future__ import annotations

import datetime as dt
import time
from pathlib import Path

from .. import theme
from ..hardware import upload_queue, wardrive
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_job_output

_HELP = [
    "# Wardrive files",
    "Manage local WiGLE CSV recordings.",
    "",
    "# File flags",
    "[x]  selected for a batch action",
    "W✓   uploaded to WiGLE",
    "W✗   WiGLE upload failed",
    "W–   not uploaded to WiGLE",
    "D✓   uploaded to WDGWars",
    "D✗   WDGWars upload failed",
    "D–   not uploaded to WDGWars",
    "Q    queued for retry",
    "REC  currently recording (locked)",
    "",
    "# Keys",
    "Space  toggle selection",
    "A      select all / clear selection",
    "U      upload selected (or current file)",
    "D      delete selected (or current file)",
    "Enter  file details and messages",
    "C      CSV tools (merge, dedupe, summary)",
    "T      test saved WiGLE/WDGWars keys",
    "R      refresh    ?  help    Esc  back",
    "",
    "# Notes",
    "Uploads send SSID/BSSID/GPS observations to",
    "WiGLE and WDGWars and always ask for a",
    "confirmation. Large CSVs are split into",
    "same-header parts under service limits.",
    "A recording file cannot be uploaded or",
    "deleted; stop Wardrive/Nightrider first.",
    "Deleting removes the CSV, its upload record",
    "and any queue entry. It cannot be undone.",
]


def file_label(name: str) -> str:
    try:
        stamp = name[len("wardrive-"):-len(".csv")]
        return dt.datetime.strptime(stamp, "%Y%m%d-%H%M%S").strftime(
            "%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return name


def short_label(name: str) -> str:
    try:
        stamp = name[len("wardrive-"):-len(".csv")]
        return dt.datetime.strptime(stamp, "%Y%m%d-%H%M%S").strftime(
            "%m-%d %H:%M")
    except (ValueError, TypeError):
        return name[:11]


def file_size(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size} B"


def _when(ts: float) -> str:
    if not ts:
        return "never"
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
    except (OSError, ValueError):
        return "-"


def _active_name(app) -> str:
    for attr in ("nightrider_session", "wardrive_session"):
        session = getattr(app, attr, None)
        if session is None or not getattr(session, "running", False):
            continue
        try:
            name = str(session.status().get("file") or "")
        except Exception:  # noqa: BLE001 - broken session must not break files
            name = ""
        if name:
            return name
    return ""


def _status_word(state: dict) -> str:
    if state.get("complete"):
        return "uploaded"
    if state.get("partial"):
        return "partial"
    if state.get("queued"):
        return "queued"
    return "not uploaded"


class WardriveFilesScreen(ListScreen):
    arrow_aliases = "zxf"  # keep c = CSV tools
    title = "Wardrive files"
    breadcrumb = "Field / Wardrive / Files"
    empty_text = "No wardrive CSV files yet."
    key_hints = (("space", "Select"), ("u", "Upload"), ("d", "Delete"),
                 ("enter", "Details"), ("?", "Help"), ("esc", "Back"))

    def __init__(self, app, breadcrumb: str | None = None):
        super().__init__(app)
        if breadcrumb:
            self.breadcrumb = breadcrumb
        self.selected: set[str] = set()
        self.ledger: dict[str, dict] = {}
        self.queue_rows: dict[str, dict] = {}
        self._uploaded = 0
        self._partial = 0
        self._queued = 0

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        paths = wardrive.files(self.app.paths)
        self.ledger = wardrive.load_upload_ledger(self.app.paths)
        try:
            queue = upload_queue.load(self.app.paths)
        except Exception:  # noqa: BLE001 - corrupt queue must not hide files
            queue = []
        self.queue_rows = {
            str(row.get("file")): row for row in queue
            if isinstance(row, dict) and row.get("file")
        }
        active = _active_name(self.app)
        names = {path.name for path in paths}
        self.selected &= names
        items: list[MenuItem] = []
        uploaded = partial = queued = 0
        for path in paths:
            try:
                size = path.stat().st_size
            except OSError:
                continue
            state = wardrive.upload_state(
                self.app.paths, path.name,
                queue_row=self.queue_rows.get(path.name),
                ledger=self.ledger)
            recording = path.name == active
            if state["complete"]:
                uploaded += 1
            elif state["partial"]:
                partial += 1
            if state["queued"]:
                queued += 1
            tag = ("REC" if recording else "up" if state["complete"]
                   else "part" if state["partial"] else "new")
            detail = f"{file_size(size)} · {tag}"
            items.append(MenuItem(
                file_label(path.name), detail,
                status=("current" if recording else
                        "available" if state["complete"] else
                        "unverified" if state["partial"] or state["queued"]
                        else "unavailable"),
                icon="logs", data=path,
                meta={"key": path.name, "selected": path.name in self.selected,
                      "state": state, "size": size, "recording": recording},
            ))
        self._uploaded = uploaded
        self._partial = partial
        self._queued = queued
        selected_count = len([name for name in self.selected if name in names])
        parts = [f"{len(items)} file" + ("" if len(items) == 1 else "s")]
        parts.append(f"{uploaded} uploaded")
        if partial:
            parts.append(f"{partial} partial")
        if queued:
            parts.append(f"{queued} queued")
        if selected_count:
            parts.append(f"{selected_count} selected")
        if active:
            parts.append("recording")
        self.subtitle = " · ".join(parts)
        self.set_items(items, keep=True)

    # -- navigation / actions -------------------------------------------
    def _current_path(self) -> Path | None:
        item = self.menu.selected
        if item is not None and isinstance(item.data, Path):
            return item.data
        return None

    def _target_paths(self) -> list[Path]:
        items = [item for item in self.menu.items
                 if isinstance(item.data, Path)]
        if self.selected:
            chosen = [item.data for item in items
                      if item.data.name in self.selected]
            if chosen:
                return chosen
        current = self._current_path()
        return [current] if current is not None else []

    def _usable_paths(self, paths: list[Path]) -> tuple[list[Path], str]:
        active = _active_name(self.app)
        usable = [path for path in paths if path.name != active]
        skipped = ""
        if active and len(usable) != len(paths):
            skipped = f"{active} is recording; stop first"
        return usable, skipped

    def on_key(self, event) -> bool:
        if event.key in (" ", "space"):
            self._toggle_current()
            return True
        if event.key == "a":
            self._toggle_all()
            return True
        if event.key == "u":
            self._request_upload(self._target_paths())
            return True
        if event.key == "d":
            self._request_delete(self._target_paths())
            return True
        if event.key in ("?", "h"):
            self.app.push(TextScreen(self.app, "Wardrive files help", _HELP,
                                     self.breadcrumb + " / Help"))
            return True
        if event.key == "c":
            from .wardrive_tools import WardriveToolsScreen
            self.app.push(WardriveToolsScreen(
                self.app, selected=sorted(self.selected)))
            return True
        if event.key == "t":
            self._test_keys()
            return True
        if event.key == "r":
            self.refresh()
            self.app.invalidate()
            return True
        if event.key == "esc":
            self.app.back()
            return True
        action = self.menu.handle(event.key)
        if action == "activate":
            item = self.menu.selected
            if item is not None:
                self.on_activate(item)
            return True
        return action == "move"

    def on_activate(self, item: MenuItem) -> None:
        if isinstance(item.data, Path):
            self.app.push(WardriveFileDetailScreen(self.app, self, item.data))

    def _toggle_current(self) -> None:
        path = self._current_path()
        if path is not None:
            self._toggle_selection(path.name)
            self.refresh()
            self.app.invalidate()

    def _toggle_selection(self, name: str) -> bool:
        if name in self.selected:
            self.selected.discard(name)
            return False
        self.selected.add(name)
        return True

    def _toggle_all(self) -> None:
        active = _active_name(self.app)
        selectable = {path.name for path in wardrive.files(self.app.paths)
                      if path.name != active}
        if selectable and selectable <= self.selected:
            self.selected.clear()
            self.app.toast("selection cleared")
        else:
            self.selected = set(selectable)
            self.app.toast(f"selected {len(self.selected)} file"
                           + ("" if len(self.selected) == 1 else "s"))
        self.refresh()
        self.app.invalidate()

    def _request_upload(self, paths: list[Path]) -> None:
        paths, skipped = self._usable_paths(paths)
        if not paths:
            self.app.toast(skipped or "select a wardrive file first")
            return
        keys = wardrive.upload_key_status(self.app.paths)
        if not keys["wigle"] and not keys["wdgwars"]:
            self.app.toast("set WiGLE + WDGWars keys in web UI")
            return
        total_size = 0
        for path in paths:
            try:
                total_size += path.stat().st_size
            except OSError:
                pass
        shown = "\n".join(f"  {path.name}" for path in paths[:6])
        if len(paths) > 6:
            shown += f"\n  … +{len(paths) - 6} more"
        missing = [name for name, ready in (("WiGLE", keys["wigle"]),
                                            ("WDGWars", keys["wdgwars"]))
                   if not ready]
        body = (
            f"Upload {len(paths)} wardrive CSV file"
            f"{'' if len(paths) == 1 else 's'} to WiGLE and WDGWars?\n\n"
            f"{shown}\n\nTotal: {file_size(total_size)}\n\n"
            "This sends SSID/BSSID/GPS observations in these files to the "
            "selected services.")
        if missing:
            body += "\n\n" + missing[0] + " has no key saved."
        if keys["wdgwars"] and not keys["wdgwars_valid"]:
            body += ("\n\nWDGWars key is invalid (must be 64 hex "
                     "characters); fix it in the web UI before uploading.")
        if skipped:
            body += "\n\nSkipped: " + skipped
        self.app.require_active("", body,
                                lambda: self._do_upload_many(paths),
                                confirm_label="Upload")

    def _test_keys(self) -> None:
        if self.app.radio_sim:
            self.app.toast("simulator: key test skipped")
            return
        keys = wardrive.upload_key_status(self.app.paths)
        if not keys["wigle"] and not keys["wdgwars"]:
            self.app.toast("no API keys configured")
            return

        def work(job):
            job.log("# testing saved API keys (no upload)")
            ok, message = wardrive.test_keys(self.app.paths, job)
            job.log(("+ " if ok else "! ") + "key check finished")
            job.progress(1.0, "done" if ok else "failed")
            return ok, message

        def done(job):
            if job.error:
                self.app.toast("key test failed: " + job.error[:44])
                return
            ok = False
            if isinstance(job.result, tuple) and job.result:
                ok = bool(job.result[0])
            self.app.toast("API keys valid" if ok
                           else "API key check failed · see output")

        run_job_output(self.app, "Test API keys", work,
                       self.breadcrumb + " / Keys", timeout=50,
                       on_done=done)

    def _do_upload_many(self, paths: list[Path]) -> None:
        keys = wardrive.upload_key_status(self.app.paths)
        sizes: dict[str, int] = {}
        timeout = 120.0
        for path in paths:
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            sizes[path.name] = size
            timeout += wardrive.upload_job_timeout(size)
        count = len(paths)
        title = (f"Upload {paths[0].name}" if count == 1
                 else f"Upload {count} wardrive files")

        wdg_state = ("key set" if keys["wdgwars"] and keys["wdgwars_valid"]
                     else "key invalid" if keys["wdgwars"] else "key missing")

        def work(job):
            results: list[tuple[str, bool, bool]] = []
            for index, path in enumerate(paths):
                if job.cancel_event.is_set():
                    break
                size = sizes.get(path.name, 0)
                stage = wardrive._StageJob(job, index / count, 1 / count,
                                           f"{index + 1}/{count}")
                stage.log(f"+ [{index + 1}/{count}] {path.name} ({size} bytes)")
                stage.log(f"+ WiGLE {'key set' if keys['wigle'] else 'key missing'}"
                          f" · WDGWars {wdg_state}")
                stage.progress(0.0, f"{index + 1}/{count} connecting...")
                try:
                    ok, message = wardrive.upload_both(
                        self.app.paths, path, stage)
                except Exception as exc:  # noqa: BLE001 - isolate one file
                    ok, message = False, str(exc)
                queued = upload_queue.record_upload(
                    self.app.paths, path, ok, message)
                if queued:
                    message += "\nQueued for retry when online."
                    stage.log("! queued for retry when online")
                self.app.log.event(
                    "wardrive", "upload", file=path.name, ok=ok,
                    detail=str(message)[:160])
                stage.log(("+ " if ok else "! ") + f"{path.name} finished")
                results.append((path.name, ok, queued))
                job.progress((index + 1) / count,
                             f"{index + 1}/{count} processed")
            job.progress(1.0, "done")
            return results

        def done(job):
            if job.error:
                self.app.toast("upload failed: " + job.error[:48])
                self.refresh()
                return
            results = job.result if isinstance(job.result, list) else []
            sent = sum(1 for _name, ok, queued in results if ok and not queued)
            queued = sum(1 for _name, _ok, q in results if q)
            for name, _ok, q in results:
                if not q:
                    self.selected.discard(name)
            self.refresh()
            message = f"uploaded {sent}/{len(results)}"
            if queued:
                message += f" · {queued} queued"
            self.app.toast(message[:64])

        run_job_output(self.app, title, work,
                       self.breadcrumb + " / Upload", timeout=timeout,
                       on_done=done)

    def _request_delete(self, paths: list[Path]) -> None:
        self._confirm_delete(paths)

    def _confirm_delete(self, paths: list[Path]) -> None:
        paths, skipped = self._usable_paths(paths)
        if not paths:
            self.app.toast(skipped or "select a wardrive file first")
            return
        shown = "\n".join(f"  {path.name}" for path in paths[:6])
        if len(paths) > 6:
            shown += f"\n  … +{len(paths) - 6} more"
        body = (f"Delete {len(paths)} wardrive CSV file"
                f"{'' if len(paths) == 1 else 's'}?\n\n{shown}\n\n"
                "Upload history and queue entries for these files are removed "
                "too. This cannot be undone.")
        if skipped:
            body += "\n\nSkipped: " + skipped
        self.app.confirm(
            "Delete wardrive files" if len(paths) != 1 else "Delete wardrive",
            body, "Delete", lambda: self._delete_and_report(paths),
            danger=True)

    def _delete_and_report(self, paths: list[Path]) -> None:
        deleted, errors = self._delete_paths(paths)
        if errors:
            self.app.toast(errors[0][:64])
        elif deleted:
            self.app.toast(f"deleted {deleted} file"
                           + ("" if deleted == 1 else "s"))

    def _delete_paths(self, paths: list[Path]) -> tuple[int, list[str]]:
        active = _active_name(self.app)
        deleted = 0
        errors: list[str] = []
        for path in paths:
            if path.name == active:
                errors.append(f"{path.name} is recording; stop first")
                continue
            ok, message = wardrive.delete_file(self.app.paths, path.name)
            if ok:
                deleted += 1
                self.selected.discard(path.name)
                self.app.log.event("wardrive", "delete", file=path.name,
                                   ok=True, detail=message[:120])
            else:
                errors.append(message)
        self.refresh()
        return deleted, errors

    def _do_delete(self, path) -> None:
        # Kept for callers/tests that delete a single resolved file directly.
        self._delete_paths([path])

    # -- custom row rendering -------------------------------------------
    def draw_body(self, c) -> None:
        x0, y0, x1, y1 = self.body_rect()
        if not self.menu.items:
            c.text(((x0 + x1) // 2, y0 + 16), self.empty_text,
                   theme.BODY_FONT, theme.TEXT_FAINT, anchor="ma")
            c.text(((x0 + x1) // 2, y0 + 36),
                   "Record in Wardrive or Nightrider first.",
                   theme.SMALL_FONT, theme.TEXT_FAINT, anchor="ma")
            return
        self.menu.visible = max(1, (y1 - y0) // theme.ROW_H)
        self.menu._clamp()
        for row, item in enumerate(
                self.menu.items[self.menu.top:self.menu.top + self.menu.visible]):
            iy = y0 + row * theme.ROW_H
            cy = iy + theme.ROW_H // 2
            current = (self.menu.top + row) == self.menu.index
            if current:
                c.rect((x0, iy, x1 - 1, iy + theme.ROW_H - 1),
                       fill=theme.PANEL_HI)
                c.rect((x0, iy, x0 + 2, iy + theme.ROW_H - 1),
                       fill=theme.ACCENT)
            meta = item.meta or {}
            state = meta.get("state") or {}
            checked = bool(meta.get("selected"))
            recording = bool(meta.get("recording"))
            path = item.data if isinstance(item.data, Path) else None
            x = x0 + 7
            c.text((x, cy), "[x]" if checked else "[ ]", theme.SMALL_FONT,
                   theme.ACCENT if checked else theme.TEXT_FAINT,
                   anchor="lm", mono=True)
            x += 27
            label = short_label(path.name) if path is not None else item.label
            c.text((x, cy), label, theme.BODY_FONT,
                   theme.TEXT if current or item.enabled else theme.TEXT_DIM,
                   bold=current, anchor="lm")
            x += 82
            c.text((x, cy), file_size(int(meta.get("size") or 0)),
                   theme.SMALL_FONT, theme.TEXT_DIM, anchor="lm", mono=True)
            # Right-aligned status badges.
            sx = x1 - 6
            if recording:
                c.text((sx, cy), "REC", theme.SMALL_FONT, theme.AMBER,
                       bold=True, anchor="rm")
                sx -= 31
            if state.get("queued"):
                c.text((sx, cy), "Q", theme.SMALL_FONT, theme.AMBER,
                       bold=True, anchor="rm")
                sx -= 14
            for letter, ok_key, att_key in (("D", "wdg_ok", "wdg_attempted"),
                                             ("W", "wigle_ok",
                                              "wigle_attempted")):
                ok = bool(state.get(ok_key))
                attempted = bool(state.get(att_key))
                if ok:
                    text, colour = letter + "✓", theme.ACID
                elif attempted:
                    text, colour = letter + "✗", theme.RED
                else:
                    text, colour = letter + "–", theme.TEXT_FAINT
                c.text((sx, cy), text, theme.SMALL_FONT, colour,
                       anchor="rm", mono=True)
                sx -= 25
            if row < self.menu.visible - 1:
                c.line((x0 + 10, iy + theme.ROW_H - 1,
                        x1 - 1, iy + theme.ROW_H - 1),
                       fill=theme.LINE_SOFT)
        if self.menu.top > 0:
            c.text((x1 - 4, y0 + 2), "\u25b2", theme.SMALL_FONT,
                   theme.TEXT_FAINT, anchor="ra")
        if self.menu.top + self.menu.visible < len(self.menu.items):
            c.text((x1 - 4, y1 - 2), "\u25bc", theme.SMALL_FONT,
                   theme.TEXT_FAINT, anchor="rb")


class WardriveFileDetailScreen(ListScreen):
    title = "Wardrive file"
    breadcrumb = "Field / Wardrive / Files / Detail"

    def __init__(self, app, parent: WardriveFilesScreen, path: Path):
        super().__init__(app)
        self.parent_screen = parent
        self.path = path
        self.breadcrumb = parent.breadcrumb + " / Detail"

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _state(self) -> dict:
        try:
            queue = upload_queue.load(self.app.paths)
        except Exception:  # noqa: BLE001
            queue = []
        row = next((item for item in queue
                    if item.get("file") == self.path.name), None)
        return wardrive.upload_state(self.app.paths, self.path.name,
                                     queue_row=row)

    def _build(self) -> None:
        if not self.path.exists():
            self.app.toast("file no longer exists")
            self.app.back()
            return
        active = _active_name(self.app)
        recording = self.path.name == active
        try:
            size = self.path.stat().st_size
            mtime = self.path.stat().st_mtime
        except OSError:
            size = 0
            mtime = 0.0
        state = self._state()
        selected = self.path.name in self.parent_screen.selected
        self.subtitle = (
            f"{file_label(self.path.name)} · {file_size(size)} · "
            f"{_status_word(state)}" + (" · RECORDING" if recording else "")
        )
        items = [
            MenuItem("Name", self.path.name, status="available", icon="logs"),
            MenuItem("Size", file_size(size), status="available", icon="logs"),
            MenuItem("Modified", _when(mtime), status="available", icon="logs"),
            MenuItem("WiGLE",
                     "uploaded" if state["wigle_ok"] else
                     "failed" if state["wigle_attempted"] else "not uploaded",
                     status=("available" if state["wigle_ok"] else
                             "error" if state["wigle_attempted"] else "unavailable"),
                     icon="net"),
            MenuItem("WDGWars",
                     "uploaded" if state["wdg_ok"] else
                     "failed" if state["wdg_attempted"] else "not uploaded",
                     status=("available" if state["wdg_ok"] else
                             "error" if state["wdg_attempted"] else "unavailable"),
                     icon="net"),
            MenuItem("Queue",
                     "queued for retry" if state["queued"] else "not queued",
                     status="unverified" if state["queued"] else "available",
                     icon="wifi"),
            MenuItem("Upload this file", "WiGLE + WDGWars",
                     status="available", enabled=not recording,
                     reason="stop recording first", icon="net",
                     meta={"active": True}),
            MenuItem("Remove selection" if selected else "Select file",
                     "toggle batch selection", status="available", icon="ir"),
            MenuItem("Delete file", "remove CSV + status + queue",
                     status="available", enabled=not recording,
                     reason="stop recording first", icon="delete"),
            MenuItem("Upload details", "messages and timestamps",
                     status="available", icon="help"),
        ]
        self.set_items(items, keep=True)

    def _detail_lines(self) -> list[str]:
        state = self._state()
        return [
            f"# {self.path.name}",
            f"path      {self.path}",
            f"size      {file_size(self.path.stat().st_size)}",
            f"modified  {_when(self.path.stat().st_mtime)}",
            "",
            "# WiGLE",
            f"status    {'uploaded' if state['wigle_ok'] else 'failed' if state['wigle_attempted'] else 'not uploaded'}",
            f"time      {_when(state['wigle_at'])}",
            f"message   {state['wigle_msg'] or '-'}",
            "",
            "# WDGWars",
            f"status    {'uploaded' if state['wdg_ok'] else 'failed' if state['wdg_attempted'] else 'not uploaded'}",
            f"time      {_when(state['wdg_at'])}",
            f"message   {state['wdg_msg'] or '-'}",
            "",
            "# Retry queue",
            f"queued    {'yes' if state['queued'] else 'no'}",
            f"attempts  {state['attempts']}",
            f"last      {_when(state['last_attempt'])}",
        ]

    def on_activate(self, item: MenuItem) -> None:
        label = item.label
        if label == "Upload this file":
            path = self.path
            self.app.pop()
            self.parent_screen._request_upload([path])
        elif label in ("Select file", "Remove selection"):
            self.parent_screen._toggle_selection(self.path.name)
            self.parent_screen.refresh()
            self._build()
            self.app.invalidate()
        elif label == "Delete file":
            self.app.confirm(
                "Delete wardrive",
                f"Delete {self.path.name}? Upload history and any queue entry "
                "are removed too. This cannot be undone.",
                "Delete", self._delete_confirmed, danger=True)
        elif label == "Upload details":
            self.app.push(TextScreen(self.app, "Upload details",
                                     self._detail_lines(),
                                     self.breadcrumb + " / Details"))

    def _delete_confirmed(self) -> None:
        deleted, errors = self.parent_screen._delete_paths([self.path])
        if deleted:
            self.app.pop()
            self.app.toast("deleted file")
        elif errors:
            self.app.toast(errors[0][:64])
