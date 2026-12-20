#!/usr/bin/env python3
"""Render every CINDER screen in simulator mode to docs/screenshots/.

Usage:
    python3 tools/render_screens.py [--scale 3] [--out DIR]

The renderer never touches /dev/fb0, /dev/input or the network.  It exists so
the layout can be reviewed on a workstation before hardware is available.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from cinder import theme  # noqa: E402
from cinder.app import App  # noqa: E402
from cinder.screens.base import HelpScreen  # noqa: E402
from cinder.screens.dialogs import DialogScreen, OutputScreen  # noqa: E402
from cinder.screens.home import HomeScreen, _make_screen  # noqa: E402


def save(app: App, out: Path, name: str, scale: int) -> Path:
    image = app.canvas.image
    if scale != 1:
        image = image.resize((theme.WIDTH * scale, theme.HEIGHT * scale), Image.Resampling.NEAREST)
    target = out / f"{name}.png"
    image.save(target)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scale", type=int, default=3)
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "screenshots")
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="cinder-shots-") as tmp:
        app = App(sim=True, data_dir=Path(tmp))
        written = []

        def render(name: str) -> None:
            app.draw()
            written.append(save(app, args.out, name, args.scale))

        app.replace_root(HomeScreen(app))
        render("01-home")
        home = app.screen
        home.select_key("payloads")
        render("02-home-payloads")

        for key, name in [
            ("wifi", "03-wifi"),
            ("bluetooth", "04-bluetooth"),
            ("net", "05-network"),
            ("payloads", "06-payloads"),
            ("ir", "07-infrared"),
            ("usb", "08-usb-serial"),
            ("gpio", "09-gpio"),
            ("media", "10-camera-audio"),
            ("logs", "11-logs"),
            ("system", "12-system"),
            ("settings", "13-settings"),
        ]:
            app.replace_root(HomeScreen(app))
            screen = _make_screen(app, key)
            if screen is None:
                continue
            app.push(screen)
            render(name)
            app.pop()

        app.replace_root(HomeScreen(app))
        app.push(HelpScreen(app))
        render("14-help")
        app.pop()

        from cinder.screens.recovery import RecoveryScreen
        app.push(RecoveryScreen(app))
        render("15-recovery")
        app.pop()

        from cinder.screens.wifi import WifiLiveScanScreen
        app.replace_root(HomeScreen(app))
        app.push(WifiLiveScanScreen(app))
        render("19-wifi-live-scan")
        app.pop()

        from cinder.screens.evilportal import EvilPortalScreen
        app.replace_root(HomeScreen(app))
        app.push(EvilPortalScreen(app))
        render("20-evil-portal")
        app.pop()

        from cinder.hardware import recon as recon_hw
        from cinder.screens.recon import ReconScreen
        scanner = recon_hw.ManagedReconScanner("wlan1")
        now = time.time()
        for bssid, ssid, channel, frequency, dbm, security in (
            ("02:11:22:33:44:55", "FIELD-LAB", "6", 2437, -42, "WPA2"),
            ("02:aa:bb:cc:dd:ee", "cinder-demo", "36", 5180, -61, "open"),
            ("02:de:ad:be:ef:01", "guest-open", "1", 2412, -74, "open"),
        ):
            scanner._ingest({
                "kind": "beacon", "bssid": bssid, "client": None, "ssid": ssid,
                "channel": channel, "frequency": frequency, "dbm": dbm,
                "security": security, "ts": now,
            })
        scanner._history.extend([
            {"ts": int(now) - 4 + i, "pps": 3, "probe_pps": 0, "aps": 3,
             "clients": 0, "packets": 3 * (i + 1), "probes": 0, "cpu": 0.2}
            for i in range(5)
        ])
        scanner.revision = 1
        app.recon_scanner = scanner
        app.replace_root(HomeScreen(app))
        recon_screen = ReconScreen(app)
        recon_screen.metric_index = 1
        app.push(recon_screen)
        render("23-recon-managed")
        app.pop()
        app.recon_scanner = None

        from cinder.screens.wifiops import WifiOpsScreen
        app.replace_root(HomeScreen(app))
        app.push(WifiOpsScreen(app))
        render("24-wifi-ops")
        app.pop()

        from cinder.screens.system_screen import UpdatesScreen
        app.push(UpdatesScreen(app))
        render("18-updates")
        app.pop()

        output = OutputScreen(app, "Run: system-report", "Payloads / Run")
        output.set_lines([
            "# System report v1.0.0 (passive)",
            "$ python3 -u main.py",
            "[12:00:01] collecting read-only system facts",
            "@@PROGRESS 10 host",
            "[12:00:01] host      cardputerzero",
            "[12:00:01] kernel    6.18.39+rpt-rpi-v8",
            "[12:00:01] machine   aarch64",
            "[12:00:02] memory    291 MiB available / 476 MiB total",
            "[12:00:02] thermal   41.2 C",
            "+ report saved to /var/lib/cinder/payload-data/system-report",
            "# exit 0",
        ])
        output.status = "done"
        output.right_hint = "13/13"
        app.push(output)
        render("16-payload-output")
        app.pop()

        dialog = DialogScreen(
            app, "Confirm active action",
            "Send ICMP echo requests to 192.168.1.1.\nTarget: 192.168.1.1\n"
            "Scope: 192.168.1.1 is inside 192.168.0.0/16\n"
            "This sends traffic or changes hardware state.",
            "Run", lambda: None, danger=True,
        )
        app.push(dialog)
        dialog.choice = 1
        render("17-active-confirm")
        app.pop()

        from cinder.screens.settings import ThemePickerScreen
        app.settings.theme = "pager-amber"
        app.reload_theme()
        app.replace_root(HomeScreen(app))
        render("21-home-amber")
        app.push(ThemePickerScreen(app))
        render("22-themes")
        app.pop()
        app.settings.theme = "cinder-default"
        app.reload_theme()

        # ONSLAUGHT: animated login-storm cockpit (running + breached).
        from cinder.screens.onslaught import OnslaughtScreen

        class _OnslaughtPreview:
            def __init__(self, snapshot):
                self._snapshot = snapshot
                self.running = bool(snapshot.get("running"))

            def snapshot(self):
                return dict(self._snapshot)

            def stop(self):
                self.running = False

        def _onslaught_snapshot(**overrides):
            snapshot = {
                "state": "running", "running": True, "stage": "storming",
                "error": "", "target": "http://10.20.30.14/login",
                "target_host": "10.20.30.14",
                "username_field": ["admin", "root", "user"],
                "password_label": "built-in (70)", "success_keyword": "",
                "form": "http://10.20.30.14/login", "attempts": 128,
                "total": 350, "progress": 128 / 350, "rate": 3.4,
                "elapsed": 37.6, "pages": 130, "current_user": "admin",
                "current_pass": "Pr0tect!99", "last_user": "root",
                "last_pass": "toor", "found": False, "found_user": "",
                "found_pass": "", "status_code": 200, "response_size": 1820,
                "last_note": "HTTP 200 · 1820B", "result_path": "",
                "recent_times": [], "logs": ["+ baseline HTTP 200 · 1820B"],
            }
            snapshot.update(overrides)
            return snapshot

        app.replace_root(HomeScreen(app))
        onslaught_screen = OnslaughtScreen(app)
        app.push(onslaught_screen)
        clock = 50.0
        onslaught_screen.session = _OnslaughtPreview(_onslaught_snapshot())
        app.onslaught_session = onslaught_screen.session
        for _ in range(34):
            onslaught_screen.on_tick(clock)
            clock += 0.12
        render("41-onslaught-running")
        onslaught_screen.session = _OnslaughtPreview(_onslaught_snapshot(
            state="breached", stage="breached", running=False, found=True,
            found_user="admin", found_pass="Pr0tect!99", attempts=184,
            progress=1.0, rate=3.1,
            result_path="/var/lib/cinder/loot/onslaught/"
                        "breach-20261220-124501.json",
            status_code=200, response_size=3480,
            last_note="HTTP 200 · 3480B", last_user="admin",
            last_pass="Pr0tect!99"))
        app.onslaught_session = onslaught_screen.session
        for _ in range(24):
            onslaught_screen.on_tick(clock)
            clock += 0.12
        render("42-onslaught-breach")
        onslaught_screen.session = None
        app.onslaught_session = None
        app.pop()

        app.shutdown()

    for path in written:
        try:
            print(path.relative_to(ROOT))
        except ValueError:
            print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
