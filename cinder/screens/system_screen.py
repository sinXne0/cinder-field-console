"""System status, capabilities and power actions."""

from __future__ import annotations

from pathlib import Path

from ..config import save_settings
from ..hardware import loot, power, system, update
from ..ui.widgets import MenuItem
from ..version import __version__
from .base import ListScreen, TextScreen
from .run import run_job_output, run_output


class SystemScreen(ListScreen):
    title = "System"
    breadcrumb = "Settings / System"
    subtitle = "Board facts, capability matrix and safe power actions."

    def on_enter(self) -> None:
        items = [
            MenuItem("Terminal", "Kali Linux bash", status="available", icon="code"),
            MenuItem("Preview boot screen", "ARASAKA rain", status="available",
                     icon="media"),
            MenuItem("Status", "host + power", status="available", icon="shield"),
            MenuItem("Loot", self._loot_detail(), status="available", icon="logs"),
            MenuItem("Store tools", "QR, repair, service", status="available",
                     icon="settings"),
            MenuItem("Capabilities", "module matrix", status="available", icon="settings"),
            MenuItem("Power / thermal", "battery + temp", status="available", icon="power"),
            MenuItem("Health & storage", self.app.storage_text(), status="available",
                     icon="shield"),
            MenuItem("Cinder Doctor", "self-check: radios, caps, tools, uploads",
                     status="available", icon="shield"),
            MenuItem("Setup wizard", "guided first-run configuration",
                     status="available", icon="code"),
            MenuItem("Caps / HATs", "cap detection, power rails, guidance",
                     status="available", icon="wifi"),
            MenuItem("Mission & Report", "named session + redacted evidence ZIP",
                     status="available", icon="logs"),
            MenuItem("Jobs centre", "active and recent background jobs",
                     status="available", icon="power"),
            MenuItem("Toolchain health", "tool versions + apt updates",
                     status="available", icon="code"),
            MenuItem("Diagnostics bundle", "redacted logs + status zip",
                     status="available", icon="logs"),
            MenuItem("Config backups", "export / restore settings (no secrets)",
                     status="available", icon="logs"),
            MenuItem("Encrypted vault", "AES-256 lock for loot files",
                     status="available", icon="shield"),
            MenuItem("Licenses / SBOM", "components, licenses and notices",
                     status="available", icon="help"),
            MenuItem("Network addresses", "ip addr", status="available", icon="net"),
            MenuItem("Updates", "image-based", status="available", icon="code"),
            MenuItem("Stop all radio", "panic stop + restore adapters",
                     status="available", icon="power", meta={"active": True}),
            MenuItem("Reboot", "confirmed", status="available", icon="power"),
            MenuItem("Power off", "confirmed", status="available", icon="power"),
        ]
        self.set_items(items, keep=True)

    def refresh(self) -> None:
        self.on_enter()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Terminal":
            from .terminal import TerminalScreen
            self.app.push(TerminalScreen(self.app))
        elif item.label == "Preview boot screen":
            path = self.app.paths.app / "bin" / "boot-splash"
            if not path.exists():
                self.app.toast("boot splash not installed")
                return
            self.app.launch_fullscreen([str(path)], "ARASAKA boot screen")
        elif item.label == "Status":
            run_output(self.app, "System status",
                       lambda job: _lines(job, system.summary_lines()), "Settings / System / Status", timeout=10)
        elif item.label == "Capabilities":
            self.app.push(CapabilityScreen(self.app))
        elif item.label == "Power / thermal":
            run_output(self.app, "Power / thermal",
                       lambda job: _lines(job, power.lines()), "Settings / System / Power", timeout=8)
        elif item.label == "Health & storage":
            from .health import HealthScreen
            self.app.push(HealthScreen(self.app))
        elif item.label == "Cinder Doctor":
            from .doctor import DoctorScreen
            self.app.push(DoctorScreen(self.app))
        elif item.label == "Setup wizard":
            from .doctor import SetupWizardScreen
            self.app.push(SetupWizardScreen(self.app))
        elif item.label == "Caps / HATs":
            from .doctor import CapsScreen
            self.app.push(CapsScreen(self.app))
        elif item.label == "Mission & Report":
            from .mission_report import MissionReportScreen
            self.app.push(MissionReportScreen(self.app))
        elif item.label == "Jobs centre":
            self.app.open_jobs()
        elif item.label == "Toolchain health":
            from .toolchain import ToolchainScreen
            self.app.push(ToolchainScreen(self.app))
        elif item.label == "Diagnostics bundle":
            self._diagnostics_bundle()
        elif item.label == "Config backups":
            from .backup import BackupScreen
            self.app.push(BackupScreen(self.app))
        elif item.label == "Encrypted vault":
            from .vault import VaultScreen
            self.app.push(VaultScreen(self.app))
        elif item.label == "Licenses / SBOM":
            from . import licenses
            self.app.push(licenses.screen(self.app))
        elif item.label == "Loot":
            from .loot import LootScreen
            self.app.push(LootScreen(self.app))
        elif item.label == "Store tools":
            from .apps import StoreScreen
            self.app.push(StoreScreen(self.app))
        elif item.label == "Network addresses":
            run_output(self.app, "Addresses",
                       lambda job: _lines(job, _address_lines()), "Settings / System / Network", timeout=6)
        elif item.label == "Updates":
            self.app.push(UpdatesScreen(self.app))
        elif item.label == "Stop all radio":
            self.app.require_active(
                "", "Cancel every radio job, stop scans and attacks, kill the "
                    "rogue AP, and restore monitor interfaces to managed mode.",
                self.app.panic_stop, confirm_key="STOP", confirm_label="Stop all")
        elif item.label == "Reboot":
            self.app.system_action("reboot")
        elif item.label == "Power off":
            self.app.system_action("poweroff")

    def _diagnostics_bundle(self) -> None:
        from ..hardware import diagnostics

        def work(job):
            job.log("# collecting redacted diagnostics bundle")
            target = diagnostics.collect(self.app.paths, app=self.app,
                                         log=self.app.log)
            job.log("+ saved " + str(target))
            job.progress(1.0, "done")
            return target

        def done(job):
            if job.error:
                self.app.toast("diagnostics failed: " + job.error[:40])
                return
            target = job.result
            self.app.toast(f"saved {getattr(target, 'name', 'diagnostics zip')}"[:64])
            self.app.invalidate()

        run_job_output(self.app, "Diagnostics bundle", work,
                       "Settings / System / Diagnostics", timeout=20,
                       on_done=done)

    def _loot_detail(self) -> str:
        info = loot.summary(self.app.paths)
        return f"{info['files']} files · {loot.size_text(info['bytes'])}"


