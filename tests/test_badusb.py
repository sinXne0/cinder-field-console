"""BadUSB DuckyScript parsing, storage and payload-module integration."""

from __future__ import annotations

from pathlib import Path

from cinder.app import App
from cinder.hardware import badusb, ducky_upload
from cinder.jobs import Job
from cinder.screens.badusb import BadUSBCategoryScreen, BadUSBScreen
from cinder.screens.home import HomeScreen
from cinder.screens.payloads import PayloadsScreen


def test_ducky_key_mapping_and_combo():
    assert badusb.ASCII_MAP["b"] == (0x00, 0x05)
    assert badusb.ASCII_MAP["."] == (0x00, 0x37)
    assert badusb.parse_combo(["CTRL", "ALT", "t"]) == (0x05, 0x17)
    assert badusb.parse_combo(["GUI", "r"]) == (0x08, 0x15)
    assert badusb.parse_combo(["ENTER"]) == (0, 0x28)
    assert badusb.parse_combo(["NOT-A-KEY"]) is None


def test_script_dirs_and_examples(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        user = badusb.script_dir(app.paths)
        assert user.is_dir()
        assert "badusb" in str(user)
        rows = badusb.script_entries(app.paths)
        names = {path.name for path, builtin, _category in rows if builtin}
        assert "01-windows-notepad.duck" in names
        assert "02-linux-terminal.duck" in names
        assert "win-monalisa.duck" in names
        assert "linux-kde-wallpaper.duck" in names
        assert "mac-talk.duck" in names
        categories = dict(badusb.script_categories(app.paths))
        assert categories["windows"] >= 3
        assert categories["linux"] >= 2
        assert categories["macos"] >= 3
        assert categories["prank"] >= 2
        assert badusb.copy_examples(app.paths) == len(names)
        assert len(badusb.script_files(app.paths)) >= len(names)
    finally:
        app.shutdown()


def test_script_entries_survive_a_vanished_file(tmp_path, monkeypatch):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        rows = badusb.script_entries(app.paths)
        target = next(path for path, builtin, _ in rows if builtin)
        real_is_file = Path.is_file

        def flaky(path, *args, **kwargs):
            if path == target:
                raise FileNotFoundError(path)
            return real_is_file(path, *args, **kwargs)

        monkeypatch.setattr(Path, "is_file", flaky)
        names = {path.name for path, builtin, _ in badusb.script_entries(app.paths)
                 if builtin}
        assert target.name not in names
        assert names
    finally:
        app.shutdown()


def test_ducky_upload_name_and_size_validation(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        assert ducky_upload.validate_name("my-script.duck") == "my-script.duck"
        assert ducky_upload.validate_name("../../evil.duck") == "evil.duck"
        assert ducky_upload.validate_name("evil.sh") is None
        ok, message = ducky_upload.save_script(app.paths, "uploaded.duck",
                                               "STRING hello\nENTER\n",
                                               category="windows")
        assert ok and "Windows" in message
        saved = badusb.script_dir(app.paths) / "windows" / "uploaded.duck"
        assert saved.read_text(encoding="utf-8").startswith("STRING")
        assert any(path.name == "uploaded.duck" and category == "windows"
                   for path, _builtin, category in badusb.script_entries(app.paths))
        assert not ducky_upload.save_script(app.paths, "bad.duck", "x",
                                            category="../../etc")[0]
        too_big = "x" * (ducky_upload.MAX_BYTES + 1)
        assert not ducky_upload.save_script(app.paths, "big.duck", too_big)[0]
    finally:
        app.shutdown()


def test_webhook_is_device_local_and_validated(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        good = "https://discord.com/api/webhooks/123456789/abcdef"
        assert ducky_upload.validate_webhook(good) == good
        assert ducky_upload.validate_webhook("https://example.com/hook") is None
        ok, _message = ducky_upload.set_webhook(app.paths, good)
        assert ok
        assert ducky_upload.get_webhook(app.paths) == good
        assert ducky_upload.webhook_file(app.paths).stat().st_mode & 0o777 == 0o600
        assert ducky_upload.mask_webhook(good).endswith("cdef")
        assert ducky_upload.set_webhook(app.paths, "not-a-url")[0] is False
    finally:
        app.shutdown()


def test_all_builtin_ducky_scripts_parse_in_dry_run(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        for path, builtin in badusb.script_files(app.paths):
            if not builtin:
                continue
            job = Job(path.name, lambda _job: None)
            assert badusb.run_script(path, app.paths, job, dry_run=True) == 0, path
    finally:
        app.shutdown()


def test_dry_run_parses_without_hid(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        script = tmp_path / "demo.duck"
        script.write_text(
            "REM test\n"
            "DEFAULT_DELAY 1\n"
            "DELAY 1\n"
            "STRING hello.\n"
            "CTRL ALT t\n"
            "REPEAT 2\n",
            encoding="utf-8",
        )
        job = Job("duck", lambda _job: None)
        assert badusb.run_script(script, app.paths, job, dry_run=True) == 0
        text = "\n".join(job.lines)
        assert "STRING 'hello.'" in text
        assert "KEY CTRL+ALT+t" in text
        assert "DuckyScript finished" in text
        assert "CircuitPython is not used" in text
        logs = list((app.paths.data / "loot" / "ducky").glob("*-demo.log"))
        assert logs
        assert "KEY CTRL+ALT+t" in logs[0].read_text(encoding="utf-8")
    finally:
        app.shutdown()


def test_payloads_screen_exposes_badusb(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        screen = PayloadsScreen(app)
        app.push(screen)
        labels = [item.label for item in screen.all_items]
        assert "Payload Hub" in labels
        badusb = next(item for item in screen.all_items
                      if item.label == "BadUSB / Ducky scripts")
        screen.on_activate(badusb)
        assert isinstance(app.screen, BadUSBScreen)
        assert any(item.label == "HID gadget" for item in app.screen.all_items)
        category = next(item for item in app.screen.all_items
                        if item.label == "Windows")
        app.screen.on_activate(category)
        assert isinstance(app.screen, BadUSBCategoryScreen)
        assert any("win" in item.label.lower() for item in app.screen.all_items)
    finally:
        app.shutdown()
