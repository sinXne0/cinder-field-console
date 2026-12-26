"""Regression tests for the 0.81.0/0.82.0 whole-device audit fixes."""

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


def test_loot_preview_reads_only_the_bounded_prefix(tmp_path, monkeypatch):
    from cinder.hardware import loot
    paths = _paths(tmp_path / "data")
    base = loot.root(paths)
    base.mkdir(parents=True)
    big = base / "big.log"
    big.write_text("A" * 200000, encoding="utf-8")

    real_open = Path.open

    def guarded_open(self, *args, **kwargs):
        handle = real_open(self, *args, **kwargs)
        if self == big:
            original_read = handle.read

            def limited(size=-1):
                assert size != -1
                return original_read(size)

            handle.read = limited
        return handle

    monkeypatch.setattr(Path, "open", guarded_open)
    lines, binary = loot.preview(big, paths, max_bytes=256)
    assert binary is False and lines and len(lines[0]) == 256


def test_webui_stop_and_restart_keeps_remote_keys(tmp_path):
    from cinder.input.keys import KeyEvent
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.push_initial()
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        ui.start()
        ui.stop()
        ui.start()
        try:
            assert ui.keys.feed(KeyEvent("a", "a")) is True
            assert ui.keys.poll()
        finally:
            ui.stop()
    finally:
        app.shutdown()


