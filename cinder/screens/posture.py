"""Wi-Fi AP posture audit screen: WPA3/PMF/WPS/Wi-Fi 6+ grades."""

from __future__ import annotations

from ..hardware import posture
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen

_HELP = [
    "# Wi-Fi Posture Audit",
    "Grades each visible AP from its RSN,",
    "WPA, WPS and PHY information elements.",
    "",
    "# Checks",
    "- WPA3 / SAE / SAE-H2E and OWE",
    "- WPA2/WPA3 transition mode",
    "- PMF required / capable / off",
    "- WPS enabled / locked",
    "- Legacy WPA / TKIP / WEP",
    "- 802.11r/k/v hints",
    "- Wi-Fi 6 (HE), Wi-Fi 7 (EHT/MLO)",
    "",
    "# Keys",
    "R  re-read cached scan (passive)",
    "S  fresh active scan (confirmed)",
    "E  export JSON to loot/posture",
    "Enter  AP detail and findings",
    "",
    "# Notes",
    "The cached read uses iw scan dump and",
    "NetworkManager results; it sends no",
    "probe requests. A fresh scan transmits",
    "and asks for confirmation + scope.",
    "PMF and WPS details are only as complete",
    "as the scan data exposed by the driver.",
]


class PostureScreen(ListScreen):
    title = "Wi-Fi Posture"
    breadcrumb = "Field / Wi-Fi Posture"
    subtitle = "AP security audit: WPA3, PMF, WPS and Wi-Fi 6/7."
    key_hints = (("up/down", "Move"), ("enter", "Details"), ("s", "Scan"),
                 ("e", "Export"), ("r", "Refresh"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.rows: list[posture.ApPosture] = []
        self.stats: dict = posture.summary([])
        self.loaded = False

    def on_enter(self) -> None:
        self._load()

    def refresh(self) -> None:
        self._load()

    def _load(self) -> None:
        if self.app.radio_sim:
            self._loaded(posture.sim_postures())
            return
        self.start("AP posture", lambda job: self._collect(job),
                   on_done=self._loaded, timeout=20)

    @staticmethod
    def _collect(job) -> list[posture.ApPosture]:
        job.log("# reading cached Wi-Fi scan data")
        rows = posture.cached_postures()
        job.log(f"+ {len(rows)} access points")
        job.progress(1.0, "done")
        return rows

    def _loaded(self, rows) -> None:
        self.rows = list(rows or [])
        self.stats = posture.summary(self.rows)
        self.loaded = True
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        stats = self.stats
        grades = stats.get("grades") or {}
        self.subtitle = (
            f"{stats.get('total', 0)} APs · A{grades.get('A', 0)} "
            f"B{grades.get('B', 0)} C{grades.get('C', 0)} "
            f"D{grades.get('D', 0)} F{grades.get('F', 0)} · "
            f"{stats.get('wps', 0)} WPS · {stats.get('open', 0)} open"
        )
        items = [
            MenuItem("Live scan (active)",
                     "fresh probe scan, confirmed" if not self.app.radio_sim
                     else "simulator: simulated scan",
                     status="available", icon="wifi", meta={"active": True}),
            MenuItem("Export audit", "JSON to loot/posture",
                     status="available", icon="logs"),
            MenuItem("Summary",
                     f"{stats.get('wpa3', 0)} WPA3 · "
                     f"{stats.get('pmf_required', 0)} PMF req · "
                     f"{stats.get('wps', 0)} WPS · "
                     f"{stats.get('mlo', 0)} MLO",
                     status="available", icon="shield"),
            MenuItem("Help", "checks + keys", status="available", icon="help"),
        ]
        ordered = posture.sort_rows(self.rows)
        seen = set()
        for row in ordered:
            if row.bssid in seen:
                continue
            seen.add(row.bssid)
            status = ("available" if row.grade in ("A", "B")
                      else "unverified" if row.grade == "C"
                      else "error")
            items.append(MenuItem(
                f"[{row.grade}] {row.ssid or '<hidden>'}",
                f"{row.detail} · {row.bssid}",
                status=status, icon="wifi", data=row,
            ))
        if not self.rows:
            items.insert(3, MenuItem("No APs in cache",
                                     "run a live scan or Wi-Fi scan first",
                                     status="unavailable", enabled=False,
                                     icon="wifi"))
        self.set_items(items, keep=True)

    def on_key(self, event) -> bool:
        if event.key == "s":
            self._live_scan()
            return True
        if event.key == "e":
            self._export()
            return True
        if event.key in ("?", "h"):
            self.app.push(TextScreen(self.app, "Posture help", _HELP,
                                     "Field / Wi-Fi Posture / Help"))
            return True
        return super().on_key(event)

    def _live_scan(self) -> None:
        if self.app.radio_sim:
            self._loaded(posture.sim_postures())
            self.app.toast("simulated scan loaded")
            return
        self.app.require_active(
            "", "Run a fresh active Wi-Fi scan to audit every visible AP? "
                "This sends probe requests.",
            self._start_live, confirm_label="Scan")

    def _start_live(self) -> None:
        def work(job):
            job.log("# active AP posture scan")
            rows, error = posture.active_scan()
            if error:
                job.log("!" + error)
            job.log(f"+ {len(rows)} access points")
            job.progress(1.0, "done")
            return rows

        self.start("Posture scan", work, on_done=self._loaded, timeout=25)

    def _export(self) -> None:
        if not self.rows:
            self.app.toast("nothing to export")
            return
        try:
            path = posture.save_audit(self.app.paths, self.rows)
        except OSError as exc:
            self.app.toast(f"export failed: {exc}"[:60])
            return
        self.app.log.event("posture", "export", file=path.name,
                           count=len(self.rows), ok=True)
        self.app.toast(f"saved {path.name}")

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Live scan (active)":
            self._live_scan()
        elif item.label == "Export audit":
            self._export()
        elif item.label == "Summary":
            self.app.push(TextScreen(self.app, "Posture summary",
                                     posture.report_lines(self.rows),
                                     "Field / Wi-Fi Posture / Summary"))
        elif item.label == "Help":
            self.app.push(TextScreen(self.app, "Posture help", _HELP,
                                     "Field / Wi-Fi Posture / Help"))
        elif isinstance(item.data, posture.ApPosture):
            row = item.data
            lines = [
                f"# {row.ssid or '<hidden>'}  [{row.grade}] {row.score}/100",
                f"bssid   {row.bssid}",
                f"signal  {row.dbm} dBm ({row.signal}%)",
                (f"channel {row.channel or '?'} · band {row.band or '?'} GHz · "
                 f"{row.width_mhz or '?'} MHz"),
                f"source  {row.source}",
                "",
                *posture.ap_lines(row),
            ]
            self.app.push(TextScreen(self.app, f"AP {row.grade}", lines,
                                     "Field / Wi-Fi Posture / AP"))
