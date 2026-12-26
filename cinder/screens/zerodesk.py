"""ZeroDesk browser desktop: status, service control and sign-in QR."""

from __future__ import annotations

import time

from .. import theme
from ..hardware import zerodesk
from ..ui.canvas import Canvas
from ..ui.widgets import draw_bottom_bar, draw_top_bar
from .base import Screen, TextScreen
from .run import run_output

ACTIONS = ["Start service", "Stop service", "Restart service",
           "Service log", "Install / update", "About ZeroDesk"]


class ZeroDeskScreen(Screen):
    title = "ZeroDesk"
    breadcrumb = "ZeroDesk"
    subtitle = "Scan the QR with your phone, or open the address."

    def __init__(self, app):
        super().__init__(app)
        self.index = 0
        self.qr_url = ""
        self.qr: list[list[bool]] = []
        self.qr_expires = 0
        self.installed = False
        self.running = False
        self.version = ""
        self.address = ""
        self._last_status = 0.0
        self.job = None
        self._on_done = None

    def on_enter(self) -> None:
        if not self.app.sim:
            zerodesk.ensure_permissions()
        self._refresh_status()
        self._new_qr()

    def _refresh_status(self) -> None:
        self._last_status = time.monotonic()
        if self.app.sim:
            self.installed = True
            self.running = True
            self.version = "simulator"
            self.address = "http://192.168.1.244:8686"
            return
        self.installed = zerodesk.installed()
        self.running = zerodesk.active() if self.installed else False
        self.version = zerodesk.version() if self.installed else ""
        self.address = zerodesk.address() if self.installed else ""
        self._last_status = time.monotonic()

    def _new_qr(self) -> None:
        if not self.installed:
            self.qr = []
            self.qr_url = ""
            self.qr_expires = 0
            return
        if self.app.sim:
            self.qr_url = "http://192.168.1.244/q/simulatorqrcode"
            self.qr_expires = int(time.time()) + 180
        else:
            try:
                self.qr_url, self.qr_expires = zerodesk.new_qr()
            except OSError:
                self.qr_url = ""
                self.qr_expires = 0
        self.qr = zerodesk.qr_matrix(self.qr_url) if self.qr_url else []

    def start(self, label: str, fn, on_done=None, timeout: float | None = None) -> None:
        if self.job is not None and not self.job.done:
            try:
                self.job.cancel()
            except Exception:
                pass
        self._on_done = on_done
        self.job = self.app.start_job(label, fn, timeout=timeout)
        self.app.invalidate()

    def on_removed(self) -> None:
        if self.job is not None and not self.job.done:
            try:
                self.job.cancel()
            except Exception:
                pass
        self.job = None
        self._on_done = None

    def on_tick(self, now: float) -> bool:
        if self.job is not None and self.job.done:
            job, self.job = self.job, None
            callback, self._on_done = self._on_done, None
            if job.error:
                self.app.toast("ZeroDesk failed: " + job.error[:44])
            elif callback is not None:
                callback(job.result)
            return True
        if self.qr_expires and time.time() >= self.qr_expires:
            self._new_qr()
            return True
        if (self.installed and self.qr_url and not self.app.sim
                and not zerodesk.qr_path().exists()):
            self._new_qr()
            return True
        if now - self._last_status >= 2.0:
            self._refresh_status()
            return True
        return False

    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.app.back()
            return True
        actions = self._actions()
        if event.key == "up":
            self.index = (self.index - 1) % len(actions)
            return True
        if event.key == "down":
            self.index = (self.index + 1) % len(actions)
            return True
        if event.key == "r":
            self._new_qr()
            self.app.toast("new sign-in QR")
            return True
        if event.key == "enter":
            self._activate(actions[self.index])
            return True
        return False

    def _actions(self) -> list[str]:
        return [action for action in ACTIONS
                if not (action == "Start service" and self.running)
                and not (action == "Stop service" and not self.running)]

    def _activate(self, action: str) -> None:
        if self.app.sim and action in (
                "Start service", "Stop service", "Restart service",
                "Install / update"):
            self.app.toast("simulator: ZeroDesk service not touched")
            return
        if action in ("Start service", "Stop service", "Restart service"):
            verb = action.split()[0].lower()
            self.app.confirm("ZeroDesk", f"Run systemctl {verb} zerodesk-cp0?",
                             verb.title(), lambda: self._control(verb),
                             danger=verb != "start")
        elif action == "Service log":
            run_output(self.app, "ZeroDesk log", _log_job, "ZeroDesk / Log",
                       timeout=20)
        elif action == "Install / update":
            if not self.app.sim:
                zerodesk.ensure_permissions()
            self.app.require_active(
                "", "Download the latest ZeroDesk for CP0 .deb from GitHub and "
                    "install it with apt-get. This changes installed packages "
                    "and restarts the ZeroDesk service.", self._install)
        elif action == "About ZeroDesk":
            self.app.push(TextScreen(self.app, "About ZeroDesk", [
                "# ZeroDesk for CP0",
                "A desktop, Finder, Terminal, App Store and",
                "hardware windows for the CardputerZero,",
                "opened from a computer or phone browser.",
                "",
                "Project: github.com/richardhxwang/ZeroDesk",
                "Package: zerodesk-cp0",
                "",
                "CINDER manages the service, installer and",
                "one-time sign-in QR. The ZeroDesk UI itself",
                "runs in your browser, not on this screen.",
            ], "ZeroDesk / About"))

    def _control(self, action: str) -> None:
        def work(job):
            ok, message = zerodesk.control(action)
            job.log(("+ " if ok else "!") + message)
            job.progress(1.0, "done")
            return ok

        self.start(f"ZeroDesk {action}", work,
                   on_done=lambda ok: (self.app.toast(
                       f"ZeroDesk {action} {'ok' if ok else 'failed'}"),
                       self._refresh_status()), timeout=45)

    def _install(self) -> None:
        def work(job):
            ok, message = zerodesk.install_latest(self.app.paths.cache, job)
            job.log(("+ " if ok else "!") + message)
            job.progress(1.0, "done")
            return ok

        self.start("ZeroDesk install", work,
                   on_done=lambda ok: (self.app.toast(
                       "ZeroDesk installed" if ok else "ZeroDesk install failed"),
                       self._refresh_status()), timeout=360)

    # ------------------------------------------------------------------
    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        self.draw_header(c)
        self.draw_body(c)
        draw_bottom_bar(c, self)

    def draw_body(self, c: Canvas) -> None:
        x0, y0, x1, y1 = self.body_rect()
        if not self.installed:
            c.text((x0, y0 + 8), "ZeroDesk is not installed.", theme.BODY_FONT,
                   theme.TEXT_DIM)
            c.text((x0, y0 + 26), "Choose Install / update to fetch it.",
                   theme.SMALL_FONT, theme.TEXT_FAINT)
            self._draw_menu(c, x0, y0 + 42, x1)
            return

        state = "active" if self.running else "stopped"
        colour = theme.ACID if self.running else theme.AMBER
        c.text((x0, y0 + 2), f"service {state}", theme.SMALL_FONT, colour, bold=True)
        c.text((x0 + 88, y0 + 2), f"v{self.version}", theme.SMALL_FONT,
               theme.TEXT_FAINT)
        c.text((x0, y0 + 13), self.address.replace("http://", ""),
               theme.SMALL_FONT, theme.TEXT_DIM)

        menu_x1 = x1 - 112
        self._draw_menu(c, x0, y0 + 27, menu_x1)
        self._draw_qr(c, menu_x1 + 8, y0 + 2, x1, y1 - 2)

    def _draw_menu(self, c: Canvas, x: int, y: int, x1: int) -> None:
        actions = self._actions()
        self.index = min(self.index, len(actions) - 1)
        for index, action in enumerate(actions):
            row = y + index * 14
            selected = index == self.index
            if selected:
                c.rect((x - 2, row - 2, x1, row + 11), fill=theme.PANEL_HI)
                c.rect((x - 2, row - 2, x, row + 11), fill=theme.ACID)
            c.text((x + 4, row + 4), c.fit(action, x1 - x - 6, 9), 9,
                   theme.TEXT if selected else theme.TEXT_DIM, anchor="lm",
                   bold=selected)

    def _draw_qr(self, c: Canvas, x0: int, y0: int, x1: int, y1: int) -> None:
        if not self.qr:
            c.text(((x0 + x1) // 2, y0 + 26), "no QR", theme.SMALL_FONT,
                   theme.TEXT_FAINT, anchor="mm")
            return
        size = len(self.qr)
        box = min(x1 - x0, y1 - y0) - 8
        scale = max(1, box // (size + 2))
        side = (size + 2) * scale
        bx = x0 + (x1 - x0 - side) // 2
        by = y0 + (y1 - y0 - side) // 2
        c.rect((bx, by, bx + side, by + side), fill=(255, 255, 255))
        ox = bx + scale
        oy = by + scale
        for row, values in enumerate(self.qr):
            for col, black in enumerate(values):
                if black:
                    px = ox + col * scale
                    py = oy + row * scale
                    c.rect((px, py, px + scale - 1, py + scale - 1),
                           fill=(0, 0, 0))
        left = max(0, self.qr_expires - int(time.time()))
        c.text(((x0 + x1) // 2, y1 - 2), f"scan {left}s", 8,
               theme.TEXT_FAINT, anchor="mb")


def _log_job(job) -> int:
    for line in zerodesk.logs():
        job.log(line)
    job.progress(1.0, "done")
    return 0
