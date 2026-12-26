"""BLE GATT Lab screens: scan, connect, enumerate, read/write/subscribe."""

from __future__ import annotations

from ..hardware import bluetooth, gatt
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen

_HELP = [
    "# BLE GATT Lab",
    "Connect to a BLE peripheral and explore its",
    "GATT database: services, characteristics and",
    "descriptors. Read, write hex payloads and",
    "subscribe to notifications.",
    "",
    "# Steps",
    "1. Scan for BLE devices (confirmed).",
    "2. Pick a device, then Connect & enumerate.",
    "3. Select a characteristic to read/write.",
    "4. Save a local profile to loot/gatt.",
    "",
    "# Notes",
    "Cinder stops bluetoothd while connected so",
    "the bundled Bumble stack can own the HCI",
    "adapter. Disconnect restores the service.",
    "Writes and subscriptions ask for a confirm.",
    "Pairing, bonding and link-layer attacks are",
    "not part of this screen. Only test devices",
    "you own or have authorization to assess.",
]


class GattScreen(ListScreen):
    title = "BLE GATT Lab"
    breadcrumb = "Tools / BLE GATT"
    subtitle = "Connect to BLE peripherals, enumerate services and test GATT."
    key_hints = (("up/down", "Move"), ("enter", "Open"), ("r", "Refresh"),
                 ("esc", "Back"))

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        cap = self.app.caps.get("gatt")
        status = cap.status if cap is not None else "unverified"
        detail = cap.detail if cap is not None else "simulator"
        sessions = getattr(self.app, "gatt_session", None)
        self.subtitle = (f"Connected to {sessions.address}" if sessions is not None
                         and getattr(sessions, "state", "") == "connected"
                         else "Connect to BLE peripherals, enumerate services and test GATT.")
        items = [
            MenuItem("Scan BLE devices", "8s active scan, BLE/Classic",
                     status="available" if status in ("ready", "verified", "unverified")
                     else status,
                     enabled=status in ("ready", "verified", "unverified"),
                     reason=detail, icon="bt", meta={"active": True}),
            MenuItem("Saved profiles", "loot/gatt local JSON",
                     status="available", icon="logs"),
            MenuItem("Capability", status, status=status, icon="shield"),
            MenuItem("Help / safety", "GATT workflow", status="available",
                     icon="help"),
        ]
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Scan BLE devices":
            self._scan()
        elif item.label == "Saved profiles":
            self.app.push(GattProfilesScreen(self.app))
        elif item.label == "Capability":
            cap = self.app.caps.get("gatt")
            text = cap.as_text() if cap is not None else "gatt: unverified"
            self.app.push(TextScreen(self.app, "GATT capability", [
                "# BLE GATT",
                text,
                "",
                "Uses the bundled Bumble HCI stack.",
                "Bluetooth scans pause while connected.",
            ], "Tools / BLE GATT / Capability"))
        elif item.label == "Help / safety":
            self.app.push(TextScreen(self.app, "GATT help", _HELP,
                                     "Tools / BLE GATT / Help"))

    def _scan(self) -> None:
        if self.app.radio_sim:
            self.app.push(GattScanScreen(self.app, gatt.sim_devices()))
            return
        self.app.require_active(
            "", "Scan for BLE devices for 8 seconds? This sends BLE/Classic "
                "scan requests.",
            lambda: self._start_scan(), confirm_label="Scan")

    def _start_scan(self) -> None:
        self.start("BLE GATT scan", lambda job: bluetooth.scan(8, job),
                   on_done=lambda rows: self.app.push(
                       GattScanScreen(self.app, rows)),
                   timeout=20)


class GattScanScreen(ListScreen):
    title = "BLE devices"
    breadcrumb = "Tools / BLE GATT / Devices"
    empty_text = "No BLE devices found."

    def __init__(self, app, rows):
        super().__init__(app)
        self.rows = list(rows or [])
        self.subtitle = f"{len(self.rows)} devices seen"
        items = []
        for row in self.rows:
            detail = row.detail
            if row.name:
                detail = f"{row.name} · {detail}"
            items.append(MenuItem(row.address, detail, status="available",
                                  icon="bt", data=row))
        self.set_items(items, keep=False)

    def hints(self):
        return [("up/down", "Move"), ("enter", "Connect"), ("esc", "Back")]

    def on_activate(self, item: MenuItem) -> None:
        self.app.push(GattDeviceScreen(self.app, item.data))


