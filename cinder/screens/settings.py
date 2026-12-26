"""Settings: appearance, policy, scope and limits."""

from __future__ import annotations

import time
from dataclasses import asdict

from ..config import Settings, save_settings
from ..safety import ScopeGuard
from ..version import CODENAME, BUILD_DATE, __version__
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen

ACCENTS = ["teal", "acid", "amber"]


class SettingsScreen(ListScreen):
    title = "Settings"
    breadcrumb = "Settings"
    subtitle = "Saved locally. Scope is a safety control."

    def on_enter(self) -> None:
        self._build()

    def _build(self) -> None:
        s = self.app.settings
        current_theme = getattr(getattr(self.app, "theme", None), "info", None)
        theme_name = current_theme.display_name if current_theme is not None else s.theme
        accent_detail = s.accent if s.theme == "cinder-default" else "theme palette"
        ui = getattr(self.app, "webui", None)
        webui_detail = f"on · port {ui.port}" if ui is not None else "off"
        auto_active = bool(getattr(self.app, "privacy_auto", False))
        filming_detail = ("on · IP/AP/host" if s.privacy_blur else
                          ("auto · web UI" if auto_active else "off"))
        from .. import profiles
        profile_key = getattr(s, "workspace_profile", "field") or "field"
        profile = profiles.PROFILES.get(profile_key, profiles.PROFILES["field"])
        items = [
            MenuItem("Workspace profile",
                     f"{profile['label']} · {profile['description']}",
                     status="available", icon="shield"),
            MenuItem("System", "status, updates, power",
                     status="available", icon="shield"),
            MenuItem("Theme", theme_name, status="available", icon="settings"),
            MenuItem("Dashboard background",
                     "static ember art" if s.home_background else "theme only",
                     status="available", icon="settings"),
            MenuItem("Auto-start gpsd",
                     _onoff(getattr(s, "wardrive_auto_gpsd", True)),
                     status="available", icon="wifi"),
            MenuItem("Wardrive start on fix",
                     _onoff(getattr(s, "wardrive_wait_fix", True)),
                     status="available", icon="wifi"),
            MenuItem("Monitor-mode wardrive",
                     _onoff(getattr(s, "wardrive_monitor", True)),
                     status="available", icon="wifi"),
            MenuItem("Auto-upload wardrives",
                     _onoff(getattr(s, "wardrive_auto_upload", False)),
                     status="available", icon="net"),
            MenuItem("Wardrive retention",
                     (f"{int(getattr(s, 'wardrive_retention_days', 0) or 0)} days"
                      if getattr(s, "wardrive_retention_days", 0) else "off"),
                     status="available", icon="logs"),
            MenuItem("Wardrive storage cap",
                     (f"{int(getattr(s, 'wardrive_storage_cap_mb', 0) or 0)} MiB"
                      if getattr(s, "wardrive_storage_cap_mb", 0) else "off"),
                     status="available", icon="logs"),
            MenuItem("Accent colour", accent_detail, status="available", icon="settings"),
            MenuItem("Clock in status bar", _onoff(s.show_clock), status="available", icon="clock"),
            MenuItem("Reduced motion", _onoff(s.reduced_motion), status="available", icon="settings"),
            MenuItem("Filming mode", filming_detail, status="available", icon="shield"),
            MenuItem("Mask hostnames", _onoff(s.privacy_hostnames),
                     status="available", icon="shield"),
            MenuItem("Auto-blur web UI", _onoff(s.privacy_auto_webui),
                     status="available", icon="net"),
            MenuItem("Start screen", s.start_screen, status="available", icon="wifi"),
            MenuItem("Invert display colours",
                     "on" if getattr(s, "display_invert", False) else "off",
                     status="available", icon="settings"),
            MenuItem("Virtual web UI", webui_detail,
                     status="available" if ui is not None else "degraded",
                     icon="net", meta={"active": ui is not None}),
            MenuItem("Web UI address",
                     ui.primary_url if ui is not None else "not running",
                     status="available", icon="net"),
            MenuItem("Web UI port", str(s.webui_port), status="available", icon="settings"),
            MenuItem("Web UI autostart", _onoff(s.webui_autostart),
                     status="available", icon="power"),
            MenuItem("Password protection",
                     "off · open access" if s.webui_passwordless
                     else "on · password required",
                     status="available", icon="shield"),
            MenuItem("Web UI password",
                     "not used · open" if s.webui_passwordless else
                     ("default (admin)" if not s.webui_password_hash else "set"),
                     status="available" if s.webui_password_hash else "degraded",
                     icon="shield"),
            MenuItem("Update URL", s.update_url or "not set", status="available", icon="net"),
            MenuItem("Sub-GHz pack URL",
                     s.subghz_pack_url or "default catalog",
                     status="available", icon="net"),
            MenuItem("Scope enforcement", _onoff(s.scope_enabled), status="available", icon="shield"),
            MenuItem("Scope allowlist", f"{len(s.scope_allow)} entries", status="available", icon="shield"),
            MenuItem("Payload timeout", f"{s.payload_timeout_default}s", status="available", icon="code"),
            MenuItem("Payload memory", f"{s.payload_memory_mb} MiB", status="available", icon="code"),
            MenuItem("Log retention", f"{s.log_retention_days} days", status="available", icon="logs"),
            MenuItem("Reset to defaults", "confirmed", status="available", icon="delete"),
            MenuItem("About CINDER", __version__, status="available", icon="help"),
        ]
        self.set_items(items, keep=True)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    # ------------------------------------------------------------------
    def on_activate(self, item: MenuItem) -> None:
        s = self.app.settings
        if item.label == "Workspace profile":
            from .. import profiles
            current = getattr(s, "workspace_profile", "field")
            order = list(profiles.ORDER)
            index = order.index(current) if current in order else -1
            key = order[(index + 1) % len(order)]
            profiles.apply(s, key)
            self._apply()
            self.app.toast(f"workspace: {profiles.label(key)}")
        elif item.label == "System":
            from .system_screen import SystemScreen
            self.app.push(SystemScreen(self.app))
        elif item.label == "Theme":
            self.app.push(ThemePickerScreen(self.app))
        elif item.label == "Dashboard background":
            s.home_background = not s.home_background
            self._apply()
            self.app.toast("Dashboard background " + _onoff(s.home_background))
        elif item.label == "Auto-start gpsd":
            s.wardrive_auto_gpsd = not getattr(s, "wardrive_auto_gpsd", True)
            self._apply()
            self.app.toast("Auto-start gpsd " + _onoff(s.wardrive_auto_gpsd))
        elif item.label == "Wardrive start on fix":
            s.wardrive_wait_fix = not getattr(s, "wardrive_wait_fix", True)
            self._apply()
            self.app.toast("Wait for GPS fix " + _onoff(s.wardrive_wait_fix))
        elif item.label == "Monitor-mode wardrive":
            s.wardrive_monitor = not getattr(s, "wardrive_monitor", True)
            self._apply()
            self.app.toast("Monitor wardrive " + _onoff(s.wardrive_monitor))
        elif item.label == "Auto-upload wardrives":
            s.wardrive_auto_upload = not getattr(
                s, "wardrive_auto_upload", False)
            self._apply()
            self.app.toast("Auto-upload " + _onoff(s.wardrive_auto_upload)
                           + " · Wi-Fi + charger")
        elif item.label == "Wardrive retention":
            self.app.prompt(
                "Wardrive retention",
                "Delete uploaded CSVs older than N days (0 = off, max 3650)",
                str(getattr(s, "wardrive_retention_days", 0)),
                lambda text: self._set_int(
                    text, 0, 3650, "wardrive_retention_days"), max_len=5)
        elif item.label == "Wardrive storage cap":
            self.app.prompt(
                "Wardrive storage cap",
                "Keep uploaded wardrive CSVs under N MiB (0 = off)",
                str(getattr(s, "wardrive_storage_cap_mb", 0)),
                lambda text: self._set_int(
                    text, 0, 1048576, "wardrive_storage_cap_mb"), max_len=7)
        elif item.label == "Accent colour":
            if s.theme != "cinder-default":
                self.app.toast("this theme controls its own accent")
                return
            s.accent = ACCENTS[(ACCENTS.index(s.accent) + 1) % len(ACCENTS)] \
                if s.accent in ACCENTS else ACCENTS[0]
            self._apply()
        elif item.label == "Clock in status bar":
            s.show_clock = not s.show_clock
            self._apply()
        elif item.label == "Reduced motion":
            s.reduced_motion = not s.reduced_motion
            self._apply()
        elif item.label == "Filming mode":
            s.privacy_blur = not s.privacy_blur
            if s.privacy_blur:
                s.privacy_hostnames = True
            self._apply()
            self.app.toast("filming mode " + _onoff(s.privacy_blur))
        elif item.label == "Mask hostnames":
            s.privacy_hostnames = not s.privacy_hostnames
            self._apply()
            self.app.toast("hostname masking " + _onoff(s.privacy_hostnames))
        elif item.label == "Auto-blur web UI":
            s.privacy_auto_webui = not s.privacy_auto_webui
            self._apply()
            self.app.toast("web UI auto-blur " + _onoff(s.privacy_auto_webui))
        elif item.label == "Invert display colours":
            s.display_invert = not getattr(s, "display_invert", False)
            self.app.display.invert = s.display_invert
            self._persist()
            self.app.toast("display inverted" if s.display_invert
                           else "display normal")
            self._build()
            self.app.invalidate()
        elif item.label == "Start screen":
            s.start_screen = "wifi" if s.start_screen != "wifi" else "home"
            self._apply()
        elif item.label == "Virtual web UI":
            self._toggle_webui()
        elif item.label == "Web UI address":
            self._webui_info()
        elif item.label == "Web UI port":
            self.app.prompt("Web UI port", "TCP port (1024-65535)",
                            str(s.webui_port), self._set_webui_port)
        elif item.label == "Web UI autostart":
            s.webui_autostart = not s.webui_autostart
            self._persist()
            self.app.toast("web UI autostart " + _onoff(s.webui_autostart))
        elif item.label == "Password protection":
            s.webui_passwordless = not s.webui_passwordless
            self._persist()
            if getattr(self.app, "webui", None) is not None:
                self.app.webui.clear_sessions()
            self.app.toast("open access · no password" if s.webui_passwordless
                           else "password protection on")
            self._build()
            self.app.invalidate()
        elif item.label == "Web UI password":
            self.app.prompt(
                "Web UI password",
                "New password (min 4; 'default' resets to admin)",
                "", self._set_webui_password, secret=True, max_len=64)
        elif item.label == "Update URL":
            self.app.prompt("Update URL", "HTTPS base URL of the release feed",
                            s.update_url, self._set_update_url, max_len=200)
        elif item.label == "Sub-GHz pack URL":
            self.app.prompt("Sub-GHz pack URL", "HTTPS packs.json URL",
                            s.subghz_pack_url, self._set_subghz_pack_url,
                            max_len=240)
        elif item.label == "Scope enforcement":
            s.scope_enabled = not s.scope_enabled
            self._apply()
            self.app.toast("scope ON" if s.scope_enabled else "scope OFF")
        elif item.label == "Scope allowlist":
            self.app.prompt("Scope allowlist", "Comma-separated CIDR or hosts",
                            ", ".join(s.scope_allow), self._set_allow, max_len=300)
        elif item.label == "Payload timeout":
            self.app.prompt("Payload timeout", "Seconds (5-600)",
                            str(s.payload_timeout_default), self._set_timeout)
        elif item.label == "Payload memory":
            self.app.prompt("Payload memory", "MiB (64-1024)",
                            str(s.payload_memory_mb), self._set_memory)
        elif item.label == "Log retention":
            self.app.prompt("Log retention", "Days (1-365)",
                            str(s.log_retention_days), self._set_retention)
        elif item.label == "Reset to defaults":
            self.app.confirm("Reset settings", "Restore every setting to its default?",
                             "Reset", self._reset, danger=True, confirm_key="RESET")
        elif item.label == "About CINDER":
            self._about()

    # ------------------------------------------------------------------
    def _toggle_webui(self) -> None:
        ui = getattr(self.app, "webui", None)
        if ui is not None:
            self.app.stop_webui()
            self.app.toast("virtual web UI stopped")
            self._build()
            self.app.invalidate()
            return
        self.app.settings.webui_port = max(1024, min(65535,
                                                     self.app.settings.webui_port))
        try:
            self.app.start_webui(port=self.app.settings.webui_port)
        except OSError as exc:
            self.app.toast("web UI failed: " + str(exc)[:38])
            return
        self.app.toast("web UI " + self.app.webui.primary_url[:44])
        self._build()
        self.app.invalidate()

    def _webui_info(self) -> None:
        ui = getattr(self.app, "webui", None)
        default_pw = not self.app.settings.webui_password_hash
        passwordless = bool(getattr(self.app.settings, "webui_passwordless", True))
        password_line = ("not used (open)" if passwordless else
                         "default (admin)" if default_pw else "set")
        access_line = "open (no password)" if passwordless else "password required"
        if ui is None:
            lines = [
                "# Virtual web UI",
                "status   stopped",
                f"port     {self.app.settings.webui_port}",
                f"access   {access_line}",
                f"password {password_line}",
                "",
                "Select 'Virtual Web UI' to start it.",
            ]
            if passwordless:
                lines.append("!open: anyone on the network can control it")
            elif default_pw:
                lines.append("!default password is admin; change it")
            lines += [
                "",
                "The page mirrors this screen and sends",
                "keys into this same session. It is",
                "reachable from a phone or laptop on the",
                "same network using the printed URL.",
                "",
                ("No sign-in is needed." if passwordless
                 else "Sign in with the web UI password."),
            ]
        else:
            age = ui.mirror.age()
            lines = [
                "# Virtual web UI",
                f"status   running · port {ui.port}",
                f"uptime   {int(time.monotonic() - ui.started_at)}s",
                f"frame    {ui.mirror.version} ({age:.1f}s ago)",
                f"mirror   {'attached' if ui.mirror_attached else 'NOT ATTACHED'}",
                f"keys     {ui.keys_sent} sent",
                f"access   {access_line}",
                f"password {password_line}",
            ]
            if ui.fallback_from:
                lines.append(
                    f"!port {ui.fallback_from} busy; using {ui.port}")
                if ui.fallback_from == 8080:
                    lines.append("!8080 is darkcard-web, not Cinder")
            if not ui.lan_ready:
                lines.append("!no LAN address; connect Wi-Fi first")
            if not ui.mirror_attached:
                lines.append("!mirror hook missing; restart Cinder")
            elif ui.mirror.version == 0:
                lines.append("!no frame yet; Cinder has not drawn")
            elif age > 3:
                lines.append("!frame stalled; a native app may own fb0")
            if passwordless:
                lines.append("!open: anyone on the network can control it")
            elif default_pw:
                lines.append("!default password is admin; change it")
            lines += [
                "",
                "# open this exact URL",
            ]
            lines += list(ui.urls)
            lines += [
                "",
                "The page header must say",
                "CINDER // VIRTUAL CARDPUTER.",
                "If it says DARKCARD or shows",
                "RaspyJack, you opened the old",
                "port 8080 service instead.",
                "",
                ("No password is required for the" if passwordless
                 else "The password is required for the"),
                "screen, keys and panic endpoint.",
                "Anyone with access can press keys,",
                "including confirmation dialogs.",
                ("Keep this on a trusted network." if passwordless
                 else "Keep the password private."),
                "",
                "Ctrl+Q cannot quit Cinder from the web.",
            ]
        self.app.push(TextScreen(self.app, "Web UI address", lines,
                                 "Settings / Web UI"))

    def _set_webui_password(self, text: str) -> None:
        value = text.strip()
        if not value:
            self.app.toast("password unchanged")
            return
        if value.lower() == "default":
            self.app.settings.webui_password_hash = ""
            self._persist()
            if getattr(self.app, "webui", None) is not None:
                self.app.webui.clear_sessions()
            self.app.toast("web UI password reset to admin")
            return
        if len(value) < 4:
            self.app.toast("password must be at least 4 characters")
            return
        from ..webui import hash_password

        self.app.settings.webui_password_hash = hash_password(value)
        self.app.settings.webui_passwordless = False
        self._persist()
        if getattr(self.app, "webui", None) is not None:
            self.app.webui.clear_sessions()
        self.app.toast("password set · protection on")

    def _set_webui_port(self, text: str) -> None:
        try:
            value = int(text.strip())
        except ValueError:
            self.app.toast("Enter a whole number")
            return
        if not 1024 <= value <= 65535:
            self.app.toast("Port range is 1024-65535")
            return
        was_running = getattr(self.app, "webui", None) is not None
        old_port = self.app.settings.webui_port
        if was_running:
            self.app.stop_webui()
        self.app.settings.webui_port = value
        if was_running:
            try:
                ui = self.app.start_webui(port=value)
            except Exception as exc:
                self.app.settings.webui_port = old_port
                save_settings(self.app.paths, self.app.settings)
                try:
                    self.app.start_webui(port=old_port)
                except Exception:
                    pass
                self.app.toast("web UI failed: " + str(exc)[:38])
                self._build()
                return
            self.app.toast("web UI on port " + str(ui.port))
        save_settings(self.app.paths, self.app.settings)
        self._build()

    def _persist(self) -> None:
        save_settings(self.app.paths, self.app.settings)
        self._build()
        self.app.invalidate()

    def _set_allow(self, text: str) -> None:
        entries = [part.strip() for part in text.split(",") if part.strip()]
        if not entries:
            self.app.toast("Allowlist cannot be empty")
            return
        self.app.settings.scope_allow = entries
        self._apply()

    def _set_subghz_pack_url(self, text: str) -> None:
        value = text.strip()
        if value.lower() in ("default", ""):
            value = ""
            message = "using default pack catalog"
        else:
            message = "sub-GHz pack URL saved"
        self.app.settings.subghz_pack_url = value
        self._persist()
        self.app.toast(message)
        self.refresh()

    def _set_update_url(self, text: str) -> None:
        value = text.strip().rstrip("/")
        if value and not value.startswith(("https://", "http://")):
            self.app.toast("Use an http(s) URL")
            return
        self.app.settings.update_url = value
        self._apply()

    def _set_timeout(self, text: str) -> None:
        self._set_int(text, 5, 600, "payload_timeout_default")

    def _set_memory(self, text: str) -> None:
        self._set_int(text, 64, 1024, "payload_memory_mb")

    def _set_retention(self, text: str) -> None:
        self._set_int(text, 1, 365, "log_retention_days")

    def _set_int(self, text: str, low: int, high: int, field: str) -> None:
        try:
            value = int(text.strip())
        except ValueError:
            self.app.toast("Enter a whole number")
            return
        if not low <= value <= high:
            self.app.toast(f"Range is {low}-{high}")
            return
        setattr(self.app.settings, field, value)
        self._apply()

    def _reset(self) -> None:
        defaults = Settings()
        for key, value in asdict(defaults).items():
            setattr(self.app.settings, key, value)
        self._apply()
        self.app.toast("settings reset")

    def _apply(self) -> None:
        save_settings(self.app.paths, self.app.settings)
        self.app.scope = ScopeGuard(self.app.settings.scope_enabled,
                                    self.app.settings.scope_allow)
        self.app.apply_privacy()
        self.app.display.invert = bool(getattr(
            self.app.settings, "display_invert", False))
        self.app._apply_theme()
        self.app.log.event("settings", "changed", **{
            k: getattr(self.app.settings, k)
            for k in ("theme", "accent", "show_clock", "scope_enabled",
                      "home_background", "payload_timeout_default",
                      "payload_memory_mb", "log_retention_days",
                      "privacy_blur", "privacy_hostnames",
                      "privacy_auto_webui", "workspace_profile")
        })
        self._build()
        self.app.invalidate()

    def _about(self) -> None:
        self.app.push(TextScreen(self.app, "About", [
            f"# CINDER {__version__}",
            f"codename   {CODENAME}",
            f"build      {BUILD_DATE}",
            "",
            "An independent handheld field console",
            "for the M5Stack CardputerZero.",
            "",
            "# posture",
            "Passive by default, scope-checked",
            "active probes, local logs only.",
            "",
            "# notice",
            "Core paths were tested on physical",
            "CardputerZero hardware; newer modules",
            "remain host-tested until verified.",
            "See docs/compatibility.md for the exact",
            "status of every module.",
        ], "Settings / About"))


