"""Virtual Cardputer web UI: key mapping, mirror, password auth and settings."""

from __future__ import annotations

import http.cookiejar
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from PIL import Image

from cinder.webui import (
    FrameMirror,
    VirtualWebUI,
    _dashboard_html,
    hash_password,
    parse_key,
    verify_password,
)


def test_parse_key_letters_and_modifiers():
    event = parse_key("a")
    assert event.key == "a" and event.ch == "a"
    assert not event.shift and not event.ctrl and not event.alt

    event = parse_key("A", ["shift"])
    assert event.key == "a" and event.ch == "A" and event.shift

    event = parse_key("q", ["ctrl"])
    assert event.key == "q" and event.ctrl

    event = parse_key("x", ["ctrl", "alt"])
    assert event.ctrl and event.alt


def test_parse_key_symbols_named_and_errors():
    event = parse_key("!")
    assert event.key == "1" and event.ch == "!" and event.shift
    event = parse_key("_")
    assert event.key == "minus" and event.ch == "_" and event.shift
    assert parse_key("-").key == "minus"
    assert parse_key(" ").key == "space"
    assert parse_key("ok").key == "enter"
    assert parse_key("back").key == "esc"
    assert parse_key("up").key == "up"
    assert parse_key("f12").key == "f12"
    assert parse_key("pgdn").key == "pagedown"

    with pytest.raises(ValueError):
        parse_key("")
    with pytest.raises(ValueError):
        parse_key("not-a-key")
    with pytest.raises(ValueError):
        parse_key("a", ["meta"])
    with pytest.raises(ValueError):
        parse_key(None)


def test_frame_mirror_encodes_and_caches():
    mirror = FrameMirror()
    blank, version = mirror.png()
    assert blank.startswith(b"\x89PNG")
    assert version == 0
    assert mirror.png() == (blank, 0)

    mirror.update(Image.new("RGB", (320, 170), (10, 20, 30)))
    first, version = mirror.png()
    assert version == 1
    assert first.startswith(b"\x89PNG")
    assert mirror.png() == (first, 1)

    mirror.update(Image.new("RGB", (320, 170), (40, 50, 60)))
    second, version = mirror.png()
    assert version == 2
    assert second != first


def test_password_hash_and_default():
    stored = hash_password("hunter2")
    assert stored.startswith("pbkdf2_sha256$")
    assert verify_password("hunter2", stored)
    assert not verify_password("wrong", stored)
    assert verify_password("admin", "")
    assert not verify_password("hunter2", "")
    assert not verify_password("admin", "not-a-hash")


