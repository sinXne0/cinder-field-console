"""Encrypted loot vault screen."""

from __future__ import annotations

from ..hardware import loot, vault
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_job_output


class VaultScreen(ListScreen):
    title = "Encrypted vault"
    breadcrumb = "System / Vault"
    subtitle = "Authenticated OpenSSL AES-256 storage for loot files."
    key_hints = (("enter", "Unlock/Lock"), ("d", "Delete"), ("r", "Refresh"),
                 ("esc", "Back"))

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        items = [
            MenuItem("Lock a loot file", "encrypt into vault, remove original",
                     status="available", icon="shield"),
            MenuItem("Vault status", "OpenSSL availability + count",
                     status="verified" if vault.available() else "unavailable",
                     icon="shield"),
        ]
        for row in vault.entries(self.app.paths):
            items.append(MenuItem(
                row["name"], f"{row['size']} B · {row['rel']}",
                status="available", icon="logs", data=row))
        if len(items) == 2:
            items.append(MenuItem("Vault is empty", "lock a loot file to start",
                                  status="unavailable", enabled=False,
                                  icon="shield"))
        self.set_items(items, keep=False)
        self.app.invalidate()

    def on_key(self, event) -> bool:
        if event.key == "d":
            item = self.menu.selected
            if item is not None and isinstance(item.data, dict):
                self._delete(item.data)
            return True
        return super().on_key(event)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Lock a loot file":
            if not vault.available():
                self.app.toast("openssl is not installed")
                return
            files = loot.files(self.app.paths)
            if not files:
                self.app.toast("no loot files to lock")
                return
            self.app.push(VaultLootPicker(self.app, self, files))
        elif item.label == "Vault status":
            self.app.push(TextScreen(self.app, "Vault status", [
                "# encrypted vault",
                f"openssl   {'present' if vault.available() else 'missing'}",
                f"entries   {len(vault.entries(self.app.paths))}",
                "",
                "Files use AES-256-CBC + PBKDF2 (200000",
                "iterations) plus an HMAC-SHA256 integrity check",
                "through the system openssl binary. The passphrase",
                "is never stored. Wrong passphrases and corrupt",
                "files fail before any data is overwritten.",
            ], self.breadcrumb))
        elif isinstance(item.data, dict):
            self.app.prompt("Unlock vault", f"Passphrase for {item.data['name']}",
                            "", lambda text: self._unlock(item.data, text),
                            secret=True, max_len=128)

    def _unlock(self, row: dict, passphrase: str) -> None:
        def work(job):
            target, message = vault.unlock_entry(
                self.app.paths, row["id"], passphrase)
            job.log(("+ " if target else "! ") + message)
            job.progress(1.0, "done" if target else "failed")
            return target, message

        def done(job):
            if job.error:
                self.app.toast("unlock failed: " + job.error[:44])
                return
            result = job.result or (None, "")
            message = (result[1] if isinstance(result, tuple)
                       and len(result) > 1 else "")
            self.app.toast(str(message)[:64])
            self.refresh()

        run_job_output(self.app, "Unlock vault entry", work, self.breadcrumb,
                       timeout=90, on_done=done)

    def _delete(self, row: dict) -> None:
        def do():
            root = vault.vault_dir(self.app.paths)
            for suffix in (".vault", ".json"):
                try:
                    (root / (row["id"] + suffix)).unlink()
                except OSError:
                    pass
            self.app.toast("vault entry deleted")
            self.refresh()

        self.app.confirm("Delete vault entry",
                         f"Delete encrypted vault entry {row['name']}? "
                         "This cannot be undone (unless you have a backup).",
                         "Delete", do, danger=True)


class VaultLootPicker(ListScreen):
    title = "Lock loot file"
    breadcrumb = "System / Vault / Lock"

    def __init__(self, app, parent, files):
        super().__init__(app)
        self.parent = parent
        items = [MenuItem(row.rel, f"{row.size} B · {row.path.name}",
                          status="available", icon=row.icon, data=row.path)
                 for row in files[:120]]
        self.set_items(items, keep=False)

    def on_activate(self, item: MenuItem) -> None:
        path = item.data
        try:
            rel = path.relative_to(loot.root(self.app.paths)).as_posix()
        except (ValueError, OSError):
            self.app.toast("invalid loot file")
            return
        self.app.prompt("Vault passphrase",
                        f"Passphrase to encrypt {rel} (not stored)",
                        "", lambda text: self._lock(rel, text),
                        secret=True, max_len=128)

    def _lock(self, rel: str, passphrase: str) -> None:
        def work(job):
            target, message = vault.lock_loot_file(
                self.app.paths, rel, passphrase)
            job.log(("+ " if target else "! ") + message)
            job.progress(1.0, "done" if target else "failed")
            return target, message

        holder = {}

        def done(job):
            if job.error:
                self.app.toast("lock failed: " + job.error[:46])
                return
            result = job.result or (None, "")
            target, message = (result if isinstance(result, tuple)
                               else (result, ""))
            self.app.toast(str(message)[:64])
            if target is not None:
                output = holder.get("screen")
                if output is not None and self.app.screen is output:
                    self.app.pop()
                if self.app.screen is self:
                    self.app.pop()
                self.parent.refresh()

        holder["screen"] = run_job_output(
            self.app, "Lock loot file", work, self.breadcrumb,
            timeout=120, on_done=done)
