"""Packaging and OS-tuning guardrails."""

from __future__ import annotations

import os
from pathlib import Path

from cinder.config import Settings

ROOT = Path(__file__).resolve().parent.parent


def test_tune_script_is_executable():
    path = ROOT / "packaging" / "tune.sh"
    assert path.is_file()
    assert os.access(path, os.X_OK)


def test_service_does_not_disable_bytecode():
    text = (ROOT / "packaging" / "cinder.service").read_text(encoding="utf-8")
    assert "PYTHONDONTWRITEBYTECODE" not in text


def test_default_log_retention_is_capped():
    assert Settings().log_retention_days == 14


def test_tuning_does_not_change_cpu_governors():
    text = (ROOT / "packaging" / "tune.sh").read_text(encoding="utf-8")
    assert "scaling_governor" not in text
    assert "cpufreq" not in text


def test_post_update_script_is_executable():
    path = ROOT / "packaging" / "post-update.sh"
    assert path.is_file()
    assert os.access(path, os.X_OK)


def test_wifi_driver_prefers_88xxau():
    modprobe = (ROOT / "packaging" / "modprobe.d" / "cinder-rtw88.conf").read_text(
        encoding="utf-8")
    modules = (ROOT / "packaging" / "modules-load.d" / "cinder-rtw88.conf").read_text(
        encoding="utf-8")
    assert "blacklist rtw88_8821au" in modprobe
    assert "blacklist 88XXau" not in modprobe
    assert "88XXau" in modules


def test_kali_desktop_setup_is_packaged():
    script = ROOT / "packaging" / "kali-desktop.sh"
    service = ROOT / "packaging" / "kali-desktop.service"
    assert script.is_file()
    assert os.access(script, os.X_OK)
    assert service.is_file()
    text = service.read_text(encoding="utf-8")
    assert "User=kali" in text
    assert "WLR_BACKENDS=headless" in text
    assert "startxfce4 --wayland" in text


def test_update_refreshes_kali_desktop_and_bootstraps_it():
    service = (ROOT / "packaging" / "cinder.service").read_text(encoding="utf-8")
    post_update = (ROOT / "packaging" / "post-update.sh").read_text(encoding="utf-8")
    updater = (ROOT / "cinder" / "hardware" / "update.py").read_text(encoding="utf-8")
    assert "kali-desktop.sh" in service
    assert "kali-desktop.service" in post_update
    assert "kali-desktop.sh" in post_update
    assert "kali-desktop.service" in updater
    assert "kali-desktop.sh" in updater
