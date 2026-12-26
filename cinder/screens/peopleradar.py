"""People Radar screen: Wi-Fi motion field plus BLE range tracking."""

from __future__ import annotations

import math
import time

from .. import theme
from ..hardware import peopleradar, wifi, zones as zone_defs
from ..ui.canvas import Canvas
from ..ui.widgets import draw_bottom_bar, draw_top_bar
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
            MenuItem("Learn zones",
                     f"{len(self.session.zones.trained())}/9 trained",
                     status="available" if snap.get("csi", {}).get("fresh") else "unverified",
                     enabled=self.session.running,
                     reason="start the radar with C6 CSI", icon="ir"),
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
                self.app.require_active(
                    "", _START_TEXT, self._start, confirm_key="RADAR",
                    confirm_label="Start")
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
        elif item.label == "Learn zones":
            self.app.push(RadarZonesScreen(self.app))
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
        self.full = True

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
        return [("f", "Full"), ("t", "Tgt"), ("c", "Cal"),
                ("w", "Web"), ("x", "Stop")]

    def on_key(self, event) -> bool:
        if self.session is None:
            return False
        if event.key == "esc":
            self.app.back()
            return True
        if event.key == "f":
            self.full = not self.full
            self.app.invalidate()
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

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        if self.session is None:
            draw_bottom_bar(c, self)
            return
        snap = self.session.snapshot()
        x0, x1 = theme.PAD, theme.WIDTH - theme.PAD
        y0, y1 = theme.TOP_H + 2, theme.CONTENT_BOTTOM - 2
        c.rect((x0, y0, x1, y1), fill=theme.BG)
        if self.full:
            self._full(c, snap, x0, y0, x1, y1)
        else:
            self._header(c, snap, x0, y0, x1)
            self._radar(c, snap, x0 + 82, y0 + 68, 54)
            self._telemetry(c, snap, x0 + 176, y0 + 16, x1 - 4)
        draw_bottom_bar(c, self)

    def _full(self, c: Canvas, snap: dict, x0: int, y0: int, x1: int,
              y1: int) -> None:
        cx = (x0 + x1) // 2
        cy = y1 - 1
        radius = min(120, (x1 - x0) // 2 - 4, y1 - y0 - 8)
        motion = float(snap.get("motion") or 0)
        c.text((x0, y0), "PEOPLE RADAR", 10, theme.ACCENT, bold=True)
        room = snap.get("room") or {}
        room_text = room.get("name") or "room unknown"
        c.text((cx, y0), c.fit(f"{room_text} {room.get('confidence', 0):.0f}%",
                               x1 - x0 - 150, 8), 8, theme.TEXT_DIM,
               anchor="ma", mono=True)
        c.text((x1, y0), "LIVE", 9, theme.ACID, anchor="ra", bold=True)
        for ring in range(1, 7):
            rr = radius * ring / 6.0
            c.draw.arc((cx - rr, cy - rr, cx + rr, cy + rr), 180, 360,
                       fill=theme.LINE_SOFT)
        for deg in range(0, 181, 30):
            a = math.radians(180 + deg)
            c.line((cx, cy, cx + math.cos(a) * radius, cy + math.sin(a) * radius),
                   fill=theme.LINE_SOFT)
        c.line((cx, cy, cx, cy - radius), fill=theme.ACCENT_DIM)
        for ring in (1, 3, 6):
            rr = radius * ring / 6.0
            c.text((cx + 3, cy - rr + 1), f"{ring}m", 8, theme.TEXT_FAINT, mono=True)
        if motion > 5:
            colour = theme.RED if motion > 65 else theme.AMBER
            strength = min(1.0, motion / 100.0)
            for index, offset in enumerate((0, 5, 10, 16)):
                rr = max(6, radius * (0.15 + strength * 0.8) + offset)
                dim = self._mix(theme.BG, colour, 0.18 + 0.22 * (3 - index))
                c.draw.arc((cx - rr, cy - rr, cx + rr, cy + rr), 180, 360,
                           fill=dim, width=2 if index == 0 else 1)
        angle = 180 + (time.monotonic() * 70.0) % 180.0
        for offset in range(26):
            a = math.radians(angle - offset * 1.2)
            if a < math.pi or a > 2 * math.pi:
                continue
            fade = 1.0 - offset / 26.0
            colour = self._mix(theme.BG, theme.ACCENT, 0.08 + 0.85 * fade)
            c.line((cx, cy, cx + math.cos(a) * radius, cy + math.sin(a) * radius),
                   fill=colour, width=2 if offset == 0 else 1)
        self._zone_blip(c, snap, cx, cy, radius)
        target = snap.get("selected")
        if target and target.get("distance") is not None:
            distance = min(float(target["distance"]), float(peopleradar.MAX_RANGE))
            rr = radius * distance / float(peopleradar.MAX_RANGE)
            ty = cy - rr
            for index, old in enumerate((target.get("history") or [])[-12:-1]):
                old_r = radius * min(float(old), float(peopleradar.MAX_RANGE)) / float(
                    peopleradar.MAX_RANGE)
                fade = (index + 1) / 13.0
                c.draw.ellipse((cx - 2, cy - old_r - 2, cx + 2, cy - old_r + 2),
                               fill=self._mix(theme.BG, theme.RED, 0.2 + 0.7 * fade))
            c.line((cx, cy, cx, ty), fill=theme.RED, width=1)
            pulse = 1.0 + 0.4 * math.sin(time.monotonic() * 5.5)
            for rr2 in (6, 12, 19):
                c.draw.ellipse((cx - rr2 * pulse, ty - rr2 * pulse,
                                cx + rr2 * pulse, ty + rr2 * pulse),
                               outline=theme.RED)
            c.draw.ellipse((cx - 4, ty - 4, cx + 4, ty + 4), fill=theme.RED)
            c.text((cx + 10, max(y0 + 34, ty - 5)), f"{distance:.1f}m", 10,
                   theme.RED, bold=True)
        c.rect((x0, y1 - 30, x1, y1 - 30), fill=theme.LINE_SOFT)
        c.text((x0, y1 - 27), f"MOTION {motion:4.1f}%", 9,
               theme.RED if motion > 65 else theme.AMBER, bold=True)
        c.text((x0, y1 - 17), f"{snap.get('motion_label', 'STILL')} · "
                              f"{snap.get('motion_source', 'RSSI')}", 7,
               theme.TEXT_DIM)
        csi_state = snap.get("csi") or {}
        vitals = csi_state.get("vitals") or {}
        if target and target.get("distance") is not None:
            c.text((x1, y1 - 27), f"TARGET {float(target['distance']):.1f}m", 9,
                   theme.RED, anchor="ra", bold=True)
            c.text((x1, y1 - 17), f"±{target.get('uncertainty') or 0:.1f} · "
                                  f"{target.get('zone', '')} · "
                                  f"{target.get('trend_text', 'steady')}", 7,
                   theme.TEXT_DIM, anchor="ra")
        else:
            c.text((x1, y1 - 27), "NO BLE TARGET", 9, theme.TEXT_FAINT,
                   anchor="ra", bold=True)
            c.text((x1, y1 - 17), "press t to lock", 7, theme.TEXT_FAINT,
                   anchor="ra")
        if csi_state.get("fresh"):
            line = f"C6 {vitals.get('presence') and 'PRESENT' or 'CLEAR'}"
            if vitals.get("breathing_bpm"):
                line += f" · BR {vitals['breathing_bpm']:.0f}"
            if vitals.get("heart_bpm"):
                line += f" · HR {vitals['heart_bpm']:.0f}*"
            c.text((x0, y1 - 8), line, 7, theme.ACCENT, mono=True)
        else:
            c.text((x0, y1 - 8), f"C6 OFFLINE · UDP {csi_state.get('port', 5005)}",
                   7, theme.TEXT_FAINT, mono=True)
        c.text((x1, y1 - 8), f"AP {snap.get('rssi') if snap.get('rssi') is not None else '--'}dBm",
               7, theme.TEXT_FAINT, anchor="ra", mono=True)

    def _zone_blip(self, c: Canvas, snap: dict, cx: int, cy: int,
                   radius: int) -> None:
        zone = snap.get("zones") or {}
        if not zone.get("zone") or float(zone.get("confidence") or 0) < 35:
            return
        x = cx + float(zone.get("x") or 0) / 6.0 * radius
        y = cy - float(zone.get("y") or 0) / 6.0 * radius
        c.draw.ellipse((x - 7, y - 7, x + 7, y + 7), outline=theme.ACCENT)
        c.draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=theme.ACCENT)
        c.text((x + 8, y - 4), f"ZONE {zone.get('confidence', 0):.0f}%", 7,
               theme.ACCENT, bold=True)

    def _header(self, c: Canvas, snap: dict, x0: int, y0: int, x1: int) -> None:
        c.text((x0, y0), "PEOPLE RADAR", 10, theme.ACCENT, bold=True)
        room = snap.get("room") or {}
        name = room.get("name") or "room unknown"
        conf = room.get("confidence") or 0
        c.text((x0 + 96, y0), c.fit(f"· {name} {conf:.0f}%", x1 - x0 - 130, 8),
               8, theme.TEXT_DIM, mono=True)
        status = "LIVE" if self.session.running else "STOP"
        c.text((x1, y0), status, 9, theme.ACID if self.session.running else
               theme.RED, anchor="ra", bold=True)
        c.rect((x0, y0 + 14, x1, y0 + 14), fill=theme.LINE_SOFT)

    def _mix(self, first, second, amount: float):
        amount = max(0.0, min(1.0, amount))
        return tuple(int(a + (b - a) * amount) for a, b in zip(first, second))

    def _radar(self, c: Canvas, snap: dict, cx: int, cy: int, radius: int) -> None:
        c.rect((cx - radius - 6, cy - radius - 6, cx + radius + 6, cy + radius + 6),
               fill=theme.BLACK, outline=theme.LINE)
        for ring in range(1, 7):
            rr = radius * ring / 6.0
            c.draw.arc((cx - rr, cy - rr, cx + rr, cy + rr), 0, 360,
                       fill=theme.LINE_SOFT)
        c.line((cx, cy - radius, cx, cy + radius), fill=theme.LINE_SOFT)
        c.line((cx - radius, cy, cx + radius, cy), fill=theme.LINE_SOFT)
        for ring in (1, 3, 6):
            rr = radius * ring / 6.0
            c.text((cx + 3, cy - rr + 1), f"{ring}m", 8, theme.TEXT_FAINT, mono=True)
        motion = float(snap.get("motion") or 0)
        if motion > 5:
            colour = theme.RED if motion > 65 else theme.AMBER
            strength = min(1.0, motion / 100.0)
            for index, offset in enumerate((0, 5, 10, 16)):
                rr = max(5, radius * (0.16 + strength * 0.74) + offset)
                dim = self._mix(theme.BG, colour, 0.25 + 0.18 * (3 - index))
                c.draw.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), outline=dim)
        angle = (time.monotonic() * 1.7) % 360
        for offset in range(22):
            a = math.radians(angle - offset * 1.7)
            fade = 1.0 - offset / 22.0
            colour = self._mix(theme.BG, theme.ACCENT, 0.12 + 0.85 * fade)
            ex = cx + math.cos(a) * radius
            ey = cy + math.sin(a) * radius
            c.line((cx, cy, ex, ey), fill=colour, width=1 if offset else 2)
        self._zone_blip(c, snap, cx, cy, radius)
        target = snap.get("selected")
        if target and target.get("distance") is not None:
            distance = min(float(target["distance"]), float(peopleradar.MAX_RANGE))
            rr = radius * distance / float(peopleradar.MAX_RANGE)
            ty = cy - rr
            history = (target.get("history") or [])[-12:-1]
            for index, old in enumerate(history):
                old_r = radius * min(float(old), float(peopleradar.MAX_RANGE)) / float(
                    peopleradar.MAX_RANGE)
                fade = (index + 1) / max(1, len(history) + 1)
                c.draw.ellipse((cx - 2, cy - old_r - 2, cx + 2, cy - old_r + 2),
                               fill=self._mix(theme.BG, theme.RED, 0.25 + 0.65 * fade))
            c.line((cx, cy, cx, ty), fill=theme.RED, width=1)
            pulse = 1.0 + 0.35 * math.sin(time.monotonic() * 5.0)
            for rr2 in (5, 9, 14):
                c.draw.ellipse((cx - rr2 * pulse, ty - rr2 * pulse,
                                cx + rr2 * pulse, ty + rr2 * pulse), outline=theme.RED)
            c.draw.ellipse((cx - 3, ty - 3, cx + 3, ty + 3), fill=theme.RED)
            label_y = max(cy - radius + 8, ty - 5)
            c.text((cx + 8, label_y), f"{distance:.1f}m", 9, theme.RED, bold=True)
            c.text((cx + 8, label_y + 10), "RANGE", 7, theme.TEXT_FAINT, mono=True)
        else:
            c.text((cx, cy + radius - 9), "NO BLE TARGET", 8, theme.TEXT_FAINT,
                   anchor="ma")

    def _telemetry(self, c: Canvas, snap: dict, x: int, y: int, right: int) -> None:
        motion = float(snap.get("motion") or 0)
        c.text((x, y), "MOTION", 8, theme.TEXT_FAINT, bold=True)
        c.text((x, y + 9), f"{motion:5.1f}%", 15,
               theme.RED if motion >= 65 else theme.AMBER, bold=True)
        c.rect((x, y + 25, right, y + 29), fill=theme.PANEL_HI)
        c.rect((x, y + 25, x + int((right - x) * min(100, motion) / 100), y + 29),
               fill=theme.AMBER)
        c.text((x, y + 33), f"{snap.get('motion_label', 'STILL')} · "
                            f"{snap.get('motion_source', 'RSSI')}",
               8, theme.TEXT_DIM, bold=True)
        target = snap.get("selected")
        if target and target.get("distance") is not None:
            distance = float(target["distance"])
            c.text((x, y + 43), f"RANGE · {str(target.get('zone', '')).upper()}",
                   8, theme.TEXT_FAINT, bold=True)
            c.text((x, y + 52), f"{distance:.1f}m", 15, theme.RED, bold=True)
            c.text((x, y + 68), f"±{target.get('uncertainty') or 0:.1f}m  "
                                f"{target.get('rssi', '?')}dBm",
                   8, theme.TEXT_DIM, mono=True)
            c.text((x, y + 77), c.fit(
                f"{target.get('name', 'target')} · {target.get('trend_text', 'steady')}",
                right - x, 8), 8, theme.TEXT_DIM)
        else:
            c.text((x, y + 45), "NO BLE TARGET", 8, theme.TEXT_FAINT, bold=True)
            c.text((x, y + 57), "press t to lock", 8, theme.TEXT_FAINT)
        csi_state = snap.get("csi") or {}
        vitals = csi_state.get("vitals") or {}
        if csi_state.get("fresh"):
            c.text((x, y + 89), "C6 VITALS", 8, theme.TEXT_FAINT, bold=True)
            line = []
            if vitals.get("breathing_bpm"):
                line.append(f"BR {vitals['breathing_bpm']:.0f}")
            if vitals.get("heart_bpm"):
                line.append(f"HR {vitals['heart_bpm']:.0f}*")
            if not line:
                line.append("present" if vitals.get("presence") else "clear")
            c.text((x, y + 98), " · ".join(line), 8, theme.ACCENT, mono=True)
        else:
            c.text((x, y + 89), "C6 OFFLINE", 8, theme.TEXT_FAINT, bold=True)
            c.text((x, y + 98), f"UDP {csi_state.get('port', 5005)}", 8,
                   theme.TEXT_FAINT, mono=True)
        ap = snap.get("rssi")
        c.text((x, y + 108), f"AP {ap if ap is not None else '--'} dBm", 8,
               theme.TEXT_FAINT, mono=True)

