"""Monitor-mode radiotap parsing, adapter detection and capture wiring."""

from __future__ import annotations

import struct

from cinder.hardware import monitor, wififinder

BSSID = "aa:bb:cc:dd:ee:ff"


def _mac(value: str) -> bytes:
    return bytes.fromhex(value.replace(":", ""))


def _frame(bssid: str = BSSID, rssi: int = -47, antenna: int = 0) -> bytes:
    present = (1 << 5) | (1 << 11)
    header = struct.pack("<BBHI", 0, 0, 10, present)
    header += struct.pack("<b", rssi) + bytes([antenna])
    frame = struct.pack("<H", 0x0080)  # beacon
    frame += b"\x00\x00"               # duration
    frame += b"\xff" * 6               # addr1
    frame += _mac(bssid)               # addr2 (transmitter)
    frame += _mac(bssid)               # addr3 (BSSID)
    frame += b"\x00\x00"               # sequence
    return header + frame


def test_radiotap_signal_and_transmitter():
    data = _frame(rssi=-47, antenna=1)
    assert monitor.radiotap_signal(data) == (-47, 1)
    assert monitor.frame_transmitter(data) == BSSID
    assert monitor.packet_rssi(data, BSSID) == -47


def test_packet_rssi_rejects_other_transmitters():
    data = _frame()
    assert monitor.packet_rssi(data, "11:22:33:44:55:66") is None
    assert monitor.packet_rssi(data, "") is None


def test_packet_rssi_rejects_unavailable_signal():
    assert monitor.packet_rssi(_frame(rssi=0), BSSID) is None
    assert monitor.packet_rssi(_frame(rssi=5), BSSID) is None


def test_channel_number():
    assert monitor.channel_number("8") == 8
    assert monitor.channel_number("8 (2447 MHz)") == 8
    assert monitor.channel_number("36") == 36
    assert monitor.channel_number("") is None


def test_find_monitor_iface_skips_connected(monkeypatch):
    monkeypatch.setattr(monitor.wifi, "interfaces", lambda: ["wlan0", "wlan1"])

    def fake_run(argv, **_kwargs):
        if argv[:3] == ["iw", "dev", "wlan1"] and argv[3:4] == ["link"]:
            return 0, "Not connected.", ""
        if argv[:3] == ["iw", "dev", "wlan1"] and argv[3:4] == ["info"]:
            return 0, "Interface wlan1\n\ttype monitor\n\twiphy 1\n", ""
        return 1, "", "unexpected"

    monkeypatch.setattr(monitor, "run", fake_run)
    assert monitor.find_monitor_iface("wlan0") == "wlan1"


def test_find_monitor_iface_none_without_adapter(monkeypatch):
    monkeypatch.setattr(monitor.wifi, "interfaces", lambda: ["wlan0"])
    monkeypatch.setattr(monitor, "run", lambda *_a, **_k: (1, "", ""))
    assert monitor.find_monitor_iface("wlan0") == ""


def test_supports_monitor_from_phy_modes(monkeypatch):
    def fake_run(argv, **_kwargs):
        if argv[:3] == ["iw", "dev", "wlan1"] and argv[3:4] == ["info"]:
            return 0, "Interface wlan1\n\ttype managed\n\twiphy 1\n", ""
        if argv[:2] == ["iw", "phy"]:
            return 0, "Supported interface modes:\n\t * managed\n\t * monitor\n", ""
        return 1, "", ""

    monkeypatch.setattr(monitor, "run", fake_run)
    assert monitor.supports_monitor("wlan1") is True


def test_monitor_mode_sequence(monkeypatch):
    calls = []

    def fake_run(argv, **_kwargs):
        calls.append(list(argv))
        if argv[:2] == ["nmcli", "-t"]:
            return 0, "wlan1:disconnected\n", ""
        return 0, "", ""

    monkeypatch.setattr(monitor, "run", fake_run)
    ok, message = monitor.set_monitor_mode("wlan1", 6)
    assert ok is True
    assert ["iw", "dev", "wlan1", "set", "type", "monitor"] in calls
    assert ["iw", "dev", "wlan1", "set", "channel", "6"] in calls
    assert ["nmcli", "device", "set", "wlan1", "managed", "no"] in calls
    monitor.restore_managed("wlan1", True)
    assert ["iw", "dev", "wlan1", "set", "type", "managed"] in calls
    assert ["nmcli", "device", "set", "wlan1", "managed", "yes"] in calls


def test_monitor_mode_fails_when_channel_is_unsupported(monkeypatch):
    calls = []

    def fake_run(argv, **_kwargs):
        calls.append(list(argv))
        if argv[:2] == ["nmcli", "-t"]:
            return 0, "wlan1:disconnected\n", ""
        if "channel" in argv:
            return 1, "", "unsupported channel"
        return 0, "", ""

    monkeypatch.setattr(monitor, "run", fake_run)
    ok, message = monitor.set_monitor_mode("wlan1", 6)
    assert ok is False
    assert "channel" in message
    assert ["iw", "dev", "wlan1", "set", "type", "managed"] in calls


def test_signal_finder_prefers_monitor_source():
    class FakeMonitor:
        iface = "wlan1"
        rssi = -42
        at = 0.0
        packets = 10
        pps = 12.5
        error = ""

        @property
        def fresh(self):
            return True

        def stop(self):
            pass

    finder = wififinder.SignalFinder(sim=True)
    finder.iface = "wlan0"
    finder.set_target(wififinder.FinderTarget("Lab", BSSID, "6", "WPA2"))
    finder.monitor = FakeMonitor()
    finder._sample()
    snap = finder.snapshot()
    assert snap["rssi"] == -42
    assert snap["source"] == "monitor"
    assert snap["monitor_iface"] == "wlan1"
    assert snap["monitor_pps"] == 12.5