class ThemePickerScreen(ListScreen):
    title = "Themes"
    breadcrumb = "Settings / Themes"
    subtitle = "Pager-style theme folders from the device or the built-in pack."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        from ..theming import discover_themes
        themes = discover_themes(self.app.paths)
        items = []
        for info in themes:
            current = info.name == self.app.settings.theme
            status = "current" if current else ("built-in" if info.builtin else "user")
            detail = "current" if current else info.detail
            items.append(MenuItem(info.display_name, detail, status=status,
                                  icon="settings", data=info))
        if not items:
            items.append(MenuItem("No themes", "add one under /var/lib/cinder/themes",
                                  status="unavailable", icon="settings"))
        self.set_items(items, keep=False)
        for index, item in enumerate(items):
            if item.data is not None and item.data.name == self.app.settings.theme:
                self.menu.index = index
                break
        self.app.invalidate()

    def hints(self):
        return [("up/down", "Move"), ("enter", "Apply"), ("r", "Rescan"), ("esc", "Back")]

    def on_key(self, event) -> bool:
        if event.key == "r":
            self.refresh()
            return True
        return super().on_key(event)

    def on_activate(self, item: MenuItem) -> None:
        if item.data is None:
            return
        self.app.settings.theme = item.data.name
        save_settings(self.app.paths, self.app.settings)
        self.app.reload_theme()
        applied = getattr(getattr(self.app, "theme", None), "info", None)
        if applied is not None and applied.name == item.data.name:
            self.app.toast(f"theme: {applied.display_name}")
        else:
            self.app.toast("theme failed to load; using fallback")
        self.refresh()
        self.app.invalidate()


def _onoff(value: bool) -> str:
    return "on" if value else "off"
