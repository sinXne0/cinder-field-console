"""Wi-Fi signal finder model and screens."""

from __future__ import annotations

import time

from cinder.app import App
from cinder.hardware import geiger, wififinder
from cinder.screens.home import MODULES, _make_screen
from cinder.screens.wififinder import (WifiFinderLiveScreen,
                                       WifiFinderScreen,
                                       WifiFinderTargetsScreen)


def test_geiger_clicks_speed_up_with_signal():
    slow = geiger.interval_for(-95)
    fast = geiger.interval_for(-35)
    assert fast < slow
    assert geiger.interval_for(None) == geiger.SLOW_INTERVAL
    assert geiger.clicks_per_minute(-35) > geiger.clicks_per_minute(-95)
    # Clamp out-of-range values rather than producing absurd cadences.
    assert geiger.interval_for(-120) == geiger.SLOW_INTERVAL
    assert geiger.interval_for(0) == geiger.FAST_INTERVAL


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


def test_quality_to_dbm():
    # wifi.signal_from_dbm maps -90..-30 dBm to 0..100 percent.
    assert wififinder.dbm_from_quality(0) == -90
    assert wififinder.dbm_from_quality(100) == -30
    assert wififinder.dbm_from_quality(50) == -60


def test_scan_cache_rows_are_converted_to_dbm(monkeypatch):
    finder = wififinder.SignalFinder(sim=True)
    finder.iface = "wlan0"
    finder.set_target(wififinder.FinderTarget(
        "Far AP", "aa:bb:cc:dd:ee:ff", "6", "WPA2"))

    class Row:
        ssid = "Far AP"
        bssid = "aa:bb:cc:dd:ee:ff"
        signal = 50  # percent quality, not dBm

    monkeypatch.setattr(wififinder, "_link_signal", lambda _iface: (None, ""))
    monkeypatch.setattr(wififinder, "_scan_dump", lambda _iface: {})
    monkeypatch.setattr(wififinder.wifi, "cached_networks",
                        lambda _iface=None: [Row()])
    monkeypatch.setattr(wififinder.wifi, "rescan", lambda _iface=None: (True, ""))
    finder._sample()
    # 50% quality == -60 dBm, never the raw 50.
    assert finder.rssi == -60


def test_scan_dump_parses_real_dbm(monkeypatch):
    dump = (
        "BSS 6c:4b:b4:fb:cf:34(on wlan0) -- associated\n"
        "\tsignal: -49.00 dBm\n"
        "\tSSID: Home\n"
        "BSS 6c:4b:b4:fb:cf:35(on wlan0)\n"
        "\tsignal: -51.00 dBm\n"
        "\tSSID: Guest\n"
        "BSS aa:bb:cc:dd:ee:ff(on wlan0)\n"
        "\tsignal: -73.00 dBm\n"
        "\tSSID: \n"
    )
    monkeypatch.setattr(wififinder, "run",
                        lambda *_a, **_k: (0, dump, ""))
    rows = wififinder._scan_dump("wlan0")
    assert rows["6c:4b:b4:fb:cf:35"] == ("Guest", -51)
    assert rows["6c:4b:b4:fb:cf:34"] == ("Home", -49)
    assert rows["aa:bb:cc:dd:ee:ff"] == ("", -73)


def test_scan_refresh_falls_back_to_iw(monkeypatch):
    calls = []
    monkeypatch.setattr(wififinder.wifi, "rescan",
                        lambda _iface=None: (False, "NetworkManager down"))
    monkeypatch.setattr(wififinder, "run",
                        lambda argv, **_k: calls.append(list(argv)) or (0, "", ""))
    wififinder._refresh_scan("wlan0")
    assert ["iw", "dev", "wlan0", "scan", "trigger"] in calls


def test_scan_refresh_uses_nmcli_when_available(monkeypatch):
    monkeypatch.setattr(wififinder.wifi, "rescan",
                        lambda _iface=None: (True, "scan requested"))
    calls = []
    monkeypatch.setattr(wififinder, "run",
                        lambda argv, **_k: calls.append(list(argv)) or (0, "", ""))
    ok, message = wififinder._refresh_scan("wlan0")
    assert ok is True
    assert message == "scan requested"
    assert calls == []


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
        assert "Geiger clicks" in labels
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


def test_geiger_toggle_persists_setting(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = WifiFinderScreen(app)
        app.push(screen)
        assert app.settings.geiger_sound is True
        screen._toggle_sound()
        assert app.settings.geiger_sound is False
        assert '"geiger_sound": false' in app.paths.settings.read_text()
        screen._toggle_sound()
        assert app.settings.geiger_sound is True
    finally:
        if getattr(app, "wifi_finder", None) is not None:
            app.wifi_finder.stop()
        app.shutdown()
