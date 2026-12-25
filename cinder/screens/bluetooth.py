"""Bluetooth active recon, paired inventory and defensive baseline checks."""

from __future__ import annotations

from ..hardware import bluetooth
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_output


class BluetoothScreen(ListScreen):
    title = "Bluetooth"
    breadcrumb = "Bluetooth"
    subtitle = "BLE/Classic recon plus defensive baseline and posture checks."

    def on_enter(self) -> None:
        self._build()

    def _build(self) -> None:
        cap = self.app.caps["bluetooth"]
        try:
            paired = len(bluetooth.paired_devices())
        except Exception:
            paired = 0
        try:
            baseline = len(bluetooth.load_baseline(self.app.paths))
        except Exception:
            baseline = 0
        items = [
            MenuItem("Adapter info", "bluetoothctl show", status="available", icon="bt"),
            MenuItem("Defensive posture", "warnings + paired", status="available", icon="shield"),
            MenuItem("Paired devices", f"{paired} known", status="available", icon="usb"),
            MenuItem("Active recon", "8s, BLE/Classic", status="available", icon="ir",
                     meta={"active": True}),
            MenuItem("Scan & compare", f"{baseline} baseline", status="available", icon="net",
                     meta={"active": True}),
            MenuItem("Save baseline", "replace known set", status="available", icon="logs",
                     meta={"active": True}),
            MenuItem("BLE GATT Lab", "services, read/write/notify", status="available",
                     icon="bt", meta={"active": True}),
            MenuItem("Adapter capability", cap.status, status=cap.status, icon="settings"),
        ]
        if not cap.ok:
            for item in items[2:6]:
                item.enabled = False
                item.reason = cap.detail or "bluetoothctl unavailable"
        self.set_items(items, keep=False)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Adapter info":
            run_output(self.app, "Adapter info",
                       lambda job: _lines(job, bluetooth.adapter_info()), "Bluetooth")
        elif item.label == "Defensive posture":
            self.app.push(TextScreen(self.app, "BT posture",
                                     bluetooth.posture_lines(self.app.paths),
                                     "Bluetooth / Defensive"))
        elif item.label == "Paired devices":
            rows = bluetooth.paired_devices()
            if self.app.radio_sim and not rows:
                rows = [bluetooth.BTDevice("02:11:22:33:44:55", "SIM keyboard", paired=True),
                        bluetooth.BTDevice("02:aa:bb:cc:dd:ee", "SIM headset", paired=True)]
            self.app.push(DeviceListScreen(self.app, rows))
        elif item.label == "Active recon":
            self.app.require_active("", "Start active Bluetooth discovery for 8 seconds. "
                                    "It sends BLE/Classic scan requests.", self._scan)
        elif item.label == "Scan & compare":
            self.app.require_active("", "Scan for 8 seconds and compare with the local "
                                    "defensive baseline.", self._compare)
        elif item.label == "Save baseline":
            self.app.require_active("", "Scan for 8 seconds and replace the local defensive "
                                    "Bluetooth baseline.", self._save_baseline)
        elif item.label == "BLE GATT Lab":
            from .gatt import GattScreen
            self.app.push(GattScreen(self.app))
        elif item.label == "Adapter capability":
            self.app.push(TextScreen(self.app, "BT capability",
                                     [self.app.caps["bluetooth"].as_text(), ""] +
                                     bluetooth.posture_lines(self.app.paths),
                                     "Bluetooth / Capability"))

    def _scan(self) -> None:
        self.start("Bluetooth scan", lambda job: bluetooth.scan(8, job),
                   on_done=lambda rows: self.app.push(BluetoothScanScreen(self.app, rows)),
                   timeout=20)

    def _compare(self) -> None:
        baseline = bluetooth.load_baseline(self.app.paths)

        def work(job):
            rows = bluetooth.scan(8, job)
            new = bluetooth.new_addresses(rows, baseline)
            job.log(f"# {len(new)} new / {len(rows)} seen")
            return rows, new

        self.start("Bluetooth scan", work,
                   on_done=lambda result: self.app.push(
                       BluetoothScanScreen(self.app, result[0], result[1])),
                   timeout=20)

    def _save_baseline(self) -> None:
        def work(job):
            rows = bluetooth.scan(8, job)
            path = bluetooth.save_baseline(self.app.paths, rows)
            job.log(f"+ baseline saved: {path} ({len(rows)} devices)")
            return len(rows)

        self.start("Bluetooth baseline", work,
                   on_done=lambda count: (self.app.toast(f"baseline saved: {count}"),
                                          self._build()),
                   timeout=20)


class BluetoothScanScreen(ListScreen):
    title = "BT Recon"
    breadcrumb = "Bluetooth / Recon"

    def __init__(self, app, rows, new_addresses=None):
        super().__init__(app)
        self.rows = rows
        self.new_addresses = set(new_addresses or [])
        self.subtitle = f"{len(rows)} seen, {len(self.new_addresses)} new"
        items = []
        for row in rows:
            label = ("NEW  " if row.address in self.new_addresses else "") + row.display
            items.append(MenuItem(label, row.detail, status="available", data=row,
                                  icon="bt"))
        self.set_items(items, keep=False)

    def on_activate(self, item: MenuItem) -> None:
        self.app.push(TextScreen(self.app, "Device", bluetooth.device_lines(item.data),
                                 "Bluetooth / Recon / Device"))

    def hints(self):
        return [("up/down", "Move"), ("enter", "Details"), ("esc", "Back")]


class DeviceListScreen(ListScreen):
    title = "Devices"
    breadcrumb = "Bluetooth / Devices"
    empty_text = "No paired devices."

    def __init__(self, app, rows):
        super().__init__(app)
        self.rows = rows
        self.set_items([MenuItem(r.display, r.detail, status="available", data=r)
                        for r in rows], keep=False)

    def on_activate(self, item: MenuItem) -> None:
        self.app.push(TextScreen(self.app, "Device", bluetooth.device_lines(item.data),
                                 "Bluetooth / Device"))

    def hints(self):
        return [("up/down", "Move"), ("enter", "Details"), ("esc", "Back")]


def _lines(job, lines):
    for line in lines:
        job.log(line)
    job.progress(1.0, "done")
    return 0
