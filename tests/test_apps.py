"""Installed-app parsing and Apps/Store screens."""

from __future__ import annotations

from types import SimpleNamespace

from cinder.hardware import apps


def test_launch_credentials_drop_to_kali_without_preexec(monkeypatch):
    import cinder.app as app_module

    fake_user = SimpleNamespace(pw_name="kali", pw_uid=1000, pw_gid=1000)
    monkeypatch.setattr(app_module.os, "geteuid", lambda: 0)
    monkeypatch.setattr(app_module.pwd, "getpwnam", lambda name: fake_user)
    monkeypatch.setattr(app_module.os, "getgrouplist",
                        lambda name, gid: [1000, 4, 24])
    assert app_module._launch_credentials() == {
        "user": 1000, "group": 1000, "extra_groups": [1000, 4, 24],
    }

    monkeypatch.setattr(app_module.os, "geteuid", lambda: 1000)
    assert app_module._launch_credentials() == {}


def test_launch_credentials_without_kali_user(monkeypatch):
    import cinder.app as app_module

    def missing(name):
        raise KeyError(name)

    monkeypatch.setattr(app_module.os, "geteuid", lambda: 0)
    monkeypatch.setattr(app_module.pwd, "getpwnam", missing)
    assert app_module._launch_credentials() == {}


def test_installed_apps_parse_and_skip_hidden(tmp_path, monkeypatch):
    (tmp_path / "demo.desktop").write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Demo App\n"
        "Exec=/usr/bin/demo %U\n"
        "Icon=demo.png\n"
        "Categories=Utility;Game;\n",
        encoding="utf-8",
    )
    (tmp_path / "hidden.desktop").write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Hidden App\n"
        "Exec=/usr/bin/hidden\n"
        "NoDisplay=true\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(apps, "_roots", lambda: [tmp_path])
    rows = apps.installed_apps()
    assert [row.name for row in rows] == ["Demo App"]
    assert rows[0].category == "Utility"
    assert rows[0].exec == "/usr/bin/demo %U"
    assert "Utility" in rows[0].detail


def test_app_detail_offers_fullscreen_launch(tmp_path):
    from cinder.app import App
    from cinder.screens.apps import AppDetailScreen
    from cinder.screens.home import HomeScreen

    entry = apps.AppEntry("Planes Overhead", "/usr/bin/planes-overhead",
                          ["Lifestyle"], "", "APPLaunch", "planes.desktop")
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        screen = AppDetailScreen(app, entry)
        app.push(screen)
        labels = [item.label for item in screen.all_items]
        assert "Launch on device" in labels
        screen.on_activate(screen.all_items[0])
        assert "simulator" in app.toast_text.lower()
    finally:
        app.shutdown()


def test_apps_and_store_screens_construct(tmp_path):
    from cinder.app import App
    from cinder.screens.apps import AppsScreen, StoreScreen
    from cinder.screens.home import HomeScreen

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        for screen in (AppsScreen(app), StoreScreen(app)):
            app.push(screen)
            app.draw()
            app.pop()
    finally:
        app.shutdown()


def test_system_apps_are_not_hidden_and_planes_launch_argv(tmp_path, monkeypatch):
    launch = tmp_path / "APPLaunch"
    system = tmp_path / "system"
    launch.mkdir()
    system.mkdir()
    (launch / "raspy.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=RaspyJack\n"
        "Exec=/usr/bin/raspyjack\n", encoding="utf-8")
    (system / "planes.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Planes Overhead\n"
        "Exec=/usr/bin/planes-overhead %U\n", encoding="utf-8")
    (system / "calculator.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Calculator\n"
        "Exec=/usr/bin/calculator\n", encoding="utf-8")
    monkeypatch.setattr(apps, "_roots", lambda: [launch, system])
    names = {row.name for row in apps.installed_apps()}
    assert {"RaspyJack", "Planes Overhead"} <= names
    assert "Calculator" not in names
    entry = apps.find_app("planes")
    assert entry is not None and entry.source == "system"
    assert apps.launch_argv(entry) == ["/usr/bin/planes-overhead"]


def test_system_app_detail_can_launch(tmp_path):
    from cinder.app import App
    from cinder.screens.apps import AppDetailScreen
    from cinder.screens.home import HomeScreen

    entry = apps.AppEntry("Planes Overhead", "/usr/bin/planes-overhead %U",
                          ["Lifestyle"], "", "system", "planes.desktop")
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        screen = AppDetailScreen(app, entry)
        app.push(screen)
        launch = screen.all_items[0]
        assert launch.enabled
        screen.on_activate(launch)
        assert "simulator" in app.toast_text.lower()
    finally:
        app.shutdown()


def test_home_planes_tile_launches_directly(tmp_path, monkeypatch):
    from cinder.app import App
    from cinder.screens.home import HomeScreen

    entry = apps.AppEntry("Planes Overhead", "/usr/bin/planes-overhead",
                          ["Lifestyle"], "", "APPLaunch", "planes.desktop")
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        home = app.screen
        monkeypatch.setattr(apps, "find_app", lambda query: entry)
        home.select_key("planes")
        home.open(home.index)
        assert "simulator" in app.toast_text.lower()
        assert app.screen is home
    finally:
        app.shutdown()


def test_desktop_path_and_launch_log(tmp_path, monkeypatch):
    import sys
    import time

    (tmp_path / "planes.desktop").write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Planes Overhead\n"
        "Exec=/usr/bin/planes-overhead %U\n"
        f"Path={tmp_path}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(apps, "_roots", lambda: [tmp_path])
    entry = apps.find_app("planes")
    assert entry is not None
    assert entry.path == str(tmp_path)

    from cinder.app import App

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.sim = False
        assert app.launch_fullscreen(
            [sys.executable, "-c",
             "print('planes-boom'); raise SystemExit(3)"],
            "Planes Test", cwd=entry.path)
        deadline = time.monotonic() + 5
        text = ""
        while time.monotonic() < deadline:
            try:
                text = (app.paths.logs / "apps.log").read_text(
                    encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            if "planes-boom" in text:
                break
            time.sleep(0.05)
        assert "planes-boom" in text
        assert "Planes Test" in text
    finally:
        app.shutdown()
