"""ARASAKA dashboard background and toggle tests."""

from __future__ import annotations

import time

from cinder.app import App
from cinder.screens.home import HomeScreen
from cinder.ui.arasa_bg import ArasaBackground


def test_background_draws_red_rain_pixels(tmp_path):
    app = App(sim=True, data_dir=tmp_path)
    try:
        canvas = app.canvas
        background = ArasaBackground()
        background.draw(canvas, time.monotonic() + 0.4)
        pixels = list(canvas.image.getdata())
        assert any(red > green + 15 and red > blue + 15
                   for red, green, blue in pixels)
    finally:
        app.shutdown()


def test_home_draws_background_and_toggles(tmp_path):
    app = App(sim=True, data_dir=tmp_path)
    try:
        app.replace_root(HomeScreen(app))
        home = app.screen
        assert app.settings.arasa_background is True
        assert isinstance(home.background, ArasaBackground)
        app.draw()
        assert app.canvas.image.size == (320, 170)
        app.settings.arasa_background = False
        app.draw()
        assert app.canvas.image.size == (320, 170)
    finally:
        app.shutdown()


def test_background_tick_is_limited_to_about_ten_fps(tmp_path):
    app = App(sim=True, data_dir=tmp_path)
    try:
        home = HomeScreen(app)
        app.replace_root(home)
        assert home.on_tick(100.0)
        assert not home.on_tick(100.01)
        assert home.on_tick(100.11)
    finally:
        app.shutdown()


def test_static_background_is_cached(tmp_path):
    app = App(sim=True, data_dir=tmp_path)
    try:
        background = ArasaBackground()
        background.draw(app.canvas, 10.0)
        first = background._base
        assert first is not None
        background.draw(app.canvas, 10.2)
        assert background._base is first
    finally:
        app.shutdown()
