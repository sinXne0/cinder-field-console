"""BLE tracker detector screens."""

from __future__ import annotations

from ..hardware import tracker
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen


def _monitor(app) -> tracker.TrackerMonitor:
    monitor = getattr(app, "tracker_monitor", None)
    if monitor is None:
        monitor = tracker.TrackerMonitor(paths=app.paths)
        app.tracker_monitor = monitor
    return monitor


class TrackerScreen(ListScreen):
    title = "BLE Trackers"
    breadcrumb = "RF Ops / Trackers"
    subtitle = "Find My, Tile, SmartTag and Chipolo advertisements nearby."

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        monitor = _monitor(self.app)
        status = monitor.status()
        items = []
        if status["running"]:
            items.append(MenuItem(
                "Monitor", f"scan every {monitor.interval}s",
                status="available", icon="bt", meta={"active": True}))
            items.append(MenuItem("Stop monitor", "keep the history",
                                  status="available", icon="power"))
            items.append(MenuItem(
                "Trackers", f"{status['trackers']} seen · "
                f"{status['following']} following", status="available",
                icon="ir"))
            items.append(MenuItem("Scan now", f"last {status['last_scan']}",
                                  status="available", icon="net",
                                  meta={"active": True}))
        else:
            items.append(MenuItem(
                "Start monitor", status["available"],
                status="available", icon="bt", meta={"active": True}))
            items.append(MenuItem(
                "Trackers", f"{status['trackers']} seen · "
                f"{status['following']} following", status="available",
                icon="ir"))
            items.append(MenuItem("Scan once", "single 8s scan",
                                  status="available", icon="net",
                                  meta={"active": True}))
        items += [
            MenuItem("All BLE devices", f"{status['devices']} seen",
                     status="available", icon="usb"),
            MenuItem("Known devices", f"{status.get('known', 0)} marked",
                     status="available", icon="settings"),
            MenuItem("Settings", f"scan {monitor.seconds}s / every "
                     f"{monitor.interval}s", status="available", icon="settings"),
            MenuItem("Diagnostics", "btmon + adapter", status="available",
                     icon="shield"),
            MenuItem("How it works", "tracker patterns", status="available",
                     icon="help"),
        ]
        self.set_items(items, keep=True)

    def on_tick(self, now: float) -> bool:
        if super().on_tick(now):
            return True
        monitor = _monitor(self.app)
        alerts = monitor.take_alerts()
        if alerts:
            self.app.toast(alerts[0][:70])
            return True
        if int(now * 2) != int(getattr(self, "_last", 0) * 2):
            self._last = now
            self._build()
            return True
        return False

    def on_activate(self, item: MenuItem) -> None:
        monitor = _monitor(self.app)
        if item.label == "Start monitor":
            ok, why = tracker.available()
            if not ok:
                self.app.toast(why)
                return
            self.app.require_active(
                "", "Start a BLE scan loop looking for tracker advertisements. "
                    "It sends BLE scan requests and keeps a local history.",
                lambda: self._start(monitor))
        elif item.label == "Stop monitor":
            monitor.stop()
            self.app.toast("tracker monitor stopped")
            self._build()
        elif item.label == "Scan now" or item.label == "Scan once":
            ok, why = tracker.available()
            if not ok:
                self.app.toast(why)
                return
            self.app.require_active(
                "", "Run one BLE tracker scan. It sends BLE scan requests.",
                lambda: self._scan(monitor))
        elif item.label == "Trackers":
            self.app.push(TrackerListScreen(self.app, monitor, trackers_only=True))
        elif item.label == "All BLE devices":
            self.app.push(TrackerListScreen(self.app, monitor, trackers_only=False))
        elif item.label == "Known devices":
            self.app.push(TrackerKnownScreen(self.app, monitor))
        elif item.label == "Settings":
            self.app.prompt("Tracker scan", "Interval seconds (10-120)",
                            str(monitor.interval),
                            lambda text: self._interval(monitor, text))
        elif item.label == "Diagnostics":
            self.app.push(TextScreen(self.app, "Tracker diagnostics",
                                     monitor.lines() + [""] + tracker.lines(),
                                     "RF Ops / Trackers / Diagnostics"))
        elif item.label == "How it works":
            self.app.push(TextScreen(self.app, "BLE trackers", _help_lines(),
                                     "RF Ops / Trackers / Help"))

    def _start(self, monitor: tracker.TrackerMonitor) -> None:
        monitor.start()
        self.app.toast("tracker monitor started")
        self._build()

    def _scan(self, monitor: tracker.TrackerMonitor) -> None:
        self.start("BLE tracker scan", lambda job: monitor.scan_once(job),
                   on_done=lambda rows: self.app.toast(
                       f"{len(rows)} BLE advertisements"),
                   timeout=45)
        self._build()

    def _interval(self, monitor: tracker.TrackerMonitor, text: str) -> None:
        try:
            monitor.interval = max(10, min(120, int(text.strip())))
        except ValueError:
            self.app.toast("interval must be a number")
            return
        self.app.toast(f"scan every {monitor.interval}s")
        self._build()


