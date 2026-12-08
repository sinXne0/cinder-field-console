"""ARASAKA dashboard background and toggle tests."""

from __future__ import annotations

import time

import pytest

from cinder.app import App
from cinder.hardware import power
from cinder.screens.home import HomeScreen
from cinder.ui.arasa_bg import ArasaBackground


@pytest.fixture(autouse=True)
def no_host_battery(monkeypatch):
    """Keep background tests independent of the host laptop's battery."""
    monkeypatch.setattr("cinder.screens.home.power.batteries", lambda: [])


def test_background_draws_red_rain_pixels(tmp_path):
    app = App(sim=True, data_dir=tmp_path)
    try:
        canvas = app.canvas
        background = ArasaBackground()
        background.draw(canvas, time.monotonic() + 0.4)
        data = canvas.image.convert("RGB").tobytes()
        assert any(data[i] > data[i + 1] + 15 and data[i] > data[i + 2] + 15
                   for i in range(0, len(data), 3))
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


def test_background_tick_is_limited_to_five_fps(tmp_path):
    app = App(sim=True, data_dir=tmp_path)
    try:
        home = HomeScreen(app)
        app.replace_root(home)
        assert home.on_tick(100.0)
        assert not home.on_tick(100.19)
        assert home.on_tick(100.21)
    finally:
        app.shutdown()


def test_background_slows_down_after_idle(tmp_path):
    app = App(sim=True, data_dir=tmp_path)
    try:
        home = HomeScreen(app)
        app.replace_root(home)
        app.last_input = 100.0 - 10.0
        assert home.on_tick(100.0)
        assert not home.on_tick(100.2)
        assert home.on_tick(100.5)
    finally:
        app.shutdown()


def test_reduced_motion_and_low_battery_freeze_background(tmp_path, monkeypatch):
    app = App(sim=True, data_dir=tmp_path)
    try:
        home = HomeScreen(app)
        app.replace_root(home)
        app.settings.reduced_motion = True
        assert not home.on_tick(100.0)

        app.settings.reduced_motion = False
        monkeypatch.setattr(
            "cinder.screens.home.power.batteries",
            lambda: [power.Battery("battery", True, "Discharging", 10,
                                   None, None, None)],
        )
        home._last_power = 0.0
        assert not home.on_tick(101.0)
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
