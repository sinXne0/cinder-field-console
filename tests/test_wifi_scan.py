"""Continuous Wi-Fi scanner: beacon parsing and the scan loop state."""

from __future__ import annotations

import time

import pytest

from cinder.hardware.wifi import (
    freq_to_channel,
    parse_iw_scan,
    parse_survey,
    security_from_block,
    signal_from_dbm,
    vendor_for,
)


@pytest.fixture(autouse=True)
def _isolate_live_cache(monkeypatch):
    from cinder.hardware import wifi

    monkeypatch.delenv("CINDER_CACHE_DIR", raising=False)
    wifi.set_cache_dir(None)
    yield
    wifi.set_cache_dir(None)

SAMPLE = """BSS 98:03:8e:cf:99:75(on wlan0)
	freq: 2437.0
	signal: -56.00 dBm
	SSID: WentzATTNetwork
	DS Parameter set: channel 6
	capability: ESS Privacy (0x0411)
	RSN:\t * Version: 1
		 * Group cipher: CCMP
		 * Pairwise ciphers: CCMP
		 * Authentication suites: PSK
	BSS Load:
		 * station count: 3
		 * channel utilization: 42/255
	HT operation:
		 * primary channel: 6
		 * secondary channel offset: above
		 * STA channel width: 40 MHz
BSS 6c:4b:b4:fb:cf:34(on wlan0) -- associated
	freq: 2437.0
	signal: -49.00 dBm
	SSID:
	DS Parameter set: channel 6
	RSN:\t * Version: 1
		 * Authentication suites: SAE PSK
	BSS Load:
		 * station count: 1
BSS 02:de:ad:be:ef:01(on wlan0)
	freq: 2412.0
	signal: -72.00 dBm
	SSID: guest-open
	DS Parameter set: channel 1
	capability: ESS (0x0401)
"""


def test_signal_from_dbm_is_bounded_and_monotonic():
    assert signal_from_dbm(-90) == 0
    assert signal_from_dbm(-30) == 100
    assert signal_from_dbm(-56) == 57
    assert 0 <= signal_from_dbm(-120) <= 100


def test_security_detection():
    assert security_from_block("RSN:\nAuthentication suites: PSK") == "WPA2"
    assert security_from_block("RSN:\nAuthentication suites: SAE") == "WPA3"
    assert security_from_block("RSN:\nAuthentication suites: SAE PSK") == "WPA2/3"
    assert security_from_block("RSN:\nAuthentication suites: 802.1X") == "WPA2-EAP"
    assert security_from_block("WPA:\t * Version: 1") == "WPA"
    assert security_from_block("capability: ESS") == "open"


def test_parse_iw_scan_extracts_fields():
    entries = parse_iw_scan(SAMPLE)
    assert len(entries) == 3
    by_bssid = {e.bssid: e for e in entries}
    first = by_bssid["98:03:8e:cf:99:75"]
    assert first.ssid == "WentzATTNetwork"
    assert first.dbm == -56
    assert first.channel == "6"
    assert first.freq == "2437"
    assert first.security == "WPA2"
    assert first.clients == 3
    assert first.utilization == 42
    assert first.width_mhz == 40
    hidden = by_bssid["6c:4b:b4:fb:cf:34"]
    assert hidden.ssid == ""
    assert hidden.security == "WPA2/3"
    assert hidden.clients == 1
    open_ap = by_bssid["02:de:ad:be:ef:01"]
    assert open_ap.security == "open"
    assert open_ap.channel == "1"


def test_vendor_lookup_matches_oui_format():
    # The host may not ship the IEEE OUI file; the lookup must never raise.
    assert vendor_for("98:03:8e:cf:99:75") in ("", "TP-Link Systems Inc.")


def test_cached_networks_unescapes_nmcli_colons(monkeypatch):
    from cinder.hardware import wifi

    sample = ("*:Cafe\\:Guest:6c\\:4b\\:b4\\:fb\\:cf\\:34:80:11:WPA2\n"
              " :plain:BSSID\\:HERE:70:6:WPA3\n")
    monkeypatch.setattr(wifi, "tool", lambda name: "/usr/bin/nmcli")
    monkeypatch.setattr(wifi, "run", lambda argv, timeout=8: (0, sample, ""))
    rows = wifi.cached_networks()
    assert rows[0].ssid == "Cafe:Guest"
    assert rows[0].bssid == "6c:4b:b4:fb:cf:34"
    assert rows[1].ssid == "plain"
    assert rows[1].bssid == "BSSID:HERE"


