"""Nightrider wardrive backend, CSV and screen tests."""

from __future__ import annotations

import csv
import time
from types import SimpleNamespace

from cinder.hardware import nightrider, wardrive, wifi


class FakeGps:
    def __init__(self):
        self.fix_value = wardrive.GpsFix(40.0, -75.0, 12.5, 4.0, "phone")
        self.last_error = ""

    def fix(self):
        return self.fix_value

    def fresh(self):
        return True

    def age(self):
        return 2.0

    def status(self):
        return "LOCK 40.00000,-75.00000 phone 2s"


class FakeWifi:
    error = ""

    def snapshot(self):
        return []


class FakeBle:
    error = ""

    def snapshot(self):
        return []


def _paths(tmp_path):
    return SimpleNamespace(data=tmp_path)


def test_ble_row_has_wigle_columns():
    device = nightrider.BleObservation("AA:BB:CC:DD:EE:FF", "Watch", -55)
    fix = wardrive.GpsFix(40.0, -75.0, 12.5, 4.0, "phone")
    row = wardrive._ble_row(device, fix)
    assert len(row) == 14
    assert row[0] == "AA:BB:CC:DD:EE:FF"
    assert row[1] == "Watch"
    assert row[6] == "-55"
    assert row[-1] == "BLE"


def test_recorder_writes_wifi_and_ble(tmp_path):
    paths = _paths(tmp_path)
    gps = FakeGps()
    recorder = nightrider.NightriderRecorder(paths, FakeWifi(), FakeBle(), gps)
    target = tmp_path / "rows.csv"
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        ap = wifi.ScanEntry("02:11:22:33:44:55", "FIELD-LAB", -42, "6",
                            "2437", "WPA2")
        assert recorder._record_wifi(writer, ap, gps.fix_value)
        assert not recorder._record_wifi(writer, ap, gps.fix_value)
        device = nightrider.BleObservation("AA:BB:CC:DD:EE:FF", "Watch", -55)
        assert recorder._record_ble(writer, device, gps.fix_value)
    lines = target.read_text().splitlines()
    assert len(lines) == 2
    assert lines[0].endswith("WIFI")
    assert lines[1].endswith("BLE")
    assert recorder.rows == 2
    assert len(recorder.wifi_seen) == 1
    assert len(recorder.ble_seen) == 1
    feed = recorder.feed()
    assert {row["type"] for row in feed} == {"WIFI", "BLE"}


def test_moving_wardrive_ignores_stale_observations(tmp_path):
    from cinder.hardware import wifi

    paths = _paths(tmp_path)
    gps = FakeGps()
    recorder = nightrider.NightriderRecorder(paths, FakeWifi(), FakeBle(), gps)
    target = tmp_path / "moving.csv"
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        old_ap = wifi.ScanEntry("02:11:22:33:44:55", "OLD", -80, "6",
                                "2437", "WPA2",
                                last_seen=time.monotonic() - 30)
        assert not recorder._record_wifi(writer, old_ap, gps.fix_value)
        live_ap = wifi.ScanEntry("02:11:22:33:44:66", "LIVE", -42, "6",
                                 "2437", "WPA2",
                                 last_seen=time.monotonic())
        assert recorder._record_wifi(writer, live_ap, gps.fix_value)
        old_ble = nightrider.BleObservation(
            "AA:BB:CC:DD:EE:01", "Old", -70,
            last_seen=time.time() - 90)
        assert not recorder._record_ble(writer, old_ble, gps.fix_value)
        live_ble = nightrider.BleObservation(
            "AA:BB:CC:DD:EE:02", "Live", -55, last_seen=time.time())
        assert recorder._record_ble(writer, live_ble, gps.fix_value)
    assert recorder.rows == 2
    assert len(recorder.wifi_seen) == 1
    assert len(recorder.ble_seen) == 1


def test_gps_page_keeps_watch_alive(tmp_path):
    paths = _paths(tmp_path)
    gps = wardrive.GpsReader()
    page = wardrive._gps_page(wardrive.WardriveWeb(paths, gps))
    assert "wakeLock" in page
    assert "watchPosition" in page
    assert "visibilitychange" in page
    assert "NO UPDATES" in page


