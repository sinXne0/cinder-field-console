"""Command palette: search modules, actions, loot, logs and wardrive files."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .. import theme
from ..hardware import loot, wardrive
from ..logging import read_log
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen


@dataclass
class _Command:
    label: str
    detail: str
    icon: str
    keywords: str
    run: object
    group: str = ""


class SearchScreen(ListScreen):
    title = "Commands"
    breadcrumb = "Search / Commands"
    subtitle = ""
    empty_text = "No matches."
    arrow_aliases = False
    key_hints = (("type", "Search"), ("enter", "Open"), ("esc", "Back"))

    def __init__(self, app):
        super().__init__(app)
        self.query = ""
        self.commands: list[_Command] = []

    def on_enter(self) -> None:
        self._build_commands()
        self._apply(keep=False)

    # -- command sources -------------------------------------------------
    def _build_commands(self) -> None:
        from .home import CATEGORY_LABELS, MODULES
        commands: list[_Command] = []

        def add(label, detail, icon, keywords, run, group=""):
            commands.append(_Command(label, detail, icon, keywords, run, group))

        # Quick actions first.
        add("Notifications", "recent uploads, updates and radio events",
            "logs", "activity unread feed alerts", self.app.open_activity,
            "Action")
        add("Mission Control", "GPS, radios, queue and health in one view",
            "shield", "mission control dashboard status gps radios",
            self._push_mission, "Action")
        add("GPS diagnostics", "receiver, satellites, antenna and NMEA",
            "net", "gps gnss satellites antenna nmea lc86 glytch",
            self._push_gps, "Action")
        add("Adapters", "Wi-Fi, Bluetooth and USB serial receivers",
            "wifi", "adapter monitor restore bluetooth usb serial",
            self._push_adapters, "Action")
        add("NetPoison", "IPv6 RA, DHCPv6 DNS, WPAD lab and SMB relay",
            "shield", "netpoison ipv6 ra dhcpv6 wpad dns rebind ntlm relay smb",
            lambda: self._open_module("netpoison"), "Action")
        add("RF waveform bench", "Sub-GHz capture waveform, compare and sweep",
            "wifi", "waveform rf subghz ook pulse replay compare sweep jitter",
            self._push_subghz_captures, "Action")
        add("IR waveform bench", "Raw IR capture, waveform and replay",
            "ir", "waveform ir infrared lirc mode2 pulse replay compare",
            self._push_ir_captures, "Action")
        add("Upload queue", "failed uploads waiting to retry",
            "wifi", "upload queue retry offline wigle wdgwars",
            self._push_queue, "Action")
        add("Health & storage", "temperature, battery, disk and cleanup",
            "shield", "health storage disk cleanup prune logs",
            lambda: self._push_health(), "Action")
        add("Updates", "check, apply or roll back Cinder",
            "code", "ota update rollback version", self._push_updates,
            "Action")
        add("Cinder Doctor", "self-check: radios, caps, tools, uploads and services",
            "shield", "doctor health check diagnose self-test caps hardware",
            lambda: self._push_screen("doctor"), "Action")
        add("Setup wizard", "guided hardware, Wi-Fi, keys, toolchain and web UI setup",
            "code", "setup wizard first run configure guide onboarding",
            lambda: self._push_screen("setup"), "Action")
        add("Caps / HATs", "cap detection, power rails and guidance",
            "wifi", "caps hats lora cc1101 nfc gps ir power rails",
            lambda: self._push_screen("caps"), "Action")
        add("Mission & Report", "named mission workspace and redacted report ZIP",
            "logs", "mission report export evidence case timeline zip",
            lambda: self._push_screen("missionreport"), "Action")
        add("Jobs centre", "active and recent background jobs with progress and cancel",
            "power", "jobs centre running background progress cancel ctrl+j",
            self.app.open_jobs, "Action")
        add("Encrypted vault", "OpenSSL AES-256 lock for loot files",
            "shield", "vault encrypt lock aes openssl passphrase loot",
            lambda: self._push_screen("vault"), "Action")
        add("Config backups", "export or restore settings without secrets",
            "logs", "backup restore config settings export import zip",
            lambda: self._push_screen("backup"), "Action")
        add("Licenses / SBOM", "components, licenses and notices",
            "help", "licenses sbom components mit notices mit license",
            lambda: self._push_screen("licenses"), "Action")
        add("Wardrive files", "select, upload or delete wardrive CSVs",
            "logs", "wardrive files upload delete wigle wdgwars",
            self._push_wardrive_files, "Action")
        add("Wardrive CSV tools", "summary, merge, dedupe, strip BLE, retention",
            "logs", "wardrive csv merge dedupe compact strip ble summary retention",
            self._push_wardrive_tools, "Action")
        add("Diagnostics bundle", "redacted logs, versions and status ZIP",
            "logs", "diagnostics bundle zip logs support debug",
            self._push_diagnostics, "Action")
        add("Loot", "captures, handshakes and payload output",
            "logs", "loot files pcap handshake", self._push_loot, "Action")
        add("Logs", "session history and current log",
            "logs", "log sessions events", self._push_logs, "Action")
        add("Settings", "appearance, policy and web UI",
            "settings", "settings theme accent password", self._push_settings,
            "Action")
        add("Theme picker", "dashboard art, palette and layout",
            "settings", "theme palette pager amber background",
            self._push_theme, "Action")
        add("System", "status, updates and power actions",
            "shield", "system status power reboot", self._push_system,
            "Action")
        add("Terminal", "Kali Linux shell", "code", "terminal bash shell",
            self._push_terminal, "Action")
        add("Stop all radio", "panic stop and restore adapters",
            "power", "panic stop kill radio adapters", self._panic, "Action")
        add("Help", "keys and screen reference", "help", "help keys manual",
            self._push_help, "Action")

        for key, label, icon, sub, category in MODULES:
            category_name = CATEGORY_LABELS.get(category, category)
            add(label, f"{sub} · {category_name.title()}", icon,
                f"{key} {sub} {category_name}",
                lambda key=key: self._open_module(key), "Module")

        # Local data.  These are only shown while a query is active so the
        # empty palette stays short.
        try:
            for row in loot.files(self.app.paths, limit=150):
                add(row.rel, f"Loot · {loot.size_text(row.size)}", row.icon,
                    f"loot {row.rel} {row.path.suffix}",
                    lambda path=row.path: self._preview_loot(path), "Loot")
        except Exception:
            pass
        try:
            for path in wardrive.files(self.app.paths)[:50]:
                try:
                    size = path.stat().st_size
                except OSError:
                    size = 0
                add(path.name, f"Wardrive CSV · {loot.size_text(size)}", "logs",
                    f"wardrive csv wigle {path.name}",
                    lambda path=path: self._open_wardrive(path), "Wardrive")
        except Exception:
            pass
        try:
            for path in self.app.log.list_sessions()[:25]:
                add(path.name, "Session log · local", "logs",
                    f"log session {path.name}",
                    lambda path=path: self._preview_log(path), "Logs")
        except Exception:
            pass
        self.commands = commands

    def _apply(self, keep: bool = False) -> None:
        needle = self.query.strip().lower()
        rows = []
        for command in self.commands:
            if not needle and command.group in ("Loot", "Wardrive", "Logs"):
                continue
            haystack = f"{command.label} {command.detail} {command.keywords}".lower()
            if needle and needle not in haystack:
                continue
            rows.append((command, self._score(command, needle)))
        if needle:
            rows.sort(key=lambda row: (row[1], row[0].label.lower()))
        items = [MenuItem(command.label, command.detail, status="available",
                          icon=command.icon, data=command)
                 for command, _score in rows]
        self.set_items(items, keep=keep)

    @staticmethod
    def _score(command: _Command, needle: str) -> int:
        label = command.label.lower()
        if not needle:
            return 0
        if label.startswith(needle):
            return 0
        if needle in label:
            return 1
        if needle in command.keywords.lower():
            return 2
        return 3

    # -- actions ---------------------------------------------------------
    def _open_module(self, key: str) -> None:
        from .home import _make_screen
        screen = _make_screen(self.app, key)
        if screen is not None:
            self.app.push(screen)

    def _push_screen(self, key: str) -> None:
        self._open_module(key)

    def _push_mission(self) -> None:
        from .mission import MissionControlScreen
        self.app.push(MissionControlScreen(self.app))

    def _push_gps(self) -> None:
        from .gps import GpsScreen
        self.app.push(GpsScreen(self.app))

    def _push_adapters(self) -> None:
        from .adapters import AdapterScreen
        self.app.push(AdapterScreen(self.app))

    def _push_queue(self) -> None:
        from .upload_queue import UploadQueueScreen
        self.app.push(UploadQueueScreen(self.app))

    def _push_subghz_captures(self) -> None:
        from .subghz import SubGhzCapturesScreen
        self.app.push(SubGhzCapturesScreen(self.app))

    def _push_ir_captures(self) -> None:
        from .ir import IRCapturesScreen
        self.app.push(IRCapturesScreen(self.app))

    def _push_health(self) -> None:
        from .health import HealthScreen
        self.app.push(HealthScreen(self.app))

    def _push_wardrive_files(self) -> None:
        from .wardrive_files import WardriveFilesScreen
        self.app.push(WardriveFilesScreen(self.app))

    def _push_wardrive_tools(self) -> None:
        from .wardrive_tools import WardriveToolsScreen
        self.app.push(WardriveToolsScreen(self.app))

    def _push_diagnostics(self) -> None:
        from .system_screen import SystemScreen
        screen = SystemScreen(self.app)
        self.app.push(screen)
        method = getattr(screen, "_diagnostics_bundle", None)
        if method is not None:
            method()

    def _push_updates(self) -> None:
        from .system_screen import UpdatesScreen
        self.app.push(UpdatesScreen(self.app))

    def _push_loot(self) -> None:
        from .loot import LootScreen
        self.app.push(LootScreen(self.app))

    def _push_logs(self) -> None:
        from .logs import LogsScreen
        self.app.push(LogsScreen(self.app))

    def _push_settings(self) -> None:
        from .settings import SettingsScreen
        self.app.push(SettingsScreen(self.app))

    def _push_theme(self) -> None:
        from .settings import ThemePickerScreen
        self.app.push(ThemePickerScreen(self.app))

    def _push_system(self) -> None:
        from .system_screen import SystemScreen
        self.app.push(SystemScreen(self.app))

    def _push_terminal(self) -> None:
        from .terminal import TerminalScreen
        self.app.push(TerminalScreen(self.app))

    def _push_help(self) -> None:
        from .base import HelpScreen
        self.app.push(HelpScreen(self.app))

    def _panic(self) -> None:
        self.app.confirm(
            "Stop all radio",
            "Cancel every radio job, stop scans and attacks, kill the rogue "
            "AP, and restore monitor interfaces to managed mode.",
            "Stop all", self.app.panic_stop, danger=True)

    def _preview_loot(self, path: Path) -> None:
        lines, binary = loot.preview(path, self.app.paths)
        self.app.push(TextScreen(
            self.app, "Loot preview" if binary else path.name, lines,
            "Search / Loot"))

    def _preview_log(self, path: Path) -> None:
        self.app.push(TextScreen(
            self.app, path.name, read_log(path, 800), "Search / Logs"))

    def _open_wardrive(self, path: Path) -> None:
        from .nightrider import NightriderFilesScreen
        screen = NightriderFilesScreen(self.app)
        self.app.push(screen)
        for index, item in enumerate(screen.menu.items):
            if getattr(item, "data", None) == path:
                screen.menu.index = index
                break

    # -- input and drawing ----------------------------------------------
    def on_key(self, event) -> bool:
        if event.ctrl and event.key == "r":
            self._build_commands()
            self._apply(keep=True)
            return True
        if event.key == "esc":
            if self.query:
                self.query = ""
                self._apply(keep=False)
            else:
                self.app.back()
            return True
        if event.key == "up":
            return self.menu.handle("up") == "move"
        if event.key == "down":
            return self.menu.handle("down") == "move"
        if event.key == "enter":
            item = self.menu.selected
            if item is None:
                return True
            command = item.data
            if command is not None:
                command.run()
            return True
        if event.key == "backspace":
            if self.query:
                self.query = self.query[:-1]
                self._apply(keep=False)
            return True
        char = event.ch or (event.key if len(event.key) == 1 else "")
        if char and not (event.ctrl or event.alt):
            self.query = (self.query + char)[:42]
            self._apply(keep=False)
            return True
        return False

    def draw_body(self, c) -> None:
        x0, y0, x1, y1 = self.body_rect()
        box_h = 20
        c.rect((x0, y0, x1, y0 + box_h), fill=theme.PANEL,
               outline=theme.ACCENT_DIM)
        prompt = self.query if self.query else "Type to search…"
        c.text((x0 + 7, y0 + box_h // 2), "> " + prompt, theme.TEXT_FONT,
               theme.TEXT if self.query else theme.TEXT_FAINT, anchor="lm")
        if self.query:
            cursor = x0 + 7 + c.text_width("> " + self.query, theme.TEXT_FONT)
            c.line((cursor, y0 + 4, cursor, y0 + box_h - 4), fill=theme.ACCENT)
        if self.loading:
            c.text(((x0 + x1) // 2, y0 + 34), "working…", theme.BODY_FONT,
                   theme.TEXT_DIM, anchor="mm")
            return
        self.menu.visible = max(1, (y1 - y0 - box_h - 2) // theme.ROW_H)
        if not self.menu.items:
            c.text(((x0 + x1) // 2, y0 + 34), self.empty_text,
                   theme.BODY_FONT, theme.TEXT_FAINT, anchor="ma")
            return
        self.menu.draw(c, x0, y0 + box_h + 2, x1 - x0,
                       y1 - y0 - box_h - 2)