def test_cached_networks_merges_recent_live_snapshot(tmp_path, monkeypatch):
    import json

    from cinder.hardware import wifi

    sample = ("*:Cafe\\:Guest:6c\\:4b\\:b4\\:fb\\:cf\\:34:60:11:WPA2\n"
              " :plain:BSSID\\:HERE:70:6:WPA3\n")
    monkeypatch.setattr(wifi, "tool", lambda name: "/usr/bin/nmcli")
    monkeypatch.setattr(wifi, "run", lambda argv, timeout=8: (0, sample, ""))
    wifi.set_cache_dir(tmp_path)
    (tmp_path / wifi.LIVE_CACHE_NAME).write_text(json.dumps({
        "updated": time.time(),
        "iface": "wlan0",
        "networks": [
            {"ssid": "Cafe:Guest", "bssid": "6c:4b:b4:fb:cf:34", "signal": 88,
             "channel": "11", "security": "WPA2"},
            {"ssid": "LiveOnly", "bssid": "02:aa:bb:cc:dd:ee", "signal": 44,
             "channel": "1", "security": "WPA3"},
        ],
    }), encoding="utf-8")

    rows = wifi.cached_networks()
    by_bssid = {row.bssid: row for row in rows}
    # De-duplicated by BSSID and the stronger live signal wins.
    assert len(rows) == 3
    assert by_bssid["6c:4b:b4:fb:cf:34"].signal == 88
    assert by_bssid["6c:4b:b4:fb:cf:34"].in_use == "*"
    assert by_bssid["02:aa:bb:cc:dd:ee"].ssid == "LiveOnly"


def test_cached_networks_ignores_stale_live_snapshot(tmp_path, monkeypatch):
    import json

    from cinder.hardware import wifi

    sample = " :plain:BSSID\\:HERE:70:6:WPA3\n"
    monkeypatch.setattr(wifi, "tool", lambda name: "/usr/bin/nmcli")
    monkeypatch.setattr(wifi, "run", lambda argv, timeout=8: (0, sample, ""))
    wifi.set_cache_dir(tmp_path)
    (tmp_path / wifi.LIVE_CACHE_NAME).write_text(json.dumps({
        "updated": time.time() - wifi.LIVE_CACHE_TTL - 5,
        "iface": "wlan0",
        "networks": [{"ssid": "Old", "bssid": "02:aa:bb:cc:dd:ee",
                      "signal": 44, "channel": "1", "security": "WPA3"}],
    }), encoding="utf-8")

    rows = wifi.cached_networks()
    assert [row.ssid for row in rows] == ["plain"]


def test_scanner_persists_live_snapshot(tmp_path, monkeypatch):
    from cinder.hardware import wifi

    one = ("BSS 02:11:22:33:44:55(on wlan0)\n"
           "\tfreq: 2437.0\n\tsignal: -50.00 dBm\n\tSSID: FIRST\n"
           "\tDS Parameter set: channel 6\n\tRSN:\t * Version: 1\n")
    monkeypatch.setattr(wifi, "run", lambda argv, timeout=8.0, input_text=None: (0, one, ""))
    monkeypatch.setattr(wifi, "tool", lambda name: "/usr/bin/iw")
    monkeypatch.setattr(wifi, "interfaces", lambda: ["wlan0"])
    wifi.set_cache_dir(tmp_path)

    scanner = wifi.WifiScanner(dwell=0.01, scan_timeout=1)
    scanner.start()
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and scanner.cycles < 1:
        time.sleep(0.02)
    scanner.stop()

    iface, rows = wifi._live_snapshot()
    assert iface == "wlan0"
    assert [(row.ssid, row.bssid) for row in rows] == [("FIRST", "02:11:22:33:44:55")]


