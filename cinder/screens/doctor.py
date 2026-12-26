"""Cinder Doctor, Setup wizard and Caps screens."""

from __future__ import annotations

from ..hardware import diagnostics, doctor
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_job_output


class DoctorScreen(ListScreen):
    title = "Cinder Doctor"
    breadcrumb = "System / Cinder Doctor"
    subtitle = "Self-check: system, radios, caps, tools, uploads and services."
    key_hints = (("enter", "Action"), ("r", "Re-check"), ("d", "Diagnostics"),
                 ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.rows: list[dict] = []
        self.stats: dict = {}

    def on_enter(self) -> None:
        if self.rows:
            self._build()
        else:
            self.refresh()

    def refresh(self) -> None:
        def work(job):
            job.log("# running Cinder Doctor checks")
            rows = doctor.checks(self.app.paths, self.app)
            job.log(f"+ {len(rows)} checks completed")
            job.progress(1.0, "done")
            return rows

        self.subtitle = "running self-checks…"
        self.start("Cinder Doctor", work, on_done=self._loaded, timeout=30)

    def _loaded(self, rows) -> None:
        self.rows = list(rows or [])
        self.stats = doctor.summary(self.rows)
        self._build()

    def _build(self) -> None:
        self.stats = self.stats or doctor.summary(self.rows)
        self.subtitle = (f"{self.stats.get('total', 0)} checks · "
                         f"{self.stats.get('issues', 0)} issue"
                         f"{'' if self.stats.get('issues') == 1 else 's'}")
        items = [
            MenuItem("Diagnostics bundle", "redacted ZIP for support",
                     status="available", icon="logs"),
            MenuItem("Run Setup wizard", "guided first-run checks",
                     status="available", icon="code"),
            MenuItem("Caps / HATs", "LoRa, CC1101, NFC, GPS, IR",
                     status="available", icon="wifi"),
            MenuItem("Full report", "text check summary", status="available",
                     icon="logs"),
        ]
        for row in self.rows:
            status = {"verified": "verified", "available": "available",
                      "degraded": "degraded", "error": "error",
                      "unverified": "unverified"}.get(row["status"], "unavailable")
            items.append(MenuItem(
                f"{row['group']}: {row['label']}",
                row["detail"], status=status, icon="shield", data=row))
        self.set_items(items, keep=True)
        self.app.invalidate()

    def on_key(self, event) -> bool:
        if event.key == "d":
            self._diagnostics()
            return True
        return super().on_key(event)

    def on_activate(self, item: MenuItem) -> None:
        label = item.label
        if label == "Diagnostics bundle":
            self._diagnostics()
        elif label == "Run Setup wizard":
            self.app.push(SetupWizardScreen(self.app))
        elif label == "Caps / HATs":
            self.app.push(CapsScreen(self.app))
        elif label == "Full report":
            self.app.push(TextScreen(self.app, "Doctor report",
                                     doctor.lines(self.rows),
                                     self.breadcrumb + " / Report"))
        elif isinstance(item.data, dict):
            self._action(item.data)

    def _diagnostics(self) -> None:
        def work(job):
            target = diagnostics.collect(self.app.paths, app=self.app,
                                         log=self.app.log)
            job.log(f"+ saved {target}")
            job.progress(1.0, "done")
            return target

        def done(job):
            if job.error or job.result is None:
                self.app.toast("diagnostics failed: "
                               + (job.error or "no output")[:38])
                return
            target = job.result
            self.app.toast(
                f"saved {getattr(target, 'name', 'diagnostics zip')}"[:64])

        run_job_output(self.app, "Diagnostics bundle", work,
                       self.breadcrumb + " / Diagnostics", timeout=25,
                       on_done=done)

    def _action(self, row: dict) -> None:
        action = row.get("action", "")
        if action == "Toolchain":
            from .toolchain import ToolchainScreen
            self.app.push(ToolchainScreen(self.app))
        elif action == "Adapters":
            from .adapters import AdapterScreen
            self.app.push(AdapterScreen(self.app))
        elif action == "Caps":
            self.app.push(CapsScreen(self.app))
        elif action == "Wardrive files":
            from .wardrive_files import WardriveFilesScreen
            self.app.push(WardriveFilesScreen(self.app))
        elif action == "Upload queue":
            from .upload_queue import UploadQueueScreen
            self.app.push(UploadQueueScreen(self.app))
        elif action == "Activity":
            self.app.open_activity()
        elif action == "Restart GPS":
            def work(job):
                from ..hardware import wardrive
                job.log("# restarting gpsd")
                ok, message = wardrive.ensure_gpsd(
                    restart=True,
                    source=getattr(self.app.settings, "gps_source", "auto"))
                job.log(("+ " if ok else "! ") + str(message))
                job.progress(1.0, "done" if ok else "failed")
                return ok, message

            def done(job):
                result = job.result if isinstance(job.result, tuple) else (False, "")
                message = result[1] if result[1] else (job.error or "gpsd failed")
                self.app.toast(str(message)[:64])
                self.refresh()

            self.start("Restart GPS", work, on_done=done, timeout=30)
        elif action == "Open Web UI":
            try:
                self.app.start_webui()
                self.app.toast(self.app.webui.primary_url[:64])
            except OSError as exc:
                self.app.toast(str(exc)[:60])
            self.refresh()
        elif action == "Open Diagnostics" or action == "Test keys":
            self._diagnostics()


class SetupWizardScreen(ListScreen):
    title = "Setup wizard"
    breadcrumb = "System / Setup wizard"
    subtitle = "Guided hardware, Wi-Fi, keys, toolchain and web UI setup."
    key_hints = (("enter", "Open"), ("r", "Refresh"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.rows: list[dict] = []
        self.stats: dict = {}

    def on_enter(self) -> None:
        if self.rows:
            self._build()
        else:
            self.refresh()

    def refresh(self) -> None:
        def work(job):
            job.log("# running setup self-checks")
            rows = doctor.checks(self.app.paths, self.app)
            job.progress(1.0, "done")
            return rows

        self.subtitle = "running self-checks…"
        self.start("Setup checks", work, on_done=self._loaded, timeout=30)

    def _loaded(self, rows) -> None:
        self.rows = list(rows or [])
        self.stats = doctor.summary(self.rows)
        self._build()

    def _build(self) -> None:
        stats = self.stats or doctor.summary(self.rows)
        self.subtitle = (f"{stats.get('total', 0) - stats.get('issues', 0)}/"
                         f"{stats.get('total', 0)} checks healthy")
        steps = [
            MenuItem("1. Hardware self-test", "run Cinder Doctor checks",
                     status="verified" if self.stats.get("healthy") else "degraded",
                     icon="shield"),
            MenuItem("2. Wi-Fi / network", "connect or inspect adapters",
                     status="available", icon="wifi"),
            MenuItem("3. GPS", "source, receiver and diagnostics",
                     status="available", icon="net"),
            MenuItem("4. API keys", "WiGLE + WDGWars keys / test",
                     status="available", icon="net"),
            MenuItem("5. Toolchain", "install/update helper tools",
                     status="available", icon="code"),
            MenuItem("6. Theme / display", "pick dashboard theme",
                     status="available", icon="settings"),
            MenuItem("7. Web UI", "start/address/password", status="available",
                     icon="net"),
            MenuItem("8. Diagnostics", "save a redacted support bundle",
                     status="available", icon="logs"),
            MenuItem("Finish", "return to Cinder", status="available",
                     icon="power"),
        ]
        self.set_items(steps, keep=True)
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        label = item.label
        if label.startswith("1."):
            self.app.push(DoctorScreen(self.app))
        elif label.startswith("2."):
            from .wifi import WifiScreen
            self.app.push(WifiScreen(self.app))
        elif label.startswith("3."):
            from .gps import GpsScreen
            self.app.push(GpsScreen(self.app))
        elif label.startswith("4."):
            from .wardrive_files import WardriveFilesScreen
            self.app.push(WardriveFilesScreen(self.app))
        elif label.startswith("5."):
            from .toolchain import ToolchainScreen
            self.app.push(ToolchainScreen(self.app))
        elif label.startswith("6."):
            from .settings import ThemePickerScreen
            self.app.push(ThemePickerScreen(self.app))
        elif label.startswith("7."):
            try:
                if getattr(self.app, "webui", None) is None:
                    self.app.start_webui()
                self.app.toast(self.app.webui.primary_url[:64])
            except OSError as exc:
                self.app.toast(str(exc)[:60])
            self.refresh()
        elif label.startswith("8."):
            self.app.push(DoctorScreen(self.app))
        elif label == "Finish":
            self.app.back()


class CapsScreen(ListScreen):
    title = "Caps / HATs"
    breadcrumb = "System / Caps"
    subtitle = "Expansion cap detection, power rails and guidance."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        caps = self.app.caps
        rows = []
        for key, label in (("lora", "Cap LoRa-1262 / GPS"),
                           ("subghz", "Cap CC1101 Sub-GHz"),
                           ("nfc", "Cap CC1101 NFC"),
                           ("ir", "Infrared transceiver"),
                           ("gpio", "GPIO / I²C"),
                           ("wifi", "Wi-Fi radio"),
                           ("bluetooth", "Bluetooth radio")):
            cap = caps.get(key)
            if cap is None:
                continue
            rows.append(MenuItem(
                label, f"{cap.status} · {cap.detail}",
                status="verified" if cap.status in ("verified", "ready") else
                "degraded" if cap.ok else "unavailable",
                icon="wifi" if "Cap" in label else "shield", data=cap))
        rows += [
            MenuItem("Cinder Doctor", "full self-check + fixes",
                     status="available", icon="shield"),
            MenuItem("Adapters / radio ownership", "interfaces and leases",
                     status="available", icon="wifi"),
            MenuItem("Cap power rails", "EXT 5V / Grove 5V status",
                     status="available", icon="power"),
        ]
        self.set_items(rows, keep=False)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Cinder Doctor":
            self.app.push(DoctorScreen(self.app))
        elif item.label == "Adapters / radio ownership":
            from .adapters import AdapterScreen
            self.app.push(AdapterScreen(self.app))
        elif item.label == "Cap power rails":
            lines = ["# Cap power"]
            try:
                from ..hardware import cappower
                lines += ["", "# cap power"]
                if hasattr(cappower, "cap_power_status"):
                    status = cappower.cap_power_status()
                    if isinstance(status, dict):
                        for key, value in status.items():
                            lines.append(f"{key!s:12} {value}")
                    else:
                        lines.append(str(status))
                elif hasattr(cappower, "cap_power_enabled"):
                    lines.append(f"enabled      {cappower.cap_power_enabled()}")
                else:
                    lines.append("cap power driver not available")
            except Exception as exc:  # noqa: BLE001
                lines += ["", f"cap power unavailable: {exc}"]
            try:
                from ..hardware import radio
                lines += ["", "# radio ownership"] + radio.status_lines(
                    data_root=self.app.paths.data)
            except Exception:  # noqa: BLE001, S110
                pass
            if len(lines) == 1:
                lines.append("Cap power driver not available")
            self.app.push(TextScreen(self.app, "Cap power", lines,
                                     self.breadcrumb + " / Power"))
        elif hasattr(item.data, "as_text"):
            self.app.push(TextScreen(self.app, "Capability",
                                     [item.data.as_text()],
                                     self.breadcrumb + " / Cap"))
