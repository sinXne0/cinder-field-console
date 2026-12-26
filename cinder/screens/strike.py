"""Cinder Strike screens: target intake, live workflow, findings and report."""

from __future__ import annotations

from .. import theme
from ..hardware import strike
from ..ui.canvas import Canvas
from ..ui.widgets import MenuItem
from .base import ListScreen, Screen, TextScreen

_HELP = [
    "# Cinder Strike",
    "A scope-aware web engagement workflow.",
    "",
    "# Phases",
    "Recon     common TCP ports",
    "Web       HTTP, headers, cookies, TLS",
    "Exposure  admin panels, backups, configs",
    "Report    findings, graph, evidence",
    "",
    "# What it does",
    "Every check is non-destructive. The live",
    "console shows the real HTTP requests and",
    "the findings stream in as they are found.",
    "",
    "# What it does not do",
    "It does not dump credential stores,",
    "capture authentication traffic, extract",
    "secrets from responses, or open a remote",
    "session. A finding is evidence; the next",
    "action is an operator decision.",
    "",
    "# Dashboard",
    "While the workflow runs, a local dashboard",
    "streams the timeline, terminal and findings",
    "to a laptop or phone on the same network.",
    "",
    "# Scope",
    "Start passes through the normal Cinder scope",
    "check. Add the target in Settings → Scope if",
    "you use a non-private address.",
]


