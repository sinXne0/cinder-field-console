"""System health, storage breakdown and safe cleanup actions."""

from __future__ import annotations

from ..hardware import health, loot
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen


class HealthScreen(ListScreen):
    title = "Health & storage"
    breadcrumb = "Settings / System / Health"
    subtitle = "Live host facts, disk usage and safe cleanup."
    key_hints = (("enter", "Open"), ("r", "Refresh"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.snapshot: dict = {}
        self.report: list[dict] = []

    def on_enter(self) -> None:
        self._load()

    def refresh(self) -> None:
        self._load()

    def _load(self) -> None:
        def work(job):
            job.log("reading system health")
            data = health.snapshot(self.app.paths)
            job.progress(0.5, "storage")
            report = health.storage_report(self.app.paths)
            job.progress(1.0, "done")
            return data, report

        self.start("Health check", work, on_done=self._loaded, timeout=30)

    def _loaded(self, result) -> None:
        data, report = result if isinstance(result, tuple) else ({}, [])
        self.snapshot = data
        self.report = report
        self._build()

    def _build(self) -> None:
        data = self.snapshot
        temp = data.get("temp_c")
        temp_state = data.get("temp_state", "?")
        disk = data.get("disk") or {}
        battery = data.get("battery") or {}
        memory_total = int(data.get("memory_total") or 0)
        memory_available = int(data.get("memory_available") or 0)
        total_storage = health.storage_total(self.report)
        partial = any(not row.get("complete", True) for row in self.report)
        backups = next((row for row in self.report
                        if row.get("name") == "OTA backups"), {})
        backup_count = int(backups.get("files") or 0)
        battery_detail = "not exposed"
        if battery:
            battery_detail = f"{battery.get('capacity', '?')}% · {battery.get('status', '?')}"
            runtime = battery.get("runtime_hours")
            if runtime:
                battery_detail += f" · {runtime:.1f} h"
            elif battery.get("voltage"):
                battery_detail += f" · {battery['voltage'] / 1e6:.2f} V"
        temp_detail = (f"{temp:.1f} C · {temp_state}" if temp is not None
                       else "not exposed")
        disk_detail = (f"{loot.size_text(disk.get('used', 0))} / "
                       f"{loot.size_text(disk.get('total', 0))} · "
                       f"{loot.size_text(disk.get('free', 0))} free")
        self.set_items([
            MenuItem("Temperature", temp_detail,
                     status=("error" if temp_state == "CRITICAL" else
                             "degraded" if temp_state == "HOT" else "available"),
                     icon="shield"),
            MenuItem("Battery", battery_detail,
                     status="available", icon="power"),
            MenuItem("Memory",
                     f"{(memory_total - memory_available) // (1024**2)} / "
                     f"{memory_total // (1024**2)} MiB used",
                     status="available", icon="code"),
            MenuItem("Disk", disk_detail,
                     status=("error" if data.get("disk_state") == "LOW" else
                             "degraded" if data.get("disk_state") == "TIGHT"
                             else "available"),
                     icon="logs"),
            MenuItem("Throttling", data.get("throttled") or "not exposed",
                     status="available", icon="power"),
            MenuItem("Storage breakdown",
                     f"{loot.size_text(total_storage)} · {len(self.report)} areas"
                     + (" · partial" if partial else ""),
                     status="available", icon="logs"),
            MenuItem("Services", "cinder, network, radios", status="available",
                     icon="net"),
            MenuItem("Clean OTA cache", "keep newest download", status="available",
                     icon="delete"),
            MenuItem("Prune update backups",
                     f"keep newest · {backup_count} now",
                     status=("degraded" if backup_count > 3 else "available"),
                     icon="delete"),
            MenuItem("Purge old logs",
                     f"older than {self.app.settings.log_retention_days} days",
                     status="available", icon="delete"),
            MenuItem("Open loot", "captures and artifacts", status="available",
                     icon="logs"),
            MenuItem("Open logs", "session history", status="available",
                     icon="logs"),
            MenuItem("Refresh", "read again", status="available", icon="settings"),
        ], keep=False)

    def on_activate(self, item: MenuItem) -> None:
        label = item.label
        if label == "Temperature":
            self.app.push(TextScreen(self.app, "Temperature",
                                     health.snapshot_lines(self.snapshot),
                                     "Health / Temperature"))
        elif label == "Storage breakdown":
            self.app.push(TextScreen(self.app, "Storage breakdown",
                                     self._storage_lines(),
                                     "Health / Storage"))
        elif label == "Services":
            self.app.push(TextScreen(self.app, "Services",
                                     self._service_lines(),
                                     "Health / Services"))
        elif label == "Clean OTA cache":
            self._confirm(
                "Clean OTA cache",
                "Remove stale partial downloads and keep only the newest "
                "verified OTA archive?",
                "Clean", self._clean_ota)
        elif label == "Prune update backups":
            self._confirm(
                "Prune update backups",
                "Delete all but the newest /opt/cinder backup?\n\n"
                "Keep at least one if you may need to roll back.",
                "Prune", self._prune_backups, danger=True)
        elif label == "Purge old logs":
            self._confirm(
                "Purge old logs",
                f"Delete session logs older than "
                f"{self.app.settings.log_retention_days} days?",
                "Purge", self._purge_logs, danger=True)
        elif label == "Open loot":
            from .loot import LootScreen
            self.app.push(LootScreen(self.app))
        elif label == "Open logs":
            from .logs import LogsScreen
            self.app.push(LogsScreen(self.app))
        elif label == "Refresh":
            self._load()

    def _confirm(self, title: str, body: str, action: str, callback,
                 danger: bool = False) -> None:
        self.app.confirm(title, body, action, callback, danger=danger)

    def _clean_ota(self) -> None:
        ok, message = health.prune_ota(self.app.paths)
        self.app.log.event("storage", "clean", ok=ok, detail=message)
        self.app.toast(message)
        self._load()

    def _prune_backups(self) -> None:
        ok, message = health.prune_backups()
        self.app.log.event("storage", "prune", ok=ok, detail=message)
        self.app.toast(message)
        self._load()

    def _purge_logs(self) -> None:
        ok, message = health.purge_logs(self.app.log)
        self.app.log.event("storage", "purge", ok=ok, detail=message)
        self.app.toast(message)
        self._load()

    def _storage_lines(self) -> list[str]:
        lines = ["# storage by area", ""]
        for row in self.report:
            if row.get("note"):
                lines.append(f"{row['name']:<16} {row['note']}")
                continue
            suffix = "" if row.get("complete", True) else " (partial)"
            lines.append(f"{row['name']:<16} {loot.size_text(row['bytes']):>10}"
                         f"  {row['files']} files{suffix}")
        lines += ["", f"measured total   "
                  f"{loot.size_text(health.storage_total(self.report))}"]
        if any(row.get("note") for row in self.report):
            lines += ["", "# note",
                      "Unmeasured backups are skipped for speed.",
                      "Prune update backups to reclaim that space."]
        disk = self.snapshot.get("disk") or {}
        lines += [
            "",
            "# root filesystem",
            f"used             {loot.size_text(disk.get('used', 0))}",
            f"free             {loot.size_text(disk.get('free', 0))}",
            f"use              {disk.get('percent', 0)}%",
            "",
            "# paths",
        ]
        for row in self.report:
            lines.append(f"{row['name']:<16} {row['path']}")
        return lines

    def _service_lines(self) -> list[str]:
        lines = ["# services", ""]
        for label, state in (self.snapshot.get("services") or {}).items():
            mark = "+" if state == "active" else "!"
            lines.append(f"{mark} {label:<14} {state}")
        lines += ["", "# notes", "Failed services are not restarted automatically."]
        return lines
