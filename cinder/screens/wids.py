"""Rogue AP / WIDS screen: baseline diff + passive monitor-mode alerts."""

from __future__ import annotations

import contextlib
import time

from ..hardware import posture, wids
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen

_HELP = [
    "# Rogue AP / WIDS",
    "Two passive checks in one screen.",
    "",
    "# Baseline diff",
    "Save a baseline of known BSSIDs, SSIDs,",
    "security and channels from the cached scan.",
    "Later scans flag:",
    "- newer BSSID advertising a known SSID",
    "- same SSID with weaker security (evil twin)",
    "- known BSSID security downgrade",
    "- known BSSID SSID/channel change",
    "",
    "# Monitor WIDS",
    "With a monitor-capable USB adapter this",
    "passively listens for 802.11 management",
    "frames and raises alerts for:",
    "- deauth floods (12+ frames in 5s)",
    "- disassoc floods (10+ frames in 5s)",
    "- evil-twin beacons / security downgrades",
    "",
    "Keys: A analyze cache, B save baseline,",
    "M start/stop monitor, Enter details.",
    "",
    "# Safety",
    "Receive-only. Starting monitor mode",
    "changes the adapter state and is confirmed.",
    "No frames are transmitted.",
]


class WidsScreen(ListScreen):
    title = "Rogue AP / WIDS"
    breadcrumb = "Field / Rogue AP / WIDS"
    subtitle = "Passive rogue AP detection, deauth flood and baseline alerts."
    key_hints = (("up/down", "Move"), ("enter", "Open"), ("a", "Analyze"),
                 ("m", "Monitor"), ("r", "Refresh"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.scan_alerts: list[wids.Alert] = []
        self.baseline_count = 0
        self._last_revision = -1
        self._last_poll = 0.0

    def on_enter(self) -> None:
        self._refresh_baseline()
        if self.app.radio_sim and not self.scan_alerts:
            self._analyze(quiet=True)
        else:
            self._build()

    def refresh(self) -> None:
        self._refresh_baseline()
        self._build()
        self.app.invalidate()

    def _refresh_baseline(self) -> None:
        self.baseline_count = wids.baseline_info(self.app.paths)["count"]

    def _monitor(self):
        return getattr(self.app, "wids_monitor", None)

    def _monitor_alerts(self) -> list[wids.Alert]:
        monitor = self._monitor()
        if monitor is None or not getattr(monitor, "running", False):
            return []
        snap = monitor.snapshot()
        rows: list[wids.Alert] = []
        for raw in snap.get("alerts") or []:
            try:
                rows.append(wids.Alert(
                    severity=str(raw.get("severity") or "info"),
                    kind=str(raw.get("kind") or "monitor"),
                    title=str(raw.get("title") or "Monitor alert"),
                    detail=str(raw.get("detail") or ""),
                    bssid=str(raw.get("bssid") or ""),
                    ssid=str(raw.get("ssid") or ""),
                    ts=float(raw.get("ts") or 0.0),
                ))
            except (TypeError, ValueError):
                continue
        return rows

    def _all_alerts(self) -> list[wids.Alert]:
        merged: dict[tuple, wids.Alert] = {}
        for alert in [*self.scan_alerts, *self._monitor_alerts()]:
            key = (alert.kind, alert.bssid, alert.ssid, alert.title)
            merged[key] = alert
        return sorted(merged.values(),
                      key=lambda item: (wids.SEVERITY_ORDER.get(item.severity, 9),
                                        -item.ts))

    def _build(self) -> None:
        monitor = self._monitor()
        running = bool(monitor is not None and getattr(monitor, "running", False))
        alerts = self._all_alerts()
        stats = wids.alerts_summary(alerts)
        base = wids.baseline_info(self.app.paths)
        self.baseline_count = base["count"]
        monitor_text = "running" if running else "stopped"
        if running:
            snap = monitor.snapshot()
            monitor_text = (f"{snap.get('frames', 0)} frames · "
                            f"{snap.get('deauth', 0)} deauth")
        self.subtitle = (
            f"{stats['total']} alerts ({stats['high']} high) · "
            f"baseline {base['count']} APs · monitor {monitor_text}"
        )
        sim = self.app.radio_sim
        items = [
            MenuItem("Start monitor WIDS" if not running else "Stop monitor WIDS",
                     monitor_text,
                     status="available" if not running else "verified",
                     icon="shield", meta={"active": not running}),
            MenuItem("Analyze cached scan", "baseline + evil-twin checks",
                     status="available", icon="wifi"),
            MenuItem("Save baseline", f"replace {base['count']} known BSSIDs",
                     status="available", icon="logs"),
            MenuItem("Baseline", f"{base['count']} BSSIDs"
                     + (f" · {base['saved']}" if base.get("saved") else ""),
                     status="available", icon="shield"),
            MenuItem("Report", f"{stats['total']} alerts",
                     status="available", icon="logs"),
            MenuItem("Help / safety", "passive WIDS", status="available",
                     icon="help"),
        ]
        for alert in alerts:
            items.append(MenuItem(
                f"[{alert.severity}] {alert.title}",
                (f"{alert.ssid} · {alert.bssid}" if alert.ssid and alert.bssid
                 else alert.ssid or alert.bssid or alert.detail),
                status="error" if alert.severity in ("critical", "high")
                else "unverified" if alert.severity == "medium" else "available",
                icon="shield" if alert.severity in ("critical", "high") else "wifi",
                data=alert,
            ))
        if not alerts:
            items.append(MenuItem(
                "No anomalies", "run Analyze or start monitor" if not sim
                else "simulator baseline clean",
                status="unverified", enabled=False, icon="shield"))
        self.set_items(items, keep=True)

    def _analyze(self, quiet: bool = False) -> None:
        if self.app.radio_sim:
            self._finish_analyze(wids.sim_rows(), quiet)
            return

        def work(job):
            job.log("# analyzing cached Wi-Fi scan")
            rows = posture.cached_postures()
            job.log(f"+ {len(rows)} APs")
            job.progress(1.0, "done")
            return rows

        self.start("WIDS analyze", work,
                   on_done=lambda rows: self._finish_analyze(rows, quiet),
                   timeout=30)

    def _finish_analyze(self, rows, quiet: bool = False) -> None:
        rows = list(rows or [])
        baseline = wids.load_baseline(self.app.paths)
        if self.app.radio_sim and not baseline:
            baseline = wids.sim_baseline()
            self.scan_alerts = wids.detect(rows, baseline)
            # Add the simulated monitor alerts for a representative view.
            self.scan_alerts = wids.detect(rows, baseline,
                                           wids.sim_alerts())
        else:
            self.scan_alerts = wids.detect(rows, baseline)
        self._refresh_baseline()
        if not quiet:
            self.app.log.event("wids", "analyze", alerts=len(self.scan_alerts),
                               ok=True)
            self.app.toast(f"{len(self.scan_alerts)} alerts · {len(rows)} APs")
        self._build()
        self.app.invalidate()

    def _save_baseline(self) -> None:
        if self.app.radio_sim:
            self._finish_baseline(wids.sim_rows())
            return

        def work(job):
            job.log("# reading cached Wi-Fi scan for baseline")
            return posture.cached_postures()

        self.start("WIDS baseline", work, on_done=self._finish_baseline,
                   timeout=30)

    def _finish_baseline(self, rows) -> None:
        rows = list(rows or [])
        if not rows:
            self.app.toast("no scan data; run Wi-Fi scan first")
            return
        try:
            path, count = wids.save_baseline(self.app.paths, rows)
        except OSError as exc:
            self.app.toast(f"baseline failed: {exc}"[:60])
            return
        self.app.log.event("wids", "baseline", count=count, ok=True,
                           file=path.name)
        self.app.toast(f"baseline saved: {count} APs")
        self._refresh_baseline()
        self._build()
        self.app.invalidate()

    def _toggle_monitor(self) -> None:
        monitor = self._monitor()
        if monitor is not None and getattr(monitor, "running", False):
            with contextlib.suppress(OSError, RuntimeError):
                monitor.stop()
            self.app.wids_monitor = None
            self.app.log.event("wids", "monitor_stop", ok=True)
            self.app.toast("monitor WIDS stopped")
            self._build()
            return
        if self.app.radio_sim:
            self.app.wids_monitor = wids.SimWidsMonitor()
            self._last_revision = -1
            self.app.toast("simulator monitor running")
            self._build()
            return
        self.app.require_active(
            "", "Start passive monitor-mode WIDS? Cinder puts a monitor-capable "
                "adapter into monitor mode and listens for deauth/disassoc floods "
                "and rogue beacons. It transmits no frames, and restores the "
                "adapter when stopped.",
            self._start_monitor, confirm_label="Start")

    def _start_monitor(self) -> None:
        baseline = wids.load_baseline(self.app.paths)

        def work(job):
            job.log("# starting passive WIDS monitor")
            monitor = wids.WidsMonitor(baseline=baseline)
            monitor.start()
            if getattr(job, "cancel_event", None) is not None and job.cancel_event.is_set():
                monitor.stop()
                job.log("!cancelled")
                return None
            job.log(f"+ monitor interface {monitor.iface}")
            job.progress(1.0, "running")
            return monitor

        self.start("WIDS monitor", work, on_done=self._started, timeout=35)

    def _started(self, monitor) -> None:
        if monitor is None:
            self._build()
            self.app.invalidate()
            return
        self.app.wids_monitor = monitor
        self._last_revision = -1
        self.app.log.event("wids", "monitor_start", ok=True)
        self.app.toast("monitor WIDS running")
        self._build()
        self.app.invalidate()

    def on_key(self, event) -> bool:
        if event.key == "a":
            self._analyze()
            return True
        if event.key == "m":
            self._toggle_monitor()
            return True
        if event.key == "b":
            self._save_baseline()
            return True
        return super().on_key(event)

    def on_tick(self, now: float) -> bool:
        changed = super().on_tick(now)
        monitor = self._monitor()
        if monitor is None or not getattr(monitor, "running", False):
            return changed
        if now - self._last_poll < 0.35:
            return changed
        self._last_poll = now
        snap = monitor.snapshot()
        revision = int(snap.get("revision") or 0)
        if revision != self._last_revision:
            self._last_revision = revision
            self._build()
            return True
        return changed

    def on_removed(self) -> None:
        pending = self.job
        monitor = self._monitor()
        if monitor is not None:
            with contextlib.suppress(OSError, RuntimeError):
                monitor.stop()
            self.app.wids_monitor = None
        super().on_removed()
        if (pending is not None and pending.done and pending.result is not None
                and pending.result is not self.app.wids_monitor):
            with contextlib.suppress(OSError, RuntimeError):
                pending.result.stop()

    def on_activate(self, item: MenuItem) -> None:
        if item.label in ("Start monitor WIDS", "Stop monitor WIDS"):
            self._toggle_monitor()
        elif item.label == "Analyze cached scan":
            self._analyze()
        elif item.label == "Save baseline":
            self._save_baseline()
        elif item.label == "Baseline":
            base = wids.baseline_info(self.app.paths)
            lines = ["# WIDS baseline", f"saved  {base.get('saved') or 'never'}",
                     f"BSSIDs {base['count']}", ""]
            baseline = wids.load_baseline(self.app.paths)
            for bssid, row in sorted(baseline.items()):
                lines.append(f"{bssid}  {row.get('ssid') or '<hidden>'}  "
                             f"{row.get('security')}  ch{row.get('channel') or '?'}")
            if not baseline:
                lines.append("No baseline saved yet. Press b after a Wi-Fi scan.")
            self.app.push(TextScreen(self.app, "WIDS baseline", lines,
                                     "Field / Rogue AP / WIDS / Baseline"))
        elif item.label == "Report":
            self.app.push(TextScreen(
                self.app, "WIDS report",
                wids.lines(self._all_alerts(),
                           wids.load_baseline(self.app.paths)
                           if not self.app.radio_sim else wids.sim_baseline()),
                "Field / Rogue AP / WIDS / Report"))
        elif item.label == "Help / safety":
            self.app.push(TextScreen(self.app, "WIDS help", _HELP,
                                     "Field / Rogue AP / WIDS / Help"))
        elif isinstance(item.data, wids.Alert):
            alert = item.data
            lines = [
                f"# [{alert.severity}] {alert.title}",
                f"kind    {alert.kind}",
                f"ssid    {alert.ssid or '-'}",
                f"bssid   {alert.bssid or '-'}",
                f"time    {time_text(alert.ts)}",
                "",
                alert.detail,
            ]
            self.app.push(TextScreen(self.app, "WIDS alert", lines,
                                     "Field / Rogue AP / WIDS / Alert"))


def time_text(ts: float) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
    except (OSError, ValueError):
        return "-"
