"""Wi-Fi, Bluetooth and USB serial adapter manager."""

from __future__ import annotations

from ..hardware import bluetooth, radio, recon, wardrive
from ..ui.widgets import MenuItem
from .base import ListScreen


class AdapterScreen(ListScreen):
    title = "Adapters"
    breadcrumb = "Field / Adapters"
    subtitle = "Wi-Fi, Bluetooth and USB serial receivers."
    key_hints = (("p", "Prepare monitor"), ("m", "Restore managed"),
                 ("g", "GPS"), ("r", "Refresh"))

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        items: list[MenuItem] = []
        try:
            rows = radio.interface_rows()
        except Exception:
            rows = []
        for row in rows:
            bits = [row.get("type") or "unknown"]
            if row.get("driver"):
                bits.append(str(row["driver"]))
            if row.get("default"):
                bits.append("default")
            if row.get("usb"):
                bits.append("USB")
            bits.append("monitor" if row.get("monitor") else "no monitor")
            if row.get("ap"):
                bits.append("AP")
            items.append(MenuItem(
                "Wi-Fi " + str(row.get("name")),
                " · ".join(bits),
                status="current" if row.get("default") else "available",
                icon="wifi",
                data=("wifi", row),
            ))
        try:
            bt = bluetooth.adapter_info()
        except Exception:
            bt = []
        bt_detail = " · ".join(line.strip() for line in bt[:2]) if bt else "no adapter"
        items.append(MenuItem("Bluetooth", bt_detail[:90],
                              status="available" if bt else "degraded",
                              icon="bt", data=("bt", bt)))
        for identity in wardrive.serial_gps_details():
            detail = identity.get("by_id") or identity.get("by_path") or "no stable alias"
            items.append(MenuItem(
                "USB serial " + str(identity.get("device")),
                detail, status="available", icon="net",
                data=("serial", identity)))
        items.extend([
            MenuItem("Prepare monitor adapter", "USB Wi-Fi -> monitor mode",
                     status="available", icon="wifi"),
            MenuItem("Restore managed mode", "undo monitor interfaces",
                     status="available", icon="power"),
            MenuItem("GPS diagnostics", "receiver, satellites, antenna",
                     status="available", icon="net"),
        ])
        self.set_items(items, keep=False)

    def on_key(self, event) -> bool:
        if event.key == "p" and not event.ctrl:
            self._prepare_monitor()
            return True
        if event.key == "m" and not event.ctrl:
            self._restore_managed()
            return True
        if event.key == "g" and not event.ctrl:
            from .gps import GpsScreen
            self.app.push(GpsScreen(self.app))
            return True
        return super().on_key(event)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Prepare monitor adapter":
            self._prepare_monitor()
        elif item.label == "Restore managed mode":
            self._restore_managed()
        elif item.label == "GPS diagnostics":
            from .gps import GpsScreen
            self.app.push(GpsScreen(self.app))
        elif isinstance(item.data, tuple):
            kind, data = item.data
            from .base import TextScreen
            if kind == "wifi":
                lines = ["# Wi-Fi adapter"] + [
                    f"{key:<10} {value}" for key, value in data.items()]
                self.app.push(TextScreen(self.app, "Adapter", lines,
                                         "Field / Adapters / Wi-Fi"))
            elif kind == "bt":
                self.app.push(TextScreen(self.app, "Bluetooth adapter",
                                         ["# adapter"] + list(data or ["none"]),
                                         "Field / Adapters / Bluetooth"))
            elif kind == "serial":
                lines = ["# USB serial receiver"] + [
                    f"{key:<10} {value or '-'}" for key, value in data.items()]
                self.app.push(TextScreen(self.app, "USB receiver", lines,
                                         "Field / Adapters / USB"))

    def _prepare_monitor(self) -> None:
        def work(job):
            job.log("$ prepare monitor adapter")
            mon, created, error = recon.ensure_monitor()
            if mon:
                job.log(f"+ monitor {mon}" + (f" from {created}" if created else ""))
                return True, f"monitor ready: {mon}"
            job.log("!" + (error or "failed"))
            return False, error or "monitor prepare failed"

        def done(result):
            ok, message = result if isinstance(result, tuple) else (bool(result), "")
            self.app.toast(str(message)[:64])
            self.refresh()

        self.start("Prepare monitor", work, on_done=done, timeout=60)

    def _restore_managed(self) -> None:
        def do():
            changed = recon.restore_monitor_to_managed()
            self.app.toast("adapters restored" if changed else "already managed")
            self.refresh()

        self.app.confirm(
            "Restore managed mode",
            "Tear down monitor interfaces and return USB Wi-Fi adapters to "
            "managed mode? Active captures should be stopped first.",
            "Restore", do, danger=True)