def test_web_delete_blocks_active_wardrive_file(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        target = _csv(app.paths.data)
        app.wardrive_session = SimpleNamespace(
            running=True, status=lambda: {"file": target.name})
        ui = VirtualWebUI(app.paths, app)
        ok, message = ui.delete_nightrider_file(target.name)
        assert ok is False and "active wardrive" in message
        assert target.exists()
    finally:
        app.shutdown()


def test_retention_skips_registered_active_recording(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    target = _csv(tmp_path, "wardrive-20260101-000000.csv")
    old_time = time.time() - 5 * 86400
    os.utime(target, (old_time, old_time))
    wardrive.record_upload_result(paths, target, "wigle", True, "ok")
    wardrive.record_upload_result(paths, target, "wdgwars", True, "ok")
    monkeypatch.setattr(wardrive, "upload_key_status", lambda p: {
        "wigle": True, "wdgwars": True, "wdgwars_valid": True})
    wardrive.register_active(target)
    try:
        result = wardrive.apply_retention(
            paths, Settings(wardrive_retention_days=1))
        assert result["deleted"] == []
        assert target.exists()
    finally:
        wardrive.unregister_active(target)


def test_diagnostics_redacts_discord_webhook_urls():
    from cinder.hardware import diagnostics
    text = ("hook=https://discord.com/api/webhooks/123456789/"
            "abcDEF_ghi-jklMNO")
    redacted = diagnostics.redact_text(text)
    assert "abcDEF_ghi" not in redacted
    assert "discord.com/api/webhooks/<redacted>" in redacted


def test_evilportal_private_permissions_and_recover(tmp_path, monkeypatch):
    from cinder.hardware import apnet, evilportal
    paths = _paths(tmp_path / "data")
    store = evilportal.CredentialStore(
        evilportal.loot_root(paths) / "test_creds.csv", "Test AP")
    store.capture([("username", "alice"), ("password", "s3cret")], valid=False)
    creds = store.path
    assert creds.is_file()
    assert creds.stat().st_mode & 0o777 == 0o600
    assert creds.parent.stat().st_mode & 0o777 == 0o700

    saved = evilportal.save_options(paths, evilportal.PortalOptions(
        ap_name="Test AP"))
    assert saved.stat().st_mode & 0o777 == 0o600

    evilportal._save_state(paths, {
        "iface": "wlan1", "gateway": "10.0.0.1", "redirect": True,
        "port": 8888, "nat": {
            "enabled": True, "upstream": "wlan0", "ap_iface": "wlan1",
            "previous_forward": "0",
            "rules": [["-t", "nat", "POSTROUTING", "-o", "wlan0",
                       "-j", "MASQUERADE"]],
        },
    })
    calls = []
    monkeypatch.setattr(evilportal, "run_cmd",
                        lambda argv, timeout=8: (calls.append(list(argv))
                                                 or (0, "", "")))
    monkeypatch.setattr(evilportal, "_restore_iface",
                        lambda iface, job=None: calls.append(["restore", iface]))
    monkeypatch.setattr(apnet, "run",
                        lambda argv, timeout=8: (calls.append(list(argv))
                                                 or (0, "", "")))
    assert evilportal.recover(paths) is True
    assert any("REDIRECT" in row and "--to-ports" in row and "8888" in row
               for row in calls)
    assert any("MASQUERADE" in row for row in calls)
    assert any("ip_forward=0" in " ".join(row) for row in calls)
    assert any(row[0] == "restore" and row[1] == "wlan1" for row in calls)
    assert not evilportal._state_path(paths).exists()


def test_plug_recover_uses_saved_nat_state(tmp_path, monkeypatch):
    from cinder.hardware import plug
    paths = _paths(tmp_path / "data")
    state = plug._state_file(paths)
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps({
        "iface": "usb0", "wan": "wlan0", "ip_forward": "0"}),
        encoding="utf-8")
    calls = []
    monkeypatch.setattr(plug, "_run",
                        lambda argv, timeout=10: (calls.append(list(argv))
                                                  or (0, "")))
    monkeypatch.setattr(plug, "_net_ifaces", lambda: ["usb0"])
    monkeypatch.setattr(plug, "_teardown_gadget", lambda: None)
    plug.recover(paths)
    joined = [" ".join(row) for row in calls]
    assert any("FORWARD -i usb0 -o wlan0" in row for row in joined)
    assert any("POSTROUTING -o wlan0" in row and "-D" in row for row in joined)
    assert any("ip_forward=0" in row for row in joined)
    assert not state.exists()


def test_gatt_profiles_get_unique_private_files(tmp_path):
    from cinder.hardware import gatt
    paths = _paths(tmp_path / "data")
    services = gatt.sim_services()
    first = gatt.save_profile(paths, "AA:BB:CC:DD:EE:FF", "Tag", services)
    second = gatt.save_profile(paths, "AA:BB:CC:DD:EE:FF", "Tag", services)
    assert first != second
    for path in (first, second):
        assert path.is_file()
        assert path.stat().st_mode & 0o777 == 0o600
    assert set(gatt.profiles(paths)) >= {first, second}


def test_update_download_uses_no_shared_part_file(tmp_path, monkeypatch):
    from cinder.hardware import update
    dest = tmp_path / "ota"
    dest.mkdir()
    (dest / "old.part").write_bytes(b"partial")
    (dest / ".cinder-dl-orphan.tmp").write_bytes(b"partial")
    monkeypatch.setattr(update.shutil, "disk_usage",
                        lambda path: SimpleNamespace(free=200 * 1024 * 1024))
    ok, _msg = update.preflight_download(dest)
    assert ok
    assert not (dest / "old.part").exists()
    assert not (dest / ".cinder-dl-orphan.tmp").exists()


def test_vault_rejects_stripped_envelope_as_legacy(tmp_path):
    if shutil.which("openssl") is None:
        pytest.skip("openssl is required")
    blob = vault.encrypt_bytes(b"secret payload", "pass phrase")
    offset = blob.index(b"Salted__")
    stripped = blob[offset:]
    with pytest.raises(vault.VaultError):
        vault.decrypt_bytes(stripped, "pass phrase")
    assert vault.decrypt_bytes(stripped, "pass phrase",
                               allow_legacy=True) == b"secret payload"


def test_subghz_pack_bundles_ignores_malformed_jsonl(tmp_path):
    paths = _paths(tmp_path / "data")
    store = subghz.CaptureStore(paths)
    store.packs_dir.mkdir(parents=True, exist_ok=True)
    (store.packs_dir / "bad.jsonl").write_text("[]\n{}\n", encoding="utf-8")
    assert store.pack_bundles() == []


def test_apnet_disable_preserves_preexisting_rules(monkeypatch):
    from cinder.hardware import apnet
    calls = []

    def fake_run(argv, timeout=8):
        calls.append(list(argv))
        return 0, "", ""

    monkeypatch.setattr(apnet, "tool", lambda name: "/usr/sbin/iptables")
    monkeypatch.setattr(apnet, "run", fake_run)
    job = SimpleNamespace(log=lambda msg: None)
    state = apnet.enable_nat("wlan0", "wlan1", job)
    assert state.enabled is True
    assert state.rules == []
    apnet.disable_nat(state)
    assert not any("-D" in row for row in calls)
    assert any(row[0] == "sysctl" for row in calls)


def test_ktox_partial_start_rolls_back_started_units(tmp_path, monkeypatch):
    from cinder.hardware import ktox

    class Job:
        def __init__(self):
            self.lines = []

        def log(self, line):
            self.lines.append(str(line))

        def progress(self, *_args):
            pass

    calls = []

    def fake_run(argv, timeout=8):
        calls.append(list(argv))
        if argv[:2] == ["systemctl", "start"] and argv[2] == "ktox-webui":
            return 1, "", "failed"
        return 0, "", ""

    monkeypatch.setattr(ktox.radio, "busy", lambda: "")
    monkeypatch.setattr(ktox, "unit_exists",
                        lambda name: name in ("ktox-device", "ktox-webui"))
    monkeypatch.setattr(ktox, "run", fake_run)
    monkeypatch.setattr(ktox, "webui_running", lambda port=None: True)
    assert ktox.start_services(ktox.Install(root=tmp_path), Job()) is False
    assert any(row[:3] == ["systemctl", "stop", "ktox-device"]
               for row in calls)


def test_strike_rejects_zero_port_and_accepts_bare_ipv6():
    from cinder.hardware import strike
    target = strike.Target.parse("2001:db8::1")
    assert target.host == "2001:db8::1"
    assert target.port == 443
    for raw in ("example.com:0", "http://example.com:0"):
        with pytest.raises(strike.StrikeError):
            strike.Target.parse(raw)


def test_update_manifest_channel_mismatch_rejected(monkeypatch):
    from cinder.hardware import update
    manifest = {"version": "0.90.0", "artifact": "a.tar.gz",
                "sha256": "a" * 64, "channel": "stable"}
    monkeypatch.setattr(update, "_fetch_json", lambda url, timeout=10: manifest)
    with pytest.raises(ValueError, match="channel"):
        update.check("https://example.test/feed", verify=False, channel="beta")

    no_channel = {"version": "0.90.0", "artifact": "a.tar.gz",
                  "sha256": "a" * 64}
    monkeypatch.setattr(update, "_fetch_bytes",
                        lambda url, timeout=10, limit=1_000_000:
                        json.dumps(no_channel).encode("utf-8"))
    monkeypatch.setattr(update, "verify_manifest", lambda *a, **k: True)
    with pytest.raises(ValueError, match="channel"):
        update.check("https://example.test/feed", verify=True, channel="stable")


def test_diagnostics_redacts_json_basic_and_numeric_secrets():
    from cinder.hardware import diagnostics
    text = ('{"token": "HUNTER2_SECRET", "webui_password_hash": "pbkdf2$abc"}\n'
            'Authorization: Basic dXNlcjpwYXNz\n')
    redacted = diagnostics.redact_text(text)
    assert "HUNTER2_SECRET" not in redacted
    assert "pbkdf2$abc" not in redacted
    assert "dXNlcjpwYXNz" not in redacted
    assert redacted.count("<redacted>") >= 3
    assert diagnostics.redact_obj({"token": 12345, "user": "ok"}) == {
        "token": "<redacted>", "user": "ok"}


def test_backup_import_rejects_crc_corrupt_member(tmp_path):
    archive_path = tmp_path / "corrupt.zip"
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr("manifest.json", json.dumps(
            {"product": "cinder", "includes_secrets": False}))
        archive.writestr("settings.json", json.dumps({"privacy_blur": True}))
    raw = bytearray(archive_path.read_bytes())
    marker = b'{"privacy_blur": true}'
    index = raw.index(marker)
    raw[index] ^= 0x01
    archive_path.write_bytes(bytes(raw))
    paths = SimpleNamespace(
        data=tmp_path / "data", settings=tmp_path / "settings.json",
        scope=tmp_path / "scope.json")
    ok, message = backup.import_backup(paths, archive_path)
    assert ok is False and "backup restore failed" in message


def test_setup_wizard_refuses_symlinked_authorized_keys(tmp_path, monkeypatch):
    import base64
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "cinder_setup_sec",
        Path(__file__).resolve().parent.parent / "packaging" / "cinder-setup.py")
    setup = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(setup)
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    victim = tmp_path / "victim"
    victim.write_text("unchanged\n", encoding="utf-8")
    (home / ".ssh" / "authorized_keys").symlink_to(victim)
    monkeypatch.setattr(setup.pwd, "getpwnam", lambda name: SimpleNamespace(
        pw_dir=str(home), pw_uid=os.getuid(), pw_gid=os.getgid(),
        pw_name="kali"))
    key = "ssh-ed25519 " + base64.b64encode(b"x" * 32).decode("ascii")
    message = setup.install_ssh_key(key + " tester@example")
    assert "not installed" in message
    assert victim.read_text(encoding="utf-8") == "unchanged\n"


