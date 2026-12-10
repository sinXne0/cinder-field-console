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


@dataclass
class Settings:
    accent: str = "teal"
    theme: str = "cinder-default"
    reduced_motion: bool = False
    arasa_background: bool = True
    # Dashboard rain cadence.  It drops to the idle rate after a few seconds
    # without input and freezes on low battery.
    arasa_fps: int = 5
    arasa_idle_fps: int = 2
    arasa_idle_seconds: float = 8.0
    arasa_low_battery: int = 20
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
    webui_autostart: bool = False
    webui_port: int = 8081
    # Open access is the default: no login is needed for the web UI or Store.
    # Turn protection on to require webui_password_hash (default "admin").
    webui_passwordless: bool = True
    # Empty means the default password ("admin").  A custom password is stored
    # as a PBKDF2 hash, never in plaintext.
    webui_password_hash: str = ""
    update_url: str = "https://sinXne0.github.io/cinder-field-console"  # OTA feed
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


def load_settings(paths: Paths) -> Settings:
    try:
        raw = json.loads(paths.settings.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Settings()
    defaults = Settings()
    for key in asdict(defaults):
        if key not in raw:
            raw[key] = getattr(defaults, key)
    try:
        return Settings(**{k: raw[k] for k in asdict(defaults)})
    except TypeError:
        return defaults


def save_settings(paths: Paths, settings: Settings) -> None:
    paths.ensure()
    tmp = paths.settings.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(settings), indent=2) + "\n", encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(paths.settings)
