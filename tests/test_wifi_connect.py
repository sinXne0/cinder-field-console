"""On-device Wi-Fi provisioning through NetworkManager."""

from __future__ import annotations

import pytest

from cinder.hardware import wifi


def test_managed_iface_prefers_connected_wifi(monkeypatch):
    text = (
        "wlan0:wifi:disconnected\n"
        "wlan1:wifi:connected\n"
        "eth0:ethernet:connected\n"
        "wlan2:wifi:unmanaged\n"
    )

    def fake_run(argv, timeout=0):
        assert argv[:3] == ["nmcli", "-t", "-f"]
        return 0, text, ""

    monkeypatch.setattr(wifi, "run", fake_run)
    assert wifi.managed_iface() == "wlan1"


def test_managed_iface_skips_unmanaged_and_falls_back(monkeypatch):
    def fake_run(argv, timeout=0):
        if argv[:2] == ["nmcli", "-t"]:
            return 0, "wlan0:wifi:unmanaged\n", ""
        if argv[:2] == ["iw", "dev"]:
            return 0, "phy#0\n\tInterface wlan9\n", ""
        return 1, "", "error"

    monkeypatch.setattr(wifi, "run", fake_run)
    assert wifi.managed_iface() == "wlan9"


def test_current_connection_reads_active_ssid(monkeypatch):
    text = "yes:FIELD-LAB\nno:guest\n"

    def fake_run(argv, timeout=0):
        return 0, text, ""

    monkeypatch.setattr(wifi, "run", fake_run)
    assert wifi.current_connection() == "FIELD-LAB"


def test_connect_network_passes_ssid_password_and_iface(monkeypatch):
    calls = []

    def fake_run(argv, timeout=0):
        calls.append(argv)
        if argv[:3] == ["nmcli", "-t", "-f"]:
            return 0, "Cinder-Setup\n", ""
        return 0, "Device 'wlan0' successfully activated", ""

    monkeypatch.setattr(wifi, "tool", lambda name: "/usr/bin/nmcli")
    monkeypatch.setattr(wifi, "run", fake_run)
    ok, message = wifi.connect_network("FIELD-LAB", "hunter2", iface="wlan0")
    assert ok is True
    assert "FIELD-LAB" in message
    assert ["nmcli", "connection", "down", "Cinder-Setup"] in calls
    assert ["nmcli", "connection", "delete", "Cinder-Setup"] in calls
    assert [
        "nmcli", "device", "wifi", "connect", "FIELD-LAB",
        "ifname", "wlan0", "password", "hunter2",
    ] in calls


def test_connect_network_omits_password_for_open_network(monkeypatch):
    calls = []

    def fake_run(argv, timeout=0):
        calls.append(argv)
        if argv[:3] == ["nmcli", "-t", "-f"]:
            return 0, "", ""
        return 0, "activated", ""

    monkeypatch.setattr(wifi, "tool", lambda name: "/usr/bin/nmcli")
    monkeypatch.setattr(wifi, "run", fake_run)
    ok, _message = wifi.connect_network("guest-open", iface="wlan0")
    assert ok is True
    assert "password" not in calls[-1]


def test_connect_network_reports_nmcli_failure(monkeypatch):
    def fake_run(argv, timeout=0):
        if argv[:3] == ["nmcli", "-t", "-f"]:
            return 0, "", ""
        return 4, "", "Error: Connection activation failed.\nSecrets were required."

    monkeypatch.setattr(wifi, "tool", lambda name: "/usr/bin/nmcli")
    monkeypatch.setattr(wifi, "run", fake_run)
    ok, message = wifi.connect_network("FIELD-LAB", "wrong", iface="wlan0")
    assert ok is False
    assert message == "Secrets were required."


def test_connect_network_validates_input(monkeypatch):
    monkeypatch.setattr(wifi, "tool", lambda name: "/usr/bin/nmcli")
    ok, message = wifi.connect_network("", "x", iface="wlan0")
    assert ok is False and "SSID" in message
    ok, message = wifi.connect_network("x" * 33, "x", iface="wlan0")
    assert ok is False and "32" in message


def test_connect_network_requires_nmcli(monkeypatch):
    monkeypatch.setattr(wifi, "tool", lambda name: None)
    ok, message = wifi.connect_network("FIELD-LAB", "x")
    assert ok is False
    assert "nmcli" in message


@pytest.mark.parametrize("security,expected", [
    ("", True), ("open", True), ("--", True), ("none", True),
    ("WPA2", False), ("WPA2/3", False),
])
def test_open_network_classification(security, expected):
    from cinder.screens.wifi import _open_network
    assert _open_network(security) is expected