def test_gps_source_policy(monkeypatch):
    from cinder.hardware import wardrive

    def dongle_fix(timeout=1.2, wanted=None):
        fix = wardrive.GpsFix(41.0, -76.0, 10.0, 4.0, "dongle")
        return fix if wanted is None or wanted(fix) else None

    monkeypatch.setattr(wardrive, "_gpsd_fix", dongle_fix)
    gps = wardrive.GpsReader(max_age=0.1, source="phone")
    gps.phone_update(40.0, -75.0, 5.0)
    assert gps.fix().source == "phone"
    time.sleep(0.2)
    assert gps.fix() is None  # phone-only never falls back to gpsd

    gps = wardrive.GpsReader(max_age=30.0, source="dongle")
    gps.phone_update(40.0, -75.0, 5.0)
    assert gps.fix().source == "dongle"
    assert gps.fresh()
    assert "dongle" in gps.status()

    gps = wardrive.GpsReader(max_age=0.1, source="auto")
    gps.phone_update(40.0, -75.0, 5.0)
    assert gps.fix().source == "phone"
    time.sleep(0.2)
    assert gps.fix().source == "dongle"


def test_gps_cap_source(monkeypatch):
    from cinder.hardware import wardrive

    def cap_fix(timeout=1.2, wanted=None):
        fix = wardrive.GpsFix(42.0, -77.0, 10.0, 4.0, "cap")
        return fix if wanted is None or wanted(fix) else None

    monkeypatch.setattr(wardrive, "_gpsd_fix", cap_fix)
    gps = wardrive.GpsReader(max_age=30.0, source="cap")
    assert gps.fix().source == "cap"
    assert "LoRa cap" in gps.status()
    other = wardrive.GpsReader(max_age=30.0, source="dongle")
    assert other.fix() is None


def test_gps_dongle_helpers(monkeypatch):
    from cinder.hardware import wardrive
    monkeypatch.setattr(wardrive, "serial_gps_devices", lambda: [])
    monkeypatch.setattr(wardrive, "cap_gps_present", lambda: False)
    assert wardrive.ensure_gpsd()[0] is False
    assert wardrive.ensure_gpsd(restart=True, source="dongle")[0] is False
    assert wardrive.gps_devices_for("cap") == []
    assert wardrive.gps_devices_for("auto") == []
    status = wardrive.gps_dongle_status()
    assert "gpsd" in status and "devices" in status and "cap" in status


def test_gps_device_selection(monkeypatch):
    from cinder.hardware import wardrive
    monkeypatch.setattr(
        wardrive, "serial_gps_devices", lambda: ["/dev/ttyUSB0"])
    monkeypatch.setattr(wardrive, "cap_gps_present", lambda: True)
    monkeypatch.setattr(wardrive, "cap_gps_device", lambda: "/dev/ttyS0")
    assert wardrive.gps_devices_for("dongle") == ["/dev/ttyUSB0"]
    assert wardrive.gps_devices_for("cap") == ["/dev/ttyS0"]
    assert wardrive.gps_devices_for("auto") == ["/dev/ttyUSB0"]
    monkeypatch.setattr(wardrive, "serial_gps_devices", lambda: [])
    assert wardrive.gps_devices_for("auto") == ["/dev/ttyS0"]


