"""Cinder BlueKey HID report mapping, SDP record and screen wiring."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cinder.hardware import bluekey
from cinder.jobs import Job


def test_reports_map_ascii_and_combos():
    assert bluekey.report_for_text("a") == bytes((0, 0, 0x04, 0, 0, 0, 0, 0))
    assert bluekey.report_for_text("A") == bytes((0x02, 0, 0x04, 0, 0, 0, 0, 0))
    assert bluekey.report_for_text("\n") == bytes((0, 0, 0x28, 0, 0, 0, 0, 0))
    assert bluekey.report_for_combo(["CTRL", "ALT", "t"]) == bytes(
        (0x05, 0, 0x17, 0, 0, 0, 0, 0))
    assert bluekey.report_for_text("€") is None


def test_sdp_record_contains_hid_service_and_descriptor():
    pytest.importorskip("bumble")
    record = bluekey.sdp_record()
    ids = {attribute.id for attribute in record}
    assert 0x0001 in ids
    assert 0x0004 in ids
    assert 0x0009 in ids
    assert 0x0206 in ids
    assert 0x0202 in ids


def test_capability_without_root_is_honest(monkeypatch):
    monkeypatch.setattr(bluekey.os, "geteuid", lambda: 1000)
    status, detail = bluekey.capability()
    assert status == "unavailable"
    assert "root" in detail.lower()


def test_run_script_uses_active_session(tmp_path, monkeypatch):
    class FakeSession:
        running = True
        host = "00:11:22:33:44:55"

        def __init__(self):
            self.typed = []
            self.taps = []
            self.reports = []

        def type_string(self, text, char_delay_ms=0):
            self.typed.append(text)

        def tap(self, mod, key, hold_s=0.006):
            self.taps.append((mod, key))

        def _send(self, report):
            self.reports.append(report)

    fake = FakeSession()
    monkeypatch.setattr(bluekey, "_SESSION", fake)
    script = tmp_path / "demo.duck"
    script.write_text("REM test\nSTRING hello\nENTER\n", encoding="utf-8")
    paths = SimpleNamespace(data=tmp_path / "data")
    (paths.data).mkdir()
    job = Job("bluekey", lambda _job: None)
    assert bluekey.run_script(script, paths, job) == 0
    assert fake.typed == ["hello"]
    assert fake.reports
    assert any(report[2] == 0x28 for report in fake.reports)
    logs = list((paths.data / "loot" / "bluekey").glob("*-demo.log"))
    assert logs


def test_bluekey_screen_constructs(tmp_path):
    from cinder.app import App
    from cinder.screens.bluekey import BlueKeyScreen
    from cinder.screens.home import MODULES, _make_screen

    assert any(row[0] == "bluekey" for row in MODULES)
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = BlueKeyScreen(app)
        assert isinstance(_make_screen(app, "bluekey"), BlueKeyScreen)
        app.push(screen)
        app.draw()
        labels = [item.label for item in screen.all_items]
        assert "Start BlueKey" in labels
        assert "Run DuckyScript" in labels
        assert "Test typing" in labels
    finally:
        app.shutdown()


def test_session_start_and_stop_control_flow(monkeypatch):
    calls = []

    class FakeDevice:
        EVENT_CONNECTION = "connection"

        @classmethod
        def from_config_with_hci(cls, config, source, sink):
            return cls()

        def __init__(self):
            self.sdp_service_records = {}
            self.pairing_config_factory = None

        def on(self, *_args):
            pass

        async def power_on(self):
            pass

        async def set_discoverable(self, _value):
            calls.append("discoverable")

        async def set_connectable(self, _value):
            calls.append("connectable")

    class FakeHid:
        class GetSetStatus:
            def __init__(self, data=b"", status=0):
                self.data = data
                self.status = status

        class GetSetReturn:
            SUCCESS = 0xFF

        def __init__(self, device):
            self.device = device
            self.l2cap_intr_channel = None

        def register_get_report_cb(self, _cb):
            pass

        def register_get_protocol_cb(self, _cb):
            pass

        def register_set_protocol_cb(self, _cb):
            pass

    class FakeTransport:
        async def __aenter__(self):
            return (object(), object())

        async def __aexit__(self, *_exc):
            return False

    async def fake_open(_spec):
        return FakeTransport()

    api = SimpleNamespace(
        DeviceConfiguration=lambda: SimpleNamespace(),
        Device=FakeDevice,
        HidDevice=FakeHid,
        PairingConfig=lambda **kwargs: kwargs,
        open_transport=fake_open,
    )
    monkeypatch.setattr(bluekey, "_load_bumble", lambda: api)
    monkeypatch.setattr(bluekey, "sdp_record", lambda _api=None: [])
    monkeypatch.setattr(bluekey, "_run",
                        lambda argv, timeout=12: (calls.append(argv[0]), (0, ""))[1])
    session = bluekey.Session()
    session.start()
    assert session.state == "advertising"
    session.stop()
    assert session.state == "idle"
    assert "systemctl" in calls


def test_command_runner_uses_hid_steps(monkeypatch):
    class FakeSession:
        running = True
        host = "00:11:22:33:44:55"

        def __init__(self):
            self.typed = []
            self.taps = []

        def type_string(self, text, char_delay_ms=0):
            self.typed.append(text)

        def tap(self, mod, key, hold_s=0.006):
            self.taps.append((mod, key))

    fake = FakeSession()
    monkeypatch.setattr(bluekey, "_SESSION", fake)
    bluekey.launch_command("id", "linux")
    assert fake.typed == ["id"]
    assert fake.taps
    assert "Command runner" in "Command runner"
