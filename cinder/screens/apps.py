"""Installed apps and the CardputerZero Store entry point."""

from __future__ import annotations

from ..hardware import apps, zerodesk
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_output


class AppsScreen(ListScreen):
    title = "Apps"
    breadcrumb = "Apps"
    subtitle = "Installed launcher apps and Store packages."

    def __init__(self, app):
        super().__init__(app)
        self.entries: list[apps.AppEntry] = []

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        self.entries = apps.installed_apps()
        counts: dict[str, int] = {}
        for app in self.entries:
            counts[app.category] = counts.get(app.category, 0) + 1
        self.subtitle = (f"{len(self.entries)} apps · "
                         + " · ".join(f"{name} {count}" for name, count in
                                      sorted(counts.items())[:3])) if self.entries else (
            "No installed apps found.")
        self.set_items([
            MenuItem(app.name, app.detail, status="available", data=app, icon="code")
            for app in self.entries
        ], keep=True)

    def hints(self):
        return [("up/down", "Move"), ("enter", "Open"), ("/", "Filter"),
                ("r", "Reload"), ("esc", "Back")]

    def on_activate(self, item: MenuItem) -> None:
        self.app.push(AppDetailScreen(self.app, item.data))


class AppDetailScreen(ListScreen):
    breadcrumb = "Apps / Detail"

    def __init__(self, app, entry: apps.AppEntry):
        super().__init__(app)
        self.entry = entry
        self.title = entry.name
        self.subtitle = entry.detail
        launch_ok = bool(apps.launch_argv(entry))
        self.set_items([
            MenuItem("Launch on device", "CINDER pauses", status="available",
                     enabled=launch_ok,
                     reason="no Exec command in the desktop entry", icon="power"),
            MenuItem("Open in ZeroDesk", "browser Apps window", status="available",
                     icon="net"),
            MenuItem("Open App Store", "install more apps", status="available",
                     icon="net"),
            MenuItem("App details", entry.desktop, status="available", icon="logs"),
            MenuItem("Launch log", "last app output", status="available",
                     icon="logs"),
        ], keep=False)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Launch on device":
            argv = apps.launch_argv(self.entry)
            if not argv:
                self.app.toast("this app has no launch command")
                return
            if not self.app.launch_fullscreen(
                    argv, self.entry.name, cwd=self.entry.path or None):
                self.app.toast("app did not start")
            return
        if item.label == "Open in ZeroDesk":
            self.app.push(TextScreen(self.app, "Open in ZeroDesk", [
                "# open this app",
                f"app       {self.entry.name}",
                f"address   {zerodesk.address()}/apps",
                "local     http://zerodesk.local/apps",
                "",
                "Open ZeroDesk in a phone or computer browser,",
                "choose Apps, then this app. ZeroDesk runs",
                "launcher apps in a browser window; CINDER keeps",
                "the device's own screen.",
            ], "Apps / ZeroDesk"))
        elif item.label == "Open App Store":
            from .store import StoreCatalogScreen
            self.app.push(StoreCatalogScreen(self.app))
        elif item.label == "Launch log":
            path = self.app.paths.logs / "apps.log"
            try:
                lines = path.read_text(
                    encoding="utf-8", errors="replace").splitlines()[-80:]
            except OSError:
                lines = ["No launch log yet."]
            self.app.push(TextScreen(self.app, "App launch log", lines,
                                     "Apps / Launch log"))
        elif item.label == "App details":
            self.app.push(TextScreen(self.app, self.entry.name, [
                "# app",
                f"name       {self.entry.name}",
                f"category   {self.entry.category}",
                f"source     {self.entry.source}",
                f"desktop    {self.entry.desktop}",
                f"exec       {self.entry.exec}",
                f"icon       {self.entry.icon or '-'}",
                "",
                "categories " + (", ".join(self.entry.categories) or "none"),
            ], "Apps / Details"))