class GattDeviceScreen(ListScreen):
    breadcrumb = "Tools / BLE GATT / Device"

    def __init__(self, app, device):
        super().__init__(app)
        self.device = device
        self.title = device.display if device.name else device.address
        self.session = getattr(app, "gatt_session", None)
        if self.session is not None and getattr(self.session, "address", "") != device.address:
            self.session = None
        self.completed = False

    def on_enter(self) -> None:
        self._build()

    def _build(self) -> None:
        session = self.session
        items: list[MenuItem] = [
            MenuItem("Device", f"{self.device.address} · "
                     f"{self.device.address_type or 'BLE'}",
                     status="available", icon="bt"),
        ]
        connected = bool(session is not None
                         and getattr(session, "state", "") == "connected")
        if connected:
            flat = gatt.flatten_characteristics(session.services)
            self.subtitle = (
                f"Connected · {len(session.services)} services · "
                f"{len(flat)} characteristics · "
                f"{len(session.notifications)} notifications"
            )
            items += [
                MenuItem("Disconnect", "restore bluetoothd", status="available",
                         icon="power"),
                MenuItem("Save profile", "JSON to loot/gatt", status="available",
                         icon="logs"),
                MenuItem("Notifications",
                         f"{len(session.notifications)} captured",
                         status="available", icon="ir"),
                MenuItem("Profile text", "services + values",
                         status="available", icon="logs"),
            ]
            for index, char in enumerate(flat):
                items.append(MenuItem(
                    f"{char.service_name} · {char.name}",
                    char.detail,
                    status="available" if char.can_read or char.can_write
                    else "unverified",
                    icon="code", data=index,
                ))
        else:
            cap = self.app.caps.get("gatt")
            status = cap.status if cap is not None else "unverified"
            detail = cap.detail if cap is not None else "simulator"
            self.subtitle = "Not connected."
            items += [
                MenuItem("Connect & enumerate", "GATT services + characteristics",
                         status="available" if status in ("ready", "verified", "unverified")
                         else status,
                         enabled=status in ("ready", "verified", "unverified"),
                         reason=detail, icon="bt", meta={"active": True}),
            ]
        self.set_items(items, keep=True)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Connect & enumerate":
            self._connect()
        elif item.label == "Disconnect":
            self._disconnect()
        elif item.label == "Save profile":
            self._save()
        elif item.label == "Notifications":
            lines = ["# GATT notifications", ""]
            rows = self.session.notifications if self.session is not None else []
            if not rows:
                lines.append("No notifications yet. Subscribe to a notify characteristic.")
            for row in rows[-60:]:
                lines.append(f"{row.get('time', '--:--:--')}  "
                             f"{row.get('char', '?')}  {row.get('hex', '')}")
            self.app.push(TextScreen(self.app, "Notifications", lines,
                                     "Tools / BLE GATT / Notifications"))
        elif item.label == "Profile text":
            if self.session is not None:
                self.app.push(TextScreen(
                    self.app, "GATT profile",
                    gatt.lines(services=self.session.services,
                               notifications=self.session.notifications),
                    "Tools / BLE GATT / Profile"))
        elif isinstance(item.data, int) and self.session is not None:
            self.app.push(GattCharScreen(self.app, self, item.data))

    def _connect(self) -> None:
        if self.app.radio_sim:
            self._start_connect()
            return
        self.app.require_active(
            "", f"Connect to {self.device.display} ({self.device.address}) and "
                "enumerate its GATT database? Cinder stops bluetoothd while "
                "connected and restores it on disconnect.",
            self._start_connect, confirm_label="Connect")

    def _start_connect(self) -> None:
        def work(job):
            job.log(f"# connecting to {self.device.address}")
            session = gatt.connect(
                self.device.address, self.device.address_type,
                self.device.display, sim=self.app.radio_sim)
            if getattr(job, "cancel_event", None) is not None and job.cancel_event.is_set():
                try:
                    gatt.disconnect(session)
                except Exception:
                    pass
                job.log("!cancelled")
                return None
            job.log(f"+ connected · {len(session.services)} services")
            job.progress(1.0, "connected")
            return session

        self.start("GATT connect", work, on_done=self._connected, timeout=30)

    def _connected(self, session) -> None:
        if session is None:
            self._build()
            self.app.invalidate()
            return
        old = getattr(self.app, "gatt_session", None)
        if old is not None and old is not session:
            try:
                gatt.disconnect(old)
            except Exception:
                pass
        self.session = session
        self.app.gatt_session = session
        self._build()
        self.app.log.event("gatt", "connected", address=self.device.address,
                           ok=True)
        self.app.toast("GATT connected")
        self.app.invalidate()

    def _disconnect(self) -> None:
        session, self.session = self.session, None
        gatt.disconnect(session)
        if getattr(self.app, "gatt_session", None) is session:
            self.app.gatt_session = None
        self.app.log.event("gatt", "disconnected", ok=True)
        self._build()
        self.app.toast("GATT disconnected")

    def _save(self) -> None:
        session = self.session
        if session is None:
            return
        try:
            path = gatt.save_profile(
                self.app.paths, session.address, session.name,
                session.services, session.notifications)
        except OSError as exc:
            self.app.toast(f"save failed: {exc}"[:60])
            return
        self.app.log.event("gatt", "profile_saved", file=path.name, ok=True)
        self.app.toast(f"saved {path.name}")

    def on_removed(self) -> None:
        pending = self.job
        if self.session is not None:
            session = self.session
            self.session = None
            gatt.disconnect(session)
            if getattr(self.app, "gatt_session", None) is session:
                self.app.gatt_session = None
        super().on_removed()
        if (pending is not None and pending.done and pending.result is not None
                and pending.result is not self.session):
            try:
                gatt.disconnect(pending.result)
            except Exception:
                pass
            if getattr(self.app, "gatt_session", None) is pending.result:
                self.app.gatt_session = None


