"""Spectrum aggregation, RTL-SDR parsing and session tests."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from cinder.hardware import spectrum
from cinder.hardware.spectrum import SpectrumRow


def entry(channel: str, dbm: int, ssid: str = "") -> SimpleNamespace:
    return SimpleNamespace(channel=channel, dbm=dbm, ssid=ssid,
                           vendor="", signal=0)


def test_wifi_row_aggregates_channels():
    row = spectrum.wifi_row([
        entry("6", -42, "FIELD-LAB"),
        entry("6", -70, "lab-guest"),
        entry("11", -55, "cinder-demo"),
        entry("1", -88, "open"),
    ], "2.4")
    assert row.meta["kind"] == "wifi"
    assert row.meta["aps"] == 4
    assert row.values[5] == -42          # channel 6
    assert row.values[10] == -55         # channel 11
    assert row.meta["counts"][5] == 2
    assert row.peak_index == 5
    assert row.peak_dbm == -42
    assert len(row.bins) == 14
    assert row.meta["quiet_channel"] in spectrum.WIFI_BANDS["2.4"]


def test_empty_wifi_row_is_noise_floor():
    row = spectrum.wifi_row([], "2.4")
    assert row.meta["aps"] == 0
    assert max(row.values) == spectrum.NOISE_FLOOR
    assert all(value == 0.0 for value in row.bins)


def test_parse_rtl_power_line():
    line = ("2026-12-04, 12:00:00, 88000000, 89000000, 200000, 50, "
            "-50.1, -80.2, -, -62.5")
    row = spectrum.parse_rtl_power_line(line, "FM")
    assert row is not None
    assert row.meta["kind"] == "sdr"
    assert row.meta["low_hz"] == 88_000_000
    assert row.meta["high_hz"] == 89_000_000
    assert row.values == (-50.1, -80.2, -100.0, -62.5)
    assert row.meta["missing_bins"] == [2]
    assert row.peak_index == 0
    assert row.band == "FM"
    assert row.ticks[0][1] == "88.00"
    assert row.ticks[-1][1] == "89.00"


def test_parse_rtl_power_rejects_short_or_empty_lines():
    assert spectrum.parse_rtl_power_line("not a sweep") is None
    assert spectrum.parse_rtl_power_line(
        "2026-12-04, 12:00:00, 88000000, 89000000, 200000, 50") is None
    assert spectrum.parse_rtl_power_line(
        "2026-12-04, 12:00:00, 88000000, 89000000, 200000, 50, -, -") is None


def test_sim_session_history_source_and_band():
    session = spectrum.SpectrumSession(sim=True)
    assert len(session.rows) == 36
    assert session.sources() == ["wifi", "sdr"]
    assert session.bands() == list(spectrum.WIFI_BANDS)
    assert session.running() is False

    session.set_source("sdr")
    assert session.source == "sdr"
    assert session.band == "FM"
    assert session.bands() == list(spectrum.SDR_PRESETS)
    session.cycle_band()
    assert session.band in spectrum.SDR_PRESETS
    session.cycle_source()
    assert session.source == "wifi"


def test_preview_replaces_history_with_a_cached_row(monkeypatch):
    session = spectrum.SpectrumSession(sim=True)
    monkeypatch.setattr(spectrum.wifi, "cached_networks", lambda: [
        entry("6", -44, "FIELD-LAB"), entry("11", -61, "cinder-demo")])
    row = session.preview()
    assert row is not None
    assert row.meta["cached"] is True
    assert row.meta["aps"] == 2
    assert list(session.rows) == [row]


def test_sim_sample_and_export(tmp_path: Path):
    session = spectrum.SpectrumSession(SimpleNamespace(data=tmp_path), sim=True)
    session.start()
    row = session.sample()
    assert row is not None
    assert len(session.rows) == 37
    assert session.status()["rows"] == 37

    class Job:
        def __init__(self):
            self.lines = []
        def log(self, line):
            self.lines.append(line)
        def progress(self, *_args):
            pass

    job = Job()
    path = session.export(job)
    assert path.exists()
    assert "timestamp,source,band,index,dbm,normalised" in path.read_text()
    session.stop()


def test_waterfall_image_preserves_palette():
    from cinder.screens.spectrum import waterfall_image

    row = SpectrumRow(
        ts=0.0, band="WI-FI 2.4G",
        bins=(0.0, 0.5, 1.0), values=(-100.0, -60.0, -25.0),
        ticks=((0.0, "1"), (1.0, "3")), peak_index=2, peak_dbm=-25.0)
    image = waterfall_image([row], 30, 12)
    assert image.size == (30, 12)
    # The strongest bin must be warmer than the quiet one.
    left = image.getpixel((0, 11))
    right = image.getpixel((29, 11))
    assert right[0] > left[0]
    assert right[1] > left[1]
    assert right[2] > left[2]


def test_wifi_row_merges_survey_bss_load_and_interference():
    from cinder.hardware import wifi

    strong = entry("6", -42, "FIELD-LAB")
    strong.utilization = 51
    strong.clients = 2
    strong.width_mhz = 40
    weak = entry("6", -70, "lab-guest")
    surveys = [
        wifi.Survey(2412, noise=-96, active_ms=1000, busy_ms=90),
        wifi.Survey(2422, noise=-97, active_ms=1000, busy_ms=700),
        wifi.Survey(2437, noise=-93, active_ms=1000, busy_ms=650),
    ]
    row = spectrum.wifi_row([strong, weak, entry("1", -80)], "2.4", surveys)
    idx6 = 5
    assert row.meta["busy"][idx6] == 65.0
    assert row.meta["noise"][idx6] == -93
    assert row.meta["bss_load"][idx6] == pytest.approx(51 * 100 / 255)
    assert row.meta["clients"][idx6] == 2
    assert row.meta["widths"][idx6] == [40]
    assert 6 in row.meta["congested"]
    assert 3 in row.meta["interference"]
    assert row.meta["best_channel"] in (1, 6, 11)
    assert row.meta["ap_rows"][0]["ssid"] == "FIELD-LAB"


def test_survey_changes_waterfall_bins():
    from cinder.hardware import wifi

    quiet = spectrum.wifi_row([entry("1", -80)], "2.4", [
        wifi.Survey(2412, noise=-96, active_ms=1000, busy_ms=0)])
    busy = spectrum.wifi_row([entry("1", -80)], "2.4", [
        wifi.Survey(2412, noise=-96, active_ms=1000, busy_ms=900)])
    assert busy.bins[0] > quiet.bins[0]


def test_channel_detail_lines_include_airtime_and_aps():
    from cinder.screens.spectrum import _channel_lines

    row = spectrum.wifi_row(
        [entry("6", -42, "FIELD-LAB")], "2.4",
        [spectrum.wifi.Survey(2437, noise=-93, active_ms=1000, busy_ms=600)])
    lines = "\n".join(_channel_lines(row))
    assert "busy" in lines
    assert "FIELD-LAB" in lines
    assert "best ch" in lines


def test_export_writes_csv_and_json_with_busy_columns(tmp_path: Path):
    class Job:
        def __init__(self):
            self.lines = []
        def log(self, line):
            self.lines.append(line)
        def progress(self, *_args):
            pass

    session = spectrum.SpectrumSession(SimpleNamespace(data=tmp_path), sim=True)
    session.start()
    session.sample()
    path = session.export(Job())
    assert path.exists()
    assert "timestamp,source,band,index,dbm,normalised,busy_pct,noise_dbm" in path.read_text()
    payload = json.loads(path.with_suffix(".json").read_text())
    assert payload["source"] == "wifi"
    assert payload["rows"]
    assert "busy" in payload["rows"][0]["meta"]
    session.stop()


def test_recon_entries_from_snapshot():
    from types import SimpleNamespace
    from cinder.hardware import spectrum

    ap = SimpleNamespace(bssid="02:11:22:33:44:55", ssid="FIELD-LAB",
                         channel="6", frequency="2437", dbm=-44,
                         security="WPA2", vendor="M5Stack",
                         clients={"aa:bb:cc:dd:ee:ff"})
    entries = spectrum.recon_entries({"aps": [ap]})
    assert len(entries) == 1
    assert entries[0].ssid == "FIELD-LAB"
    assert entries[0].channel == "6"
    assert entries[0].clients == 1


def test_session_bands_follow_adapter():
    session = spectrum.SpectrumSession(sim=True)
    session.wifi.bands = {"2.4"}
    assert session.bands() == ["2.4"]
    session.wifi.bands = {"2.4", "5"}
    assert session.bands() == ["2.4", "5"]


def test_cycle_dwell_and_ap_lines():
    from cinder.screens.spectrum import _ap_lines

    session = spectrum.SpectrumSession(sim=True)
    first = session.wifi.dwell
    assert session.cycle_dwell() != first
    row = session.latest()
    assert row is not None
    text = "\n".join(_ap_lines(row))
    assert "access points" in text
    assert "FIELD-LAB" in text


def test_spectrum_falls_back_when_monitor_sees_no_aps(monkeypatch):
    from types import SimpleNamespace

    session = spectrum.WifiSpectrum(sim=True)
    session.sim = False
    session.mode = "monitor"
    session.iface = "mon0"
    session.bands = {"2.4"}
    session.monitor = SimpleNamespace(
        running=True,
        mode="monitor",
        snapshot=lambda: {"aps": [], "errors": []},
        stop=lambda: None,
    )
    session._monitor_empty_since = 1.0
    session._monitor_reset_tried = True
    monkeypatch.setattr(spectrum.time, "monotonic", lambda: 20.0)
    monkeypatch.setattr(session, "_start_managed", lambda: (True, "managed wlan0"))
    row = spectrum.SpectrumRow(
        ts=0.0, band="WI-FI 2.4G", bins=(0.5,), values=(-50.0,),
        ticks=((0.0, "1"),), peak_index=0, peak_dbm=-50.0,
        meta={"kind": "wifi", "mode": "managed", "iface": "wlan0"})
    monkeypatch.setattr(session, "_managed_sample", lambda _band: row)
    result = session.sample("2.4")
    assert session.prefer_managed is True
    assert result is row
    assert result.meta["mode"] == "managed"


def test_managed_sample_keeps_cached_row_during_first_scan(monkeypatch):
    from types import SimpleNamespace

    session = spectrum.WifiSpectrum(sim=True)
    session.sim = False
    session.error = ""
    session.iface = "wlan0"
    session.scanner = SimpleNamespace(
        snapshot=lambda: (0, 0, []),
        cycles=0,
        last_error="",
    )
    monkeypatch.setattr(session, "survey", lambda band="2.4": [])
    assert session._managed_sample("2.4") is None


def test_spectrum_defaults_to_managed_and_mode_toggle():
    session = spectrum.SpectrumSession(sim=True)
    assert session.wifi.prefer_managed is True
    assert session.toggle_wifi_mode() == "monitor"
    assert session.wifi.prefer_managed is False
    assert session.toggle_wifi_mode() == "managed"
    assert session.wifi.prefer_managed is True


def test_monitor_silence_starts_one_background_recovery(monkeypatch):
    from types import SimpleNamespace

    session = spectrum.WifiSpectrum(sim=True)
    session.sim = False
    session.mode = "monitor"
    session.iface = "wlan1"
    session.monitor = SimpleNamespace(
        running=True,
        snapshot=lambda: {"aps": [], "frames": 0, "raw_frames": 0, "errors": []},
        stop=lambda: None,
    )
    session._monitor_empty_since = 1.0
    calls = []
    monkeypatch.setattr(spectrum.time, "monotonic", lambda: 6.0)
    monkeypatch.setattr(session, "_start_monitor_recovery",
                        lambda: calls.append(True))
    assert session.sample("2.4") is None
    assert calls == [True]
    assert session._monitor_reset_tried is True


def test_monitor_error_filter_ignores_channel_plan_noise():
    assert spectrum.monitor_error([
        "kernel reports: (extension) channel is disabled\ncommand failed: Invalid argument (-22)",
    ]) == ""
    assert spectrum.monitor_error(["permission denied"]) == "permission denied"
    assert spectrum.monitor_error([]) == ""


def test_spectrum_screen_channel_cursor_moves(tmp_path):
    from cinder.app import App
    from cinder.input.keys import KeyEvent
    from cinder.screens.home import HomeScreen
    from cinder.screens.spectrum import SpectrumScreen

    app = App(sim=True, data_dir=tmp_path)
    try:
        app.replace_root(HomeScreen(app))
        screen = SpectrumScreen(app)
        app.push(screen)
        app.draw()
        start = screen.cursor
        assert screen.on_key(KeyEvent("right"))
        assert screen.cursor == start + 1
        assert screen.on_key(KeyEvent("left"))
        assert screen.cursor == start
    finally:
        app.shutdown()


def test_spectrum_ap_list_is_interactive(tmp_path):
    from cinder.app import App
    from cinder.screens.home import HomeScreen
    from cinder.screens.spectrum import SpectrumAPScreen, SpectrumScreen

    app = App(sim=True, data_dir=tmp_path)
    try:
        app.replace_root(HomeScreen(app))
        spectrum_screen = SpectrumScreen(app)
        app.push(spectrum_screen)
        spectrum_screen.session.rows.clear()
        spectrum_screen.session.start()
        for _ in range(20):
            spectrum_screen.session.sample()
        ap_screen = SpectrumAPScreen(app, spectrum_screen.session)
        app.push(ap_screen)
        app.draw()
        assert ap_screen.all_items
        first = ap_screen.all_items[0]
        assert "ch" in first.detail
        ap_screen.on_activate(first)
        assert app.screen.title in ("<hidden>", first.label)
    finally:
        app.shutdown()
