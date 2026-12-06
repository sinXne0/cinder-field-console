"""KTOX native app: key mapping, frame composition, shims and App shortcut."""

from __future__ import annotations

import json
import socket

from PIL import Image

from cinder import ktox_app
from cinder.hardware import ktox
from cinder.hardware.ktox import Install
from cinder.input.keys import KeyEvent


def test_map_key_and_send_button(tmp_path):
    assert ktox_app.map_key(KeyEvent("up")) == "UP"
    assert ktox_app.map_key(KeyEvent("down")) == "DOWN"
    assert ktox_app.map_key(KeyEvent("enter")) == "OK"
    assert ktox_app.map_key(KeyEvent("esc")) == "KEY1"
    assert ktox_app.map_key(KeyEvent("z")) == "LEFT"
    assert ktox_app.map_key(KeyEvent("c")) == "RIGHT"
    assert ktox_app.map_key(KeyEvent("q", ctrl=True)) == ""
    assert ktox_app.map_key(KeyEvent("z", shift=True)) == ""

    path = tmp_path / "input.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    server.bind(str(path))
    try:
        assert ktox_app.send_button("UP", path)
        press = json.loads(server.recv(4096))
        release = json.loads(server.recv(4096))
        assert press["button"] == "UP" and press["state"] == "press"
        assert release["button"] == "UP" and release["state"] == "release"
    finally:
        server.close()


def test_build_canvas_and_shims(tmp_path):
    install = Install(root=tmp_path, version="1.0")
    frame = Image.new("RGB", (128, 128), (20, 0, 0))
    canvas = ktox_app.build_canvas(frame, install, "running", 6.0)
    assert canvas.size == (320, 170)
    empty = ktox_app.build_canvas(None, install, "waiting", 0.0, "error")
    assert empty.size == (320, 170)
    assert empty.getpixel((10, 80)) != (7, 10, 11)

    shim = ktox_app.write_shims(tmp_path / "shim", install.root)
    assert (shim / "RPi" / "GPIO.py").is_file()
    assert (shim / "LCD_1in44.py").is_file()
    assert (shim / "LCD_Config.py").is_file()
    assert (shim / "sitecustomize.py").is_file()
    assert "sys.modules" in (shim / "sitecustomize.py").read_text(encoding="utf-8")
    text = (shim / "rj_input.py").read_text(encoding="utf-8")
    assert "get_virtual_button" in text


def test_snapshot_mode(tmp_path):
    install = Install(root=tmp_path)
    output = tmp_path / "snapshot.png"
    assert ktox_app._snapshot(install, output, tmp_path / "missing.jpg") == 0
    with Image.open(output) as image:
        assert image.size == (320, 170)


def test_install_app_shortcut(tmp_path, monkeypatch):
    launcher = tmp_path / "bin" / "ktox-app"
    desktop_root = tmp_path / "APPLaunch" / "applications"
    desktop_root.parent.mkdir(parents=True)
    monkeypatch.setattr(ktox, "APP_LAUNCHER", launcher)
    monkeypatch.setattr(ktox, "APP_DESKTOP_DIRS",
                        (desktop_root, tmp_path / "applications"))
    ok, message = ktox.install_app_shortcut()
    assert ok, message
    assert launcher.is_file()
    assert "cinder.ktox_app" in launcher.read_text(encoding="utf-8")
    desktop = desktop_root / "ktox.desktop"
    text = desktop.read_text(encoding="utf-8")
    assert "Name=KTOX" in text
    assert f"Exec={launcher}" in text
    assert "Categories=Network;Security;" in text


def test_install_panel_and_job(tmp_path, monkeypatch):
    monkeypatch.setattr(ktox_app, "INSTALL_LOG", tmp_path / "install.log")
    job = ktox_app.InstallJob()
    job.log("download")
    job.progress(0.5, "half")
    assert job.progress_value == 0.5
    assert "download" in job.lines
    offer = ktox_app.build_install_canvas(None)
    assert offer.size == (320, 170)
    progress = ktox_app.build_install_canvas(job)
    assert progress.size == (320, 170)
    job.done = True
    job.result = False
    job.error = "failed"
    failed = ktox_app.build_install_canvas(job, job.error)
    assert failed.size == (320, 170)


def test_ensure_app_entry(tmp_path, monkeypatch):
    launcher = tmp_path / "bin" / "ktox-app"
    desktop_root = tmp_path / "APPLaunch" / "applications"
    desktop_root.parent.mkdir(parents=True)
    monkeypatch.setattr(ktox, "APP_LAUNCHER", launcher)
    monkeypatch.setattr(ktox, "APP_DESKTOP_DIRS",
                        (desktop_root, tmp_path / "applications"))
    assert ktox.ensure_app_entry()
    assert launcher.is_file()
    assert (desktop_root / "ktox.desktop").is_file()


def test_stop_process_kills_the_process_group():
    import subprocess
    import sys

    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        start_new_session=True,
    )
    ktox_app._stop_process(proc)
    assert proc.poll() is not None


def test_run_exits_on_ctrl_q(tmp_path, monkeypatch):
    import cinder.input.evdev_source as evdev
    import cinder.ui.canvas as canvas
    from cinder.input.keys import KeyEvent as Event

    class FakeKeyboard:
        available = True

        def __init__(self):
            self.events = [Event("q", ctrl=True)]

        def poll(self, timeout=0.1):
            return [self.events.pop(0)] if self.events else []

        def close(self):
            pass

    class FakeDisplay:
        def __init__(self, sim=False):
            self.closed = False

        def present(self, frame):
            pass

        def close(self):
            self.closed = True

    monkeypatch.setattr(evdev, "EvdevKeyboard", FakeKeyboard)
    monkeypatch.setattr(canvas, "Display", FakeDisplay)
    # The real watchdog sleeps then calls os._exit(0); never arm it in tests.
    monkeypatch.setattr(ktox_app, "_force_exit_later", lambda *a, **k: None)
    assert ktox_app._run(None, True, tmp_path / "frame.jpg",
                         tmp_path / "input.sock") == 0