class GattCharScreen(ListScreen):
    breadcrumb = "Tools / BLE GATT / Characteristic"

    def __init__(self, app, device_screen: GattDeviceScreen, index: int):
        super().__init__(app)
        self.device_screen = device_screen
        self.index = index
        self.title = "Characteristic"
        self._last_refresh = 0.0
        self._build()

    @property
    def session(self):
        return self.device_screen.session

    def _char(self) -> gatt.GattCharacteristic | None:
        session = self.session
        if session is None:
            return None
        flat = gatt.flatten_characteristics(session.services)
        if 0 <= self.index < len(flat):
            return flat[self.index]
        return None

    def _build(self) -> None:
        char = self._char()
        if char is None:
            self.set_items([MenuItem("Disconnected", "go back to reconnect",
                                     status="unavailable", enabled=False)],
                           keep=False)
            return
        self.title = char.name
        self.subtitle = (f"{char.service_name} · {char.uuid} · "
                         f"{' '.join(char.properties) or 'no properties'}")
        value_detail = char.value_hex[:20] or "no value"
        if char.value_text:
            value_detail += f" · {char.value_text}"
        items = [
            MenuItem("Value", value_detail,
                     status="available" if char.value else "unverified",
                     icon="ir"),
            MenuItem("Read", "GATT read request",
                     status="available", enabled=char.can_read,
                     reason="not readable", icon="ir"),
            MenuItem("Write hex", "confirmed write request",
                     status="available", enabled=char.can_write,
                     reason="not writable", icon="code", meta={"active": True}),
            MenuItem("Unsubscribe" if char.subscribed else "Subscribe",
                     f"notifications: {char.notifications}",
                     status="available", enabled=char.can_notify,
                     reason="not notify/indicate", icon="bt",
                     meta={"active": not char.subscribed}),
            MenuItem("Details", "UUID, handle, descriptors, value",
                     status="available", icon="logs"),
        ]
        if char.descriptors:
            items.append(MenuItem("Descriptors", f"{len(char.descriptors)} descriptors",
                                  status="available", icon="code"))
        self.set_items(items, keep=True)

    def on_tick(self, now: float) -> bool:
        changed = super().on_tick(now)
        char = self._char()
        if char is not None and char.subscribed and now - self._last_refresh > 0.5:
            self._last_refresh = now
            self._build()
            return True
        return changed

    def on_activate(self, item: MenuItem) -> None:
        char = self._char()
        if char is None or self.session is None:
            self.app.toast("disconnected")
            return
        if item.label == "Read":
            self._read()
        elif item.label == "Write hex":
            initial = char.value_hex.replace(" ", "")
            self.app.prompt("GATT write", "Hex bytes (e.g. 01ff)",
                            initial, self._prompt_write, max_len=160)
        elif item.label in ("Subscribe", "Unsubscribe"):
            self._toggle_subscribe(char)
        elif item.label in ("Details", "Value", "Descriptors"):
            lines = [
                f"# {char.name}",
                f"service  {char.service_name} ({char.service_uuid})",
                f"uuid     {char.uuid}",
                f"handle   {char.handle}",
                f"props    {' '.join(char.properties) or 'none'}",
                f"value    {char.value_hex or '(empty)'}",
                f"ascii    {char.value_text or '-'}",
                (f"notify   {char.notifications} "
                 f"({'subscribed' if char.subscribed else 'not subscribed'})"),
            ]
            if char.descriptors:
                lines += ["", "# descriptors"]
                for desc in char.descriptors:
                    lines.append(f"{desc.uuid}  handle {desc.handle}")
                    lines.append(f"  {gatt.characteristic_name(desc.uuid)}")
            self.app.push(TextScreen(self.app, char.name, lines,
                                     "Tools / BLE GATT / Characteristic"))

    def _read(self) -> None:
        def work(job):
            value = self.session.read_char(self.index)
            job.log(f"+ read {len(value)} bytes: {gatt.hex_bytes(value)}")
            job.progress(1.0, "done")
            return value

        self.start("GATT read", work, on_done=self._done, timeout=18)

    def _prompt_write(self, text: str) -> None:
        try:
            data = gatt.parse_hex(text)
        except gatt.GattError as exc:
            self.app.toast(str(exc)[:60])
            return
        char = self._char()
        if char is None:
            return
        self.app.require_active(
            "", f"Write {len(data)} bytes to {char.uuid}?\n\n"
                f"Payload: {gatt.hex_bytes(data)}",
            lambda: self._write(data), confirm_label="Write")

    def _write(self, data: bytes) -> None:
        def work(job):
            self.session.write_char(self.index, data)
            job.log(f"+ wrote {len(data)} bytes: {gatt.hex_bytes(data)}")
            job.progress(1.0, "done")
            return len(data)

        self.start("GATT write", work, on_done=self._done, timeout=18)

    def _toggle_subscribe(self, char: gatt.GattCharacteristic) -> None:
        if char.subscribed:
            self._unsubscribe()
            return
        self.app.require_active(
            "", f"Subscribe to notifications from {char.uuid} ({char.name})? "
                "This writes the CCCD descriptor on the device.",
            self._subscribe, confirm_label="Subscribe")

    def _subscribe(self) -> None:
        def work(job):
            self.session.subscribe_char(self.index)
            job.log("+ subscribed")
            job.progress(1.0, "subscribed")
            return True

        self.start("GATT subscribe", work, on_done=self._done, timeout=18)

    def _unsubscribe(self) -> None:
        def work(job):
            self.session.unsubscribe_char(self.index)
            job.log("+ unsubscribed")
            job.progress(1.0, "done")
            return True

        self.start("GATT unsubscribe", work, on_done=self._done, timeout=18)

    def _done(self, result) -> None:
        self._build()
        self.app.invalidate()


class GattProfilesScreen(ListScreen):
    title = "GATT profiles"
    breadcrumb = "Tools / BLE GATT / Profiles"
    empty_text = "No saved GATT profiles. Connect and save one."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        items = []
        for path in gatt.profiles(self.app.paths):
            profile = gatt.load_profile(path)
            if not profile:
                continue
            items.append(MenuItem(
                profile.get("name") or profile.get("address") or path.stem,
                f"{profile.get('address', '?')} · {len(profile.get('services') or [])} services",
                status="available", icon="bt", data=profile))
        self.set_items(items, keep=False)
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        profile = item.data or {}
        self.app.push(TextScreen(self.app, "GATT profile",
                                 gatt.lines(profile=profile),
                                 "Tools / BLE GATT / Profile"))
