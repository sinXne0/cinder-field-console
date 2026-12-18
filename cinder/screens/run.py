"""Helpers that attach a background job to an OutputScreen."""

from __future__ import annotations

from ..jobs import stream_command
from .dialogs import OutputScreen


def run_output(app, title: str, fn, breadcrumb: str = "Output", timeout: float | None = None) -> OutputScreen:
    screen = OutputScreen(app, title, breadcrumb)
    app.push(screen)
    screen.running = True
    screen.job = app.start_job(title, fn, timeout=timeout)
    app.invalidate()
    return screen


def run_job_output(app, title: str, fn, breadcrumb: str = "Output",
                   timeout: float | None = None, on_done=None) -> OutputScreen:
    """Push a live OutputScreen for a background job (e.g. uploads)."""
    screen = OutputScreen(app, title, breadcrumb)
    app.push(screen)
    screen.running = True
    screen.job = app.start_job(title, fn, timeout=timeout, on_done=on_done)
    app.invalidate()
    return screen


def run_argv(app, title: str, argv: list[str], breadcrumb: str = "Output",
             timeout: float = 30.0, on_finish=None) -> OutputScreen:
    def fn(job):
        code = stream_command(job, argv, timeout=timeout)
        if on_finish:
            on_finish(code, job)
        return code

    return run_output(app, title, fn, breadcrumb, timeout=timeout + 3)
