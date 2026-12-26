"""First-boot setup wizard helpers and page rendering."""

from __future__ import annotations

import base64
import importlib.util
import json
import stat
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load_setup():
    spec = importlib.util.spec_from_file_location(
        "cinder_setup", ROOT / "packaging" / "cinder-setup.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def setup():
    return _load_setup()


def test_password_hash_matches_webui(setup):
    from cinder.webui import verify_password

    stored = setup.hash_password("s3cret-pass")
    assert stored.startswith("pbkdf2_sha256$210000$")
    assert verify_password("s3cret-pass", stored) is True
    assert verify_password("wrong", stored) is False


def test_write_settings_preserves_existing(tmp_path, setup, monkeypatch):
    target = tmp_path / "settings.json"
    target.write_text(json.dumps({"theme": "pager-amber", "first_run": True}))
    monkeypatch.setattr(setup, "SETTINGS", target)
    message = setup.write_settings({"privacy_blur": True, "first_run": False})
    data = json.loads(target.read_text())
    assert data["theme"] == "pager-amber"
    assert data["privacy_blur"] is True
    assert data["first_run"] is False
    assert "Saved" in message
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_ssh_key_validation(setup):
    blob = base64.b64encode(b"x" * 32).decode("ascii")
    key = f"ssh-ed25519 {blob} operator@example"
    assert setup.normalise_ssh_key(key) == key
    assert setup.normalise_ssh_key(f"  {key}\n") == key
    assert setup.normalise_ssh_key("not-a-key") == ""
    assert setup.normalise_ssh_key("ssh-rsa !!!") == ""


def test_timezone_validation(setup, monkeypatch):
    monkeypatch.setattr(setup, "_TZ_CACHE", ["Etc/UTC", "Europe/London"])
    assert setup.valid_timezone("Europe/London") is True
    assert setup.valid_timezone("") is True
    assert setup.valid_timezone("Mars/Olympus") is False


def test_update_check_reports_newer_release(setup, monkeypatch):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b'{"version": "0.41.0"}'

    monkeypatch.setattr(setup, "local_version", lambda: "0.40.0")
    monkeypatch.setattr(setup.urllib.request, "urlopen",
                        lambda *args, **kwargs: Response())
    message = setup.check_update()
    assert "Update available: 0.41.0" in message
    assert "0.40.0" in message


def test_provision_rejects_bad_wifi_details(setup):
    ok, message, details = setup.provision("wlan0", "", "", "cinder")
    assert ok is False
    assert "SSID" in message
    assert details == []
    ok, message, _ = setup.provision("wlan0", "network", "short", "cinder")
    assert ok is False
    assert "password" in message.lower()


def test_apply_preferences_maps_privacy_defaults(setup, monkeypatch):
    captured = {}

    def fake_settings(updates):
        captured.update(updates)
        return "saved"

    monkeypatch.setattr(setup, "write_settings", fake_settings)
    monkeypatch.setattr(setup, "set_timezone", lambda value: "tz")
    monkeypatch.setattr(setup, "restart_cinder", lambda: "restarted")
    details = setup.apply_preferences(
        timezone="Europe/London", webui_password="", ssh_key="",
        privacy=True, hostnames=False, auto_webui=True,
        webui_autostart=True, update_check=False)
    assert captured["first_run"] is False
    assert captured["privacy_blur"] is True
    assert captured["privacy_hostnames"] is False
    assert captured["privacy_auto_webui"] is True
    assert captured["webui_autostart"] is True
    # Blank password keeps the default admin protection on first boot.
    assert captured["webui_passwordless"] is False
    assert captured["webui_password_hash"] == ""
    assert "saved" in details
    assert "restarted" in details


def test_render_page_shows_join_details_and_options(setup):
    body = setup.render_page(values={
        "ssid": "lab", "hostname": "cinder", "timezone": "Etc/UTC",
        "privacy": True, "hostnames": True, "auto_webui": True,
        "update_check": True, "options": "",
    })
    assert "Cinder-Setup" in body
    assert setup.AP_PSK in body
    assert 'name="token"' in body
    assert "http://192.168.4.1" in body
    assert 'name="privacy"' in body
    assert 'name="webui_password"' in body
    assert 'name="ssh_key"' in body


def test_apply_preferences_password_enables_protection(setup, monkeypatch):
    captured = {}

    def fake_settings(updates):
        captured.update(updates)
        return "saved"

    monkeypatch.setattr(setup, "write_settings", fake_settings)
    monkeypatch.setattr(setup, "set_timezone", lambda value: "tz")
    monkeypatch.setattr(setup, "restart_cinder", lambda: "restarted")
    setup.apply_preferences(
        timezone="UTC", webui_password="hunter2", ssh_key="",
        privacy=False, hostnames=True, auto_webui=True,
        webui_autostart=False, update_check=False)
    assert captured["webui_passwordless"] is False
    assert captured["webui_password_hash"]
