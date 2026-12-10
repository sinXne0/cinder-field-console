"""People Radar screen: Wi-Fi motion field plus BLE range tracking."""

from __future__ import annotations

import math
import time

from .. import theme
from ..hardware import peopleradar, wifi
from ..ui.canvas import Canvas
from ..ui.widgets import MenuItem
from .base import ListScreen, Screen, TextScreen

_HELP = [
    "# People Radar",
    "",
    "# Motion",
    "Cinder samples the RSSI of the AP it is",
    "connected to. Movement in the room changes",
    "the multipath and raises the motion score.",
    "No packets are injected. This is passive.",
    "",
    "# Range target",
    "The internal Bluetooth adapter scans for",
    "BLE devices. Select a phone, watch or",
    "earbuds to lock it as a target. Cinder",
    "estimates range from its RSSI.",
    "",
    "# What it can and cannot do",
    "It detects movement, and range to a BLE",
    "device. A single antenna cannot give",
    "bearing or bare-person distance. The",
    "target blip is range-only; 'RANGE ONLY'",
    "is shown on the radar.",
    "",
    "# Calibration",
    "Put the selected device at a known distance",
    "and use Calibrate. This sets the 1m RSSI",
    "reference for the distance estimate.",
    "",
    "# Limits",
    "Wi-Fi motion is sensitive to fans, curtains",
    "and people moving. It cannot detect a person",
    "sitting completely still. BLE range is noisy",
    "and depends on the device's antenna and body",
    "shielding.",
]

_START_TEXT = (
    "Start passive Wi-Fi motion sensing and BLE scanning?\n\n"
    "Cinder will read the RSSI of the connected AP and scan for nearby BLE "
    "devices. It does not inject packets, pair, connect or collect identity "
    "data. The BLE scan is active and uses the normal Bluetooth adapter."
)


def _vitals_summary(snap: dict) -> str:
    csi_state = snap.get("csi") or {}
    vitals = csi_state.get("vitals") or {}
    if not csi_state.get("fresh"):
        return "no C6 packets"
    bits = []
    if vitals.get("breathing_bpm"):
        bits.append(f"BR {vitals['breathing_bpm']:.0f}")
    if vitals.get("heart_bpm"):
        bits.append(f"HR {vitals['heart_bpm']:.0f}")
    if vitals.get("presence"):
        bits.append("present")
    return " · ".join(bits) or "C6 fresh"


def _room_summary(snap: dict) -> str:
    room = snap.get("room") or {}
    if room.get("name"):
        return f"{room['name']} · {room.get('confidence', 0):.0f}%"
    return f"{len(room.get('aps') or [])} APs · unlabeled"


