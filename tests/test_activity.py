"""Activity feed, notification badge and hotkey tests."""

from __future__ import annotations

from types import SimpleNamespace

from cinder.activity import ActivityFeed, summarize
from cinder.app import App
from cinder.input.keys import KeyEvent
from cinder.logging import SessionLog
from cinder.screens.activity import ActivityScreen
from cinder.screens.search import SearchScreen


def test_session_log_notifies_multiple_listeners(tmp_path):
    log = SessionLog(tmp_path)
    seen_a, seen_b = [], []
    def listener_a(kind, message, fields):
        seen_a.append((kind, message))
    def listener_b(kind, message, fields):
        seen_b.append((kind, message))
    log.add_listener(listener_a)
    log.add_listener(listener_b)
    log.event("update", "apply", ok=True)
    assert ("update", "apply") in seen_a
    assert ("update", "apply") in seen_b
    log.remove_listener(listener_a)
    log.event("update", "rollback", ok=True)
    assert len(seen_a) == 1
    assert len(seen_b) == 2
    log.close()


def test_activity_feed_persists_and_marks_read(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    feed = ActivityFeed(paths)
    feed.listener("nightrider", "upload",
                  {"file": "wardrive-1.csv", "ok": True})
    assert feed.unread == 1
    item = feed.recent(1)[0]
    assert item.title == "Wardrive upload"
    assert "OK" in item.detail

    reloaded = ActivityFeed(paths)
    assert reloaded.unread == 1
    assert reloaded.recent(1)[0].title == "Wardrive upload"

    assert reloaded.mark_all_read() == 1
    assert ActivityFeed(paths).unread == 0
    assert reloaded.clear() == 1
    assert ActivityFeed(paths).all() == []


def test_activity_filter_ignores_noise():
    assert summarize("settings", "changed", {}) is None
    assert summarize("job", "start", {}) is None
    assert summarize("nightrider", "filter", {}) is None
    item = summarize("update", "apply", {"version": "1.2.3", "ok": True})
    assert item is not None
    assert item[0] == "Update"
    assert "1.2.3" in item[1]


def test_activity_hotkey_and_screen(tmp_path):
    app = App(sim=True, data_dir=tmp_path)
    try:
        app.activity.record("Test event", "detail", severity="success")
        assert app.activity.unread == 1
        assert app.handle_key(KeyEvent("n", ctrl=True))
        assert isinstance(app.screen, ActivityScreen)
        # Opening the screen marks the feed read.
        assert app.activity.unread == 0
        app.draw()
        assert app.canvas.image.size == (320, 170)
    finally:
        app.shutdown()


def test_command_palette_hotkey_and_search(tmp_path):
    app = App(sim=True, data_dir=tmp_path)
    try:
        from cinder.screens.home import HomeScreen
        app.replace_root(HomeScreen(app))
        assert app.handle_key(KeyEvent("k", ctrl=True))
        assert isinstance(app.screen, SearchScreen)
        screen = app.screen
        for char in "health":
            screen.on_key(KeyEvent(char, char))
        assert any("Health" in item.label for item in screen.menu.items)
        screen.on_key(KeyEvent("esc"))
        assert screen.query == ""
        screen.on_key(KeyEvent("esc"))
        assert not isinstance(app.screen, SearchScreen)
    finally:
        app.shutdown()


def test_command_palette_finds_loot_and_wardrive(tmp_path):
    app = App(sim=True, data_dir=tmp_path)
    try:
        loot_dir = app.paths.data / "loot" / "handshakes"
        loot_dir.mkdir(parents=True, exist_ok=True)
        (loot_dir / "capture.pcapng").write_bytes(b"pcap")
        wardrive_dir = app.paths.data / "wardrive"
        wardrive_dir.mkdir(parents=True)
        (wardrive_dir / "wardrive-20260101-000000.csv").write_text("x")
        app.open_command_palette()
        screen = app.screen
        for char in "capture":
            screen.on_key(KeyEvent(char, char))
        assert any("capture.pcapng" in item.label for item in screen.menu.items)
        screen.on_key(KeyEvent("esc"))
        for char in "wardrive-2026":
            screen.on_key(KeyEvent(char, char))
        assert any("wardrive-20260101" in item.label
                   for item in screen.menu.items)
    finally:
        app.shutdown()