class TrackerListScreen(ListScreen):
    breadcrumb = "RF Ops / Trackers"

    def __init__(self, app, monitor: tracker.TrackerMonitor,
                 trackers_only: bool = True):
        super().__init__(app)
        self.monitor = monitor
        self.trackers_only = trackers_only
        self.title = "Trackers" if trackers_only else "All BLE devices"
        self._build()

    def _build(self) -> None:
        if self.trackers_only:
            rows = self.monitor.trackers()
        else:
            rows = sorted(self.monitor.devices.values(),
                          key=lambda row: (not row.is_tracker,
                                           row.rssi is None,
                                           -(row.rssi or -999)))
        items = []
        for row in rows:
            prefix = "!" if row.following else ("+" if row.is_tracker else " ")
            items.append(MenuItem(
                prefix + " " + row.display,
                f"{row.kind}  {row.rssi or 0}dBm  {row.hits}x"
                + ("  known" if row.known else ""),
                status="available" if not row.following else "degraded",
                icon="ir" if row.is_tracker else "bt", data=row))
        if not items:
            items = [MenuItem("None seen", "run a scan first",
                              status="unverified", icon="bt", enabled=False)]
        self.set_items(items, keep=False)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.data is not None:
            self.app.push(TrackerDeviceScreen(self.app, self.monitor, item.data))


class TrackerDeviceScreen(ListScreen):
    breadcrumb = "RF Ops / Trackers / Device"

    def __init__(self, app, monitor: tracker.TrackerMonitor,
                 row: tracker.TrackerDevice):
        super().__init__(app)
        self.monitor = monitor
        self.row = row
        self.title = row.display
        self._build()

    def _build(self) -> None:
        label = "Mark unknown" if self.row.known else "Mark known"
        detail = "stop alerting on this device" if not self.row.known else "alert again"
        items = [
            MenuItem(label, detail, status="available", icon="settings"),
            MenuItem("Details", "raw advertisement", status="available",
                     icon="logs"),
        ]
        self.set_items(items, keep=False)

    def on_activate(self, item: MenuItem) -> None:
        if item.label in ("Mark known", "Mark unknown"):
            known = item.label == "Mark known"
            self.monitor.mark_known(self.row.address, known)
            self.app.toast(f"{self.row.address} {'known' if known else 'unknown'}")
            self.app.back()
        elif item.label == "Details":
            self.app.push(TextScreen(self.app, "Tracker device",
                                     _device_lines(self.row),
                                     "RF Ops / Trackers / Device"))


class TrackerKnownScreen(ListScreen):
    title = "Known trackers"
    breadcrumb = "RF Ops / Trackers / Known"
    subtitle = "Known devices are kept in the history but never flagged."

    def __init__(self, app, monitor: tracker.TrackerMonitor):
        super().__init__(app)
        self.monitor = monitor
        self._build()

    def on_enter(self) -> None:
        self.refresh()

    def _build(self) -> None:
        rows = [row for row in self.monitor.devices.values() if row.known]
        items = [MenuItem(row.display, f"{row.kind}  {row.address}",
                          status="available", icon="settings", data=row)
                 for row in sorted(rows, key=lambda row: row.display.lower())]
        if not items:
            items = [MenuItem("No known devices", "mark one from a tracker",
                              status="unverified", icon="settings", enabled=False)]
        self.set_items(items, keep=False)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.data is not None:
            self.app.push(TrackerDeviceScreen(self.app, self.monitor, item.data))


def _device_lines(row: tracker.TrackerDevice) -> list[str]:
    lines = [
        f"# {row.display}",
        f"address     {row.address}",
        f"type        {row.address_type}",
        f"kind        {row.kind}",
        f"company     {row.company or '-'}",
        f"company id  {row.company_id if row.company_id is not None else '-'}",
        f"rssi        {row.rssi or 0} dBm",
        f"sightings   {row.hits}",
        f"first       {row.first_text}",
        f"last        {row.last_text}",
        f"following   {row.following}",
        "",
        "# service UUIDs",
    ]
    lines += row.service_uuids or ["none"]
    lines += ["", "# advertising data", row.data_hex or "none"]
    if row.is_tracker:
        lines += ["", "This advertisement matches a known tracker pattern.",
                  "RSSI is a rough distance indicator; rotating addresses",
                  "can make the same tracker look new."]
    return lines


def _help_lines() -> list[str]:
    return [
        "# BLE tracker detector",
        "Devices that broadcast tracker advertisements",
        "are classified from their public advertising data:",
        "",
        "  Find My  Apple company 0x004C, type 0x12",
        "  Tile     Tile name/manufacturer data",
        "  SmartTag Samsung with service UUID 0xFD5A",
        "  Chipolo  Chipolo name/manufacturer data",
        "",
        "A device is marked FOLLOWING when it has been",
        "seen at least 3 times over 60 seconds and is still",
        "stronger than -85 dBm.",
        "",
        "Apple and Samsung use one company ID for many",
        "products, so company alone is not enough.",
        "",
        "The scan is active BLE discovery; every start and",
        "single scan is confirmed. Nothing pairs or connects.",
    ]
