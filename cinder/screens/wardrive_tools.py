"""Wardrive CSV maintenance tools screen."""

from __future__ import annotations

from pathlib import Path

from ..hardware import wardrive, wardrive_tools
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_job_output

_HELP = [
    "# Wardrive CSV tools",
    "Maintenance for local WiGLE CSV recordings.",
    "",
    "# Tools",
    "- Summary: rows, WiFi/BLE counts, size,",
    "  BLE-only flag and upload status.",
    "- Export summary: text file in",
    "  loot/wardrive/summary-*.txt.",
    "- Merge: combine selected/all files into",
    "  a new wardrive-*.csv (dedupes rows).",
    "- Compact / dedupe: rewrites selected/all",
    "  files atomically, removing blank/invalid",
    "  and duplicate rows; clears upload status.",
    "- Strip BLE rows: writes Wi-Fi-only copies.",
    "- Remove BLE-only files: deletes files",
    "  with BLE rows but no Wi-Fi rows.",
    "- Apply retention now: uses Settings ->",
    "  Wardrive retention/storage cap.",
    "",
    "# Safety",
    "Compaction/strip clear upload history for",
    "changed files so you can re-upload them.",
    "Recording files are skipped. Originals are",
    "kept for merge; strip creates new copies.",
    "Current scope: selected files from the file",
    "manager, or all files if none selected.",
]


def _active_name(app) -> str:
    for attr in ("nightrider_session", "wardrive_session"):
        session = getattr(app, attr, None)
        if session is None or not getattr(session, "running", False):
            continue
        try:
            name = str(session.status().get("file") or "")
        except Exception:  # noqa: BLE001 - broken session status
            name = ""
        if name:
            return name
    return ""


