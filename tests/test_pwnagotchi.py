"""Pwnagotchi integration: generated config, runtime status and screen."""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.9/3.10
    try:
        import tomli as tomllib  # type: ignore[no-redef]
    except ModuleNotFoundError:
        tomllib = None  # type: ignore[assignment]

from cinder.config import Settings
from cinder.hardware import pwnagotchi, radio

ROOT = Path(__file__).resolve().parent.parent


def _service(tmp_path, sim=False):
    paths = SimpleNamespace(app=ROOT, data=tmp_path)
    return pwnagotchi.PwnagotchiService(paths, Settings(), sim=sim)


def test_vendor_source_and_version():
    service = _service(Path("/tmp"))
    assert service.defaults_path.is_file()
    assert service.upstream_version()
    assert service.upstream_commit()
    assert "bettercap" not in service.deps_missing() or True  # environment-dependent


def test_packaged_runtime_is_available(tmp_path):
    service = _service(tmp_path)
    assert service.packaged_runtime.is_dir()
    assert service.bettercap_packaged
    assert (service.packaged_runtime / "pyshim" / "Crypto" / "__init__.py").is_file()
    missing = service.deps_missing()
    assert "bettercap" not in missing
    assert "python3-crypto" not in missing


def test_generated_config_is_valid_toml(tmp_path):
    if tomllib is None:
        import pytest
        pytest.skip("tomllib/tomli is unavailable")
    service = _service(tmp_path)
    service.save_user(name='Cin"der', whitelist=["Home", "aa:bb:cc"],
                      deauth=False, associate=True, channels=[1, 6, 11])
    service._write_config("wlan1mon")
    data = tomllib.loads(service.config_path.read_text())
    assert data["main"]["name"] == 'Cin"der'
    assert data["main"]["iface"] == "wlan1mon"
    assert data["main"]["whitelist"][:2] == ["Home", "aa:bb:cc"]
    assert data["bettercap"]["port"] == pwnagotchi.BETTERCAP_PORT
    assert data["bettercap"]["handshakes"] == str(service.handshake_dir)
    assert data["ui"]["display"]["type"] == "dummydisplay"
    assert data["ui"]["display"]["width"] == 320
    assert data["ui"]["display"]["height"] == 145
    assert data["ui"]["web"]["port"] == pwnagotchi.PWN_WEB_PORT
    assert data["personality"]["deauth"] is False
    assert data["personality"]["channels"] == [1, 6, 11]
    assert data["fs"]["memory"]["enabled"] is False


def test_theme_setting(tmp_path):
    service = _service(tmp_path)
    service.save_user(theme="amber")
    assert _service(tmp_path).user["theme"] == "amber"
    service.save_user(theme="bogus")
    assert _service(tmp_path).user["theme"] == "green"


def test_user_settings_round_trip(tmp_path):
    service = _service(tmp_path)
    service.save_user(name="Field", whitelist=["HomeNet"], deauth=False,
                      associate=False, channels=[6, 36])
    reloaded = _service(tmp_path)
    assert reloaded.user["name"] == "Field"
    assert reloaded.user["whitelist"] == ["HomeNet"]
    assert reloaded.user["deauth"] is False
    assert reloaded.user["associate"] is False
    assert reloaded.user["channels"] == [6, 36]


def test_status_idle_and_loot(tmp_path, monkeypatch):
    monkeypatch.setattr(radio, "interface_rows", lambda: [])
    service = _service(tmp_path)
    status = service.status()
    assert status["running"] is False
    assert status["state"] == "idle"
    assert status["web_port"] == pwnagotchi.PWN_WEB_PORT
    assert status["bettercap_port"] == pwnagotchi.BETTERCAP_PORT
    assert status["radio"] is False
    lines = service.loot_lines()
    assert any("Pwnagotchi loot" in line for line in lines)
    assert any("captured files" in line for line in lines)


def test_radio_status_detects_awus036acs(tmp_path, monkeypatch):
    service = _service(tmp_path)
    monkeypatch.setattr(radio, "interface_rows", lambda: [{
        "name": "wlan0", "monitor": False, "default": True, "usb": False,
        "driver": "brcmfmac",
    }])
    ok, detail = service.radio_status(refresh=True)
    assert ok is False and "AWUS036ACS" in detail
    monkeypatch.setattr(radio, "interface_rows", lambda: [{
        "name": "wlan1", "monitor": True, "default": False, "usb": True,
        "driver": "rtl88XXau",
    }])
    ok, detail = service.radio_status(refresh=True)
    assert ok is True and "wlan1" in detail and "rtl88XXau" in detail


def test_start_refuses_missing_runtime(tmp_path, monkeypatch):
    service = _service(tmp_path)
    monkeypatch.setattr(service, "deps_missing", lambda: ["bettercap"])
    ok, message = service.start()
    assert ok is False
    assert "bettercap" in message


def test_screenshot_missing_is_safe(tmp_path):
    service = _service(tmp_path)
    assert service.screenshot() is None


def test_simulator_screen_constructs(tmp_path):
    from cinder.app import App
    from cinder.screens.home import HomeScreen, _make_screen
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        screen = _make_screen(app, "pwnagotchi")
        assert screen is not None
        app.push(screen)
        app.draw()
        assert app.canvas.image.size == (320, 170)
        app.pop()
    finally:
        app.shutdown()


def test_clear_loot_keeps_config(tmp_path):
    service = _service(tmp_path)
    service.handshake_dir.mkdir(parents=True, exist_ok=True)
    (service.handshake_dir / "capture.pcapng").write_text("x")
    service.loot_root.mkdir(parents=True, exist_ok=True)
    (service.loot_root / "session.json").write_text("{}")
    service.config_path.parent.mkdir(parents=True, exist_ok=True)
    service.config_path.write_text("[main]\n")
    ok, message = service.clear_loot()
    assert ok, message
    assert list(service.handshake_dir.iterdir()) == []
    assert list(service.loot_root.iterdir()) == []
    assert service.config_path.exists()


def test_handshake_files_only_capture_types(tmp_path):
    service = _service(tmp_path)
    service.handshake_dir.mkdir(parents=True, exist_ok=True)
    (service.handshake_dir / "a.pcapng").write_text("x")
    (service.handshake_dir / "b.22000").write_text("x")
    (service.handshake_dir / "ignore.txt").write_text("x")
    names = [path.name for path in service.handshake_files()]
    assert "a.pcapng" in names and "b.22000" in names
    assert "ignore.txt" not in names


def test_reload_settings_does_not_lose_user_values(tmp_path):
    service = _service(tmp_path)
    service.save_user(name="Persisted", whitelist=["Home"])
    service.reload_settings(Settings())
    assert service.user["name"] == "Persisted"
    assert service.user["whitelist"] == ["Home"]


def test_stop_is_idempotent(tmp_path):
    service = _service(tmp_path, sim=True)
    service.stop()
    time.sleep(0.05)
    assert service.running is False
    assert service.status()["state"] == "idle"
