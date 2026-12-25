"""IoT / Matter / mDNS discovery screen."""

from __future__ import annotations

from ..hardware import mdns
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen

_HELP = [
    "# IoT / Matter Discovery",
    "Passive LAN DNS-SD (mDNS) discovery for",
    "modern smart-home and OT devices.",
    "",
    "# Services",
    "- Matter operational / commissionable",
    "- Thread Border Router (_meshcop)",
    "- HomeKit accessories (_hap)",
    "- Google Cast / AirPlay / Spotify",
    "- Printers, IPP, HTTP, SSH and more",
    "",
    "# How it works",
    "X sends one confirmed mDNS PTR query burst",
    "to 224.0.0.251:5353 and parses PTR, SRV,",
    "TXT and A/AAAA records from replies.",
    "The unicast-response bit is set so replies",
    "return even when 5353 is already bound.",
    "",
    "# Notes",
    "Some networks block multicast DNS; if the",
    "list is empty, try again on the target LAN.",
    "TXT records are informational; no device is",
    "paired, joined, commissioned or modified.",
    "Exports are written to loot/iot (0600).",
]


class IotScreen(ListScreen):
    title = "IoT / Matter"
    breadcrumb = "Network / IoT / Matter"
    subtitle = "mDNS discovery for Matter, Thread, HomeKit and Cast."
    key_hints = (("up/down", "Move"), ("enter", "Details"), ("s", "Scan"),
                 ("e", "Export"), ("r", "Refresh"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.rows: list[mdns.ServiceRecord] = []
        self.stats: dict = mdns.summary([])
        self.last_error = ""

    def on_enter(self) -> None:
        if self.app.radio_sim:
            self._loaded((mdns.sim_services(), ""))
        else:
            self._build()

    def refresh(self) -> None:
        if self.app.radio_sim:
            self._loaded((mdns.sim_services(), ""))
        else:
            self._build()
            self.app.invalidate()

    def _loaded(self, result) -> None:
        if isinstance(result, tuple):
            rows, error = result
        else:
            rows, error = result, ""
        self.rows = list(rows or [])
        self.last_error = str(error or "")
        self.stats = mdns.summary(self.rows)
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        stats = self.stats
        self.subtitle = (
            f"{stats.get('total', 0)} services · Matter {stats.get('matter', 0)} · "
            f"Thread {stats.get('thread', 0)} · HomeKit {stats.get('homekit', 0)} · "
            f"Cast {stats.get('cast', 0)}"
        )
        items = [
            MenuItem("Scan mDNS (active)", "one query burst, confirmed",
                     status="available", icon="net", meta={"active": True}),
            MenuItem("Export", "JSON to loot/iot",
                     status="available", icon="logs"),
            MenuItem("Report", "full service list",
                     status="available", icon="logs"),
            MenuItem("Help / safety", "protocols + scope", status="available",
                     icon="help"),
        ]
        if self.last_error:
            items.append(MenuItem("Last error", self.last_error[:60],
                                  status="error", enabled=False, icon="shield"))
        for row in self.rows:
            items.append(MenuItem(
                f"{row.category}: {row.name}",
                row.detail,
                status="available",
                icon={"Matter": "net", "Thread": "net", "HomeKit": "shield",
                      "Cast": "media"}.get(row.category, "code"),
                data=row,
            ))
        if not self.rows:
            items.append(MenuItem(
                "No services discovered",
                "press S to send an mDNS query" if not self.app.radio_sim
                else "simulator fixture", status="unverified", enabled=False,
                icon="net"))
        self.set_items(items, keep=True)

    def on_key(self, event) -> bool:
        if event.key == "s":
            self._scan()
            return True
        if event.key == "e":
            self._export()
            return True
        if event.key in ("?", "h"):
            self.app.push(TextScreen(self.app, "IoT / Matter help", _HELP,
                                     "Network / IoT / Matter / Help"))
            return True
        return super().on_key(event)

    def _scan(self) -> None:
        if self.app.radio_sim:
            self._loaded((mdns.sim_services(), ""))
            self.app.toast("simulated mDNS scan loaded")
            return
        self.app.require_active(
            "", "Send one mDNS DNS-SD query burst to 224.0.0.251:5353 and "
                "listen for Matter, Thread, HomeKit, Cast and other services? "
                "This sends multicast packets on the LAN.",
            self._start_scan, confirm_label="Scan")

    def _start_scan(self) -> None:
        def work(job):
            job.log("# mDNS / DNS-SD service discovery")
            rows, error = mdns.discover(timeout=4.0, log=job.log)
            if error:
                job.log("! " + error)
            self.app.log.event("iot", "scan", services=len(rows),
                               ok=not error, error=error[:100])
            job.progress(1.0, "done")
            return rows, error

        self.start("mDNS discovery", work, on_done=self._loaded, timeout=20)

    def _export(self) -> None:
        if not self.rows:
            self.app.toast("nothing to export")
            return
        try:
            path = mdns.save_discovery(self.app.paths, self.rows)
        except OSError as exc:
            self.app.toast(f"export failed: {exc}"[:60])
            return
        self.app.log.event("iot", "export", file=path.name,
                           services=len(self.rows), ok=True)
        self.app.toast(f"saved {path.name}")

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Scan mDNS (active)":
            self._scan()
        elif item.label == "Export":
            self._export()
        elif item.label == "Report":
            self.app.push(TextScreen(self.app, "IoT discovery",
                                     mdns.lines(self.rows),
                                     "Network / IoT / Matter / Report"))
        elif item.label == "Help / safety":
            self.app.push(TextScreen(self.app, "IoT / Matter help", _HELP,
                                     "Network / IoT / Matter / Help"))
        elif isinstance(item.data, mdns.ServiceRecord):
            row = item.data
            lines = [
                f"# {row.name}",
                f"category {row.category}",
                f"service  {row.service or '-'} ({row.label})",
                f"host     {row.host or '-'}",
                f"port     {row.port or '-'}",
                f"ipv4     {', '.join(row.ipv4) or '-'}",
                f"ipv6     {', '.join(row.ipv6) or '-'}",
                "",
                "# TXT records",
            ]
            if row.txt:
                lines += [f"{key} = {value}" for key, value in row.txt.items()]
            elif row.raw_txt:
                lines += list(row.raw_txt)
            else:
                lines.append("(none)")
            self.app.push(TextScreen(self.app, "IoT service", lines,
                                     "Network / IoT / Matter / Service"))