def _opener():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def _post_json(opener, base: str, path: str, payload: dict):
    request = urllib.request.Request(
        base + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    return opener.open(request, timeout=5)


def _login(base: str, password: str = "admin"):
    opener = _opener()
    with _post_json(opener, base, "/api/login", {"password": password}) as reply:
        return opener, json.loads(reply.read())


def test_webui_login_frame_and_keys(tmp_path):
    from cinder.app import App

    app = App(sim=True, data_dir=tmp_path / "data")
    app.settings.webui_passwordless = False
    ui = None
    try:
        app.push_initial()
        app.draw()
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        ui.start()
        assert ui.running and ui.port > 0
        app.draw()
        base = f"http://127.0.0.1:{ui.port}"

        with urllib.request.urlopen(base + "/", timeout=5) as reply:
            page = reply.read().decode("utf-8")
        assert "VIRTUAL CARDPUTER" in page
        assert "Cinder sign in" in page
        assert "Default password: admin" in page
        assert "__PASSWORD_HINT__" not in page

        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(base + "/api/status", timeout=5)
        assert excinfo.value.code == 401
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(base + "/frame.png", timeout=5)
        assert excinfo.value.code == 401
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            _login(base, "wrong")
        assert excinfo.value.code == 401

        opener, login = _login(base)
        assert login["ok"] and login["password_default"] is True

        with opener.open(base + "/api/status", timeout=5) as reply:
            status = json.loads(reply.read())
        assert status["ok"]
        assert status["width"] == 320 and status["height"] == 170
        assert status["screen"] >= 1
        assert status["screen_title"]
        assert status["password_default"] is True

        with opener.open(base + "/frame.png", timeout=5) as reply:
            frame = reply.read()
        assert frame.startswith(b"\x89PNG")

        with _post_json(opener, base, "/api/key", {"key": "down", "mods": []}) as reply:
            assert json.loads(reply.read())["ok"]
        with _post_json(opener, base, "/api/key", {"key": "A", "mods": ["shift"]}) as reply:
            assert json.loads(reply.read())["ok"]
        events = app.input.poll(0)
        assert [event.key for event in events] == ["down", "a"]
        assert events[1].ch == "A" and events[1].shift

        with pytest.raises(urllib.error.HTTPError) as excinfo:
            _post_json(opener, base, "/api/key", {"key": "q", "mods": ["ctrl"]})
        assert excinfo.value.code == 400
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            _post_json(opener, base, "/api/key", {"key": "bogus"})
        assert excinfo.value.code == 400
        assert app.input.poll(0) == []

        with opener.open(
            urllib.request.Request(base + "/api/logout", data=b"{}",
                                   method="POST",
                                   headers={"Content-Type": "application/json"}),
            timeout=5,
        ) as reply:
            assert json.loads(reply.read())["ok"]
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            opener.open(base + "/api/status", timeout=5)
        assert excinfo.value.code == 401
    finally:
        if ui is not None:
            ui.stop()
        app.shutdown()


def test_webui_custom_password(tmp_path):
    from cinder.app import App

    app = App(sim=True, data_dir=tmp_path / "data")
    app.settings.webui_passwordless = False
    app.settings.webui_password_hash = hash_password("hunter2")
    ui = None
    try:
        app.push_initial()
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        ui.start()
        base = f"http://127.0.0.1:{ui.port}"

        with urllib.request.urlopen(base + "/", timeout=5) as reply:
            page = reply.read().decode("utf-8")
        assert "Use the password set on the card." in page
        assert "Default password: admin" not in page

        with pytest.raises(urllib.error.HTTPError) as excinfo:
            _login(base, "admin")
        assert excinfo.value.code == 401

        opener, login = _login(base, "hunter2")
        assert login["ok"] and login["password_default"] is False
        with opener.open(base + "/api/status", timeout=5) as reply:
            status = json.loads(reply.read())
        assert status["password_default"] is False
    finally:
        if ui is not None:
            ui.stop()
        app.shutdown()


def test_webui_login_rate_limit(tmp_path):
    from cinder.app import App

    app = App(sim=True, data_dir=tmp_path / "data")
    app.settings.webui_passwordless = False
    ui = None
    try:
        app.push_initial()
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        ui.start()
        base = f"http://127.0.0.1:{ui.port}"
        codes = []
        for _ in range(8):
            try:
                _login(base, "wrong")
                codes.append(200)
            except urllib.error.HTTPError as exc:
                codes.append(exc.code)
        assert codes[:7] == [401] * 7
        assert codes[7] == 429
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            _login(base, "admin")
        assert excinfo.value.code == 429
    finally:
        if ui is not None:
            ui.stop()
        app.shutdown()


def test_app_webui_lifecycle_and_settings_entry(tmp_path):
    from cinder.app import App
    from cinder.screens.settings import SettingsScreen

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.push_initial()
        ui = app.start_webui(port=0, host="127.0.0.1")
        assert app.webui is ui and ui.running
        assert ui.primary_url.startswith("http://")
        assert ui.mirror.version >= 0
        assert ui.password_is_default
        assert ui.passwordless is True

        screen = SettingsScreen(app)
        app.push(screen)
        screen.refresh()
        labels = [item.label for item in screen.all_items]
        assert "Virtual web UI" in labels
        assert "Web UI address" in labels
        assert "Web UI port" in labels
        assert "Web UI autostart" in labels
        assert "Web UI password" in labels
        assert "Password protection" in labels
        app.draw()

        protection = next(item for item in screen.all_items
                          if item.label == "Password protection")
        assert app.settings.webui_passwordless is True
        screen.on_activate(protection)
        assert app.settings.webui_passwordless is False
        screen.on_activate(protection)
        assert app.settings.webui_passwordless is True

        screen._set_webui_password("hunter2")
        assert app.settings.webui_password_hash
        assert verify_password("hunter2", app.settings.webui_password_hash)
        assert not ui.password_is_default
        assert app.settings.webui_passwordless is False
        assert ui.passwordless is False
        screen._set_webui_password("default")
        assert app.settings.webui_password_hash == ""
        assert ui.password_is_default

        app.stop_webui()
        assert app.webui is None and not ui.running
    finally:
        app.shutdown()


def test_webui_panic_and_unknown_route(tmp_path):
    from cinder.app import App

    app = App(sim=True, data_dir=tmp_path / "data")
    app.settings.webui_passwordless = False
    ui = None
    try:
        app.push_initial()
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        ui.start()
        base = f"http://127.0.0.1:{ui.port}"

        with pytest.raises(urllib.error.HTTPError) as excinfo:
            _post_json(_opener(), base, "/api/panic", {})
        assert excinfo.value.code == 401

        opener, _ = _login(base)
        with _post_json(opener, base, "/api/panic", {}) as reply:
            assert json.loads(reply.read())["action"] == "panic"
        events = app.input.poll(0)
        assert len(events) == 1
        assert events[0].key == "x" and events[0].ctrl
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            opener.open(base + "/nope", timeout=5)
        assert excinfo.value.code == 404
    finally:
        if ui is not None:
            ui.stop()
        app.shutdown()


def test_local_address_filters_loopback_and_link_local():
    from cinder.webui import _add_address

    found = []
    _add_address(found, "127.0.0.1")
    _add_address(found, "169.254.10.20")
    _add_address(found, "10.0.0.5")
    _add_address(found, "10.0.0.5")
    _add_address(found, "not-an-address")
    assert found == ["10.0.0.5"]


def test_public_page_shows_password_prompt(tmp_path):
    from cinder.app import App

    app = App(sim=True, data_dir=tmp_path / "data")
    app.settings.webui_passwordless = False
    ui = None
    try:
        app.push_initial()
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        ui.start()
        base = f"http://127.0.0.1:{ui.port}"
        with urllib.request.urlopen(base + "/", timeout=5) as reply:
            page = reply.read().decode("utf-8")
            assert reply.status == 200
        assert "VIRTUAL CARDPUTER" in page
        assert "Cinder sign in" in page
        assert "passwordInput" in page
        assert "__VERSION__" not in page
        assert "CINDER v" in page
        assert "access token" not in page.lower()
    finally:
        if ui is not None:
            ui.stop()
        app.shutdown()


def test_webui_falls_back_when_the_requested_port_is_busy(tmp_path):
    import socket

    from cinder.app import App

    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    blocked = blocker.getsockname()[1]
    app = App(sim=True, data_dir=tmp_path / "data")
    ui = None
    try:
        app.push_initial()
        ui = VirtualWebUI(app.paths, app, port=blocked, host="127.0.0.1")
        ui.start()
        assert ui.port != blocked
        assert ui.fallback_from == blocked
        status = ui.status()
        assert status["fallback_from"] == blocked
        assert status["mirror_attached"] is True
        assert status["addresses"] == ["127.0.0.1"]
        assert status["lan_ready"] is False
        assert status["password_default"] is True
    finally:
        if ui is not None:
            ui.stop()
        blocker.close()
        app.shutdown()


def test_web_keys_drive_home_and_list_navigation(tmp_path):
    from cinder.app import App
    from cinder.screens.home import HomeScreen
    from cinder.screens.settings import SettingsScreen

    app = App(sim=True, data_dir=tmp_path / "data")
    app.settings.webui_passwordless = False
    ui = None
    try:
        app.replace_root(HomeScreen(app))
        app.draw()
        home = app.screen
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        ui.start()
        base = f"http://127.0.0.1:{ui.port}"
        opener, _ = _login(base)

        start_category = home.category
        with _post_json(opener, base, "/api/key", {"key": "down", "mods": []}) as reply:
            assert json.loads(reply.read())["ok"]
        for event in app.input.poll(0):
            assert app.handle_key(event)
        assert app.dirty
        assert home.category != start_category

        settings = SettingsScreen(app)
        app.push(settings)
        app.draw()
        start_index = settings.menu.index
        with _post_json(opener, base, "/api/key", {"key": "down", "mods": []}) as reply:
            assert json.loads(reply.read())["ok"]
        for event in app.input.poll(0):
            assert app.handle_key(event)
        assert app.dirty
        assert settings.menu.index != start_index

        with _post_json(opener, base, "/api/key", {"key": "up", "mods": []}) as reply:
            assert json.loads(reply.read())["ok"]
        for event in app.input.poll(0):
            assert app.handle_key(event)
        assert settings.menu.index == start_index
    finally:
        if ui is not None:
            ui.stop()
        app.shutdown()


def test_page_uses_canvas_and_cardputer_shell(tmp_path):
    from cinder.app import App

    app = App(sim=True, data_dir=tmp_path / "data")
    ui = None
    try:
        app.push_initial()
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        ui.start()
        base = f"http://127.0.0.1:{ui.port}"
        with urllib.request.urlopen(base + "/", timeout=5) as reply:
            page = reply.read().decode("utf-8")
        assert '<canvas id="lcd"' in page
        assert 'src="/device-shell.png"' in page
        assert 'id="device-keys"' in page
        assert "drawFrame(" in page
        assert "addEventListener('click'" in page
        assert "kind = kind || '';" in page
        assert "lastPointerAt" not in page
        with urllib.request.urlopen(base + "/device-shell.png", timeout=5) as reply:
            shell = reply.read()
        assert shell.startswith(b"\x89PNG")
        assert len(shell) > 10000
    finally:
        if ui is not None:
            ui.stop()
        app.shutdown()


def test_status_caches_lan_addresses(tmp_path, monkeypatch):
    from cinder.app import App
    import cinder.webui as webui

    calls = []

    def fake_addresses():
        calls.append(1)
        return ["10.0.0.5"]

    monkeypatch.setattr(webui, "local_addresses", fake_addresses)
    app = App(sim=True, data_dir=tmp_path / "data")
    ui = None
    try:
        app.push_initial()
        ui = VirtualWebUI(app.paths, app, port=0, host="0.0.0.0")
        assert ui.status()["addresses"] == ["10.0.0.5"]
        assert ui.status()["addresses"] == ["10.0.0.5"]
        assert len(calls) == 1
    finally:
        if ui is not None:
            ui.stop()
        app.shutdown()


def test_dialog_accepts_up_down():
    from cinder.app import App
    from cinder.input.keys import KeyEvent
    from cinder.screens.dialogs import DialogScreen

    app = App(sim=True, data_dir=Path("/tmp/opencode/dialog-test"))
    try:
        dialog = DialogScreen(app, "Test", "Body", "OK", lambda: None)
        assert dialog.choice == 0
        dialog.on_key(KeyEvent("up"))
        assert dialog.choice == 1
        dialog.on_key(KeyEvent("down"))
        assert dialog.choice == 0
    finally:
        app.shutdown()


def test_settings_export_and_terminal_links(tmp_path):
    from cinder.app import App

    app = App(sim=True, data_dir=tmp_path / "data")
    app.settings.webui_passwordless = False
    ui = None
    try:
        app.push_initial()
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        ui.start()
        base = f"http://127.0.0.1:{ui.port}"
        with urllib.request.urlopen(base + "/", timeout=5) as reply:
            page = reply.read().decode("utf-8")
        assert 'id="settings"' in page
        assert "/export/loot.zip" in page
        assert "/terminal" in page
        assert "shellFilter" in page
        opener, _ = _login(base)
        with opener.open(base + "/terminal", timeout=5) as reply:
            terminal = reply.read().decode("utf-8")
        assert "KALI TERMINAL" in terminal
    finally:
        if ui is not None:
            ui.stop()
        app.shutdown()


def test_loot_archive_and_http_export(tmp_path):
    import io
    import zipfile

    from cinder.app import App
    from cinder.webui import loot_archive

    app = App(sim=True, data_dir=tmp_path / "data")
    ui = None
    try:
        loot = app.paths.data / "loot" / "handshakes"
        loot.mkdir(parents=True, exist_ok=True)
        (loot / "capture.pcap").write_bytes(b"pcap")
        (app.paths.data / "loot" / "notes.txt").write_text("loot")
        archive = loot_archive(app.paths)
        try:
            with zipfile.ZipFile(archive) as zf:
                names = set(zf.namelist())
            assert "loot/handshakes/capture.pcap" in names
            assert "loot/notes.txt" in names
            assert "MANIFEST.txt" in names
        finally:
            archive.unlink()

        app.push_initial()
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        ui.start()
        base = f"http://127.0.0.1:{ui.port}"
        opener, _ = _login(base)
        with opener.open(base + "/export/loot.zip", timeout=5) as reply:
            data = reply.read()
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            assert "loot/handshakes/capture.pcap" in zf.namelist()
    finally:
        if ui is not None:
            ui.stop()
        app.shutdown()


def test_web_terminal_caps_a_runaway_line():
    from cinder.webterm import WebTerminal

    term = WebTerminal()
    term._feed(b"x" * (term.MAX_LINE * 3))
    with term.lock:
        assert len(term.current) == term.MAX_LINE
    term._feed(b"\n")
    with term.lock:
        assert len(term.lines[-1]) == term.MAX_LINE


def test_web_terminal_runs_a_shell(tmp_path):
    import time as _time

    from cinder.app import App

    app = App(sim=True, data_dir=tmp_path / "data")
    app.settings.webui_passwordless = False
    ui = None
    try:
        app.push_initial()
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        ui.start()
        base = f"http://127.0.0.1:{ui.port}"
        opener, _ = _login(base)
        with _post_json(opener, base, "/api/terminal/start", {}) as reply:
            assert json.loads(reply.read())["ok"]
        with _post_json(opener, base, "/api/terminal/input",
                         {"data": "echo cinder-webterm\r"}) as reply:
            assert json.loads(reply.read())["ok"]
        text = ""
        deadline = _time.monotonic() + 8
        while _time.monotonic() < deadline:
            with opener.open(base + "/api/terminal/state", timeout=5) as reply:
                text = json.loads(reply.read()).get("text", "")
            if "cinder-webterm" in text:
                break
            _time.sleep(0.15)
        assert "cinder-webterm" in text
        with _post_json(opener, base, "/api/terminal/stop", {}) as reply:
            assert json.loads(reply.read())["ok"]
    finally:
        if ui is not None:
            ui.stop()
        app.shutdown()


def test_webui_passwordless_allows_store_access(tmp_path):
    from cinder.app import App

    app = App(sim=True, data_dir=tmp_path / "data")
    ui = None
    try:
        app.push_initial()
        app.draw()
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        ui.start()
        base = f"http://127.0.0.1:{ui.port}"
        # No cookie, no login: status and screen frames are open.
        with urllib.request.urlopen(base + "/api/status", timeout=5) as reply:
            status = json.loads(reply.read())
        assert reply.status == 200
        assert status["passwordless"] is True
        assert status["password_default"] is True
        with urllib.request.urlopen(base + "/frame.png", timeout=5) as reply:
            assert reply.status == 200
            assert reply.read(4) == b"\x89PNG"
        # Login still succeeds without a password and reports open access.
        opener = _opener()
        with _post_json(opener, base, "/api/login", {}) as reply:
            body = json.loads(reply.read())
        assert body["ok"] is True and body["passwordless"] is True
    finally:
        if ui is not None:
            ui.stop()
        app.shutdown()


def _post_bytes(base: str, path: str, data: bytes):
    request = urllib.request.Request(
        base + path, data=data, method="POST",
        headers={"Content-Type": "application/octet-stream"})
    return urllib.request.urlopen(request, timeout=10)


_SUB_UPLOAD = (
    "Filetype: Flipper SubGhz RAW File\n"
    "Version: 1\n"
    "Frequency: 433920000\n"
    "Preset: FuriHalSubGhzPresetOok650Async\n"
    "Protocol: RAW\n"
    "RAW_Data: 300 -9000 300 -300 300 -900 300 -300 300 -900 300 -900\n"
)


def test_webui_subghz_upload_and_dedupe(tmp_path):
    from cinder.app import App
    from cinder.hardware import subghz

    app = App(sim=True, data_dir=tmp_path / "data")
    ui = None
    try:
        app.push_initial()
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        ui.start()
        base = f"http://127.0.0.1:{ui.port}"
        data = _SUB_UPLOAD.encode()
        with _post_bytes(base, "/api/subghz/upload?name=test.sub", data) as reply:
            body = json.loads(reply.read())
        assert body["ok"] is True and body["imported"] == 1
        with _post_bytes(base, "/api/subghz/upload?name=test.sub", data) as reply:
            body = json.loads(reply.read())
        assert body["duplicate"] == 1
        assert len(subghz.CaptureStore(app.paths).list()) == 1
    finally:
        if ui is not None:
            ui.stop()
        app.shutdown()


def test_webui_subghz_zip_upload(tmp_path):
    import io
    import zipfile

    from cinder.app import App
    from cinder.hardware import subghz

    app = App(sim=True, data_dir=tmp_path / "data")
    ui = None
    try:
        app.push_initial()
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        ui.start()
        base = f"http://127.0.0.1:{ui.port}"
        first = _SUB_UPLOAD.replace("433920000", "315000000")
        second = _SUB_UPLOAD.replace("433920000", "868000000")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("repo/Sub-GHz/a.sub", first)
            archive.writestr("repo/Sub-GHz/b.sub", second)
            archive.writestr("repo/README.md", "ignored")
        with _post_bytes(base, "/api/subghz/upload?name=repo.zip",
                         buffer.getvalue()) as reply:
            body = json.loads(reply.read())
        assert body["ok"] is True
        assert body["imported"] == 2
        assert len(subghz.CaptureStore(app.paths).list()) == 2
    finally:
        if ui is not None:
            ui.stop()
        app.shutdown()


def test_nightrider_keys_are_in_the_cinder_web_ui(tmp_path, monkeypatch):
    from cinder.app import App
    from cinder.hardware import wardrive

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        page = _dashboard_html(ui)
        assert "Nightrider keys" in page
        assert "WDGWars API key" in page
        assert "GPS source" in page
        assert "START GPS" in page
        assert "LoRa cap" in page
        assert "UPLOAD BOTH" in page

        key = "a" * 64
        ok, message = ui.save_nightrider_keys({
            "name": "api-name", "token": "api-token", "wdgwars_key": key})
        assert ok, message
        status = ui.nightrider_status()
        assert status["wigle"]["set"] is True
        assert status["wigle"]["name"] == "api-name"
        assert "token" not in status["wigle"]
        assert status["wdgwars"]["set"] is True
        assert wardrive.load_wdgwars_key(app.paths) == key

        # Leaving the token/key blank keeps the saved values.
        ok, message = ui.save_nightrider_keys({
            "name": "renamed", "token": "", "wdgwars_key": ""})
        assert ok, message
        creds = wardrive.load_credentials(app.paths)
        assert creds["name"] == "renamed" and creds["token"] == "api-token"

        ok, _message = ui.save_nightrider_keys({
            "name": "x", "token": "y", "wdgwars_key": "short"})
        assert not ok

        monkeypatch.setattr(
            wardrive, "serial_gps_devices", lambda: ["/dev/ttyUSB0"])
        monkeypatch.setattr(
            wardrive, "ensure_gpsd",
            lambda restart=False, source="auto": (True, "gpsd started"))
        ok, message = ui.save_nightrider_gps("dongle")
        assert ok, message
        assert app.settings.gps_source == "dongle"
        assert ui.nightrider_status()["gps_source"] == "dongle"
        assert not ui.save_nightrider_gps("bogus")[0]

        ok, message = ui.start_nightrider_gpsd()
        assert ok and "gpsd" in message

        monkeypatch.setattr(wardrive, "cap_gps_present", lambda: False)
        assert not ui.save_nightrider_gps("cap")[0]

        # Auto still works with phone GPS when no receiver is present.
        monkeypatch.setattr(wardrive, "serial_gps_devices", lambda: [])
        monkeypatch.setattr(
            wardrive, "ensure_gpsd",
            lambda restart=False, source="auto": (False, "no GPS device"))
        ok, message = ui.save_nightrider_gps("auto")
        assert ok, message
        assert app.settings.gps_source == "auto"
        assert "phone only" in message

        root = wardrive.wardrive_dir(app.paths)
        root.mkdir(parents=True, exist_ok=True)
        (root / "wardrive-20260101-000000.csv").write_text("x")
        monkeypatch.setattr(
            wardrive, "upload_both",
            lambda paths, csv, job=None: (True, "WiGLE: OK\nWDGWars: OK"))
        ok, message = ui.start_nightrider_upload()
        assert ok, message
        for _ in range(40):
            if not ui._nr_upload["running"]:
                break
            time.sleep(0.05)
        assert ui._nr_upload["ok"] is True
        assert "WiGLE: OK" in ui._nr_upload["message"]
    finally:
        app.shutdown()


def test_nightrider_select_upload_and_delete_files(tmp_path, monkeypatch):
    from cinder.app import App
    from cinder.hardware import wardrive

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        root = wardrive.wardrive_dir(app.paths)
        root.mkdir(parents=True, exist_ok=True)
        first = root / "wardrive-20260101-000000.csv"
        second = root / "wardrive-20260102-000000.csv"
        first.write_text("one")
        second.write_text("two")
        rows = ui.nightrider_status()["files"]
        assert {row["name"] for row in rows} >= {first.name, second.name}

        captured = {}

        def fake_upload(paths, csv_path, job=None):
            captured["file"] = csv_path.name
            return True, "WiGLE: OK\nWDGWars: OK"

        monkeypatch.setattr(wardrive, "upload_both", fake_upload)
        ok, message = ui.start_nightrider_upload(first.name)
        assert ok, message
        for _ in range(40):
            if not ui._nr_upload["running"]:
                break
            time.sleep(0.05)
        assert captured["file"] == first.name

        ok, message = ui.delete_nightrider_file(second.name)
        assert ok, message
        assert not second.exists()
        assert ui.delete_nightrider_file("../wigle.json")[0] is False
    finally:
        app.shutdown()


def test_web_ui_clears_loot_only_after_confirmation(tmp_path):
    from cinder.app import App
    from cinder.webui import VirtualWebUI

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        root = app.paths.data / "loot"
        root.mkdir(parents=True, exist_ok=True)
        (root / "capture.pcap").write_text("x", encoding="utf-8")
        ok, message = ui.clear_loot()
        assert ok, message
        assert root.is_dir()
        assert list(root.iterdir()) == []
    finally:
        app.shutdown()
