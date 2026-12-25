"""Regression tests for the 0.81.0 whole-device audit fixes."""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from cinder.app import App
from cinder.config import Settings, load_settings, save_settings
from cinder.hardware import (
    backup,
    loot,
    net,
    onslaught,
    posture,
    rfsurvey,
    subghz,
    upload_queue,
    vault,
    wardrive,
)
from cinder.payloads import hub
from cinder.payloads.store import validate_manifest
from cinder.safety import ScopeGuard
from cinder.webui import VirtualWebUI, _dashboard_html


def _paths(tmp_path):
    return SimpleNamespace(data=tmp_path)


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


def _wait(predicate, timeout=4.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def test_settings_integer_limits_are_field_specific(tmp_path):
    paths = SimpleNamespace(settings=tmp_path / "settings.json")
    paths.settings.write_text(json.dumps({
        "wardrive_storage_cap_mb": 100000,
        "wardrive_retention_days": 99999,
    }), encoding="utf-8")
    settings = load_settings(paths)
    assert settings.wardrive_storage_cap_mb == 100000
    assert settings.wardrive_retention_days == 3650


def test_scope_guard_supports_bssid_entries():
    mac = "AA:BB:CC:DD:EE:FF"
    guard = ScopeGuard(True, [mac.lower()])
    assert guard.check(mac).allowed
    assert guard.check("aa:bb:cc:dd:ee:ff").allowed
    assert not guard.check("11:22:33:44:55:66").allowed
    assert ScopeGuard(False, []).check(mac).allowed
    assert not guard.check("").allowed


def test_vault_rejects_tampering_and_rolls_back_failed_lock(tmp_path, monkeypatch):
    if shutil.which("openssl") is None:
        pytest.skip("openssl is required")
    paths = _paths(tmp_path / "data")
    paths.data.mkdir(parents=True)
    root = loot.root(paths)
    root.mkdir(parents=True, exist_ok=True)
    original = root / "evidence.txt"
    original.write_text("secret evidence", encoding="utf-8")
    blob, _message = vault.lock_loot_file(paths, "evidence.txt", "pass phrase")
    assert blob is not None and blob.exists()
    raw = bytearray(blob.read_bytes())
    raw[-1] ^= 0xFF
    blob.write_bytes(bytes(raw))
    restored, message = vault.unlock_entry(
        paths, vault.entries(paths)[0]["id"], "pass phrase")
    assert restored is None and "wrong passphrase" in message
    assert vault.entries(paths)

    # A failed unlink of the original must remove the new vault entry.
    blob.write_bytes(raw[:-1] + bytes([raw[-1] ^ 0xFF]))
    target, message = vault.unlock_entry(
        paths, vault.entries(paths)[0]["id"], "pass phrase")
    assert target == original and original.read_text() == "secret evidence"
    assert vault.entries(paths) == []
    second = root / "second.txt"
    second.write_text("must stay", encoding="utf-8")
    original_unlink = Path.unlink

    def fail_unlink(self, *args, **kwargs):
        if self.name == "second.txt":
            raise PermissionError("denied")
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_unlink)
    result, message = vault.lock_loot_file(paths, "second.txt", "pass phrase")
    assert result is None and "could not remove" in message
    assert second.exists() and vault.entries(paths) == []


