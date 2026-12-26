"""Kali Linux PTY terminal inside the CINDER framebuffer UI."""

from __future__ import annotations

import codecs
import fcntl
import os
import pty
import pwd
import re
import select
import shutil
import signal
import struct
import subprocess
import termios
import threading

from .. import theme
from ..ui.canvas import Canvas
from ..ui.widgets import draw_bottom_bar, draw_top_bar
from .base import Screen

ANSI_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07]*(?:\x07|\x1b\\)"
    r"|\x1b[()][A-Za-z0-9]"
)
COLUMNS = 51
ROWS = 9
# A program can emit an arbitrarily long line without a newline.  Keep only a
# bounded tail so a runaway line cannot exhaust memory on the device.
MAX_LINE = 4096


class TerminalScreen(Screen):
    title = "Terminal"
    breadcrumb = "System / Terminal"
    subtitle = "Kali Linux shell as the kali user."
    # The shell takes text: plain Z/X/C/F must type letters, not move a cursor.
    # Arrow keys still arrive as real key events (Fn+Z/X/C/F on the device).
    arrow_aliases = False

    def __init__(self, app):
        super().__init__(app)
        self.fd: int | None = None
        self.pid: int | None = None
        self.pgid: int | None = None
        self.reader: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.lines: list[str] = ["Starting Kali Linux shell...", ""]
        self.current = ""
        self.scroll = 0
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.dirty = True

    def on_enter(self) -> None:
        if self.fd is not None or self.proc is not None:
            return
        self._start()

    def on_removed(self) -> None:
        # Keep the shell alive while a palette/activity overlay is on top;
        # only stop it when this screen actually leaves the stack.
        self._stop()

    def _start(self) -> None:
        try:
            master, slave = pty.openpty()
        except OSError as exc:
            self.lines = [f"terminal failed: {exc}", ""]
            return
        try:
            fcntl.ioctl(slave, termios.TIOCSWINSZ,
                        struct.pack("HHHH", ROWS, COLUMNS, 0, 0))
        except OSError:
            pass
        env = os.environ.copy()
        path = env.get("PATH", "")
        kali_path = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
        env.update({
            "TERM": "vt100",
            "PATH": ":".join(dict.fromkeys((kali_path + ":" + path).split(":"))),
            "COLUMNS": str(COLUMNS),
            "LINES": str(ROWS),
            "PYTHONUNBUFFERED": "1",
        })
        launch_as: dict[str, object] = {}
        workdir = "/home/kali" if os.path.isdir("/home/kali") else None
        if os.geteuid() == 0:
            try:
                user = pwd.getpwnam("kali")
            except KeyError:
                user = None
            if user is not None:
                env.update({"HOME": user.pw_dir, "USER": "kali",
                            "LOGNAME": "kali", "SHELL": "/bin/bash"})
                workdir = user.pw_dir
                try:
                    groups = os.getgrouplist(user.pw_name, user.pw_gid)
                except OSError:
                    groups = [user.pw_gid]
                launch_as = {"user": user.pw_uid, "group": user.pw_gid,
                             "extra_groups": groups}
        setsid = shutil.which("setsid")
        if setsid:
            argv = [setsid, "-c", "/bin/bash", "-l", "-i"]
            session_kwargs: dict[str, object] = {}
        else:
            argv = ["/bin/bash", "-l", "-i"]
            session_kwargs = {"start_new_session": True}
        try:
            proc = subprocess.Popen(
                argv, stdin=slave, stdout=slave, stderr=slave, env=env,
                cwd=workdir, close_fds=True, **session_kwargs, **launch_as)
        except OSError as exc:
            self.lines = [f"terminal failed: {exc}", ""]
            try:
                os.close(master)
            except OSError:
                pass
            return
        finally:
            try:
                os.close(slave)
            except OSError:
                pass
        self.proc = proc
        self.fd = master
        self.pid = proc.pid
        self.pgid = proc.pid
        try:
            os.set_blocking(master, False)
        except OSError:
            pass
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.stop_event.clear()
        self.reader = threading.Thread(target=self._read_loop, name="cinder-terminal",
                                       daemon=True)
        self.reader.start()

    def _stop(self) -> None:
        self.stop_event.set()
        proc, self.proc = self.proc, None
        pgid, self.pgid = self.pgid, None
        if proc is not None:
            if proc.poll() is None:
                target = pgid or proc.pid
                try:
                    os.killpg(target, signal.SIGHUP)
                except OSError:
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(target, signal.SIGKILL)
                    except OSError:
                        try:
                            proc.kill()
                        except OSError:
                            pass
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        pass
        self.pid = None
        reader, self.reader = self.reader, None
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=1.5)
        fd, self.fd = self.fd, None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

    def _read_loop(self) -> None:
        fd = self.fd
        if fd is None:
            return
        while not self.stop_event.is_set():
            try:
                ready, _, _ = select.select([fd], [], [], 0.2)
            except (OSError, ValueError):
                break
            if not ready:
                continue
            try:
                data = os.read(fd, 4096)
            except BlockingIOError:
                continue
            except OSError:
                break
            if not data:
                break
            self._feed(data)
        self.dirty = True

    def _feed(self, data: bytes) -> None:
        raw = self.decoder.decode(data)
        clear = "\x1b[2J" in raw or "\x1bc" in raw
        # PTYs use CRLF; a lone CR means "redraw this line".
        text = ANSI_RE.sub("", raw).replace("\r\n", "\n")
        with self.lock:
            if clear:
                self.lines = []
                self.current = ""
            for char in text:
                if char == "\n":
                    self.lines.append(self.current)
                    self.current = ""
                elif char == "\r":
                    self.current = ""
                elif char == "\b":
                    self.current = self.current[:-1]
                elif char == "\x07":
                    continue
                elif ord(char) >= 32:
                    self.current += char
                    if len(self.current) > MAX_LINE:
                        self.current = self.current[-MAX_LINE:]
            self.lines = self.lines[-400:]
        self.dirty = True

    def _write(self, value: bytes) -> None:
        if self.fd is None:
            return
        try:
            os.write(self.fd, value)
        except OSError:
            pass
        self.dirty = True

    def hints(self):
        return [("enter", "Run"), ("ctrl+c", "Interrupt"), ("ctrl+up/dn", "Scroll"),
                ("esc", "Exit")]

    def _scroll_by(self, delta: int) -> None:
        with self.lock:
            total = len(self.lines) + (1 if self.current else 0)
        self.scroll = max(0, min(max(0, total - 1), self.scroll + delta))
        self.dirty = True

    def on_key(self, event) -> bool:
        if event.key == "esc":
            self.app.back()
            return True
        if event.ctrl and event.key == "q":
            return False
        if event.ctrl and event.key in ("up", "down"):
            self._scroll_by(3 if event.key == "up" else -3)
            return True
        self.scroll = 0
        if event.ctrl:
            key = (event.key or "").lower()
            if len(key) == 1 and "a" <= key <= "z":
                self._write(bytes((ord(key) - 96,)))
                return True
        names = {
            "enter": b"\r", "backspace": b"\x7f", "tab": b"\t", "space": b" ",
            "up": b"\x1b[A", "down": b"\x1b[B", "right": b"\x1b[C", "left": b"\x1b[D",
            "home": b"\x1b[H", "end": b"\x1b[F", "delete": b"\x1b[3~",
            "pageup": b"\x1b[5~", "pagedown": b"\x1b[6~",
        }
        if event.key in names:
            self._write(names[event.key])
            return True
        if event.alt and event.ch:
            self._write(b"\x1b" + event.ch.encode("utf-8"))
            return True
        if event.ch:
            self._write(event.ch.encode("utf-8"))
            return True
        return False

    def on_tick(self, now: float) -> bool:
        if self.dirty:
            self.dirty = False
            return True
        return False

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        x0 = theme.PAD
        y0 = theme.CONTENT_TOP + 2
        x1 = theme.WIDTH - theme.PAD
        header = "KALI LINUX  /bin/bash  kali"
        if self.scroll:
            header += f"   SCROLL {self.scroll}"
        c.text((x0, y0), header, theme.SMALL_FONT, theme.ACCENT, bold=True)
        c.rect((x0, y0 + 12, x1, y0 + 12), fill=theme.ACCENT_DIM)
        top = y0 + 17
        with self.lock:
            all_lines = self.lines + ([self.current] if self.current else [])
            scroll = min(self.scroll, max(0, len(all_lines) - 1))
            end = max(0, len(all_lines) - scroll)
            lines = all_lines[max(0, end - ROWS):end]
        advance = max(1, c.fonts.advance(theme.TEXT_FONT, mono=True))
        chars = max(1, (x1 - x0) // advance)
        for index, line in enumerate(lines):
            colour = theme.TEXT if index < len(lines) - 1 else theme.ACID
            c.text((x0, top + index * 12), line[:chars], theme.TEXT_FONT, colour,
                   mono=True)
        draw_bottom_bar(c, self)
