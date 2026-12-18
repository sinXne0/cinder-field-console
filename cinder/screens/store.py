"""Native CardputerZero Store browser on the device screen."""

from __future__ import annotations

from .. import theme
from ..hardware import appstore, store, zerodesk
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .dialogs import OutputScreen
from .run import run_output

COLS = 4
ROWS = 2
PAGE = COLS * ROWS
APPSTORE = appstore.APPSTORE


def launch_app_store(app) -> bool:
    """Launch the original CardputerZero AppStore on the device framebuffer."""
    if app.sim:
        app.toast("simulator: would launch the App Store")
        return True
    if not APPSTORE.is_file():
        app.toast("CardputerZero App Store is not installed")
        return False
    # The stock App Store checks sudo with `sudo -v`; make sure the
    # passwordless rule is present before handing over the framebuffer.
    appstore.ensure_passwordless_sudo()
    if app.launch_fullscreen([str(APPSTORE)], "CardputerZero Store"):
        return True
    app.toast("App Store did not start")
    return False


class StoreCatalogScreen(ListScreen):
    title = "Store"
    breadcrumb = "Store"
    subtitle = "CardputerZero Store"
    empty_text = "No Store apps found."
    key_hints = (("arrows", "Move"), ("enter", "Open"), ("s", "Search"),
                 ("t", "Tools"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.apps: list[dict] = []
        self.index = 0
        self.filter_text = ""
        self._loading_icons = False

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
        self.apps = sorted(apps, key=lambda app: (
            not bool(app.get("update")),
            not bool(app.get("installed")),
            str(app.get("title", "")).lower(),
        ))
        self.index = 0
        self.error = ""
        self.app.invalidate()

    def filtered(self) -> list[dict]:
        needle = self.filter_text.lower().strip()
        if not needle:
            return self.apps
        return [app for app in self.apps
                if needle in str(app.get("title", "")).lower()
                or needle in str(app.get("package", "")).lower()
                or needle in str(app.get("summary", "")).lower()]

    def selected(self) -> dict | None:
        rows = self.filtered()
        if not rows:
            return None
        self.index = max(0, min(self.index, len(rows) - 1))
        return rows[self.index]

    def on_key(self, event) -> bool:
        if event.key == "esc":
            if self.filter_text:
                self.filter_text = ""
                self.index = 0
                self.app.invalidate()
            else:
                self.app.back()
            return True
        if event.key in ("s", "/"):
            self.app.prompt("Search Store", "Title or package", self.filter_text,
                            self._set_filter)
            return True
        if event.key == "r" and not event.ctrl:
            self.filter_text = ""
            self.refresh()
            return True
        if event.key == "t":
            from .apps import StoreScreen
            self.app.push(StoreScreen(self.app))
            return True
        rows = self.filtered()
        if event.key in ("left", "right", "up", "down", "pageup", "pagedown",
                         "home", "end"):
            if not rows:
                return True
            if event.key == "left":
                self.index -= 1
            elif event.key == "right":
                self.index += 1
            elif event.key == "up":
                self.index -= COLS
            elif event.key == "down":
                self.index += COLS
            elif event.key == "pageup":
                self.index -= PAGE
            elif event.key == "pagedown":
                self.index += PAGE
            elif event.key == "home":
                self.index = 0
            elif event.key == "end":
                self.index = len(rows) - 1
            self.index = max(0, min(self.index, len(rows) - 1))
            self.app.invalidate()
            return True
        if event.key in ("enter", "space"):
            app = self.selected()
            if app is not None:
                self.app.push(StoreAppScreen(self.app, app))
            return True
        return False

    def _set_filter(self, text: str) -> None:
        self.filter_text = text.strip()
        self.index = 0
        self.app.invalidate()

    def draw_header(self, c) -> None:
        rows = self.filtered()
        suffix = f" · {self.filter_text}" if self.filter_text else ""
        self.subtitle = f"{len(rows)} apps{suffix}"
        super().draw_header(c)

    def draw_body(self, c) -> None:
        if self.loading or self.error:
            super().draw_body(c)
            return
        rows = self.filtered()
        if not rows:
            c.text((theme.WIDTH // 2, theme.BODY_TOP + 30),
                   "no matching apps", theme.BODY_FONT, theme.TEXT_FAINT,
                   anchor="mm")
            return
        page = self.index // PAGE
        start = page * PAGE
        visible = rows[start:start + PAGE]
        x0, y0, x1, y1 = self.body_rect()
        cell_w = max(1, (x1 - x0) // COLS)
        cell_h = max(1, (y1 - y0) // ROWS)
        icon_size = max(22, min(42, cell_h - 17, cell_w - 12))
        for slot, app in enumerate(visible):
            col = slot % COLS
            row = slot // COLS
            cx = x0 + col * cell_w
            cy = y0 + row * cell_h
            absolute = start + slot
            selected = absolute == self.index
            if selected:
                c.rect((cx + 1, cy + 1, cx + cell_w - 2, cy + cell_h - 2),
                       fill=theme.PANEL_HI, outline=theme.ACCENT)
            icon = store.ICONS.get(app, icon_size, self.app.invalidate)
            ix = cx + (cell_w - icon_size) // 2
            iy = cy + 4
            if icon is not None:
                c.image.paste(icon, (ix, iy))
            else:
                c.rect((ix, iy, ix + icon_size, iy + icon_size),
                       fill=theme.PANEL, outline=theme.LINE_SOFT)
                c.text((ix + icon_size // 2, iy + icon_size // 2),
                       str(app.get("title", "?"))[:1], theme.TITLE_FONT,
                       theme.TEXT_DIM, anchor="mm", bold=True)
            title = c.fit(str(app.get("title", "?")),
                          cell_w - 6, theme.SMALL_FONT)
            colour = theme.TEXT
            if app.get("update"):
                colour = theme.AMBER
            elif app.get("installed"):
                colour = theme.ACID
            c.text((cx + cell_w // 2, iy + icon_size + 2), title,
                   theme.SMALL_FONT, colour, anchor="ma", bold=selected)
            if app.get("installed"):
                c.rect((cx + cell_w - 8, cy + 3, cx + cell_w - 4, cy + 7),
                       fill=theme.AMBER if app.get("update") else theme.ACID)
        pages = max(1, (len(rows) + PAGE - 1) // PAGE)
        c.text((x1, y1 - 1), f"{page + 1}/{pages}", theme.SMALL_FONT,
               theme.TEXT_FAINT, anchor="rb")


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
