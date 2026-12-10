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


def test_service_keeps_the_console_and_recovers():
    text = (ROOT / "packaging" / "cinder.service").read_text(encoding="utf-8")
    boot = (ROOT / "packaging" / "cinder-boot.service").read_text(encoding="utf-8")
    journal = (ROOT / "packaging" / "journald" / "cinder.conf").read_text(
        encoding="utf-8")
    script = ROOT / "bin" / "claim-console"
    assert "ExecStartPre=-/opt/cinder/bin/claim-console" in text
    assert "Restart=always" in text
    assert "StartLimitIntervalSec=0" in text
    assert "ConditionPathExists=/dev/fb0" not in text
    assert "ConditionPathExists=/dev/fb0" not in boot
    assert "Storage=persistent" in journal
    assert script.is_file()
    assert os.access(script, os.X_OK)
    body = script.read_text(encoding="utf-8")
    assert "mask --now" in body
    assert "getty@tty1.service" in body
    assert "czctl.service" in body
    assert "cz-ui-ensure.service" in body
    assert "APPLaunch.service" in body


def test_release_manifest_uses_the_version_build_date():
    script = (ROOT / "tools" / "make-release.sh").read_text(encoding="utf-8")
    version = (ROOT / "cinder" / "version.py").read_text(encoding="utf-8")
    assert 'BUILD_DATE=' in script
    assert '"build_date": "$BUILD_DATE"' in script
    assert '"build_date": "$(date +%F)"' not in script
    assert "BUILD_DATE" in version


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


def test_first_boot_setup_is_packaged():
    script = ROOT / "packaging" / "cinder-setup.py"
    service = ROOT / "packaging" / "cinder-setup.service"
    install = (ROOT / "packaging" / "install.sh").read_text(encoding="utf-8")
    image = (ROOT / "tools" / "build-image.sh").read_text(encoding="utf-8")
    assert script.is_file()
    assert os.access(script, os.X_OK)
    assert service.is_file()
    text = service.read_text(encoding="utf-8")
    assert "Cinder first-boot Wi-Fi setup" in text
    assert "cinder-setup.service" in install
    assert "cinder-setup.service" in image
    body = script.read_text(encoding="utf-8")
    assert "Cinder-Setup" in body
    assert "192.168.4.1" in body



def test_cyd_mirror_tools_are_packaged():
    """The base image enables cinder-cyd units; their scripts must ship."""
    for name in ("cyd_mirror_server.py", "cyd_usb_server.py"):
        path = ROOT / "tools" / name
        assert path.is_file(), f"missing mirror tool: {name}"
        assert path.stat().st_mode & 0o111, f"mirror tool not executable: {name}"
