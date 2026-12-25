"""BadUSB / DuckyScript browser and runner."""

from __future__ import annotations

import shutil
from pathlib import Path

from ..hardware import badusb, ducky_upload
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .dialogs import EditorScreen
from .run import run_output

TEMPLATE = """REM CINDER DuckyScript
DELAY 1000
STRING hello from CINDER
ENTER
"""


class BadUSBScreen(ListScreen):
    title = "BadUSB / Ducky"
    breadcrumb = "Payloads / BadUSB"
    subtitle = "Right USB-C in SLAVE mode. CPython DuckyScript interpreter."

    def on_enter(self) -> None:
        # The LAN upload page is started only by an explicit Browser upload
        # action; opening this screen never exposes a server.
        self.refresh()

    def refresh(self) -> None:
        categories = badusb.script_categories(self.app.paths)
        state = "active" if badusb.gadget_active() else "idle"
        upload = (f"running :{ducky_upload.active_port()}"
                  if ducky_upload.running() else "start :8081")
        items = [
            MenuItem("HID gadget", f"{state} / {badusb.udc_state()}",
                     status="available" if state == "active" else "unverified",
                     icon="usb"),
            MenuItem("Browser upload", upload, status="available", icon="net"),
            MenuItem("Copy example scripts", "to user folder", status="available",
                     icon="logs"),
            MenuItem("Disable HID gadget", "return to host", status="available",
                     icon="power"),
        ]
        if ducky_upload.running():
            items.insert(2, MenuItem(
                "Stop upload page", f"close :{ducky_upload.active_port()}",
                status="available", icon="power"))
        for category, count in categories:
            items.append(MenuItem(badusb.category_label(category),
                                  f"{count} scripts", status="available",
                                  icon="code", data={"category": category}))
        if not categories:
            items.append(MenuItem("No .duck scripts", "copy examples or import",
                                  status="unavailable", icon="code"))
        self.set_items(items, keep=False)

    def hints(self):
        return [("up/down", "Move"), ("enter", "Open"), ("n", "New"),
                ("i", "Import"), ("r", "Reload")]

    def on_key(self, event) -> bool:
        if event.key == "n" and not event.ctrl:
            self.app.prompt("New Ducky script", "File name", "test.duck", self._new)
            return True
        if event.key == "i":
            self.app.prompt("Import Ducky script", "Path to .duck / .txt", "", self._import)
            return True
        return super().on_key(event)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "HID gadget":
            self.app.push(TextScreen(self.app, "BadUSB / HID", [
                "# USB HID gadget",
                f"udc state  {badusb.udc_state()}",
                f"device     {badusb.HID_DEV}",
                f"active     {badusb.gadget_active()}",
                "",
                "1. Move the small switch above the left USB-A",
                "   port UP/TOP (DEVICE mode).",
                "2. Plug the target into the RIGHT USB-C port",
                "   with a data cable.",
                "3. Run a DuckyScript; CINDER enables the HID gadget.",
                "",
                "The left USB-C and USB-A are host-only. In device",
                "mode the hub, Ethernet and external Wi-Fi adapter",
                "are unavailable; onboard Wi-Fi keeps working.",
                "",
                "CINDER runs CPython. CircuitPython and usb_hid are",
                "not installed; .duck scripts are plain text.",
            ], "Payloads / BadUSB"))
        elif item.label == "Browser upload":
            if not ducky_upload.running():
                try:
                    url = ducky_upload.start(self.app.paths)
                except OSError as exc:
                    self.app.toast(f"upload page failed: {exc}")
                    return
                logged = str(url).split("?", 1)[0]
                self.app.log.event("badusb", "upload-page",
                                   url=logged + "?token=…")
            else:
                url = ducky_upload.page_url()
            self.app.push(TextScreen(self.app, "Ducky Upload", [
                "# browser upload",
                f"URL      {url}",
                f"folder   {badusb.script_dir(self.app.paths)}",
                "",
                "Open the URL on a phone or computer on the same Wi-Fi.",
                "Drag .duck or .txt files onto the page. They are stored,",
                "not executed automatically. Press r after uploading.",
                "",
                "The page listens on the LAN while enabled. Choose",
                "Stop upload page to close it.",
            ], "Payloads / BadUSB"))
            self.refresh()
        elif item.label == "Stop upload page":
            ducky_upload.stop()
            self.app.toast("upload page stopped")
            self.refresh()
        elif item.label == "Copy example scripts":
            copied = badusb.copy_examples(self.app.paths)
            self.app.toast(f"copied {copied} example scripts")
            self.refresh()
        elif item.label == "Disable HID gadget":
            badusb.teardown_gadget()
            self.app.toast("HID gadget disabled")
            self.refresh()
        elif isinstance(item.data, dict) and item.data.get("category"):
            self.app.push(BadUSBCategoryScreen(self.app, str(item.data["category"])))

    def _new(self, name: str) -> None:
        name = name.strip() or "test.duck"
        if not name.lower().endswith((".duck", ".txt")):
            name += ".duck"
        path = badusb.user_script_dir(self.app.paths) / Path(name).name
        if path.exists():
            self.app.toast("script already exists")
            return
        try:
            path.write_text(TEMPLATE, encoding="utf-8")
        except OSError as exc:
            self.app.toast(str(exc))
            return
        self.app.toast(f"created {path.name}")
        self.refresh()
        self.app.push(BadUSBScriptScreen(self.app, path, False))

    def _import(self, source: str) -> None:
        src = Path(source).expanduser()
        if not src.is_file() or src.suffix.lower() not in badusb.SCRIPT_SUFFIXES:
            self.app.toast("need an existing .duck or .txt file")
            return
        dest = badusb.user_script_dir(self.app.paths) / src.name
        if dest.exists():
            self.app.toast("script already exists")
            return
        try:
            shutil.copy2(src, dest)
        except OSError as exc:
            self.app.toast(str(exc))
            return
        self.app.toast(f"imported {dest.name}")
        self.refresh()


