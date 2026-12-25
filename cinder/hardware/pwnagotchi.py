"""Run and control the real maintained Pwnagotchi runtime.

The upstream **jayofelony/pwnagotchi** project is vendored under
``vendor/pwnagotchi-src`` and runs as its own GPLv3 process.  CINDER does not
re-implement Pwnagotchi's Wi-Fi logic: bettercap performs the Wi-Fi work and
Pwnagotchi drives betterncap's API, mood/epoch engine, plugins and web UI.

CINDER only:

* prepares a monitor-capable adapter,
* starts bettercap on a private API port,
* starts the upstream ``pwnagotchi`` process with a generated config, and
* mirrors Pwnagotchi's own rendered ``/ui`` PNG while it runs.

The full Pwnagotchi web UI is available on port 8080 while armed.
"""

from __future__ import annotations

import base64
import gzip
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # Python 3.9/3.10 fallback
    try:
        import tomli as tomllib  # type: ignore[no-redef]
    except ModuleNotFoundError:  # pragma: no cover - minimal hosts
        tomllib = None  # type: ignore[assignment]
from pathlib import Path

from PIL import Image, ImageOps

from . import radio, recon
from .capability import run, tool

BETTERCAP_PORT = 8082
PWN_WEB_PORT = 8080
SCREEN_W = 320
SCREEN_H = 145
DEFAULT_CHANNELS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13,
                    36, 40, 44, 48, 149, 153, 157, 161, 165]
SCREEN_THEMES = {
    "green": (176, 226, 92),
    "amber": (232, 178, 84),
    "cyan": (62, 224, 194),
    "white": (238, 242, 238),
    "red": (232, 100, 90),
}
UPSTREAM_NAME = "pwnagotchi-src"
HANDSHAKE_KINDS = (".pcapng", ".pcap", ".cap", ".22000", ".hccapx", ".john")


