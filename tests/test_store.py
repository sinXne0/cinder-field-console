"""Native Store catalog parsing tests."""

from __future__ import annotations

from cinder.hardware import store


def test_normalize_catalog_keeps_installed_state():
    rows = store.normalize_apps({
        "apps": [
            {"id": "a", "title": "App A", "package": "a", "version": "1.0",
             "installed": "1.0", "size": 2048},
            {"id": "b", "title": "", "package": "b", "summary": "B"},
            {"title": "missing id"},
        ]
    })
    assert len(rows) == 2
    assert rows[0]["title"] == "App A"
    assert rows[0]["installed"] == "1.0"
    assert rows[1]["title"] == "b"


def test_size_and_detail_text():
    assert store.size_text(2048) == "2 KiB"
    assert store.size_text(2 * 1024 * 1024) == "2.0 MiB"
    app = {"title": "X", "version": "1", "installed": "1",
           "update": True, "size": 1024}
    detail = store.app_detail(app)
    assert "installed 1" in detail
    assert "update" in detail
    assert "1 KiB" in detail


def test_sim_catalog_has_expected_fields():
    apps = store.sim_catalog()
    assert apps
    for app in apps:
        assert app["id"]
        assert app["title"]
        assert app["package"]


def test_launch_app_store_in_simulator():
    from cinder.screens.store import launch_app_store

    class FakeApp:
        sim = True

        def __init__(self):
            self.messages = []

        def toast(self, text):
            self.messages.append(text)

    app = FakeApp()
    assert launch_app_store(app) is True
    assert "App Store" in app.messages[-1]


def test_ensure_passwordless_sudo_installs_dropin(tmp_path, monkeypatch):
    from cinder.hardware import appstore

    target = tmp_path / "sudoers.d" / "zz-cinder-kali-nopasswd"
    legacy = tmp_path / "kali-user"
    legacy.write_text("kali ALL=(ALL) NOPASSWD: ALL\n", encoding="utf-8")
    legacy.chmod(0o644)
    monkeypatch.setattr(appstore, "SUDOERS_PATH", target)
    monkeypatch.setattr(appstore, "LEGACY_SUDOERS", (legacy,))
    monkeypatch.setattr(appstore.os, "geteuid", lambda: 0)
    monkeypatch.setattr(appstore.shutil, "which", lambda name: None)
    assert appstore.ensure_passwordless_sudo() is True
    assert target.read_text() == appstore.SUDOERS_TEXT
    assert (target.stat().st_mode & 0o777) == 0o440
    assert (legacy.stat().st_mode & 0o777) == 0o440
    assert appstore.ensure_passwordless_sudo() is True
    monkeypatch.setattr(appstore.os, "geteuid", lambda: 1000)
    assert appstore.ensure_passwordless_sudo() is False


def test_launch_app_store_ensures_passwordless_sudo(tmp_path, monkeypatch):
    from cinder.hardware import appstore
    from cinder.screens import store as store_screen

    binary = tmp_path / "M5CardputerZero-AppStore"
    binary.write_text("")
    calls = []
    monkeypatch.setattr(store_screen, "APPSTORE", binary)
    monkeypatch.setattr(appstore, "ensure_passwordless_sudo",
                        lambda: calls.append("sudoers") or True)

    class FakeApp:
        sim = False
        toast_text = ""

        def __init__(self):
            self.launched = []

        def toast(self, text):
            self.toast_text = text

        def launch_fullscreen(self, argv, name="", cwd=None):
            self.launched.append((argv, name))
            return True

    app = FakeApp()
    assert store_screen.launch_app_store(app) is True
    assert calls == ["sudoers"]
    assert app.launched[0][0] == [str(binary)]
