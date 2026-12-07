"""Wi-Fi Ops hardware helpers, dashboard and screen tests."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from cinder.hardware import apnet, cracking, eap, kismet, pineap, recon, wps, wifiops


class Job:
    def __init__(self):
        self.lines = []
        self.cancel_event = threading.Event()

    def log(self, line):
        self.lines.append(str(line))

    def progress(self, *_args, **_kwargs):
        pass


def test_apnet_filters_and_nat(monkeypatch, tmp_path):
    lines = ["interface=wlan0"]
    apnet.apply_hostapd_filters(
        lines, tmp_path, allow_macs=["aa:bb:cc:dd:ee:01"],
        max_clients=5, isolate=True,
    )
    assert "macaddr_acl=1" in lines
    assert "max_num_sta=5" in lines
    assert "ap_isolate=1" in lines
    assert (tmp_path / "allow_macs.txt").read_text().strip() == "aa:bb:cc:dd:ee:01"

    calls = []
    monkeypatch.setattr(apnet, "tool", lambda name: "/usr/sbin/" + name)
    monkeypatch.setattr(apnet, "run",
                        lambda argv, timeout=8: calls.append(list(argv)) or (0, "", ""))
    state = apnet.enable_nat("wlan1", "wlan0", Job())
    assert state.enabled
    assert any("MASQUERADE" in " ".join(call) for call in calls)
    apnet.disable_nat(state)


def test_cracking_discovery_and_parse(tmp_path, monkeypatch):
    paths = SimpleNamespace(data=tmp_path)
    capture = tmp_path / "loot" / "handshakes" / "test.pcap"
    capture.parent.mkdir(parents=True)
    capture.write_bytes(b"pcap")
    wordlist = tmp_path / "wordlists" / "test.txt"
    wordlist.parent.mkdir(parents=True)
    wordlist.write_text("password\n")

    assert capture in cracking.discover_captures(paths)
    assert wordlist in cracking.discover_wordlists(paths)
    assert cracking.parse_aircrack(["KEY FOUND! [ hunter2 ]"]) == "hunter2"
    assert cracking.parse_hashcat(["hash:hunter2"]) == "hunter2"

    monkeypatch.setattr(cracking, "tool", lambda name: "/usr/bin/" + name
                        if name == "aircrack-ng" else None)
    monkeypatch.setattr(cracking, "_run",
                        lambda argv, job, timeout: (0, ["KEY FOUND! [ hunter2 ]"]))
    result = cracking.crack(paths, capture, wordlist, Job(), "auto", 30)
    assert result.found and result.key == "hunter2"
    assert (cracking.cracked_dir(paths) / "test.txt").is_file()


def test_cracking_discovery_survives_a_vanished_file(tmp_path, monkeypatch):
    paths = SimpleNamespace(data=tmp_path)
    root = tmp_path / "loot" / "handshakes"
    root.mkdir(parents=True)
    keep = root / "keep.pcap"
    gone = root / "gone.pcap"
    keep.write_bytes(b"pcap")
    gone.write_bytes(b"pcap")

    assert {p.name for p in cracking.discover_captures(paths)} == {
        "keep.pcap", "gone.pcap"}

    real_is_file = Path.is_file

    def flaky(path, *args, **kwargs):
        if path == gone:
            raise FileNotFoundError(path)
        return real_is_file(path, *args, **kwargs)

    monkeypatch.setattr(Path, "is_file", flaky)
    names = {p.name for p in cracking.discover_captures(paths)}
    assert names == {"keep.pcap"}


def test_kismet_loot_survives_a_vanished_file(tmp_path, monkeypatch):
    paths = SimpleNamespace(data=tmp_path)
    root = kismet.loot_root(paths)
    root.mkdir(parents=True)
    keep = root / "keep.kismet"
    gone = root / "gone.kismet"
    keep.write_bytes(b"x")
    gone.write_bytes(b"x")

    text = "\n".join(kismet.lines(paths))
    assert "keep.kismet" in text and "gone.kismet" in text

    real_is_file = Path.is_file

    def flaky(path, *args, **kwargs):
        if path == gone:
            raise FileNotFoundError(path)
        return real_is_file(path, *args, **kwargs)

    monkeypatch.setattr(Path, "is_file", flaky)
    text = "\n".join(kismet.lines(paths))
    assert "keep.kismet" in text
    assert "gone.kismet" not in text


def test_wps_commands_and_parser():
    argv = wps.build_reaver_argv("mon0", "aa:bb:cc:dd:ee:01", "6", "pixie")
    assert "-K" in argv and "1" in argv
    bully = wps.build_bully_argv("mon0", "aa:bb:cc:dd:ee:01", "6")
    assert "bully" == bully[0]
    result = wps.parse_result([
        "WPS PIN: '12345670'",
        "WPA PSK: 'hunter2'",
        "WARNING: Detected AP rate limiting",
    ])
    assert result.pin == "12345670"
    assert result.psk == "hunter2"
    assert result.rate_limited


def test_pineap_pool_and_config(tmp_path, monkeypatch):
    paths = SimpleNamespace(data=tmp_path)
    pineap.save_pool(paths, ["HomeNet", "CoffeeShop", "HomeNet"])
    assert pineap.load_pool(paths) == ["HomeNet", "CoffeeShop"]
    added = pineap.merge_probes(paths, {
        "ssids": [SimpleNamespace(ssid="Airport"), SimpleNamespace(ssid="HomeNet")]
    })
    assert added == 1
    assert "Airport" in pineap.load_pool(paths)

    monkeypatch.setattr(pineap, "_iface_mac", lambda iface: "02:00:00:00:00:01")
    config = pineap.build_hostapd("wlan0", ["HomeNet", "CoffeeShop"], 6, tmp_path)
    assert "ssid=HomeNet" in config
    assert "bss=wlan0_1" in config
    assert "ssid=CoffeeShop" in config
    assert "no-resolv" in pineap.build_dnsmasq("wlan0", "10.0.0.1", False)
    assert "no-resolv" not in pineap.build_dnsmasq("wlan0", "10.0.0.1", True)

    options = pineap.PineAPOptions(nat=True, max_clients=4, isolate=True)
    pineap.save_options(paths, options)
    loaded = pineap.load_options(paths)
    assert loaded.nat and loaded.max_clients == 4 and loaded.isolate


def test_eap_config_and_availability():
    config = eap.build_config("wlan0", "Corp", 6, Path("/tmp/eap.txt"))
    assert "ssid=Corp" in config
    assert "hostapd-mana" not in config
    assert "mana_wpaout=" in config


def test_wifiops_dashboard_http(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    loot = tmp_path / "loot" / "handshakes" / "test.pcap"
    loot.parent.mkdir(parents=True)
    loot.write_bytes(b"pcap-data")
    ap = recon.AP(bssid="02:11:22:33:44:55", ssid="FIELD-LAB", channel="6",
                  dbm=-42, security="WPA2")
    provider = lambda: {"mode": "monitor", "iface": "wlan0mon", "running": True,
                        "aps": [ap], "clients": [], "ssids": [], "packets": 10,
                        "pps": 2, "elapsed": 4, "errors": []}
    server = wifiops.OpsHTTPServer(("127.0.0.1", 0), paths, "tok", provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = "http://127.0.0.1:%d" % server.server_address[1]
    try:
        with urllib.request.urlopen(base + "/api/state.json?token=tok", timeout=5) as r:
            state = json.loads(r.read())
        assert state["aps"] == 1
        assert state["recent_aps"][0]["ssid"] == "FIELD-LAB"
        with urllib.request.urlopen(
                base + "/download?path=handshakes/test.pcap&token=tok", timeout=5) as r:
            assert r.read() == b"pcap-data"
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/api/state.json?token=wrong", timeout=5)
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(
                base + "/download?path=../etc/passwd&token=tok", timeout=5)
    finally:
        server.shutdown()
        server.server_close()


def test_loot_rows_tolerates_disappearing_files(tmp_path, monkeypatch):
    from cinder.screens import wifiops as screen

    root = tmp_path / "loot"
    root.mkdir()
    keep = root / "keep.pcap"
    gone = root / "gone.pcap"
    keep.write_bytes(b"x")
    gone.write_bytes(b"yy")
    assert len(screen._loot_rows(root)) == 2

    real_stat = Path.stat

    def flaky(path, *args, **kwargs):
        if path == gone:
            raise FileNotFoundError(path)
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", flaky)
    rows = screen._loot_rows(root)
    assert len(rows) == 1
    assert "keep.pcap" in rows[0]


def test_wifiops_screens_construct(tmp_path):
    from cinder.app import App
    from cinder.screens.home import HomeScreen
    from cinder.screens.wifiops import (
        AttackChainScreen, CrackingScreen, EapScreen, KismetScreen,
        PineAPOptionsScreen, PineAPScreen, RogueAPOptionsScreen,
        WifiOpsScreen, WpsToolsScreen,
    )

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        hub = WifiOpsScreen(app)
        app.push(hub)
        app.draw()
        assert any(item.label == "PineAP SSID pool" for item in hub.all_items)
        for screen in (PineAPScreen(app), PineAPOptionsScreen(app),
                       CrackingScreen(app), WpsToolsScreen(app), EapScreen(app),
                       AttackChainScreen(app), KismetScreen(app),
                       RogueAPOptionsScreen(app)):
            app.push(screen)
            app.draw()
            app.pop()
    finally:
        app.shutdown()
