"""SCALPEL target validation, tool command construction and gating."""

from __future__ import annotations

import threading

from cinder.app import App
from cinder.hardware import scalpel
from cinder.input.keys import KeyEvent
from cinder.screens.base import Screen
from cinder.screens.dialogs import DialogScreen
from cinder.screens.home import HomeScreen
from cinder.screens.scalpel import (
    ScalpelScreen,
    ScalpelTargetScreen,
    ScalpelTargetsScreen,
    _result_message,
)


def test_security_gate_rejects_non_psk_targets():
    assert scalpel.security_supported("WPA2")[0]
    assert scalpel.security_supported("WPA")[0]
    for value in ("WPA3", "WPA2/3", "SAE", "OWE", "WEP", "open", "WPA2-EAP", ""):
        ok, reason = scalpel.security_supported(value)
        assert not ok, value
        assert reason


def test_parse_airmon_interface_variants():
    assert scalpel.parse_airmon_interface(
        "monitor mode vif enabled for [phy0]wlan0 on [phy0]wlan0mon",
        {"wlan0"}, {"wlan0mon"},
    ) == "wlan0mon"
    assert scalpel.parse_airmon_interface(
        "monitor mode enabled on wlan1mon", {"wlan1"}, {"wlan1mon"},
    ) == "wlan1mon"
    assert scalpel.parse_airmon_interface("", {"wlan0"}, {"wlan0mon"}) == "wlan0mon"


def test_tool_commands_are_scoped_to_one_bssid(tmp_path):
    target = scalpel.Target("lab", "02:11:22:33:44:55", "6", "WPA2")
    dump = scalpel.build_airodump_argv("wlan1mon", target, tmp_path / "cap")
    assert dump[0] == "airodump-ng"
    assert "--bssid" in dump and dump[dump.index("--bssid") + 1] == target.bssid
    assert "--channel" in dump and dump[dump.index("--channel") + 1] == "6"
    assert dump[-1] == "wlan1mon"

    deauth = scalpel.build_deauth_argv("wlan1mon", target)
    assert deauth[:5] == ["aireplay-ng", "--deauth", "1", "-a", target.bssid]
    assert deauth[-1] == "wlan1mon"

    with_client = scalpel.build_deauth_argv("wlan1mon", target, "02:aa:bb:cc:dd:ee")
    assert "-c" in with_client
    assert with_client[with_client.index("-c") + 1] == "02:aa:bb:cc:dd:ee"


def test_monitor_status_reports_internal_managed_radio(monkeypatch):
    monkeypatch.setattr(scalpel.wifi, "interfaces", lambda: ["wlan0"])

    def fake_run(argv, timeout=8.0, input_text=None):
        if argv[:3] == ["iw", "dev", "wlan0"]:
            return 0, "Interface wlan0\n\twiphy 0\n\ttype managed", ""
        if argv[:3] == ["iw", "phy", "phy0"]:
            return 0, "Supported interface modes:\n\t * IBSS\n\t * managed\n\t * AP", ""
        return 1, "", "unexpected"

    monkeypatch.setattr(scalpel, "run", fake_run)
    ok, reason = scalpel.monitor_status()
    assert not ok
    assert "managed/AP/IBSS only" in reason


def test_monitor_status_accepts_monitor_phy(monkeypatch):
    monkeypatch.setattr(scalpel.wifi, "interfaces", lambda: ["wlan1"])

    def fake_run(argv, timeout=8.0, input_text=None):
        if argv[:3] == ["iw", "dev", "wlan1"]:
            return 0, "Interface wlan1\n\twiphy 1\n\ttype managed", ""
        if argv[:3] == ["iw", "phy", "phy1"]:
            return 0, "Supported interface modes:\n\t * managed\n\t * monitor", ""
        return 1, "", "unexpected"

    monkeypatch.setattr(scalpel, "run", fake_run)
    ok, reason = scalpel.monitor_status()
    assert ok
    assert "wlan1" in reason


