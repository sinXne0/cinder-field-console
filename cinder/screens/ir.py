"""Universal infrared remote and raw receive via LIRC.

The CardputerZero transmitter is a ``gpio-ir-tx`` node.  CINDER sends the
bundled irdb-derived remote codes as raw pulse trains, so no lircd remote
database is needed.  Raw receive still uses ``mode2`` and is passive.
"""

from __future__ import annotations

from ..hardware import ir
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_output

KEY_ORDER = [
    "power", "input", "menu", "home", "guide", "info",
    "up", "down", "left", "right", "ok", "back", "exit",
    "vol_up", "vol_down", "mute", "ch_up", "ch_down",
    "0", "1", "2", "3", "4", "5", "6", "7", "8", "9",
    "play", "pause", "stop", "rewind", "forward",
]


class IRScreen(ListScreen):
    title = "Infrared"
    breadcrumb = "Infrared"
    subtitle = "Universal remote with bundled irdb codes; raw receive via mode2."

    def on_enter(self) -> None:
        self._build()

    def _build(self) -> None:
        ir.configure(self.app.paths)
        recv_ok, recv_why = ir.can_receive()
        send_ok, send_why = ir.can_send()
        db = ir.load_database()
        brands = db["brands"]
        imports = ir.user_brands()
        captures = len(ir.list_captures(self.app.paths))
        items = [
            MenuItem("Universal remote", f"{len(brands)} brands",
                     status="available" if send_ok else "unavailable",
                     enabled=send_ok, reason=send_why, icon="ir",
                     meta={"active": True}),
            MenuItem("Raw capture + waveform",
                     f"{captures} saved · record mode2",
                     status="available", icon="ir"),
            MenuItem("Import .ir library",
                     f"merge a .ir file · {len(imports)} imported",
                     status="available", icon="code"),
            MenuItem("Export library",
                     f"{len(brands)} brands · write .ir to loot",
                     status="available", icon="code"),
            MenuItem("Receive raw", "8s, passive",
                     status="available" if recv_ok else "unavailable",
                     enabled=recv_ok, reason=recv_why, icon="ir"),
            MenuItem("Remote database", f"{len(brands)} brands",
                     status="available", icon="logs"),
            MenuItem("Device status", "lirc devices + raw send",
                     status="available", icon="shield"),
            MenuItem("Capability", "honest report", status="unverified",
                     icon="settings"),
        ]
        self.set_items(items, keep=True)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Universal remote":
            self.app.push(IRBrandScreen(self.app))
        elif item.label == "Raw capture + waveform":
            self.app.push(IRCapturesScreen(self.app))
        elif item.label == "Import .ir library":
            self.app.prompt("Import IR library", ".ir file path", "",
                            self._import, max_len=200)
        elif item.label == "Export library":
            self.app.push(IRExportScreen(self.app))
        elif item.label == "Receive raw":
            run_output(self.app, "IR receive",
                       lambda job: self._receive(job), "Infrared / Receive",
                       timeout=14)
        elif item.label == "Remote database":
            self.app.push(TextScreen(self.app, "IR remotes",
                                     _database_lines(), "Infrared / Remotes"))
        elif item.label == "Device status":
            self.app.push(TextScreen(self.app, "IR status", ir.lines(),
                                     "Infrared / Status"))
        elif item.label == "Capability":
            self.app.push(TextScreen(self.app, "IR capability", ir.lines() + [
                "",
                "# note",
                "Codes are sent as raw pulses on /dev/lirc0.",
                "No lircd remote database is required.",
            ], "Infrared / Capability"))

    def _import(self, path: str) -> None:
        ok, message = ir.import_file(self.app.paths, path)
        self.app.log.event("ir", "import", path=path, ok=ok, detail=message)
        self.app.toast(message)
        self.refresh()

    @staticmethod
    def _receive(job) -> int:
        code = ir.receive(8, job)
        job.progress(1.0, "done")
        return code


class IRCapturesScreen(ListScreen):
    arrow_aliases = "xf"  # keep c = Capture
    title = "IR waveforms"
    breadcrumb = "Infrared / Waveforms"
    subtitle = "Raw mode2 captures; waveform, replay jitter and compare."
    empty_text = "No IR captures yet."
    key_hints = (("enter", "Open"), ("c", "Capture"), ("d", "Delete"),
                 ("esc", "Back"))

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        items = [MenuItem("Capture now", "record mode2 for 6 seconds",
                          status="available", icon="ir", data={"capture": True})]
        for row in ir.list_captures(self.app.paths):
            duration = sum(d for _l, d in row["durations_us"]) / 1000.0
            items.append(MenuItem(
                row["name"], f"{len(row['durations_us'])} edges · "
                f"{duration:.1f}ms · {row['carrier']} Hz",
                status="available", icon="ir", data=row))
        self.set_items(items, keep=False)

    def on_key(self, event) -> bool:
        if event.key == "c":
            self._capture()
            return True
        if event.key == "d":
            item = self.menu.selected
            if item is not None and isinstance(item.data, dict) and item.data.get("path"):
                row = item.data
                self.app.confirm("Delete IR capture", f"Delete {row['name']}?",
                                 "Delete", lambda: self._delete(row), danger=True)
            return True
        return super().on_key(event)

    def on_activate(self, item: MenuItem) -> None:
        data = item.data
        if isinstance(data, dict) and data.get("capture"):
            self._capture()
            return
        if isinstance(data, dict) and data.get("durations_us"):
            self._open(data)

    def _capture(self) -> None:
        def work(job):
            ok, message, _path = ir.capture_raw(
                self.app.paths, seconds=6, label="IR capture", job=job)
            job.log(("+ " if ok else "!") + message)
            if not ok:
                raise RuntimeError(message)
            return True

        def done(_result):
            self.app.toast("IR captured")
            self.refresh()

        self.start("IR capture", work, on_done=done, timeout=14)

    def _delete(self, row: dict) -> None:
        ir.delete_capture(row.get("path"))
        self.app.toast("IR capture deleted")
        self.refresh()

    def _open(self, capture: dict) -> None:
        from .waveform import WaveformComparePickerScreen, WaveformCompareScreen, WaveformScreen

        def send_profile(profile, job):
            ir.send_capture(capture, profile, carrier=capture.get("carrier"),
                            job=job)

        def compare():
            entries = []
            for other in ir.list_captures(self.app.paths):
                if other.get("path") == capture.get("path"):
                    continue
                entries.append((other["name"], other["durations_us"]))
            if not entries:
                self.app.toast("no other IR captures")
                return

            def picked(data):
                label, durations = data
                self.app.push(WaveformCompareScreen(
                    self.app, capture["name"], capture["durations_us"],
                    label, durations))

            self.app.push(WaveformComparePickerScreen(
                self.app, entries, picked, title="Compare IR with",
                breadcrumb="Infrared / Compare"))

        self.app.push(WaveformScreen(
            self.app, capture["durations_us"],
            title=capture["name"], breadcrumb="Infrared / Waveform",
            carrier=capture.get("carrier", 38000),
            send_callback=send_profile, compare_callback=compare))


