"""KTOX app: start its WebUI, show the token URL and browse loot."""

from __future__ import annotations

from pathlib import Path

from ..hardware import ktox
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_output


def _size(value: int) -> str:
    value = max(0, int(value or 0))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f}{unit}" if unit == "B" else f"{value:.1f}{unit}"
        value /= 1024
    return str(value)


class KtoxScreen(ListScreen):
    title = "KTOX"
    breadcrumb = "Settings / KTOX"
    subtitle = "Network and purple-team suite by wickednull."

    def __init__(self, app):
        super().__init__(app)
        self.install = None

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        self.install = ktox.discover()
        if self.install is None:
            self.set_items([
                MenuItem("KTOX not installed", "download and install",
                         status="unavailable", icon="shield"),
                MenuItem("Install KTOX", "download + install suite",
                         status="available", icon="code", meta={"active": True}),
                MenuItem("Safety / radio", "authorized use only",
                         status="available", icon="help"),
                MenuItem("GitHub", "wickednull/KTOX_Pi",
                         status="available", icon="net"),
            ], keep=True)
            return
        running = ktox.webui_running()
        states = ktox.service_states()
        active = sum(1 for state in states.values() if state == "active")
        loot = ktox.loot_files(self.install)
        self.set_items([
            MenuItem("KTOX WebUI",
                     f"running · port {ktox.web_port()}" if running
                     else "stopped · select to start",
                     status="available",
                     icon="net", meta={"active": running}),
            MenuItem("WebUI address", ktox.primary_url(),
                     status="available", icon="net"),
            MenuItem("Service status", f"{active} active unit(s)",
                     status="available", icon="shield"),
            MenuItem("Modules", f"{len(ktox.MODULE_CATALOG)} entry points",
                     status="available", icon="code"),
            MenuItem("Loot", f"{len(loot)} file(s)",
                     status="available", icon="logs"),
            MenuItem("Install Apps shortcut", "adds KTOX to Apps",
                     status="available", icon="code"),
            MenuItem("Install / update", "GitHub source",
                     status="available", icon="code"),
            MenuItem("Safety / radio", "required reading",
                     status="available", icon="help"),
        ], keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "GitHub":
            self.app.push(TextScreen(self.app, "KTOX on GitHub", [
                "# KTOX / KTOx_Pi",
                "https://github.com/wickednull/KTOX_Pi",
                "",
                "MIT License · Copyright (c) 2026 wickednull",
                "",
                "A network penetration and purple-team",
                "suite for Kali ARM64. Cinder integrates",
                "its installed WebUI and services; the",
                "suite itself is not bundled.",
                "",
                "Cinder app by the Cinder project.",
            ], "Settings / KTOX / GitHub"))
        elif item.label == "Install KTOX":
            self._install()
        elif item.label == "Install Apps shortcut":
            _ok, message = ktox.install_app_shortcut()
            self.app.toast(message[:44])
            self._build()
        elif item.label == "Install / update":
            self.app.push(TextScreen(self.app, "Install KTOX",
                                     ktox.install_lines(),
                                     "Settings / KTOX / Install"))
        elif item.label == "Safety / radio":
            self.app.push(TextScreen(self.app, "KTOX safety",
                                     ktox.safety_lines(),
                                     "Settings / KTOX / Safety"))
        elif item.label == "Service status":
            self.app.push(TextScreen(self.app, "KTOX status",
                                     ktox.status_lines(self.install),
                                     "Settings / KTOX / Status"))
        elif item.label == "Modules":
            self.app.push(TextScreen(self.app, "KTOX modules",
                                     ktox.module_lines(),
                                     "Settings / KTOX / Modules"))
        elif item.label == "Loot":
            if self.install is not None:
                self.app.push(KtoxLootScreen(self.app, self.install))
        elif item.label == "WebUI address":
            self.app.push(TextScreen(self.app, "KTOX WebUI",
                                     self._webui_lines(),
                                     "Settings / KTOX / WebUI"))
        elif item.label == "KTOX WebUI":
            if ktox.webui_running():
                self._stop()
            else:
                self._start()

    def _webui_lines(self) -> list[str]:
        install = self.install
        if install is None:
            return ktox.install_lines()
        token = ktox.webui_token(install)
        lines = [
            "# KTOX WebUI",
            f"status   {'running' if ktox.webui_running() else 'stopped'}",
            "",
            "# open this URL",
            ktox.primary_url(),
            "",
            f"token    {token or 'set on first login'}",
            "",
            "KTOX has its own login/token page.",
            "Cinder's WebUI is a different page on",
            "port 8081. KTOX is port 8080.",
            "",
            "The KTOX WebUI includes the live LCD",
            "mirror and virtual gamepad, payload",
            "browser/IDE, loot and system panels.",
            "",
            "Use only on networks you are authorized",
            "to test. See Safety / radio.",
        ]
        if not ktox.webui_running():
            lines += ["", "Select KTOX WebUI to start it."]
        return lines

    def _install(self) -> None:
        self.app.require_active(
            "",
            "Download KTOX from GitHub and install its headless runtime on "
            "this device. This clones /root/KTOX_Pi, copies /root/KTOx, installs "
            "system packages and Python modules, writes KTOX services/tokens and "
            "adds the KTOX app to Apps. It needs network access and can take "
            "several minutes.",
            lambda: run_output(
                self.app, "Install KTOX",
                lambda job: ktox.install(job),
                "Settings / KTOX / Install", timeout=None),
            confirm_key="KTOX", confirm_label="Install",
        )

    def _start(self) -> None:
        install = self.install
        if install is None:
            self.app.toast("KTOX is not installed")
            return
        self.app.require_active(
            "",
            "Start the KTOX WebUI and device services. It exposes active "
            "network tools and runs outside Cinder's radio arbiter. Stop "
            "Cinder Recon/Attack Lab first.",
            lambda: run_output(
                self.app, "KTOX WebUI",
                lambda job: ktox.start_services(install, job),
                "Settings / KTOX / WebUI", timeout=90),
            confirm_key="KTOX", confirm_label="Start",
        )

    def _stop(self) -> None:
        self.app.confirm(
            "Stop KTOX",
            "Stop the KTOX WebUI, device server and any other KTOX units? "
            "Loot stays on disk.",
            "Stop", lambda: run_output(
                self.app, "Stop KTOX",
                lambda job: ktox.stop_services(job),
                "Settings / KTOX / Stop", timeout=60),
            danger=True,
        )


class KtoxLootScreen(ListScreen):
    title = "KTOX loot"
    breadcrumb = "Settings / KTOX / Loot"
    empty_text = "No KTOX loot files yet."

    def __init__(self, app, install: ktox.Install):
        super().__init__(app)
        self.install = install
        self.rows: list[dict] = []
        self.subtitle = str(install.loot)

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        self.rows = ktox.loot_files(self.install)
        items = []
        for row in self.rows:
            items.append(MenuItem(
                row["rel"], _size(row["size"]),
                status="available", icon="logs", data=row,
            ))
        self.set_items(items, keep=False)
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        row = item.data
        if not row:
            return
        path = Path(row["path"])
        text = ktox.read_loot(self.install, path)
        if text:
            lines = [f"# {row['rel']}", ""] + text.splitlines()
        else:
            lines = [
                f"# {row['rel']}",
                f"path   {path}",
                f"size   {_size(row['size'])}",
                "",
                "Binary or unsupported preview.",
                "Use KTOX's WebUI loot browser or SSH",
                "to download it.",
            ]
        self.app.push(TextScreen(self.app, row["name"], lines,
                                 "Settings / KTOX / Loot"))
