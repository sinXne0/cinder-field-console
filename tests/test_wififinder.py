"""Wi-Fi signal finder model and screens."""

from __future__ import annotations

import time

from cinder.app import App
from cinder.hardware import wififinder
from cinder.screens.home import MODULES, _make_screen
from cinder.screens.wififinder import (WifiFinderLiveScreen,
                                       WifiFinderScreen,
                                       WifiFinderTargetsScreen)


def test_distance_model():
    assert round(wififinder.distance_for(-59), 2) == 1.0
    assert wififinder.distance_for(-79) > 8
    assert wififinder.uncertainty_for(2.0) >= 0.5


def test_simulated_signal_finder():
    finder = wififinder.SignalFinder(sim=True)
    finder.set_target(wififinder.FinderTarget("Lab", "aa:bb:cc:dd:ee:ff", "6", "WPA2"))
    finder.start()
    try:
        time.sleep(0.8)
        snap = finder.snapshot()
        assert snap["running"] is True
        assert snap["rssi"] is not None
        assert snap["peak"] is not None
        assert snap["samples"]
    finally:
        finder.stop()


def test_calibration_sets_range_reference():
    finder = wififinder.SignalFinder(sim=True)
    finder.rssi = -70
    finder.calibrate(2.0)
    assert finder.tx_power > -80


def test_finder_screens_construct(tmp_path):
    assert any(row[0] == "wififinder" for row in MODULES)
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = WifiFinderScreen(app)
        assert isinstance(_make_screen(app, "wififinder"), WifiFinderScreen)
        app.push(screen)
        app.draw()
        labels = [item.label for item in screen.all_items]
        assert "Target" in labels
        assert "Start hunt" in labels
        assert "Live signal" in labels
        screen.session.set_target(wififinder.FinderTarget(
            "Lab", "aa:bb:cc:dd:ee:ff", "6", "WPA2"))
        screen.session.start()
        time.sleep(0.3)
        app.push(WifiFinderLiveScreen(app))
        app.draw()
        app.push(WifiFinderTargetsScreen(app))
        app.draw()
    finally:
        if getattr(app, "wifi_finder", None) is not None:
            app.wifi_finder.stop()
        app.shutdown()