class PeopleRadarScreen(ListScreen):
    title = "People Radar"
    breadcrumb = "Field / Radar"
    subtitle = "Wi-Fi motion field + BLE range tracking."
    key_hints = (("up/down", "Move"), ("enter", "Select"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.session = self._session()

    def _session(self) -> peopleradar.PeopleRadar:
        current = getattr(self.app, "people_radar", None)
        if current is None:
            current = peopleradar.PeopleRadar(self.app.paths,
                                              sim=self.app.radio_sim)
            self.app.people_radar = current
        return current

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_tick(self, now: float) -> bool:
        return self.session.running

    def _build(self) -> None:
        snap = self.session.snapshot()
        status, detail = (("ready", "Simulated motion + BLE range")
                          if self.app.radio_sim else peopleradar.capability())
        target = snap["selected"]
        if self.session.running:
            if target and target.get("distance"):
                self.subtitle = (f"{target['distance']:.1f}m range · "
                                 f"motion {snap['motion']:.0f}%")
            else:
                self.subtitle = f"motion {snap['motion']:.0f}% · no BLE target"
        else:
            self.subtitle = detail
        items = [
            MenuItem("Status", "running" if self.session.running else status,
                     status="available" if self.session.running else "unverified",
                     icon="wifi"),
            MenuItem("Start radar" if not self.session.running else "Stop radar",
                     "start sensing" if not self.session.running else "stop and release",
                     status="available" if self.session.running or status == "ready"
                     else "degraded",
                     enabled=self.session.running or status == "ready",
                     reason=detail, icon="power", meta={"active": True}),
            MenuItem("Live radar", "motion field + target",
                     status="available" if self.session.running else "unverified",
                     enabled=self.session.running, reason="start the radar",
                     icon="net"),
            MenuItem("Targets", f"{len(snap['targets'])} BLE devices",
                     status="available" if self.session.running else "unverified",
                     enabled=self.session.running, reason="start the radar",
                     icon="bt"),
            MenuItem("Calibrate range", "set 1m reference",
                     status="available" if target else "unverified",
                     enabled=bool(target), reason="select a BLE target first",
                     icon="settings"),
            MenuItem("C6 vitals", _vitals_summary(snap),
                     status="available" if snap.get("csi", {}).get("fresh") else "unverified",
                     enabled=self.session.running,
                     reason="start the radar", icon="bt"),
            MenuItem("Room / APs", _room_summary(snap),
                     status="available" if snap.get("room", {}).get("name") else "unverified",
                     enabled=self.session.running,
                     reason="start the radar", icon="wifi"),
            MenuItem("Web radar", snap["dashboard"] or "starts with the radar",
                     status="available" if snap["dashboard"] else "unverified",
                     enabled=bool(snap["dashboard"]),
                     reason="start the radar first", icon="net"),
            MenuItem("How it works", "motion, range and limits", status="available",
                     icon="help"),
        ]
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label in ("Start radar", "Stop radar"):
            if self.session.running:
                self.session.stop()
                self.app.toast("radar stopped")
                self.refresh()
            else:
                self.app.confirm("People Radar", _START_TEXT, "Start",
                                 self._start, danger=False, confirm_key="RADAR")
        elif item.label == "Live radar":
            self.app.push(PeopleRadarLiveScreen(self.app))
        elif item.label == "Targets":
            self.app.push(RadarTargetsScreen(self.app))
        elif item.label == "Calibrate range":
            self._calibrate()
        elif item.label == "C6 vitals":
            self.app.push(RadarVitalsScreen(self.app))
        elif item.label == "Room / APs":
            self.app.push(RadarRoomScreen(self.app))
        elif item.label == "Web radar":
            snap = self.session.snapshot()
            self.app.push(TextScreen(self.app, "Radar web view", [
                "# People Radar web view",
                snap["dashboard"] or "No dashboard is running.",
                "",
                "Open this on a laptop or phone on the same",
                "network while the radar is running.",
                "It is token-gated and read-only.",
            ], "Field / Radar / Web"))
        elif item.label == "Status":
            snap = self.session.snapshot()
            lines = [
                "# People Radar status",
                f"running   {snap['running']}",
                f"interface {snap['iface'] or 'none'}",
                f"AP RSSI   {snap['rssi'] if snap['rssi'] is not None else 'none'}",
                f"motion    {snap['motion']}%",
                f"presence  {snap['presence']}",
                f"targets   {len(snap['targets'])}",
                f"target    {snap['selected']['name'] if snap['selected'] else 'none'}",
                f"tx power  {snap['tx_power']}dBm",
                f"error     {snap['error'] or snap['ble_error'] or 'none'}",
            ]
            self.app.push(TextScreen(self.app, "Radar status", lines,
                                     "Field / People Radar"))
        elif item.label == "How it works":
            self.app.push(TextScreen(self.app, "People Radar help", _HELP,
                                     "Field / People Radar / Help"))

    def _start(self) -> None:
        if not self.app.radio_sim and not self.session.iface:
            self.session.iface = wifi.managed_iface()
        if not self.app.radio_sim and not self.session.iface:
            self.app.toast("connect to Wi-Fi first")
            return
        try:
            self.session.start()
        except Exception as exc:
            self.app.toast(str(exc))
            return
        self.app.log.event("peopleradar", "start")
        self.app.push(PeopleRadarLiveScreen(self.app))

    def _calibrate(self) -> None:
        target = self.session.target()
        if target is None:
            self.app.toast("select a BLE target first")
            return
        self.app.prompt("Calibrate range", "Known distance to target (m)", "1.0",
                        self._set_distance, max_len=8)

    def _set_distance(self, text: str) -> None:
        try:
            distance = float(text.strip())
        except ValueError:
            self.app.toast("enter a distance in metres")
            return
        try:
            points = self.session.calibrate(distance)
        except peopleradar.RadarError as exc:
            self.app.toast(str(exc))
            return
        self.app.toast(f"calibration point {points} at {distance:.1f}m")
        self.refresh()


class RadarTargetsScreen(ListScreen):
    title = "Radar targets"
    breadcrumb = "Field / Radar / Targets"
    empty_text = "No BLE devices yet. Keep the radar running."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        session = getattr(self.app, "people_radar", None)
        rows = session.snapshot()["targets"] if session is not None else []
        items = []
        for row in rows:
            distance = row.get("distance")
            detail = (f"{distance:.1f}m · {row['rssi']}dBm"
                      if distance is not None else f"{row['rssi']}dBm · no range")
            items.append(MenuItem(
                ("* " if row.get("selected") else "  ") + row["name"],
                detail, status="available" if row.get("selected") else "unverified",
                icon="bt", data=row["address"],
            ))
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        session = getattr(self.app, "people_radar", None)
        if session is not None:
            session.select(str(item.data or ""))
            self.app.toast("target locked")
            self.app.pop()


class PeopleRadarLiveScreen(Screen):
    title = "People Radar"
    breadcrumb = "Field / Radar / Live"
    subtitle = "Range-only target. Motion field is Wi-Fi RSSI."
    # c is an arrow alias on other screens; here it means calibrate.
    arrow_aliases = False

    def __init__(self, app):
        super().__init__(app)
        self.session = getattr(app, "people_radar", None)
        self._last = 0.0
        self._frame = 0

    def on_tick(self, now: float) -> bool:
        if self.session is None or not self.session.running:
            return False
        if now - self._last < 0.08:
            return False
        self._last = now
        self._frame += 1
        snap = self.session.snapshot()
        room = (snap.get("room") or {}).get("name") or "room unknown"
        csi_state = snap.get("csi") or {}
        vitals = csi_state.get("vitals") or {}
        bits = [room, snap.get("motion_source", "RSSI")]
        if csi_state.get("fresh"):
            bits.append("C6")
            if vitals.get("breathing_bpm"):
                bits.append(f"BR {vitals['breathing_bpm']:.0f}")
            if vitals.get("heart_bpm"):
                bits.append(f"HR {vitals['heart_bpm']:.0f}")
        self.subtitle = " · ".join(bits)
        return True

    def hints(self):
        return [("t", "Targets"), ("c", "Calibrate"), ("w", "Web"),
                ("x", "Stop"), ("esc", "Back")]

    def on_key(self, event) -> bool:
        if self.session is None:
            return False
        if event.key == "esc":
            self.app.back()
            return True
        if event.key == "t":
            self.app.push(RadarTargetsScreen(self.app))
            return True
        if event.key == "c":
            target = self.session.target()
            if target is None:
                self.app.toast("select a target first")
            else:
                self.app.prompt("Calibrate range", "Known distance (m)", "1.0",
                                self._calibrate, max_len=8)
            return True
        if event.key == "w":
            snap = self.session.snapshot()
            self.app.push(TextScreen(self.app, "Radar web view", [
                "# People Radar web view",
                snap["dashboard"] or "No dashboard is running.",
                "",
                "Open this on a laptop or phone on the same",
                "network while the radar is running.",
                "It is token-gated and read-only.",
            ], "Field / Radar / Web"))
            return True
        if event.key == "x":
            self.app.confirm("Stop radar", "Stop People Radar?", "Stop",
                             self._stop, danger=True)
            return True
        return False

    def _calibrate(self, text: str) -> None:
        try:
            distance = float(text)
            points = self.session.calibrate(distance)
        except (ValueError, peopleradar.RadarError) as exc:
            self.app.toast(str(exc))
            return
        self.app.toast(f"calibration point {points} at {distance:.1f}m")

    def _stop(self) -> None:
        if self.session is not None:
            self.session.stop()
        self.app.toast("radar stopped")
        self.app.back()

    def draw_body(self, c: Canvas) -> None:
        if self.session is None:
            return
        snap = self.session.snapshot()
        x0, y0, x1, y1 = self.body_rect()
        left = x0 + 146
        c.rect((x0, y0, x1, y1), fill=theme.PANEL)
        self._radar(c, snap, x0 + 70, y0 + 48, 40)
        self._telemetry(c, snap, left + 6, y0 + 2, x1 - 4)

    def _radar(self, c: Canvas, snap: dict, cx: int, cy: int, radius: int) -> None:
        c.rect((cx - radius - 8, cy - radius - 8, cx + radius + 8, cy + radius + 8),
               fill=theme.BLACK, outline=theme.LINE)
        for ring in range(1, 7):
            rr = radius * ring / 6.0
            c.draw.arc((cx - rr, cy - rr, cx + rr, cy + rr), 200, 340,
                       fill=theme.LINE_SOFT)
        c.line((cx, cy - radius, cx, cy + 4), fill=theme.LINE_SOFT)
        c.line((cx - radius, cy, cx + radius, cy), fill=theme.LINE_SOFT)
        for label, ring in (("1m", 1), ("3m", 3), ("6m", 6)):
            rr = radius * ring / 6.0
            c.text((cx + 2, cy - rr + 1), label, theme.SMALL_FONT,
                   theme.TEXT_FAINT, mono=True)
        motion = float(snap.get("motion") or 0)
        if motion > 8:
            colour = theme.RED if motion > 65 else theme.AMBER
            for offset in (0, 6, 12):
                rr = max(4, radius * (0.2 + (motion / 100.0) * 0.7) + offset)
                c.draw.ellipse((cx - rr, cy - rr, cx + rr, cy + rr),
                               outline=colour)
        angle = (time.monotonic() * 2.2) % 360
        for offset, colour in ((0, theme.ACCENT), (12, theme.ACCENT_DIM),
                               (24, theme.LINE_SOFT)):
            a = math.radians(angle - offset)
            ex = cx + math.cos(a) * radius
            ey = cy + math.sin(a) * radius
            c.line((cx, cy, ex, ey), fill=colour, width=1)
        target = snap.get("selected")
        if target and target.get("distance"):
            distance = min(float(target["distance"]), float(peopleradar.MAX_RANGE))
            rr = radius * distance / float(peopleradar.MAX_RANGE)
            ty = cy - rr
            for old in (target.get("history") or [])[-10:-1]:
                old_r = radius * min(float(old), float(peopleradar.MAX_RANGE)) / float(
                    peopleradar.MAX_RANGE)
                c.draw.ellipse((cx - 2, cy - old_r - 2, cx + 2, cy - old_r + 2),
                               fill=theme.ACCENT_DIM)
            c.line((cx, cy, cx, ty), fill=theme.RED, width=1)
            c.draw.ellipse((cx - 4, ty - 4, cx + 4, ty + 4), fill=theme.RED)
            c.draw.ellipse((cx - 9, ty - 9, cx + 9, ty + 9), outline=theme.RED)
            label_y = max(cy - radius + 10, ty - 5)
            c.text((cx + 7, label_y), f"{distance:.1f}m", theme.SMALL_FONT,
                   theme.RED, bold=True)

    def _telemetry(self, c: Canvas, snap: dict, x: int, y: int, right: int) -> None:
        motion = float(snap.get("motion") or 0)
        c.text((x, y), "MOTION", theme.SMALL_FONT, theme.TEXT_FAINT, bold=True)
        c.text((x, y + 9), f"{motion:5.1f}%", theme.TITLE_FONT,
               theme.RED if motion >= 65 else theme.AMBER, bold=True)
        c.rect((x, y + 27, right, y + 31), fill=theme.PANEL_HI)
        c.rect((x, y + 27, x + int((right - x) * min(100, motion) / 100), y + 31),
               fill=theme.AMBER)
        c.text((x, y + 34), snap.get("motion_label", "STILL"),
               theme.SMALL_FONT, theme.AMBER if snap.get("presence") else
               theme.TEXT_FAINT, bold=True)
        target = snap.get("selected")
        if target and target.get("distance") is not None:
            distance = float(target["distance"])
            c.text((x, y + 43), "RANGE ONLY · " + str(target.get("zone", "")).upper(),
                   theme.SMALL_FONT, theme.TEXT_FAINT, bold=True)
            c.text((x, y + 52), f"{distance:.1f}m", theme.TITLE_FONT,
                   theme.RED, bold=True)
            c.text((x, y + 68), f"±{target.get('uncertainty') or 0:.1f}m  "
                                f"{target.get('rssi', '?')}dBm",
                   theme.SMALL_FONT, theme.TEXT_DIM, mono=True)
            c.text((x, y + 78), c.fit(
                f"{target.get('name', 'target')} · {target.get('trend_text', 'steady')}",
                right - x, theme.SMALL_FONT), theme.SMALL_FONT, theme.TEXT_DIM)
        else:
            c.text((x, y + 44), "NO BLE TARGET", theme.SMALL_FONT,
                   theme.TEXT_FAINT, bold=True)
            c.text((x, y + 56), "press t to lock", theme.SMALL_FONT,
                   theme.TEXT_FAINT)
        ap = snap.get("rssi")
        c.text((x, y + 87), f"AP {ap if ap is not None else '--'} dBm",
               theme.SMALL_FONT, theme.TEXT_FAINT, mono=True)
        self._spark(c, snap, x, y + 91, right, y + 96)

    def _spark(self, c: Canvas, snap: dict, x: int, y: int, right: int,
               base: int) -> None:
        values = [row.get("motion", 0) for row in snap.get("history", [])][-24:]
        if len(values) < 2:
            return
        step = max(1, (right - x) / len(values))
        for index, value in enumerate(values):
            height = int(min(max(1, base - y), max(1, value / 100 * (base - y))))
            xx = int(x + index * step)
            c.line((xx, base - height, xx, base), fill=theme.ACCENT_DIM)

    def _history(self, c: Canvas, snap: dict, x: int, y: int, right: int) -> None:
        values = [row.get("motion", 0) for row in snap.get("history", [])][-30:]
        if len(values) < 2:
            return
        c.text((x, y - 9), "MOTION HISTORY", theme.SMALL_FONT,
               theme.TEXT_FAINT)
        step = max(1, (right - x) / len(values))
        base = y + 16
        for index, value in enumerate(values):
            height = int(min(16, max(1, value / 100 * 16)))
            xx = int(x + index * step)
            c.line((xx, base - height, xx, base), fill=theme.ACCENT_DIM)


class RadarVitalsScreen(TextScreen):
    def __init__(self, app):
        session = getattr(app, "people_radar", None)
        snap = session.snapshot() if session is not None else {}
        csi_state = snap.get("csi") or {}
        vitals = csi_state.get("vitals") or {}
        lines = [
            "# ESP32-C6 CSI / vitals",
            f"port        UDP {csi_state.get('port', 5005)}",
            f"running     {csi_state.get('running')}",
            f"fresh       {csi_state.get('fresh')}",
            f"vitals pkt  {csi_state.get('vitals_packets', 0)}",
            f"CSI pkt     {csi_state.get('csi_packets', 0)}",
            f"node        {vitals.get('node', '-')}",
            f"presence    {vitals.get('presence', '-')}",
            f"motion      {vitals.get('motion', '-')}",
            f"persons     {vitals.get('persons', '-')}",
            f"breathing   {vitals.get('breathing_bpm') or '-'} BPM",
            f"heart       {vitals.get('heart_bpm') or '-'} BPM",
            f"RSSI        {vitals.get('rssi', '-')} dBm",
            "",
            "Heart-rate and breathing values are experimental,",
            "not a medical measurement. Keep the subject still",
            "and validate against a reference device.",
        ]
        super().__init__(app, "C6 vitals", lines, "Field / Radar / Vitals")


class RadarRoomScreen(ListScreen):
    title = "Room / APs"
    breadcrumb = "Field / Radar / Room"
    subtitle = "Wi-Fi AP fingerprint labels the sensor's room."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        session = getattr(self.app, "people_radar", None)
        room = session.snapshot().get("room") if session is not None else {}
        room = room or {}
        items = [
            MenuItem("Current room", room.get("name") or "unlabeled",
                     status="available" if room.get("name") else "unverified",
                     icon="net"),
            MenuItem("Learn this room", "save the current AP fingerprint",
                     status="available" if room.get("aps") else "unverified",
                     enabled=bool(room.get("aps")), reason="run a Wi-Fi scan first",
                     icon="wifi"),
            MenuItem("AP list", f"{len(room.get('aps') or [])} visible",
                     status="available", icon="wifi"),
            MenuItem("Profiles", f"{len(room.get('profiles') or [])} saved",
                     status="available", icon="logs"),
        ]
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        session = getattr(self.app, "people_radar", None)
        if session is None:
            return
        if item.label == "Learn this room":
            self.app.prompt("Learn room", "Room name", "", self._learn, max_len=40)
        elif item.label == "AP list":
            room = session.snapshot().get("room") or {}
            rows = room.get("aps") or []
            lines = ["# visible APs"] + [
                f"{row['signal']:>3}%  ch{row['channel']:<3} {row['security']:<6} "
                f"{row['ssid']}  {row['bssid']}" for row in rows
            ] if rows else ["No APs in the cache. Run a Wi-Fi scan first."]
            self.app.push(TextScreen(self.app, "Room APs", lines,
                                     "Field / Radar / Room"))
        elif item.label == "Profiles":
            room = session.snapshot().get("room") or {}
            names = room.get("profiles") or []
            self.app.push(TextScreen(self.app, "Room profiles",
                                     ["# saved rooms"] + (names or ["none"]),
                                     "Field / Radar / Room"))
        elif item.label == "Current room":
            room = session.snapshot().get("room") or {}
            self.app.push(TextScreen(self.app, "Current room", [
                f"room        {room.get('name') or 'unlabeled'}",
                f"confidence  {room.get('confidence', 0):.0f}%",
                f"common APs  {room.get('common_aps', 0)}",
                f"visible APs {len(room.get('aps') or [])}",
                "",
                "A room profile labels the sensor location;",
                "it does not locate a person by itself.",
            ], "Field / Radar / Room"))

    def _learn(self, name: str) -> None:
        session = getattr(self.app, "people_radar", None)
        if session is None:
            return
        rows = session.rooms.aps()
        count = session.rooms.learn(name, rows)
        if not count:
            self.app.toast("no APs; run a Wi-Fi scan first")
            return
        session.room = session.rooms.snapshot(rows)
        self.app.toast(f"saved {name} ({count} APs)")
        self.refresh()