def test_backup_rejects_double_slash_before_mutating_settings(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.settings.privacy_blur = False
        save_settings(app.paths, app.settings)
        archive_path = tmp_path / "bad.zip"
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr("manifest.json", json.dumps(
                {"product": "cinder", "includes_secrets": False}))
            archive.writestr("settings.json", json.dumps(
                {"privacy_blur": True}))
            archive.writestr("themes//etc/passwd", "bad")
        ok, message = backup.import_backup(app.paths, archive_path, app=app)
        assert ok is False and "unsafe path" in message
        assert load_settings(app.paths).privacy_blur is False
    finally:
        app.shutdown()


def test_upload_queue_single_service_completes(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    target = _csv(tmp_path)
    item = upload_queue.enqueue(paths, target.name)
    assert item is not None
    monkeypatch.setattr(wardrive, "upload_key_status", lambda p: {
        "wigle": True, "wdgwars": False, "wdgwars_valid": False})
    monkeypatch.setattr(wardrive, "upload",
                        lambda p, t, job=None: (True, "accepted"))
    monkeypatch.setattr(wardrive, "upload_wdgwars",
                        lambda p, t, job=None: pytest.fail("should be skipped"))
    rows = upload_queue.process_pending(paths)
    assert rows and rows[0]["state"] == "done" and rows[0]["summary"]
    assert "WiGLE OK" in rows[0]["summary"]
    assert "WDGWars SKIP" in rows[0]["summary"]
    assert upload_queue.load(paths) == []
    keys = wardrive.upload_key_status(paths)
    assert wardrive.upload_state(paths, target.name, keys=keys)["complete"]
    assert item["file"] == target.name


def test_upload_queue_preserves_concurrent_enqueue(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    first = _csv(tmp_path, "wardrive-20260101-000000.csv")
    second = _csv(tmp_path, "wardrive-20260102-000000.csv")
    upload_queue.enqueue(paths, first.name)
    monkeypatch.setattr(wardrive, "upload_key_status", lambda p: {
        "wigle": True, "wdgwars": False, "wdgwars_valid": False})
    started = threading.Event()
    release = threading.Event()

    def slow_upload(paths_arg, target, job=None):
        started.set()
        release.wait(3)
        return True, "accepted"

    monkeypatch.setattr(wardrive, "upload", slow_upload)
    result = {}
    worker = threading.Thread(
        target=lambda: result.setdefault("rows", upload_queue.process_pending(paths)))
    worker.start()
    try:
        assert started.wait(2)
        upload_queue.enqueue(paths, second.name)
        release.set()
        worker.join(4)
    finally:
        release.set()
    queued = {row["file"] for row in upload_queue.load(paths)}
    assert queued == {second.name}
    assert result["rows"][0]["state"] == "done"


def test_upload_both_resolves_target_once(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    target = _csv(tmp_path)
    seen = []
    monkeypatch.setattr(wardrive, "latest_file", lambda p: target)
    monkeypatch.setattr(wardrive, "upload_key_status", lambda p: {
        "wigle": True, "wdgwars": True, "wdgwars_valid": True})
    monkeypatch.setattr(wardrive, "upload",
                        lambda p, t, job=None: (seen.append(("w", t.name))
                                                or (True, "ok")))
    monkeypatch.setattr(wardrive, "upload_wdgwars",
                        lambda p, t, job=None: (seen.append(("d", t.name))
                                                or (True, "ok")))
    ok, summary = wardrive.upload_both(paths, None)
    assert ok is True
    assert seen == [("w", target.name), ("d", target.name)]
    assert "WiGLE: OK" in summary and "WDGWars: OK" in summary


def test_gps_coordinates_are_validated():
    gps = wardrive.GpsReader()
    for bad in ((float("nan"), 0.0), (91.0, 0.0), (0.0, 181.0),
                (0.0, 0.0, -1.0), (0.0, 0.0, 0.0, float("inf"))):
        with pytest.raises(ValueError):
            gps.phone_update(*bad)
    assert gps.fix() is None
    gps.phone_update(40.0, -75.0, 5.0)
    assert gps.fix().lat == 40.0
    with pytest.raises(ValueError):
        wardrive._gps_values({"lat": ["nan"], "lon": ["0"]})
    with pytest.raises(ValueError):
        wardrive._gps_values({"lat": ["0"], "lon": ["inf"]})


def test_recording_csv_names_are_unique(tmp_path):
    paths = _paths(tmp_path)
    one = wardrive.create_recording_csv(paths, "header\n", "20261225-120000")
    two = wardrive.create_recording_csv(paths, "header\n", "20261225-120000")
    assert one != two
    assert one.name == "wardrive-20261225-120000.csv"
    assert two.name == "wardrive-20261225-120000-2.csv"
    assert one.read_text(encoding="utf-8") == "header\n"


def test_retention_never_deletes_fresh_file(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    old = _csv(tmp_path, "wardrive-20260101-000000.csv")
    fresh = _csv(tmp_path, "wardrive-20260102-000000.csv")
    old_time = time.time() - 3 * 86400
    os.utime(old, (old_time, old_time))
    for target in (old, fresh):
        wardrive.record_upload_result(paths, target, "wigle", True, "ok")
        wardrive.record_upload_result(paths, target, "wdgwars", True, "ok")
    monkeypatch.setattr(wardrive, "upload_key_status", lambda p: {
        "wigle": True, "wdgwars": True, "wdgwars_valid": True})
    settings = Settings(wardrive_retention_days=1)
    result = wardrive.apply_retention(paths, settings)
    assert result["deleted"] == [old.name]
    assert fresh.exists()


def test_badusb_upload_page_requires_token(tmp_path):
    from cinder.hardware import ducky_upload

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        url = ducky_upload.start(app.paths, host="127.0.0.1", port=0)
        token = str(ducky_upload._state["token"])
        base = f"http://127.0.0.1:{ducky_upload.active_port()}/"
        assert token and token in url
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(base, timeout=5)
        assert excinfo.value.code == 403
        with urllib.request.urlopen(base + "?token=" + token, timeout=5) as reply:
            assert reply.status == 200
            html = reply.read().decode("utf-8")
        assert token in html
        request = urllib.request.Request(
            base + "upload", data=b"--x--\r\n", method="POST",
            headers={"Content-Type": "multipart/form-data; boundary=x"})
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(request, timeout=5)
        assert excinfo.value.code == 403
    finally:
        ducky_upload.stop()
        app.shutdown()


def test_web_terminal_requires_password_protection(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    ui = None
    try:
        app.push_initial()
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        ui.start()
        base = f"http://127.0.0.1:{ui.port}"
        assert app.settings.webui_passwordless is True
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(base + "/terminal", timeout=5)
        assert excinfo.value.code == 403
        request = urllib.request.Request(
            base + "/api/terminal/start", data=b"{}", method="POST",
            headers={"Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(request, timeout=5)
        assert excinfo.value.code == 403
    finally:
        if ui is not None:
            ui.stop()
        app.shutdown()


def test_dashboard_defines_post_and_preserves_form_typing(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        html = _dashboard_html(VirtualWebUI(app.paths, app))
        assert "async function post(path, payload)" in html
        assert "tag === 'input'" in html and "isContentEditable" in html
    finally:
        app.shutdown()


def test_job_callbacks_run_on_the_ui_thread(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        main = threading.get_ident()
        seen = []
        job = app.start_job("thread-test", lambda j: 42,
                            on_done=lambda j: seen.append(
                                (threading.get_ident(), j.result)))
        assert _wait(lambda: job.done)
        time.sleep(0.05)
        assert seen == []
        app.drain_ui()
        assert seen == [(main, 42)]
        assert job.finished_at is not None
        first = job.elapsed
        time.sleep(0.02)
        assert job.elapsed == first
    finally:
        app.shutdown()


def test_onset_forms_and_redirects_stay_on_target_host():
    html = ("<form action='http://evil.test/login' method='post'>"
            "<input name='user'><input type='password' name='pass'>"
            "</form>")
    assert onslaught.parse_login_form(html, "http://lab.test/") is None
    handler = onslaught._SameHostRedirectHandler()
    request = urllib.request.Request("http://lab.test/login")
    with pytest.raises(urllib.error.URLError):
        handler.redirect_request(request, None, 302, "Found", {},
                                 "http://evil.test/steal")


def test_payload_entry_traversal_is_rejected(tmp_path):
    manifest = {
        "id": "evil-demo", "name": "Evil", "version": "1.0.0",
        "description": "x", "risk": "passive", "entry": "../outside.py",
    }
    assert any("inside the payload" in p
               for p in validate_manifest(manifest, tmp_path))
    manifest["entry"] = "/tmp/outside.py"
    assert any("relative path" in p for p in validate_manifest(manifest, tmp_path))
    entry = {"id": "hub-demo", "name": "Demo", "version": "1.0.0",
             "description": "x", "risk": "passive", "scopes": ["net"],
             "entry": "../main.py", "files": []}
    assert any("entry path" in p for p in hub.validate_entry(entry))


def test_net_ipv6_target_parsing_and_export_cleanup(tmp_path, monkeypatch):
    assert net.parse_target_port("[::1]:8080") == ("::1", 8080)
    assert net.parse_target_port("[2001:db8::1]") == ("2001:db8::1", 443)
    assert net.parse_target_port("[::1]:bad") is None
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        ui = VirtualWebUI(app.paths, app)
        data, message = ui.export_backup_zip()
        assert data and "config backup" in message
        backups = list((app.paths.data / "loot" / "backups").glob("*.zip"))
        assert backups == []
        fake = tmp_path / "diag.zip"
        fake.write_bytes(b"zip")
        from cinder.hardware import diagnostics
        monkeypatch.setattr(diagnostics, "collect", lambda *a, **k: fake)
        blob, name = ui.diagnostics_zip()
        assert blob == b"zip" and name == "diag.zip"
        assert not fake.exists()
    finally:
        app.shutdown()


def test_subghz_pack_delete_updates_header_count(tmp_path):
    paths = _paths(tmp_path)
    store = subghz.CaptureStore(paths)
    pattern = [(1, 300.0), (0, 900.0), (1, 300.0), (0, 300.0)]
    captures = [
        subghz.Capture(freq_mhz=433.92, durations_us=pattern,
                       code="111111", protocol="EV1527"),
        subghz.Capture(freq_mhz=315.0, durations_us=pattern,
                       code="222222", protocol="EV1527"),
    ]
    pack_path, imported, _dup = store.save_bundle(captures, "Count pack")
    assert imported == 2
    ref = subghz.CaptureRef("pack", pack_path, 0)
    store.delete_ref(ref)
    header = json.loads(pack_path.read_text(encoding="utf-8").splitlines()[0])
    assert header["count"] == 1


def test_rfsurvey_restart_resets_state_and_uses_new_file(tmp_path, monkeypatch):
    paths = _paths(tmp_path)

    class FakeGps:
        def fix(self):
            return wardrive.GpsFix(40.0, -75.0, 0.0, 5.0, "phone")

    class FakeWeb:
        def __init__(self, session, paths_arg):
            self.error = ""
            self.session = session

        def start(self):
            return True

        def stop(self):
            pass

        def status(self):
            return {"running": False}

    run = {"n": 0}

    def fake_cached():
        run["n"] += 1
        return [SimpleNamespace(bssid=f"02:00:00:00:00:{run['n']:02x}",
                                ssid="Net", dbm=-40, channel="6",
                                security="WPA2")]

    monkeypatch.setattr(rfsurvey, "RfSurveyWeb", FakeWeb)
    monkeypatch.setattr(rfsurvey, "wifi", SimpleNamespace(
        rescan=lambda: (True, "ok"), cached_networks=fake_cached))
    monkeypatch.setattr(rfsurvey, "bluetooth", SimpleNamespace(
        scan=lambda *a, **k: []))
    session = rfsurvey.RfSurveySession(paths, gps=FakeGps())
    ok, first = session.start()
    assert ok
    assert _wait(lambda: len(session.samples) >= 1)
    first_key = session.samples[0].key
    session.stop()
    assert session.samples
    ok, second = session.start()
    assert ok and second != first
    try:
        assert _wait(lambda: len(session.samples) >= 1)
        assert session.samples[0].key != first_key
    finally:
        session.stop()
    assert len(list((tmp_path / "rfsurvey").glob("survey-*.jsonl"))) >= 2


def test_doctor_gpsd_status_uses_real_fix(monkeypatch):
    monkeypatch.setattr(wardrive, "gpsd_running", lambda: True)
    fix = wardrive.GpsFix(40.0, -75.0, 10.0, 4.0, "dongle")
    monkeypatch.setattr(wardrive, "_gpsd_fix",
                        lambda timeout=1.2, wanted=None: fix)
    status = wardrive.gpsd_status()
    assert status["running"] is True and status["fix"] is True
    assert status["lat"] == 40.0


def test_posture_marks_privacy_only_networks_wep():
    # Newer iw output reports Privacy without a literal WEP capability.
    ap = posture.parse_iw_block(
        "02:11:22:33:44:55\n"
        "\tcapability: ESS Privacy ShortSlotTime (0x0411)\n"
        "\tSSID: OldNet\n")
    assert ap is not None and ap.security == "WEP"
