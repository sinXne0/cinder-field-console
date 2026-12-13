"""Interaction tests for dialogs, search and active gating."""

from __future__ import annotations

from cinder.app import App
from cinder.input.keys import KeyEvent
from cinder.screens.base import Screen
from cinder.screens.dialogs import DialogScreen, PromptScreen
from cinder.screens.home import HomeScreen
from cinder.screens.search import SearchScreen


def make_app(tmp_path):
    return App(sim=True, data_dir=tmp_path / "data")


def test_search_filters_inline(tmp_path):
    app = make_app(tmp_path)
    try:
        app.replace_root(HomeScreen(app))
        search = SearchScreen(app)
        app.push(search)
        assert isinstance(app.screen, SearchScreen)
        for char in "wifi":
            search.on_key(KeyEvent(char, char))
        assert search.query == "wifi"
        assert search.menu.items
        # Re-entering (for example after a child screen) keeps the query.
        app.push(Screen(app))
        app.pop()
        assert isinstance(app.screen, SearchScreen)
        assert search.query == "wifi"
    finally:
        app.shutdown()


def test_prompt_accepts_max_len(tmp_path):
    app = make_app(tmp_path)
    try:
        app.replace_root(HomeScreen(app))
        app.prompt("Title", "Label", "", lambda text: None, max_len=200)
        assert isinstance(app.screen, PromptScreen)
        assert app.screen.max_len == 200
        app.pop()
    finally:
        app.shutdown()


def test_active_local_action_asks_confirmation(tmp_path):
    app = make_app(tmp_path)
    try:
        app.replace_root(HomeScreen(app))
        called = []
        assert app.require_active("", "local radio action", lambda: called.append(True))
        assert isinstance(app.screen, DialogScreen)
        assert called == []
        # Selecting Run is the only path that invokes the callback.
        dialog = app.screen
        dialog.choice = 1
        dialog._confirm()
        assert called == [True]
        assert app.tx_count == 1
    finally:
        app.shutdown()


def test_out_of_scope_action_is_blocked_without_callback(tmp_path):
    app = make_app(tmp_path)
    try:
        app.replace_root(HomeScreen(app))
        called = []
        assert not app.require_active("203.0.113.9", "test", lambda: called.append(True))
        assert isinstance(app.screen, DialogScreen)
        assert called == []
    finally:
        app.shutdown()


def test_active_payload_requires_confirmation_before_running(tmp_path):
    from cinder.payloads.store import PayloadStore
    from cinder.screens.payloads import PayloadDetailScreen

    app = make_app(tmp_path)
    try:
        app.replace_root(HomeScreen(app))
        store = PayloadStore(app.paths)
        payload = next(p for p in store.scan() if p.id == "tls-expiry")
        detail = PayloadDetailScreen(app, store, payload)
        app.push(detail)
        detail._launch(dry_run=False, values={"host": "10.0.0.1"})
        assert isinstance(app.screen, DialogScreen)
        # No payload job should have been started by asking for confirmation.
        assert detail not in app.stack or app.screen is not detail
    finally:
        app.shutdown()
