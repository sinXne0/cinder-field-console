"""Mission Control, GPS diagnostics, queue and wardrive summary tests."""

from __future__ import annotations

import time
from types import SimpleNamespace

from cinder.app import App
from cinder.hardware import nightrider, upload_queue, wardrive
from cinder.screens.home import HomeScreen
from cinder.screens.adapters import AdapterScreen
from cinder.screens.gps import GpsScreen
from cinder.screens.mission import MissionControlScreen


def _paths(tmp_path):
    return SimpleNamespace(data=tmp_path, logs=tmp_path / "logs",
                           cache=tmp_path / "cache")


def _csv(tmp_path, rows: int = 1):
    root = tmp_path / "wardrive"
    root.mkdir(parents=True, exist_ok=True)
    path = root / "wardrive-20261215-120000.csv"
    lines = [
        "WigleWifi-1.6,appRelease=CINDER",
        wardrive.CSV_HEADER,
    ]
    for index in range(rows):
        lat = 40.0 + index * 0.001
        lines.append(
            f"aa:bb:cc:dd:ee:{index:02x},Net{index},[WPA2][ESS],"
            f"2026-12-15 12:00:0{index},6,2437,-50,{lat:.6f},-75.0,10,5,,,WIFI")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_antenna_labels():
    assert wardrive.antenna_label("OPEN") == "INT ANT"
    assert wardrive.antenna_label("OK") == "EXT ANT"
    assert wardrive.antenna_label("SHORT") == "ANT SHORT"
    assert wardrive.antenna_label("") == ""


def test_upload_queue_retries_only_failed_service(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    path = _csv(tmp_path, rows=1)
    upload_queue.enqueue(paths, path.name)
    assert upload_queue.pending_count(paths) == 1

    calls = {"wigle": 0, "wdg": 0}

    def wigle_ok(*args, **kwargs):
        calls["wigle"] += 1
        return True, "ok"

    def wdg_fail(*args, **kwargs):
        calls["wdg"] += 1
        return False, "no network"

    monkeypatch.setattr(wardrive, "upload", wigle_ok)
    monkeypatch.setattr(wardrive, "upload_wdgwars", wdg_fail)
    results = upload_queue.process_pending(paths)
    assert results[0]["state"] == "pending"
    assert results[0]["wigle_ok"] is True
    assert calls == {"wigle": 1, "wdg": 1}

    monkeypatch.setattr(wardrive, "upload_wdgwars",
                        lambda *a, **k: (True, "ok"))
    results = upload_queue.process_pending(paths)
    assert results[0]["state"] == "done"
    assert upload_queue.pending_count(paths) == 0
    assert calls["wigle"] == 1  # already accepted, not resent


def test_fix_before_record_waits_for_fix(tmp_path):
    class G:
        fix_value = None
        last_error = ""

        def fix(self):
            return self.fix_value

    class Empty:
        error = ""

        def snapshot(self):
            return []

    gps = G()
    recorder = nightrider.NightriderRecorder(
        _paths(tmp_path), Empty(), Empty(), gps)
    recorder.start(wait_for_fix=True)
    try:
        time.sleep(0.2)
        assert recorder.file is None
        gps.fix_value = wardrive.GpsFix(40.0, -75.0, 10, 5, "dongle")
        deadline = time.time() + 3.0
        while recorder.file is None and time.time() < deadline:
            time.sleep(0.1)
        assert recorder.file is not None
        assert recorder.file.is_file()
    finally:
        recorder.stop()


def test_summary_file_counts_and_saves(tmp_path):
    path = _csv(tmp_path, rows=3)
    summary = nightrider.summarize_file(
        path, duration=120.0, stats={"wifi": 3, "ble": 0, "open": 1},
        source="dongle")
    assert summary["rows"] == 3
    assert summary["wifi_rows"] == 3
    assert summary["unique_macs"] == 3
    assert summary["distance_m"] > 0
    saved = nightrider.save_summary(path, summary)
    assert saved is not None and saved.is_file()
    lines = nightrider.summary_lines(summary, queued=True)
    assert any("queued for retry" in line for line in lines)


def test_new_screens_construct_and_draw(tmp_path, monkeypatch):
    monkeypatch.setattr("cinder.screens.adapters.radio.interface_rows",
                        lambda: [])
    monkeypatch.setattr("cinder.screens.adapters.bluetooth.adapter_info",
                        lambda: ["Controller 00:11"])
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        for cls in (GpsScreen, MissionControlScreen, AdapterScreen):
            screen = cls(app)
            app.push(screen)
            app.draw()
            assert app.canvas.image.size == (320, 170)
            app.pop()
    finally:
        app.shutdown()


class _FakeMonitor:
    def __init__(self, iface, created_from="", bands=None, dwell=0.25):
        self.iface = iface
        self.created_from = created_from
        self.started = False
        self.stopped = False
        self.error = ""

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    @property
    def running(self):
        return self.started and not self.stopped

    def snapshot(self):
        return []

    def stats(self):
        return {"mode": "monitor", "clients": 3, "probes": 2, "pps": 5}


class _FakeManaged:
    def __init__(self, iface=None, **kwargs):
        self.iface = iface or "wlan0"
        self.started = False
        self.stopped = False
        self.error = ""

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    @property
    def running(self):
        return self.started and not self.stopped

    def snapshot(self):
        return []


def test_wardrive_wifi_prefers_monitor_then_falls_back(monkeypatch):
    created = []

    def fake_monitor(iface, created_from="", bands=None, dwell=0.25):
        source = _FakeMonitor(iface, created_from, bands, dwell)
        created.append(source)
        return source

    monkeypatch.setattr(nightrider, "MonitorWifiSource", fake_monitor)
    monkeypatch.setattr(nightrider, "WifiSource", _FakeManaged)
    monkeypatch.setattr(nightrider.recon, "ensure_monitor",
                        lambda: ("wlan0mon", "wlan0", ""))
    source = nightrider.WardriveWifiSource("wlan0", mode="auto")
    source.start()
    assert source.mode == "monitor"
    assert source.iface == "wlan0mon"
    assert created[0].started
    assert source.stats()["clients"] == 3
    source.stop()
    assert created[0].stopped

    monkeypatch.setattr(nightrider.recon, "ensure_monitor",
                        lambda: ("", "", "no monitor adapter"))
    fallback = nightrider.WardriveWifiSource("wlan0", mode="auto")
    fallback.start()
    assert fallback.mode == "managed"
    assert fallback.iface == "wlan0"
    assert "no monitor" in fallback.fallback_reason
    fallback.stop()


def test_wardrive_wifi_monitor_only_rejects_fallback(monkeypatch):
    monkeypatch.setattr(nightrider, "WifiSource", _FakeManaged)
    monkeypatch.setattr(nightrider.recon, "ensure_monitor",
                        lambda: ("", "", "no monitor adapter"))
    source = nightrider.WardriveWifiSource("wlan0", mode="monitor")
    try:
        source.start()
    except RuntimeError as exc:
        assert "no monitor" in str(exc)
    else:
        raise AssertionError("monitor-only source should not fall back")
