"""Settings loading: malformed data and password migration."""

from __future__ import annotations

import json
from types import SimpleNamespace

from cinder.config import Settings, load_settings


def _paths(tmp_path):
    return SimpleNamespace(settings=tmp_path / "settings.json")


def test_non_object_settings_falls_back_to_defaults(tmp_path):
    paths = _paths(tmp_path)
    paths.settings.write_text("[1, 2, 3]")
    settings = load_settings(paths)
    assert isinstance(settings, Settings)
    assert settings.webui_port == 8081


def test_password_hash_without_flag_stays_protected(tmp_path):
    paths = _paths(tmp_path)
    paths.settings.write_text(json.dumps({"webui_password_hash": "pbkdf2$x"}))
    assert load_settings(paths).webui_passwordless is False


def test_bad_types_are_coerced_to_safe_defaults(tmp_path):
    paths = _paths(tmp_path)
    paths.settings.write_text(json.dumps({
        "webui_passwordless": "false",
        "webui_port": "not-a-port",
        "scope_allow": "192.168.1.0/24",
        "display_invert": "true",
        "payload_memory_mb": 999999,
    }))
    settings = load_settings(paths)
    assert settings.webui_passwordless is False
    assert settings.webui_port == 8081
    assert settings.scope_allow == Settings().scope_allow
    assert settings.display_invert is True
    assert settings.payload_memory_mb == 2048


def test_gps_source_is_validated(tmp_path):
    paths = _paths(tmp_path)
    paths.settings.write_text(json.dumps({"gps_source": "satellite"}))
    assert load_settings(paths).gps_source == "auto"
    paths.settings.write_text(json.dumps({"gps_source": "dongle"}))
    assert load_settings(paths).gps_source == "dongle"
    paths.settings.write_text(json.dumps({"gps_source": "cap"}))
    assert load_settings(paths).gps_source == "cap"