def test_wifi_connect_screen_constructs_in_sim(tmp_path):
    from cinder.app import App
    from cinder.screens.wifi import WifiConnectScreen, WifiScreen

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        menu = WifiScreen(app)
        app.push(menu)
        app.draw()
        assert any(item.label == "Connect to network" for item in menu.all_items)
        screen = WifiConnectScreen(app)
        app.push(screen)
        app.draw()
        labels = [item.label for item in screen.all_items]
        assert "Scan for networks" in labels
        assert "Enter network name" in labels
        assert "FIELD-LAB" in labels
        scan = next(item for item in screen.all_items
                    if item.label == "Scan for networks")
        assert scan.enabled is False
    finally:
        app.shutdown()


def test_saved_networks_lists_known_profiles(monkeypatch):
    def fake_run(argv, timeout=0):
        if argv[:4] == ["nmcli", "-t", "-f", "NAME,UUID,TYPE,DEVICE"]:
            return 0, (
                "WentzATTNetwork:u1:802-11-wireless:wlan0\n"
                "Sin:u2:802-11-wireless:\n"
                "Sin 1:u3:802-11-wireless:\n"
                "lo:u4:loopback:lo\n"), ""
        if argv[:4] == ["nmcli", "-g", "802-11-wireless.ssid", "connection"]:
            name = argv[-1]
            return 0, {"WentzATTNetwork": "WentzATTNetwork",
                       "Sin": "Sin", "Sin 1": "Sin"}.get(name, name) + "\n", ""
        if argv[:4] == ["nmcli", "-g", "connection.autoconnect", "connection"]:
            return 0, "yes\n", ""
        return 1, "", ""

    monkeypatch.setattr(wifi, "tool", lambda name: "/usr/bin/nmcli")
    monkeypatch.setattr(wifi, "managed_iface", lambda: "wlan0")
    monkeypatch.setattr(wifi, "run", fake_run)
    rows = wifi.saved_networks()
    assert [row.ssid for row in rows] == ["WentzATTNetwork", "Sin"]
    assert rows[0].active is True and rows[0].autoconnect is True
    assert rows[1].active is False


def test_connect_saved_reuses_saved_profile(monkeypatch):
    calls = []
    net = wifi.SavedNetwork("WentzATTNetwork", "WentzATTNetwork", "uuid-1",
                            "", True, False)

    def fake_run(argv, timeout=0):
        calls.append(argv)
        return 0, "Device successfully activated", ""

    monkeypatch.setattr(wifi, "tool", lambda name: "/usr/bin/nmcli")
    monkeypatch.setattr(wifi, "find_saved", lambda query, iface=None: net)
    monkeypatch.setattr(wifi, "current_connection", lambda: "")
    monkeypatch.setattr(wifi, "_clear_setup_ap", lambda: None)
    monkeypatch.setattr(wifi, "run", fake_run)
    ok, message = wifi.connect_saved("WentzATTNetwork", iface="wlan0")
    assert ok and "WentzATTNetwork" in message
    assert calls[0] == [
        "nmcli", "connection", "up", "uuid", "uuid-1",
    ]


def test_try_reconnect_saved_connects_visible_known_network(monkeypatch):
    net = wifi.SavedNetwork("WentzATTNetwork", "WentzATTNetwork", "uuid-1",
                            "", True, False)
    visible = [wifi.WifiNetwork("WentzATTNetwork", "aa:bb", 70, "7", "WPA2")]
    calls = []

    def fake_run(argv, timeout=0):
        calls.append(argv)
        if argv[:3] == ["nmcli", "radio", "wifi"]:
            return 0, "enabled\n", ""
        return 0, "activated", ""

    monkeypatch.setattr(wifi, "tool", lambda name: "/usr/bin/nmcli")
    monkeypatch.setattr(wifi, "current_connection", lambda: "")
    monkeypatch.setattr(wifi, "managed_iface", lambda: "wlan0")
    monkeypatch.setattr(wifi, "saved_networks",
                        lambda iface=None: [net])
    monkeypatch.setattr(wifi, "cached_networks",
                        lambda iface=None: visible)
    monkeypatch.setattr(wifi, "run", fake_run)
    ok, message = wifi.try_reconnect_saved()
    assert ok and "WentzATTNetwork" in message
    assert ["nmcli", "connection", "up", "uuid", "uuid-1"] in calls
