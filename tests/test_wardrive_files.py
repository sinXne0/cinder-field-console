"""Wardrive files manager: upload ledger, selection, upload and delete."""

from __future__ import annotations

import stat
import threading
import time
from types import SimpleNamespace

from cinder.app import App
from cinder.hardware import upload_queue, wardrive
from cinder.input.keys import KeyEvent
from cinder.screens.base import TextScreen
from cinder.screens.dialogs import DialogScreen, OutputScreen
from cinder.screens.home import HomeScreen
from cinder.screens.nightrider import NightriderFilesScreen
from cinder.screens.wardrive import WardriveScreen
from cinder.screens.wardrive_files import WardriveFileDetailScreen, WardriveFilesScreen


def _paths(tmp_path):
    return SimpleNamespace(data=tmp_path)


def _csv(tmp_path, stamp="20261222-180112", rows=1, name=None):
    root = tmp_path / "wardrive"
    root.mkdir(parents=True, exist_ok=True)
    path = root / (name or f"wardrive-{stamp}.csv")
    body = "".join(
        f"aa:bb:cc:dd:ee:{index % 256:02x},TestNet,[WPA2][ESS],"
        "2026-12-22 18:00:00,6,2437,-40,1.0,2.0,3.0,5.0,,,WIFI\n"
        for index in range(rows))
    path.write_text(
        "WigleWifi-1.6,appRelease=CINDER\n" + wardrive.CSV_HEADER + "\n" + body,
        encoding="utf-8")
    return path


class FakeJob:
    def __init__(self):
        self.lines = []
        self.progress_value = 0.0
        self.progress_text = ""
        self.cancel_event = threading.Event()

    def log(self, line):
        self.lines.append(str(line))

    def progress(self, fraction, text=""):
        self.progress_value = float(fraction)
        self.progress_text = str(text)


def test_upload_ledger_round_trip_and_states(tmp_path):
    paths = _paths(tmp_path)
    target = "wardrive-20261222-180112.csv"
    assert wardrive.load_upload_ledger(paths) == {}
    wardrive.record_upload_result(paths, target, "WiGLE", True, "accepted")
    path = wardrive.upload_ledger_path(paths)
    assert path.exists()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    ledger = wardrive.load_upload_ledger(paths)
    row = ledger[target]
    assert row["wigle_ok"] is True and row["wigle_attempted"] is True
    assert row["wigle_msg"] == "accepted" and row["attempts"] == 1
    state = wardrive.upload_state(paths, target)
    assert state["wigle_ok"] and not state["wdg_ok"]
    assert state["partial"] and not state["complete"] and not state["queued"]
    # A missing-key outcome is not recorded as a failed upload attempt.
    wardrive.record_upload_result(
        paths, target, "WDGWars", False, "WDGWars API key not set",
        attempted=False)
    assert not wardrive.load_upload_ledger(paths)[target].get("wdg_attempted")
    # A real WDGWars failure is recorded and visible.
    wardrive.record_upload_result(
        paths, target, "WDGWars", False, "rejected", attempted=True)
    state = wardrive.upload_state(paths, target)
    assert state["wdg_attempted"] and not state["wdg_ok"]
    assert "rejected" in state["wdg_msg"]
    wardrive.record_upload_result(
        paths, target, "WDGWars", True, "accepted", attempted=True)
    state = wardrive.upload_state(paths, target)
    assert state["complete"] and not state["partial"]
    assert state["wigle_at"] > 0 and state["wdg_at"] > 0
    # Queue merge shows partial progress for a queued retry.
    other = "wardrive-20261223-000000.csv"
    state = wardrive.upload_state(
        paths, other,
        queue_row={"file": other, "wigle_ok": True, "wdg_ok": False,
                   "wigle_msg": "ok", "wdg_msg": "offline"})
    assert state["queued"] and state["wigle_ok"] and not state["wdg_ok"]
    wardrive.clear_upload_record(paths, target)
    assert target not in wardrive.load_upload_ledger(paths)


