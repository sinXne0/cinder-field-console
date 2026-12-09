"""Cinder BlueKey: Bluetooth HID keyboard pairing and DuckyScript injection."""

from __future__ import annotations

from pathlib import Path

from ..hardware import badusb, bluekey
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_output

_HELP = [
    "# Cinder BlueKey",
    "BlueKey turns the CardputerZero into a",
    "Bluetooth Classic HID keyboard.",
    "",
    "# Pair",
    "1. Start BlueKey.",
    "2. Open Bluetooth settings on the host.",
    "3. Pair 'CINDER BlueKey'.",
    "4. The status changes to connected.",
    "",
    "# Inject",
    "Run a DuckyScript from the built-in",
    "BadUSB library over Bluetooth. STRING,",
    "STRINGLN, DELAY, DEFAULT_DELAY, key",
    "combos and REPEAT are supported.",
    "",
    "# Notes",
    "BlueKey stops bluetoothd while active, so",
    "Cinder's Bluetooth recon is unavailable.",
    "Stopping BlueKey restores the service.",
    "The host must confirm pairing. This is not",
    "a silent or unattended attack.",
    "",
    "# Safety",
    "Only type on systems you own or have",
    "written authorization to test.",
]

_ETHICS = (
    "Start a Bluetooth HID keyboard and make this device pairable?\n\n"
    "Cinder stops bluetoothd, advertises 'CINDER BlueKey', and can inject "
    "keystrokes into a paired host. The host must confirm the pairing.\n\n"
    "Use only on systems you own or have written authorization to test."
)


class BlueKeyScreen(ListScreen):
    title = "Cinder BlueKey"
    breadcrumb = "Tools / BlueKey"
    subtitle = "Bluetooth HID keyboard: pair a host, then inject DuckyScript."
    key_hints = (("up/down", "Move"), ("enter", "Select"),
                 ("r", "Refresh"), ("esc", "Back"))

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        status, detail = bluekey.capability()
        session = bluekey.session()
        state = session.state if session.running else "idle"
        host = session.host or "not connected"
        if state == "connected":
            self.subtitle = f"Connected to {host}. Run a script or test typing."
        elif state == "advertising":
            self.subtitle = "Advertising as CINDER BlueKey. Pair from the host."
        else:
            self.subtitle = detail
        items = [
            MenuItem("Status", state if state != "idle" else "idle",
                     status="available" if session.running else "unverified",
                     icon="bt"),
            MenuItem("Start BlueKey", "advertise + wait for pairing",
                     status=status, enabled=status == "ready" and not session.running,
                     reason=detail if status != "ready" else "already running",
                     icon="power", meta={"active": True}),
            MenuItem("Stop BlueKey", "restore bluetoothd",
                     status="available" if session.running else "unavailable",
                     enabled=session.running, reason="not running", icon="power"),
            MenuItem("Run DuckyScript", "keystrokes over Bluetooth",
                     status="available" if state == "connected" else "unavailable",
                     enabled=state == "connected",
                     reason="pair a host first", icon="code", meta={"active": True}),
            MenuItem("Test typing", "send a harmless string",
                     status="available" if state == "connected" else "unavailable",
                     enabled=state == "connected",
                     reason="pair a host first", icon="ir", meta={"active": True}),
            MenuItem("Command runner", "open a shell and type a command",
                     status="available" if state == "connected" else "unavailable",
                     enabled=state == "connected",
                     reason="pair a host first", icon="code", meta={"active": True}),
            MenuItem("Host", host, status="available" if host != "not connected"
                     else "unverified", icon="bt"),
            MenuItem("How it works", "pairing + injection", status="available",
                     icon="help"),
        ]
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        session = bluekey.session()
        if item.label == "Start BlueKey":
            self.app.require_active(
                "", _ETHICS, self._start, confirm_key="BLUEKEY",
                confirm_label="Start BlueKey")
        elif item.label == "Stop BlueKey":
            bluekey.stop()
            self.app.toast("BlueKey stopped")
            self.refresh()
        elif item.label == "Run DuckyScript":
            self.app.push(BlueKeyScriptsScreen(self.app))
        elif item.label == "Test typing":
            self.app.prompt("BlueKey test", "Text to type", "echo cinder",
                            self._test, max_len=80)
        elif item.label == "Command runner":
            self.app.push(BlueKeyCommandTargetsScreen(self.app))
        elif item.label == "Status":
            lines = [
                "# BlueKey status",
                f"state   {session.state}",
                f"host    {session.host or 'none'}",
                f"error   {session.error or 'none'}",
            ]
            self.app.push(TextScreen(self.app, "BlueKey status", lines,
                                     "Tools / BlueKey"))
        elif item.label == "How it works":
            self.app.push(TextScreen(self.app, "BlueKey help", _HELP,
                                     "Tools / BlueKey / Help"))

    def _start(self) -> None:
        if self.app.radio_sim:
            self.app.toast("virtual device: Bluetooth HID disabled")
            return

        def work(job):
            bluekey.start(job)
            job.progress(1.0, "advertising")
            self.app.log.event("bluekey", "start")
            return 0

        self.start("BlueKey start", work, on_done=self._started, timeout=30)

    def _started(self, _result) -> None:
        self.app.toast("BlueKey advertising; pair from the host")
        self.refresh()

    def _test(self, text: str) -> None:
        if not text.strip():
            return

        def work(job):
            bluekey.test_typing(text, job)
            return 0

        run_output(self.app, "BlueKey test", work, "Tools / BlueKey", timeout=30)