class BadUSBCategoryScreen(ListScreen):
    breadcrumb = "Payloads / BadUSB"

    def __init__(self, app, category: str):
        super().__init__(app)
        self.category = category
        self.title = f"BadUSB: {badusb.category_label(category)}"

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        items = []
        for path, builtin in badusb.scripts_in_category(self.app.paths, self.category):
            items.append(MenuItem(
                path.stem, "official example" if builtin else "user copy",
                status="available", icon="code", data=(path, builtin),
            ))
        if not items:
            items.append(MenuItem("No scripts in this category", "import or copy examples",
                                  status="unavailable", icon="code"))
        self.set_items(items, keep=False)

    def on_activate(self, item: MenuItem) -> None:
        if isinstance(item.data, tuple):
            path, builtin = item.data
            self.app.push(BadUSBScriptScreen(self.app, path, builtin))


class BadUSBScriptScreen(ListScreen):
    breadcrumb = "Payloads / BadUSB"

    def __init__(self, app, path: Path, builtin: bool):
        super().__init__(app)
        self.path = path
        self.builtin = builtin
        self.title = path.stem
        self.subtitle = "example script (read-only)" if builtin else "user script"

    def on_enter(self) -> None:
        self._build()

    def _build(self) -> None:
        items = [
            MenuItem("Run", "inject keystrokes", status="available", icon="power",
                     meta={"active": True}),
            MenuItem("Dry run", "parse only", status="available", icon="shield"),
            MenuItem("Inspect", "view script", status="available", icon="logs"),
            MenuItem("Edit", "user script" if not self.builtin else "example",
                     status="available" if not self.builtin else "unavailable",
                     icon="code", enabled=not self.builtin,
                     reason="example scripts are read-only"),
            MenuItem("Delete", "user script" if not self.builtin else "example",
                     status="available" if not self.builtin else "unavailable",
                     icon="delete", enabled=not self.builtin,
                     reason="example scripts cannot be deleted"),
        ]
        self.set_items(items, keep=False)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Run":
            self.app.require_active(
                "",
                f"Run BadUSB DuckyScript '{self.path.name}' on the target "
                "connected to the right USB-C port?\n\n"
                "This types arbitrary keystrokes on the target. Use only on "
                "systems you own or have written authorization to test.",
                lambda: self._execute(False),
            )
        elif item.label == "Dry run":
            self._execute(True)
        elif item.label == "Inspect":
            try:
                lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError as exc:
                lines = ["!" + str(exc)]
            self.app.push(TextScreen(self.app, f"Inspect: {self.path.name}", lines,
                                     "Payloads / BadUSB"))
        elif item.label == "Edit":
            self._edit()
        elif item.label == "Delete":
            self.app.confirm("Delete script", f"Delete {self.path.name}?", "Delete",
                             self._delete, danger=True, confirm_key=self.path.stem)

    def _execute(self, dry_run: bool) -> None:
        script = self.path
        self.app.log.event("badusb", "start", script=script.name, dry_run=dry_run)

        def work(job):
            code = badusb.run_script(script, self.app.paths, job, dry_run=dry_run)
            if code == 0:
                self.app.toast("DUCKYSCRIPT COMPLETE")
            elif job.cancel_event.is_set():
                self.app.toast("BADUSB CANCELLED")
            else:
                self.app.toast("BADUSB FAILED")
            self.app.log.event("badusb", "finish", script=script.name,
                               code=code, dry_run=dry_run)
            return code

        run_output(self.app, f"BadUSB: {script.name}", work, "Payloads / BadUSB",
                   timeout=60)

    def _edit(self) -> None:
        try:
            text = self.path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            self.app.toast(str(exc))
            return

        def save(value: str) -> bool:
            try:
                self.path.write_text(value, encoding="utf-8")
                self.app.log.event("badusb", "edit", script=self.path.name)
                self.app.toast("saved")
                return True
            except OSError as exc:
                self.app.toast(str(exc))
                return False

        self.app.push(EditorScreen(self.app, f"Edit {self.path.name}", text, save,
                                   "Payloads / BadUSB", note="Ctrl+S saves"))

    def _delete(self) -> None:
        try:
            self.path.unlink()
            self.app.log.event("badusb", "delete", script=self.path.name)
            self.app.toast("deleted")
        except OSError as exc:
            self.app.toast(str(exc))
        self.app.back()