def test_handshake_detection_uses_capture_prefix(monkeypatch, tmp_path):
    capture = tmp_path / "scalpel-1-aa-01.cap"
    capture.write_text("pcap")
    (tmp_path / "other.cap").write_text("pcap")
    monkeypatch.setattr(scalpel, "_handshake_in_capture", lambda path: path == capture)
    found, detector = scalpel.find_handshake(tmp_path / "scalpel-1-aa")
    assert found == capture
    assert detector == "wpapcap2john"


def test_confirm_click_runs_scalpel_without_typing(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        called = []
        app.require_active("", "SCALPEL active capture", lambda: called.append(True),
                           confirm_key="SCALPEL")
        dialog = app.screen
        assert isinstance(dialog, DialogScreen)
        dialog.choice = 1
        dialog.on_key(KeyEvent("enter"))
        # One confirm click runs the action; no typed token screen appears.
        assert called == [True]
        assert app.tx_count == 1
        assert isinstance(app.screen, HomeScreen)
    finally:
        app.shutdown()


def test_loot_handshake_path_is_created(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        path = scalpel.handshake_dir(app.paths.data)
        assert path == app.paths.data / "loot" / "handshakes"
        assert path.is_dir()
        assert path.parent.name == "loot"
    finally:
        app.shutdown()


def test_capture_result_messages():
    assert _result_message("/tmp/x.cap") == "HANDSHAKE CAPTURED"
    assert _result_message(None) == "NO HANDSHAKE FOUND"
    assert _result_message(None, cancelled=True) == "CAPTURE CANCELLED"
    assert _result_message(None, error="boom") == "CAPTURE FAILED"


def test_aircrack_export_uses_stem(tmp_path, monkeypatch):
    class Job:
        def __init__(self):
            self.lines = []

        def log(self, line):
            self.lines.append(line)

    capture = tmp_path / "scalpel-1-aa-01.cap"
    capture.write_text("pcap")
    calls = []

    def fake_tool(name, *_fallbacks):
        return "/usr/bin/aircrack-ng" if name == "aircrack-ng" else ""

    def fake_run(argv, timeout=8.0, input_text=None):
        calls.append(argv)
        if argv[0] == "/usr/bin/aircrack-ng":
            from pathlib import Path
            Path(str(argv[2]) + ".hccapx").write_text("hash")
            return 0, "", ""
        return 1, "", ""

    monkeypatch.setattr(scalpel, "_tool_path", fake_tool)
    monkeypatch.setattr(scalpel, "run", fake_run)
    job = Job()
    exports = scalpel.export_handshake(capture, job)
    assert calls[-1][2] == str(tmp_path / "scalpel-1-aa-01")
    assert [p.name for p in exports] == ["scalpel-1-aa-01.hccapx"]


def test_capture_result_is_toasted(tmp_path, monkeypatch):
    class FakeJob:
        def __init__(self):
            self.lines = []
            self.error = ""
            self.cancel_event = threading.Event()

        def log(self, line):
            self.lines.append(line)

        def progress(self, *_args):
            pass

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        target = scalpel.Target("lab", "02:11:22:33:44:55", "6", "WPA2")
        screen = ScalpelTargetScreen(app, target)
        app.sim = False
        captured = tmp_path / "captured.cap"
        monkeypatch.setattr("cinder.screens.scalpel.run_output",
                            lambda _app, _title, fn, _crumb, timeout=None: fn(FakeJob()))

        monkeypatch.setattr(scalpel, "capture",
                            lambda _target, _mode, _out_dir, _job: captured)
        screen._run("passive")
        assert app.toast_text == "HANDSHAKE CAPTURED"

        monkeypatch.setattr(scalpel, "capture",
                            lambda _target, _mode, _out_dir, _job: None)
        screen._run("passive")
        assert app.toast_text == "NO HANDSHAKE FOUND"
    finally:
        app.shutdown()


def test_scalpel_screens_construct_in_simulator(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        screen = ScalpelScreen(app)
        app.push(screen)
        assert any(item.label == "Choose access point" for item in screen.all_items)
        app.draw()
        app.push(ScalpelTargetsScreen(app))
        assert app.screen.all_items
        target = app.screen.all_items[0].data
        app.push(ScalpelTargetScreen(app, target))
        assert isinstance(app.screen, ScalpelTargetScreen)
        app.draw()
        app.push(Screen(app))
        app.pop()
    finally:
        app.shutdown()
