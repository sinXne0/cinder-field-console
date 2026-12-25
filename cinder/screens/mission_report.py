"""Mission workspace and report export screen."""

from __future__ import annotations

import datetime as dt

from ..hardware import mission_report
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_output


class MissionReportScreen(ListScreen):
    title = "Mission & Report"
    breadcrumb = "Field / Mission & Report"
    subtitle = "Named session workspace with redacted evidence report export."
    key_hints = (("enter", "Action"), ("r", "Refresh"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.mission: dict = {}
        self.counts: dict = {}

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        self.mission = mission_report.load(self.app.paths)
        self._start_counts()
        self._build()
        self.app.invalidate()

    def _start_counts(self) -> None:
        def work(job):
            ctx = mission_report.build_context(self.app.paths, self.app)
            return {"events": len(ctx.get("timeline") or []),
                    "wardrive": len(ctx.get("wardrive") or []),
                    "loot": len(ctx.get("loot") or [])}

        if self.loading:
            return
        self.start("Mission counts", work, on_done=self._counts_loaded,
                   timeout=30)

    def _counts_loaded(self, counts) -> None:
        if isinstance(counts, dict):
            self.counts = counts
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        m = self.mission
        m = self.mission
        active = bool(m.get("active"))
        name = m.get("name") or "no mission"
        started = ""
        if m.get("started"):
            started = dt.datetime.fromtimestamp(m["started"]).strftime(
                "%Y-%m-%d %H:%M")
        self.subtitle = (
            f"{name} · {'ACTIVE since ' + started if active else 'stopped' if started else 'ready'}"
            f" · {len(m.get('notes') or [])} notes")
        items = [
            MenuItem("Start new mission", "prompt for name/case",
                     status="available", icon="power"),
            MenuItem("Stop mission" if active else "Mission status",
                     ("active · " + started) if active else
                     (m.get("client") or "no client/case"),
                     status="available" if active else "unverified",
                     enabled=active, reason="no active mission", icon="power"),
            MenuItem("Set case/client", m.get("client") or "not set",
                     status="available", icon="settings"),
            MenuItem("Set mission note", (m.get("note") or "none")[:50],
                     status="available", icon="code"),
            MenuItem("Add timeline note", "redacted note at current time",
                     status="available", icon="logs"),
            MenuItem("Export report",
                     "Markdown + HTML + manifest ZIP",
                     status="available", icon="logs", meta={"active": True}),
            MenuItem("View report summary", "timeline, files, hashes, uploads",
                     status="available", icon="help"),
        ]
        counts = self.counts or {"events": 0, "wardrive": 0, "loot": 0}
        summary = (f"{counts['events']} events · {counts['wardrive']} CSVs · "
                   f"{counts['loot']} loot")
        if not self.counts:
            summary = "counting…"
        items.insert(1, MenuItem("Workspace summary", summary,
                                 status="available", icon="shield"))
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        label = item.label
        if label == "Start new mission":
            self.app.prompt("New mission", "Mission / case name",
                            dt.datetime.now().strftime("Mission %Y-%m-%d"),
                            self._start, max_len=80)
        elif label == "Stop mission":
            mission_report.stop(self.app.paths)
            self.app.log.event("mission", "stop", ok=True)
            self.app.toast("mission stopped")
            self.refresh()
        elif label == "Set case/client":
            self.app.prompt("Mission case", "Client / case reference",
                            self.mission.get("client", ""), self._client,
                            max_len=80)
        elif label == "Set mission note":
            self.app.prompt("Mission note", "Short description",
                            self.mission.get("note", ""), self._note,
                            max_len=200)
        elif label == "Add timeline note":
            self.app.prompt("Add note", "Timeline note (secrets redacted)",
                            "", self._add_note, max_len=200)
        elif label == "Export report":
            self._export()
        elif label == "View report summary":
            ctx = mission_report.build_context(self.app.paths, self.app)
            lines = mission_report._markdown(ctx).splitlines()
            self.app.push(TextScreen(self.app, "Mission report", lines[:400],
                                     self.breadcrumb + " / Report"))

    def _start(self, text: str) -> None:
        mission_report.start(self.app.paths, text)
        self.app.log.event("mission", "start", ok=True, detail=text[:80])
        self.app.toast("mission started")
        self.refresh()

    def _client(self, text: str) -> None:
        data = mission_report.load(self.app.paths)
        data["client"] = str(text or "").strip()[:80]
        mission_report.save(self.app.paths, data)
        self.refresh()

    def _note(self, text: str) -> None:
        mission_report.set_note(self.app.paths, text)
        self.refresh()

    def _add_note(self, text: str) -> None:
        if not str(text or "").strip():
            return
        mission_report.add_note(self.app.paths, text)
        self.app.toast("note added")
        self.refresh()

    def _export(self) -> None:
        def work(job):
            job.log("# building mission report")
            target, message = mission_report.export_report(
                self.app.paths, self.app, log=self.app.log)
            job.log(("+ " if target else "! ") + message)
            job.progress(1.0, "done" if target else "failed")
            return target, message

        run_output(self.app, "Generate mission report", work,
                   self.breadcrumb, timeout=60)