def test_ensure_gpsd_routes_selected_receiver(monkeypatch):
    from cinder.hardware import wardrive
    monkeypatch.setattr(
        wardrive, "serial_gps_devices", lambda: ["/dev/ttyUSB0"])
    monkeypatch.setattr(wardrive, "cap_gps_present", lambda: True)
    monkeypatch.setattr(wardrive, "cap_gps_device", lambda: "/dev/ttyS0")
    monkeypatch.setattr(wardrive, "tool", lambda name: "/usr/bin/gpsd")

    class FakePopen:
        calls = []

        def __init__(self, argv, **kwargs):
            FakePopen.calls.append(argv)

    monkeypatch.setattr(wardrive.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(wardrive.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(wardrive, "_gpsd_pids", lambda: [])
    prepared = []
    monkeypatch.setattr(
        wardrive, "prepare_cap_gps",
        lambda device=None, wake=True: (
            prepared.append(device) or (True, "ready")))

    def run(source, expected):
        FakePopen.calls.clear()
        prepared.clear()
        states = iter([False, True])
        monkeypatch.setattr(wardrive, "gpsd_running",
                            lambda: next(states, True))
        ok, message = wardrive.ensure_gpsd(restart=True, source=source)
        assert ok, message
        assert FakePopen.calls[0] == expected
        if "/dev/ttyS0" in expected:
            assert prepared == ["/dev/ttyS0"]
        else:
            assert prepared == []

    base = ["gpsd", "-n", "-F", "/run/gpsd.sock"]
    run("cap", base + ["-s", "115200", "/dev/ttyS0"])
    run("dongle", base + ["/dev/ttyUSB0"])
    run("auto", base + ["/dev/ttyUSB0"])


def test_gps_staleness_and_manual_fix():
    gps = wardrive.GpsReader(max_age=0.1)
    gps.phone_update(40.0, -75.0, 5.0)
    assert gps.fresh()
    time.sleep(0.2)
    assert not gps.fresh()
    assert gps.fix() is None
    gps.manual_update(41.0, -76.0, 3.0)
    assert gps.fresh()
    assert gps.fix() is not None
    assert "LOCK" in gps.status()
    assert "manual" in gps.status()


def test_nightrider_session_status_without_hardware(tmp_path):
    session = nightrider.NightriderSession(_paths(tmp_path), wifi_iface="wlan0")
    status = session.status()
    assert status["wifi"] == 0
    assert status["ble"] == 0
    assert status["rows"] == 0
    assert "gps" in status
    assert status["iface"] == "wlan0"
    session.stop()


def test_nightrider_screen_and_pages(tmp_path):
    from cinder.app import App
    from cinder.screens.home import HomeScreen, _make_screen

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        screen = _make_screen(app, "nightrider")
        assert screen is not None
        app.push(screen)
        app.draw()
        assert screen.title == "Nightrider"

        paths = _paths(tmp_path / "data")
        gps = wardrive.GpsReader()
        gps.phone_update(40.0, -75.0, 6.0)
        web = wardrive.WardriveWeb(
            paths, gps, stats=lambda: {
                "running": True, "wifi": 3, "ble": 2, "open": 1,
                "rows": 9, "file": "wardrive-test.csv",
                "gps": gps.status(), "feed": [
                    {"type": "WIFI", "name": "FIELD-LAB",
                     "mac": "02:11:22:33:44:55", "dbm": -42,
                     "channel": "6", "security": "WPA2"},
                ],
            })
        keys_page = wardrive._keys_page(web)
        gps_page = wardrive._gps_page(web)
        assert "Nightrider" in keys_page
        assert "FIELD-LAB" in keys_page
        assert "WDGWars" in keys_page
        assert "Upload to WiGLE + WDGWars" in keys_page
        assert "START GPS" in gps_page
        assert "wakeLock" in gps_page
    finally:
        app.shutdown()


def test_nightrider_w_opens_the_cinder_web_ui(tmp_path):
    from cinder.app import App
    from cinder.input.keys import KeyEvent
    from cinder.screens.home import HomeScreen, _make_screen

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        app.webui = SimpleNamespace(running=True, primary_url="http://192.168.1.2:8081",
                                    stop=lambda: None)
        screen = _make_screen(app, "nightrider")
        app.push(screen)
        assert screen.on_key(KeyEvent("w")) is True
        assert app.screen.title == "Cinder web UI"
    finally:
        app.shutdown()


def test_gps_query_parser():
    lat, lon, acc, alt, manual = wardrive._gps_values({
        "lat": ["40.1"], "lon": ["-75.2"], "accuracy": ["6"],
        "altitude": ["12"], "manual": ["1"],
    })
    assert (lat, lon, acc, alt, manual) == (40.1, -75.2, 6.0, 12.0, True)
    lat, lon, acc, alt, manual = wardrive._gps_values({
        "lat": ["40"], "lon": ["-75"],
    })
    assert (acc, alt, manual) == (0.0, 0.0, False)


def test_nightrider_gps_shortcut_and_session_source(tmp_path):
    from cinder.app import App
    from cinder.input.keys import KeyEvent
    from cinder.screens.home import HomeScreen
    from cinder.screens.nightrider import NightriderScreen

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        screen = NightriderScreen(app)
        app.push(screen)
        before = app.settings.gps_source
        assert screen.on_key(KeyEvent("g")) is True
        assert app.settings.gps_source != before
        session = nightrider.NightriderSession(
            _paths(tmp_path / "data"), wifi_iface="wlan0", gps_source="dongle")
        assert session.status()["gps_source"] == "dongle"
        session.stop()
    finally:
        app.shutdown()


def test_nightrider_f_key_opens_files(tmp_path):
    from cinder.app import App
    from cinder.hardware import wardrive
    from cinder.input.keys import KeyEvent
    from cinder.screens.home import HomeScreen, _make_screen

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        root = wardrive.wardrive_dir(app.paths)
        root.mkdir(parents=True, exist_ok=True)
        (root / "wardrive-20260101-000000.csv").write_text("x")
        app.replace_root(HomeScreen(app))
        screen = _make_screen(app, "nightrider")
        app.push(screen)
        assert app.handle_key(KeyEvent("f")) is True
        assert app.screen.title == "Wardrive files"
    finally:
        app.shutdown()


def test_files_screen_lists_and_deletes(tmp_path):
    from cinder.app import App
    from cinder.hardware import wardrive
    from cinder.screens.home import HomeScreen
    from cinder.screens.nightrider import NightriderFilesScreen

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        root = wardrive.wardrive_dir(app.paths)
        root.mkdir(parents=True, exist_ok=True)
        first = root / "wardrive-20260101-000000.csv"
        first.write_text("one")
        app.replace_root(HomeScreen(app))
        screen = NightriderFilesScreen(app)
        app.push(screen)
        assert len(screen.menu.items) == 1
        app.draw()
        screen._do_delete(first)
        assert not first.exists()
        assert screen.menu.items == []
    finally:
        app.shutdown()


def test_nightrider_start_starts_gpsd_for_dongle(tmp_path, monkeypatch):
    from cinder.app import App
    from cinder.screens.home import HomeScreen
    from cinder.screens.nightrider import NightriderScreen

    calls = []

    class FakeSession:
        def __init__(self, paths, gps_source="auto", wait_for_fix=False,
                     wifi_mode="auto"):
            self.gps_source = gps_source
            self.running = True
            self.error = ""

        def start(self):
            return True

        def stop(self):
            self.running = False

        def set_gps_source(self, source):
            self.gps_source = source

        def status(self):
            return {"file": "", "gps_source": self.gps_source,
                    "gps_fresh": False}

    monkeypatch.setattr(wardrive, "ensure_gpsd",
                        lambda restart=False, source="auto": (
                            calls.append((restart, source)) or (True, "ready")))
    monkeypatch.setattr(nightrider, "NightriderSession", FakeSession)
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        app.settings.gps_source = "dongle"
        screen = NightriderScreen(app)
        app.push(screen)
        screen._start()
        assert calls == [(True, "dongle")]
        assert isinstance(app.nightrider_session, FakeSession)
        assert app.nightrider_session.gps_source == "dongle"
    finally:
        app.shutdown()


def test_nightrider_start_refuses_missing_dongle(tmp_path, monkeypatch):
    from cinder.app import App
    from cinder.screens.home import HomeScreen
    from cinder.screens.nightrider import NightriderScreen

    monkeypatch.setattr(wardrive, "ensure_gpsd",
                        lambda restart=False, source="auto": (
                            False, "no USB GPS dongle found"))
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        app.settings.gps_source = "dongle"
        screen = NightriderScreen(app)
        app.push(screen)
        screen._start()
        assert app.nightrider_session is None
    finally:
        app.shutdown()


def test_nightrider_r_reconnects_selected_gps(tmp_path, monkeypatch):
    from cinder.app import App
    from cinder.screens.home import HomeScreen
    from cinder.screens.nightrider import NightriderScreen

    calls = []
    monkeypatch.setattr(wardrive, "set_gps_source",
                        lambda paths, settings, source, restart=True: (
                            calls.append((source, restart)) or (True, "GPS ok")))
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        app.settings.gps_source = "dongle"
        screen = NightriderScreen(app)
        app.push(screen)
        assert screen.on_key(__import__("cinder.input.keys", fromlist=["KeyEvent"]).KeyEvent("r"))
        assert calls == [("dongle", True)]
    finally:
        app.shutdown()


def _wardrive_csv(tmp_path, name="wardrive-20261218-120000.csv"):
    root = tmp_path / "wardrive"
    root.mkdir(parents=True, exist_ok=True)
    path = root / name
    path.write_text(
        "WigleWifi-1.6,appRelease=CINDER\n"
        + wardrive.CSV_HEADER + "\n"
        "aa:bb:cc:dd:ee:ff,TestNet,[WPA2][ESS],2026-12-18 12:00:00,"
        "6,2437,-40,1.0,2.0,3.0,5.0,,,WIFI\n", encoding="utf-8")
    return path


def test_nightrider_upload_requires_saved_keys(tmp_path):
    from cinder.app import App
    from cinder.screens.home import HomeScreen
    from cinder.screens.nightrider import NightriderScreen

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        _wardrive_csv(app.paths.data)
        app.replace_root(HomeScreen(app))
        screen = NightriderScreen(app)
        app.push(screen)
        screen._upload()
        assert "keys" in app.toast_text.lower()
        assert app.screen is screen
    finally:
        app.shutdown()


def test_nightrider_upload_refuses_active_recording(tmp_path):
    from cinder.app import App
    from cinder.screens.home import HomeScreen
    from cinder.screens.nightrider import NightriderScreen

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        path = _wardrive_csv(app.paths.data)
        app.nightrider_session = SimpleNamespace(
            running=True, status=lambda: {"file": path.name})
        app.replace_root(HomeScreen(app))
        screen = NightriderScreen(app)
        app.push(screen)
        screen._upload()
        assert "stop nightrider" in app.toast_text.lower()
        assert app.screen is screen
    finally:
        app.shutdown()


def test_nightrider_upload_shows_live_output_and_result(tmp_path, monkeypatch):
    from cinder.app import App
    from cinder.screens.dialogs import OutputScreen
    from cinder.screens.home import HomeScreen
    from cinder.screens.nightrider import NightriderScreen

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        path = _wardrive_csv(app.paths.data)
        monkeypatch.setattr(
            wardrive, "upload_key_status",
            lambda paths: {"wigle": True, "wdgwars": True,
                           "wdgwars_valid": True})

        def fake_upload_both(paths, target, job=None):
            if job is not None:
                job.log("fake upload running")
            return True, "WiGLE: OK — accepted\nWDGWars: FAIL — offline"

        monkeypatch.setattr(wardrive, "upload_both", fake_upload_both)
        app.replace_root(HomeScreen(app))
        screen = NightriderScreen(app)
        app.push(screen)
        screen._do_upload(path)
        out = app.screen
        assert isinstance(out, OutputScreen)
        deadline = time.monotonic() + 3
        while out.job is not None and not out.job.done \
                and time.monotonic() < deadline:
            time.sleep(0.01)
        assert out.job is not None and out.job.done
        out.on_tick(time.monotonic())
        assert any("fake upload running" in line for line in out.lines)
        assert any("upload finished" in line for line in out.lines)
        assert "WiGLE" in app.toast_text
    finally:
        app.shutdown()
