"""Static dashboard background and settings tests."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from cinder.app import App
from cinder.config import load_settings
from cinder.screens.home import HomeScreen
from cinder.ui.static_bg import StaticBackground

ROOT = Path(__file__).resolve().parent.parent


def test_static_background_asset_is_panel_sized():
    background = StaticBackground(SimpleNamespace(app=ROOT))
    image = background.image()
    assert image is not None
    assert image.size == (320, 170)


def test_static_background_draws_and_caches(tmp_path):
    app = App(sim=True, data_dir=tmp_path)
    try:
        background = StaticBackground(SimpleNamespace(app=ROOT))
        assert background.draw(app.canvas)
        first = background.image()
        assert first is not None
        raw = app.canvas.image.convert("RGB").tobytes()
        assert any(raw[index:index + 3] != b"\x00\x00\x00"
                   for index in range(0, len(raw), 3))
        background.draw(app.canvas)
        assert background.image() is first
    finally:
        app.shutdown()


def test_home_uses_static_background_and_toggles(tmp_path):
    app = App(sim=True, data_dir=tmp_path)
    try:
        app.replace_root(HomeScreen(app))
        home = app.screen
        assert app.settings.home_background is True
        assert isinstance(home.background, StaticBackground)
        assert home.refresh_interval == 1.0
        app.draw()
        assert app.canvas.image.size == (320, 170)
        app.settings.home_background = False
        app.draw()
        assert app.canvas.image.size == (320, 170)
    finally:
        app.shutdown()


def test_home_tick_only_animates_the_carousel(tmp_path):
    app = App(sim=True, data_dir=tmp_path)
    try:
        home = HomeScreen(app)
        app.replace_root(home)
        assert not home.on_tick(100.0)
        home.local_index = 1
        assert home.on_tick(100.1)
    finally:
        app.shutdown()


def test_missing_background_uses_safe_fallback(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        background = StaticBackground(SimpleNamespace(app=tmp_path / "empty"))
        assert background.image() is None
        assert not background.draw(app.canvas)
        assert app.canvas.image.size == (320, 170)
    finally:
        app.shutdown()


def test_old_background_setting_migrates(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"arasa_background": False}), encoding="utf-8")
    settings = load_settings(SimpleNamespace(settings=path))
    assert settings.home_background is False
