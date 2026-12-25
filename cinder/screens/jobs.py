"""Global jobs centre: active and recent background jobs."""

from __future__ import annotations

from ..ui.widgets import MenuItem
from .base import ListScreen


class JobsScreen(ListScreen):
    title = "Jobs centre"
    breadcrumb = "Jobs"
    subtitle = "Active and recent background jobs with progress and cancel."
    key_hints = (("enter", "Cancel/Details"), ("r", "Refresh"), ("esc", "Back"))

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        jobs = list(getattr(self.app, "jobs", []) or [])
        active = [job for job in jobs if not job.done]
        rows = []
        self.subtitle = (f"{len(active)} active · {len(jobs)} tracked · "
                         "Ctrl+J opens this view")
        for job in reversed(jobs):
            state = ("done" if job.done and not job.error else
                     "error" if job.done and job.error else "running")
            pct = round(float(getattr(job, "progress_value", 0.0)) * 100)
            detail = (f"{pct}% · {getattr(job, 'progress_text', '') or state}"
                      if state == "running" else
                      (job.error[:40] if job.error else "done"))
            rows.append(MenuItem(
                getattr(job, "label", "job"),
                detail,
                status=("error" if state == "error" else
                        "current" if state == "running" else "available"),
                icon="power" if state == "running" else "logs",
                data=job, enabled=True,
                meta={"key": f"{id(job)}:{getattr(job, 'label', 'job')}"}))
        if not rows:
            rows.append(MenuItem("No jobs yet", "background tasks appear here",
                                 status="unavailable", enabled=False, icon="logs"))
        self.set_items(rows, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        job = item.data
        if job is None:
            return
        if not job.done:
            job.cancel()
            self.app.toast(f"cancelled {getattr(job, 'label', 'job')}"[:64])
            self.refresh()
            return
        from .base import TextScreen
        lines = [
            f"# {getattr(job, 'label', 'job')}",
            f"state    {'done' if not job.error else 'error'}",
            f"error    {job.error or '-'}",
            f"elapsed  {job.elapsed:.1f}s",
            "",
            "# output",
        ] + list(getattr(job, "lines", []) or [])[-80:]
        self.app.push(TextScreen(self.app, getattr(job, "label", "Job"),
                                 lines, "Jobs / Detail"))

    def on_tick(self, now: float) -> bool:
        changed = super().on_tick(now)
        if (any(not job.done for job in getattr(self.app, "jobs", []) or [])
                and now - getattr(self, "_last_refresh", 0.0) >= 0.4):
            self._last_refresh = now
            self.refresh()
            return True
        return changed
