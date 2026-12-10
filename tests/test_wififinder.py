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
    finder.filtered = -70.0
    finder.calibrate(2.0)
    assert finder.tx_power > -80
    assert finder.path_loss == 2.0
    assert finder.snapshot()["cal_points"] == 1


def test_two_point_calibration_fits_path_loss():
    finder = wififinder.SignalFinder(sim=True)
    finder.filtered = -40.0
    finder.calibrate(1.0)
    finder.filtered = -60.0
    finder.calibrate(4.0)
    # 20 dB over log10(4) should land near n=3.3.
    assert 3.0 < finder.path_loss < 3.6
    assert finder.snapshot()["cal_points"] == 2
    finder.reset_calibration()
    assert finder.path_loss == 2.0
    assert finder.cal_points == []


def test_single_packet_spike_is_filtered():
    finder = wififinder.SignalFinder(sim=True)
    start = time.monotonic()
    for index in range(6):
        finder._update(-60, start + index * 0.25)
    finder._update(-20, start + 2.0)
    assert finder.filtered < -55
    assert finder.peak is not None and finder.peak < -50


def test_trend_uses_filtered_slope():
    finder = wififinder.SignalFinder(sim=True)
    start = time.monotonic()
    for index in range(14):
        finder._update(-70 + index * 2, start + index * 0.25)
    snap = finder.snapshot()
    assert snap["trend"] == "hotter"
    assert snap["slope"] > 0.5
    assert snap["delta"] > 2.0


def test_trend_does_not_flap_on_noise():
    finder = wififinder.SignalFinder(sim=True)
    start = time.monotonic()
    pattern = (-60, -59, -61, -60, -58, -62, -60, -59)
    for index in range(32):
        finder._update(pattern[index % len(pattern)], start + index * 0.25)
    snap = finder.snapshot()
    assert snap["trend"] == "steady"


def test_trend_holds_through_a_short_dip():
    finder = wififinder.SignalFinder(sim=True)
    start = time.monotonic()
    for index in range(14):
        finder._update(-70 + index * 2, start + index * 0.25)
    assert finder.snapshot()["trend"] == "hotter"
    # A ~1 s dip must not immediately flip the label to colder.
    for index in range(4):
        finder._update(-42 - index, start + 3.5 + index * 0.25)
    assert finder.snapshot()["trend"] == "hotter"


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


def test_scan_refresh_prefers_direct_trigger(monkeypatch):
    calls = []
    monkeypatch.setattr(wififinder, "run",
                        lambda argv, **_k: calls.append(list(argv)) or (0, "", ""))
    nmcli = []
    monkeypatch.setattr(wififinder.wifi, "rescan",
                        lambda _iface=None: nmcli.append(True) or (True, "scan requested"))
    ok, message = wififinder._refresh_scan("wlan0")
    assert ok is True
    assert message == "scan triggered"
    assert ["iw", "dev", "wlan0", "scan", "trigger"] in calls
    assert nmcli == []


def test_scan_refresh_falls_back_to_nmcli(monkeypatch):
    monkeypatch.setattr(wififinder, "run", lambda *_a, **_k: (1, "", "busy"))
    monkeypatch.setattr(wififinder.wifi, "rescan",
                        lambda _iface=None: (True, "scan requested"))
    ok, message = wififinder._refresh_scan("wlan0")
    assert ok is True
    assert message == "scan requested"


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
        assert "Hide target name" in labels
        assert "Receiver" in labels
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


def test_target_name_is_hidden_after_selection(tmp_path, monkeypatch):
    from cinder.ui.canvas import Canvas

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = WifiFinderScreen(app)
        app.push(screen)
        assert app.settings.radar_hide_target is True
        screen.session.set_target(wififinder.FinderTarget(
            "SecretNetwork", "aa:bb:cc:dd:ee:ff", "6", "WPA2"))
        screen.refresh()
        text = " ".join(f"{item.label} {item.detail}" for item in screen.all_items)
        assert "SecretNetwork" not in text
        assert any(item.label == "Target" and "locked" in item.detail
                   for item in screen.all_items)

        seen = []
        original = Canvas.text
        monkeypatch.setattr(Canvas, "text",
                            lambda self, xy, value, *a, **k: (
                                seen.append(str(value)),
                                original(self, xy, value, *a, **k))[1])
        app.push(WifiFinderLiveScreen(app))
        app.draw()
        assert not any("SecretNetwork" in value for value in seen)
        assert any("LOCKED" in value for value in seen)

        # Turning the toggle off deliberately shows the SSID again.
        screen._toggle_hidden()
        assert app.settings.radar_hide_target is False
        screen.refresh()
        assert any("SecretNetwork" in item.detail for item in screen.all_items)
    finally:
        if getattr(app, "wifi_finder", None) is not None:
            app.wifi_finder.stop()
        app.shutdown()


def test_scan_refresh_without_iface_returns_failure(monkeypatch):
    monkeypatch.setattr(wififinder.wifi, "rescan",
                        lambda _iface=None: (False, "no nmcli"))
    ok, message = wififinder._refresh_scan("")
    assert ok is False
    assert message