class RadarZonesScreen(ListScreen):
    title = "Learn CSI zones"
    breadcrumb = "Field / Radar / Zones"
    subtitle = "Stand in a zone, select it, and record the CSI fingerprint."
    empty_text = "Start People Radar with the C6 CSI stream first."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        session = getattr(self.app, "people_radar", None)
        trained = set(session.zones.trained()) if session is not None else set()
        current = (session.snapshot().get("zones") or {}) if session is not None else {}
        items = []
        for zone_id, label, _x, _y in zone_defs.ZONES:
            status = "available" if zone_id in trained else "unverified"
            if current.get("zone") == zone_id:
                status = "degraded"
            items.append(MenuItem(
                label,
                "trained" if zone_id in trained else "not trained",
                status=status, icon="ir", data=zone_id,
            ))
        self.set_items(items, keep=False)

    def on_activate(self, item: MenuItem) -> None:
        session = getattr(self.app, "people_radar", None)
        if session is None or not session.running:
            self.app.toast("start People Radar first")
            return
        if not (session.snapshot().get("csi") or {}).get("fresh"):
            self.app.toast("no C6 CSI; check C6/USB/Wi-Fi")
            return
        zone_id = str(item.data or "")
        label = zone_defs.ZONE_BY_ID.get(zone_id, ("", zone_id))[1]

        def work(job):
            return session.zones.learn(zone_id, session.csi, 6, job)

        self.start(f"Learn {label}", work, on_done=self._learned, timeout=15)

    def _learned(self, result) -> None:
        self.app.toast(f"zone trained ({result} frames)")
        self.refresh()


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
