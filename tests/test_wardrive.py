"""WiGLE wardriving CSV/GPS/credentials and screen tests."""

from __future__ import annotations

from types import SimpleNamespace

from cinder.hardware import recon, wardrive


def test_auth_mode_and_frequency():
    assert "WPA2" in wardrive.auth_mode("WPA2")
    assert "WPA3" in wardrive.auth_mode("WPA3")
    assert "ESS" in wardrive.auth_mode("open")
    assert wardrive.frequency("6") == "2437"
    assert wardrive.frequency("36") == "5180"
    assert wardrive.frequency("6", 2437) == "2437"


def test_credentials_round_trip(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    target = wardrive.save_credentials(paths, "api-name", "api-token", True)
    assert target.exists()
    assert (target.stat().st_mode & 0o777) == 0o600
    data = wardrive.load_credentials(paths)
    assert data == {"name": "api-name", "token": "api-token", "donate": True}


def test_phone_gps_update():
    gps = wardrive.GpsReader()
    gps.phone_update(40.1, -75.2, 8)
    status = gps.status()
    assert "40.10000" in status
    assert "phone" in status


def test_csv_row_has_wigle_columns():
    ap = recon.AP(bssid="02:11:22:33:44:55", ssid="FIELD-LAB",
                  channel="6", frequency=2437, dbm=-42, security="WPA2")
    fix = wardrive.GpsFix(40.0, -75.0, 12.5, 4.0, "phone")
    row = wardrive._row(ap, fix)
    assert len(row) == 14
    assert row[0] == "02:11:22:33:44:55"
    assert row[1] == "FIELD-LAB"
    assert row[4] == "6"
    assert row[5] == "2437"
    assert row[6] == "-42"
    assert row[-1] == "WIFI"


def test_wardrive_screens_construct(tmp_path):
    from cinder.app import App
    from cinder.screens.home import HomeScreen
    from cinder.screens.wardrive import WardriveQRCodeScreen, WardriveScreen

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        app.recon_scanner = recon.sim_scanner()
        screen = WardriveScreen(app)
        app.push(screen)
        app.draw()
        assert any(item.label == "Start wardriving" for item in screen.all_items)
        qr = WardriveQRCodeScreen(app, "Phone GPS",
                                  "https://192.168.1.2:8443/gps?token=x")
        app.push(qr)
        app.draw()
        app.pop()
    finally:
        app.shutdown()


def test_wdgwars_key_round_trip(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    key = "a" * 64
    target = wardrive.save_wdgwars_key(paths, key)
    assert target.exists()
    assert (target.stat().st_mode & 0o777) == 0o600
    assert wardrive.load_wdgwars_key(paths) == key


def test_wdgwars_upload_requires_a_key(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    ok, message = wardrive.upload_wdgwars(paths)
    assert not ok
    assert "key not set" in message.lower()


def test_wdgwars_rejects_a_short_key(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    wardrive.save_wdgwars_key(paths, "abc")
    ok, message = wardrive.upload_wdgwars(paths)
    assert not ok
    assert "64 hex" in message


def test_wifi_only_csv_filters_ble_rows(tmp_path):
    csv_path = tmp_path / "mixed.csv"
    csv_path.write_text(
        "WigleWifi-1.6,appRelease=test\n"
        "MAC,SSID,AuthMode,FirstSeen,Channel,Frequency,RSSI,CurrentLatitude,"
        "CurrentLongitude,AltitudeMeters,AccuracyMeters,RCOIs,MfgrId,Type\n"
        "02:11:22:33:44:55,LAB,[ESS],2026-01-01 00:00:00,6,2437,-42,"
        "40.0,-75.0,0,5,,,WIFI\n"
        "AA:BB:CC:DD:EE:FF,Watch,,2026-01-01 00:00:00,,,-55,"
        "40.0,-75.0,0,5,,,BLE\n", encoding="utf-8")
    filtered, temporary = wardrive._wifi_only_csv(csv_path)
    assert temporary and filtered is not None
    text = filtered.read_text()
    assert ",WIFI" in text and ",BLE" not in text
    filtered.unlink()


def test_upload_both_tries_both_services(monkeypatch, tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    calls = []

    def wigle(_paths, _csv, _job=None):
        calls.append("wigle")
        return True, "wigle accepted"

    def wdg(_paths, _csv, _job=None):
        calls.append("wdg")
        return False, "wdg rejected"

    monkeypatch.setattr(wardrive, "upload", wigle)
    monkeypatch.setattr(wardrive, "upload_wdgwars", wdg)
    ok, summary = wardrive.upload_both(paths, None)
    assert calls == ["wigle", "wdg"]
    assert ok
    assert "WiGLE: OK" in summary
    assert "WDGWars: FAIL" in summary


def test_wardrive_file_lookup_rejects_traversal(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    root = wardrive.wardrive_dir(paths)
    root.mkdir(parents=True, exist_ok=True)
    good = root / "wardrive-20260101-000000.csv"
    good.write_text("x")
    assert wardrive.find_file(paths, good.name) == good
    assert wardrive.find_file(paths, "../wigle.json") is None
    assert wardrive.find_file(paths, "wigle.json") is None
    assert wardrive.find_file(paths, str(good)) is None
    rows = wardrive.file_rows(paths)
    assert rows and rows[0]["name"] == good.name and rows[0]["size"] == 1


def test_set_gps_source_starts_gpsd_and_saves(tmp_path, monkeypatch):
    calls = []
    saved = []
    monkeypatch.setattr(wardrive, "ensure_gpsd",
                        lambda restart=False, source="auto": (
                            calls.append((restart, source)) or (True, "ready")))
    monkeypatch.setattr(wardrive, "serial_gps_devices",
                        lambda: ["/dev/ttyUSB0"])
    monkeypatch.setattr("cinder.config.save_settings",
                        lambda paths, settings: saved.append(settings.gps_source))
    settings = SimpleNamespace(gps_source="auto")
    ok, message = wardrive.set_gps_source(
        SimpleNamespace(data=tmp_path, settings=tmp_path / "settings.json"),
        settings, "dongle")
    assert ok
    assert calls == [(True, "dongle")]
    assert settings.gps_source == "dongle"
    assert saved == ["dongle"]


def test_set_gps_source_rejects_missing_dongle(tmp_path, monkeypatch):
    monkeypatch.setattr(wardrive, "serial_gps_devices", lambda: [])
    settings = SimpleNamespace(gps_source="auto")
    ok, message = wardrive.set_gps_source(
        SimpleNamespace(data=tmp_path, settings=tmp_path / "settings.json"),
        settings, "dongle")
    assert not ok
    assert "not detected" in message
    assert settings.gps_source == "auto"


def test_upload_rejects_csv_without_rows(tmp_path, monkeypatch):
    root = wardrive.wardrive_dir(SimpleNamespace(data=tmp_path))
    root.mkdir(parents=True)
    target = root / "wardrive-20260101-000000.csv"
    target.write_text(
        "WigleWifi-1.6,appRelease=CINDER\n" + wardrive.CSV_HEADER + "\n",
        encoding="utf-8")
    wardrive.save_credentials(SimpleNamespace(data=tmp_path),
                              "name", "token")
    monkeypatch.setattr(wardrive, "tool", lambda name: "/usr/bin/curl")
    ok, message = wardrive.upload(SimpleNamespace(data=tmp_path), target)
    assert not ok
    assert "no observations" in message


def test_gps_diagnostics_parses_sky_and_antenna(monkeypatch):
    class FakeSock:
        def __init__(self):
            self.chunks = [
                b'{"class":"SKY","satellites":[{"used":true},{"used":false}]}\n'
                b'$GPTXT,01,01,02,ANTSTATUS=OPEN*2B\n'
                b'{"class":"DEVICES","devices":[{"subtype":"Quectel-LC86LIC,x"}]}\n'
            ]

        def sendall(self, data):
            self.sent = data

        def recv(self, size):
            return self.chunks.pop(0) if self.chunks else b""

        def close(self):
            pass

    monkeypatch.setattr(wardrive, "_gpsd_connect", lambda timeout=0.4: FakeSock())
    reader = wardrive.GpsReader()
    data = reader.diagnostics(max_age=0)
    assert data["satellites"] == 2
    assert data["used"] == 1
    assert data["antenna"] == "OPEN"
    assert data["driver"] == "Quectel-LC86LIC"


def test_gpsd_connect_prefers_tcp(monkeypatch):
    sentinel = object()
    monkeypatch.setattr(wardrive, "_gpsd_pids", lambda: [123])
    monkeypatch.setattr(wardrive.socket, "create_connection",
                        lambda address, timeout=0: sentinel)
    assert wardrive._gpsd_connect() is sentinel


def test_gpsd_fix_waits_through_a_socket_timeout(monkeypatch):
    class FakeSock:
        def __init__(self):
            self.calls = 0

        def sendall(self, data):
            pass

        def recv(self, size):
            self.calls += 1
            if self.calls == 1:
                raise TimeoutError
            if self.calls == 2:
                return (b'{"class":"TPV","lat":40.0,"lon":-75.0,'
                        b'"alt":10.0,"epy":4.0}\n')
            return b""

        def close(self):
            pass

    monkeypatch.setattr(wardrive, "_gpsd_connect", lambda timeout=0.4: FakeSock())
    fix = wardrive._gpsd_fix(timeout=1.0)
    assert fix is not None
    assert fix.lat == 40.0
    assert fix.lon == -75.0


def test_cap_power_enables_rails_without_disabling_them(tmp_path, monkeypatch):
    from cinder.hardware import cappower

    ext = tmp_path / "ext_5v_out"
    grove = tmp_path / "grove_5v_out"
    ext.write_text("0\n", encoding="ascii")
    grove.write_text("0\n", encoding="ascii")
    monkeypatch.setattr(cappower, "LEDS", (str(ext), str(grove)))
    monkeypatch.setattr(cappower, "SETTLE_SECONDS", 0)
    assert cappower.enable_cap_power() is True
    assert ext.read_text().strip() == "1"
    assert grove.read_text().strip() == "1"
    assert cappower.cap_power_enabled() is True
    status = cappower.cap_power_status()
    assert status["available"] is True and status["on"] is True
    ext.write_text("0\n", encoding="ascii")
    assert cappower.enable_cap_power() is True
    assert ext.read_text().strip() == "1"


def test_lora_cap_power_keeps_shared_rail_on(monkeypatch):
    from cinder.hardware import cappower, lora

    monkeypatch.setattr(cappower, "enable_cap_power", lambda: True)
    power = lora.CapPower()
    assert power.enable() is True
    assert power.on is True
    power.disable()
    assert power.on is False
    assert not hasattr(power, "saved")


def test_prepare_cap_gps_configures_uart_and_wakes(tmp_path, monkeypatch):
    import os
    import pty
    import select

    master, slave = pty.openpty()
    try:
        path = os.ttyname(slave)
        ok, message = wardrive.prepare_cap_gps(path, wake=True)
        assert ok, message
        ready, _w, _x = select.select([master], [], [], 1.0)
        assert master in ready
        assert os.read(master, 64) == wardrive.CAP_GPS_WAKE
    finally:
        os.close(master)
        os.close(slave)


def test_cap_gps_device_falls_back_when_serial0_is_absent(tmp_path, monkeypatch):
    tty = tmp_path / "ttyS0"
    tty.write_text("")
    monkeypatch.setattr(
        wardrive, "CAP_GPS_DEVICES", (str(tmp_path / "missing"), str(tty)))
    assert wardrive.cap_gps_device() == str(tty.resolve())


def test_cap_gps_present_powers_cap_before_antenna_probe(monkeypatch):
    from cinder.hardware import cappower, lora

    calls = []
    monkeypatch.setattr(
        cappower, "enable_cap_power",
        lambda: calls.append("power") or True)

    def present(self):
        calls.append("antenna")
        return True

    monkeypatch.setattr(lora.Pi4ioAntenna, "present", present)
    monkeypatch.setattr(wardrive, "_cap_nmea_at", 0.0)
    monkeypatch.setattr(wardrive, "_cap_nmea_value", False)
    assert wardrive.cap_gps_present() is True
    assert calls == ["power", "antenna"]


def test_cap_gps_present_accepts_live_nmea_fallback(monkeypatch):
    from cinder.hardware import cappower, lora

    monkeypatch.setattr(cappower, "enable_cap_power", lambda: True)
    monkeypatch.setattr(lora.Pi4ioAntenna, "present", lambda self: False)
    monkeypatch.setattr(wardrive, "gpsd_running", lambda: False)
    monkeypatch.setattr(wardrive, "serial_nmea_seen", lambda timeout=0.45: True)
    monkeypatch.setattr(wardrive, "_cap_nmea_at", 0.0)
    monkeypatch.setattr(wardrive, "_cap_nmea_value", False)
    assert wardrive.cap_gps_present() is True


def test_gps_hotplug_starts_without_initial_delay(tmp_path, monkeypatch):
    from cinder.app import App

    calls = []
    monkeypatch.setattr(wardrive, "serial_gps_devices", lambda: [])
    monkeypatch.setattr(wardrive, "cap_gps_present", lambda: True)
    monkeypatch.setattr(wardrive, "gpsd_running", lambda: False)
    monkeypatch.setattr(
        wardrive, "ensure_gpsd",
        lambda restart=False, source="auto": (
            calls.append((restart, source)) or (True, "started on cap")))

    class StopEvent:
        def __init__(self):
            self.waits = []

        def is_set(self):
            return False

        def wait(self, timeout):
            self.waits.append(timeout)
            return True

    fake = SimpleNamespace(
        settings=SimpleNamespace(gps_source="auto", wardrive_auto_gpsd=True),
        log=SimpleNamespace(event=lambda *a, **k: None),
        _gps_stop=StopEvent(),
    )
    fake._gps_hotplug_once = lambda last: App._gps_hotplug_once(fake, last)
    App._gps_hotplug_loop(fake)
    assert calls == [(False, "auto")]
    assert fake._gps_stop.waits == [2.0]


def test_upload_uses_connect_timeout(tmp_path, monkeypatch):
    paths = SimpleNamespace(data=tmp_path)
    root = wardrive.wardrive_dir(paths)
    root.mkdir(parents=True)
    target = root / "wardrive-20261218-120000.csv"
    target.write_text(
        "WigleWifi-1.6,appRelease=CINDER\n" + wardrive.CSV_HEADER + "\n"
        "aa:bb:cc:dd:ee:ff,Test,[ESS],2026-12-18 12:00:00,6,2437,-40,"
        "1.0,2.0,3.0,5.0,,,WIFI\n", encoding="utf-8")
    wardrive.save_credentials(paths, "api-name", "api-token")
    wardrive.save_wdgwars_key(paths, "a" * 64)
    calls = []

    def fake_run(argv, timeout=8.0, input_text=None):
        calls.append(argv)
        return 0, '{"success": true, "ok": true, "message": "ok"}', ""

    monkeypatch.setattr(wardrive, "run", fake_run)
    monkeypatch.setattr(wardrive, "tool", lambda name: "/usr/bin/curl")
    assert wardrive.upload(paths, target)[0] is True
    assert wardrive.upload_wdgwars(paths, target)[0] is True
    for argv in calls:
        assert "--connect-timeout" in argv
        assert argv[argv.index("--connect-timeout") + 1] == "10"


def test_upload_queue_duplicate_response_clears_item(tmp_path, monkeypatch):
    from cinder.hardware import upload_queue

    paths = SimpleNamespace(data=tmp_path)
    root = wardrive.wardrive_dir(paths)
    root.mkdir(parents=True)
    target = root / "wardrive-20261218-120000.csv"
    target.write_text(
        "WigleWifi-1.6,appRelease=CINDER\n" + wardrive.CSV_HEADER + "\n"
        "aa:bb:cc:dd:ee:ff,Test,[ESS],2026-12-18 12:00:00,6,2437,-40,"
        "1.0,2.0,3.0,5.0,,,WIFI\n", encoding="utf-8")
    upload_queue.enqueue(paths, target.name)
    monkeypatch.setattr(
        wardrive, "upload",
        lambda paths, csv_path, job=None: (
            False, "This file was already uploaded on 2026-12-18."))
    monkeypatch.setattr(
        wardrive, "upload_wdgwars",
        lambda paths, csv_path, job=None: (
            False, "This file was already uploaded. Same byte-for-byte content."))
    item = upload_queue.load(paths)[0]
    state, ok, message = upload_queue.process_item(paths, item)
    assert state == "done" and ok is True
    assert "WiGLE OK" in message and "WDGWars OK" in message


def test_upload_queue_record_upload_removes_only_full_success(tmp_path):
    from cinder.hardware import upload_queue

    paths = SimpleNamespace(data=tmp_path)
    root = wardrive.wardrive_dir(paths)
    root.mkdir(parents=True)
    target = root / "wardrive-20261218-120000.csv"
    target.write_text(
        "WigleWifi-1.6,appRelease=CINDER\n" + wardrive.CSV_HEADER + "\n"
        "aa:bb:cc:dd:ee:ff,Test,[ESS],2026-12-18 12:00:00,6,2437,-40,"
        "1.0,2.0,3.0,5.0,,,WIFI\n", encoding="utf-8")
    upload_queue.enqueue(paths, target.name)
    assert upload_queue.record_upload(
        paths, target, True,
        "WiGLE: OK — accepted\nWDGWars: FAIL — offline") is True
    assert upload_queue.pending_count(paths) == 1
    assert upload_queue.record_upload(
        paths, target, True,
        "WiGLE: OK — accepted\nWDGWars: OK — accepted") is False
    assert upload_queue.pending_count(paths) == 0