class UpdatesScreen(ListScreen):
    """Over-the-air updates from the configured release feed."""

    title = "Updates"
    breadcrumb = "Settings / System / Updates"
    subtitle = "Checks, downloads and applies from the configured feed."

    def __init__(self, app):
        super().__init__(app)
        self.latest: dict | None = None

    def on_enter(self) -> None:
        self._build()

    def _build(self) -> None:
        url = self.app.settings.update_url
        channel = getattr(self.app.settings, "ota_channel", "stable")
        auto_apply = bool(getattr(self.app.settings, "ota_apply_on_charge", False))
        items = [
            MenuItem("Current version", __version__, status="available", icon="settings"),
            MenuItem("Update feed", url or "not configured", status="available", icon="net"),
            MenuItem("Release channel",
                     f"{channel} · {update.manifest_filename(channel)}",
                     status="available", icon="settings"),
            MenuItem("Apply on charger",
                     "on · auto-applies verified updates" if auto_apply else "off",
                     status="available" if not auto_apply else "unverified",
                     icon="power"),
        ]
        if self.latest:
            version = self.latest.get("version", "?")
            notes = self.latest.get("notes") or ""
            if isinstance(notes, list):
                notes = " · ".join(str(row) for row in notes[:2])
            notes = str(notes).splitlines()[0] if str(notes).strip() else ""
            items.append(MenuItem(f"Apply {version}",
                                  notes[:56] or "download + install",
                                  status="available", icon="code",
                                  meta={"active": True}))
            items.append(MenuItem("Release notes",
                                  f"what changed in {version}",
                                  status="available", icon="help"))
        backup = update.latest_backup(Path("/opt/cinder"))
        if backup is not None:
            info = update.backup_info(backup)
            version = info.get("version") or "?"
            items.append(MenuItem("Rollback last update",
                                  f"restore v{version} · {backup.name}",
                                  status="available", icon="power",
                                  meta={"active": True}))
        items.append(MenuItem("Check for updates", f"network fetch ({channel})",
                              status="available" if url else "unavailable",
                              enabled=bool(url), reason="set the Update URL first",
                              icon="net", meta={"active": True}))
        items.append(MenuItem("How updates work", "channel, policy + rollback",
                              status="available", icon="shield"))
        self.set_items(items, keep=True)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Check for updates":
            self._check()
        elif item.label == "Apply on charger":
            if getattr(self.app.settings, "ota_apply_on_charge", False):
                self.app.settings.ota_apply_on_charge = False
                save_settings(self.app.paths, self.app.settings)
                self._build()
                self.app.toast("apply on charger off")
            else:
                self.app.confirm(
                    "Apply updates on charger",
                    "When charging and online, Cinder will check the selected "
                    "release channel and automatically apply a newer verified "
                    "signed update, then wait for a restart. The current "
                    "install is backed up and restored if verification fails.",
                    "Enable", self._enable_auto_apply, danger=True)
        elif item.label.startswith("Apply "):
            self._apply()
        elif item.label == "Rollback last update":
            self._rollback()
        elif item.label == "Update feed":
            self.app.prompt("Update URL", "HTTPS base URL of the release feed",
                            self.app.settings.update_url, self._set_url, max_len=200)
        elif item.label == "Release channel":
            current = getattr(self.app.settings, "ota_channel", "stable")
            new_channel = "beta" if current != "beta" else "stable"
            self.app.settings.ota_channel = new_channel
            save_settings(self.app.paths, self.app.settings)
            self.latest = None
            self._build()
            self.app.toast(f"update channel: {new_channel}")
        elif item.label == "Release notes":
            lines = (update.release_notes_lines(self.latest) if self.latest
                     else ["# Release notes", "", "Check for updates first."])
            self.app.push(TextScreen(self.app, "Release notes", lines,
                                     "Settings / System / Updates"))
        elif item.label == "How updates work":
            self.app.push(TextScreen(self.app, "Updates / How", _update_policy_lines(),
                                     "Settings / System / Updates"))

    def _set_url(self, text: str) -> None:
        value = text.strip().rstrip("/")
        if value and not value.startswith("https://"):
            self.app.toast("Use an https:// URL")
            return
        self.app.settings.update_url = value
        save_settings(self.app.paths, self.app.settings)
        self.latest = None
        self._build()
        self.app.invalidate()
        self.app.toast("update feed set")

    def _enable_auto_apply(self) -> None:
        self.app.settings.ota_apply_on_charge = True
        save_settings(self.app.paths, self.app.settings)
        self._build()
        self.app.toast("auto-apply on charger enabled")

    def _check(self) -> None:
        base = self.app.settings.update_url

        def work(job):
            from ..hardware import update
            channel = getattr(self.app.settings, "ota_channel", "stable")
            job.log(f"$ check {update.manifest_url(base, channel)}")
            try:
                manifest = update.check(base, channel=channel)
            except Exception as exc:  # network / JSON / validation
                job.log("!" + str(exc))
                raise
            job.log(f"channel  {manifest.get('channel', channel)}")
            job.log(f"version  {manifest['version']}")
            job.log(f"artifact {manifest['artifact']}")
            if update.newer(manifest["version"]):
                job.log(f"+ version {manifest['version']} is available")
                return manifest
            job.log("+ already up to date")
            return None

        self.app.confirm("Check for updates",
                         f"Contact the release feed at\n{base}\n\nThis makes a network request.",
                         "Check", lambda: self._start("Check for updates", work, self._on_checked))

    def _on_checked(self, manifest) -> None:
        self.latest = manifest
        self._build()
        self.app.toast(f"update {manifest['version']} available" if manifest else "up to date")

    def _apply(self) -> None:
        manifest = self.latest
        if manifest is None:
            self.app.toast("check for updates first")
            return
        base = self.app.settings.update_url

        def work(job):
            from ..hardware import update
            dest = update.download_dir(self.app.paths)
            root = Path("/opt/cinder")
            ok, message = update.preflight_download(dest)
            job.log(("+ " if ok else "!") + message)
            if not ok:
                return False
            job.log(f"$ download {manifest['artifact']}")
            job.progress(0.1, "downloading")
            try:
                tarball = update.download(base, manifest["artifact"],
                                          manifest["sha256"], dest, timeout=300)
            except Exception as exc:
                job.log("!" + str(exc))
                return False
            job.log(f"+ checksum verified: {tarball.name}")
            if not update.verify_sha256(tarball, manifest["sha256"]):
                job.log("! checksum changed before extraction; rejected")
                return False
            ok, message = update.preflight_apply(tarball, root)
            job.log(("+ " if ok else "!") + message)
            if not ok:
                return False
            job.progress(0.6, "applying")
            try:
                backup = update.apply(tarball, root)
            except Exception as exc:
                job.log("!" + str(exc))
                self.app.log.event("update", "apply", ok=False,
                                   version=manifest.get("version", ""),
                                   detail=str(exc)[:160])
                return False
            job.log(f"+ previous install backed up: {backup}")
            ok, message = update.verify_install(root)
            job.log(("+ " if ok else "!") + message)
            if not ok:
                try:
                    update.restore(backup, root)
                    job.log("+ rolled back to the previous install")
                except Exception as exc:
                    job.log("! rollback failed: " + str(exc))
                self.app.log.event("update", "apply", ok=False,
                                   version=manifest.get("version", ""),
                                   detail=str(message)[:160])
                return False
            for line in update.post_apply(root):
                job.log("+ " + line)
            try:
                marker = update.write_health_marker(
                    self.app.paths, backup, manifest["version"], root=root)
                job.log(f"+ health marker: {marker}")
            except OSError as exc:
                job.log("! health marker failed: " + str(exc))
            for removed in update.cleanup_downloads(dest, keep=1):
                job.log(f"+ pruned {removed.name}")
            for removed in update.prune_backups(root, keep=1):
                job.log(f"+ pruned backup {removed.name}")
            job.log("+ applied; restart CINDER to complete")
            job.progress(1.0, "applied")
            self.app.log.event("update", "apply", ok=True,
                               version=manifest.get("version", ""),
                               detail=f"backup {backup.name}")
            return True

        self.app.confirm("Apply update",
                         f"Download and install {manifest['version']} from\n{base}\n\n"
                         "The current install is backed up first.",
                         "Apply", lambda: self._start("Apply update", work, self._on_applied),
                         danger=True)

    def _rollback(self) -> None:
        backup = update.latest_backup(Path("/opt/cinder"))
        if backup is None:
            self.app.toast("no update backup found")
            return

        def work(job):
            job.log(f"$ restore {backup.name}")
            try:
                update.restore(backup, Path("/opt/cinder"))
            except Exception as exc:
                job.log("!" + str(exc))
                return False
            for line in update.post_apply(Path("/opt/cinder")):
                job.log("+ " + line)
            update.clear_health_marker(self.app.paths)
            job.log("+ restored; restart CINDER to complete")
            self.app.log.event("update", "rollback", ok=True,
                               detail=backup.name)
            return True

        self.app.confirm("Rollback update",
                         f"Restore\n{backup.name}\n\n"
                         "The current /opt/cinder is replaced by the backup.",
                         "Rollback",
                         lambda: self._start("Rollback", work, self._on_applied),
                         danger=True)

    def _on_applied(self, ok) -> None:
        self.latest = None
        self._build()
        if ok:
            self.app.confirm("Restart CINDER", "Update applied. Restart the interface now "
                             "to run the new version?", "Restart",
                             lambda: self.app.system_action("restart",
                                                            confirm=False),
                             danger=True)
        else:
            self.app.toast("update failed")

    def _start(self, label, work, on_done) -> None:
        self.start(label, work, on_done=on_done, timeout=360)


