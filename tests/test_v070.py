"""Cinder 0.70 tests: AP posture, hcxtools 8 compatibility, GATT lab, toolchain."""

from __future__ import annotations

import json
import stat
import threading
import time
from types import SimpleNamespace

import pytest

from cinder.app import App
from cinder.hardware import (
    cracking,
    gatt,
    hctools,
    posture,
    toolchain,
)
from cinder.screens.base import TextScreen
from cinder.screens.gatt import (
    GattCharScreen,
    GattDeviceScreen,
    GattProfilesScreen,
    GattScanScreen,
    GattScreen,
)
from cinder.screens.home import MODULES, _make_screen
from cinder.screens.posture import PostureScreen
from cinder.screens.toolchain import ToolchainScreen

IW_SCAN = """BSS 02:11:22:33:44:55(on wlan0)
\tfreq: 2437
\tcapability: ESS Privacy ShortSlotTime (0x0411)
\tsignal: -44.00 dBm
\tSSID: FIELD-LAB
\tDS Parameter set: channel 6
\tRSN:\t * Version: 1
\t\t * Group cipher: CCMP
\t\t * Pairwise ciphers: CCMP
\t\t * Authentication suites: SAE
\t\t * Capabilities: 16-PTKSA-RC 1-GTKSA-RC MFP-capable MFP-required (0x00cc)
\tHE capabilities:
BSS 02:aa:bb:cc:dd:ee(on wlan0)
\tfreq: 2462
\tcapability: ESS Privacy ShortSlotTime (0x0411)
\tsignal: -58.00 dBm
\tSSID: cinder-demo
\tDS Parameter set: channel 11
\tRSN:\t * Version: 1
\t\t * Group cipher: CCMP
\t\t * Pairwise ciphers: CCMP
\t\t * Authentication suites: PSK SAE
\t\t * Capabilities: 16-PTKSA-RC 1-GTKSA-RC MFP-capable (0x008c)
BSS 02:de:ad:be:ef:01(on wlan0)
\tfreq: 2412
\tcapability: ESS ShortSlotTime (0x0401)
\tsignal: -72.00 dBm
\tSSID: guest-open
\tDS Parameter set: channel 1
BSS 02:00:00:00:00:09(on wlan0)
\tfreq: 5180
\tcapability: ESS Privacy (0x0011)
\tsignal: -80.00 dBm
\tSSID: HomeNet
\tDS Parameter set: channel 36
\tRSN:\t * Version: 1
\t\t * Group cipher: TKIP
\t\t * Pairwise ciphers: TKIP CCMP
\t\t * Authentication suites: PSK
\t\t * Capabilities: 16-PTKSA-RC (0x000c)
\tVendor specific: 00:50:f2:04:10:4a:00:01:10
BSS 02:00:00:00:00:10(on wlan0)
\tfreq: 5745
\tcapability: ESS Privacy (0x0011)
\tsignal: -65.00 dBm
\tSSID: office-mesh
\tDS Parameter set: channel 149
\tRSN:\t * Version: 1
\t\t * Group cipher: GCMP-256
\t\t * Pairwise ciphers: GCMP-256
\t\t * Authentication suites: SAE
\t\t * Capabilities: MFP-capable MFP-required (0x00cc)
\tHE capabilities:
\tEHT capabilities:
\tMulti-Link:
"""


# -- AP posture -------------------------------------------------------------

def test_posture_parses_wpa3_pmf_wps_and_phy_flags():
    rows = posture.parse_iw_scan_posture(IW_SCAN)
    by_ssid = {row.ssid: row for row in rows}
    assert len(rows) == 5
    lab = by_ssid["FIELD-LAB"]
    assert lab.wpa3 and lab.sae and not lab.transition
    assert lab.pmf == "required"
    assert lab.security == "WPA3"
    assert lab.he and not lab.eht
    assert lab.grade == "A" and lab.score == 100
    demo = by_ssid["cinder-demo"]
    assert demo.transition and demo.wpa2 and demo.wpa3
    assert demo.pmf == "optional"
    assert demo.grade == "B"
    assert any("transition" in item.text.lower() for item in demo.findings)
    guest = by_ssid["guest-open"]
    assert guest.security == "open" and guest.grade == "F"
    assert any(item.severity == "critical" for item in guest.findings)
    home = by_ssid["HomeNet"]
    assert home.wps and not home.wps_locked
    assert "TKIP" in home.group_cipher or "TKIP" in home.pairwise
    assert home.pmf == "off"
    assert home.grade == "F"
    mesh = by_ssid["office-mesh"]
    assert mesh.eht and mesh.mlo and mesh.band == "5"
    assert mesh.grade == "A"


