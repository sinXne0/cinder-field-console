"""Passive recon parser, scanner snapshots and UI wiring."""

from __future__ import annotations

import json
import struct

from cinder.hardware import recon, wifi


def mac(value: str) -> bytes:
    return bytes.fromhex(value.replace(":", ""))


def radiotap(freq: int = 2437, dbm: int = -40) -> bytes:
    present = (1 << 3) | (1 << 5)
    return (b"\x00\x00" + struct.pack("<H", 13) + struct.pack("<I", present)
            + struct.pack("<HH", freq, 0) + struct.pack("<b", dbm))


def frame(fc: int, a1: str, a2: str, a3: str, body: bytes = b"") -> bytes:
    return (struct.pack("<H", fc) + b"\x00\x00" + mac(a1) + mac(a2) + mac(a3)
            + b"\x00\x00" + body)


def ie(tag: int, value: bytes) -> bytes:
    return bytes((tag, len(value))) + value


def beacon(ssid: str = "FIELD-LAB", bssid: str = "02:11:22:33:44:55",
           channel: int = 6, privacy: bool = True) -> bytes:
    fixed = b"\x00" * 8 + struct.pack("<HH", 100, 0x0011 if privacy else 0x0001)
    rsn = b"\x01\x00\x00\x0f\xac\x04\x01\x00\x00\x0f\xac\x04\x01\x00\x00\x0f\xac\x02\x00\x00"
    body = fixed + ie(0, ssid.encode()) + ie(3, bytes((channel,))) + ie(48, rsn)
    return radiotap() + frame(0x0080, bssid, bssid, bssid, body)


def probe(client: str = "aa:bb:cc:dd:ee:01", ssid: str = "HomeNet") -> bytes:
    body = ie(0, ssid.encode()) + ie(3, b"\x06")
    return radiotap() + frame(0x0040, "ff:ff:ff:ff:ff:ff", client,
                              "ff:ff:ff:ff:ff:ff", body)


def data(bssid: str = "02:11:22:33:44:55", client: str = "aa:bb:cc:dd:ee:01") -> bytes:
    return radiotap() + frame(0x0108, bssid, client, "02:00:00:00:00:99")


def test_parse_radiotap_and_beacon():
    rt_len, freq, dbm = recon.parse_radiotap(beacon())
    assert rt_len == 13
    assert freq == 2437
    assert dbm == -40
    event = recon.parse_frame(beacon())
    assert event is not None
    assert event["kind"] == "beacon"
    assert event["bssid"] == "02:11:22:33:44:55"
    assert event["ssid"] == "FIELD-LAB"
    assert event["channel"] == "6"
    assert event["security"] == "WPA2"


def test_parse_probe_and_data_events():
    req = recon.parse_frame(probe())
    assert req["kind"] == "probe_req"
    assert req["client"] == "aa:bb:cc:dd:ee:01"
    assert req["ssid"] == "HomeNet"
    row = recon.parse_frame(data())
    assert row["kind"] == "data"
    assert row["bssid"] == "02:11:22:33:44:55"
    assert row["client"] == "aa:bb:cc:dd:ee:01"


def test_scanner_builds_ap_client_and_probe_tables():
    scanner = recon.ReconScanner("wlan1mon")
    for payload in (beacon(), probe(), data()):
        event = recon.parse_frame(payload)
        assert event is not None
        scanner._ingest(event)
    snap = scanner.snapshot()
    assert snap["mode"] == "monitor"
    assert len(snap["aps"]) == 1
    ap = snap["aps"][0]
    assert ap.ssid == "FIELD-LAB"
    assert ap.clients == {"aa:bb:cc:dd:ee:01"}
    assert "aa:bb:cc:dd:ee:01" in {row.mac for row in snap["clients"]}
    assert snap["ssids"][0].ssid == "HomeNet"
    assert snap["ssids"][0].count == 1
    assert snap["packets"] == 3
    stats = {row["channel"]: row for row in snap["channel_stats"]}
    assert stats["6"]["packets"] == 3
    assert stats["6"]["aps"] == 1


def test_scanner_export(tmp_path):
    scanner = recon.ReconScanner("wlan1mon")
    scanner._ingest(recon.parse_frame(beacon()))
    target = scanner.export(tmp_path / "recon.json")
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["access_points"][0]["ssid"] == "FIELD-LAB"
    assert data["access_points"][0]["bssid"] == "02:11:22:33:44:55"
    assert isinstance(data["clients"], list)


