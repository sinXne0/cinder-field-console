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
        items = [
            MenuItem("Universal remote", f"{len(brands)} brands",
                     status="available" if send_ok else "unavailable",
                     enabled=send_ok, reason=send_why, icon="ir",
                     meta={"active": True}),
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
        self.app.log.event("ir", "import", path=path, ok=ok, message=message)
        self.app.toast(message)
        self.refresh()

    @staticmethod
    def _receive(job) -> int:
        code = ir.receive(8, job)
        job.progress(1.0, "done")
        return code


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
                           message=message)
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