def test_hub_install_requires_entry_in_verified_catalog(tmp_path):
    entry = {
        "id": "hub-demo", "name": "Hub Demo", "version": "1.0.0",
        "risk": "passive", "entry": "main.py", "manifest": "manifest.json",
        "scopes": [], "files": [
            {"path": "main.py", "url": "https://example.test/main.py",
             "size": 1, "sha256": "b" * 64},
            {"path": "manifest.json", "url": "https://example.test/m",
             "size": 1, "sha256": "c" * 64},
        ],
    }
    paths = SimpleNamespace(
        data=tmp_path / "data", payloads_user=tmp_path / "data" / "payloads",
        payloads_builtin=tmp_path / "builtin")
    paths.payloads_user.mkdir(parents=True)
    digest = "a" * 64
    catalog = {"_sha256": digest, "payloads": []}
    ok, message = hub.install(paths, entry, digest, catalog=catalog)
    assert ok is False and "verified catalog" in message


def test_store_hub_provenance_fails_closed(tmp_path):
    from cinder.payloads.store import PayloadStore, record_grant
    paths = SimpleNamespace(
        data=tmp_path / "data", payloads_user=tmp_path / "data" / "payloads",
        payloads_builtin=tmp_path / "builtin")
    paths.payloads_user.mkdir(parents=True)
    paths.payloads_builtin.mkdir(parents=True)
    directory = paths.payloads_user / "prov-demo"
    directory.mkdir()
    manifest = {
        "id": "prov-demo", "name": "Provenance demo", "version": "1.0.0",
        "description": "test", "risk": "passive", "entry": "main.py",
        "scopes": ["net", "fs"],
    }
    (directory / "manifest.json").write_text(json.dumps(manifest),
                                             encoding="utf-8")
    (directory / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (directory / "hub-meta.json").write_text(json.dumps({
        "hub": True, "id": "prov-demo", "scopes": ["net", "fs"]}),
        encoding="utf-8")
    record_grant(paths, "prov-demo", ["net", "fs"], "1.0.0", "a" * 64)
    (directory / "hub-meta.json").unlink()
    (paths.data / "hub-grants.json").unlink()
    payload = PayloadStore(paths).scan()[0]
    assert payload.hub is True
    assert payload.managed_scopes == []


def test_wardrive_upload_keeps_token_out_of_curl_argv(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    target = _csv(tmp_path)
    wardrive.save_credentials(paths, "api-name", "api-token")
    assert ((Path(paths.data) / "wardrive").stat().st_mode & 0o777) == 0o700
    seen = {}

    def fake_run(argv, timeout=8.0, input_text=None):
        seen["argv"] = list(argv)
        config = argv[argv.index("--config") + 1]
        seen["config"] = Path(config).read_text(encoding="utf-8")
        seen["config_path"] = Path(config)
        assert "api-token" not in " ".join(argv)
        return 0, '{"success": true, "message": "ok"}', ""

    monkeypatch.setattr(wardrive, "run", fake_run)
    monkeypatch.setattr(wardrive, "tool", lambda name: "/usr/bin/curl")
    ok, _message = wardrive.upload(paths, target)
    assert ok
    assert "api-name:api-token" in seen["config"]
    assert not seen["config_path"].exists()


def test_upload_queue_malformed_fields_do_not_abort_batch(
        tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    first = _csv(tmp_path, "wardrive-20260101-000001.csv")
    second = _csv(tmp_path, "wardrive-20260101-000002.csv")
    upload_queue.save(paths, [
        {"file": first.name, "attempts": "bad", "last_ts": "bad"},
        {"file": second.name, "attempts": None, "last_ts": "oops"},
    ])
    monkeypatch.setattr(wardrive, "upload_key_status", lambda p: {
        "wigle": True, "wdgwars": False, "wdgwars_valid": False})
    monkeypatch.setattr(wardrive, "upload",
                        lambda p, t, job=None: (True, "accepted"))
    rows = upload_queue.process_pending(paths, force=False)
    assert {row["file"] for row in rows} == {first.name, second.name}
    assert all(row["state"] == "done" for row in rows)
    assert upload_queue.load(paths) == []


def test_cinder_api_hub_blocks_scope_override_and_inline_shell(monkeypatch):
    from cinder.payloads import cinder_api
    monkeypatch.setenv("CINDER_SCOPES", json.dumps(["fs"]))
    monkeypatch.setenv("CINDER_DRY_RUN", "1")
    with pytest.raises(cinder_api.ScopeError, match="scope override"):
        cinder_api.run(["true"], scope="net")
    with pytest.raises(cinder_api.ScopeError, match="inline shell"):
        cinder_api.run(["sh", "-c", "echo hi"], scope="fs")


def test_cinder_health_clears_malformed_marker(tmp_path):
    import subprocess
    import sys
    root = tmp_path / "opt" / "cinder"
    root.mkdir(parents=True)
    state = tmp_path / "update-health.json"
    state.write_text("{}", encoding="utf-8")
    script = Path(__file__).resolve().parent.parent / "bin" / "cinder-health"
    env = dict(os.environ)
    env.update({
        "CINDER_HEALTH_ROOT": str(root),
        "CINDER_HEALTH_STATE": str(state),
        "CINDER_HEALTH_WAIT": "0",
        "CINDER_HEALTH_HEALTHY": "0",
        "CINDER_HEALTH_DRY_RUN": "1",
    })
    result = subprocess.run([sys.executable, str(script)], env=env,
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0
    assert not state.exists()


def test_crash_recovery_ignores_non_dict_seen_state(tmp_path):
    from cinder import crash
    paths = SimpleNamespace(logs=tmp_path / "logs")
    crash_dir = tmp_path / "logs" / "crash"
    crash_dir.mkdir(parents=True)
    (crash_dir / "seen.json").write_text("[]", encoding="utf-8")
    report = crash_dir / "crash-20260101-000000.txt"
    report.write_text("boom\n", encoding="utf-8")
    assert crash.check_recovery(paths) == report


def test_pet_mood_preview_uses_mood_asset(tmp_path):
    from cinder.app import App
    from cinder.hardware.pet import PetService
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        service = PetService(app.paths)
        moods = service.assets.manifest.get("moods") or []
        assert "curious" in moods
        if service.assets.mood("curious", 0, 144) is None:
            pytest.skip("pet mood assets are not installed")
        service.play_preview("mood", "curious")
        image = service.visual(now=service._anim_started, size=144)
        idle = service.assets.mood("idle", 0, 144)
        assert image is not None
        assert idle is None or image.tobytes() != idle.tobytes()
    finally:
        app.shutdown()


def test_payload_import_zip_rejects_non_object_manifest(tmp_path):
    from cinder.payloads.store import PayloadStore
    paths = SimpleNamespace(
        data=tmp_path / "data", payloads_user=tmp_path / "data" / "payloads",
        payloads_builtin=tmp_path / "builtin")
    paths.payloads_user.mkdir(parents=True)
    paths.payloads_builtin.mkdir(parents=True)
    archive = tmp_path / "payload.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("manifest.json", "[]")
    ok, message = PayloadStore(paths).import_path(str(archive))
    assert ok is False and "not a JSON object" in message


def test_update_download_dir_fallback_is_deterministic(tmp_path, monkeypatch):
    from cinder.hardware import update
    blocker = tmp_path / "blocked"
    blocker.write_text("not a directory", encoding="utf-8")
    monkeypatch.setattr(update, "DEFAULT_OTA_DIR", blocker)
    paths = SimpleNamespace(cache=tmp_path / "cache", data=tmp_path / "data")
    first = update.download_dir(paths)
    second = update.download_dir(paths)
    assert first == second == Path(paths.cache) / "updates"
    assert first.stat().st_mode & 0o777 == 0o700
