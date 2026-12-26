"""Background jobs with cancellation, timeout and bounded output."""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from typing import Callable

MAX_LINES = 2000


class Job:
    def __init__(self, label: str, fn: Callable[["Job"], object], timeout: float | None = None,
                 on_done: Callable[["Job"], None] | None = None):
        self.label = label
        self.fn = fn
        self.timeout = timeout
        self.on_done = on_done
        self.lines: list[str] = []
        self.log_total = 0
        self.result: object = None
        self.error: str = ""
        self.progress_value: float = 0.0
        self.progress_text: str = ""
        self.done = False
        self.cancelled = False
        self.cancel_event = threading.Event()
        self.started = time.monotonic()
        self.finished_at: float | None = None
        self._watchdog: threading.Timer | None = None
        self._thread = threading.Thread(target=self._run, name=f"cinder-{label}", daemon=True)

    def start(self) -> "Job":
        self._thread.start()
        return self

    def _run(self) -> None:
        try:
            if self.timeout:
                watchdog = threading.Timer(self.timeout, self._timeout)
                watchdog.daemon = True
                self._watchdog = watchdog
                watchdog.start()
            self.result = self.fn(self)
        except Exception as exc:  # a broken adapter must not kill the UI
            self.error = f"{type(exc).__name__}: {exc}"
            self.log("!" + self.error)
        finally:
            watchdog, self._watchdog = self._watchdog, None
            if watchdog is not None:
                watchdog.cancel()
            self.finished_at = time.monotonic()
            self.done = True
            if self.on_done is not None:
                try:
                    self.on_done(self)
                except Exception:
                    pass

    def _timeout(self) -> None:
        if not self.done:
            self.cancelled = True
            self.error = f"timed out after {self.timeout:.0f}s"
            self.cancel_event.set()
            self.log("!" + self.error)
            self.finished_at = time.monotonic()
            self.done = True

    def log(self, line: str) -> None:
        self.lines.append(str(line))
        self.log_total += 1
        if len(self.lines) > MAX_LINES:
            del self.lines[:len(self.lines) - MAX_LINES]

    def progress(self, fraction: float, text: str = "") -> None:
        self.progress_value = max(0.0, min(1.0, float(fraction)))
        if text:
            self.progress_text = str(text)[:60]

    def cancel(self) -> None:
        self.cancelled = True
        self.cancel_event.set()
        self.log("!cancelled")

    @property
    def elapsed(self) -> float:
        end = self.finished_at if self.finished_at is not None else time.monotonic()
        return max(0.0, end - self.started)


def stream_command(job: Job, argv: list[str], timeout: float = 30.0,
                   env: dict[str, str] | None = None, cwd: str | None = None,
                   size_path: str | None = None,
                   size_limit: int = 0,
                   collect: list[str] | None = None) -> int:
    """Run a command, streaming stdout+stderr into the job, with a hard kill.

    A watchdog enforces cancellation, the timeout and an optional output-file
    size cap even when the child writes nothing to stdout.  ``tcpdump -w`` is
    silent for the life of a capture, so polling only after ``readline()``
    would never see a timeout or cancel.
    """
    job.log("$ " + " ".join(argv))
    try:
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            bufsize=1,
            errors="replace",
            env=env,
            cwd=cwd,
            start_new_session=True,
        )
    except FileNotFoundError:
        job.log(f"!{argv[0]}: not found")
        return 127
    except OSError as exc:
        job.log(f"!{exc}")
        return 126
    deadline = time.monotonic() + timeout
    stop = {"flag": False, "code": 0, "text": ""}
    cancel_event = getattr(job, "cancel_event", None)

    def cancelled() -> bool:
        return bool(cancel_event is not None and cancel_event.is_set())

    def watch() -> None:
        while proc.poll() is None:
            if cancelled():
                stop.update(flag=True, code=130, text="!terminated")
                _kill(proc)
                return
            if time.monotonic() > deadline:
                stop.update(flag=True, code=124,
                            text=f"!timed out after {timeout:.0f}s")
                _kill(proc)
                return
            if size_path and size_limit:
                try:
                    size = os.stat(size_path).st_size
                except OSError:
                    size = 0
                if size >= size_limit:
                    stop.update(
                        flag=True, code=0,
                        text="!output stopped at size cap "
                             f"({size_limit // (1024 * 1024)} MB)")
                    _kill(proc)
                    return
            time.sleep(0.2)

    watcher = threading.Thread(target=watch, daemon=True,
                               name="cinder-cmd-watch")
    watcher.start()
    assert proc.stdout is not None
    try:
        while True:
            line = proc.stdout.readline(65536)
            if line:
                clean = line.rstrip("\n")
                job.log(clean)
                if collect is not None and clean.strip():
                    collect.append(clean.rstrip())
            if stop["flag"]:
                job.log(stop["text"])
                return int(stop["code"])
            if cancelled():
                _kill(proc)
                job.log("!terminated")
                return 130
            if proc.poll() is not None:
                break
            if time.monotonic() > deadline:
                _kill(proc)
                job.log(f"!timed out after {timeout:.0f}s")
                return 124
            if not line:
                time.sleep(0.02)
        return proc.wait(timeout=2)
    finally:
        if proc.poll() is None:
            _kill(proc)
        try:
            proc.stdout.close()
        except OSError:
            pass


def _kill(proc: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except OSError:
        try:
            proc.terminate()
        except OSError:
            return
    try:
        proc.wait(timeout=1.5)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=2.0)
    except (OSError, subprocess.TimeoutExpired):
        pass
