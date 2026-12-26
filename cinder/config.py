"""Runtime paths, settings and scope policy."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field, asdict
from pathlib import Path

APP_ID = "cinder"


def _env_path(name: str, fallback: Path) -> Path:
    value = os.environ.get(name)
    return Path(value).expanduser() if value else fallback


def _repo_root() -> Path | None:
    here = Path(__file__).resolve()
    candidate = here.parent.parent
    if (candidate / "payloads").is_dir() and (candidate / "pyproject.toml").is_file():
        return candidate
    return None


@dataclass
class Paths:
    app: Path
    payloads_builtin: Path
    data: Path
    payloads_user: Path
    logs: Path
    cache: Path
    settings: Path
    scope: Path

    @classmethod
    def resolve(cls) -> "Paths":
        repo = _repo_root()
        if repo is not None and os.environ.get("CINDER_INSTALLED") != "1":
            app = repo
            data = _env_path("CINDER_DATA", Path(tempfile.gettempdir()) / "cinder-data")
            logs = _env_path("CINDER_LOGS", data / "logs")
            return cls(
                app=app,
                payloads_builtin=app / "payloads",
                data=data,
                payloads_user=data / "payloads",
                logs=logs,
                cache=data / "cache",
                settings=data / "settings.json",
                scope=data / "scope.json",
            )
        app = Path(os.environ.get("CINDER_HOME", "/opt/cinder"))
        data = _env_path("CINDER_DATA", Path("/var/lib/cinder"))
        logs = _env_path("CINDER_LOGS", Path("/var/log/cinder"))
        return cls(
            app=app,
            payloads_builtin=app / "payloads",
            data=data,
            payloads_user=data / "payloads",
            logs=logs,
            cache=data / "cache",
            settings=data / "settings.json",
            scope=data / "scope.json",
        )

    def ensure(self) -> None:
        loot = self.data / "loot" / "handshakes"
        ducky = self.data / "loot" / "ducky"
        scripts = self.data / "badusb" / "scripts"
        portals = self.data / "portals"
        portal_templates = self.data / "loot" / "evilportal" / "templates"
        themes = self.data / "themes"
        wordlists = self.data / "wordlists"
        pineap = self.data / "pineap"
        for path in (self.data, self.payloads_user, self.logs, self.cache, loot, ducky,
                     scripts, portals, portal_templates, themes, wordlists, pineap):
            path.mkdir(parents=True, exist_ok=True)
        for path in (self.data, self.payloads_user, self.logs, loot, loot.parent,
                     ducky, scripts, portals, portal_templates, wordlists, pineap):
            try:
                os.chmod(path, 0o700)
            except OSError:
                pass


@dataclass
class Settings:
    accent: str = "teal"
    theme: str = "cinder-default"
    # Workspace preset (field, lab, passive, travel) applied from Settings.
    workspace_profile: str = "field"
    reduced_motion: bool = False
    # One cached 320x170 dashboard image instead of an animated field.
    home_background: bool = True
    # Wi-Fi Radar Geiger clicks; speeds up as the tracked signal strengthens.
    geiger_sound: bool = True
    # Keep the selected SSID/BSSID off the radar screens for filming.
    radar_hide_target: bool = True
    show_clock: bool = True
    # Software colour inversion fallback for a panel stuck in INVON.
    display_invert: bool = False
    # Mask IPv4/IPv6, MAC/BSSID, hostnames and known SSIDs for filming.
    privacy_blur: bool = False
    privacy_hostnames: bool = True
    privacy_auto_webui: bool = True
    start_screen: str = "home"  # "home" | "wifi"
    # Nightrider / wardrive GPS preference: auto, phone, cap or dongle (gpsd).
    gps_source: str = "auto"
    # Start gpsd automatically when a USB/cap receiver appears.
    wardrive_auto_gpsd: bool = True
    # Do not create the CSV until there is a fresh GPS fix.
    wardrive_wait_fix: bool = True
    # Prefer passive monitor-mode capture when a monitor adapter is present.
    wardrive_monitor: bool = True
    # Optional: auto-queue completed recordings on stop and upload immediately
    # when on Wi-Fi and charging.
    wardrive_auto_upload: bool = False
    # Delete uploaded CSVs older than N days (0 = off).
    wardrive_retention_days: int = 0
    # Keep total wardrive CSV storage under this many MiB (0 = off).
    wardrive_storage_cap_mb: int = 0
    webui_autostart: bool = False
    webui_port: int = 8081
    # Open access is the default: no login is needed for the web UI or Store.
    # Turn protection on to require webui_password_hash (default "admin").
    webui_passwordless: bool = True
    # Empty means the default password ("admin").  A custom password is stored
    # as a PBKDF2 hash, never in plaintext.
    webui_password_hash: str = ""
    update_url: str = "https://sinXne0.github.io/cinder-field-console"  # OTA feed
    # Release channel: stable uses version.json; beta uses version-beta.json.
    ota_channel: str = "stable"
    # Explicit opt-in: apply a newer verified update automatically while charging.
    ota_apply_on_charge: bool = False
    # Signed Payload Hub catalog.  Empty falls back to the built-in GitHub URL.
    payload_hub_url: str = (
        "https://raw.githubusercontent.com/sinXne0/cinder-field-console/"
        "master/hub/catalog.json"
    )
    # Optional user-hosted Sub-GHz pack catalog.  Empty by default: Cinder
    # ships no signal packs or pack URLs.
    subghz_pack_url: str = ""
    payload_timeout_default: int = 60
    payload_memory_mb: int = 256
    scope_enabled: bool = True
    scope_allow: list[str] = field(default_factory=lambda: ["192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12"])
    log_retention_days: int = 14
    first_run: bool = True


_INT_LIMITS = {
    "webui_port": (1024, 65535),
    "payload_timeout_default": (1, 600),
    "payload_memory_mb": (32, 2048),
    "log_retention_days": (1, 365),
    "wardrive_retention_days": (0, 3650),
    "wardrive_storage_cap_mb": (0, 1048576),
}


def _coerce(value, default, key: str = ""):
    if isinstance(default, bool):
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in ("true", "1", "on", "yes"):
                return True
            if lowered in ("false", "0", "off", "no"):
                return False
        return default
    if isinstance(default, int) and not isinstance(default, bool):
        if isinstance(value, bool):
            return default
        try:
            number = int(value)
        except (TypeError, ValueError):
            return default
        limit = _INT_LIMITS.get(key)
        if limit is not None:
            return max(limit[0], min(limit[1], number))
        return number
    if isinstance(default, float):
        try:
            return float(value)
        except (TypeError, ValueError):
            return default
    if isinstance(default, str):
        return value if isinstance(value, str) else default
    if isinstance(default, list):
        if not isinstance(value, list):
            return list(default)
        return [str(item) for item in value] or list(default)
    return value


def load_settings(paths: Paths) -> Settings:
    try:
        raw = json.loads(paths.settings.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Settings()
    except (OSError, ValueError):
        # An existing but unreadable/corrupt settings file must not silently
        # fall back to open web access with the default passwordless flag.
        fallback = Settings()
        fallback.webui_passwordless = False
        fallback._corrupt = True
        return fallback
    if not isinstance(raw, dict):
        fallback = Settings()
        fallback.webui_passwordless = False
        fallback._corrupt = True
        return fallback
    defaults = Settings()
    # Migration: a provisioned/custom password must not silently become
    # open access when the new flag is absent from an older settings file.
    if raw.get("webui_password_hash") and "webui_passwordless" not in raw:
        raw["webui_passwordless"] = False
    # Keep an explicit background preference when the old animated-rain
    # setting is the only one present.
    if "home_background" not in raw and "arasa_background" in raw:
        raw["home_background"] = raw["arasa_background"]
    values = {}
    for key, default in asdict(defaults).items():
        values[key] = _coerce(raw.get(key, default), default, key)
    if values.get("start_screen") not in ("home", "wifi"):
        values["start_screen"] = "home"
    if values.get("gps_source") not in ("auto", "phone", "dongle", "cap"):
        values["gps_source"] = "auto"
    if values.get("workspace_profile") not in ("field", "lab", "passive", "travel"):
        values["workspace_profile"] = "field"
    if values.get("ota_channel") not in ("stable", "beta"):
        values["ota_channel"] = "stable"
    try:
        return Settings(**values)
    except TypeError:
        return defaults


def save_settings(paths: Paths, settings: Settings) -> None:
    paths.ensure()
    fd, name = tempfile.mkstemp(prefix=".settings-", suffix=".tmp",
                                dir=str(paths.settings.parent))
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(settings), indent=2) + "\n")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, paths.settings)
        tmp = None
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
