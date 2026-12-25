"""Cinder 0.75 tests: upload stats/keys, auto-retention, CSV tools, web batch,
diagnostics bundle."""

from __future__ import annotations

import json
import os
import stat
import time
import zipfile
from types import SimpleNamespace

from cinder.app import App
from cinder.config import Settings, load_settings, save_settings
from cinder.hardware import diagnostics, upload_queue, wardrive, wardrive_tools
from cinder.input.keys import KeyEvent
from cinder.screens.dialogs import OutputScreen
from cinder.screens.home import HomeScreen
from cinder.screens.system_screen import SystemScreen
from cinder.screens.wardrive_files import WardriveFilesScreen
from cinder.screens.wardrive_tools import WardriveToolsScreen
from cinder.version import __version__
from cinder.webui import VirtualWebUI, _dashboard_html


def _paths(tmp_path):
    root = tmp_path / "data"
    root.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(data=root, cache=root / "cache",
                           logs=root / "logs", settings=root / "settings.json")


def _row(mac="aa:bb:cc:dd:ee:01", ssid="TestNet", kind="WIFI",
         seen="2026-12-22 18:00:00"):
    return (f"{mac},{ssid},[WPA2][ESS],{seen},6,2437,-40,"
            "1.0,2.0,3.0,5.0,,,{kind}\n").format(kind=kind)


def _csv(paths, stamp="20261222-180112", rows=2, name=None, ble=0,
         duplicate=False):
    root = paths.data / "wardrive"
    root.mkdir(parents=True, exist_ok=True)
    path = root / (name or f"wardrive-{stamp}.csv")
    lines = ["WigleWifi-1.6,appRelease=CINDER\n", wardrive.CSV_HEADER + "\n"]
    for index in range(rows):
        line = _row(mac=f"aa:bb:cc:dd:ee:{index % 256:02x}")
        lines.append(line)
        if duplicate and index == 0:
            lines.append(line)
    for index in range(ble):
        lines.append(_row(mac=f"11:22:33:44:55:{index % 256:02x}", ssid="Watch",
                          kind="BLE"))
    path.write_text("".join(lines), encoding="utf-8")
    return path


class FakeLog:
    def __init__(self):
        self.events = []

    def event(self, kind, message, **fields):
        self.events.append((kind, message, fields))


def _save_keys(paths):
    wardrive.save_credentials(paths, "api-name", "api-token-secret")
    wardrive.save_wdgwars_key(paths, "a" * 64)


# -- settings / auto upload / retention -------------------------------------