def _update_policy_lines() -> list[str]:
    return [
        "# how updates work",
        "CINDER pulls from a small self-hosted feed:",
        "a version.json manifest plus a source",
        "tarball and its SHA-256 checksum.",
        "",
        "1. Check   fetch and compare versions",
        "2. Apply   download, verify checksum,",
        "           back up /opt/cinder, extract",
        "3. Restart reload the interface",
        "",
        "# safety",
        "Nothing downloads or applies without an",
        "explicit confirmation. Downloads stage in",
        "/var/tmp and are checksum-verified.",
        "Free space is checked before download and",
        "again before extraction. The extracted",
        "tree must import and compile, or the old",
        "install is restored automatically.",
        "A health marker confirms the next start;",
        "a crash loop restores the backup.",
        "/var/lib and /var/log/cinder are untouched.",
        "",
        "The feed is the operator's own URL, set in",
        "Settings -> Update URL. Stable and beta",
        "channels read version.json and",
        "version-beta.json from the same signed",
        "feed. Release notes come from the signed",
        "manifest. Automatic updates are off by",
        "default; 'Apply on charger' is an explicit",
        "opt-in limited to one check every 6 hours.",
    ]


class CapabilityScreen(ListScreen):
    title = "Capabilities"
    breadcrumb = "Settings / System / Capabilities"
    subtitle = "VERIFIED on this device. READY host-tested. UNVERIFIED not tested here."

    def on_enter(self) -> None:
        items = []
        for key, cap in self.app.caps.items():
            items.append(MenuItem(cap.label, detail=cap.status, status=cap.status,
                                  icon="shield", data=cap))
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        cap = item.data
        self.app.push(TextScreen(self.app, cap.label, [
            f"# {cap.label}",
            f"status   {cap.status}",
            f"detail   {cap.detail or '-'}",
            "",
            "# tools probed",
        ] + (cap.tools or ["none"]), f"Settings / System / {cap.label}"))


def _lines(job, lines) -> int:
    for line in lines:
        job.log(line)
    job.progress(1.0, "done")
    return 0


def _storage_lines(app) -> list[str]:
    lines = ["# storage", f"data        {app.paths.data}",
             f"logs        {app.paths.logs}",
             f"payloads    {app.paths.payloads_user}",
             f"free        {app.storage_text()}"]
    try:
        usage = __import__("shutil").disk_usage("/")
        lines += [f"root total  {usage.total // (1024**3)} GiB",
                  f"root used   {usage.used // (1024**3)} GiB",
                  f"root free   {usage.free // (1024**3)} GiB"]
    except OSError:
        lines.append("root        unknown")
    return lines


def _address_lines() -> list[str]:
    from ..hardware.capability import run
    rc, out, _ = run(["ip", "-br", "addr"], timeout=3)
    lines = ["# addresses"] + (out.splitlines() if rc == 0 else ["ip addr unavailable"])
    rc, out, _ = run(["ip", "route", "show", "default"], timeout=3)
    lines += ["", "# default route"] + (out.splitlines() if rc == 0 else ["unavailable"])
    return lines