def test_scanner_accumulates_networks_across_cycles(monkeypatch):
    from cinder.hardware import wifi

    one = ("BSS 02:11:22:33:44:55(on wlan0)\n"
           "\tfreq: 2437.0\n\tsignal: -50.00 dBm\n\tSSID: FIRST\n"
           "\tDS Parameter set: channel 6\n\tRSN:\t * Version: 1\n")
    two = one + ("BSS 02:aa:bb:cc:dd:ee(on wlan0)\n"
                 "\tfreq: 2412.0\n\tsignal: -60.00 dBm\n\tSSID: SECOND\n"
                 "\tDS Parameter set: channel 1\n\tRSN:\t * Version: 1\n")
    outputs = [one, two, two]

    calls = {"n": 0}

    def fake_run(argv, timeout=8.0, input_text=None):
        idx = min(calls["n"], len(outputs) - 1)
        calls["n"] += 1
        return (0, outputs[idx], "")

    monkeypatch.setattr(wifi, "run", fake_run)
    monkeypatch.setattr(wifi, "tool", lambda name: "/usr/bin/iw")
    monkeypatch.setattr(wifi, "interfaces", lambda: ["wlan0"])

    scanner = wifi.WifiScanner(dwell=0.01, scan_timeout=1)
    scanner.start()
    import time
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and scanner.cycles < 2:
        time.sleep(0.02)
    scanner.stop()

    revision, cycles, nets = scanner.snapshot()
    assert cycles >= 2
    assert revision == cycles
    assert scanner.total_seen == 2
    assert {n.ssid for n in nets} == {"FIRST", "SECOND"}


SURVEY = """Survey data from wlan0
	frequency:			2437 MHz [in use]
	noise:				-92 dBm
	channel active time:		1000 ms
	channel busy time:		640 ms
	channel receive time:		400 ms
	channel transmit time:		12 ms
Survey data from wlan0
	frequency:			5180 MHz
	noise:				-95 dBm
	channel active time:		1000 ms
	channel busy time:		125 ms
	channel receive time:		80 ms
	channel transmit time:		0 ms
"""


def test_freq_to_channel():
    assert freq_to_channel(2412) == 1
    assert freq_to_channel(2437) == 6
    assert freq_to_channel(2484) == 14
    assert freq_to_channel(5180) == 36
    assert freq_to_channel(1234) is None


def test_parse_survey_airtime_and_noise():
    rows = parse_survey(SURVEY)
    assert len(rows) == 2
    assert rows[0].channel == 6
    assert rows[0].noise == -92
    assert rows[0].busy_pct == 64.0
    assert rows[0].in_use is True
    assert rows[1].channel == 36
    assert rows[1].busy_pct == 12.5


def test_parse_iw_scan_derives_5ghz_channel_from_frequency():
    text = ("BSS 02:aa:bb:cc:dd:ee(on wlan0)\n"
            "\tfreq: 5180.0\n"
            "\tsignal: -61.00 dBm\n"
            "\tSSID: five-ghz\n"
            "\tRSN:\t * Version: 1\n")
    entry = parse_iw_scan(text)[0]
    assert entry.channel == "36"
    assert entry.freq == "5180"


def test_parse_phy_bands_detects_24_and_5():
    text = ("Wiphy phy0\n"
            "\tBand 1:\n"
            "\t\tFrequencies:\n"
            "\t\t\t* 2412 MHz [1]\n"
            "\t\t\t* 2437 MHz [6]\n"
            "\tBand 2:\n"
            "\t\tFrequencies:\n"
            "\t\t\t* 5180 MHz [36]\n"
            "\t\t\t* 5745 MHz [149]\n")
    from cinder.hardware.wifi import parse_phy_bands
    assert parse_phy_bands(text) == {"2.4", "5"}


def test_parse_phy_bands_24_only():
    from cinder.hardware.wifi import parse_phy_bands
    assert parse_phy_bands("Band 1:\n* 2412 MHz [1]\n") == {"2.4"}


def test_scanner_falls_back_to_nmcli_when_iw_scan_is_busy(monkeypatch):
    from cinder.hardware import wifi
    import time

    monkeypatch.setattr(wifi, "tool", lambda name: "/usr/bin/iw")
    monkeypatch.setattr(
        wifi, "run",
        lambda argv, timeout=8.0, input_text=None: (1, "", "Device or resource busy"))
    monkeypatch.setattr(
        wifi, "scan_networks",
        lambda iface=None: [wifi.WifiNetwork("Cafe", "02:aa:bb:cc:dd:ee", 80,
                                             "11", "WPA2")])
    scanner = wifi.WifiScanner(dwell=0.01, scan_timeout=1)
    scanner.start()
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and scanner.cycles < 1:
        time.sleep(0.02)
    scanner.stop()
    _revision, _cycles, nets = scanner.snapshot()
    assert nets and nets[0].ssid == "Cafe"
    assert nets[0].channel == "11"
    assert scanner.last_error == ""
