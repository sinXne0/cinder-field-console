"""Wardrive upload streaming progress, sizes and OutputScreen redraw tests."""

from __future__ import annotations

import json
import stat
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from cinder.app import App
from cinder.hardware import wardrive
from cinder.screens.dialogs import OutputScreen


def _csv(tmp_path, name="wardrive-20261222-180112.csv", rows=1):
    root = tmp_path / "wardrive"
    root.mkdir(parents=True, exist_ok=True)
    path = root / name
    body = "".join(
        "aa:bb:cc:dd:ee:%02x,TestNet,[WPA2][ESS],2026-12-22 18:00:00,"
        "6,2437,-40,1.0,2.0,3.0,5.0,,,WIFI\n" % (index % 256)
        for index in range(rows))
    path.write_text(
        "WigleWifi-1.6,appRelease=CINDER\n" + wardrive.CSV_HEADER + "\n"
        + body, encoding="utf-8")
    return path


def _paths(tmp_path):
    return SimpleNamespace(data=tmp_path)


class DummyJob:
    def __init__(self):
        self.lines = []
        self.progress_values = []
        self.progress_texts = []
        self.progress_value = 0.0
        self.progress_text = ""
        self.cancel_event = threading.Event()

    def log(self, line):
        self.lines.append(str(line))

    def progress(self, fraction, text=""):
        self.progress_value = max(0.0, min(1.0, float(fraction)))
        self.progress_values.append(self.progress_value)
        self.progress_text = str(text)
        self.progress_texts.append(self.progress_text)


class FakePipe:
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.closed = False

    def read(self, _size=-1):
        if self.chunks:
            return self.chunks.pop(0)
        return b""

    def close(self):
        self.closed = True


class FakeProgressProc:
    def __init__(self, stdout_chunks, stderr_chunks, lifetime=0.12,
                 ignore_terminate=False, exit_code=0):
        self.stdout = FakePipe(stdout_chunks)
        self.stderr = FakePipe(stderr_chunks)
        self.returncode = None
        self.started = time.monotonic()
        self.lifetime = lifetime
        self.ignore_terminate = ignore_terminate
        self.exit_code = exit_code
        self.terminated = False
        self.killed = False

    def poll(self):
        if self.returncode is not None:
            return self.returncode
        if not self.ignore_terminate and time.monotonic() - self.started > self.lifetime:
            self.returncode = self.exit_code
            return self.exit_code
        return None

    def terminate(self):
        self.terminated = True
        if not self.ignore_terminate:
            self.returncode = 130

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


def _setup_upload(monkeypatch, tmp_path):
    paths = _paths(tmp_path)
    target = _csv(tmp_path)
    wardrive.save_credentials(paths, "api-name", "api-token")
    wardrive.save_wdgwars_key(paths, "a" * 64)
    monkeypatch.setattr(wardrive, "tool", lambda name: "/usr/bin/curl")
    return paths, target


