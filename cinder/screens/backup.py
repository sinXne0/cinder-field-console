"""Config backup export / restore screen (secrets excluded)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from ..hardware import backup
from ..ui.widgets import MenuItem
from .base import ListScreen
from .run import run_job_output


class BackupScreen(ListScreen):
    title = "Config backups"
    breadcrumb = "System / Config backups"
    subtitle = "Export/restore settings, baselines, themes and mission metadata."
    key_hints = (("enter", "Action"), ("r", "Refresh"), ("esc", "Back"))

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        items = [
            MenuItem("Export config backup",
                     "ZIP without secrets (password hash cleared)",
                     status="available", icon="logs"),
            MenuItem("Import from path…", "restore a backup ZIP on this device",
                     status="available", icon="code"),
        ]
        rows = self._backups()
        for path, info in rows[:60]:
            secret_note = ("includes secrets" if info.get("includes_secrets")
                           else "no secrets")
            items.append(MenuItem(
                path.name,
                f"{path.stat().st_size} B · {secret_note}",
                status="available", icon="logs", data=path))
        if not rows:
            items.append(MenuItem("No backup files yet",
                                  "export a backup or copy a ZIP into loot/backups",
                                  status="unavailable", enabled=False,
                                  icon="logs"))
        self.set_items(items, keep=False)
        self.app.invalidate()

    @staticmethod
    def _info(path: Path) -> dict:
        try:
            with zipfile.ZipFile(path) as archive:
                raw = json.loads(archive.read("manifest.json").decode())
                return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            return {}

    def _backups(self) -> list[tuple[Path, dict]]:
        roots = [backup.backups_dir(self.app.paths),
                 Path(self.app.paths.cache) / "import",
                 Path(self.app.paths.data) / "loot" / "import"]
        seen: set[Path] = set()
        rows: list[tuple[Path, dict]] = []
        for root in roots:
            if not root.is_dir():
                continue
            for path in sorted(root.glob("*.zip"), key=lambda p: p.name,
                               reverse=True):
                resolved = path.resolve()
                if resolved in seen or not path.is_file():
                    continue
                seen.add(resolved)
                rows.append((path, self._info(path)))
        rows.sort(key=lambda row: (row[0].stat().st_mtime if row[0].exists()
                                   else 0.0), reverse=True)
        return rows

    def on_activate(self, item: MenuItem) -> None:
        label = item.label
        if label == "Export config backup":
            self._export()
        elif label == "Import from path…":
            self.app.prompt("Import backup", "Path to a Cinder backup ZIP",
                            "", self._import_path, max_len=240)
        elif isinstance(item.data, Path):
            self._confirm_restore(item.data)
        elif label == "No backup files yet":
            self.refresh()

    def _export(self) -> None:
        def work(job):
            job.log("# exporting config backup (secrets excluded)")
            try:
                path, count = backup.export_backup(self.app.paths)
            except (OSError, ValueError) as exc:
                job.log("!" + str(exc))
                job.progress(1.0, "failed")
                return None
            job.log(f"+ wrote {path} ({count} items)")
            self.app.log.event("backup", "export", ok=True, file=path.name,
                               items=count)
            job.progress(1.0, "done")
            return path

        def done(job):
            path = job.result
            if path is not None:
                self.app.toast(f"saved {path.name}"[:64])
                self.refresh()
            else:
                self.app.toast("backup failed")

        run_job_output(self.app, "Export config", work, self.breadcrumb,
                       timeout=30, on_done=done)

    def _import_path(self, text: str) -> None:
        value = str(text or "").strip()
        if not value:
            self.app.toast("no path entered")
            return
        path = Path(value).expanduser()
        if not path.is_file():
            self.app.toast("backup file not found")
            return
        self._confirm_restore(path)

    def _confirm_restore(self, path: Path) -> None:
        info = self._info(path)
        if not info:
            self.app.toast("not a valid backup ZIP")
            return
        secret_note = ("includes saved API keys" if info.get("includes_secrets")
                       else "secrets excluded")
        self.app.confirm(
            "Restore config backup",
            f"Restore {path.name}?\n\n{secret_note}. Settings, scope, "
            "baselines, themes and mission metadata are replaced; loot files "
            "are not touched. Current settings are overwritten.",
            "Restore", lambda: self._restore(path), danger=True,
            confirm_key="RESTORE")

    def _restore(self, path: Path) -> None:
        def work(job):
            job.log(f"# restoring {path.name}")
            ok, message = backup.import_backup(self.app.paths, path,
                                               app=self.app)
            job.log(("+ " if ok else "! ") + message)
            self.app.log.event("backup", "import", ok=ok, file=path.name,
                               detail=message[:160])
            job.progress(1.0, "done" if ok else "failed")
            return ok, message

        def done(job):
            if job.error:
                self.app.toast("restore failed: " + str(job.error)[:48])
                return
            result = job.result
            if result is None:
                self.app.toast("restore failed")
                return
            ok = bool(result[0]) if isinstance(result, tuple) else bool(result)
            message = result[1] if isinstance(result, tuple) else "restored"
            self.app.toast(str(message)[:64])
            if ok:
                self.refresh()

        run_job_output(self.app, "Restore config", work, self.breadcrumb,
                       timeout=45, on_done=done)
