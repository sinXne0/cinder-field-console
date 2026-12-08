"""Wi-Fi target context, payload filtering and target-aware screens."""

from __future__ import annotations

from cinder.app import App
from cinder.hardware import recon, wifi
from cinder.input.keys import KeyEvent
from cinder.payloads.store import PayloadStore
from cinder.screens.home import HomeScreen
from cinder.screens.payloads import PayloadDetailScreen
from cinder.screens.scalpel import ScalpelTargetScreen
from cinder.screens.wifi import NetworkListScreen, WifiLiveScanScreen
from cinder.screens.wifi_target import (
    WifiTargetScreen,
    target_from_network,
    target_from_scan,
)


def test_target_conversion_preserves_context():
    entry = wifi.ScanEntry("02:11:22:33:44:55", "FIELD-LAB", -44, "6", "2437",
                           "WPA2", "M5Stack", 3)
    target = target_from_scan(entry)
    assert target["kind"] == "wifi"
    assert target["source"] == "live_scan"
    assert target["ssid"] == "FIELD-LAB"
    assert target["bssid"] == entry.bssid
    assert target["channel"] == "6"
    assert target["signal_dbm"] == -44
    assert target["clients"] == 3

    network = wifi.WifiNetwork("saved", "02:aa:bb:cc:dd:ee", 61, "11", "WPA2")
    saved = target_from_network(network)
    assert saved["source"] == "saved_scan"
    assert saved["ssid"] == "saved"
    assert saved["bssid"] == network.bssid


def test_payload_store_filters_wifi_targets(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        store = PayloadStore(app.paths)
        ids = {payload.id for payload in store.for_target("wifi")}
        assert "wifi-target-report" in ids
        assert "wifi-inventory" in ids
        assert "system-report" not in ids
    finally:
        app.shutdown()


def test_live_scan_enter_opens_target_payloads(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        scan = WifiLiveScanScreen(app)
        app.push(scan)
        scan.on_key(KeyEvent("enter"))
        assert isinstance(app.screen, WifiTargetScreen)
        assert app.screen.target["ssid"] == "FIELD-LAB"
    finally:
        app.shutdown()


def test_saved_network_opens_target_payloads(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        saved = NetworkListScreen(app)
        app.push(saved)
        item = saved.all_items[0]
        saved.on_activate(item)
        assert isinstance(app.screen, WifiTargetScreen)
        assert app.screen.target["source"] == "saved_scan"
    finally:
        app.shutdown()


def test_target_screen_lists_scalpel_and_payloads(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        target = target_from_scan(wifi.sim_scan_entries()[0])
        app.replace_root(HomeScreen(app))
        screen = WifiTargetScreen(app, target)
        app.push(screen)
        labels = [item.label for item in screen.all_items]
        assert labels[0] == "SCALPEL handshake"
        assert "Wi-Fi target report" in labels
        assert "All payloads" in labels
        app.draw()

        screen.on_activate(screen.all_items[0])
        assert isinstance(app.screen, ScalpelTargetScreen)

        app.pop()
        payload_item = next(item for item in screen.all_items
                            if getattr(item.data, "id", "") == "wifi-target-report")
        screen.on_activate(payload_item)
        assert isinstance(app.screen, PayloadDetailScreen)
        assert app.screen.target["bssid"] == target["bssid"]
    finally:
        app.shutdown()


def test_payload_target_context_propagates_to_sdk(tmp_path, monkeypatch):
    from cinder.payloads import cinder_api

    monkeypatch.setenv("CINDER_TARGET", '{"ssid": "FIELD-LAB", "bssid": "02:11:22:33:44:55"}')
    assert cinder_api.target()["ssid"] == "FIELD-LAB"
    assert cinder_api.target_value("bssid") == "02:11:22:33:44:55"
    assert cinder_api.target_value("missing", "fallback") == "fallback"


def test_cinder_api_wifi_networks_reads_shared_cache(monkeypatch):
    from cinder.payloads import cinder_api

    monkeypatch.setattr(wifi, "cached_networks", lambda iface=None: [
        wifi.WifiNetwork("FIELD-LAB", "02:11:22:33:44:55", 82, "6", "WPA2", "*"),
        wifi.WifiNetwork("guest", "02:de:ad:be:ef:01", 38, "1", "open"),
    ])
    assert cinder_api.wifi_networks() == [
        {"in_use": "*", "ssid": "FIELD-LAB", "bssid": "02:11:22:33:44:55",
         "signal": 82, "channel": "6", "security": "WPA2"},
        {"in_use": "", "ssid": "guest", "bssid": "02:de:ad:be:ef:01",
         "signal": 38, "channel": "1", "security": "open"},
    ]


def test_target_screen_shows_connected_clients(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        app.recon_scanner = recon.sim_scanner()
        target = target_from_scan(wifi.sim_scan_entries()[0])
        screen = WifiTargetScreen(app, target)
        app.push(screen)
        item = next(item for item in screen.all_items
                    if item.label == "Connected clients")
        assert item.detail.endswith("MACs")
        screen.on_activate(item)
        assert app.screen.title == "Clients"
        assert app.screen.bssid == target["bssid"]
    finally:
        app.shutdown()