class BlueKeyScriptsScreen(ListScreen):
    title = "BlueKey scripts"
    breadcrumb = "Tools / BlueKey / Scripts"
    empty_text = "No DuckyScript files. Add one under Payloads → BadUSB."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        items = []
        for path, builtin, category in badusb.script_entries(self.app.paths):
            items.append(MenuItem(
                path.stem,
                f"{badusb.category_label(category)} · "
                f"{'example' if builtin else 'user'}",
                status="available", icon="code", data=path,
            ))
        self.set_items(items, keep=False)

    def on_activate(self, item: MenuItem) -> None:
        path = item.data
        if not isinstance(path, Path):
            return
        if not bluekey.session().host:
            self.app.toast("pair a host first")
            return
        self.app.require_active(
            "", f"Type '{path.name}' over the paired Bluetooth HID keyboard?",
            lambda: self._run(path), confirm_key="TYPE",
            confirm_label="Inject")

    def _run(self, path: Path) -> None:
        def work(job):
            code = bluekey.run_script(path, self.app.paths, job)
            self.app.log.event("bluekey", "script", script=path.name, code=code)
            return code

        run_output(self.app, f"BlueKey: {path.stem}", work,
                   "Tools / BlueKey", timeout=120)


class BlueKeyCommandTargetsScreen(ListScreen):
    title = "BlueKey command"
    breadcrumb = "Tools / BlueKey / Command"
    subtitle = "Open a shell on the paired host and type a command."

    def on_enter(self) -> None:
        items = [
            MenuItem(label, key, status="available", icon="code", data=key)
            for key, label in bluekey.COMMAND_TARGETS.items()
        ]
        self.set_items(items, keep=False)

    def refresh(self) -> None:
        self.on_enter()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        target = str(item.data or "generic")
        self.app.prompt("BlueKey command", "Command to type", "",
                        lambda text: self._confirm(text, target), max_len=220)

    def _confirm(self, text: str, target: str) -> None:
        command = text.strip()
        if not command:
            return
        if not bluekey.session().host:
            self.app.toast("pair a host first")
            return
        self.app.require_active(
            "", f"Type this command on the paired host?\n\n{command}",
            lambda: self._run(command, target), confirm_key="TYPE",
            confirm_label="Type command")

    def _run(self, command: str, target: str) -> None:
        def work(job):
            bluekey.launch_command(command, target, job)
            self.app.log.event("bluekey", "command", target=target)
            return 0

        run_output(self.app, "BlueKey command", work, "Tools / BlueKey",
                   timeout=40)
