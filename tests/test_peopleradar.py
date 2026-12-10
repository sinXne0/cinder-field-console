"""People Radar distance model, motion sampler and screen wiring."""

from __future__ import annotations

import time

from cinder.app import App
from cinder.hardware import peopleradar
from cinder.screens.home import MODULES, _make_screen
from cinder.screens.peopleradar import (PeopleRadarLiveScreen,
                                        PeopleRadarScreen, RadarRoomScreen,
                                        RadarTargetsScreen, RadarVitalsScreen,
                                        RadarZonesScreen)


def test_distance_model_and_uncertainty():
    assert round(peopleradar.estimate_distance(-59), 3) == 1.0
    assert peopleradar.estimate_distance(-79) > 8
    assert peopleradar.uncertainty(2.0) >= 0.5


def test_read_rssi_parses_iw_link(monkeypatch):
    monkeypatch.setattr(
        peopleradar, "run",
        lambda argv, timeout=3: (0, "Connected to aa:bb\n\tsignal: -57 dBm\n", ""),
    )
    assert peopleradar._read_rssi("wlan0") == -57


def test_calibration_sets_one_metre_reference():
    radar = peopleradar.PeopleRadar(sim=True)
    radar.targets["AA:BB:CC:DD:EE:FF"] = peopleradar.Target(
        "AA:BB:CC:DD:EE:FF", "Phone", rssi=-70)
    radar.select("AA:BB:CC:DD:EE:FF")
    radar.calibrate(1.0)
    assert radar.tx_power == -70
    target = radar.target()
    assert target is not None
    assert target.distance is not None
    assert round(target.distance, 2) == 1.0


def test_simulated_radar_snapshot():
    radar = peopleradar.PeopleRadar(sim=True)
    radar.start()
    try:
        time.sleep(0.8)
        snap = radar.snapshot()
        assert snap["running"] is True
        assert snap["targets"]
        assert snap["selected"]["distance"] is not None
        assert snap["motion"] >= 0
    finally:
        radar.stop()


def test_radar_screens_construct(tmp_path):
    # People Radar is retired from the home deck; Wi-Fi Radar replaces it.
    assert not any(row[0] == "peopleradar" for row in MODULES)
    assert any(row[0] == "wififinder" for row in MODULES)
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = PeopleRadarScreen(app)
        assert isinstance(_make_screen(app, "peopleradar"), PeopleRadarScreen)
        app.push(screen)
        app.draw()
        labels = [item.label for item in screen.all_items]
        assert "Start radar" in labels
        assert "Live radar" in labels
        assert "Targets" in labels
        assert "C6 vitals" in labels
        assert "Room / APs" in labels
        assert "Learn zones" in labels
        screen.session.start()
        time.sleep(0.4)
        app.push(PeopleRadarLiveScreen(app))
        app.draw()
        app.push(RadarTargetsScreen(app))
        app.draw()
        app.push(RadarVitalsScreen(app))
        app.draw()
        app.push(RadarRoomScreen(app))
        app.draw()
        app.push(RadarZonesScreen(app))
        app.draw()
    finally:
        if getattr(app, "people_radar", None) is not None:
            app.people_radar.stop()
        app.shutdown()


def test_radar_dashboard_serves_page_and_state():
    import urllib.request
    radar = peopleradar.PeopleRadar(sim=True)
    radar.start()
    dashboard = peopleradar.RadarDashboard(radar, host="127.0.0.1", port=18098)
    dashboard.start()
    try:
        with urllib.request.urlopen(dashboard.url, timeout=5) as response:
            page = response.read().decode()
        assert "CINDER PEOPLE RADAR" in page
        url = f"http://127.0.0.1:{dashboard.port}/state.json?token={dashboard.token}"
        with urllib.request.urlopen(url, timeout=5) as response:
            assert response.status == 200
    finally:
        dashboard.stop()
        radar.stop()


def test_two_point_calibration_learns_path_loss():
    radar = peopleradar.PeopleRadar(sim=True)
    target = peopleradar.Target("AA:BB:CC:DD:EE:FF", "Phone", rssi=-70)
    radar.targets[target.address] = target
    radar.select(target.address)
    assert radar.calibrate(1.0) == 1
    target.rssi = -82
    assert radar.calibrate(3.0) == 2
    assert 2.0 < radar.path_loss < 3.5
    assert -90 < radar.tx_power < -40


def test_trend_and_zone_helpers():
    assert peopleradar.zone_for(0.8) == "near"
    assert peopleradar.zone_for(2.0) == "room"
    assert peopleradar.zone_for(5.0) == "far"
    assert peopleradar.trend_text(-1.0) == "closing"
    assert peopleradar.trend_text(1.0) == "leaving"
    assert peopleradar.trend_text(0.0) == "steady"


def test_motion_sampler_reacts_to_rssi_change(monkeypatch):
    radar = peopleradar.PeopleRadar(sim=False)
    radar.iface = "wlan0"
    values = iter([-50] * 14 + [-58, -45, -60, -43, -57, -44] * 5)
    monkeypatch.setattr(peopleradar, "_read_rssi", lambda _iface: next(values, -50))
    for _ in range(40):
        radar._sample()
    snap = radar.snapshot()
    assert snap["motion"] > 0
    assert snap["motion_label"] in ("STILL", "MOTION", "ACTIVE")
    assert snap["quality"] > 0