def test_upload_ledger_ignores_bad_files_and_paths(tmp_path):
    paths = _paths(tmp_path)
    path = wardrive.upload_ledger_path(paths)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{bad", encoding="utf-8")
    assert wardrive.load_upload_ledger(paths) == {}
    path.write_text('{"files": {"../evil.csv": {"wigle_ok": true}, '
                    '"wardrive-20260101-000000.csv": {"wigle_ok": true}}}',
                    encoding="utf-8")
    ledger = wardrive.load_upload_ledger(paths)
    assert list(ledger) == ["wardrive-20260101-000000.csv"]
    assert ledger["wardrive-20260101-000000.csv"]["wigle_ok"] is True


def test_upload_both_records_service_outcomes(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    target = _csv(tmp_path)
    wardrive.save_credentials(paths, "api", "token")
    wardrive.save_wdgwars_key(paths, "a" * 64)
    monkeypatch.setattr(wardrive, "upload",
                        lambda p, c, j=None: (True, "wigle ok"))
    monkeypatch.setattr(wardrive, "upload_wdgwars",
                        lambda p, c, j=None: (False, "wdgwars rejected"))
    ok, summary = wardrive.upload_both(paths, target)
    assert ok and "WiGLE: OK" in summary and "WDGWars: FAIL" in summary
    ledger = wardrive.load_upload_ledger(paths)
    row = ledger[target.name]
    assert row["wigle_ok"] is True and row["wigle_msg"] == "wigle ok"
    assert row["wdg_ok"] is False and row["wdg_msg"] == "wdgwars rejected"
    assert row["wdg_attempted"] is True

    # With no keys, missing-key failures are not recorded as real attempts.
    other = _paths(tmp_path / "other")
    target2 = _csv(tmp_path / "other")
    monkeypatch.setattr(wardrive, "upload",
                        lambda p, c, j=None: (False, "WiGLE key not set"))
    monkeypatch.setattr(wardrive, "upload_wdgwars",
                        lambda p, c, j=None: (False, "WDGWars key not set"))
    wardrive.upload_both(other, target2)
    assert target2.name not in wardrive.load_upload_ledger(other)


def test_upload_queue_retry_records_ledger(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    target = _csv(tmp_path)
    wardrive.save_credentials(paths, "api", "token")
    wardrive.save_wdgwars_key(paths, "a" * 64)
    upload_queue.enqueue(paths, target.name)
    item = upload_queue.load(paths)[0]
    monkeypatch.setattr(wardrive, "upload",
                        lambda p, c, j=None: (True, "wigle ok"))
    monkeypatch.setattr(wardrive, "upload_wdgwars",
                        lambda p, c, j=None: (False, "offline"))
    state, ok, _message = upload_queue.process_item(paths, item)
    assert state == "pending" and not ok
    row = wardrive.load_upload_ledger(paths)[target.name]
    assert row["wigle_ok"] is True and row["wdg_ok"] is False
    assert row["wigle_msg"] == "wigle ok" and row["wdg_msg"] == "offline"


def test_delete_file_removes_csv_ledger_and_queue(tmp_path):
    paths = _paths(tmp_path)
    target = _csv(tmp_path)
    wardrive.record_upload_result(paths, target, "WiGLE", True, "ok")
    upload_queue.enqueue(paths, target.name)
    ok, message = wardrive.delete_file(paths, target.name)
    assert ok and "deleted" in message
    assert not target.exists()
    assert target.name not in wardrive.load_upload_ledger(paths)
    assert upload_queue.load(paths) == []
    assert wardrive.delete_file(paths, "../wigle.json")[0] is False
    assert wardrive.delete_file(paths, target.name)[0] is False


def test_wardrive_files_screen_statuses_and_selection(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        root = wardrive.wardrive_dir(app.paths)
        root.mkdir(parents=True, exist_ok=True)
        uploaded = _csv(tmp_path / "data", "20261222-180112", rows=20)
        partial = _csv(tmp_path / "data", "20261219-004817", rows=10)
        fresh = _csv(tmp_path / "data", "20261218-185436")
        active = _csv(tmp_path / "data", "20261217-000000")
        wardrive.record_upload_result(app.paths, uploaded, "WiGLE", True, "ok")
        wardrive.record_upload_result(app.paths, uploaded, "WDGWars", True, "ok")
        wardrive.record_upload_result(app.paths, partial, "WiGLE", True, "ok")
        wardrive.record_upload_result(app.paths, partial, "WDGWars", False,
                                      "offline")
        upload_queue.enqueue(app.paths, partial.name)
        app.nightrider_session = SimpleNamespace(
            running=True, status=lambda: {"file": active.name})
        app.replace_root(HomeScreen(app))
        screen = WardriveFilesScreen(app)
        app.push(screen)
        assert screen.title == "Wardrive files"
        assert len(screen.menu.items) == 4
        assert "1 uploaded" in screen.subtitle
        assert "1 partial" in screen.subtitle
        assert "1 queued" in screen.subtitle
        assert "recording" in screen.subtitle
        by_name = {item.data.name: item for item in screen.menu.items}
        assert by_name[uploaded.name].meta["state"]["complete"]
        assert by_name[partial.name].meta["state"]["partial"]
        assert by_name[partial.name].meta["state"]["queued"]
        assert by_name[fresh.name].meta["state"]["uploaded"] is False
        assert by_name[active.name].meta["recording"] is True
        app.draw()
        assert app.canvas.image.size == (320, 170)

        # Space toggles the highlighted file.
        def select(name):
            for index, item in enumerate(screen.menu.items):
                if item.data.name == name:
                    screen.menu.index = index
                    break

        select(fresh.name)
        assert screen.on_key(KeyEvent("space")) is True
        assert fresh.name in screen.selected
        assert screen.menu.items[screen.menu.index].meta["selected"]
        assert [path.name for path in screen._target_paths()] == [fresh.name]
        # Select-all excludes the active recording and toggles off again.
        assert screen.on_key(KeyEvent("a")) is True
        assert screen.selected == {uploaded.name, partial.name, fresh.name}
        assert screen.on_key(KeyEvent("a")) is True
        assert screen.selected == set()
        assert screen.on_key(KeyEvent("?")) is True
        assert isinstance(app.screen, TextScreen)
        app.pop()
        app.draw()

        # Active recording file is rejected for upload and delete.
        screen._request_upload([active])
        assert "stop first" in app.toast_text.lower()
        screen._request_delete([active])
        assert "stop first" in app.toast_text.lower()
    finally:
        app.shutdown()


def test_wardrive_files_multi_upload_flow(tmp_path, monkeypatch):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        first = _csv(tmp_path / "data", "20261222-180112")
        second = _csv(tmp_path / "data", "20261219-004817")
        monkeypatch.setattr(
            wardrive, "upload_key_status",
            lambda paths: {"wigle": True, "wdgwars": True,
                           "wdgwars_valid": True})
        uploaded_names = []

        def fake_upload_both(paths, target, job=None):
            uploaded_names.append(target.name)
            if job is not None:
                job.log(f"fake upload {target.name}")
                job.progress(0.5, "half")
            return True, "WiGLE: OK — accepted\nWDGWars: OK — accepted"

        monkeypatch.setattr(wardrive, "upload_both", fake_upload_both)
        app.replace_root(HomeScreen(app))
        screen = WardriveFilesScreen(app)
        app.push(screen)
        screen.selected = {first.name, second.name}
        screen._do_upload_many([first, second])
        out = app.screen
        assert isinstance(out, OutputScreen)
        assert out.title == "Upload 2 wardrive files"
        deadline = time.monotonic() + 4
        while out.job is not None and not out.job.done \
                and time.monotonic() < deadline:
            time.sleep(0.01)
        assert out.job is not None and out.job.done
        out.on_tick(time.monotonic())
        assert any("fake upload" in line for line in out.lines)
        assert any("[1/2]" in line for line in out.lines)
        assert any("[2/2]" in line for line in out.lines)
        assert uploaded_names == [first.name, second.name]
        assert "uploaded 2/2" in app.toast_text
        app.pop()
        screen.refresh()
        assert screen.selected == set()
    finally:
        app.shutdown()


def test_wardrive_files_delete_confirm_and_active_skip(tmp_path, monkeypatch):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        keep = _csv(tmp_path / "data", "20261222-180112")
        drop = _csv(tmp_path / "data", "20261219-004817")
        active = _csv(tmp_path / "data", "20261218-185436")
        wardrive.record_upload_result(app.paths, drop, "WiGLE", True, "ok")
        upload_queue.enqueue(app.paths, drop.name)
        app.nightrider_session = SimpleNamespace(
            running=True, status=lambda: {"file": active.name})
        app.replace_root(HomeScreen(app))
        screen = WardriveFilesScreen(app)
        app.push(screen)
        screen._do_delete(drop)
        assert not drop.exists()
        assert drop.name not in wardrive.load_upload_ledger(app.paths)
        assert upload_queue.load(app.paths) == []
        assert keep.exists() and active.exists()

        # Confirmed delete through the dialog removes the file and refreshes.
        screen.refresh()
        screen._request_delete([keep])
        assert isinstance(app.screen, DialogScreen)
        dialog = app.screen
        assert keep.name in dialog.body
        assert dialog.on_key(KeyEvent("right"))
        assert dialog.on_key(KeyEvent("enter"))
        assert not keep.exists()
        assert app.screen is screen
        assert [item.data.name for item in screen.menu.items] == [active.name]
        # Direct batch delete skips the active recording file.
        deleted, errors = screen._delete_paths([active])
        assert deleted == 0 and errors and "recording" in errors[0]
        assert active.exists()
    finally:
        app.shutdown()


def test_wardrive_file_detail_screen_actions(tmp_path, monkeypatch):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        target = _csv(tmp_path / "data", "20261222-180112")
        wardrive.record_upload_result(app.paths, target, "WiGLE", True, "ok")
        wardrive.record_upload_result(app.paths, target, "WDGWars", False,
                                      "timeout", attempted=True)
        app.replace_root(HomeScreen(app))
        parent = WardriveFilesScreen(app)
        app.push(parent)
        item = parent.menu.items[0]
        parent.on_activate(item)
        detail = app.screen
        assert isinstance(detail, WardriveFileDetailScreen)
        labels = [row.label for row in detail.all_items]
        assert "Upload this file" in labels
        assert "Delete file" in labels
        assert "Upload details" in labels
        assert "timeout" not in " ".join(labels)
        app.draw()
        details_item = next(row for row in detail.all_items
                            if row.label == "Upload details")
        detail.on_activate(details_item)
        assert isinstance(app.screen, TextScreen)
        text = "\n".join(app.screen.lines)
        assert "timeout" in text and "WiGLE" in text and "WDGWars" in text
        app.pop()
        select_item = next(row for row in detail.all_items
                           if row.label == "Select file")
        detail.on_activate(select_item)
        assert target.name in parent.selected
        detail.refresh()
        assert any(row.label == "Remove selection"
                   for row in detail.all_items)
        # Upload this file hands off to the parent confirmation flow.
        upload_item = next(row for row in detail.all_items
                           if row.label == "Upload this file")
        monkeypatch.setattr(
            wardrive, "upload_key_status",
            lambda paths: {"wigle": True, "wdgwars": True,
                           "wdgwars_valid": True})
        detail.on_activate(upload_item)
        assert isinstance(app.screen, DialogScreen)
        assert target.name in app.screen.body
        app.screen.on_key(KeyEvent("esc"))
        assert app.screen is parent
    finally:
        app.shutdown()


def test_wardrive_and_nightrider_open_file_manager(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        _csv(tmp_path / "data", "20261222-180112")
        app.replace_root(HomeScreen(app))
        wardrive_screen = WardriveScreen(app)
        app.push(wardrive_screen)
        action = next(item for item in wardrive_screen.all_items
                      if item.label == "Wardrive files")
        wardrive_screen.on_activate(action)
        assert isinstance(app.screen, WardriveFilesScreen)
        assert app.screen.breadcrumb == "Recon / Wardrive / Files"
        app.pop()
        nightrider_files = NightriderFilesScreen(app)
        app.push(nightrider_files)
        assert isinstance(nightrider_files, WardriveFilesScreen)
        assert nightrider_files.breadcrumb == "Field / Nightrider / Files"
        assert len(nightrider_files.menu.items) == 1
        app.draw()
        assert app.canvas.image.size == (320, 170)
    finally:
        app.shutdown()


def test_webui_nightrider_status_and_delete_use_ledger(tmp_path):
    from cinder.webui import VirtualWebUI

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        target = _csv(tmp_path / "data", "20261222-180112")
        wardrive.record_upload_result(app.paths, target, "WiGLE", True, "ok")
        wardrive.record_upload_result(app.paths, target, "WDGWars", True, "ok")
        upload_queue.enqueue(app.paths, target.name)
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        rows = ui.nightrider_status()["files"]
        row = next(row for row in rows if row["name"] == target.name)
        assert row["upload"]["complete"] is True
        assert row["upload"]["queued"] is True
        ok, message = ui.delete_nightrider_file(target.name)
        assert ok and "deleted" in message
        assert not target.exists()
        assert target.name not in wardrive.load_upload_ledger(app.paths)
        assert upload_queue.load(app.paths) == []
    finally:
        app.shutdown()


def test_record_upload_partial_preserves_successful_service(
        tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    target = _csv(tmp_path)
    queued = upload_queue.record_upload(
        paths, target, True,
        "WiGLE: OK — accepted\nWDGWars: FAIL — offline")
    assert queued is True
    item = upload_queue.load(paths)[0]
    assert item["wigle_ok"] is True and item["wdg_ok"] is False
    assert item["wigle_msg"] == "accepted"
    assert item["wdg_msg"] == "offline"
    # A retry only needs the failed service.
    calls = []
    monkeypatch.setattr(wardrive, "upload",
                        lambda p, c, j=None: calls.append("wigle") or (True, "ok"))
    monkeypatch.setattr(wardrive, "upload_wdgwars",
                        lambda p, c, j=None: calls.append("wdgwars") or (True, "ok"))
    state, ok, _message = upload_queue.process_item(paths, item)
    assert state == "done" and ok is True
    assert calls == ["wdgwars"]