class IRExportScreen(ListScreen):
    """Write one remote, including imported signals, as a neutral .ir file."""

    title = "Export IR library"
    breadcrumb = "Infrared / Export"
    subtitle = "Pick a remote; the .ir file is written under loot/ir."
    empty_text = "No remotes to export."

    def on_enter(self) -> None:
        ir.configure(self.app.paths)
        self.refresh()

    def refresh(self) -> None:
        items = []
        for brand in ir.brands():
            items.append(MenuItem(brand, ir.remote_summary(brand),
                                  status="available", icon="ir",
                                  data=brand))
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if not item.data:
            return
        ok, message = ir.save_export(self.app.paths, str(item.data))
        self.app.log.event("ir", "export", remote=str(item.data), ok=ok,
                           detail=message)
        self.app.toast(message if ok else f"Export failed: {message}")
        self.refresh()


class IRBrandScreen(ListScreen):
    title = "Universal remote"
    breadcrumb = "Infrared / Brands"
    subtitle = "Choose a TV brand.  Use / to filter."

    def __init__(self, app):
        super().__init__(app)
        self._build()

    def _build(self) -> None:
        ir.configure(self.app.paths)
        items = []
        for brand in ir.brands():
            items.append(MenuItem(
                brand, ir.remote_summary(brand), status="available",
                icon="ir", data=brand))
        self.set_items(items, keep=True)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        brand = item.data
        if brand:
            self.app.push(IRRemoteScreen(self.app, brand))


class IRRemoteScreen(ListScreen):
    breadcrumb = "Infrared / Remote"

    def __init__(self, app, brand: str):
        super().__init__(app)
        ir.configure(app.paths)
        self.brand = brand
        self.title = f"IR · {brand}"
        entry = ir.remote(brand) or {}
        self.subtitle = (f"{entry.get('protocol', '?')} · device "
                         f"{entry.get('device_id', '?')}/"
                         f"{entry.get('subdevice', '-')}")
        self._build()

    def _build(self) -> None:
        functions = ir.functions(self.brand)
        keys = [key for key in KEY_ORDER if key in functions]
        keys += [key for key in sorted(functions) if key not in keys]
        items = []
        for key in keys:
            items.append(MenuItem(
                ir.pretty_key(key), ir.key_detail(self.brand, key),
                status="available", icon="ir", data=key,
                meta={"active": True}))
        items.append(MenuItem("Remote info", ir.remote_summary(self.brand),
                              status="available", icon="shield"))
        self.set_items(items, keep=True)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Remote info":
            entry = ir.remote(self.brand) or {}
            self.app.push(TextScreen(self.app, "IR remote", [
                f"# {self.brand}",
                f"protocol   {entry.get('protocol', '?')}",
                f"device     {entry.get('device_id', '?')}",
                f"subdevice  {entry.get('subdevice', '-')}",
                f"source     {entry.get('source', 'irdb')}",
                f"keys       {len(ir.functions(self.brand))}",
                "",
                "Contains/accesses irdb by Simon Peter",
                "and contributors, used under permission.",
                "https://github.com/probonopd/irdb",
            ], "Infrared / Remote info"))
            return
        key = item.data
        if not key:
            return
        self.app.require_active(
            "", f"Send IR key '{ir.pretty_key(key)}' with the {self.brand} "
                "remote. This drives the local IR emitter.",
            lambda: self._send(key))

    def _send(self, key: str) -> None:
        brand = self.brand

        def work(job):
            code = ir.remote_send(brand, key, job)
            job.progress(1.0, "done" if code == 0 else "failed")
            return code

        run_output(self.app, f"IR {brand}/{ir.pretty_key(key)}", work,
                   "Infrared / Send", timeout=12)


def _database_lines() -> list[str]:
    db = ir.load_database()
    brands = db["brands"]
    lines = ["# IR remote database", "",
             f"brands       {len(brands)}",
             f"source       {db.get('source', 'irdb')}",
             "protocols    NEC, NECx, Sony SIRC, RC5, JVC",
             "",
             "Contains/accesses irdb by Simon Peter and",
             "contributors, used under permission.",
             "https://github.com/probonopd/irdb",
             "",
             "# brands"]
    for brand in ir.brands():
        lines.append(f"{brand:<18} {ir.remote_summary(brand)}")
    return lines