class WardriveToolsScreen(ListScreen):
    title = "Wardrive CSV tools"
    breadcrumb = "Recon / Wardrive / CSV tools"
    subtitle = "Summary, merge, dedupe, BLE strip and retention."

    def __init__(self, app, selected=None):
        super().__init__(app)
        self.selected = [str(name) for name in (selected or []) if name]

    def on_enter(self) -> None:
        self._build()

    def _target_names(self) -> list[str] | None:
        if self.selected:
            return list(self.selected)
        return None

    def _target_count(self) -> int:
        if self.selected:
            return len(self.selected)
        return len(wardrive.files(self.app.paths))

    def _build(self) -> None:
        s = self.app.settings
        scope = (f"{len(self.selected)} selected" if self.selected
                 else f"all {len(wardrive.files(self.app.paths))} files")
        retention = (f"days {int(getattr(s, 'wardrive_retention_days', 0) or 0)}"
                     f" · cap {int(getattr(s, 'wardrive_storage_cap_mb', 0) or 0)} MiB")
        self.subtitle = f"Scope: {scope} · {retention}"
        items = [
            MenuItem("Summary", f"{scope} · counts + upload status",
                     status="available", icon="logs"),
            MenuItem("Export summary", "loot/wardrive/summary-*.txt",
                     status="available", icon="logs"),
            MenuItem("Merge", "new wardrive CSV, dedupe rows",
                     status="available", icon="code"),
            MenuItem("Compact / dedupe", "rewrite files, remove invalid/dupes",
                     status="available", icon="power"),
            MenuItem("Strip BLE rows", "write Wi-Fi-only copies",
                     status="available", icon="wifi"),
            MenuItem("Remove BLE-only files", "delete files with no Wi-Fi rows",
                     status="available", icon="delete"),
            MenuItem("Apply retention now", retention,
                     status="available", icon="delete"),
            MenuItem("Help / notes", "what each tool does", status="available",
                     icon="help"),
        ]
        self.set_items(items, keep=True)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Summary":
            self._summary()
        elif item.label == "Export summary":
            self._export_summary()
        elif item.label == "Merge":
            self._confirm("Merge wardrive CSVs",
                          f"Merge {self._target_count()} CSV file(s) into a new "
                          "deduplicated wardrive-*.csv? Originals are kept.",
                          "Merge", self._merge)
        elif item.label == "Compact / dedupe":
            self._confirm("Compact wardrive CSVs",
                          "Rewrite selected/all files, removing invalid/blank and "
                          "duplicate rows? Upload history and queue entries for "
                          "changed files are cleared. This cannot be undone.",
                          "Compact", self._compact, danger=True)
        elif item.label == "Strip BLE rows":
            self._confirm("Strip BLE rows",
                          "Create Wi-Fi-only copies of the selected/all files? "
                          "Originals are kept.",
                          "Strip", self._strip)
        elif item.label == "Remove BLE-only files":
            self._confirm("Remove BLE-only files",
                          "Scan selected/all files and delete ones that contain "
                          "BLE rows but no Wi-Fi rows? This cannot be undone.",
                          "Remove", self._remove_ble_only, danger=True)
        elif item.label == "Apply retention now":
            self._retention()
        elif item.label == "Help / notes":
            self.app.push(TextScreen(self.app, "CSV tools help", _HELP,
                                     self.breadcrumb + " / Help"))

    def _confirm(self, title, body, action, callback, danger=False):
        self.app.confirm(title, body, action, callback, danger=danger)

    def _names(self):
        return self._target_names()

    def _summary(self) -> None:
        names = self._names()

        def work(job):
            job.log("# scanning wardrive CSVs")
            rows = wardrive_tools.summarize_many(self.app.paths, names)
            job.progress(1.0, "done")
            return rows

        self.start("CSV summary", work, on_done=self._summary_done,
                   timeout=120)

    def _summary_done(self, rows) -> None:
        lines = wardrive_tools.summary_lines(
            rows if isinstance(rows, list) else [], self.app.paths)
        self.app.push(TextScreen(self.app, "Wardrive summary", lines,
                                 self.breadcrumb + " / Summary"))

    def _export_summary(self) -> None:
        names = self._names()

        def work(job):
            path, message = wardrive_tools.export_summary(
                self.app.paths, names, log=self.app.log)
            job.log(("+ " if path else "! ") + message)
            job.progress(1.0, "done" if path else "failed")
            return path, message

        def done(job):
            if job.error:
                self.app.toast("export failed: " + job.error[:40])
                return
            result = job.result or (None, "")
            path, message = result if isinstance(result, tuple) else (result, "")
            self.app.toast((Path(path).name if path else str(message))[:64])

        run_job_output(self.app, "Export wardrive summary", work,
                       self.breadcrumb, timeout=120, on_done=done)

    def _merge(self) -> None:
        names = self._names()

        def work(job):
            job.log("# merging wardrive CSVs")
            path, message = wardrive_tools.merge_files(
                self.app.paths, names, dedupe=True, log=self.app.log)
            job.log(("+ " if path else "! ") + message)
            job.progress(1.0, "done" if path else "failed")
            return path, message

        def done(job):
            result = job.result or (None, "")
            _path, message = (result if isinstance(result, tuple)
                              else (result, ""))
            self.app.toast((message or "merge failed")[:64])
            self._build()

        run_job_output(self.app, "Merge wardrive CSVs", work,
                       self.breadcrumb, timeout=180, on_done=done)

    def _compact(self) -> None:
        names = self._names()
        active = _active_name(self.app)

        def work(job):
            targets = wardrive_tools._resolve_targets(self.app.paths, names)
            if not targets:
                job.log("! no wardrive CSV files")
                return 0, 0
            done = failed = 0
            for target in targets:
                ok, message = wardrive_tools.compact_file(
                    self.app.paths, target.name, dedupe=True,
                    active_name=active, log=self.app.log)
                job.log(("+ " if ok else "! ") + message)
                if ok:
                    done += 1
                else:
                    failed += 1
            job.progress(1.0, "done")
            return done, failed

        def done(job):
            result = job.result if isinstance(job.result, tuple) else (0, 0)
            done_count, failed = result
            self.app.toast(f"compacted {done_count} · {failed} skipped/failed")
            self._build()

        run_job_output(self.app, "Compact wardrive CSVs", work,
                       self.breadcrumb, timeout=300, on_done=done)

    def _strip(self) -> None:
        names = self._names()

        def work(job):
            targets = wardrive_tools._resolve_targets(self.app.paths, names)
            if not targets:
                job.log("! no wardrive CSV files")
                return 0, 0
            made = failed = 0
            for target in targets:
                path, message = wardrive_tools.strip_ble_file(
                    self.app.paths, target.name, log=self.app.log)
                job.log(("+ " if path else "! ") + message)
                if path:
                    made += 1
                else:
                    failed += 1
            job.progress(1.0, "done")
            return made, failed

        def done(job):
            result = job.result if isinstance(job.result, tuple) else (0, 0)
            made, failed = result
            self.app.toast(f"created {made} Wi-Fi copy · {failed} skipped")
            self._build()

        run_job_output(self.app, "Strip BLE rows", work,
                       self.breadcrumb, timeout=300, on_done=done)

    def _remove_ble_only(self) -> None:
        names = self._names()
        active = _active_name(self.app)

        def work(job):
            job.log("# scanning for BLE-only files")
            deleted, errors = wardrive_tools.delete_ble_only(
                self.app.paths, names, active_name=active, log=self.app.log)
            job.log(f"+ deleted {deleted} BLE-only file(s)")
            for error in errors:
                job.log("! " + error)
            job.progress(1.0, "done")
            return deleted, len(errors)

        def done(job):
            result = job.result if isinstance(job.result, tuple) else (0, 0)
            deleted, errors = result
            if deleted:
                self.app.toast(f"deleted {deleted} BLE-only file(s)")
            elif errors:
                self.app.toast("delete failed; see output")
            else:
                self.app.toast("no BLE-only files found")
            self._build()

        run_job_output(self.app, "Remove BLE-only files", work,
                       self.breadcrumb, timeout=300, on_done=done)

    def _retention(self) -> None:
        s = self.app.settings
        days = int(getattr(s, "wardrive_retention_days", 0) or 0)
        cap = int(getattr(s, "wardrive_storage_cap_mb", 0) or 0)
        if not days and not cap:
            self.app.toast("retention and storage cap are off")
            return
        self._confirm(
            "Apply wardrive retention",
            f"Run retention now?\n\nDelete uploaded CSVs older than {days} "
            f"day(s) (0=off) and keep total CSVs under {cap} MiB (0=off). "
            "Only files uploaded to all configured services are deleted. "
            "This cannot be undone.",
            "Clean", self._run_retention, danger=True)

    def _run_retention(self) -> None:
        active = _active_name(self.app)

        def work(job):
            result = wardrive.apply_retention(
                self.app.paths, self.app.settings, log=self.app.log,
                active_name=active)
            job.log(f"+ removed {len(result.get('deleted') or [])} file(s), "
                    f"freed {result.get('freed', 0) / (1024 * 1024):.1f} MB; "
                    f"remaining {result.get('remaining', 0) / (1024 * 1024):.1f} MB")
            job.progress(1.0, "done")
            return result

        def done(job):
            result = job.result if isinstance(job.result, dict) else {}
            deleted = len(result.get("deleted") or [])
            self.app.toast(
                f"retention removed {deleted} file(s) · freed "
                f"{result.get('freed', 0) / (1024 * 1024):.1f} MB")
            self._build()

        run_job_output(self.app, "Wardrive retention", work,
                       self.breadcrumb, timeout=300, on_done=done)