def test_cached_snapshot():
    scanner = recon.ReconScanner("cache")
    scanner.load_cached([wifi.WifiNetwork("Cafe", "02:aa:bb:cc:dd:ee", 55,
                                          "11", "WPA2")])
    snap = scanner.snapshot()
    assert snap["mode"] == "cached"
    assert snap["aps"][0].ssid == "Cafe"
    assert snap["clients"] == []


def test_channels_for_bands():
    assert 1 in recon.channels_for({"2.4"})
    assert 36 in recon.channels_for({"5"})
    assert 52 not in recon.channels_for({"5"})
    assert 52 in recon.channels_for({"5dfs"})


def test_recon_screens_construct_and_draw(tmp_path):
    from cinder.app import App
    from cinder.screens.home import HomeScreen
    from cinder.screens.recon import (
        ReconAPDetailScreen,
        ReconAPScreen,
        ReconClientScreen,
        ReconGraphScreen,
        ReconSSIDScreen,
        ReconScreen,
        ReconSettingsScreen,
    )

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        screen = ReconScreen(app)
        app.push(screen)
        app.draw()
        assert app.recon_scanner is not None
        from cinder.input.keys import KeyEvent
        assert screen.on_key(KeyEvent("right"))
        assert screen.metric_index == 1
        assert screen.on_key(KeyEvent("down"))
        assert screen.selected == 1
        for child in (ReconAPScreen(app), ReconClientScreen(app),
                      ReconSSIDScreen(app), ReconGraphScreen(app)):
            app.push(child)
            app.draw()
            app.pop()
        settings_screen = ReconSettingsScreen(app)
        app.push(settings_screen)
        app.draw()
        assert any(item.label == "Prepare monitor" for item in settings_screen.all_items)
        assert any(item.label == "Start recon" for item in settings_screen.all_items)
        app.pop()
        ap = app.recon_scanner.snapshot()["aps"][0]
        detail = ReconAPDetailScreen(app, ap)
        app.push(detail)
        app.draw()
        assert "Targeted Payload" in detail.actions
        assert "SCALPEL handshake" in detail.actions
    finally:
        app.shutdown()


def test_monitor_status_is_a_safe_report():
    ok, note = recon.monitor_status()
    assert isinstance(ok, bool)
    assert isinstance(note, str) and note


SAMPLE_IW_SCAN = """BSS 02:11:22:33:44:55(on wlan0)
\tfreq: 2437
\tsignal: -42.00 dBm
\tSSID: FIELD-LAB
\tDS Parameter set: channel 6
\tRSN:\t * Version: 1
\t\t * Group cipher: CCMP
\t\t * Pairwise ciphers: CCMP
\t\t * Authentication suites: PSK
BSS 02:aa:bb:cc:dd:ee(on wlan0)
\tfreq: 5180
\tsignal: -61.00 dBm
\tSSID: cinder-demo
\tDS Parameter set: channel 36
"""


def test_managed_scanner_uses_iw_scan(monkeypatch):
    scanner = recon.ManagedReconScanner("wlan0")

    def fake_run(argv, timeout=8):
        if "scan" in argv:
            return 0, SAMPLE_IW_SCAN, ""
        return 0, "", ""

    monkeypatch.setattr(recon, "run", fake_run)
    monkeypatch.setattr(recon.wifi, "scan_networks", lambda iface=None: [])
    assert scanner.scan_once() == 2
    snap = scanner.snapshot()
    assert snap["mode"] == "managed"
    assert snap["iface"] == "wlan0"
    assert snap["packets"] == 2
    assert {ap.ssid for ap in snap["aps"]} == {"FIELD-LAB", "cinder-demo"}
    lab = next(ap for ap in snap["aps"] if ap.ssid == "FIELD-LAB")
    assert lab.bssid == "02:11:22:33:44:55"
    assert lab.dbm == -42
    assert lab.channel == "6"
    assert lab.security == "WPA2"
    assert snap["clients"] == []
    assert snap["ssids"] == []


def test_managed_scanner_nmcli_fallback(monkeypatch):
    scanner = recon.ManagedReconScanner("wlan0")
    monkeypatch.setattr(recon, "run", lambda *args, **kwargs: (1, "", "scan busy"))
    monkeypatch.setattr(
        recon.wifi, "scan_networks",
        lambda iface=None: [wifi.WifiNetwork("Cafe", "02:aa:bb:cc:dd:ee", 80,
                                             "11", "WPA2")],
    )
    assert scanner.scan_once() == 1
    ap = scanner.snapshot()["aps"][0]
    assert ap.ssid == "Cafe"
    assert ap.dbm == -42
    assert ap.channel == "11"


