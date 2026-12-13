"""Pwnagotchi-style autonomous capture: selection, config and simulator."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

from cinder.config import Settings, load_settings
from cinder.hardware import pwnagotchi, radio, recon


def _ap(bssid, ssid, security="WPA2", channel="6", dbm=-45,
        clients=(), age=0.0):
    now = time.time() - age
    row = recon.AP(bssid=bssid, ssid=ssid, channel=channel, dbm=dbm,
                   security=security, last_seen=now, first_seen=now - 5)
    row.clients.update(clients)
    return row


def test_config_from_settings():
    settings = Settings(
        pwnagotchi_bands="2.4",
        pwnagotchi_whitelist="Home, aa:bb:cc",
        pwnagotchi_deauth=False,
        pwnagotchi_epoch_seconds=999,
        pwnagotchi_capture_seconds=1,
        pwnagotchi_max_targets=9,
    )
    config = pwnagotchi.config_from_settings(settings)
    assert config.bands == {"2.4"}
    assert config.whitelist == ["home", "aa:bb:cc"]
    assert config.deauth is False
    assert config.epoch_seconds == 180
    assert config.capture_seconds == 8
    assert config.max_targets == 5
    assert config.channels == list(range(1, 14))


def test_target_selection_filters_and_orders():
    aps = [
        _ap("02:00:00:00:00:01", "open", security="open", clients=("aa:00:00:00:00:01",)),
        _ap("02:00:00:00:00:02", "Home", clients=("aa:00:00:00:00:02",)),
        _ap("02:00:00:00:00:03", "Far", dbm=-80, clients=("aa:00:00:00:00:03",)),
        _ap("02:00:00:00:00:04", "Near", dbm=-40, clients=("aa:00:00:00:00:04",)),
        _ap("02:00:00:00:00:05", "Stale", age=200),
        _ap("02:00:00:00:00:06", "NoClient", dbm=-50,
            clients=()),
    ]
    targets = pwnagotchi.select_targets(
        aps, {}, ["home"], time.time())
    assert [row.bssid for row in targets] == [
        "02:00:00:00:00:04", "02:00:00:00:00:03",
        "02:00:00:00:00:06"]
    # Open, whitelisted and stale APs are excluded.
    assert "02:00:00:00:00:01" not in [row.bssid for row in targets]
    assert "02:00:00:00:00:02" not in [row.bssid for row in targets]
    assert "02:00:00:00:00:05" not in [row.bssid for row in targets]
    # Clients sort ahead of the no-client target.
    assert targets[0].clients == ["aa:00:00:00:00:04"]
    assert targets[-1].bssid == "02:00:00:00:00:06"


def test_target_selection_retry_window():
    now = time.time()
    ap = _ap("02:00:00:00:00:07", "Retry")
    assert pwnagotchi.select_targets([ap], {}, [], now)
    assert not pwnagotchi.select_targets(
        [ap], {"02:00:00:00:00:07": now}, [], now)


def test_radio_status_detects_awus036acs(monkeypatch, tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    engine = pwnagotchi.PwnagotchiEngine(paths, Settings(), sim=False)
    monkeypatch.setattr(radio, "interface_rows", lambda: [{
        "name": "wlan0", "monitor": False, "default": True, "usb": False,
        "driver": "brcmfmac",
    }])
    ok, detail = engine.radio_status(refresh=True)
    assert ok is False and "AWUS036ACS" in detail
    monkeypatch.setattr(radio, "interface_rows", lambda: [{
        "name": "wlan1", "monitor": True, "default": False, "usb": True,
        "driver": "rtl88XXau",
    }])
    ok, detail = engine.radio_status(refresh=True)
    assert ok is True and "wlan1" in detail and "rtl88XXau" in detail


def test_engine_simulator_lifecycle(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    engine = pwnagotchi.PwnagotchiEngine(paths, Settings(), sim=True)
    assert engine.radio_status()[0] is True
    ok, message = engine.start()
    assert ok, message
    assert engine.running
    time.sleep(0.3)
    status = engine.status()
    assert status["state"] in ("ready", "recon", "pwnd")
    assert status["radio"] is True
    assert status["bands"] in ("2.4", "2.4/5")
    engine.stop()
    time.sleep(0.2)
    assert engine.running is False
    assert engine.status()["state"] == "idle"


def test_engine_loot_lines(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    engine = pwnagotchi.PwnagotchiEngine(paths, Settings(), sim=True)
    lines = engine.loot_lines()
    assert any("Pwnagotchi loot" in line for line in lines)
    assert any("captured files" in line for line in lines)


def test_pwnagotchi_settings_round_trip(tmp_path):
    p = tmp_path / "settings.json"
    paths = SimpleNamespace(settings=p)
    p.write_text(json.dumps({
        "pwnagotchi_bands": "2.4",
        "pwnagotchi_whitelist": "HomeNet",
        "pwnagotchi_deauth": False,
        "pwnagotchi_epoch_seconds": 45,
        "pwnagotchi_capture_seconds": 30,
        "pwnagotchi_max_targets": 3,
    }))
    settings = load_settings(paths)
    assert settings.pwnagotchi_bands == "2.4"
    assert settings.pwnagotchi_whitelist == "HomeNet"
    assert settings.pwnagotchi_deauth is False
    assert settings.pwnagotchi_epoch_seconds == 45
    assert settings.pwnagotchi_capture_seconds == 30
    assert settings.pwnagotchi_max_targets == 3

    p.write_text(json.dumps({"pwnagotchi_bands": "6ghz"}))
    assert load_settings(paths).pwnagotchi_bands == "2.4/5"
