"""RF Sensors screen: rtl_433 passive decoding on an RTL-SDR dongle."""

from __future__ import annotations

import contextlib
import time

from ..hardware import rfsensors
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen

_HELP = [
    "# RF Sensors (rtl_433)",
    "Passive receiver for 315/433/868/915 MHz",
    "sensors, remotes and TPMS on an RTL-SDR",
    "dongle. Nothing is transmitted.",
    "",
    "# Device classes",
    "- weather stations (temp/humidity/rain)",
    "- tire-pressure monitors",
    "- door/window contacts, remotes, smoke",
    "- utility / energy meters",
    "- other rtl_433 decoders",
    "",
    "# Keys",
    "X  start/stop capture (confirmed)",
    "F  frequency band (433.92/315/915/868.3)",
    "E  export readings to loot/rf433",
    "R  refresh    Enter  reading details",
    "",
    "# Notes",
    "Requires the rtl-433 package and an",
    "RTL-SDR USB dongle on the CardputerZero",
    "USB host port. Use System -> Toolchain",
    "to check or install rtl_433.",
    "Only receive passive radio signals you",
    "are authorized to monitor.",
]


class RfSensorsScreen(ListScreen):
    arrow_aliases = False  # x/f are commands; use Fn+arrows for the menu
    title = "RF Sensors"
    breadcrumb = "Field / RF Sensors"
    subtitle = "rtl_433 passive decoding: weather, TPMS, remotes and meters."
    key_hints = (("up/down", "Move"), ("enter", "Details"), ("x", "Start/Stop"),
                 ("f", "Band"), ("e", "Export"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.freq = "433.92M"
        self.readings: list[rfsensors.SensorReading] = []
        self.state = "idle"
        self.last_error = ""
        self._last_revision = -1
        self._last_poll = 0.0

    def _session(self):
        return getattr(self.app, "rf_sensor_session", None)

    def on_enter(self) -> None:
        session = self._session()
        if session is not None:
            self.freq = str(getattr(session, "freq", self.freq) or self.freq)
            self._poll(session)
        elif self.app.radio_sim:
            self.readings = rfsensors.sim_readings()
            self.state = "simulated"
        self._build()

    def refresh(self) -> None:
        session = self._session()
        if session is not None:
            self._poll(session)
        elif self.app.radio_sim:
            self.readings = rfsensors.sim_readings()
        self._build()
        self.app.invalidate()

    def _poll(self, session) -> None:
        snap = session.snapshot()
        self.state = str(snap.get("state") or "idle")
        self.last_error = str(snap.get("error") or "")
        self.freq = str(snap.get("freq") or self.freq)
        self.readings = rfsensors.load_readings(snap.get("readings") or [])
        self._last_revision = int(snap.get("revision") or 0)

    def _build(self) -> None:
        session = self._session()
        running = bool(session is not None and getattr(session, "running", False))
        self.subtitle = (
            f"{self.freq} · {len(self.readings)} devices · "
            f"{'capturing' if running else self.state}"
        )
        cap = self.app.caps.get("rfsensors")
        status = cap.status if cap is not None else "unverified"
        detail = cap.detail if cap is not None else "simulator"
        can_start = self.app.radio_sim or status in ("ready", "verified", "unverified")
        items = [
            MenuItem("Stop capture" if running else "Start rtl_433",
                     f"receiving {self.freq}" if running else
                     ("passive RTL-SDR decode" if can_start else detail),
                     status=("verified" if running else "available") if can_start
                     else "unavailable",
                     enabled=(running or can_start),
                     reason="" if can_start else detail,
                     icon="power", meta={"active": not running}),
            MenuItem("Frequency band", self.freq, status="available", icon="wifi"),
            MenuItem("Export readings", "JSON to loot/rf433",
                     status="available" if self.readings else "unavailable",
                     enabled=bool(self.readings), reason="no readings yet",
                     icon="logs"),
            MenuItem("Report", "all decoded devices",
                     status="available", icon="logs"),
            MenuItem("Help / safety", "rtl_433 workflow", status="available",
                     icon="help"),
        ]
        if self.last_error:
            items.append(MenuItem("Last error", self.last_error[:60],
                                  status="error", enabled=False, icon="shield"))
        for row in self.readings:
            items.append(MenuItem(
                f"{row.kind}: {row.display}",
                row.detail,
                status="available" if row.kind in ("Weather", "Meter")
                else "unverified" if row.kind == "Sensor" else "available",
                icon={"Weather": "wifi", "TPMS": "wifi", "Remote": "ir",
                      "Meter": "power"}.get(row.kind, "net"),
                data=row,
            ))
        if not self.readings:
            items.append(MenuItem(
                "No readings yet",
                "start capture and wait for a device" if not self.app.radio_sim
                else "simulator fixture", status="unverified", enabled=False,
                icon="wifi"))
        self.set_items(items, keep=True)

    def on_key(self, event) -> bool:
        if event.key == "x":
            self._toggle()
            return True
        if event.key == "f":
            self._cycle_band()
            return True
        if event.key == "e":
            self._export()
            return True
        if event.key in ("?", "h"):
            self.app.push(TextScreen(self.app, "RF Sensors help", _HELP,
                                     "Field / RF Sensors / Help"))
            return True
        return super().on_key(event)

    def _cycle_band(self) -> None:
        names = [row[0] for row in rfsensors.BANDS]
        try:
            index = names.index(self.freq)
        except ValueError:
            index = -1
        self.freq = names[(index + 1) % len(names)]
        session = self._session()
        if session is not None and getattr(session, "running", False):
            self._stop_session()
            self.app.toast(f"stopped; band {self.freq} selected")
        else:
            self.app.toast(f"band {self.freq}")
        self._build()
        self.app.invalidate()

    def _toggle(self) -> None:
        session = self._session()
        if session is not None and getattr(session, "running", False):
            self._stop_session()
            self._build()
            return
        if self.app.radio_sim:
            sim = rfsensors.SimSensorSession(self.freq)
            self.app.rf_sensor_session = sim
            self._poll(sim)
            self.app.toast("simulator capture running")
            self._build()
            return
        if not rfsensors.available():
            self.app.toast("rtl_433 missing; see Toolchain")
            return
        self.app.require_active(
            "", f"Start passive rtl_433 capture on {self.freq}? It opens the "
                "RTL-SDR dongle and receives only; no RF is transmitted.",
            self._start_session, confirm_label="Start")

    def _start_session(self) -> None:
        def work(job):
            job.log(f"# starting rtl_433 on {self.freq}")
            session = rfsensors.SensorSession(freq=self.freq)
            session.start(job)
            time.sleep(0.4)
            if getattr(job, "cancel_event", None) is not None and job.cancel_event.is_set():
                session.stop()
                job.log("!cancelled")
                return None
            if session.state == "error":
                raise rfsensors.RfSensorError(session.error or "rtl_433 failed")
            job.progress(1.0, "running")
            return session

        self.start("rtl_433 start", work, on_done=self._started, timeout=20)

    def _started(self, session) -> None:
        if session is None:
            self._build()
            self.app.invalidate()
            return
        self.app.rf_sensor_session = session
        self.app.log.event("rfsensors", "start", freq=self.freq, ok=True)
        self._last_revision = -1
        self._poll(session)
        self.app.toast(f"rtl_433 capturing {self.freq}")
        self._build()
        self.app.invalidate()

    def _stop_session(self) -> None:
        session, self.app.rf_sensor_session = self._session(), None
        if session is not None:
            snap = session.snapshot()
            self.readings = rfsensors.load_readings(snap.get("readings") or [])
            with contextlib.suppress(OSError, RuntimeError):
                session.stop()
            self.app.log.event("rfsensors", "stop", packets=snap.get("packets", 0),
                               ok=True)
        self.state = "idle"
        self.app.toast("capture stopped")

    def _export(self) -> None:
        if not self.readings:
            self.app.toast("no readings to export")
            return
        try:
            path = rfsensors.save_readings(self.app.paths, self.readings,
                                           self.freq)
        except OSError as exc:
            self.app.toast(f"export failed: {exc}"[:60])
            return
        self.app.log.event("rfsensors", "export", file=path.name,
                           count=len(self.readings), ok=True)
        self.app.toast(f"saved {path.name}")

    def on_tick(self, now: float) -> bool:
        changed = super().on_tick(now)
        session = self._session()
        if session is None or not getattr(session, "running", False):
            return changed
        if now - self._last_poll < 0.5:
            return changed
        self._last_poll = now
        snap = session.snapshot()
        revision = int(snap.get("revision") or 0)
        if revision != self._last_revision:
            self._poll(session)
            self._build()
            return True
        return changed

    def on_removed(self) -> None:
        pending = self.job
        session = self._session()
        if session is not None:
            self.app.rf_sensor_session = None
            with contextlib.suppress(OSError, RuntimeError):
                session.stop()
        super().on_removed()
        if (pending is not None and pending.done and pending.result is not None
                and pending.result is not self.app.rf_sensor_session):
            with contextlib.suppress(OSError, RuntimeError):
                pending.result.stop()

    def on_activate(self, item: MenuItem) -> None:
        if item.label in ("Start rtl_433", "Stop capture"):
            self._toggle()
        elif item.label == "Frequency band":
            self._cycle_band()
        elif item.label == "Export readings":
            self._export()
        elif item.label == "Report":
            self.app.push(TextScreen(
                self.app, "RF sensor report",
                rfsensors.lines(self.readings, self.freq),
                "Field / RF Sensors / Report"))
        elif item.label == "Help / safety":
            self.app.push(TextScreen(self.app, "RF Sensors help", _HELP,
                                     "Field / RF Sensors / Help"))
        elif isinstance(item.data, rfsensors.SensorReading):
            row = item.data
            lines = [
                f"# {row.display}",
                f"class     {row.kind}",
                f"model     {row.model}",
                f"id        {row.id or '-'}  channel {row.channel or '-'}",
                f"time      {row.time_text}",
                f"freq      {row.freq or '?'} MHz",
                f"rssi      {row.rssi if row.rssi is not None else '?'} dBm"
                + (f"  snr {row.snr:.1f}" if row.snr is not None else ""),
            ]
            if row.temperature_c is not None:
                lines.append(f"temp      {row.temperature_c:.1f} °C")
            if row.humidity is not None:
                lines.append(f"humidity  {row.humidity:.0f} %")
            if row.battery_ok is not None:
                lines.append(f"battery   {'ok' if row.battery_ok else 'low'}")
            if row.code:
                lines.append(f"code      {row.code}")
            if row.command:
                lines.append(f"command   {row.command}")
            if row.extras:
                lines += ["", "# extra fields"]
                lines += [f"{key} = {value}"
                          for key, value in row.extras.items()]
            self.app.push(TextScreen(self.app, "RF reading", lines,
                                     "Field / RF Sensors / Reading"))