class StrikeScreen(ListScreen):
    title = "Cinder Strike"
    breadcrumb = "Network / Strike"
    subtitle = "Target intake, live workflow, findings and evidence."
    key_hints = (("up/down", "Move"), ("enter", "Select"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.session = getattr(app, "strike_session", None)
        if self.session is None:
            self.session = strike.StrikeSession()
            app.strike_session = self.session
        self.target_text = ""
        self._revision = -1

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_tick(self, now: float) -> bool:
        if self.session.revision != self._revision:
            self._revision = self.session.revision
            self._build()
            return True
        return False

    def _build(self) -> None:
        state = self.session.snapshot()
        target = state["target"] or self.target_text or "not set"
        running = self.session.running
        paused = self.session.paused
        findings = len(state["findings"])
        if running:
            self.subtitle = f"{state['phase']} · {state['elapsed']:.0f}s · {findings} findings"
        else:
            self.subtitle = "Non-destructive workflow. Findings are evidence, not actions."
        items = [
            MenuItem("Target", target, status="available", icon="net"),
            MenuItem("Pause" if running and not paused else "Resume" if paused else "Start workflow",
                     "pause the stream" if running and not paused else
                     "continue" if paused else "recon → web → exposure → report",
                     status="available" if (running or target != "not set") else "unavailable",
                     enabled=running or target != "not set",
                     reason="set a target first", icon="power",
                     meta={"active": True}),
            MenuItem("Stop workflow", "cancel and close the dashboard",
                     status="available" if running or paused else "unavailable",
                     enabled=running or paused, reason="not running", icon="power"),
            MenuItem("Live console", state["phase"] if running else "open stream",
                     status="available" if target != "not set" else "unverified",
                     enabled=target != "not set", reason="set a target first",
                     icon="code"),
            MenuItem("Findings", f"{findings} recorded", status="available",
                     icon="logs"),
            MenuItem("Attack graph", f"{findings} nodes", status="available",
                     icon="net"),
            MenuItem("Report", "markdown evidence" if self.session.report_lines else "not ready",
                     status="available" if self.session.report_lines else "unverified",
                     icon="logs"),
            MenuItem("Dashboard", state["dashboard"] or "starts with a workflow",
                     status="available" if state["dashboard"] else "unverified",
                     icon="net"),
            MenuItem("How it works", "phases, evidence, limits", status="available",
                     icon="help"),
        ]
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Target":
            current = self.session.target.raw if self.session.target else self.target_text
            self.app.prompt("Strike target", "URL, host or IP[:port]", current,
                            self._set_target, max_len=200)
        elif item.label in ("Start workflow", "Resume", "Pause"):
            if self.session.paused:
                self.session.resume()
                self.app.toast("workflow resumed")
                self.app.push(StrikeLiveScreen(self.app))
            elif self.session.running:
                self.session.pause()
                self.app.toast("workflow paused")
                self.app.push(StrikeLiveScreen(self.app))
            else:
                self._start()
        elif item.label == "Stop workflow":
            self.session.stop()
            self.app.toast("workflow stopped")
            self.refresh()
        elif item.label == "Live console":
            self.app.push(StrikeLiveScreen(self.app))
        elif item.label == "Findings":
            self.app.push(StrikeFindingsScreen(self.app))
        elif item.label == "Attack graph":
            self.app.push(TextScreen(self.app, "Strike graph",
                                     self.session.graph_lines(), "Network / Strike / Graph"))
        elif item.label == "Report":
            lines = self.session.report_lines or ["Report is written at the end of the workflow."]
            self.app.push(TextScreen(self.app, "Strike report", lines,
                                     "Network / Strike / Report"))
        elif item.label == "Dashboard":
            lines = [
                "# Cinder Strike dashboard",
                self.session.snapshot()["dashboard"] or "No dashboard is running.",
                "",
                "Open it on a laptop or phone on the same",
                "network while the workflow is running.",
                "The URL contains a per-run token.",
            ]
            self.app.push(TextScreen(self.app, "Strike dashboard", lines,
                                     "Network / Strike / Dashboard"))
        elif item.label == "How it works":
            self.app.push(TextScreen(self.app, "Cinder Strike help", _HELP,
                                     "Network / Strike / Help"))

    def _set_target(self, text: str) -> None:
        if self.session.running or self.session.paused:
            self.app.toast("stop the workflow before changing the target")
            return
        value = text.strip()
        if not value:
            self.app.toast("target is empty")
            return
        try:
            target = strike.Target.parse(value)
        except strike.StrikeError as exc:
            self.app.toast(str(exc))
            return
        self.target_text = target.raw
        self.session.target = target
        self.app.toast(f"target {target.base_url}")
        self._build()

    def _start(self) -> None:
        value = self.target_text or (
            self.session.target.raw if self.session.target else "")
        if not value:
            self.app.toast("set a target first")
            return
        try:
            target = strike.Target.parse(value)
        except strike.StrikeError as exc:
            self.app.toast(str(exc))
            return
        self.app.require_active(
            target.host,
            f"Run the Cinder Strike workflow against {target.base_url}?\n\n"
            "Recon, HTTP, header, cookie, TLS and exposure checks are "
            "non-destructive. No credentials are extracted or used.",
            lambda: self._start_confirmed(target),
            confirm_key="STRIKE", confirm_label="Start Strike")

    def _start_confirmed(self, target: strike.Target) -> None:
        if self.app.radio_sim:
            self.app.toast("virtual device: workflow disabled")
            return
        self.session.start(target, self.app.paths)
        self.app.log.event("strike", "start", target=target.base_url)
        self.app.push(StrikeLiveScreen(self.app))


class StrikeLiveScreen(Screen):
    title = "Strike live"
    breadcrumb = "Network / Strike / Live"
    subtitle = "Real requests, real findings. Space pauses the stream."
    # Z/X/C/F are arrow aliases on most screens; here F means Findings.
    arrow_aliases = False

    def __init__(self, app):
        super().__init__(app)
        self.session = getattr(app, "strike_session", None)
        self._revision = -1
        self._last = 0.0

    def on_tick(self, now: float) -> bool:
        if self.session is None:
            return False
        if now - self._last < 0.2:
            return False
        self._last = now
        if self.session.revision != self._revision:
            self._revision = self.session.revision
            return True
        return False

    def hints(self):
        return [("space", "Pause/Resume"), ("f", "Findings"), ("x", "Stop"),
                ("esc", "Back")]

    def on_key(self, event) -> bool:
        if self.session is None:
            return False
        if event.key == "esc":
            self.app.back()
            return True
        if event.key == " " or event.key == "space":
            if self.session.paused:
                self.session.resume()
                self.app.toast("resumed")
            else:
                self.session.pause()
                self.app.toast("paused")
            self._revision = -1
            return True
        if event.key == "f":
            self.app.push(StrikeFindingsScreen(self.app))
            return True
        if event.key == "x":
            self.app.confirm("Stop Strike", "Cancel the running workflow?",
                             "Stop", self._stop, danger=True)
            return True
        return False

    def _stop(self) -> None:
        if self.session is not None:
            self.session.stop()
        self.app.toast("workflow stopped")
        self.app.back()

    def draw_body(self, c: Canvas) -> None:
        x0, y0, x1, y1 = self.body_rect()
        if self.session is None:
            c.text((x0, y0), "No workflow.", theme.BODY_FONT, theme.TEXT_DIM)
            return
        snap = self.session.snapshot()
        status = snap["status"].upper()
        head = f"{snap['target'] or 'no target'}   {snap['phase']}   {status}   {snap['elapsed']:.0f}s"
        c.text((x0, y0), c.fit(head, x1 - x0, theme.SMALL_FONT), theme.SMALL_FONT,
               theme.ACCENT if snap["status"] == "running" else theme.TEXT_DIM,
               bold=True)
        logs = snap["log"][-80:]
        visible = max(1, (y1 - y0 - 22) // theme.SMALL_FONT)
        lines = logs[-visible:]
        yy = y0 + 16
        for row in lines:
            text = f"{row['time']}  {row['text']}"
            colour = theme.TEXT
            if row["level"] == "red":
                colour = theme.RED
            elif row["level"] == "amber":
                colour = theme.AMBER
            elif row["level"] == "accent":
                colour = theme.ACCENT
            elif row["level"] == "dim":
                colour = theme.TEXT_FAINT
            c.text((x0, yy), c.fit(text, x1 - x0, theme.SMALL_FONT), theme.SMALL_FONT,
                   colour, mono=True)
            yy += theme.SMALL_FONT
        if snap["findings"]:
            c.text((x1, y0 + 16), f"{len(snap['findings'])} findings",
                   theme.SMALL_FONT, theme.AMBER, anchor="ra")
        if snap["status"] == "done":
            c.text((x0, y1 - 2), "complete · r report · esc back",
                   theme.SMALL_FONT, theme.TEXT_FAINT, anchor="lb")


class StrikeFindingsScreen(ListScreen):
    title = "Strike findings"
    breadcrumb = "Network / Strike / Findings"
    empty_text = "No findings yet. Start a workflow."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        session = getattr(self.app, "strike_session", None)
        findings = session.findings if session is not None else []
        items = []
        for finding in findings:
            status = {"critical": "degraded", "high": "degraded",
                      "medium": "unverified"}.get(finding.severity, "available")
            items.append(MenuItem(
                f"{finding.severity.upper():8}  {finding.title}",
                finding.asset,
                status=status, icon="shield", data=finding,
            ))
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if isinstance(item.data, strike.Finding):
            self.app.push(StrikeFindingScreen(self.app, item.data))


class StrikeFindingScreen(TextScreen):
    def __init__(self, app, finding: strike.Finding):
        super().__init__(app, f"{finding.id} {finding.title}",
                         strike.format_finding(finding),
                         "Network / Strike / Finding")
        self.finding = finding

    def hints(self):
        return [("up/down", "Scroll"), ("s", "Save note"), ("esc", "Back")]

    def on_key(self, event) -> bool:
        if event.key == "s":
            self.app.prompt("Save finding", "Name", self.finding.id,
                            self._save, max_len=80)
            return True
        return super().on_key(event)

    def _save(self, name: str) -> None:
        try:
            path = strike.save_finding_note(self.app.paths, self.finding, name)
        except OSError as exc:
            self.app.toast(str(exc))
            return
        self.app.toast(f"saved {path.name}")