def test_posture_summary_sort_and_export(tmp_path):
    rows = posture.parse_iw_scan_posture(IW_SCAN)
    stats = posture.summary(rows)
    assert stats["total"] == 5
    assert stats["open"] == 1
    assert stats["wpa3"] == 3
    assert stats["wps"] == 1
    assert stats["risky"] == 2
    ordered = posture.sort_rows(rows)
    assert ordered[0].grade == "F"
    assert ordered[-1].grade == "A"
    paths = SimpleNamespace(data=tmp_path)
    path = posture.save_audit(paths, rows)
    assert path.exists() and path.parent.name == "posture"
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["summary"]["total"] == 5
    assert any(ap["ssid"] == "FIELD-LAB" for ap in payload["aps"])
    report = "\n".join(posture.report_lines(rows))
    assert "WPA3" in report and "PMF" in report


def test_posture_cached_network_fallback():
    net = SimpleNamespace(ssid="Cafe", bssid="AA:BB:CC:DD:EE:FF", signal=70,
                          channel="6", security="WPA2/3")
    row = posture.posture_from_network(net)
    assert row.transition and row.security == "WPA2/3"
    assert row.source == "cache"
    row2 = posture.posture_from_network(SimpleNamespace(
        ssid="Old", bssid="AA:BB:CC:DD:EE:00", signal=40, channel="1",
        security="WPA"))
    assert row2.security == "WPA" and row2.wpa


