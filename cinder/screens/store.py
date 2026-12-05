"""Native CardputerZero Store browser on the device screen."""

from __future__ import annotations

from ..hardware import store, zerodesk
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .dialogs import OutputScreen
from .run import run_output


class StoreCatalogScreen(ListScreen):
    title = "Store"
    breadcrumb = "Store"
    subtitle = "CardputerZero Store · native catalog"
    empty_text = "No Store apps found."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        if self.app.sim:
            self._loaded(store.sim_catalog())
            return
        if not zerodesk.installed():
            self.error = "ZeroDesk is not installed"
            return
        self.start("Store catalog",
                   lambda job: store.CLIENT.catalog(job),
                   self._loaded, timeout=150)

    def _loaded(self, apps) -> None:
        if not apps:
            self.error = "Store catalog unavailable"
            return
        rows = sorted(apps, key=lambda app: (
            not bool(app.get("update")),
            not bool(app.get("installed")),
            str(app.get("title", "")).lower(),
        ))
        items = [
            MenuItem(app["title"], store.app_detail(app), status="available",
                     icon="code", data=app)
            for app in rows
        ]
        items.append(MenuItem("Store tools", "service, QR, repair",
                              status="available", icon="settings",
                              data={"tools": True}))
        self.subtitle = f"{len(rows)} apps · install / update"
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        data = item.data
        if isinstance(data, dict) and data.get("tools"):
            from .apps import StoreScreen
            self.app.push(StoreScreen(self.app))
            return
        if isinstance(data, dict):
            self.app.push(StoreAppScreen(self.app, data))


class StoreAppScreen(ListScreen):
    breadcrumb = "Store / App"

    def __init__(self, app, entry: dict):
        super().__init__(app)
        self.entry = entry
        self.title = entry.get("title", "Store app")
        self.subtitle = entry.get("summary", "")[:78]
        self._build()

    def _build(self) -> None:
        installed = bool(self.entry.get("installed"))
        update = bool(self.entry.get("update"))
        install_label = "Update" if update else ("Reinstall" if installed else "Install")
        items = [
            MenuItem(install_label, "download + apt install", status="available",
                     icon="power"),
            MenuItem("Uninstall", "apt remove" if installed else "not installed",
                     status="available" if installed else "unavailable",
                     enabled=installed, reason="not installed", icon="delete"),
            MenuItem("App details", "version, package, author", status="available",
                     icon="logs"),
            MenuItem("Store tools", "service, QR, repair", status="available",
                     icon="settings"),
        ]
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label in ("Install", "Update", "Reinstall"):
            self._install()
        elif item.label == "Uninstall":
            self._uninstall()
        elif item.label == "App details":
            self._details()
        elif item.label == "Store tools":
            from .apps import StoreScreen
            self.app.push(StoreScreen(self.app))

    def _install(self) -> None:
        title = self.entry.get("title", "app")
        self.app.confirm(
            f"Install {title}",
            f"{title} {self.entry.get('version', '')}\n"
            f"{store.size_text(self.entry.get('size'))}\n\n"
            "ZeroDesk downloads and checks the package, then installs it with "
            "apt/dpkg. This can take several minutes.",
            "Install", self._start_install, danger=True)

    def _start_install(self) -> None:
        entry = self.entry
        screen = OutputScreen(self.app, f"Install {entry.get('title', 'app')}",
                              "Store / Install")
        self.app.push(screen)
        screen.running = True
        screen.job = self.app.start_job(
            f"store-{entry.get('id', 'app')}",
            lambda job: store.CLIENT.install(job, str(entry.get("id", ""))),
            timeout=1260)
        self.app.toast("Store install running")

    def _uninstall(self) -> None:
        package = str(self.entry.get("package", ""))
        title = self.entry.get("title", package)
        if not package:
            self.app.toast("No package name")
            return

        def do() -> None:
            run_output(
                self.app, f"Remove {title}",
                lambda job: store.CLIENT.uninstall(job, package),
                "Store / Uninstall", timeout=185)

        self.app.confirm(
            f"Uninstall {title}",
            f"Remove package {package} with apt?\n\n"
            "App data under /home/kali is not removed.",
            "Remove", do, danger=True, confirm_key=package)

    def _details(self) -> None:
        e = self.entry
        lines = [
            f"# {e.get('title', '?')}",
            f"package    {e.get('package', '-')}",
            f"version    {e.get('version', '-')}",
            f"installed  {e.get('installed') or '-'}",
            f"update     {'yes' if e.get('update') else 'no'}",
            f"size       {store.size_text(e.get('size')) or '-'}",
            f"author     {e.get('author') or '-'}",
            f"license    {e.get('license') or '-'}",
            "",
            str(e.get("description") or e.get("summary") or ""),
        ]
        self.app.push(TextScreen(self.app, e.get("title", "Store app"), lines,
                                 "Store / Details"))