def _toml_string(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def _toml_array(values) -> str:
    return "[" + ", ".join(
        _toml_string(value) if isinstance(value, str) else str(value)
        for value in values) + "]"


def _alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _read_pid(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _tail(path: Path, lines: int = 8) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return text.splitlines()[-lines:]


class PwnagotchiService:
    """Thin controller around the upstream Pwnagotchi + bettercap processes."""

    def __init__(self, paths, settings=None, sim: bool = False) -> None:
        self.paths = paths
        self.settings = settings
        self.sim = bool(sim)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        self._pwn_proc: subprocess.Popen | None = None
        self._bc_proc: subprocess.Popen | None = None
        self._pwn_log = None
        self._bc_log = None
        self._lease = False
        self._desktop_active = False
        self._zerodesk_active = False
        self._watchdog: threading.Thread | None = None
        self._cleanup_lock = threading.Lock()
        self._iface = ""
        self._created = ""
        self._state = "idle"
        self._error = ""
        self._started = 0.0
        self._radio_cache = (0.0, False, "probing radio")
        self._notes: list[str] = []
        self._shot_cache = (0.0, "", None)
        self._sim_shot = 0.0
        self.revision = 0
        self.user = self._load_user()
        if self.running:
            self._state = "running"
            self._started = time.time()

    # -- paths -----------------------------------------------------------
    @property
    def upstream_root(self) -> Path:
        return Path(self.paths.app) / "vendor" / UPSTREAM_NAME

    @property
    def package_root(self) -> Path:
        return self.upstream_root / "pwnagotchi"

    @property
    def data_root(self) -> Path:
        return Path(self.paths.data) / "pwnagotchi"

    @property
    def config_path(self) -> Path:
        return self.data_root / "config.toml"

    @property
    def defaults_path(self) -> Path:
        return self.package_root / "defaults.toml"

    @property
    def user_path(self) -> Path:
        return self.data_root / "ui-settings.json"

    @property
    def runtime_root(self) -> Path:
        return Path(self.paths.data) / "pwnagotchi-runtime"

    @property
    def packaged_runtime(self) -> Path:
        return Path(self.paths.app) / "vendor" / "pwnagotchi-runtime"

    @property
    def runtime_python(self) -> Path:
        return self.runtime_root / "usr" / "lib" / "python3" / "dist-packages"

    @property
    def runtime_pyshim(self) -> Path:
        return self.runtime_root / "pyshim"

    @property
    def bettercap_binary(self) -> str:
        staged = self.runtime_root / "usr" / "bin" / "bettercap"
        if staged.is_file():
            return str(staged)
        return tool("bettercap") or ""

    @property
    def bettercap_packaged(self) -> bool:
        return (self.packaged_runtime / "usr" / "bin" /
                "bettercap-arm64.gz").is_file()

    @property
    def handshake_dir(self) -> Path:
        return Path(self.paths.data) / "loot" / "handshakes" / "pwnagotchi"

    @property
    def loot_root(self) -> Path:
        return Path(self.paths.data) / "loot" / "pwnagotchi"

    @property
    def log_path(self) -> Path:
        return self.data_root / "log" / "pwnagotchi.log"

    @property
    def bettercap_log_path(self) -> Path:
        return self.data_root / "log" / "bettercap.log"

    @property
    def screenshot_path(self) -> Path:
        return Path("/var/tmp/pwnagotchi/pwnagotchi.png")

    @property
    def pwn_pid_path(self) -> Path:
        return self.data_root / "pwnagotchi.pid"

    @property
    def bc_pid_path(self) -> Path:
        return self.data_root / "bettercap.pid"

    @property
    def running(self) -> bool:
        proc = self._pwn_proc
        if proc is not None:
            return proc.poll() is None
        return _alive(_read_pid(self.pwn_pid_path))

    # -- user settings ---------------------------------------------------
    def _load_user(self) -> dict:
        defaults = {
            "name": "Cinder",
            "theme": "green",
            "whitelist": [],
            "deauth": True,
            "associate": True,
            "channels": [],
        }
        try:
            raw = json.loads(self.user_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return defaults
        if not isinstance(raw, dict):
            return defaults
        values = dict(defaults)
        values["name"] = str(raw.get("name") or defaults["name"])[:32]
        theme = str(raw.get("theme") or defaults["theme"]).lower()
        values["theme"] = theme if theme in SCREEN_THEMES else defaults["theme"]
        raw_whitelist = raw.get("whitelist", [])
        values["whitelist"] = ([str(v).strip() for v in raw_whitelist
                                if str(v).strip()]
                               if isinstance(raw_whitelist, list) else [])
        values["deauth"] = bool(raw.get("deauth", True))
        values["associate"] = bool(raw.get("associate", True))
        channels = raw.get("channels", [])
        values["channels"] = ([int(v) for v in channels
                               if str(v).isdigit() and 1 <= int(v) <= 196]
                              if isinstance(channels, list) else [])
        return values

    def save_user(self, **changes) -> None:
        with self._lock:
            self.user.update({key: value for key, value in changes.items()
                              if key in self.user})
            data = dict(self.user)
        self.data_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.user_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(self.user_path)

    def reload_settings(self, settings=None) -> None:
        if settings is not None:
            self.settings = settings
        self.user = self._load_user()
        with self._lock:
            self.revision += 1

    # -- environment -----------------------------------------------------
    def radio_status(self, refresh: bool = False) -> tuple[bool, str]:
        if self.sim:
            return True, "simulator (no radio)"
        now = time.monotonic()
        with self._lock:
            stamp, ok, detail = self._radio_cache
        if not refresh and now - stamp < 3.0:
            return ok, detail
        ok = False
        detail = "attach the ALFA AWUS036ACS (monitor + injection)"
        try:
            rows = radio.interface_rows()
        except Exception as exc:  # noqa: BLE001 - UI must stay alive
            rows = []
            detail = f"radio probe failed: {exc}"
        else:
            monitor = [row for row in rows
                       if row.get("monitor") and not row.get("default")]
            usb = [row for row in rows if row.get("usb") and not row.get("default")]
            if monitor:
                row = monitor[0]
                ok = True
                detail = f"{row.get('name')} · {row.get('driver') or 'monitor'}"
            elif usb:
                row = usb[0]
                detail = (f"{row.get('name')} present but monitor mode is "
                          "not available")
        with self._lock:
            self._radio_cache = (now, ok, detail)
        return ok, detail

    def upstream_version(self) -> str:
        try:
            text = (self.package_root / "_version.py").read_text(encoding="utf-8")
        except OSError:
            return ""
        match = re.search(r"__version__\s*=\s*['\"]([^'\"]+)", text)
        return match.group(1) if match else ""

    def upstream_commit(self) -> str:
        try:
            for line in (self.upstream_root / "UPSTREAM-COMMIT").read_text(
                    encoding="utf-8").splitlines():
                if line.startswith("commit:"):
                    return line.split(":", 1)[1].strip()
        except OSError:
            pass
        return ""

    def _module_available(self, module: str) -> bool:
        if importlib.util.find_spec(module) is not None:
            return True
        relative = module.replace(".", "/")
        bases = (
            self.runtime_pyshim, self.runtime_python,
            self.packaged_runtime / "pyshim",
            self.packaged_runtime / "usr" / "lib" / "python3" / "dist-packages",
        )
        for base in bases:
            if (base / relative).is_dir() or (base / (relative + ".py")).is_file():
                return True
        return False

    def deps_missing(self) -> list[str]:
        missing: list[str] = []
        if not self.bettercap_binary and not self.bettercap_packaged:
            missing.append("bettercap")
        for module in ("toml", "prctl", "Crypto", "file_read_backwards",
                       "flask", "flask_wtf", "flask_cors", "tomlkit",
                       "websockets", "yaml", "scapy", "PIL"):
            if not self._module_available(module):
                missing.append("python3-" + module.lower())
        if not self.defaults_path.is_file():
            missing.append("pwnagotchi source")
        return missing

    def install_hint(self) -> str:
        return ("Cinder stages the patched bettercap from "
                "vendor/pwnagotchi-runtime; if Python modules are missing: "
                "apt-get install -y python3-toml python3-prctl "
                "python3-pycryptodome python3-file-read-backwards")

    # -- status ----------------------------------------------------------
    def status(self) -> dict:
        ok, detail = self.radio_status()
        with self._lock:
            state = self._state
            error = self._error
            iface = self._iface
            started = self._started
            pwn_pid = self._pwn_proc.pid if self._pwn_proc is not None else _read_pid(self.pwn_pid_path)
            bc_pid = self._bc_proc.pid if self._bc_proc is not None else _read_pid(self.bc_pid_path)
            running = self.running
        return {
            "running": running,
            "state": state,
            "error": error,
            "iface": iface,
            "radio": ok,
            "radio_detail": detail,
            "bettercap": _alive(bc_pid),
            "pwnagotchi": _alive(pwn_pid),
            "pwn_pid": pwn_pid or 0,
            "bc_pid": bc_pid or 0,
            "uptime": int(max(0.0, time.time() - started)) if started else 0,
            "screenshot": self.screenshot_path.exists(),
            "web_url": f"http://<cinder-ip>:{PWN_WEB_PORT}/",
            "web_port": PWN_WEB_PORT,
            "bettercap_port": BETTERCAP_PORT,
            "bettercap_bin": self.bettercap_binary or "missing",
            "runtime": str(self.runtime_root) if self.runtime_root.exists() else "",
            "packaged_runtime": self.packaged_runtime.is_dir(),
            "version": self.upstream_version(),
            "commit": self.upstream_commit()[:12],
            "missing": self.deps_missing(),
            "install_hint": self.install_hint(),
            "handshakes": len(self.handshake_files()),
            "log": _tail(self.log_path, 6),
            "notes": list(self._notes[-6:]),
            "name": self.user.get("name", "Cinder"),
            "theme": self.user.get("theme", "green"),
            "deauth": bool(self.user.get("deauth", True)),
            "associate": bool(self.user.get("associate", True)),
            "channels": list(self.user.get("channels", [])),
            "whitelist": list(self.user.get("whitelist", [])),
            "revision": self.revision,
        }

    def screenshot(self):
        """Return Pwnagotchi's own rendered display, or ``None``."""
        if self.sim:
            return self._sim_screenshot()
        path = self.screenshot_path
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return None
        theme = self.user.get("theme", "green")
        theme_colour = SCREEN_THEMES.get(theme, SCREEN_THEMES["green"])
        with self._lock:
            cached_mtime, cached_theme, cached = self._shot_cache
            if (cached is not None and cached_mtime == mtime
                    and cached_theme == theme):
                return cached
        try:
            image = Image.open(path)
            image.load()
            image = image.convert("L")
            if image.size != (SCREEN_W, SCREEN_H):
                image = ImageOps.fit(image, (SCREEN_W, SCREEN_H),
                                     method=Image.Resampling.LANCZOS)
            image = ImageOps.colorize(image, black=(0, 0, 0),
                                      white=theme_colour).convert("RGB")
        except (OSError, ValueError):
            return None
        with self._lock:
            self._shot_cache = (mtime, theme, image)
        return image

    def _sim_screenshot(self):
        # The simulator has no upstream process.  Keep the screen useful without
        # pretending it is a real capture.
        return None

    def handshake_files(self) -> list[Path]:
        try:
            rows = [path for path in self.handshake_dir.rglob("*")
                    if path.is_file() and path.suffix.lower() in HANDSHAKE_KINDS]
        except OSError:
            return []
        rows.sort(key=lambda path: path.stat().st_mtime, reverse=True)
        return rows

    def loot_lines(self) -> list[str]:
        status = self.status()
        lines = [
            "# Pwnagotchi loot",
            f"state       {status['state']}",
            f"handshakes  {status['handshakes']}",
            f"version     {status['version'] or '?'} ({status['commit'] or '?'})",
            f"folder      {self.handshake_dir}",
            f"web UI      http://<cinder-ip>:{PWN_WEB_PORT}/",
            "",
            "# captured files",
        ]
        files = self.handshake_files()
        if not files:
            lines.append("(none yet)")
        for path in files[:24]:
            try:
                size = path.stat().st_size
                label = (f"{size / 1024:.0f}K" if size < 1024 * 1024
                         else f"{size / (1024 * 1024):.1f}M")
            except OSError:
                label = "?"
            lines.append(f"{label:>7}  {path.name}")
        lines += ["", "Clear from Setup → Clear Pwnagotchi loot."]
        return lines

    def clear_loot(self) -> tuple[bool, str]:
        """Delete Pwnagotchi handshakes and session loot. Never touches config."""
        if self.running:
            return False, "DISARM Pwnagotchi before clearing loot"
        removed = 0
        errors: list[str] = []
        for base in (self.handshake_dir, self.loot_root):
            if not base.exists() or base.is_symlink() or not base.is_dir():
                continue
            try:
                children = list(base.iterdir())
            except OSError as exc:
                errors.append(str(exc))
                continue
            for child in children:
                try:
                    if child.is_symlink() or not child.is_dir():
                        child.unlink()
                    else:
                        shutil.rmtree(child)
                    removed += 1
                except OSError as exc:
                    errors.append(f"{child.name}: {exc}")
        self._shot_cache = (0.0, "", None)
        if errors:
            return False, (f"cleared {removed} Pwnagotchi entries; "
                           + "; ".join(errors[:3]))
        return True, f"cleared {removed} Pwnagotchi loot entries"

    # -- lifecycle -------------------------------------------------------
    def start(self) -> tuple[bool, str]:
        with self._lock:
            if self.running or (self._worker is not None and self._worker.is_alive()):
                return False, "Pwnagotchi is already running"
            missing = self.deps_missing()
            if missing:
                self._error = "missing: " + ", ".join(missing)
                return False, self._error
            ok, detail = self.radio_status(refresh=True)
            if not ok:
                self._error = detail
                return False, detail
            self._stop_stale()
            self._stop.clear()
            self._error = ""
            self._state = "starting"
            self._started = time.time()
            self.revision += 1
            self._worker = threading.Thread(
                target=self._start_worker, name="pwnagotchi-start", daemon=True)
            self._worker.start()
            return True, "starting Pwnagotchi"

    def stop(self, wait: float = 4.0) -> None:
        self._stop.set()
        with self._lock:
            if self.running or self._worker is not None:
                self._state = "stopping"
            self.revision += 1
        worker = self._worker
        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=wait)
            if worker.is_alive():
                return
        self._stop_worker(wait=wait)

    def _start_worker(self) -> None:
        try:
            held = radio.acquire("pwnagotchi")
            if not held.ok:
                self._fail(f"radio busy with {held.holder}")
                return
            self._lease = True
            if self._stop.is_set():
                return
            self.data_root.mkdir(parents=True, exist_ok=True, mode=0o700)
            (self.data_root / "log").mkdir(parents=True, exist_ok=True)
            (self.data_root / "conf.d").mkdir(parents=True, exist_ok=True)
            (self.data_root / "custom-plugins").mkdir(parents=True, exist_ok=True)
            (self.data_root / "sessions").mkdir(parents=True, exist_ok=True)
            self.handshake_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                self.screenshot_path.unlink(missing_ok=True)
            except OSError:
                pass
            self._ensure_runtime()
            self._pause_desktop()
            # Force one clean driver warm-up per boot.  The RTL8811AU can
            # enumerate and enter monitor mode while still deaf; the reset is
            # done before monitor mode, with the desktop already paused.
            # Later ARMs in the same boot reuse the warm adapter.
            warm = Path("/run/cinder-pwnagotchi-warm")
            if not warm.exists():
                try:
                    Path("/run/cinder-wifi-driver-ready").unlink(missing_ok=True)
                except OSError:
                    pass
                recon.ensure_driver_ready()
                self._note("USB adapter warmed")
            mon, created, error = recon.ensure_monitor()
            if not mon:
                self._fail(error or "no monitor-capable Wi-Fi adapter")
                return
            self._iface = mon
            self._created = created
            run(["ip", "link", "set", mon, "up"], timeout=6)
            self._note(f"monitor {mon} ready")
            self._write_config(mon)
            if not self._start_bettercap(mon):
                return
            if self._stop.is_set():
                return
            if not self._start_pwnagotchi():
                return
            with self._lock:
                self._state = "running"
                self._error = ""
                self.revision += 1
            try:
                Path("/run/cinder-pwnagotchi-warm").write_text(
                    "ok\n", encoding="utf-8")
            except OSError:
                pass
            self._watchdog = threading.Thread(
                target=self._watchdog_loop, name="pwnagotchi-watchdog",
                daemon=True)
            self._watchdog.start()
        except Exception as exc:  # noqa: BLE001 - report to the UI
            self._fail(f"{type(exc).__name__}: {exc}")
        finally:
            if self._state != "running":
                self._cleanup_workers()

    def _note(self, message: str) -> None:
        with self._lock:
            self._notes.append(str(message))
            self._notes = self._notes[-12:]
            self.revision += 1

    def _ensure_runtime(self) -> None:
        """Stage the vendored patched bettercap and Python helpers."""
        source = self.packaged_runtime
        if not source.is_dir():
            return
        self.runtime_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        for relative in ("usr/lib/python3/dist-packages", "pyshim"):
            src_dir = source / relative
            dst_dir = self.runtime_root / relative
            if not src_dir.is_dir():
                continue
            dst_dir.mkdir(parents=True, exist_ok=True)
            for child in src_dir.iterdir():
                if child.name == "__pycache__":
                    continue
                target = dst_dir / child.name
                if target.exists():
                    continue
                try:
                    if child.is_dir():
                        shutil.copytree(child, target)
                    else:
                        shutil.copy2(child, target)
                except OSError:
                    pass
        binary = self.runtime_root / "usr" / "bin" / "bettercap"
        archive = source / "usr" / "bin" / "bettercap-arm64.gz"
        if not binary.is_file() and archive.is_file():
            binary.parent.mkdir(parents=True, exist_ok=True)
            tmp = binary.with_suffix(".tmp")
            with gzip.open(archive, "rb") as inp, open(tmp, "wb") as out:
                shutil.copyfileobj(inp, out)
            tmp.chmod(0o755)
            tmp.replace(binary)

    def _fail(self, message: str) -> None:
        self._note(message)
        with self._lock:
            self._error = message
            self._state = "error"
            self.revision += 1
        self._stop.set()

    def _write_config(self, iface: str) -> None:
        whitelist = list(self.user.get("whitelist", []))
        for value in self._home_identity():
            if value and value not in whitelist:
                whitelist.append(value)
        channels = [int(value) for value in self.user.get("channels", [])
                    if str(value).isdigit() and 1 <= int(value) <= 196] \
            or list(DEFAULT_CHANNELS)
        theme = SCREEN_THEMES.get(self.user.get("theme", "green"),
                                  SCREEN_THEMES["green"])
        accent_r, accent_g, accent_b = theme
        text = f'''# Generated by CINDER for the vendored maintained Pwnagotchi.
[main]
name = {_toml_string(self.user.get("name", "Cinder"))}
iface = {_toml_string(iface)}
mon_start_cmd = ""
mon_stop_cmd = ""
no_restart = false
mon_max_blind_epochs = 1000000
restrict_channels = {_toml_array(channels)}
extra_channels = 8
confd = {_toml_string(str(self.data_root / "conf.d"))}
custom_plugins = {_toml_string(str(self.data_root / "custom-plugins"))}
custom_plugin_repos = []
whitelist = {_toml_array(whitelist)}

[main.log]
path = {_toml_string(str(self.log_path))}
path-debug = {_toml_string(str(self.data_root / "log" / "pwnagotchi-debug.log"))}

[main.log.rotation]
enabled = true
size = "10M"

[main.plugins.auto_backup]
enabled = false
[main.plugins.auto-update]
enabled = false
install = false
[main.plugins.fix_services]
enabled = false
[main.plugins.grid]
enabled = false
report = false
[main.plugins.webcfg]
enabled = false
[main.plugins.session-stats]
enabled = true
save_directory = {_toml_string(str(self.data_root / "sessions"))}

[bettercap]
scheme = "http"
hostname = "127.0.0.1"
port = {BETTERCAP_PORT}
username = "pwnagotchi"
password = "pwnagotchi"
handshakes = {_toml_string(str(self.handshake_dir))}

[ui]
fps = 1.0

[ui.display]
enabled = false
type = "dummydisplay"
width = {SCREEN_W}
height = {SCREEN_H}
rotation = 0

[ui.faces]
position_x = 0
position_y = 54
# Block-element glyphs render as solid rectangles in DejaVuSansMono.
intense = ["(°_°)"]
cool = ["(⌐_⌐)"]
smart = ["(*_*)"]
motivated = ["(☼_☼)"]

[ui.web]
enabled = true
address = "0.0.0.0"
port = {PWN_WEB_PORT}
auth = false
username = "changeme"
password = "changeme"
origin = ""

[ui.web.theme]
accent_r = {accent_r}
accent_g = {accent_g}
accent_b = {accent_b}

[fs.memory]
enabled = false
[fs.memory.mounts.log]
enabled = false
[fs.memory.mounts.data]
enabled = false

[personality]
deauth = {str(bool(self.user.get("deauth", True))).lower()}
associate = {str(bool(self.user.get("associate", True))).lower()}
channels = {_toml_array(channels)}
advertise = false
min_rssi = -200
'''
        tmp = self.config_path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        # Fail early on a malformed generated config instead of starting a
        # Pwnagotchi process that exits silently.
        if tomllib is not None:
            tomllib.loads(text)
        tmp.replace(self.config_path)

    def _start_bettercap(self, iface: str) -> bool:
        binary = self.bettercap_binary
        if not binary or not Path(binary).exists():
            self._fail("bettercap is not installed")
            return False
        caplet = self.data_root / "pwnagotchi.cap"
        caplet.write_text(f'''set api.rest.address 127.0.0.1
set api.rest.port {BETTERCAP_PORT}
set api.rest.username pwnagotchi
set api.rest.password pwnagotchi
set api.rest.websocket true
set events.stream.output {self.bettercap_log_path}
api.rest on
''', encoding="utf-8")
        argv = [binary, "-no-colors", "-iface", iface, "-caplet", str(caplet)]
        try:
            self._bc_log = self.bettercap_log_path.open("ab")
            env = os.environ.copy()
            env.setdefault("GOMEMLIMIT", "64MiB")
            env.setdefault("GOGC", "20")
            self._bc_proc = subprocess.Popen(
                argv, stdout=self._bc_log, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, start_new_session=True, env=env)
            self.bc_pid_path.write_text(str(self._bc_proc.pid), encoding="utf-8")
        except OSError as exc:
            self._fail(f"bettercap: {exc}")
            return False
        if not self._wait_bettercap(30):
            self._fail("bettercap API did not become ready; see " +
                       str(self.bettercap_log_path))
            return False
        return True

    def _wait_bettercap(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        auth = base64.b64encode(b"pwnagotchi:pwnagotchi").decode("ascii")
        while time.monotonic() < deadline and not self._stop.is_set():
            if self._bc_proc is not None and self._bc_proc.poll() is not None:
                return False
            try:
                request = urllib.request.Request(
                    f"http://127.0.0.1:{BETTERCAP_PORT}/api/session",
                    headers={"Authorization": "Basic " + auth})
                with urllib.request.urlopen(request, timeout=2) as response:
                    if response.status == 200:
                        return True
            except OSError:
                pass
            self._stop.wait(0.5)
        return False

    def _start_pwnagotchi(self) -> bool:
        env = os.environ.copy()
        python_paths = [str(self.runtime_pyshim), str(self.runtime_python),
                        str(self.upstream_root)]
        existing = env.get("PYTHONPATH", "")
        if existing:
            python_paths.append(existing)
        env["PYTHONPATH"] = os.pathsep.join(python_paths)
        env["PYTHONUNBUFFERED"] = "1"
        env["CINDER_PWNAGOTCHI_NO_HOSTNAME"] = "1"
        env["MALLOC_ARENA_MAX"] = "2"
        env["HOME"] = str(self.data_root)
        argv = [
            sys.executable, "-u", "-m", "pwnagotchi.cli",
            "-C", str(self.defaults_path),
            "-U", str(self.config_path),
        ]
        try:
            self._pwn_log = self.log_path.open("ab")
            self._pwn_proc = subprocess.Popen(
                argv, cwd=str(self.data_root), env=env,
                stdout=self._pwn_log, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, start_new_session=True)
            self.pwn_pid_path.write_text(str(self._pwn_proc.pid), encoding="utf-8")
        except OSError as exc:
            self._fail(f"pwnagotchi: {exc}")
            return False
        if not self._wait_pwnagotchi(75):
            self._fail("Pwnagotchi did not start; see " + str(self.log_path))
            return False
        return True

    def _wait_pwnagotchi(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self._stop.is_set():
            if self._pwn_proc is not None and self._pwn_proc.poll() is not None:
                return False
            try:
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{PWN_WEB_PORT}/", timeout=2) as response:
                    if response.status == 200:
                        return True
            except OSError:
                pass
            self._stop.wait(0.75)
        return False

    def _cleanup_workers(self) -> None:
        with self._cleanup_lock:
            self._cleanup_workers_locked()

    def _cleanup_workers_locked(self) -> None:
        self._stop_process(self._pwn_proc)
        self._stop_process(self._bc_proc)
        stopped = self._stop_pid(self.pwn_pid_path)
        stopped = self._stop_pid(self.bc_pid_path) or stopped
        self._pwn_proc = None
        self._bc_proc = None
        for path in (self.pwn_pid_path, self.bc_pid_path):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        for handle in (self._pwn_log, self._bc_log):
            try:
                if handle is not None:
                    handle.close()
            except OSError:
                pass
        self._pwn_log = self._bc_log = None
        if not self.sim and self._iface:
            self._restore_monitor()
        elif stopped and not self.sim:
            try:
                recon.restore_monitor_to_managed()
            except Exception:  # noqa: BLE001 - best effort
                pass
        if self._lease:
            radio.release("pwnagotchi")
            self._lease = False
        resume = (self._zerodesk_active, self._desktop_active)
        self._desktop_active = False
        self._zerodesk_active = False
        if any(resume):
            threading.Thread(target=self._resume_desktop, args=resume,
                             name="pwnagotchi-resume-desktop",
                             daemon=True).start()
        self._watchdog: threading.Thread | None = None
        self._iface = ""
        self._created = ""
        with self._lock:
            if self._state != "error":
                self._state = "idle"
            self.revision += 1

    def _stop_worker(self, wait: float = 4.0) -> None:
        self._cleanup_workers()

    def _watchdog_loop(self) -> None:
        while not self._stop.wait(3.0):
            pwn, bc = self._pwn_proc, self._bc_proc
            if ((pwn is not None and pwn.poll() is not None)
                    or (bc is not None and bc.poll() is not None)):
                self._note("Pwnagotchi or bettercap exited; stopping the runtime")
                with self._lock:
                    self._error = "Pwnagotchi or bettercap exited"
                    self._state = "error"
                    self.revision += 1
                self._stop.set()
                self._cleanup_workers()
                return

    @staticmethod
    def _unit_active(unit: str) -> bool:
        rc, out, _ = run(["systemctl", "is-active", unit], timeout=5)
        return rc == 0 and out.strip() == "active"

    def _pause_desktop(self) -> None:
        """Free the XFCE/ZeroDesk memory before Pwnagotchi needs it."""
        self._desktop_active = self._unit_active("kali-desktop.service")
        self._zerodesk_active = self._unit_active("zerodesk-cp0.service")
        for unit in ("cinder-kali-desktop-setup.service",
                     "zerodesk-cp0.service", "zerodesk-cp0.path",
                     "kali-desktop.service"):
            run(["systemctl", "stop", unit], timeout=20)
        if self._desktop_active or self._zerodesk_active:
            self._note("paused Kali desktop to free memory")

    def _resume_desktop(self, zerodesk_active: bool | None = None,
                        desktop_active: bool | None = None) -> None:
        zerodesk = (self._zerodesk_active if zerodesk_active is None
                    else bool(zerodesk_active))
        desktop = (self._desktop_active if desktop_active is None
                   else bool(desktop_active))
        if zerodesk:
            run(["systemctl", "start", "zerodesk-cp0.service"], timeout=30)
        if desktop:
            run(["systemctl", "start", "kali-desktop.service"], timeout=30)
        if zerodesk_active is None and desktop_active is None:
            self._desktop_active = self._zerodesk_active = False

    def _stop_stale(self) -> None:
        """Clean up a runtime left by a previous Cinder process."""
        stopped = False
        for path in (self.pwn_pid_path, self.bc_pid_path):
            pid = _read_pid(path)
            if _alive(pid):
                self._stop_pid(path)
                stopped = True
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        if stopped:
            try:
                recon.restore_monitor_to_managed()
            except Exception:  # noqa: BLE001 - best effort
                pass

    @staticmethod
    def _stop_pid(path: Path) -> bool:
        pid = _read_pid(path)
        if not _alive(pid):
            return False
        try:
            os.kill(int(pid), 15)
        except OSError:
            return False
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            if not _alive(pid):
                return True
            time.sleep(0.1)
        try:
            os.kill(int(pid), 9)
        except OSError:
            pass
        return True

    @staticmethod
    def _stop_process(proc: subprocess.Popen | None) -> None:
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass

    # -- config helpers --------------------------------------------------
    def _home_identity(self) -> list[str]:
        iface = radio.default_iface()
        if not iface:
            return []
        rc, out, _err = run(["iw", "dev", iface, "link"], timeout=4)
        if rc != 0:
            return []
        values = []
        match = re.search(r"SSID:\s*(.+)", out)
        if match:
            values.append(match.group(1).strip())
        match = re.search(r"Connected to\s+([0-9a-fA-F:]{17})", out)
        if match:
            values.append(match.group(1).lower())
        return values

    def _restore_monitor(self) -> None:
        try:
            if self._created:
                run(["airmon-ng", "stop", self._iface], timeout=25)
                if self._iface == self._created:
                    run(["ip", "link", "set", self._iface, "down"], timeout=5)
                    run(["iw", "dev", self._iface, "set", "type", "managed"],
                        timeout=8)
                elif Path(f"/sys/class/net/{self._iface}").exists():
                    run(["iw", "dev", self._iface, "del"], timeout=8)
                run(["ip", "link", "set", self._created, "up"], timeout=8)
                run(["nmcli", "dev", "set", self._created, "managed", "yes"],
                    timeout=8)
            else:
                recon.restore_monitor_to_managed()
        except Exception:  # noqa: BLE001 - best effort
            pass