def test_posture_screen_sim_and_export(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(PostureScreen(app))
        app.draw()
        screen = app.screen
        assert isinstance(screen, PostureScreen)
        assert screen.loaded and len(screen.rows) == 5
        labels = [item.label for item in screen.all_items]
        assert any("Export audit" in label for label in labels)
        assert any(label.startswith("[A]") for label in labels)
        assert any(label.startswith("[F]") for label in labels)
        screen._export()
        exported = list((app.paths.data / "loot" / "posture").glob("audit-*.json"))
        assert len(exported) == 1
        # Open an AP detail.
        ap_item = next(item for item in screen.all_items
                       if isinstance(item.data, posture.ApPosture))
        screen.on_activate(ap_item)
        assert isinstance(app.screen, TextScreen)
        app.pop()
        app.draw()
        assert app.canvas.image.size == (320, 170)
    finally:
        app.shutdown()


def test_posture_registered_and_active_scan(monkeypatch):
    assert any(row[0] == "posture" and row[4] == "field" for row in MODULES)
    monkeypatch.setattr(posture, "tool", lambda name: "/usr/bin/iw")
    monkeypatch.setattr(posture, "_iface", lambda iface=None: "wlan0")
    monkeypatch.setattr(posture, "run", lambda argv, timeout=8: (0, IW_SCAN, ""))
    rows, error = posture.active_scan()
    assert error == "" and len(rows) == 5
    argv_calls = []
    monkeypatch.setattr(posture, "run",
                        lambda argv, timeout=8: argv_calls.append(argv) or (1, "", "busy"))
    monkeypatch.setattr(posture.wifi, "scan_networks",
                        lambda target: [SimpleNamespace(
                            ssid="Net", bssid="02:11:22:33:44:66", signal=50,
                            channel="6", security="WPA2")])
    rows, error = posture.active_scan()
    assert len(rows) == 1 and rows[0].source == "cache"
    assert argv_calls and argv_calls[0][:4] == ["iw", "dev", "wlan0", "scan"]


# -- hcxtools / hashcat compatibility --------------------------------------

def test_hctools_version_and_hash_parsing():
    assert hctools.parse_version("hcxdumptool 8.1.1 (C) 2026 ZeroBeat") == (8, 1, 1)
    assert hctools.parse_version("v7.1.2") == (7, 1, 2)
    assert hctools.parse_version("no version here") is None
    assert hctools.version_at_least((8, 1, 0), (8, 1, 0))
    assert hctools.version_at_least((8, 0, 0), (8, 0, 0))
    assert not hctools.version_at_least((7, 1, 9), (8, 0, 0))
    text = (
        "WPA*01*pmkid*ap*client*essid***\n"
        "WPA*02*mic*ap*client*essid*nonce*eapol*00\n"
        "WPA*03*pmkid*ap*client*essid***\n"
        "WPA*04*mic*ap*client*essid*nonce*eapol*00\n"
        "not a hash"
    )
    info = hctools.inspect_hash_text(text)
    assert info["total"] == 4
    assert info["counts"]["WPA*01"] == 1
    assert info["counts"]["WPA*02"] == 1
    assert info["counts"]["WPA*03"] == 1
    assert info["counts"]["WPA*04"] == 1
    assert info["needs_hashcat8"] and info["ft_psk"]
    assert hctools.hashcat_supports_ft((8, 0, 0)) is True
    assert hctools.hashcat_supports_ft((7, 1, 2)) is False
    assert hctools.hashcat_supports_ft(None) is None
    old = hctools.inspect_hash_text("WPA*01*a*b*c*d***")
    assert not old["needs_hashcat8"]


def test_hctools_compatibility_warnings(monkeypatch):
    versions = {
        "hcxdumptool": ((8, 1, 1), "hcxdumptool 8.1.1"),
        "hcxpcapngtool": ((8, 1, 1), "hcxpcapngtool 8.1.1"),
        "hashcat": ((7, 1, 2), "v7.1.2"),
    }
    monkeypatch.setattr(hctools, "tool", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(hctools, "parse_tool_version",
                        lambda name, timeout=4.0: (*versions[name], ""))
    compat = hctools.compatibility()
    assert not compat["ok"]
    assert compat["ft_hash_supported"] is False
    assert any("hashcat" in warning for warning in compat["warnings"])
    versions["hashcat"] = ((8, 1, 0), "v8.1.0")
    compat = hctools.compatibility()
    assert compat["ok"] and compat["ft_hash_supported"] is True
    versions["hcxpcapngtool"] = ((9, 0, 0), "9.0")
    compat = hctools.compatibility()
    assert any("different releases" in warning for warning in compat["warnings"])
    assert "hcxdumptool 8.1.1" in compat["summary"]


def test_capture_argv_has_band_channel_bpf_and_rds():
    argv = hctools.capture_argv("wlan1", "6a", "/tmp/out.pcapng", "/tmp/f.bpf")
    assert argv[:7] == ["hcxdumptool", "-i", "wlan1", "-c", "6a", "-w", "/tmp/out.pcapng"]
    assert "--bpf" in argv and "--rds=1" in argv


def test_cracking_rejects_ft_hash_on_old_hashcat(tmp_path, monkeypatch):
    paths = SimpleNamespace(data=tmp_path)
    capture = tmp_path / "capture.22000"
    capture.write_text("WPA*03*pmkid*ap*client*essid***\n", encoding="utf-8")
    wordlist = tmp_path / "words.txt"
    wordlist.write_text("password\n", encoding="utf-8")
    monkeypatch.setattr(cracking, "tool", lambda name: "/usr/bin/hashcat")
    monkeypatch.setattr(hctools, "parse_tool_version",
                        lambda name, timeout=4.0: ((7, 1, 2), "v7.1.2", ""))
    logs = []
    job = SimpleNamespace(log=logs.append, progress=lambda *a: None,
                          cancel_event=threading.Event())
    result = cracking.crack(paths, capture, wordlist, job, tool_name="hashcat")
    assert result.error and "hashcat 8" in result.error
    assert any("cannot load WPA*03/WPA*04" in line for line in logs)
    # New hashcat is allowed to proceed; _run is mocked so it returns no key.
    monkeypatch.setattr(hctools, "parse_tool_version",
                        lambda name, timeout=4.0: ((8, 1, 0), "v8.1.0", ""))
    monkeypatch.setattr(cracking, "_run", lambda argv, job, timeout: (0, ["Status: Exhausted"]))
    result = cracking.crack(paths, capture, wordlist, job, tool_name="hashcat")
    assert not result.found and result.error == ""


# -- toolchain health -------------------------------------------------------

def test_toolchain_parse_status_and_summary(monkeypatch):
    spec = toolchain.SPEC_BY_KEY["hcxdumptool"]
    monkeypatch.setattr(toolchain, "run",
                        lambda argv, timeout=4: (0, "hcxdumptool 8.1.1 (C) 2026", ""))
    row = toolchain.parse_status(spec, "/usr/bin/hcxdumptool")
    assert row.status == "ok" and row.version_text == "8.1.1"
    monkeypatch.setattr(toolchain, "run",
                        lambda argv, timeout=4: (0, "hcxdumptool 6.3.5", ""))
    old = toolchain.parse_status(spec, "/usr/bin/hcxdumptool")
    assert old.status == "outdated" and old.minimum_text == "8.1.0"
    monkeypatch.setattr(toolchain, "run", lambda argv, timeout=4: (1, "", "help"))
    present = toolchain.parse_status(toolchain.SPEC_BY_KEY["responder"],
                                     "/usr/bin/Responder")
    assert present.status == "present" and present.present
    missing = toolchain.parse_status(spec, None)
    assert missing.status == "missing" and not missing.present
    stats = toolchain.summary([row, old, missing, present])
    assert stats["missing"] == 1 and stats["outdated"] == 1
    assert stats["missing_packages"] == ["hcxdumptool"]


def test_toolchain_apt_argv_and_update_job(monkeypatch):
    argv = toolchain.apt_argv(["hashcat", "hcxtools", "hashcat"], upgrade=True)
    assert argv[:6] == ["apt-get", "install", "-y", "--no-install-recommends",
                        "--only-upgrade", "hashcat"]
    assert argv.count("hashcat") == 1 and "hcxtools" in argv
    assert toolchain.apt_argv([]) == []
    calls = []

    def fake_run(argv, timeout=8):
        calls.append(argv)
        return 0, "Hit:1 repo", ""

    monkeypatch.setattr(toolchain, "run", fake_run)
    logs = []
    job = SimpleNamespace(log=logs.append)
    assert toolchain.run_apt_update(job) == 0
    assert calls[0] == ["apt-get", "update"]
    assert any("apt-get update exited 0" in line for line in logs)


def test_toolchain_screen_sim_detail_and_report(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(ToolchainScreen(app))
        app.draw()
        screen = app.screen
        assert isinstance(screen, ToolchainScreen)
        assert screen.rows and screen.stats["total"] == len(toolchain.SPECS)
        assert screen.stats["outdated"] >= 1
        assert screen.stats["missing"] >= 1
        labels = [item.label for item in screen.all_items]
        assert "Install missing" in labels and "Upgrade outdated" in labels
        report_item = next(item for item in screen.all_items if item.label == "Report")
        screen.on_activate(report_item)
        assert isinstance(app.screen, TextScreen)
        app.pop()
        row = next(item.data for item in screen.all_items
                   if isinstance(item.data, toolchain.ToolStatus)
                   and item.data.key == "hashcat")
        screen._detail(row)
        assert isinstance(app.screen, TextScreen)
        app.pop()
        app.draw()
        assert app.canvas.image.size == (320, 170)
        assert any(row[0] == "toolchain" and row[4] == "system" for row in MODULES)
    finally:
        app.shutdown()


# -- BLE GATT Lab -----------------------------------------------------------

def test_gatt_hex_and_models():
    assert gatt.hex_bytes(b"\x01\xff") == "01 ff"
    assert gatt.hex_bytes("01:ff") == "01 ff"
    assert gatt.parse_hex("01ff") == b"\x01\xff"
    assert gatt.parse_hex("0x01 ff") == b"\x01\xff"
    with pytest.raises(gatt.GattError):
        gatt.parse_hex("zz")
    services = gatt.sim_services()
    names = {service.name for service in services}
    assert "Battery Service" in names and "Environmental Sensing" in names
    flat = gatt.flatten_characteristics(services)
    battery = next(char for char in flat if char.uuid == "2a19")
    assert battery.name == "Battery Level" and battery.can_read and battery.can_notify
    assert battery.value_hex == "57"
    nus_rx = next(char for char in flat if char.uuid == "6e400002")
    assert nus_rx.can_write and not nus_rx.can_read
    assert gatt.service_name("6e400001") == "Nordic UART Service"
    assert "read" in gatt.property_list(0x02)
    assert "notify" in gatt.property_list(0x10)


def test_gatt_sim_session_read_write_subscribe_and_profile(tmp_path):
    session = gatt.SimGattSession()
    flat = gatt.flatten_characteristics(session.services)
    battery_idx = next(i for i, char in enumerate(flat) if char.uuid == "2a19")
    assert session.read_char(battery_idx) == bytes([87])
    assert session.read_char(battery_idx) == bytes([86])
    rx_idx = next(i for i, char in enumerate(flat) if char.uuid == "6e400002")
    session.write_char(rx_idx, b"AT\r\n")
    assert flat[rx_idx].value == b"AT\r\n"
    with pytest.raises(gatt.GattError):
        session.write_char(battery_idx, b"\x00")
    temp_idx = next(i for i, char in enumerate(flat) if char.uuid == "2a6e")
    session.subscribe_char(temp_idx)
    assert flat[temp_idx].subscribed and flat[temp_idx].notifications == 1
    session.unsubscribe_char(temp_idx)
    assert not flat[temp_idx].subscribed
    assert session.notifications and session.notifications[0]["char"] == "2a6e"
    snapshot = session.snapshot()
    assert snapshot["state"] == "connected"
    assert len(snapshot["services"]) == 4
    paths = SimpleNamespace(data=tmp_path)
    path = gatt.save_profile(paths, session.address, session.name,
                             session.services, session.notifications)
    assert path.exists() and stat.S_IMODE(path.stat().st_mode) == 0o600
    loaded = gatt.load_profile(path)
    assert loaded["address"] == session.address
    assert "Battery Level" in "\n".join(gatt.lines(profile=loaded))


def test_gatt_connect_sim_acquires_and_releases_bt_lease():
    from cinder.hardware import radio
    assert not radio.busy_bt()
    session = gatt.connect("C4:7C:8D:12:34:56", "LE Public", "Sim", sim=True)
    try:
        assert session.state == "connected"
        assert radio.busy_bt() == "gatt"
    finally:
        gatt.disconnect(session)
    assert not radio.busy_bt()


def test_gatt_screens_sim_and_char_flow(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        root = GattScreen(app)
        app.replace_root(root)
        root.on_enter()
        app.draw()
        labels = [item.label for item in root.all_items]
        assert "Scan BLE devices" in labels and "Saved profiles" in labels
        # Scan opens the simulator device list.
        root._scan()
        assert isinstance(app.screen, GattScanScreen)
        scan = app.screen
        assert len(scan.all_items) == 2
        device = scan.all_items[0].data
        device_screen = GattDeviceScreen(app, device)
        app.push(device_screen)
        app.draw()
        connect = next(item for item in device_screen.all_items
                       if item.label == "Connect & enumerate")
        device_screen.on_activate(connect)
        # Sim session connects synchronously inside the job; wait briefly.
        deadline = time.time() + 3
        while device_screen.session is None and time.time() < deadline:
            app.screen.on_tick(time.monotonic())
            app.draw()
            time.sleep(0.02)
        assert device_screen.session is not None
        assert app.gatt_session is device_screen.session
        device_screen._build()
        assert any("Battery Service" in item.label
                   for item in device_screen.all_items)
        app.draw()
        char_item = next(item for item in device_screen.all_items
                         if isinstance(item.data, int))
        device_screen.on_activate(char_item)
        assert isinstance(app.screen, GattCharScreen)
        char_screen = app.screen
        app.draw()
        assert any(item.label == "Read" for item in char_screen.all_items)
        char_screen._read()
        deadline = time.time() + 3
        while char_screen.job is not None and time.time() < deadline:
            app.screen.on_tick(time.monotonic())
            app.draw()
            time.sleep(0.02)
        assert app.canvas.image.size == (320, 170)
        # Leaving the device screen disconnects and releases the lease.
        app.pop()  # char -> device
        app.pop()  # device -> scan
        assert app.gatt_session is None
        from cinder.hardware import radio
        assert not radio.busy_bt()
        # Profile list renders even when empty.
        profiles = GattProfilesScreen(app)
        app.push(profiles)
        app.draw()
        assert app.canvas.image.size == (320, 170)
    finally:
        app.shutdown()


def test_gatt_is_registered_and_panic_stops_session(tmp_path):
    assert any(row[0] == "gatt" and row[4] == "tools" for row in MODULES)
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = _make_screen(app, "gatt")
        assert isinstance(screen, GattScreen)
        session = gatt.connect("C4:7C:8D:12:34:56", "LE Public", "Sim", sim=True)
        app.gatt_session = session
        app.panic_stop()
        assert app.gatt_session is None
        assert session.state == "idle"
    finally:
        app.shutdown()
