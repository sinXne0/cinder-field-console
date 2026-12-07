"""PTY-backed Kali terminal for the virtual Cardputer web UI.

The web terminal runs the same kind of login shell as the on-device
:class:`cinder.screens.terminal.TerminalScreen`: a Kali ``kali`` user shell
when Cinder is root, otherwise the current user.  Output is normalised into
plain text so the browser can render it without a terminal emulator.
"""

from __future__ import annotations

import codecs
import fcntl
import os
import pty
import re
import select
import signal
import struct
import subprocess
import threading
import termios
import time

ANSI_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07]*(?:\x07|\x1b\\)"
    r"|\x1b[()][A-Za-z0-9]"
)


class WebTerminal:
    """One shared shell session for the browser terminal page."""

    COLUMNS = 100
    ROWS = 30
    MAX_LINES = 4000
    MAX_TEXT = 64_000
    MAX_LINE = 8192

    def __init__(self) -> None:
        self.fd: int | None = None
        self.proc: subprocess.Popen | None = None
        self.reader: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.lines: list[str] = []
        self.current = ""
        self.running = False
        self.exit_code: int | None = None
        self.started_at = 0.0
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")

    # -- lifecycle -------------------------------------------------------
    def start(self) -> bool:
        if self.running and self.proc is not None and self.proc.poll() is None:
            return True
        self.close()
        master, slave = pty.openpty()
        try:
            fcntl.ioctl(
                slave, termios.TIOCSWINSZ,
                struct.pack("HHHH", self.ROWS, self.COLUMNS, 0, 0),
            )
        except OSError:
            pass
        env = os.environ.copy()
        path = env.get("PATH", "")
        kali_path = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
        env.update({
            "TERM": "xterm-256color",
            "PATH": ":".join(dict.fromkeys((kali_path + ":" + path).split(":"))),
            "COLUMNS": str(self.COLUMNS),
            "LINES": str(self.ROWS),
            "PYTHONUNBUFFERED": "1",
        })

        def child_setup() -> None:
            os.setsid()
            try:
                fcntl.ioctl(0, termios.TIOCSCTTY, 0)
            except OSError:
                pass
            if os.geteuid() == 0:
                import pwd
                try:
                    user = pwd.getpwnam("kali")
                    env["HOME"] = user.pw_dir
                    env["USER"] = "kali"
                    env["LOGNAME"] = "kali"
                    env["SHELL"] = "/bin/bash"
                    os.chdir(user.pw_dir)
                    try:
                        os.initgroups(user.pw_name, user.pw_gid)
                    except OSError:
                        os.setgroups([])
                    os.setgid(user.pw_gid)
                    os.setuid(user.pw_uid)
                except (KeyError, OSError):
                    pass

        try:
            self.proc = subprocess.Popen(
                ["/bin/bash", "-l", "-i"],
                stdin=slave, stdout=slave, stderr=slave,
                env=env, cwd="/home/kali" if os.path.isdir("/home/kali") else None,
                preexec_fn=child_setup,
                close_fds=True,
            )
        except OSError as exc:
            os.close(master)
            os.close(slave)
            with self.lock:
                self.lines = [f"terminal failed: {exc}"]
                self.current = ""
            return False
        finally:
            try:
                os.close(slave)
            except OSError:
                pass
        self.fd = master
        self.stop_event.clear()
        self.exit_code = None
        self.running = True
        self.started_at = time.monotonic()
        self.reader = threading.Thread(target=self._read_loop,
                                       name="cinder-webterm", daemon=True)
        self.reader.start()
        return True

    def _read_loop(self) -> None:
        while not self.stop_event.is_set():
            fd = self.fd
            if fd is None:
                break
            try:
                ready, _, _ = select.select([fd], [], [], 0.2)
            except (OSError, ValueError):
                break
            if not ready:
                continue
            try:
                data = os.read(fd, 8192)
            except OSError:
                break
            if not data:
                break
            self._feed(data)
        with self.lock:
            self.running = False
            if self.current:
                self.lines.append(self.current)
                self.current = ""
            self.lines.append("[terminal closed]")
            self.lines = self.lines[-self.MAX_LINES:]

    def _feed(self, data: bytes) -> None:
        raw = self.decoder.decode(data)
        clear = "\x1b[2J" in raw or "\x1bc" in raw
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
                elif ord(char) >= 32 or char == "\t":
                    self.current += char
                    if len(self.current) > self.MAX_LINE:
                        self.current = self.current[-self.MAX_LINE:]
            self.lines = self.lines[-self.MAX_LINES:]

    def snapshot(self) -> dict:
        with self.lock:
            lines = list(self.lines)
            current = self.current
            running = self.running
        text = "\n".join(lines + ([current] if current else []))
        return {
            "text": text[-self.MAX_TEXT:],
            "running": running,
            "exit": self.exit_code,
            "started": int(max(0.0, time.monotonic() - self.started_at)),
        }

    def write(self, data: str) -> bool:
        if self.fd is None or not self.running:
            return False
        try:
            os.write(self.fd, str(data).encode("utf-8", "replace"))
            return True
        except OSError:
            return False

    def resize(self, columns: int, rows: int) -> None:
        if self.fd is None:
            return
        columns = max(20, min(240, int(columns)))
        rows = max(5, min(100, int(rows)))
        try:
            fcntl.ioctl(
                self.fd, termios.TIOCSWINSZ,
                struct.pack("HHHH", rows, columns, 0, 0),
            )
            if self.proc is not None:
                os.killpg(os.getpgid(self.proc.pid), signal.SIGWINCH)
        except OSError:
            pass

    def close(self) -> None:
        self.stop_event.set()
        proc, self.proc = self.proc, None
        if proc is not None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGHUP)
            except OSError:
                try:
                    proc.terminate()
                except OSError:
                    pass
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except OSError:
                    pass
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
        fd, self.fd = self.fd, None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        self.running = False
        if self.reader is not None:
            self.reader.join(timeout=1.0)
            self.reader = None
