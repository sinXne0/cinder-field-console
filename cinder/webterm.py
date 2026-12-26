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
import pwd
import re
import select
import shutil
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
        self.pgid: int | None = None
        self.reader: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self._lifecycle = threading.RLock()
        self.lines: list[str] = []
        self.current = ""
        self.running = False
        self.exit_code: int | None = None
        self.started_at = 0.0
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")

    # -- lifecycle -------------------------------------------------------
    def start(self) -> bool:
        with self._lifecycle:
            return self._start_locked()

    def _start_locked(self) -> bool:
        if self.running and self.proc is not None and self.proc.poll() is None:
            return True
        self._close_locked()
        try:
            master, slave = pty.openpty()
        except OSError as exc:
            with self.lock:
                self.lines = [f"terminal failed: {exc}"]
                self.current = ""
            return False
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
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

        launch_as: dict[str, object] = {}
        workdir = "/home/kali" if os.path.isdir("/home/kali") else None
        if os.geteuid() == 0:
            try:
                user = pwd.getpwnam("kali")
            except KeyError:
                user = None
            if user is not None:
                env.update({
                    "HOME": user.pw_dir,
                    "USER": "kali",
                    "LOGNAME": "kali",
                    "SHELL": "/bin/bash",
                })
                workdir = user.pw_dir
                try:
                    groups = os.getgrouplist(user.pw_name, user.pw_gid)
                except OSError:
                    groups = [user.pw_gid]
                launch_as = {
                    "user": user.pw_uid,
                    "group": user.pw_gid,
                    "extra_groups": groups,
                }

        # Run the shell under setsid(1), which creates the session and claims
        # the PTY as its controlling terminal in a fresh process.  Doing this
        # in preexec_fn would run Python between fork and exec while Cinder's
        # other threads are live, which can deadlock.
        setsid = shutil.which("setsid")
        if setsid:
            argv = [setsid, "-c", "/bin/bash", "-l", "-i"]
            session_kwargs: dict[str, object] = {}
        else:
            argv = ["/bin/bash", "-l", "-i"]
            session_kwargs = {"start_new_session": True}
        try:
            self.proc = subprocess.Popen(
                argv,
                stdin=slave, stdout=slave, stderr=slave,
                env=env, cwd=workdir, close_fds=True,
                **session_kwargs, **launch_as,
            )
        except OSError as exc:
            try:
                os.close(master)
            except OSError:
                pass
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
        try:
            os.set_blocking(master, False)
        except OSError:
            pass
        # setsid/start_new_session makes the child its own session and group
        # leader.  Do not call getpgid() here: the child may not have reached
        # setsid yet and would return Cinder's own process group.
        self.pgid = self.proc.pid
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
            except BlockingIOError:
                continue
            except OSError:
                break
            if not data:
                break
            self._feed(data)
        proc = self.proc
        code = None
        if proc is not None:
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                pass
            code = proc.returncode
        with self.lock:
            self.running = False
            if code is not None:
                self.exit_code = code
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
            exit_code = self.exit_code
            started = self.started_at
        parts = lines + ([current] if current else [])
        budget = self.MAX_TEXT
        picked: list[str] = []
        used = 0
        for line in reversed(parts):
            extra = len(line) + (1 if picked else 0)
            if used + extra > budget:
                room = budget - used - (1 if picked else 0)
                if room > 0:
                    picked.append(line[-room:])
                break
            picked.append(line)
            used += extra
        text = "\n".join(reversed(picked))[-self.MAX_TEXT:]
        return {
            "text": text,
            "running": running,
            "exit": exit_code,
            "started": int(max(0.0, time.monotonic() - started)),
        }

    def write(self, data: str) -> bool:
        with self._lifecycle:
            fd = self.fd
            if fd is None or not self.running:
                return False
            payload = memoryview(str(data).encode("utf-8", "replace"))
            if not payload:
                return True
            deadline = time.monotonic() + 1.0
            while payload:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                try:
                    _ready_r, ready_w, _ = select.select(
                        [], [fd], [], remaining)
                    if not ready_w:
                        return False
                    written = os.write(fd, payload[:1024])
                    if written <= 0:
                        return False
                    payload = payload[written:]
                except BlockingIOError:
                    continue
                except (OSError, ValueError):
                    return False
            return True

    def resize(self, columns: int, rows: int) -> None:
        with self._lifecycle:
            fd = self.fd
            proc = self.proc
            pgid = self.pgid
            if fd is None:
                return
            columns = max(20, min(240, int(columns)))
            rows = max(5, min(100, int(rows)))
            try:
                fcntl.ioctl(
                    fd, termios.TIOCSWINSZ,
                    struct.pack("HHHH", rows, columns, 0, 0),
                )
                if (proc is not None and proc.poll() is None and pgid):
                    os.killpg(pgid, signal.SIGWINCH)
            except OSError:
                pass

    def close(self) -> None:
        with self._lifecycle:
            self._close_locked()

    def _close_locked(self) -> None:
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
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(target, signal.SIGKILL)
                    except OSError:
                        try:
                            proc.kill()
                        except OSError:
                            pass
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
            if proc.returncode is not None:
                self.exit_code = proc.returncode
        self.running = False
        reader, self.reader = self.reader, None
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=1.5)
        fd, self.fd = self.fd, None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