def test_settings_include_upload_retention_controls(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        settings = app.settings
        assert settings.wardrive_auto_upload is False
        assert settings.wardrive_retention_days == 0
        assert settings.wardrive_storage_cap_mb == 0
        settings.wardrive_auto_upload = True
        settings.wardrive_retention_days = 30
        settings.wardrive_storage_cap_mb = 512
        save_settings(app.paths, settings)
        loaded = load_settings(app.paths)
        assert loaded.wardrive_auto_upload is True
        assert loaded.wardrive_retention_days == 30
        assert loaded.wardrive_storage_cap_mb == 512
        raw = json.loads(app.paths.settings.read_text(encoding="utf-8"))
        raw["wardrive_retention_days"] = 99999
        raw["wardrive_storage_cap_mb"] = -10
        app.paths.settings.write_text(json.dumps(raw), encoding="utf-8")
        loaded = load_settings(app.paths)
        assert loaded.wardrive_retention_days == 3650
        assert loaded.wardrive_storage_cap_mb == 0
    finally:
        app.shutdown()


def test_settings_screen_has_wardrive_automation_items(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        from cinder.screens.settings import SettingsScreen
        screen = SettingsScreen(app)
        app.push(screen)
        labels = [row.label for row in screen.all_items]
        assert "Auto-upload wardrives" in labels
        assert "Wardrive retention" in labels
        assert "Wardrive storage cap" in labels
        auto = next(row for row in screen.all_items
                    if row.label == "Auto-upload wardrives")
        assert "off" in auto.detail
        screen.on_activate(auto)
        assert app.settings.wardrive_auto_upload is True
        assert "on" in next(row for row in screen.all_items
                            if row.label == "Auto-upload wardrives").detail
        screen._set_int("14", 0, 3650, "wardrive_retention_days")
        screen._set_int("256", 0, 1048576, "wardrive_storage_cap_mb")
        assert app.settings.wardrive_retention_days == 14
        assert app.settings.wardrive_storage_cap_mb == 256
    finally:
        app.shutdown()


def test_apply_retention_days_and_storage_cap(tmp_path):
    paths = _paths(tmp_path)
    _save_keys(paths)
    old = _csv(paths, "20261201-000000", rows=2)
    recent = _csv(paths, "20261222-180112", rows=2)
    unuploaded = _csv(paths, "20261101-000000", rows=2)
    active = _csv(paths, "20261001-000000", rows=2)
    for path in (old, recent, active):
        wardrive.record_upload_result(paths, path, "WiGLE", True, "ok")
        wardrive.record_upload_result(paths, path, "WDGWars", True, "ok")
    now = time.time()
    old_time = now - 10 * 86400
    for path in (old, unuploaded, active):
        os.utime(path, (old_time, old_time))
    old_size = old.stat().st_size
    settings = Settings(wardrive_retention_days=7,
                        wardrive_storage_cap_mb=0)
    log = FakeLog()
    result = wardrive.apply_retention(paths, settings, log=log,
                                      active_name=active.name)
    assert result["deleted"] == [old.name]
    assert result["freed"] == old_size
    assert result["skipped"] >= 1
    assert not old.exists()
    assert recent.exists() and unuploaded.exists() and active.exists()
    assert old.name not in wardrive.load_upload_ledger(paths)
    assert any(kind == "wardrive" and msg == "clean"
               for kind, msg, _fields in log.events)

    # Storage cap deletes the oldest uploaded file until under the cap.
    cap_paths = _paths(tmp_path / "cap")
    _save_keys(cap_paths)
    root = wardrive.wardrive_dir(cap_paths)
    root.mkdir(parents=True, exist_ok=True)
    first = root / "wardrive-20261201-000000.csv"
    second = root / "wardrive-20261202-000000.csv"
    for path in (first, second):
        path.write_bytes(b"WigleWifi-1.6\n" + wardrive.CSV_HEADER.encode()
                         + b"\n" + b"x" * (800 * 1024))
        wardrive.record_upload_result(cap_paths, path, "WiGLE", True, "ok")
        wardrive.record_upload_result(cap_paths, path, "WDGWars", True, "ok")
    os.utime(first, (now - 1000, now - 1000))
    result = wardrive.apply_retention(
        cap_paths, Settings(wardrive_storage_cap_mb=1))
    assert result["deleted"] == [first.name]
    assert not first.exists() and second.exists()
    assert result["remaining"] <= 1024 * 1024
    # Off means nothing changes.
    assert wardrive.apply_retention(paths, Settings())["reason"] == "off"


def test_auto_queue_on_stop_conditions_and_worker(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    target = _csv(paths)
    settings = Settings(wardrive_auto_upload=False)
    assert upload_queue.auto_queue_on_stop(paths, target.name, settings) == \
        "disabled"
    auto = Settings(wardrive_auto_upload=True)
    assert upload_queue.auto_queue_on_stop(paths, target.name, auto) == \
        "no keys"
    _save_keys(paths)
    log = FakeLog()
    monkeypatch.setattr(wardrive, "auto_upload_ready",
                        lambda s: (False, "not charging"))
    result = upload_queue.auto_queue_on_stop(paths, target.name, auto, log)
    assert result == "queued (not charging)"
    assert upload_queue.pending_count(paths) == 1
    assert any(msg == "queued" for kind, msg, _f in log.events
               if kind == "wardrive")
    # When ready a background worker starts and records the upload result.
    worker_paths = _paths(tmp_path / "worker")
    worker_file = _csv(worker_paths)
    _save_keys(worker_paths)
    upload_queue.enqueue(worker_paths, worker_file.name)
    monkeypatch.setattr(wardrive, "upload",
                        lambda p, c, j=None: (True, "wigle ok"))
    monkeypatch.setattr(wardrive, "upload_wdgwars",
                        lambda p, c, j=None: (True, "wdg ok"))
    monkeypatch.setattr(wardrive, "auto_upload_ready",
                        lambda s: (True, "Wi-Fi + charger"))
    wlog = FakeLog()
    result = upload_queue.auto_queue_on_stop(
        worker_paths, worker_file.name, auto, wlog)
    assert result == "started"
    deadline = time.monotonic() + 2
    while upload_queue.load(worker_paths) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert upload_queue.load(worker_paths) == []
    ledger = wardrive.load_upload_ledger(worker_paths)[worker_file.name]
    assert ledger["wigle_ok"] and ledger["wdg_ok"]
    assert any(kind == "wardrive" and msg == "upload" and fields.get("ok")
               for kind, msg, fields in wlog.events)


# -- CSV tools ---------------------------------------------------------------

def test_csv_summary_and_merge_dedupe(tmp_path):
    paths = _paths(tmp_path)
    one = _csv(paths, "20261222-180112", rows=2, ble=1, duplicate=True)
    two = _csv(paths, "20261223-180112", rows=2)
    info = wardrive_tools.summarize(one)
    assert info["rows"] == 4 and info["wifi"] == 3 and info["ble"] == 1
    assert info["ble_only"] is False
    ble_only = _csv(paths, "20261224-180112", rows=0, ble=2)
    ble_info = wardrive_tools.summarize(ble_only)
    assert ble_info["ble_only"] is True and ble_info["wifi"] == 0

    merged, message = wardrive_tools.merge_files(
        paths, [one.name, two.name], dedupe=True)
    assert merged is not None and "duplicates removed" in message
    assert merged in wardrive.files(paths)
    assert stat.S_IMODE(merged.stat().st_mode) == 0o600
    lines = merged.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("WigleWifi-1.6")
    assert lines[1] == wardrive.CSV_HEADER
    assert len(lines) == 2 + 3  # unique: 2 WiFi + 1 BLE
    assert one.exists() and two.exists()
    merged_all, _ = wardrive_tools.merge_files(
        paths, [one.name, two.name], dedupe=False)
    assert len(merged_all.read_text(encoding="utf-8").splitlines()) == 2 + 6


def test_csv_compact_strip_and_ble_only_delete(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    target = _csv(paths, rows=2, ble=1, duplicate=True)
    # Insert an invalid/blank row between data rows.
    text = target.read_text(encoding="utf-8")
    target.write_text(text + "not,a,valid,row\n\n", encoding="utf-8")
    wardrive.record_upload_result(paths, target, "WiGLE", True, "ok")
    upload_queue.enqueue(paths, target.name)
    ok, message = wardrive_tools.compact_file(paths, target.name, dedupe=True)
    assert ok and "duplicates" in message and "skipped" in message
    compacted = target.read_text(encoding="utf-8").splitlines()
    assert len(compacted) == 2 + 3  # 2 WiFi + 1 BLE, drop dup + invalid
    assert target.name not in wardrive.load_upload_ledger(paths)
    assert upload_queue.load(paths) == []
    # Active recording files are protected.
    ok, message = wardrive_tools.compact_file(
        paths, target.name, active_name=target.name)
    assert not ok and "recording" in message

    mixed = _csv(paths, "20261223-180112", rows=2, ble=2)
    stripped, message = wardrive_tools.strip_ble_file(paths, mixed.name)
    assert stripped is not None and stripped.name.endswith("-wifi.csv")
    assert ",BLE" not in stripped.read_text(encoding="utf-8")
    assert ",BLE" in mixed.read_text(encoding="utf-8")  # original untouched
    ble_only = _csv(paths, "20261224-180112", rows=0, ble=2)
    ok, message = wardrive_tools.compact_file(
        paths, ble_only.name, wifi_only=True)
    assert not ok and "no Wi-Fi rows" in message
    assert ble_only.exists()
    assert wardrive_tools.strip_ble_file(paths, ble_only.name)[0] is None

    kept = _csv(paths, "20261225-180112", rows=1, ble=1)
    deleted, errors = wardrive_tools.delete_ble_only(paths)
    assert deleted == 1 and not errors
    assert not ble_only.exists()
    assert kept.exists() and mixed.exists()

    exported, message = wardrive_tools.export_summary(paths)
    assert exported is not None and exported.exists()
    assert stat.S_IMODE(exported.stat().st_mode) == 0o600
    assert exported.parent.name == "wardrive"
    assert "Wardrive CSV summary" in exported.read_text(encoding="utf-8")


def test_wardrive_tools_screen_and_files_shortcut(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        _csv(app.paths, "20261222-180112", rows=2, ble=1)
        app.replace_root(HomeScreen(app))
        files = WardriveFilesScreen(app)
        app.push(files)
        assert files.on_key(KeyEvent("c")) is True
        tools = app.screen
        assert isinstance(tools, WardriveToolsScreen)
        labels = [row.label for row in tools.all_items]
        assert "Merge" in labels and "Compact / dedupe" in labels
        assert "Export summary" in labels
        assert "Remove BLE-only files" in labels
        assert "Apply retention now" in labels
        app.draw()
        assert app.canvas.image.size == (320, 170)
        app.pop()
        # Device key-test action in sim is skipped cleanly.
        files.on_key(KeyEvent("t"))
        assert "simulator" in app.toast_text.lower()
        assert app.screen is files
    finally:
        app.shutdown()


def test_key_test_action_runs_through_output(tmp_path, monkeypatch):
    app = App(sim=True, host_radio=True, data_dir=tmp_path / "data")
    try:
        _save_keys(app.paths)
        app.replace_root(HomeScreen(app))
        files = WardriveFilesScreen(app)
        app.push(files)
        logs = []

        def fake_test(paths, job=None):
            if job:
                job.log("+ WiGLE key valid")
                job.log("+ WDGWars key valid")
            logs.append("tested")
            return True, "WiGLE: OK — valid\nWDGWars: OK — valid"

        monkeypatch.setattr(wardrive, "test_keys", fake_test)
        files.on_key(KeyEvent("t"))
        out = app.screen
        assert isinstance(out, OutputScreen)
        deadline = time.monotonic() + 3
        while out.job is not None and not out.job.done \
                and time.monotonic() < deadline:
            time.sleep(0.01)
        out.on_tick(time.monotonic())
        assert logs == ["tested"]
        assert any("key valid" in line for line in out.lines)
        assert "valid" in app.toast_text.lower()
    finally:
        app.shutdown()


# -- diagnostics bundle ------------------------------------------------------

def test_diagnostics_bundle_redacts_secrets_and_collects_state(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        _save_keys(app.paths)
        target = _csv(app.paths)
        wardrive.record_upload_result(
            app.paths, target, "WiGLE", False,
            "failed with token=supersecretandmore and " + "b" * 64)
        upload_queue.enqueue(app.paths, target.name)
        app.settings.webui_password_hash = "pbkdf2_sha256$salt$secret-hash"
        app.settings.wardrive_retention_days = 7
        log_dir = app.paths.logs
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "session-test.log").write_text(
            "2026-12-25 startup\npassword=supersecret\n"
            "Authorization: Bearer abc.def.ghi\n"
            "key=" + "c" * 64 + "\n"
            "WiGLE upload started\n", encoding="utf-8")
        bundle = diagnostics.collect(app.paths, app=app, log=app.log)
        assert bundle.exists()
        assert stat.S_IMODE(bundle.stat().st_mode) == 0o600
        with zipfile.ZipFile(bundle) as archive:
            names = set(archive.namelist())
            assert {"manifest.json", "system.json", "tools.json",
                    "capabilities.json", "radios.json", "uploads.json",
                    "settings.json", "logs-manifest.json", "logs.txt",
                    "activity.json", "README.txt"} <= names
            text = "\n".join(
                archive.read(name).decode("utf-8", "replace")
                for name in names)
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["version"] == __version__
            uploads = json.loads(archive.read("uploads.json"))
            assert uploads["keys"]["wigle_set"] is True
            assert uploads["keys"]["wdgwars_set"] is True
            assert uploads["files"][0]["name"] == target.name
            settings = json.loads(archive.read("settings.json"))
            assert settings["wardrive_retention_days"] == 7
            assert settings["webui_password_hash"] == "<redacted>"
        for secret in ("api-token-secret", "a" * 64, "b" * 64, "c" * 64,
                       "supersecret", "secret-hash", "abc.def.ghi"):
            assert secret not in text, secret
        assert "<redacted" in text
        assert "WiGLE upload started" in text
    finally:
        app.shutdown()


def test_system_screen_diagnostics_bundle_action(tmp_path, monkeypatch):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        fake = tmp_path / "cinder-diagnostics-test.zip"
        fake.write_bytes(b"zip")
        calls = []

        def fake_collect(paths, app=None, log=None):
            calls.append((paths, app, log))
            return fake

        monkeypatch.setattr(diagnostics, "collect", fake_collect)
        app.replace_root(HomeScreen(app))
        screen = SystemScreen(app)
        app.push(screen)
        assert any(row.label == "Diagnostics bundle"
                   for row in screen.all_items)
        screen._diagnostics_bundle()
        out = app.screen
        assert isinstance(out, OutputScreen)
        deadline = time.monotonic() + 3
        while out.job is not None and not out.job.done \
                and time.monotonic() < deadline:
            time.sleep(0.01)
        out.on_tick(time.monotonic())
        assert calls and calls[0][1] is app
        assert any("saved" in line for line in out.lines)
        assert "diagnostics" in app.toast_text.lower()
    finally:
        app.shutdown()


# -- web UI multi-select and key tests --------------------------------------

def test_webui_html_has_file_selection_and_key_test_controls(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        html = _dashboard_html(ui)
        for token in ("nrUploadSel", "nrDeleteSel", "nrSelAll",
                      "nrTestWigle", "nrTestWdg", "nrTestResult",
                      "nrUploadSelected", "nrDeleteSelected", "nrTestKey",
                      "filesel"):
            assert token in html, token
        status = ui.nightrider_status()
        assert status["upload"]["total"] == 0
        assert status["upload"]["completed"] == 0
    finally:
        app.shutdown()


def test_webui_batch_upload_delete_and_key_test(tmp_path, monkeypatch):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        first = _csv(app.paths, "20261222-180112")
        second = _csv(app.paths, "20261223-180112")
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        uploaded = []

        def fake_upload(paths, target, job=None):
            uploaded.append(target.name)
            return True, "WiGLE: OK — accepted\nWDGWars: OK — accepted"

        monkeypatch.setattr(wardrive, "upload_both", fake_upload)
        ok, message = ui.start_nightrider_uploads([first.name, second.name])
        assert ok and "2 files" in message
        deadline = time.monotonic() + 3
        while ui._nr_upload.get("running") and time.monotonic() < deadline:
            time.sleep(0.01)
        assert uploaded == [first.name, second.name]
        state = ui.nightrider_status()["upload"]
        assert state["ok"] is True and state["total"] == 2
        assert state["completed"] == 2
        assert first.name in state["message"] and second.name in state["message"]

        # Active recording refuses batch upload/delete.
        app.nightrider_session = SimpleNamespace(
            running=True, status=lambda: {"file": second.name})
        ok, _message = ui.start_nightrider_uploads([first.name, second.name])
        assert ok is False
        ok, _message = ui.delete_nightrider_files([second.name])
        assert ok is False
        app.nightrider_session = None

        wardrive.record_upload_result(app.paths, first, "WiGLE", True, "ok")
        upload_queue.enqueue(app.paths, first.name)
        ok, message = ui.delete_nightrider_files([first.name, second.name])
        assert ok and "deleted 2" in message
        assert not first.exists() and not second.exists()
        assert first.name not in wardrive.load_upload_ledger(app.paths)
        assert upload_queue.load(app.paths) == []

        calls = []
        monkeypatch.setattr(
            wardrive, "validate_wigle_key",
            lambda paths, job=None: calls.append("wigle") or (True, "WiGLE ok"))
        monkeypatch.setattr(
            wardrive, "validate_wdgwars_key",
            lambda paths, job=None: calls.append("wdg") or (False, "bad wdg"))
        monkeypatch.setattr(
            wardrive, "test_keys",
            lambda paths, job=None: calls.append("both") or (False, "summary"))
        assert ui.test_nightrider_keys({"service": "wigle"}) == (True, "WiGLE ok")
        assert ui.test_nightrider_keys({"service": "wdgwars"}) == (False, "bad wdg")
        assert ui.test_nightrider_keys({}) == (False, "summary")
        assert calls == ["wigle", "wdg", "both"]
    finally:
        app.shutdown()