class StoreScreen(ListScreen):
    title = "Store"
    breadcrumb = "Store"
    subtitle = "CardputerZero Store through ZeroDesk."

    def on_enter(self) -> None:
        if not self.app.sim:
            zerodesk.ensure_permissions()
            zerodesk.ensure_raspyjack_vfb()
        self._build()

    def _build(self) -> None:
        installed = zerodesk.installed()
        active = zerodesk.active() if installed else False
        apps_count = len(apps.installed_apps())
        items = [
            MenuItem("Open Store", f"{zerodesk.address()}/store" if installed
                     else "ZeroDesk not installed", status="available" if installed
                     else "unavailable", icon="net"),
            MenuItem("Scan sign-in QR", "one-time browser sign-in",
                     status="available" if installed else "unavailable",
                     enabled=installed, reason="ZeroDesk is not installed",
                     icon="wifi"),
            MenuItem("Installed apps", f"{apps_count} found", status="available",
                     icon="code"),
            MenuItem("Fix store permissions", "cache ownership", status="available",
                     icon="shield"),
            MenuItem("Repair package state", "dpkg + apt", status="available",
                     icon="logs"),
            MenuItem("Background installs",
                     "stop provisioning" if zerodesk.background_install_active()
                     else "idle", status="available", icon="power"),
            MenuItem("Stop app screen flicker",
                     "RaspyJack window running" if zerodesk.raspyjack_window_active()
                     else "clear", status="available", icon="shield"),
            MenuItem("ZeroDesk service", "active" if active else "stopped",
                     status="available" if installed else "unavailable", icon="power"),
            MenuItem("How installs work", "browser + apt", status="available",
                     icon="help"),
        ]
        self.set_items(items, keep=True)

    def _stop_background(self) -> None:
        ok, message = zerodesk.stop_background_installs()
        self.app.toast(message)
        self.refresh()

    def _repair(self) -> None:
        run_output(self.app, "Repair packages",
                   lambda job: (_repair_job(job)), "Store / Repair", timeout=360)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Open Store":
            self.app.push(TextScreen(self.app, "CardputerZero Store", [
                "# Store",
                f"address   {zerodesk.address()}/store",
                "local     http://zerodesk.local/store",
                "",
                "Open that address in a phone or computer",
                "browser, sign in, then install apps.",
                "",
                "The App Store UI is a browser app. CINDER",
                "keeps the device's own 320x170 screen.",
            ], "Store / Address"))
        elif item.label == "Scan sign-in QR":
            from .zerodesk import ZeroDeskScreen
            self.app.push(ZeroDeskScreen(self.app))
        elif item.label == "Installed apps":
            self.app.push(AppsScreen(self.app))
        elif item.label == "Fix store permissions":
            ok, message = zerodesk.ensure_permissions()
            self.app.toast(message)
        elif item.label == "Repair package state":
            self.app.confirm(
                "Repair packages",
                "Run dpkg --configure -a and apt-get -f install? This waits for "
                "any background install to finish first.", "Repair", self._repair,
                danger=True)
        elif item.label == "Stop app screen flicker":
            ok, message = zerodesk.stop_raspyjack_windows()
            self.app.toast(message)
            self.refresh()
        elif item.label == "Background installs":
            if zerodesk.background_install_active():
                self.app.confirm(
                    "Stop background installs",
                    "RaspyJack provisioning is holding the package lock. Stop it "
                    "so Store installs can run? It can be started again later.",
                    "Stop", self._stop_background, danger=True)
            else:
                self.app.toast("no background install running")
        elif item.label == "ZeroDesk service":
            self.app.push(TextScreen(self.app, "ZeroDesk service",
                                     zerodesk.status_lines(), "Store / Service"))
        elif item.label == "How installs work":
            self.app.push(TextScreen(self.app, "Store installs", [
                "# how installs work",
                "ZeroDesk downloads the package, checks it",
                "against the Store checksum, then installs it",
                "with apt/dpkg through sudo.",
                "",
                "If install says permission denied, run",
                "Fix store permissions here. It restores",
                "/home/kali/.cache to the kali user, which",
                "is where ZeroDesk stages packages.",
                "",
                "Installed apps appear in the Apps module",
                "and in ZeroDesk's Apps window.",
            ], "Store / Help"))


def _repair_job(job) -> int:
    ok = zerodesk.repair_packages(job)
    job.log("+ package state repaired" if ok else "!package repair incomplete")
    job.progress(1.0, "done")
    return 0 if ok else 1
