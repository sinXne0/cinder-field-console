"""CINDER application shell: input loop, screen stack, chrome and policy."""

from __future__ import annotations

import datetime as dt
import os
import pwd
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import privacy, theme
from .activity import ActivityFeed
from .config import Paths, load_settings
from .hardware import wifi
from .hardware.capability import Capability, cap, run, tool
from .input.manager import InputManager
from .jobs import Job
from .logging import SessionLog
from .safety import ScopeGuard
from .ui.canvas import Canvas, Display
from .ui.fonts import FontBook
from .version import __version__


def _tail(path: Path, limit: int = 2400) -> str:
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - limit * 4))
            data = handle.read()
    except OSError:
        return ""
    return data.decode("utf-8", errors="replace")[-limit:]


def _launch_credentials() -> dict[str, object]:
    """Return Popen kwargs that drop a launched app to the ``kali`` user.

    Cinder runs the web UI, radio readers and job watchers in threads, so
    running Python in ``preexec_fn`` between fork and exec could deadlock on a
    lock held by another thread.  Popen applies these arguments in C instead.
    """
    if os.geteuid() != 0:
        return {}
    try:
        user = pwd.getpwnam("kali")
    except KeyError:
        return {}
    try:
        groups = os.getgrouplist(user.pw_name, user.pw_gid)
    except OSError:
        groups = [user.pw_gid]
    return {
        "user": user.pw_uid,
        "group": user.pw_gid,
        "extra_groups": groups,
    }


