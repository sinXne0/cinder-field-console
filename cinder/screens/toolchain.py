"""System toolchain health screen: versions, outdated tools and apt updates."""

from __future__ import annotations

from ..hardware import toolchain
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_output

_HELP = [
    "# Toolchain Health",
    "Cinder updates itself over the air, but",
    "the Kali tools it drives update through",
    "apt. This screen audits the tools Cinder",
    "uses and flags missing or outdated ones.",
    "",
    "# Critical versions",
    "- hcxdumptool / hcxtools 8.1+",
    "- hashcat 8.0+ (WPA*03/WPA*04 FT-PSK)",
    "- BlueZ 5.64+ (BLE GATT)",
    "- nmap, tshark, bettercap, rtl_433",
    "",
    "# Actions",
    "Install missing: apt-get update, then",
    "install the missing packages.",
    "Upgrade outdated: apt-get install",
    "--only-upgrade for flagged packages.",
    "",
    "Every change asks for confirmation and",
    "streams the apt output on the Output",
    "screen. No configuration files are",
    "edited and no packages are removed.",
]


class ToolchainScreen(ListScreen):
    title = "Toolchain"
    breadcrumb = "System / Toolchain"
    subtitle = "Security tool versions, missing dependencies and apt updates."
    key_hints = (("up/down", "Move"), ("enter", "Details / Update"),
                 ("r", "Rescan"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.rows: list[toolchain.ToolStatus] = []
        self.stats: dict = {}

    def on_enter(self) -> None:
        self._load()

    def refresh(self) -> None:
        self._load()

    def _load(self) -> None:
        if self.app.radio_sim:
            self._loaded(toolchain.sim_statuses())
            return

        def work(job):
            job.log("# checking installed tool versions")
            rows = toolchain.scan_statuses()
            for row in rows:
                if row.present:
                    job.log(f"+ {row.name}: {row.version_text or 'present'}")
                else:
                    job.log(f"- {row.name}: missing ({row.package})")
            job.progress(1.0, "done")
            return rows

        self.start("Toolchain scan", work, on_done=self._loaded, timeout=40)

    def _loaded(self, rows) -> None:
        self.rows = list(rows or [])
        self.stats = toolchain.summary(self.rows)
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        stats = self.stats
        self.subtitle = (
            f"{stats.get('present', 0)}/{stats.get('total', 0)} installed · "
            f"{stats.get('outdated', 0)} outdated · "
            f"{stats.get('missing', 0)} missing"
        )
        missing = list(stats.get("missing_packages") or [])
        outdated = list(stats.get("outdated_packages") or [])
        sim = self.app.sim
        items = [
            MenuItem("Install missing",
                     f"{', '.join(missing)}" if missing else "none missing",
                     status="available" if missing and not sim else "unavailable",
                     enabled=bool(missing) and not sim,
                     reason="simulator" if sim and missing else "all present",
                     icon="code", meta={"active": True}),
            MenuItem("Upgrade outdated",
                     f"{', '.join(outdated)}" if outdated else "all current",
                     status="available" if outdated and not sim else "unavailable",
                     enabled=bool(outdated) and not sim,
                     reason="simulator" if sim and outdated else "up to date",
                     icon="power", meta={"active": True}),
            MenuItem("Report", "full toolchain text report",
                     status="available", icon="logs"),
            MenuItem("Help", "why versions matter", status="available",
                     icon="help"),
        ]
        for row in self.rows:
            items.append(MenuItem(
                row.name,
                row.detail,
                status={"ok": "available", "present": "available",
                        "outdated": "unverified",
                        "missing": "unavailable"}.get(row.status, "unverified"),
                icon={"Bluetooth": "bt", "RF / Sensors": "wifi",
                      "Network": "net", "Cracking": "code"}.get(row.group, "shield"),
                data=row,
            ))
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Install missing":
            self._apt("install")
        elif item.label == "Upgrade outdated":
            self._apt("upgrade")
        elif item.label == "Report":
            self.app.push(TextScreen(self.app, "Toolchain report",
                                     toolchain.lines(self.rows),
                                     "System / Toolchain / Report"))
        elif item.label == "Help":
            self.app.push(TextScreen(self.app, "Toolchain help", _HELP,
                                     "System / Toolchain / Help"))
        elif isinstance(item.data, toolchain.ToolStatus):
            row = item.data
            if row.status == "missing" and not self.app.sim:
                self._confirm_one(row, upgrade=False)
            elif row.status == "outdated" and not self.app.sim:
                self._confirm_one(row, upgrade=True)
            else:
                self._detail(row)

    def _detail(self, row: toolchain.ToolStatus) -> None:
        lines = [
            f"# {row.name}",
            f"group     {row.group}",
            f"status    {row.status_word}",
            f"version   {row.version_text or 'not reported'}",
            f"minimum   {row.minimum_text or 'none'}",
            f"package   {row.package}",
            f"binary    {row.path or row.binary}",
            f"purpose   {row.purpose}",
        ]
        if row.line:
            lines += ["", "# version output", row.line]
        if row.note:
            lines += ["", "# note", row.note]
        self.app.push(TextScreen(self.app, row.name, lines,
                                 "System / Toolchain / Tool"))

    def _apt(self, action: str) -> None:
        if self.app.sim:
            self.app.toast("simulator: apt disabled")
            return
        if toolchain.tool("apt-get") is None:
            self.app.toast("apt-get is not installed")
            return
        packages = (toolchain.missing_packages(self.rows) if action == "install"
                    else toolchain.outdated_packages(self.rows))
        if not packages:
            self.app.toast("nothing to do")
            return
        verb = "Install" if action == "install" else "Upgrade"
        body = (
            f"{verb} these packages with apt-get?\n\n"
            f"{', '.join(packages)}\n\n"
            "Cinder runs apt-get update for installs, then apt-get install "
            f"{'--only-upgrade ' if action == 'upgrade' else ''}-y "
            "--no-install-recommends. Network access is required."
        )
        self.app.require_active(
            "", body, lambda: self._run_apt(action, packages),
            confirm_label=verb)

    def _confirm_one(self, row: toolchain.ToolStatus, upgrade: bool) -> None:
        action = "Upgrade" if upgrade else "Install"
        body = (
            f"{action} {row.name} ({row.package})?\n\n"
            f"Installed: {row.version_text or 'not present'}\n"
            f"Recommended: {row.minimum_text or 'latest packaged version'}\n\n"
            "Runs apt-get with DEBIAN_FRONTEND=noninteractive and streams the "
            "output. Network access is required."
        )
        self.app.require_active(
            "", body,
            lambda: self._run_apt("upgrade" if upgrade else "install",
                                  [row.package]),
            confirm_label=action)

    def _run_apt(self, action: str, packages: list[str]) -> None:
        def work(job):
            rc = 0
            if action == "install":
                rc = toolchain.run_apt_update(job)
            if rc == 0:
                rc = toolchain.run_install(job, packages,
                                           upgrade=(action == "upgrade"))
            self.app.log.event("toolchain", action, packages=",".join(packages),
                               ok=rc == 0, code=rc)
            job.progress(1.0, "done" if rc == 0 else "failed")
            return rc

        run_output(self.app, f"Toolchain {action}", work,
                   "System / Toolchain", timeout=660)