def test_managed_iface_prefers_spare_usb(monkeypatch):
    rows = [
        {"name": "wlan0", "type": "managed", "usb": True, "monitor": True,
         "default": False, "driver": "rtl88XXau"},
        {"name": "wlan1", "type": "managed", "usb": False, "monitor": False,
         "default": True, "driver": "brcmfmac"},
    ]
    monkeypatch.setattr(recon.radio, "interface_rows", lambda: rows)
    assert recon.managed_iface() == "wlan0"

    monkeypatch.setattr(recon.radio, "interface_rows", lambda: [rows[1]])
    assert recon.managed_iface() == "wlan1"

    monkeypatch.setattr(recon.radio, "interface_rows", lambda: [])
    monkeypatch.setattr(recon.radio, "default_iface", lambda: "wlan9")
    assert recon.managed_iface() == "wlan9"


def test_scan_start_falls_back_to_managed(monkeypatch):
    from types import SimpleNamespace
    from cinder.screens import recon as recon_screen

    class Job:
        def __init__(self):
            self.lines = []

        def log(self, line):
            self.lines.append(str(line))

    class FakeScanner:
        mode = "managed"

        def __init__(self, iface, bands=None):
            self.iface = iface
            self.bands = bands
            self.started = False

        def start(self):
            self.started = True

    app = SimpleNamespace(sim=False, radio_sim=False,
                          recon_bands={"2.4", "5"})
    job = Job()
    monkeypatch.setattr(recon_screen.recon, "ensure_driver_ready", lambda: True)
    monkeypatch.setattr(recon_screen.recon, "ensure_monitor",
                        lambda: ("", "", "no USB monitor adapter"))
    monkeypatch.setattr(recon_screen.recon, "managed_iface", lambda: "wlan0")
    monkeypatch.setattr(recon_screen.recon, "ManagedReconScanner", FakeScanner)

    scanner = recon_screen._scan_start_work(app, job)
    assert isinstance(scanner, FakeScanner)
    assert scanner.iface == "wlan0"
    assert scanner.started
    assert any("managed" in line for line in job.lines)


def test_monitor_detection_uses_iw_and_brings_interface_up(monkeypatch):
    iw_dev = """phy#0
\tInterface wlan0
\t\ttype monitor
\tInterface wlan1
\t\ttype managed
"""
    monkeypatch.setattr(recon, "run",
                        lambda argv, timeout=8: (0, iw_dev, "")
                        if argv == ["iw", "dev"] else (0, "", ""))
    assert recon._monitor_from_iw() == "wlan0"

    calls = []
    monkeypatch.setattr(recon, "_find_monitor", lambda: "wlan0mon")
    monkeypatch.setattr(recon, "run",
                        lambda argv, timeout=8: calls.append(list(argv)) or (0, "", ""))
    assert recon.ensure_monitor() == ("wlan0mon", "", "")
    assert ["ip", "link", "set", "wlan0mon", "up"] in calls


def test_managed_scanner_merges_nmcli_results(monkeypatch):
    scanner = recon.ManagedReconScanner("wlan0")
    monkeypatch.setattr(recon, "run",
                        lambda argv, timeout=8: (0, SAMPLE_IW_SCAN, "")
                        if "scan" in argv else (0, "", ""))
    monkeypatch.setattr(
        recon.wifi, "scan_networks",
        lambda iface=None: [wifi.WifiNetwork("Cafe", "02:de:ad:be:ef:01", 80,
                                             "11", "WPA2")],
    )
    assert scanner.scan_once() == 3
    assert "Cafe" in {ap.ssid for ap in scanner.snapshot()["aps"]}


def test_clients_for_bssid_filters_snapshot():
    scanner = recon.ReconScanner("wlan1mon")
    for payload in (beacon(), data()):
        scanner._ingest(recon.parse_frame(payload))
    snap = scanner.snapshot()
    rows = recon.clients_for_bssid(snap, "02:11:22:33:44:55")
    assert [row.mac for row in rows] == ["aa:bb:cc:dd:ee:01"]
    assert recon.clients_for_bssid(snap, "02:00:00:00:00:00") == []
    assert recon.clients_for_bssid(None, "02:11:22:33:44:55") == []


def test_managed_iface_can_prefer_default_interface(monkeypatch):
    rows = [
        {"name": "wlan0", "type": "managed", "usb": True, "monitor": True,
         "default": False, "driver": "rtl88XXau"},
        {"name": "wlan1", "type": "managed", "usb": False, "monitor": False,
         "default": True, "driver": "brcmfmac"},
    ]
    monkeypatch.setattr(recon.radio, "interface_rows", lambda: rows)
    monkeypatch.setattr(recon.radio, "default_iface", lambda: "wlan1")
    assert recon.managed_iface() == "wlan0"
    assert recon.managed_iface(prefer_default=True) == "wlan1"


