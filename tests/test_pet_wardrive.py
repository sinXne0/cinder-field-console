"""Pet wardriving controls: start/stop, GPS source, uploads."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from cinder.hardware import nightrider, wardrive
from cinder.hardware.pet_wardrive import PetWardrive


class _Log:
    def __init__(self):
        self.listener = None
        self.events = []

    def event(self, kind, message, **fields):
        self.events.append((kind, message, fields))


def _paths(tmp_path):
    return SimpleNamespace(data=tmp_path, app=Path(__file__).resolve().parent.parent)


def _csv(tmp_path, name="wardrive-20261213-120000.csv"):
    root = tmp_path / "wardrive"
    root.mkdir(parents=True, exist_ok=True)
    path = root / name
    path.write_text(
        "WigleWifi-1.6,appRelease=CINDER\n"
        + wardrive.CSV_HEADER + "\n"
        "aa:bb:cc:dd:ee:ff,TestNet,[WPA2][ESS],2026-12-13 12:00:00,"
        "6,2437,-40,1.0,2.0,3.0,5.0,,,WIFI\n", encoding="utf-8")
    return path


class _FakeSession:
    def __init__(self, paths, gps_source="auto"):
        self.paths = paths
        self.gps_source = gps_source
        self.running = True
        self.stopped = False
        self.file = "wardrive-active.csv"

    def start(self):
        return True

    def stop(self):
        self.running = False
        self.stopped = True

    def set_gps_source(self, source):
        self.gps_source = source

    def status(self):
        return {
            "running": self.running,
            "file": self.file,
            "rows": 4,
            "wifi": 3,
            "ble": 1,
            "gps": "1.00000,2.00000 gpsd 0s LOCK [DONGLE]",
            "gps_fresh": True,
            "gps_source": self.gps_source,
        }


def test_start_uses_selected_dongle_and_gpsd(tmp_path, monkeypatch):
    seen = {}

    def fake_gpsd(restart=False, source="auto"):
        seen["restart"] = restart
        seen["source"] = source
        return True, "gpsd started on /dev/ttyUSB0"

    created = {}

    def fake_session(paths, gps_source="auto", wait_for_fix=False, wifi_mode="auto"):
        created["session"] = _FakeSession(paths, gps_source)
        return created["session"]

    monkeypatch.setattr(wardrive, "ensure_gpsd", fake_gpsd)
    monkeypatch.setattr(nightrider, "NightriderSession", fake_session)
    app = SimpleNamespace(nightrider_session=None)
    controller = PetWardrive(_paths(tmp_path),
                             SimpleNamespace(gps_source="dongle"), app)
    ok, message = controller.start()
    assert ok
    assert "dongle" in message
    assert seen == {"restart": True, "source": "dongle"}
    assert created["session"].gps_source == "dongle"
    assert app.nightrider_session is created["session"]


def test_auto_starts_with_phone_when_no_receiver(tmp_path, monkeypatch):
    monkeypatch.setattr(wardrive, "ensure_gpsd",
                        lambda restart=False, source="auto": (False, "none"))
    monkeypatch.setattr(nightrider, "NightriderSession",
                        lambda paths, gps_source="auto", wait_for_fix=False,
                        wifi_mode="auto": _FakeSession(paths, gps_source))
    app = SimpleNamespace(nightrider_session=None)
    controller = PetWardrive(_paths(tmp_path),
                             SimpleNamespace(gps_source="auto"), app)
    ok, message = controller.start()
    assert ok
    assert "phone GPS only" in message


def test_stop_marks_session_stopped(tmp_path, monkeypatch):
    session = _FakeSession(_paths(tmp_path))
    app = SimpleNamespace(nightrider_session=session)
    controller = PetWardrive(_paths(tmp_path),
                             SimpleNamespace(gps_source="auto"), app)
    ok, message = controller.stop()
    assert ok and session.stopped
    assert "stopped" in message
    assert controller.stop()[0] is False


def test_status_reports_recording_and_latest_csv(tmp_path, monkeypatch):
    active = _FakeSession(_paths(tmp_path))
    active.file = _csv(tmp_path).name
    app = SimpleNamespace(nightrider_session=active)
    controller = PetWardrive(_paths(tmp_path),
                             SimpleNamespace(gps_source="phone"), app)
    status = controller.status(max_age=0.0)
    assert status["running"] and status["rows"] == 4
    assert status["gps_fix"] is True
    assert status["latest_name"] == active.file
    assert status["uploadable"] is False
    assert "REC 4 rows" in controller.summary()


def test_upload_refuses_active_recording(tmp_path, monkeypatch):
    path = _csv(tmp_path)
    session = _FakeSession(_paths(tmp_path))
    session.file = path.name
    called = []
    monkeypatch.setattr(wardrive, "upload_both",
                        lambda *a, **k: called.append(True) or (True, "ok"))
    controller = PetWardrive(_paths(tmp_path),
                             SimpleNamespace(gps_source="auto"),
                             SimpleNamespace(nightrider_session=session))
    ok, message = controller.upload()
    assert ok is False
    assert "stop wardriving" in message
    assert called == []


def test_upload_uses_both_services_and_logs_event(tmp_path, monkeypatch):
    path = _csv(tmp_path)
    log = _Log()
    calls = []

    def fake_upload(paths, target, job=None):
        calls.append((target.name, job))
        return True, "WiGLE: OK — queued\nWDGWars: OK — accepted"

    monkeypatch.setattr(wardrive, "upload_both", fake_upload)
    app = SimpleNamespace(nightrider_session=None, log=log)
    controller = PetWardrive(_paths(tmp_path),
                             SimpleNamespace(gps_source="auto"), app)
    ok, message = controller.upload(job="job")
    assert ok
    assert "WiGLE: OK" in message and "WDGWars: OK" in message
    assert calls == [(path.name, "job")]
    assert log.events and log.events[-1][0] == "pet"
    assert log.events[-1][1] == "upload"
    assert log.events[-1][2]["ok"] is True


def test_credentials_status_without_printing_keys(tmp_path):
    root = tmp_path / "wardrive"
    root.mkdir(parents=True)
    (root / "wigle.json").write_text(json.dumps(
        {"name": "tester", "token": "secret-token"}), encoding="utf-8")
    (root / "wdgwars.json").write_text(json.dumps(
        {"key": "a" * 64}), encoding="utf-8")
    controller = PetWardrive(_paths(tmp_path),
                             SimpleNamespace(gps_source="auto"))
    creds = controller.credentials(max_age=0.0)
    assert creds["wigle"] is True
    assert creds["wdgwars"] is True
    assert creds["wdgwars_valid"] is True
    assert controller.status(max_age=0.0)["keys_ok"] is True


def test_cycle_gps_skips_missing_dongle(tmp_path, monkeypatch):
    settings = SimpleNamespace(gps_source="cap")
    saved = []
    monkeypatch.setattr("cinder.config.save_settings",
                        lambda paths, value: saved.append(value))
    monkeypatch.setattr(wardrive, "serial_gps_devices", lambda: [])
    controller = PetWardrive(_paths(tmp_path), settings)
    ok, message = controller.cycle_gps()
    assert ok
    assert "auto" in message
    assert "skipped dongle" in message
    assert settings.gps_source == "auto"


def test_cycle_gps_skips_absent_cap_to_dongle(tmp_path, monkeypatch):
    settings = SimpleNamespace(gps_source="phone")
    monkeypatch.setattr("cinder.config.save_settings", lambda paths, value: None)
    monkeypatch.setattr(wardrive, "cap_gps_present", lambda: False)
    monkeypatch.setattr(wardrive, "serial_gps_devices", lambda: ["/dev/ttyUSB0"])
    monkeypatch.setattr(wardrive, "ensure_gpsd",
                        lambda restart=False, source="auto": (True, "ready"))
    controller = PetWardrive(_paths(tmp_path), settings)
    ok, message = controller.cycle_gps()
    assert ok
    assert settings.gps_source == "dongle"
    assert "skipped cap" in message


def test_cycle_gps_saves_and_applies_source(tmp_path, monkeypatch):
    settings = SimpleNamespace(gps_source="phone")
    saved = []
    monkeypatch.setattr("cinder.config.save_settings",
                        lambda paths, value: saved.append(value))
    monkeypatch.setattr(wardrive, "cap_gps_present", lambda: True)
    monkeypatch.setattr(wardrive, "ensure_gpsd",
                        lambda restart=False, source="auto": (True, "ready"))
    session = _FakeSession(_paths(tmp_path))
    controller = PetWardrive(_paths(tmp_path), settings,
                             SimpleNamespace(nightrider_session=session))
    ok, message = controller.cycle_gps()
    assert ok
    assert settings.gps_source == "cap"
    assert session.gps_source == "cap"
    assert "cap" in message
    assert saved and saved[0].gps_source == "cap"