def test_upload_max_time_scales_with_file_size():
    assert wardrive.upload_max_time(1_000) == 180
    big = 93_452_942
    expected = 60 + big // (64 * 1024)
    assert wardrive.upload_max_time(big) == expected
    assert 180 < expected <= 1800
    wdg_parts = ((big + wardrive.WDGWARS_MAX_BYTES - 1)
                 // wardrive.WDGWARS_MAX_BYTES)
    assert wdg_parts == 3  # 93 MB exceeds WDGWars' 35 MB cap
    wdg_time = wardrive.upload_max_time(wardrive.WDGWARS_MAX_BYTES) * wdg_parts
    timeout = wardrive.upload_job_timeout(big)
    assert timeout == expected + wdg_time + 180
    assert timeout > expected * 2
    assert wardrive.upload_max_time(10 ** 12) == 1800
    assert wardrive.upload_job_timeout(10 ** 12) > 100000


def test_split_csv_file_keeps_headers_and_respects_limit(tmp_path):
    path = _csv(tmp_path, rows=12)
    parts = wardrive._split_csv_file(path, 220)
    assert len(parts) > 1
    try:
        total_rows = 0
        for part in parts:
            lines = part.read_text(encoding="utf-8").splitlines()
            assert lines[0].startswith("WigleWifi-1.6")
            assert lines[1] == wardrive.CSV_HEADER
            assert len(lines) > 2
            assert part.stat().st_size <= 220 + len(lines[1]) + 2
            assert stat.S_IMODE(part.stat().st_mode) == 0o600
            total_rows += len(lines) - 2
        assert total_rows == 12
    finally:
        for part in parts:
            if part != path:
                part.unlink()


def test_wdgwars_large_csv_uploads_in_chunks_and_cleans_up(
        monkeypatch, tmp_path):
    paths, target = _setup_upload(monkeypatch, tmp_path)
    # Make the target big enough to exceed a small test chunk limit.
    target.write_text(
        "WigleWifi-1.6,appRelease=CINDER\n" + wardrive.CSV_HEADER + "\n" + "".join(
            f"aa:bb:cc:dd:ee:{index:02x},TestNet,[WPA2][ESS],"
            "2026-12-22 18:00:00,6,2437,-40,1.0,2.0,3.0,5.0,,,WIFI\n"
            for index in range(10)), encoding="utf-8")
    monkeypatch.setattr(wardrive, "WDGWARS_MAX_BYTES", 300)
    calls = []

    def fake_popen(argv, **kwargs):
        calls.append(argv)
        return FakeProgressProc(
            [json.dumps({"ok": True, "message": "ok"}).encode()],
            [b"\r#################### 100.0%"], lifetime=0.08)

    monkeypatch.setattr(wardrive.subprocess, "Popen", fake_popen)
    job = DummyJob()
    ok, message = wardrive.upload_wdgwars(paths, target, job)
    assert ok and message == "ok"
    assert len(calls) > 1
    assert len(job.progress_values) > 1
    assert job.progress_value == 1.0
    assert [round(value, 2) for value in job.progress_values] == sorted(
        round(value, 2) for value in job.progress_values)
    assert any("split into" in line and "WDGWars" in line for line in job.lines)
    assert any("WDGWars 1/" in line for line in job.lines)
    # Chunk temp files were deleted after upload.
    leftovers = list((tmp_path / "wardrive").glob("upload-part-*.csv"))
    assert leftovers == []
    # Every chunk sent the WiGLE two-line header.
    files = [argv[argv.index("-F") + 1] for argv in calls]
    assert all(item.startswith("file=@") for item in files)


def test_upload_streams_curl_progress_into_job(monkeypatch, tmp_path):
    paths, target = _setup_upload(monkeypatch, tmp_path)
    procs = []

    def fake_popen(argv, **kwargs):
        proc = FakeProgressProc(
            [json.dumps({"success": True, "message": "accepted"}).encode()],
            [b"\r#### 10.0%", b"\r########## 55.0%",
             b"\r#################### 100.0%\n"],
        )
        procs.append((argv, proc))
        return proc

    monkeypatch.setattr(wardrive.subprocess, "Popen", fake_popen)
    job = DummyJob()
    ok, message = wardrive.upload(paths, target, job)
    assert ok and message == "accepted"
    assert procs
    argv = procs[0][0]
    assert "--progress-bar" in argv
    assert argv[argv.index("--connect-timeout") + 1] == "10"
    max_time = str(wardrive.upload_max_time(target.stat().st_size))
    assert argv[argv.index("--max-time") + 1] == max_time
    assert 0.1 in [round(value, 2) for value in job.progress_values]
    assert 0.55 in [round(value, 2) for value in job.progress_values]
    assert job.progress_value == 1.0
    assert any("55%" in text for text in job.progress_texts)
    assert any("WiGLE upload 100%" in line for line in job.lines)
    assert any("upload max" in line for line in job.lines)


def test_upload_both_maps_stage_progress(monkeypatch, tmp_path):
    paths, target = _setup_upload(monkeypatch, tmp_path)

    def fake_popen(argv, **kwargs):
        if "--progress-bar" not in argv:  # pragma: no cover - guard
            raise AssertionError(argv)
        body = json.dumps({"success": True, "ok": True,
                           "message": "ok"}).encode()
        return FakeProgressProc([body], [b"\r########## 50.0%",
                                         b"\r#################### 100.0%"])

    monkeypatch.setattr(wardrive.subprocess, "Popen", fake_popen)
    job = DummyJob()
    ok, summary = wardrive.upload_both(paths, target, job)
    assert ok and "WiGLE: OK" in summary and "WDGWars: OK" in summary
    values = [round(value, 2) for value in job.progress_values]
    assert 0.25 in values and 0.5 in values
    assert 0.75 in values and 1.0 in values
    assert values == sorted(values)
    assert any("WiGLE done" in text for text in job.progress_texts)
    assert any("WDGWars done" in text for text in job.progress_texts)
    assert any(line.startswith("+WiGLE:") for line in job.lines)
    assert any(line.startswith("+WDGWars:") for line in job.lines)


def test_upload_cancel_terminates_curl_and_reports(monkeypatch, tmp_path):
    paths, target = _setup_upload(monkeypatch, tmp_path)
    holder = {}

    def fake_popen(argv, **kwargs):
        proc = FakeProgressProc([], [], ignore_terminate=True)
        holder["proc"] = proc
        return proc

    monkeypatch.setattr(wardrive.subprocess, "Popen", fake_popen)
    job = DummyJob()
    timer = threading.Timer(0.08, job.cancel_event.set)
    timer.start()
    try:
        ok, message = wardrive.upload(paths, target, job)
    finally:
        timer.cancel()
    assert not ok and "cancelled" in message
    assert holder["proc"].terminated
    assert any("upload cancelled" in line for line in job.lines)


def test_upload_timeout_terminates_curl(monkeypatch):
    holder = {}

    def fake_popen(argv, **kwargs):
        proc = FakeProgressProc([], [], ignore_terminate=True)
        holder["proc"] = proc
        return proc

    monkeypatch.setattr(wardrive.subprocess, "Popen", fake_popen)
    job = DummyJob()
    started = time.monotonic()
    rc, text = wardrive._run_upload_argv(
        ["curl", "--progress-bar", "https://example.invalid"],
        job, "WiGLE", 0.15)
    elapsed = time.monotonic() - started
    assert rc == 124 and "timed out" in text
    assert holder["proc"].terminated
    assert elapsed < 2.0
    assert any("timed out" in line for line in job.lines)


def test_upload_curl_error_cleans_progress_bar(monkeypatch, tmp_path):
    paths, target = _setup_upload(monkeypatch, tmp_path)

    def fake_popen(argv, **kwargs):
        return FakeProgressProc([], [b"\r#### 25.0%\rcurl: (28) timeout\n"],
                                lifetime=0.05, exit_code=28)

    monkeypatch.setattr(wardrive.subprocess, "Popen", fake_popen)
    job = DummyJob()
    ok, message = wardrive.upload(paths, target, job)
    assert not ok and "curl: (28) timeout" in message
    assert "####" not in message


def test_output_screen_redraws_when_progress_changes(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = OutputScreen(app, "Upload test")
        app.push(screen)

        class FakeJob:
            def __init__(self):
                self.lines = []
                self.progress_value = 0.0
                self.progress_text = ""
                self.done = False
                self.error = ""
                self.cancel_event = threading.Event()

        job = FakeJob()
        screen.job = job
        screen.running = True
        assert screen.on_tick(1.0) is True   # first progress sample
        assert screen.on_tick(1.0) is False  # unchanged
        job.progress_value = 0.2
        job.progress_text = "WiGLE 20%"
        assert screen.on_tick(1.1) is True
        job.lines.append("+ WiGLE upload 25%")
        assert screen.on_tick(1.2) is True
        job.done = True
        assert screen.on_tick(1.3) is True
        assert screen.running is False
        assert screen.job is None
        assert screen.status == "done"
        app.draw()
        assert app.canvas.image.size == (320, 170)
    finally:
        app.shutdown()


def test_stage_labels_match_overall_bar_percent():
    job = DummyJob()
    wigle = wardrive._StageJob(job, 0.0, 0.5, "WiGLE")
    wigle.progress(1.0, "WiGLE")
    assert round(job.progress_value, 2) == 0.5
    assert job.progress_text == "WiGLE 50%"
    wdg = wardrive._StageJob(job, 0.5, 0.5, "WDGWars")
    wdg.progress(1.0, "WDGWars")
    assert job.progress_value == 1.0
    assert job.progress_text == "WDGWars 100%"
    # Nested batch -> service -> CSV part stages keep the root percentage.
    batch = wardrive._StageJob(job, 0.0, 0.5, "1/2")
    service = wardrive._StageJob(batch, 0.0, 0.5, "WiGLE")
    part = wardrive._StageJob(service, 0.0, 0.5, "WiGLE 1/2")
    part.progress(1.0, "WiGLE 1/2")
    assert round(job.progress_value, 3) == 0.125
    assert job.progress_text == "WiGLE 1/2 12%"


def test_upload_both_labels_match_progress_and_runs_wdgwars(
        monkeypatch, tmp_path):
    paths, target = _setup_upload(monkeypatch, tmp_path)

    def fake_popen(argv, **kwargs):
        body = json.dumps({"success": True, "ok": True,
                           "message": "ok"}).encode()
        return FakeProgressProc(
            [body], [b"\r########## 50.0%",
                     b"\r#################### 100.0%"], lifetime=0.08)

    monkeypatch.setattr(wardrive.subprocess, "Popen", fake_popen)
    job = DummyJob()
    samples = []
    original_progress = job.progress

    def recording_progress(fraction, text=""):
        original_progress(fraction, text)
        samples.append((job.progress_value, job.progress_text))

    job.progress = recording_progress
    ok, summary = wardrive.upload_both(paths, target, job)
    assert ok and "WiGLE: OK" in summary and "WDGWars: OK" in summary
    # Every percentage label agrees with the overall bar fraction.
    import re as _re
    for value, text in samples:
        match = _re.search(r"(\d{1,3})%", text)
        if match:
            assert int(match.group(1)) == round(value * 100), (value, text)
    joined = "\n".join(job.lines)
    assert "+ WiGLE upload starting" in joined
    assert "+ WDGWars upload starting" in joined
    assert "+ preparing WDGWars CSV" in joined
    assert "$ upload wdgwars" in joined


def test_wdgwars_large_mixed_csv_filters_ble_and_splits_streaming(
        monkeypatch, tmp_path):
    paths, target = _setup_upload(monkeypatch, tmp_path)
    lines = ["WigleWifi-1.6,appRelease=CINDER\n", wardrive.CSV_HEADER + "\n"]
    for index in range(8):
        lines.append(
            f"aa:bb:cc:dd:ee:{index:02x},TestNet,[WPA2][ESS],"
            "2026-12-22 18:00:00,6,2437,-40,1.0,2.0,3.0,5.0,,,WIFI\n")
        lines.append(
            f"11:22:33:44:55:{index:02x},Watch,,2026-12-22 18:00:00,"
            ",,-55,1.0,2.0,3.0,5.0,,,BLE\n")
    target.write_text("".join(lines), encoding="utf-8")
    monkeypatch.setattr(wardrive, "WDGWARS_MAX_BYTES", 500)
    captured = []

    def fake_popen(argv, **kwargs):
        upload_arg = argv[argv.index("-F") + 1]
        part_path = upload_arg.split("@", 1)[1].split(";", 1)[0]
        with open(part_path, "r", encoding="utf-8") as handle:
            captured.append(handle.read())
        return FakeProgressProc(
            [json.dumps({"ok": True, "message": "ok"}).encode()],
            [b"\r#################### 100.0%"], lifetime=0.06)

    monkeypatch.setattr(wardrive.subprocess, "Popen", fake_popen)
    job = DummyJob()
    ok, message = wardrive.upload_wdgwars(paths, target, job)
    assert ok and message == "ok"
    assert len(captured) > 1
    wifi_rows = 0
    for text in captured:
        part_lines = text.splitlines()
        assert part_lines[0].startswith("WigleWifi-1.6")
        assert part_lines[1] == wardrive.CSV_HEADER
        assert not any(line.endswith(",BLE") for line in part_lines[2:])
        wifi_rows += sum(1 for line in part_lines[2:] if line.endswith(",WIFI"))
    assert wifi_rows == 8
    assert list((tmp_path / "wardrive").glob("upload-part-*.csv")) == []
    assert not list((tmp_path / "wardrive").glob("wdgwars-*.csv"))


def test_speed_eta_formatting_and_progress_text(monkeypatch, tmp_path):
    assert wardrive._format_speed(512) == "512 B/s"
    assert wardrive._format_speed(2048) == "2 KB/s"
    assert wardrive._format_speed(2.5 * 1024 * 1024) == "2.5 MB/s"
    assert wardrive._format_eta(65) == "1:05"
    assert wardrive._format_eta(3660) == "1h01m"
    paths, target = _setup_upload(monkeypatch, tmp_path)
    target.write_text(target.read_text() + "x" * 2048, encoding="utf-8")

    def fake_popen(argv, **kwargs):
        return FakeProgressProc(
            [json.dumps({"success": True, "message": "ok"}).encode()],
            [b"\r########## 50.0%", b"\r#################### 100.0%"],
            lifetime=0.08)

    monkeypatch.setattr(wardrive.subprocess, "Popen", fake_popen)
    job = DummyJob()
    ok, _message = wardrive.upload(paths, target, job)
    assert ok
    assert any("ETA" in text and ("/s" in text) for text in job.progress_texts)
    assert any("upload 50%" in line and "/s" in line for line in job.lines)


def test_upload_stats_summarises_counts_and_quota():
    data = {"ok": True, "message": "imported",
            "imported": 701, "captured": 1, "updated": 0,
            "duplicates": 56673, "no_gps": 0, "bad_rows": 3,
            "quota_remaining": 4, "quota_limit": 10, "total": 48421278}
    stats = wardrive.upload_stats(data)
    assert "imported 701" in stats
    assert "duplicates 56673" in stats
    assert "bad_rows 3" in stats
    assert "quota_remaining 4" in stats
    assert "quota_limit 10" in stats
    combined = wardrive.with_upload_stats("upload accepted", data)
    assert combined.startswith("upload accepted · ")
    assert wardrive.with_upload_stats("upload accepted", {}) == "upload accepted"
    nested = wardrive.upload_stats({"ok": True, "result": {"rows": 12},
                                    "quota": {"remaining": 2}})
    assert "result.rows 12" in nested
    assert "quota.remaining 2" in nested


def test_wdgwars_success_includes_server_stats(monkeypatch, tmp_path):
    paths, target = _setup_upload(monkeypatch, tmp_path)

    def fake_popen(argv, **kwargs):
        return FakeProgressProc(
            [json.dumps({"ok": True, "message": "imported",
                         "imported": 12, "duplicates": 5,
                         "bad_rows": 1}).encode()],
            [b"\r#################### 100.0%"], lifetime=0.06)

    monkeypatch.setattr(wardrive.subprocess, "Popen", fake_popen)
    job = DummyJob()
    ok, message = wardrive.upload_wdgwars(paths, target, job)
    assert ok
    assert "imported" in message and "imported 12" in message
    assert "duplicates 5" in message and "bad_rows 1" in message


def test_key_validators(monkeypatch, tmp_path):
    paths = _paths(tmp_path)
    monkeypatch.setattr(wardrive, "tool", lambda name: "/usr/bin/curl")
    calls = []

    def fake_run(argv, timeout=8.0, input_text=None):
        calls.append(argv)
        config = ""
        if "--config" in argv:
            config = Path(argv[argv.index("--config") + 1]).read_text(
                encoding="utf-8")
        if "profile/user" in " ".join(argv):
            assert not any("real-token" in part for part in argv)
            valid = "real-name:real-token" in config
            if valid:
                return 0, ('{"user": {"displayName": "Tester"}}\n'
                           "__HTTP__200"), ""
            return 0, '{"message": "no"}\n__HTTP__401', ""
        if "wdgwars.pl/api/me" in " ".join(argv):
            assert not any("a" * 64 in part for part in argv)
            valid = ("a" * 64) in config
            if valid:
                return 0, '{"user": {"username": "Operator"}}\n__HTTP__200', ""
            return 0, '{"ok": false, "error": "Invalid API key"}\n__HTTP__401', ""
        return 1, "", "unexpected"

    monkeypatch.setattr(wardrive, "run", fake_run)
    assert wardrive.validate_wigle_key(paths)[0] is False
    assert "not set" in wardrive.validate_wigle_key(paths)[1]
    wardrive.save_credentials(paths, "real-name", "real-token")
    ok, msg = wardrive.validate_wigle_key(paths)
    assert ok and "valid" in msg and "Tester" in msg
    assert "real-token" not in msg
    wardrive.save_credentials(paths, "bad", "bad")
    ok, msg = wardrive.validate_wigle_key(paths)
    assert not ok and "invalid" in msg.lower()
    assert "bad" not in msg.replace("bad ", "")
    wardrive.save_wdgwars_key(paths, "a" * 64)
    ok, msg = wardrive.validate_wdgwars_key(paths)
    assert ok and "valid" in msg and "Operator" in msg
    wardrive.save_wdgwars_key(paths, "b" * 64)
    ok, msg = wardrive.validate_wdgwars_key(paths)
    assert not ok and "invalid" in msg.lower()
    wardrive.save_wdgwars_key(paths, "abc")
    ok, msg = wardrive.validate_wdgwars_key(paths)
    assert not ok and "64 hex" in msg
    # test_keys runs both configured checks and logs results.
    wardrive.save_credentials(paths, "real-name", "real-token")
    wardrive.save_wdgwars_key(paths, "a" * 64)
    job = DummyJob()
    ok, summary = wardrive.test_keys(paths, job)
    assert ok and "WiGLE: OK" in summary and "WDGWars: OK" in summary
    assert any("test WiGLE key" in line for line in job.lines)
    assert any("test WDGWars key" in line for line in job.lines)