class App:
    def __init__(self, sim: bool = False, stdin: bool = False, snapshot: Path | None = None,
                 data_dir: Path | None = None, host_radio: bool = False):
        self.sim = sim
        self.host_radio = bool(host_radio)
        self.paths = Paths.resolve()
        if data_dir is not None:
            self.paths.data = data_dir
            self.paths.settings = data_dir / "settings.json"
            self.paths.logs = data_dir / "logs"
            self.paths.payloads_user = data_dir / "payloads"
            self.paths.cache = data_dir / "cache"
            self.paths.scope = data_dir / "scope.json"
        self.paths.ensure()
        wifi.set_cache_dir(self.paths.cache)
        self.settings = load_settings(self.paths)
        privacy.set_enabled(self.settings.privacy_blur)
        privacy.set_hostnames(self.settings.privacy_hostnames)
        self.log = SessionLog(self.paths.logs, self.settings.log_retention_days)
        self.log.purge_old()
        self.activity = ActivityFeed(self.paths)
        self.log.add_listener(self.activity.listener)
        try:
            from .crash import check_recovery
            check_recovery(self.paths, self.activity, self.log)
        except Exception:
            pass
        try:
            free = shutil.disk_usage("/").free
            if free < 1024 ** 3:
                self.activity.record(
                    "Storage low", f"{free // (1024 ** 2)} MiB free on /",
                    kind="storage", severity="error")
        except OSError:
            pass
        self.scope = ScopeGuard(self.settings.scope_enabled, self.settings.scope_allow)
        self.fonts = FontBook(self.paths.app)
        self.canvas = Canvas(self.fonts)
        self.display = Display(sim=sim, snapshot=snapshot)
        self.display.invert = bool(getattr(self.settings, "display_invert", False))
        self.input = InputManager(sim=sim, stdin=stdin)
        self.stack: list = []
        self.running = True
        self.dirty = True
        self.frame_count = 0
        self.time_now = time.time()
        self.toast_text = ""
        self.toast_until = 0.0
        self.rf_state = "RF OFF"
        self.tx_state = "TX 0"
        self.tx_count = 0
        self._last_rf = 0.0
        self._last_clock = 0.0
        self._last_privacy = 0.0
        self.last_input = time.monotonic()
        self.caps: dict[str, Capability] = {}
        self.recon_scanner = None
        self.recon_bands = {"2.4", "5"}
        self.pwnagotchi = None
        self.pet = None
        self.suspended_app = None
        self.suspended_name = ""
        self.suspended_log = None
        self.suspended_argv: list[str] = []
        self.wardrive_session = None
        self.nightrider_session = None
        self.lora_session = None
        self.onslaught_session = None
        self.aftermath_session = None
        self.nfc_session = None
        self.nfc_card = None
        self.gatt_session = None
        self.wids_monitor = None
        self.rf_sensor_session = None
        self.tracker_monitor = None
        self.rfsurvey_session = None
        self.jobs: list = []
        self.external_fb_pid: int | None = None
        self.privacy_auto = False
        self.lab_mode = False
        self._rf_lock = threading.Lock()
        self._ui_lock = threading.Lock()
        self._ui_queue: list = []
        self._battery_cache = ("", 0.0)
        self._poll_stop = threading.Event()
        self._poller: threading.Thread | None = None
        self._gps_stop = threading.Event()
        self._gps_thread: threading.Thread | None = None
        self._upload_stop = threading.Event()
        self._upload_thread: threading.Thread | None = None
        self._wifi_stop = threading.Event()
        self._wifi_thread: threading.Thread | None = None
        self.theme = None
        self.webui = None
        self._probe_capabilities()
        self._apply_theme()

    # ------------------------------------------------------------------
    # capability probe
    # ------------------------------------------------------------------
    def _probe_capabilities(self) -> None:
        self.caps = {
            "display": cap("display", "Display", [], node=str(self.display.fb_path), hardware=True,
                           verified=True,
                           note=f"ST7789 320x170 fbdev {self.display.fb_node}; unblanked and drawn"),
            "keyboard": cap("keyboard", "Keyboard", [],
                            node=getattr(self.input.source, "node", "") or "/dev/input", hardware=True,
                            verified=True,
                            note=f"{self.input.name} evdev; Fn arrows, Z/X/C/F aliases, Sym layer"),
            "wifi": cap("wifi", "Wi-Fi", ["nmcli", "iw"], hardware=True, verified=True,
                        note="internal brcmfmac is managed/AP only; USB adapter supports monitor"),
            "bluetooth": cap("bluetooth", "Bluetooth", ["bluetoothctl"], hardware=True,
                             verified=True,
                             note="hci0 up; active BLE/Classic recon, posture and local baseline"),
            "terminal": cap("terminal", "Terminal", ["bash"], hardware=False, verified=True,
                            note="PTY bash as the kali user with the Kali tool PATH"),
            "recon": cap("recon", "Recon", ["iw"], hardware=True, verified=True,
                         note="passive AP/client/probe recon; cached AP fallback, "
                              "monitor adapter for full capture"),
            "nightrider": cap("nightrider", "Nightrider", ["iw", "bluetoothctl"],
                              hardware=True, verified=True,
                              note="Wi-Fi + BLE wardrive; phone GPS over QR; "
                                   "WiGLE CSV and upload"),
            "spectrum": cap("spectrum", "Spectrum", ["iw"], hardware=True,
                            note="Wi-Fi channel waterfall; a true spectrum needs "
                                 "rtl_power and an RTL-SDR dongle"),
            "zerodesk": cap("zerodesk", "ZeroDesk", ["systemctl"], hardware=False,
                            verified=True,
                            note="browser desktop service; CINDER manages the "
                                 "zerodesk-cp0 unit and installer"),
            "net": cap("net", "Network tools", ["ping", "curl"], hardware=True,
                       note="active probes require confirmation"),
            "mitm": cap("mitm", "ARP MITM", ["arpspoof"], hardware=True,
                        note="ARP poison with optional tcpdump capture, "
                             "dsniff/urlsnarf harvest and dnsspoof; "
                             "scope and an explicit click to run"),
            "ir": Capability("ir", "Infrared", "degraded",
                             "receive verified on /dev/lirc1; send needs lircd remotes",
                             ["mode2", "irsend"]),
            "gpio": cap("gpio", "GPIO", ["gpiodetect", "gpioinfo"], hardware=True, verified=True,
                        note="gpiochip0/1/2 read-only"),
            "usb": cap("usb", "USB / serial", ["lsusb"], hardware=True, verified=True,
                       note="bus inventory only"),
            "audio": Capability("audio", "Audio", "degraded",
                                "ES8389 playback verified; capture not recorded",
                                ["aplay", "arecord"]),
            "camera": self._camera_cap(),
            "lora": self._lora_cap(),
            "trackers": self._tracker_cap(),
            "rfsurvey": self._survey_cap(),
            "attacklab": self._attack_cap(),
            "posture": self._posture_cap(),
            "wids": self._wids_cap(),
            "iot": self._iot_cap(),
            "rfsensors": self._rfsensors_cap(),
            "gatt": self._gatt_cap(),
            "toolchain": self._toolchain_cap(),
            "ktox": self._ktox_cap(),
            "plug": self._plug_cap(),
            "bluekey": self._bluekey_cap(),
            "strike": self._strike_cap(),
            "wififinder": self._wififinder_cap(),
            "subghz": self._subghz_cap(),
            "power": self._power_cap(),
            "storage": cap("storage", "Storage", [], hardware=False, verified=True,
                           note="mounted rootfs; auto-expanded to 28.9 GB"),
            "payloads": cap("payloads", "Payload runtime", ["python3"], hardware=False,
                            verified=True,
                            note="self-test and smoke flow passed on target Python"),
        }
        if self.radio_sim:
            for c in self.caps.values():
                if c.status == "unavailable":
                    c.status = "unverified"
                    c.detail = "simulator fixture; dependency absent on host"
                elif c.status == "verified":
                    c.status = "unverified"
                    c.detail = "simulator; verified on the physical device"

    def _camera_cap(self) -> Capability:
        for cli in ("rpicam-still", "libcamera-still"):
            if tool(cli):
                return Capability("camera", "Camera", "unverified",
                                  f"{cli} present; IMX219 path unverified", [cli])
        return Capability("camera", "Camera", "unavailable",
                          "no rpicam-still/libcamera-still; capture CLI not installed")

    def _lora_cap(self) -> Capability:
        if self.radio_sim:
            return Capability("lora", "LoRa / APRS", "unverified",
                              "simulator; SX1262 path needs the Cap LoRa-1262",
                              ["spidev", "smbus2"])
        try:
            from .hardware import lora as lora_hw
            status, detail = lora_hw.capability()
            return Capability("lora", "LoRa / APRS", status, detail,
                              ["spidev", "smbus2"])
        except Exception as exc:
            return Capability("lora", "LoRa / APRS", "unavailable", str(exc),
                              ["spidev", "smbus2"])

    def _tracker_cap(self) -> Capability:
        if self.radio_sim:
            return Capability("trackers", "BLE Trackers", "unverified",
                              "simulator; btmon path needs the Bluetooth adapter",
                              ["btmon", "btmgmt"])
        try:
            from .hardware import tracker as tracker_hw
            ok, detail = tracker_hw.available()
            return Capability("trackers", "BLE Trackers",
                              "ready" if ok else "unavailable", detail,
                              ["btmon", "btmgmt"])
        except Exception as exc:
            return Capability("trackers", "BLE Trackers", "unavailable",
                              str(exc), ["btmon", "btmgmt"])

    def _survey_cap(self) -> Capability:
        if self.radio_sim:
            return Capability("rfsurvey", "RF Survey", "unverified",
                              "simulator; GPS path needs the device",
                              ["nmcli", "iw"])
        try:
            from .hardware import rfsurvey as survey_hw
            status, detail = survey_hw.capability()
            return Capability("rfsurvey", "RF Survey", status, detail,
                              ["nmcli", "iw"])
        except Exception as exc:
            return Capability("rfsurvey", "RF Survey", "unavailable",
                              str(exc), ["nmcli", "iw"])

    def _attack_cap(self) -> Capability:
        if self.radio_sim:
            return Capability("attacklab", "Wi-Fi Attack Lab", "unverified",
                              "simulator; monitor adapter assumed",
                              ["airmon-ng", "aireplay-ng"])
        try:
            from .hardware import attacklab as attack_hw
            status, detail = attack_hw.capability()
            return Capability("attacklab", "Wi-Fi Attack Lab", status, detail,
                              ["airmon-ng", "aireplay-ng"])
        except Exception as exc:
            return Capability("attacklab", "Wi-Fi Attack Lab", "unavailable",
                              str(exc), ["airmon-ng", "aireplay-ng"])

    def _posture_cap(self) -> Capability:
        if self.radio_sim:
            return Capability("posture", "Wi-Fi Posture", "unverified",
                              "simulator; cached iw/NetworkManager scan fixture",
                              ["iw", "nmcli"])
        status = "ready" if (tool("iw") or tool("nmcli")) else "unavailable"
        detail = ("parses cached scan data; no monitor adapter needed"
                  if status == "ready" else "iw and nmcli are missing")
        return Capability("posture", "Wi-Fi Posture", status, detail, ["iw", "nmcli"])

    def _wids_cap(self) -> Capability:
        if self.radio_sim:
            return Capability("wids", "Rogue AP / WIDS", "unverified",
                              "simulator; baseline + monitor alerts fixture",
                              ["iw"])
        try:
            from .hardware import wids as wids_hw
            status, detail = wids_hw.capability()
            return Capability("wids", "Rogue AP / WIDS", status, detail, ["iw"])
        except Exception as exc:
            return Capability("wids", "Rogue AP / WIDS", "unavailable", str(exc),
                              ["iw"])

    def _iot_cap(self) -> Capability:
        if self.radio_sim:
            return Capability("iot", "IoT / Matter", "unverified",
                              "simulator; mDNS Matter/Thread/HomeKit fixture", [])
        from .hardware import mdns
        status, detail = mdns.capability()
        return Capability("iot", "IoT / Matter", status, detail, [])

    def _rfsensors_cap(self) -> Capability:
        if self.radio_sim:
            return Capability("rfsensors", "RF Sensors", "unverified",
                              "simulator; rtl_433 readings fixture", ["rtl_433"])
        from .hardware import rfsensors
        status, detail = rfsensors.capability()
        return Capability("rfsensors", "RF Sensors", status, detail, ["rtl_433"])

    def _gatt_cap(self) -> Capability:
        if self.radio_sim:
            return Capability("gatt", "BLE GATT", "unverified",
                              "simulator; BLE GATT fixture",
                              ["bluetoothctl", "systemctl"])
        try:
            from .hardware import gatt as gatt_hw
            status, detail = gatt_hw.capability()
            return Capability("gatt", "BLE GATT", status, detail,
                              ["bluetoothctl", "systemctl"])
        except Exception as exc:
            return Capability("gatt", "BLE GATT", "unavailable", str(exc),
                              ["bluetoothctl", "systemctl"])

    def _toolchain_cap(self) -> Capability:
        if self.radio_sim:
            return Capability("toolchain", "Toolchain Health", "unverified",
                              "simulator; package versions fixture", ["apt-get"])
        present = tool("apt-get") is not None
        return Capability(
            "toolchain", "Toolchain Health", "ready" if present else "degraded",
            "version audit + confirmed apt install/upgrade" if present
            else "version audit only; apt-get is missing", ["apt-get"])

    def _ktox_cap(self) -> Capability:
        if self.sim:
            return Capability("ktox", "KTOX", "unverified",
                              "simulator; install path not checked",
                              ["systemctl", "nmap"])
        try:
            from .hardware import ktox as ktox_hw
            return ktox_hw.capability()
        except Exception as exc:
            return Capability("ktox", "KTOX", "unavailable", str(exc), [])

    def _plug_cap(self) -> Capability:
        if self.sim:
            return Capability("plug", "Cinder Plug", "unverified",
                              "simulator; USB gadget not checked",
                              ["dnsmasq", "tcpdump"])
        try:
            from .hardware import plug as plug_hw
            status, detail = plug_hw.capability()
            return Capability("plug", "Cinder Plug", status, detail,
                              ["dnsmasq", "tcpdump"])
        except Exception as exc:
            return Capability("plug", "Cinder Plug", "unavailable", str(exc),
                              ["dnsmasq", "tcpdump"])

    def _wififinder_cap(self) -> Capability:
        if self.radio_sim:
            return Capability("wififinder", "Wi-Fi Finder", "unverified",
                              "simulator; signal strength fixture", ["iw", "nmcli"])
        try:
            from .hardware import wififinder as finder_hw
            status, detail = finder_hw.capability()
            return Capability("wififinder", "Wi-Fi Finder", status, detail,
                              ["iw", "nmcli"])
        except Exception as exc:
            return Capability("wififinder", "Wi-Fi Finder", "unavailable",
                              str(exc), ["iw", "nmcli"])

    def _subghz_cap(self) -> Capability:
        if self.radio_sim:
            return Capability("subghz", "Sub-GHz", "unverified",
                              "simulator; CC1101 fixture", ["spidev", "gpiomon"])
        try:
            from .hardware import subghz as subghz_hw
            status, detail = subghz_hw.capability()
            return Capability("subghz", "Sub-GHz", status, detail,
                              ["spidev", "gpiomon", "pinctrl"])
        except Exception as exc:
            return Capability("subghz", "Sub-GHz", "unavailable",
                              str(exc), ["spidev", "gpiomon", "pinctrl"])

    def _peopleradar_cap(self) -> Capability:
        if self.radio_sim:
            return Capability("peopleradar", "People Radar", "unverified",
                              "simulator; Wi-Fi RSSI and BLE target fixtures", [])
        try:
            from .hardware import peopleradar as radar_hw
            status, detail = radar_hw.capability()
            return Capability("peopleradar", "People Radar", status, detail,
                              ["iw", "bluetoothctl"])
        except Exception as exc:
            return Capability("peopleradar", "People Radar", "unavailable",
                              str(exc), ["iw", "bluetoothctl"])

    def _strike_cap(self) -> Capability:
        if self.sim:
            return Capability("strike", "Cinder Strike", "unverified",
                              "simulator; network workflow not checked", [])
        return Capability("strike", "Cinder Strike", "verified",
                          "non-destructive HTTP/port workflow with evidence", [])

    def _bluekey_cap(self) -> Capability:
        if self.sim:
            return Capability("bluekey", "Cinder BlueKey", "unverified",
                              "simulator; Bluetooth HID stack not checked",
                              ["bluetoothctl", "systemctl"])
        try:
            from .hardware import bluekey as bluekey_hw
            status, detail = bluekey_hw.capability()
            return Capability("bluekey", "Cinder BlueKey", status, detail,
                              ["bluetoothctl", "systemctl"])
        except Exception as exc:
            return Capability("bluekey", "Cinder BlueKey", "unavailable",
                              str(exc), ["bluetoothctl", "systemctl"])

    def _power_cap(self) -> Capability:
        for path in Path("/sys/class/power_supply").glob("*"):
            if (path / "capacity").exists():
                return Capability("power", "Battery", "verified",
                                  f"{path.name}; gauge read on device")
        return Capability("power", "Battery", "unavailable",
                          "no power_supply capacity; gauge driver not exposed")

    def _apply_accent(self) -> None:
        palettes = {
            "teal": ((54, 201, 178), (31, 110, 100)),
            "acid": ((163, 216, 74), (92, 126, 45)),
            "amber": ((219, 168, 74), (122, 92, 38)),
        }
        accent, dim = palettes.get(self.settings.accent, palettes["teal"])
        theme.ACCENT = accent
        theme.ACCENT_DIM = dim

    def _apply_theme(self) -> None:
        """Load the selected theme and apply its palette to Cinder."""
        from .theming import ThemeError, load_theme

        theme.reset_palette()
        self.theme = None
        requested = self.settings.theme or "cinder-default"
        try:
            self.theme = load_theme(self.paths, requested)
        except ThemeError as exc:
            self.log.event("theme", "load_failed", theme=requested, error=str(exc))
        except Exception as exc:
            self.log.event("theme", "load_failed", theme=requested, error=str(exc))
        if self.theme is not None:
            theme.apply_palette(self.theme.palette)
            for error in self.theme.errors:
                self.log.event("theme", "warning", theme=requested, detail=error)
            if (self.theme.info.name == "cinder-default"
                    and self.settings.accent and self.settings.accent != "teal"):
                self._apply_accent()
            self.log.event("theme", "applied", theme=self.theme.info.name,
                           display=self.theme.info.display_name,
                           framework=self.theme.info.framework)
        else:
            self._apply_accent()
        self.invalidate()

    def reload_theme(self) -> None:
        self._apply_theme()
        self.log.event("theme", "changed", theme=self.settings.theme)
        self.invalidate()

    # ------------------------------------------------------------------
    # virtual web UI
    # ------------------------------------------------------------------
    def start_webui(self, port: int | None = None, host: str = "0.0.0.0"):
        """Mirror the live screen and accept keys over the LAN.

        The service shares this App instance; it never creates a second
        console.  Raises ``OSError`` when no port can be bound.
        """
        from .webui import VirtualWebUI

        if self.webui is not None and self.webui.running:
            return self.webui
        port = self.settings.webui_port if port is None else int(port)
        ui = VirtualWebUI(self.paths, self, port=port, host=host)
        ui.start()
        self.webui = ui
        self.apply_privacy()
        self.log.event("webui", "started", url=ui.primary_url, port=ui.port)
        self.invalidate()
        return ui

    def stop_webui(self) -> None:
        ui, self.webui = self.webui, None
        if ui is not None:
            try:
                ui.stop()
            finally:
                self.log.event("webui", "stopped")
                self.invalidate()
        self.apply_privacy()

    def apply_privacy(self, auto: bool | None = None) -> None:
        """Recompute the effective masking state from settings and the web UI."""
        if auto is None:
            auto = self._webui_client_active()
        auto = bool(auto) and bool(self.settings.privacy_auto_webui)
        self.privacy_auto = auto
        privacy.set_enabled(bool(self.settings.privacy_blur or auto))
        privacy.set_hostnames(bool(self.settings.privacy_hostnames))
        self.invalidate()

    def _webui_client_active(self) -> bool:
        """True while a browser is actually viewing the web UI mirror."""
        webui = getattr(self, "webui", None)
        if webui is None or not getattr(webui, "running", False):
            return False
        last = float(getattr(webui, "last_client", 0.0) or 0.0)
        return last > 0 and time.monotonic() - last < 10.0

    # ------------------------------------------------------------------
    # state helpers used by chrome
    # ------------------------------------------------------------------
    def clock_text(self) -> str:
        return dt.datetime.now().strftime("%H:%M")

    def battery_text(self) -> str:
        if self.sim:
            return "82%"
        now = time.monotonic()
        cached, stamp = self._battery_cache
        if stamp and now - stamp < 5.0:
            return cached
        result = ""
        for base in Path("/sys/class/power_supply").glob("*"):
            cap_file = base / "capacity"
            if cap_file.exists():
                try:
                    result = cap_file.read_text().strip() + "%"
                except OSError:
                    result = "--%"
                break
        self._battery_cache = (result, now)
        return result

    def update_rf_state(self, force: bool = False) -> None:
        # The background poller refreshes this too, but screens may request a
        # forced refresh.  Serialise so two ``iw`` runs cannot overlap.
        with self._rf_lock:
            now = time.monotonic()
            if not force and now - self._last_rf < 5.0:
                return
            self._last_rf = now
            if self.radio_sim:
                self.rf_state = "RF STA"
                return
            rc, out, _ = run(["iw", "dev"], timeout=1.5)
            if rc != 0:
                self.rf_state = "RF OFF"
                return
            if "type monitor" in out:
                self.rf_state = "RF MON"
            elif "type AP" in out:
                self.rf_state = "RF AP"
            elif "type managed" in out:
                self.rf_state = "RF STA"
            else:
                self.rf_state = "RF OFF"

    def note_tx(self, label: str = "") -> None:
        self.tx_count += 1
        self.tx_state = label[:8] if label else f"TX {self.tx_count}"

    # ------------------------------------------------------------------
    # screen stack
    # ------------------------------------------------------------------
    def push(self, screen) -> None:
        if self.stack:
            self.stack[-1].on_exit()
        self.stack.append(screen)
        screen.on_enter()
        self.invalidate()

    def pop(self) -> None:
        if len(self.stack) <= 1:
            return
        removed = self.stack.pop()
        removed.on_exit()
        removed.on_removed()
        self.stack[-1].on_enter()
        self.invalidate()

    def back(self) -> None:
        self.pop()

    def replace_root(self, screen) -> None:
        while len(self.stack) > 1:
            removed = self.stack.pop()
            removed.on_exit()
            removed.on_removed()
        if self.stack:
            self.stack[0].on_exit()
            self.stack[0].on_removed()
            self.stack[0] = screen
        else:
            self.stack.append(screen)
        screen.on_enter()
        self.invalidate()

    @property
    def screen(self):
        return self.stack[-1] if self.stack else None

    @property
    def radio_sim(self) -> bool:
        """True when radio/Bluetooth/IR/GPIO should use simulator fixtures.

        The virtual desktop device needs a simulated display and keyboard while
        still being able to use real USB radio adapters on the host.
        """
        return self.sim and not self.host_radio

    def invalidate(self) -> None:
        self.dirty = True

    def open_activity(self) -> None:
        from .screens.activity import ActivityScreen
        if not any(isinstance(row, ActivityScreen) for row in self.stack):
            self.push(ActivityScreen(self))
        else:
            self.invalidate()

    def open_command_palette(self) -> None:
        from .screens.search import SearchScreen
        if not any(isinstance(row, SearchScreen) for row in self.stack):
            self.push(SearchScreen(self))
        else:
            self.invalidate()

    def open_jobs(self) -> None:
        from .screens.jobs import JobsScreen
        if not any(isinstance(row, JobsScreen) for row in self.stack):
            self.push(JobsScreen(self))
        else:
            self.invalidate()

    def handle_key(self, event) -> bool:
        """Deliver one key event and redraw immediately when handled."""
        self.last_input = time.monotonic()
        screen = self.screen
        if event.key in ("f2", "f3"):
            if event.key == "f2":
                self.open_command_palette()
            else:
                self.open_activity()
            return True
        # Keep the shell's own Ctrl+K / Ctrl+N / Ctrl+J bindings in the terminal.
        if event.ctrl and event.key in ("k", "n", "j"):
            from .screens.terminal import TerminalScreen
            if not isinstance(screen, TerminalScreen):
                if event.key == "k":
                    self.open_command_palette()
                elif event.key == "j":
                    self.open_jobs()
                else:
                    self.open_activity()
                return True
        if screen is None:
            return False
        handled = screen.on_key(screen.normalize_key(event))
        if handled:
            self.dirty = True
        return handled

    def toast(self, text: str, seconds: float = 2.2) -> None:
        self.toast_text = text[:80]
        self.toast_until = time.monotonic() + seconds
        self.invalidate()

    # ------------------------------------------------------------------
    # dialogs and policy
    # ------------------------------------------------------------------
    def confirm(self, title: str, body: str, label: str, on_confirm, danger: bool = False,
                confirm_key: str = "") -> None:
        from .screens.dialogs import DialogScreen
        self.push(DialogScreen(self, title, body, label, on_confirm, danger=danger,
                               confirm_key=confirm_key))

    def prompt(self, title: str, label: str, initial, on_submit, secret: bool = False,
               max_len: int = 120, on_cancel=None) -> None:
        from .screens.dialogs import PromptScreen

        def submit(text: str) -> None:
            # Remember operator-entered AP names so they are masked like scan
            # results, even though they never passed through a scan parser.
            if "ssid" in f"{title} {label}".lower() or \
                    "network name" in f"{title} {label}".lower():
                privacy.register_ssid(text)
            if on_submit is not None:
                on_submit(text)

        self.push(PromptScreen(self, title, label, initial, submit, on_cancel=on_cancel,
                               max_len=max_len, secret=secret))

    def require_active(self, target: str, purpose: str, on_confirm,
                       confirm_key: str = "", confirm_label: str = "Run") -> bool:
        """Scope check + explicit confirmation before an active action.

        ``confirm_key`` is accepted for backward compatibility but no longer
        asks the operator to type the tool name: one confirm click runs the
        action.
        """
        if getattr(self, "lab_mode", False):
            self.confirm(
                "Virtual CardputerZero",
                "Active radio and host-changing actions are disabled in the "
                "virtual device.\n\nUse a payload Dry run, or run CINDER on a "
                "physical CardputerZero for active testing.",
                "Close", lambda: None, danger=True,
            )
            return False
        if target:
            decision = self.scope.check(target)
        else:
            from .safety import Decision
            decision = Decision(True, "local radio action (no network target)")
        self.log.event("scope", "check", target=target or "-", allowed=decision.allowed,
                       reason=decision.reason)
        if not decision.allowed:
            self.confirm(
                "Blocked by scope",
                f"{purpose}\n\n{decision.reason}\n\nAdd the target in Settings \u2192 Scope "
                "before sending traffic.",
                "Close", lambda: None, danger=True,
            )
            return False
        self.confirm(
            "Confirm active action",
            f"{purpose}\n\nTarget: {target}\nScope: {decision.reason}\n"
            "This sends traffic or changes hardware state.",
            confirm_label, lambda: (self.note_tx(), on_confirm()), danger=True,
            confirm_key=confirm_key,
        )
        return True

    def post_ui(self, callback) -> None:
        """Queue a callback for the UI thread (safe from job workers)."""
        if callback is None:
            return
        with self._ui_lock:
            self._ui_queue.append(callback)
        self.invalidate()

    def drain_ui(self) -> None:
        """Run queued UI-thread callbacks (called by the draw loop)."""
        while True:
            with self._ui_lock:
                if not self._ui_queue:
                    return
                callbacks, self._ui_queue = self._ui_queue, []
            for callback in callbacks:
                try:
                    callback()
                except Exception:
                    pass

    def start_job(self, label: str, fn, timeout: float | None = None,
                  on_done=None) -> Job:
        wrapped = None
        if on_done is not None:
            def wrapped(job, _callback=on_done):
                self.post_ui(lambda: _callback(job))
        job = Job(label, fn, timeout=timeout, on_done=wrapped)
        self.jobs = [row for row in self.jobs if not row.done]
        self.jobs.append(job)
        if len(self.jobs) > 32:
            self.jobs = self.jobs[-32:]
        self.log.event("job", "start", label=label)
        job.start()
        return job

    def panic_stop(self) -> None:
        """Cancel active work and release every radio-owned resource."""
        self.log.event("radio", "panic_stop")
        for job in list(self.jobs):
            if not job.done:
                try:
                    job.cancel()
                except Exception:
                    pass
        for attr in ("wardrive_session", "nightrider_session", "lora_session",
                     "onslaught_session", "aftermath_session", "nfc_session",
                     "tracker_monitor", "rfsurvey_session",
                     "spectrum_session", "pwnagotchi"):
            obj = getattr(self, attr, None)
            if obj is not None:
                try:
                    obj.stop()
                except Exception:
                    pass
        scanner = getattr(self, "recon_scanner", None)
        if scanner is not None:
            try:
                scanner.stop()
            except Exception:
                pass
        self.wardrive_session = None
        self.nightrider_session = None
        self.lora_session = None
        self.onslaught_session = None
        self.aftermath_session = None
        self.nfc_session = None
        self.tracker_monitor = None
        self.rfsurvey_session = None
        self.spectrum_session = None
        self.pwnagotchi = None
        self.recon_scanner = None
        try:
            session = getattr(self, "gatt_session", None)
            if session is not None:
                from .hardware import gatt as gatt_hw
                gatt_hw.disconnect(session)
                self.gatt_session = None
        except Exception:
            pass
        try:
            monitor = getattr(self, "wids_monitor", None)
            if monitor is not None:
                monitor.stop()
                self.wids_monitor = None
        except Exception:
            pass
        try:
            sensor = getattr(self, "rf_sensor_session", None)
            if sensor is not None:
                sensor.stop()
                self.rf_sensor_session = None
        except Exception:
            pass
        try:
            from .hardware import mitm
            if mitm.running():
                mitm.stop()
                self.log.event("mitm", "cleanup", detail="panic stop")
        except Exception:
            pass
        try:
            from .hardware import plug as plug_hw
            plug_hw.stop_from_panic(self.paths)
        except Exception:
            pass
        try:
            from .hardware import bluekey as bluekey_hw
            bluekey_hw.stop_from_panic()
        except Exception:
            pass
        try:
            session = getattr(self, "strike_session", None)
            if session is not None and session.running:
                session.stop()
        except Exception:
            pass
        try:
            radar = getattr(self, "people_radar", None)
            if radar is not None and radar.running:
                radar.stop()
        except Exception:
            pass
        try:
            finder = getattr(self, "wifi_finder", None)
            if finder is not None and finder.running:
                finder.stop()
        except Exception:
            pass
        try:
            sub = getattr(self, "subghz", None)
            if sub is not None:
                sub.close()
        except Exception:
            pass
        try:
            from .hardware import radio
            radio.cleanup(lambda msg: self.log.event("radio", "cleanup",
                                                     detail=msg))
        except Exception:
            pass
        self.toast("all radio operations stopped")

    # ------------------------------------------------------------------
    # loops
    # ------------------------------------------------------------------
    def push_initial(self) -> None:
        """Seed the stack with the dashboard (and Wi-Fi, if configured first)."""
        from .screens.home import HomeScreen
        self.push(HomeScreen(self))
        if self.settings.start_screen == "wifi":
            from .screens.wifi import WifiScreen
            self.push(WifiScreen(self))

    def run(self) -> int:
        self.push_initial()
        if not self.sim:
            try:
                from .hardware import ktox
                ktox.ensure_app_entry()
            except Exception:
                pass
        if self.settings.webui_autostart and self.webui is None:
            try:
                self.start_webui(port=self.settings.webui_port)
            except OSError as exc:
                self.log.event("webui", "start_failed", error=str(exc))
                self.toast("web UI failed: " + str(exc)[:32])
        self.update_rf_state(force=True)
        self.start_poller()
        last_draw = 0.0
        try:
            while self.running:
                self.time_now = time.time()
                if self.suspended_app is not None:
                    if self.suspended_app.poll() is None:
                        time.sleep(0.05)
                        continue
                    proc, self.suspended_app = self.suspended_app, None
                    name, self.suspended_name = self.suspended_name, ""
                    argv, self.suspended_argv = self.suspended_argv, []
                    log_handle, self.suspended_log = self.suspended_log, None
                    if log_handle is not None:
                        try:
                            log_handle.close()
                        except OSError:
                            pass
                    tail = _tail(self.paths.logs / "apps.log", 2400)
                    self.log.event("app", "exit", code=proc.returncode,
                                   name=name, argv=" ".join(argv),
                                   tail=tail[-1200:])
                    self.update_rf_state(force=True)
                    self.dirty = True
                    if proc.returncode not in (0, None):
                        from .screens.base import TextScreen
                        lines = [
                            f"# {name or (argv[0] if argv else 'app')} exited",
                            f"code     {proc.returncode}",
                            f"command  {' '.join(argv)}",
                            "",
                        ] + (tail.splitlines()[-24:] or ["no output captured"])
                        self.push(TextScreen(
                            self, f"{name or 'app'} failed", lines,
                            "Apps / Launch"))
                    elif name:
                        self.toast(f"{name} exited")
                # ``_external_fb_pid`` is refreshed by the system poller; this
                # loop only consumes the cached owner.  Scanning /proc here
                # used to block drawing for tens of milliseconds every second.
                if self.external_fb_pid is not None:
                    time.sleep(0.05)
                    continue
                for event in self.input.poll(0.06):
                    if event.ctrl and event.key == "q":  # ctrl+q quits the UI
                        self.running = False
                        break
                    if event.ctrl and event.key == "x":  # panic stop
                        self.panic_stop()
                        continue
                    self.handle_key(event)
                if not self.running:
                    break
                now = time.monotonic()
                if now - self._last_clock > 1.0:
                    self._last_clock = now
                    # RF state is refreshed by the poller; the periodic redraw
                    # keeps the clock, battery and TX counters current.
                    self.dirty = True
                if self.settings.privacy_auto_webui and \
                        now - self._last_privacy > 0.5:
                    self._last_privacy = now
                    auto = self._webui_client_active()
                    if auto != self.privacy_auto:
                        self.apply_privacy(auto)
                self.drain_ui()
                screen = self.screen
                if screen is not None and screen.on_tick(now):
                    self.dirty = True
                if self.toast_until and now > self.toast_until:
                    self.toast_text = ""
                    self.toast_until = 0.0
                    self.dirty = True
                webui = getattr(self, "webui", None)
                mirror_active = (webui is not None and webui.running
                                 and now - webui.last_client < 3.0)
                refresh = (0.10 if mirror_active
                           else getattr(screen, "refresh_interval", 0.5))
                if self.dirty or now - last_draw > refresh:
                    self.draw()
                    last_draw = now
                    self.dirty = False
                time.sleep(0.01)
        except KeyboardInterrupt:
            pass
        finally:
            self.shutdown()
        return 0

    @staticmethod
    def _fb_fd_writes(pid: int, fd: str) -> bool:
        """True when this fd can write the framebuffer, not just read it."""
        try:
            info = Path(f"/proc/{pid}/fdinfo/{fd}").read_text()
        except OSError:
            return True
        for line in info.splitlines():
            if not line.startswith("flags:"):
                continue
            try:
                flags = int(line.split()[1], 8)
            except (IndexError, ValueError):
                return True
            return (flags & os.O_ACCMODE) != os.O_RDONLY
        return True

    def _external_fb_pid(self) -> int | None:
        """A native app (not CINDER or ZeroDesk) currently owns /dev/fb0."""
        me = os.getpid()
        try:
            entries = os.listdir("/proc")
        except OSError:
            return None
        # Resolve the panel device at most once per scan.  The old code called
        # ``realpath("/dev/fb0")`` twice for *every* fd in *every* process,
        # which made the poller scan cost more than 100 ms a second.
        real_fb = None
        for entry in entries:
            if not entry.isdigit():
                continue
            pid = int(entry)
            if pid == me:
                continue
            try:
                fds = os.listdir(f"/proc/{pid}/fd")
            except OSError:
                continue
            for fd in fds:
                try:
                    target = os.readlink(f"/proc/{pid}/fd/{fd}")
                except OSError:
                    continue
                if target in ("/dev/fb0", "/dev/fb_lcd"):
                    owns_fb = True
                elif target.startswith("/dev/"):
                    if real_fb is None:
                        real_fb = os.path.realpath("/dev/fb0")
                    try:
                        owns_fb = os.path.realpath(target) == real_fb
                    except OSError:
                        owns_fb = False
                else:
                    # Sockets, pipes, regular files and anon inodes cannot be
                    # the framebuffer.
                    continue
                if not owns_fb or not self._fb_fd_writes(pid, fd):
                    continue
                # Reading cmdline is comparatively costly, so only do it for a
                # process that actually holds the panel.
                try:
                    cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(
                        b"\0", b" ").decode("utf-8", "replace")
                except OSError:
                    cmd = ""
                if "zerodesk-cp0" in cmd:
                    continue
                return pid
        return None

    # ------------------------------------------------------------------
    # background system polling
    # ------------------------------------------------------------------
    def start_poller(self) -> None:
        """Refresh slow system state off the draw loop.

        Scanning ``/proc`` for a framebuffer owner and spawning ``iw`` used to
        happen inline, stalling input and animation for tens of milliseconds.
        A single daemon thread keeps both values fresh; the UI only reads the
        cached result.
        """
        if self._poller is not None or (self.sim and not self.host_radio):
            return
        poll_stop = threading.Event()
        self._poll_stop = poll_stop
        self._poller = threading.Thread(
            target=self._poll_system, args=(poll_stop,),
            name="cinder-sysmon", daemon=True)
        self._poller.start()
        if not self.sim:
            from .hardware import appstore, cappower
            try:
                # Power the expansion cap before the first GPS/LoRa probe so a
                # cold boot never sees an unpowered Cap LoRa-1262.
                cappower.enable_cap_power()
            except Exception:
                pass
            try:
                # Keep the stock App Store passwordless (`sudo -v` check).
                appstore.ensure_passwordless_sudo()
            except Exception:
                pass
            gps_stop = threading.Event()
            self._gps_stop = gps_stop
            self._gps_thread = threading.Thread(
                target=self._gps_hotplug_loop, args=(gps_stop,),
                name="cinder-gps-hotplug", daemon=True)
            self._gps_thread.start()
            from .hardware import upload_queue
            upload_stop = threading.Event()
            self._upload_stop = upload_stop
            self._upload_thread = upload_queue.start_worker(
                self.paths, self.log, upload_stop)[1]
            wifi_stop = threading.Event()
            self._wifi_stop = wifi_stop
            self._wifi_thread = threading.Thread(
                target=self._wifi_autoconnect_loop, args=(wifi_stop,),
                name="cinder-wifi-autoconnect", daemon=True)
            self._wifi_thread.start()

    def _gps_hotplug_once(self, last_devices: tuple[str, ...] | None
                          ) -> tuple[str, ...] | None:
        """One GPS watchdog pass.  Returns the new device-state marker."""
        from .hardware import wardrive
        if not getattr(self.settings, "wardrive_auto_gpsd", True):
            return None
        source = getattr(self.settings, "gps_source", "auto")
        if source not in ("auto", "dongle", "cap"):
            return None
        if getattr(self, "suspended_app", None) is not None:
            # A stock cap app owns the UART/radio; resume after it exits.
            return last_devices
        usb = wardrive.serial_gps_devices()
        cap = wardrive.cap_gps_present() if source in ("auto", "cap") else False
        if source == "dongle" and not usb:
            return ()
        if source == "cap" and not cap:
            return ()
        devices = tuple(usb or (["cap"] if cap else []))
        if not devices:
            return ()
        first = last_devices is None
        changed = last_devices is not None and devices != last_devices
        if not wardrive.gpsd_running():
            ok, message = wardrive.ensure_gpsd(restart=False, source=source)
            if ok:
                self.log.event("gps", "started", detail=message)
        elif changed or first or not wardrive._gpsd_streams():
            ok, message = wardrive.ensure_gpsd(restart=True, source=source)
            if ok:
                self.log.event("gps", "reconnected", detail=message)
        return devices

    def _gps_hotplug_loop(self, stop=None) -> None:
        """Start/rebind gpsd when a USB or cap GPS appears."""
        stop = stop or self._gps_stop
        last_devices: tuple[str, ...] | None = None
        while not stop.is_set():
            try:
                if getattr(self, "suspended_app", None) is None:
                    last_devices = self._gps_hotplug_once(last_devices)
            except Exception:
                pass
            if stop.wait(2.0):
                break

    def _wifi_radio_busy(self) -> bool:
        for attr in ("nightrider_session", "wardrive_session"):
            session = getattr(self, attr, None)
            if session is not None and getattr(session, "running", False):
                return True
        scanner = getattr(self, "recon_scanner", None)
        return bool(scanner is not None and getattr(scanner, "running", False))

    def _wifi_autoconnect_loop(self, stop=None) -> None:
        """Reconnect to previously used networks when they are visible again."""
        from .hardware import wifi
        stop = stop or self._wifi_stop
        if stop.wait(12.0):
            return
        while not stop.is_set():
            try:
                if (getattr(self, "suspended_app", None) is None
                        and not wifi.current_connection()
                        and not self._wifi_radio_busy()):
                    ok, message = wifi.try_reconnect_saved(active_scan=True)
                    if ok:
                        self.log.event("wifi", "reconnected", detail=message)
            except Exception:
                pass
            if stop.wait(30.0):
                break

    def stop_poller(self) -> None:
        self._poll_stop.set()
        self._gps_stop.set()
        self._upload_stop.set()
        self._wifi_stop.set()
        thread, self._poller = self._poller, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        gps_thread, self._gps_thread = self._gps_thread, None
        if gps_thread is not None and gps_thread is not threading.current_thread():
            gps_thread.join(timeout=1.0)
        upload_thread, self._upload_thread = self._upload_thread, None
        if upload_thread is not None and upload_thread is not threading.current_thread():
            upload_thread.join(timeout=1.5)
        wifi_thread, self._wifi_thread = self._wifi_thread, None
        if wifi_thread is not None and wifi_thread is not threading.current_thread():
            wifi_thread.join(timeout=1.0)

    def _poll_fb_owner(self, stop=None) -> None:
        """Check for a foreign fullscreen app and publish the result."""
        active_stop = stop if stop is not None else self._poll_stop
        if self.suspended_app is not None or active_stop.is_set():
            # Cinder launched this app itself; the main loop tracks its exit.
            return
        external = self._external_fb_pid()
        if active_stop.is_set() or external == self.external_fb_pid:
            return
        self.external_fb_pid = external
        self.log.event("app", "fb_owner", pid=external or 0)
        self.dirty = True

    def _poll_system(self, stop=None) -> None:
        stop = stop or self._poll_stop
        last_fb = 0.0
        while not stop.wait(0.2):
            try:
                now = time.monotonic()
                if now - last_fb >= 1.0:
                    last_fb = now
                    if not self.sim:
                        self._poll_fb_owner(stop)
                if self.suspended_app is None and self.external_fb_pid is None \
                        and (not self.sim or self.host_radio):
                    # While another app owns the panel the old loop skipped
                    # this probe; keep that behaviour.
                    self.update_rf_state()
            except Exception:
                # A monitor hiccup must never take the UI down.
                continue

    def _prepare_cap_app_launch(self, argv: list[str], name: str = "") -> None:
        """Release Cinder-owned cap hardware before a stock cap app starts."""
        joined = " ".join(argv) + " " + (name or "")
        try:
            if "Cap-LoRa-1262-GPS" in joined:
                from .hardware import wardrive
                wardrive.stop_gpsd()
        except Exception:
            pass
        if any(tag in joined for tag in (
                "Cap-LoRa-1262", "/usr/share/Cap-LoRa-1262",
                "Cap-CC1101")):
            try:
                session = getattr(self, "lora_session", None)
                if session is not None:
                    session.stop()
            except Exception:
                pass
            try:
                sub = getattr(self, "subghz", None)
                if sub is not None:
                    sub.close()
            except Exception:
                pass

    def launch_fullscreen(self, argv: list[str], name: str = "",
                          cwd: str | None = None) -> bool:
        """Stop drawing and hand the panel to a native full-screen app."""
        if self.sim:
            self.toast(f"simulator: would launch {name or argv[0]}")
            return True
        if self.suspended_app is not None and self.suspended_app.poll() is None:
            self.toast("an app is already running")
            return False
        env = os.environ.copy()
        env.update({
            "HOME": "/home/kali",
            "USER": "kali",
            "LOGNAME": "kali",
            "SHELL": "/bin/bash",
            "XDG_RUNTIME_DIR": "/run/user/1000",
            "TERM": "linux",
        })
        # Drop privileges through Popen instead of ``preexec_fn``: Cinder runs
        # the web UI, radio readers and job watchers in threads, and running
        # Python code between fork and exec can deadlock on a lock held by
        # another thread.  The user/group/extra_groups arguments are applied
        # in C before exec.
        launch_as = _launch_credentials()
        workdir = cwd if cwd and os.path.isdir(cwd) else "/home/kali"
        env["PWD"] = workdir
        log_path = self.paths.logs / "apps.log"
        self._prepare_cap_app_launch(argv, name)
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            if log_path.exists() and log_path.stat().st_size > 2_000_000:
                log_path.replace(log_path.with_name("apps.log.1"))
            log_handle = log_path.open("a", encoding="utf-8", errors="replace")
            log_handle.write(
                f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} "
                f"{name or argv[0]} ===\n"
                f"argv: {' '.join(argv)}\ncwd: {workdir}\n"
            )
            log_handle.flush()
        except OSError:
            log_handle = None
        try:
            proc = subprocess.Popen(
                argv, cwd=workdir, env=env, stdin=subprocess.DEVNULL,
                stdout=log_handle or subprocess.DEVNULL,
                stderr=subprocess.STDOUT if log_handle is not None
                else subprocess.DEVNULL,
                start_new_session=True, **launch_as,
            )
        except OSError as exc:
            if log_handle is not None:
                try:
                    log_handle.close()
                except OSError:
                    pass
            self.toast(f"launch failed: {exc}")
            return False
        self.suspended_app = proc
        self.suspended_name = name or argv[0]
        self.suspended_argv = list(argv)
        self.suspended_log = log_handle
        self.log.event("app", "launch", name=name, pid=proc.pid,
                       argv=" ".join(argv), cwd=workdir)
        self.dirty = True
        return True

    def draw(self) -> None:
        self.drain_ui()
        screen = self.screen
        if screen is None:
            return
        c = self.canvas
        c.reset()
        screen.draw(c)
        if self.toast_text:
            self._draw_toast(c)
        if privacy.enabled():
            # A one-pixel amber frame makes the masking state obvious even on
            # screens with a custom status bar.  The top bar also swaps its
            # wordmark for "PRIVACY ON".
            c.rect((0, 0, theme.WIDTH - 1, theme.HEIGHT - 1),
                   outline=theme.AMBER)
        self.frame_count += 1
        self.display.present(c)

    def _draw_toast(self, c: Canvas) -> None:
        text = c.fit(self.toast_text, theme.WIDTH - 24, theme.TEXT_FONT)
        w = c.text_width(text, theme.TEXT_FONT) + 20
        x = (theme.WIDTH - w) // 2
        y = theme.HEIGHT - theme.BOTTOM_H - 23
        c.rect((x, y, x + w, y + 20), fill=theme.BLACK, outline=theme.ACCENT_DIM)
        c.text((x + 10, y + 10), text, theme.TEXT_FONT, theme.TEXT, anchor="lm")

    def shutdown(self) -> None:
        for job in list(self.jobs):
            if not job.done:
                try:
                    job.cancel()
                except Exception:
                    pass
        while self.stack:
            removed = self.stack.pop()
            try:
                removed.on_exit()
            except Exception:
                pass
            try:
                removed.on_removed()
            except Exception:
                pass
        self.stop_poller()
        self.stop_webui()
        session = getattr(self, "wardrive_session", None)
        if session is not None:
            try:
                session.stop()
            except Exception:
                pass
            self.wardrive_session = None
        lora_session = getattr(self, "lora_session", None)
        if lora_session is not None:
            try:
                lora_session.stop()
            except Exception:
                pass
            self.lora_session = None
        tracker_monitor = getattr(self, "tracker_monitor", None)
        if tracker_monitor is not None:
            try:
                tracker_monitor.stop()
            except Exception:
                pass
            self.tracker_monitor = None
        survey_session = getattr(self, "rfsurvey_session", None)
        if survey_session is not None:
            try:
                survey_session.stop()
            except Exception:
                pass
            self.rfsurvey_session = None
        rf_sensor = getattr(self, "rf_sensor_session", None)
        if rf_sensor is not None:
            try:
                rf_sensor.stop()
            except Exception:
                pass
            self.rf_sensor_session = None
        wids_monitor = getattr(self, "wids_monitor", None)
        if wids_monitor is not None:
            try:
                wids_monitor.stop()
            except Exception:
                pass
            self.wids_monitor = None
        gatt_session = getattr(self, "gatt_session", None)
        if gatt_session is not None:
            try:
                from .hardware import gatt as gatt_hw
                gatt_hw.disconnect(gatt_session)
            except Exception:
                pass
            self.gatt_session = None
        for attr in ("spectrum_session", "people_radar", "wifi_finder",
                     "subghz", "nightrider_session", "pwnagotchi",
                     "onslaught_session", "aftermath_session", "nfc_session"):
            obj = getattr(self, attr, None)
            if obj is None:
                continue
            try:
                if attr == "subghz":
                    obj.close()
                elif getattr(obj, "running", False):
                    obj.stop()
            except Exception:
                pass
            setattr(self, attr, None)
        strike = getattr(self, "strike_session", None)
        if strike is not None:
            try:
                if strike.running:
                    strike.stop()
            except Exception:
                pass
            self.strike_session = None
        pet = getattr(self, "pet", None)
        if pet is not None:
            try:
                pet.close()
            except Exception:
                pass
            self.pet = None
        if self.suspended_log is not None:
            try:
                self.suspended_log.close()
            except OSError:
                pass
            self.suspended_log = None
        if self.suspended_app is not None:
            try:
                self.suspended_app.terminate()
                self.suspended_app.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    self.suspended_app.kill()
                except OSError:
                    pass
            self.suspended_app = None
        scanner = getattr(self, "recon_scanner", None)
        if scanner is not None:
            try:
                scanner.stop()
            except Exception:
                pass
        try:
            from .hardware import wifiscan
            wifiscan.reset()
        except Exception:
            pass
        wifi.set_cache_dir(None)
        try:
            from .hardware import ducky_upload
            ducky_upload.stop()
        except Exception:
            pass
        try:
            from .hardware import mitm as mitm_hw
            if mitm_hw.session() is not None:
                mitm_hw.stop()
        except Exception:
            pass
        try:
            from .hardware import plug as plug_hw
            if plug_hw.SESSION or plug_hw.active():
                plug_hw.stop()
        except Exception:
            pass
        try:
            from .hardware import bluekey as bluekey_hw
            session = getattr(bluekey_hw, "_SESSION", None)
            if session is not None and getattr(session, "running", False):
                bluekey_hw.stop_from_panic()
        except Exception:
            pass
        if not self.sim or getattr(self, "host_radio", False):
            try:
                from .hardware import radio as radio_hw
                radio_hw.cleanup(lambda msg: self.log.event(
                    "radio", "cleanup", detail=msg))
            except Exception:
                pass
        try:
            self.input.close()
        except Exception:
            pass
        try:
            self.display.close()
        except Exception:
            pass
        self.log.close()

    # ------------------------------------------------------------------
    # system actions (explicit confirmation only)
    # ------------------------------------------------------------------
    def system_action(self, action: str, confirm: bool = True) -> None:
        if self.sim:
            self.toast(f"simulator: {action} requested")
            return

        def do() -> None:
            self.log.event("system", action)
            if action == "poweroff":
                subprocess.Popen(["systemctl", "poweroff"])
                self.running = False
            elif action == "reboot":
                subprocess.Popen(["systemctl", "reboot"])
                self.running = False
            elif action == "restart":
                subprocess.Popen(["systemctl", "restart", "cinder.service"])
                self.running = False

        if not confirm:
            do()
            return
        self.confirm("System", f"{action} the device now?", action.title(), do, danger=True)

    def storage_text(self) -> str:
        try:
            usage = shutil.disk_usage(self.paths.data)
            free = usage.free / (1024 ** 3)
            total = usage.total / (1024 ** 3)
            return f"{free:.1f}/{total:.1f} GB free"
        except OSError:
            return "unknown"

    def version_text(self) -> str:
        return f"CINDER {__version__}"