def test_scanner_restores_same_interface_to_managed(monkeypatch):
    calls = []

    def fake_run(argv, timeout=0):
        calls.append(argv)
        return 0, "", ""

    monkeypatch.setattr(recon, "run", fake_run)
    scanner = recon.ReconScanner("wlan1", created_from="wlan1")
    scanner.stop()
    assert ["iw", "dev", "wlan1", "set", "type", "managed"] in calls
    assert ["ip", "link", "set", "wlan1", "up"] in calls


def test_managed_scanner_takes_adapter_and_brings_it_up(monkeypatch):
    calls = []

    def fake_run(argv, timeout=0):
        calls.append(list(argv))
        if "scan" in argv:
            return 0, SAMPLE_IW_SCAN, ""
        return 0, "", ""

    monkeypatch.setattr(recon, "run", fake_run)
    monkeypatch.setattr(recon.radio, "default_iface", lambda: "wlan1")
    monkeypatch.setattr(recon.wifi, "scan_networks", lambda iface=None: [])
    scanner = recon.ManagedReconScanner("wlan0")
    assert scanner.scan_once() == 2
    assert ["nmcli", "dev", "set", "wlan0", "managed", "no"] in calls
    assert ["ip", "link", "set", "wlan0", "up"] in calls


def test_managed_scanner_rebinds_a_deaf_adapter(monkeypatch):
    state = {"reset": False, "scans": 0}

    def fake_run(argv, timeout=0):
        if argv[:3] == ["iw", "dev", "wlan0"] and argv[3:] == ["scan"]:
            state["scans"] += 1
            if state["reset"]:
                return 0, SAMPLE_IW_SCAN, ""
            return 0, "", ""
        return 0, "", ""

    def fake_reset(iface):
        state["reset"] = True
        return True

    monkeypatch.setattr(recon, "run", fake_run)
    monkeypatch.setattr(recon, "reset_usb_device", fake_reset)
    monkeypatch.setattr(recon.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(recon.radio, "default_iface", lambda: "wlan1")
    monkeypatch.setattr(recon.wifi, "scan_networks", lambda iface=None: [])
    scanner = recon.ManagedReconScanner("wlan0")
    assert scanner.scan_once() == 2
    assert state["scans"] >= 2


def test_ensure_driver_ready_wakes_once(monkeypatch, tmp_path):
    marker = tmp_path / "driver-ready"
    calls = {"reset": 0, "scan": 0}
    monkeypatch.setattr(recon, "DRIVER_READY", marker)
    monkeypatch.setattr(recon, "_find_monitor", lambda: "")
    monkeypatch.setattr(recon, "_usb_monitor_iface", lambda: "wlan0")

    def fake_reset(iface):
        calls["reset"] += 1
        return True

    def fake_scan(iface):
        calls["scan"] += 1
        return 0

    monkeypatch.setattr(recon, "reset_usb_device", fake_reset)
    monkeypatch.setattr(recon, "_warm_scan", fake_scan)
    assert recon.ensure_driver_ready()
    assert marker.exists()
    assert calls == {"reset": 1, "scan": 1}
    assert recon.ensure_driver_ready()
    assert calls == {"reset": 1, "scan": 1}


def test_ensure_driver_ready_falls_back_to_reload(monkeypatch, tmp_path):
    marker = tmp_path / "driver-ready"
    state = {"scan": 0, "reload": 0}
    monkeypatch.setattr(recon, "DRIVER_READY", marker)
    monkeypatch.setattr(recon, "_find_monitor", lambda: "")
    monkeypatch.setattr(recon, "_usb_monitor_iface", lambda: "wlan0")
    monkeypatch.setattr(recon, "reset_usb_device", lambda iface: False)
    monkeypatch.setattr(
        recon.radio, "interface_rows",
        lambda: [{"name": "wlan0", "usb": True, "monitor": True,
                  "driver": "rtl88XXau"}],
    )

    def fake_reload(iface, module):
        state["reload"] += 1
        return True

    def fake_scan(iface):
        state["scan"] += 1
        return 0 if state["scan"] > 1 else 1

    monkeypatch.setattr(recon, "reload_driver", fake_reload)
    monkeypatch.setattr(recon, "_warm_scan", fake_scan)
    assert recon.ensure_driver_ready()
    assert state == {"scan": 2, "reload": 1}
    assert marker.exists()
