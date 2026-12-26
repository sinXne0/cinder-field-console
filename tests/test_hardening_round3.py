"""Third deep-audit regression tests (0.83.0)."""

from __future__ import annotations

import http.client
import json
import os
import stat
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from cinder.app import App
from cinder.config import load_settings
from cinder.hardware import (
    cracking,
    diagnostics,
    mission_report,
    posture,
    radio,
    recon,
    tracker,
    wardrive_tools,
    zerodesk,
)


def _paths(tmp_path):
    return SimpleNamespace(data=tmp_path / "data",
                           cache=tmp_path / "data" / "cache",
                           logs=tmp_path / "logs",
                           settings=tmp_path / "data" / "settings.json",
                           scope=tmp_path / "data" / "scope.json")


def test_canvas_privacy_redacts_before_wrap_and_fit():
    from cinder import privacy
    from cinder.ui.canvas import Canvas
    from cinder.ui.fonts import FontBook
    privacy.reset()
    try:
        privacy.set_enabled(True)
        privacy.register_ssid("MySecretNetwork")
        canvas = Canvas(FontBook(Path(__file__).resolve().parent.parent))
        wrapped = canvas.wrap("a " * 60 + "MySecretNetwork", 80, 10)
        joined = "\n".join(wrapped)
        assert "MySecretNetwork" not in joined
        assert "MySecretNetwo" not in joined
        fitted = canvas.fit("padding " * 20 + "MySecretNetwork", 80, 10)
        assert "MySecretNetwo" not in fitted
        short = canvas.fit("MySecretNetwork extra", 80, 10)
        assert "MySecretNetwork" not in short and "MySecretNetwo" not in short
    finally:
        privacy.reset()


def test_payload_entry_traversal_is_not_read_or_saved(tmp_path):
    from cinder.payloads.store import PayloadStore
    paths = SimpleNamespace(
        data=tmp_path / "data",
        payloads_user=tmp_path / "data" / "payloads",
        payloads_builtin=tmp_path / "builtin")
    paths.payloads_user.mkdir(parents=True)
    paths.payloads_builtin.mkdir(parents=True)
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET", encoding="utf-8")
    directory = paths.payloads_user / "bad-entry"
    directory.mkdir()
    manifest = {
        "id": "bad-entry", "name": "Bad entry", "version": "1.0.0",
        "description": "x", "risk": "passive", "entry": "../../secret.txt",
    }
    (directory / "manifest.json").write_text(json.dumps(manifest),
                                             encoding="utf-8")
    store = PayloadStore(paths)
    payload = next(p for p in store.scan() if p.id == "bad-entry")
    assert payload.entry_file() is None
    assert "TOP SECRET" not in payload.source
    assert payload.error
    ok, _message = store.save_manifest(payload, manifest)
    assert ok is False


def test_payload_active_without_target_is_blocked(tmp_path):
    from cinder.payloads.store import PayloadStore
    from cinder.screens.payloads import PayloadDetailScreen
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        directory = app.paths.payloads_user / "local-active"
        directory.mkdir(parents=True)
        manifest = {
            "id": "local-active", "name": "Local active", "version": "1.0.0",
            "description": "x", "risk": "active", "entry": "main.py",
            "args": [{"name": "iface", "default": "wlan0"}],
        }
        (directory / "manifest.json").write_text(json.dumps(manifest),
                                                 encoding="utf-8")
        (directory / "main.py").write_text("print('ok')\n", encoding="utf-8")
        store = PayloadStore(app.paths)
        payload = next(p for p in store.scan() if p.id == "local-active")
        screen = PayloadDetailScreen(app, store, payload)
        app.push(screen)
        screen._launch(False, {"iface": "wlan0"})
        assert app.screen.title == "Blocked by scope"
    finally:
        app.shutdown()


def test_payload_manifest_args_must_be_objects():
    from cinder.payloads.store import validate_manifest
    problems = validate_manifest({
        "id": "bad-args", "name": "Bad args", "version": "1.0.0",
        "description": "x", "risk": "passive", "args": ["not-a-dict"],
    })
    assert any("must be an object" in problem for problem in problems)


def test_network_http_rejects_scheme_and_option_injection():
    from cinder.screens.network import NetworkScreen
    app = App(sim=True, data_dir=Path("/tmp/opencode/net-test"))
    try:
        screen = NetworkScreen(app)
        calls = []
        screen.app.require_active = lambda *a, **k: calls.append(a) or True
        screen._http("file:///etc/passwd")
        screen._http("-o/tmp/x")
        screen._http("ftp://example.com/")
        assert calls == []
        screen._http("https://example.com/path")
        assert calls and calls[0][0] == "example.com"
    finally:
        app.shutdown()


def test_mission_corrupt_timestamp_is_safe(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    root = tmp_path / "missions"
    root.mkdir(parents=True)
    (root / "mission.json").write_text(json.dumps({
        "name": "Overflow", "active": True, "started": 1e30,
        "stopped": 1e30, "notes": [{"ts": 1e30, "text": "note"}],
    }), encoding="utf-8")
    data = mission_report.load(paths)
    assert data["started"] == 0.0 and data["stopped"] == 0.0
    assert mission_report.format_timestamp(1e30, "%Y-%m-%d", "-") == "-"
    ctx = mission_report.build_context(paths)
    assert "Overflow" in mission_report._markdown(ctx)


def test_tracker_state_sanitises_malformed_fields(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    root = tmp_path / "trackers"
    root.mkdir(parents=True)
    (root / "state.json").write_text("[]", encoding="utf-8")
    monitor = tracker.TrackerMonitor(interval=10, seconds=3, paths=paths)
    assert monitor.devices == {}
    (root / "state.json").write_text(json.dumps({
        "known": None,
        "devices": [{
            "address": "aa:bb:cc:dd:ee:ff", "rssi": "bad", "hits": "x",
            "rssi_history": ["bad", 5], "service_uuids": [1, "uuid"],
            "first_seen": "bad", "last_seen": 1e30,
        }, "bad"],
    }), encoding="utf-8")
    monitor = tracker.TrackerMonitor(interval=10, seconds=3, paths=paths)
    row = monitor.devices["AA:BB:CC:DD:EE:FF"]
    assert row.rssi is None
    assert row.hits == 0
    assert row.rssi_history == [5]
    assert row.service_uuids == ["uuid"]
    assert monitor.status()["known"] == 0


def test_radio_preferred_rejects_non_object(tmp_path):
    (tmp_path / "radio.json").write_text("[]", encoding="utf-8")
    assert radio.load_preferred(tmp_path) == ""


def test_upload_queue_screen_tolerates_bad_added(tmp_path):
    from cinder.hardware import upload_queue
    from cinder.screens.upload_queue import UploadQueueScreen
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        upload_queue.save(app.paths, [{"file": "x.csv", "added": "bad"}])
        screen = UploadQueueScreen(app)
        screen.refresh()
        assert len(screen.all_items) == 1
    finally:
        app.shutdown()


def test_pet_restore_sanitises_corrupt_state():
    from cinder.hardware.pet import Pet
    pet = Pet()
    pet.restore_state({
        "goal_progress": {"hits": "x", "feeds": "3"},
        "journal": ["bad", {"at": "no", "category": 5},
                    {"at": 123.0, "category": "care"}],
        "unlocked_cosmetics": [1, "scarf", None],
        "completed_goals": ["hits", 4],
    })
    assert pet.goal_progress["hits"] == 0
    assert pet.goal_progress["feeds"] == 3
    assert pet.journal == [{"at": 123.0, "category": "care"}]
    assert pet.unlocked_cosmetics == ["scarf"]
    assert pet.completed_goals == ["hits"]


def test_theme_font_size_is_clamped():
    from cinder import theming
    assert theming.font_size(0, 10) == 1
    assert theming.font_size(-9, 10) == 1
    assert theming.font_size(10 ** 6, 10) == 200


def test_job_timer_is_cancelled_after_early_finish():
    from cinder.jobs import Job
    job = Job("quick", lambda _job: 7, timeout=600)
    job.start()
    deadline = time.monotonic() + 3
    while not job.done and time.monotonic() < deadline:
        time.sleep(0.01)
    assert job.done and job.result == 7
    assert job._watchdog is None


def test_verify_password_non_ascii_does_not_raise():
    from cinder.webui import hash_password, verify_password
    assert verify_password("é", "") is False
    assert verify_password("é", hash_password("secret")) is False
    assert verify_password("secret", hash_password("secret")) is True


def test_webui_rejects_foreign_host_and_sets_clickjack_headers(tmp_path):
    from cinder.webui import VirtualWebUI
    app = App(sim=True, data_dir=tmp_path / "data")
    app.settings.webui_passwordless = False
    ui = None
    try:
        app.push_initial()
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        ui.start()
        conn = http.client.HTTPConnection("127.0.0.1", ui.port, timeout=5)
        conn.putrequest("GET", "/", skip_host=True)
        conn.putheader("Host", "evil.example")
        conn.endheaders()
        response = conn.getresponse()
        assert response.status == 400
        response.read()
        conn.close()

        conn = http.client.HTTPConnection("127.0.0.1", ui.port, timeout=5)
        conn.request("GET", "/")
        response = conn.getresponse()
        assert response.status == 200
        assert response.getheader("X-Frame-Options") == "DENY"
        assert "frame-ancestors 'none'" in response.getheader(
            "Content-Security-Policy", "")
        response.read()
        conn.close()
    finally:
        if ui is not None:
            ui.stop()
        app.shutdown()


def test_corrupt_settings_fail_closed(tmp_path):
    paths = SimpleNamespace(settings=tmp_path / "settings.json")
    paths.settings.write_text("{not json", encoding="utf-8")
    settings = load_settings(paths)
    assert settings.webui_passwordless is False
    assert getattr(settings, "_corrupt", False) is True
    from cinder.webui import VirtualWebUI
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.settings.webui_passwordless = False
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        app.paths.settings.write_text("{not json", encoding="utf-8")
        ok, message = ui.save_web_settings({"privacy_blur": True})
        assert ok is False and "corrupt" in message
    finally:
        app.shutdown()


def test_diagnostics_redacts_space_and_key_found_secrets():
    text = (
        "# Wi-Fi Ops token AbCdEfGhIjKlMnOp\n"
        "+ token deadbeef\n"
        "+ key found: hunter2wifi\n"
        "args=\"{'passphrase': 'open sesame'}\"\n"
    )
    redacted = diagnostics.redact_text(text)
    for secret in ("AbCdEfGhIjKlMnOp", "deadbeef", "hunter2wifi", "open sesame"):
        assert secret not in redacted


def test_session_log_files_are_private(tmp_path):
    from cinder.logging import SessionLog
    log = SessionLog(tmp_path / "logs")
    try:
        assert stat.S_IMODE((tmp_path / "logs").stat().st_mode) == 0o700
        assert stat.S_IMODE(log.path.stat().st_mode) == 0o600
    finally:
        log.close()


def test_hub_api_forces_active_net_and_blocks_wrappers(monkeypatch):
    from cinder.payloads import cinder_api
    monkeypatch.setenv("CINDER_SCOPES", json.dumps(["net"]))
    monkeypatch.setenv("CINDER_DRY_RUN", "1")
    monkeypatch.setenv("CINDER_ALLOW_ACTIVE", "0")
    with pytest.raises(cinder_api.ActiveDenied):
        cinder_api.run(["curl", "--version"], active=False,
                       target="10.0.0.1")
    monkeypatch.setenv("CINDER_SCOPES", json.dumps(["fs"]))
    for argv in (["bash", "-lc", "echo x"],
                 ["env", "-S", "sh -lc 'echo x'"]):
        with pytest.raises(cinder_api.ScopeError):
            cinder_api.run(argv)


def test_eap_kismet_release_radio_lease_on_fs_error(tmp_path, monkeypatch):
    from cinder.hardware import eap, kismet
    blocker = tmp_path / "blocked"
    blocker.write_text("not a dir", encoding="utf-8")
    paths = SimpleNamespace(data=blocker)

    class Job:
        def __init__(self):
            self.lines = []
            self.cancel_event = threading.Event()

        def log(self, line):
            self.lines.append(str(line))

        def progress(self, *_args):
            pass

    monkeypatch.setattr(eap, "tool", lambda name: "/bin/true")
    with pytest.raises(OSError):
        eap.run(paths, "wlan0", "Test", 1, 5, Job())
    assert radio.busy() == ""
    monkeypatch.setattr(kismet, "tool", lambda name: "/bin/true")
    with pytest.raises(OSError):
        kismet.run(paths, "wlan0", 5, Job())
    assert radio.busy() == ""


def test_zerodesk_new_qr_does_not_follow_symlink(tmp_path, monkeypatch):
    victim = tmp_path / "victim"
    victim.write_text("original\n", encoding="utf-8")
    qr = tmp_path / "zerodesk-qr"
    qr.symlink_to(victim)
    monkeypatch.setattr(zerodesk, "qr_path", lambda: qr)
    monkeypatch.setattr(zerodesk, "_device_user",
                        lambda: ("", os.getuid(), os.getgid()))
    url, expires = zerodesk.new_qr()
    assert url.startswith("http://") and expires > 0
    assert victim.read_text(encoding="utf-8") == "original\n"
    assert qr.is_file() and not qr.is_symlink()
    assert stat.S_IMODE(qr.stat().st_mode) == 0o600


def test_peopleradar_calibration_non_object_does_not_crash(tmp_path):
    from cinder.hardware.peopleradar import PeopleRadar
    root = tmp_path / "peopleradar"
    root.mkdir(parents=True)
    (root / "calibration.json").write_text("[]", encoding="utf-8")
    radar = PeopleRadar(SimpleNamespace(data=tmp_path))
    assert radar.cal_points == []


def test_posture_pmf_bits_fallback_without_text_labels():
    def block(caps: str) -> str:
        return (
            "BSS 02:11:22:33:44:55(on wlan0)\n"
            "\tfreq: 2437\n"
            "\tsignal: -44.00 dBm\n"
            "\tSSID: Test\n"
            "\tRSN:\t * Version: 1\n"
            "\t\t * Group cipher: CCMP\n"
            "\t\t * Pairwise ciphers: CCMP\n"
            "\t\t * Authentication suites: PSK\n"
            f"\t\t * Capabilities: 16-PTKSA-RC {caps}\n"
        )
    optional = posture.parse_iw_scan_posture(block("(0x0040)"))[0]
    required = posture.parse_iw_scan_posture(block("(0x0080)"))[0]
    assert optional.pmf == "optional"
    assert required.pmf == "required"


def test_hashcat_parser_ignores_status_lines():
    lines = [
        "Status...........: Running",
        "Progress.........: 1024/10000 (10.24%)",
        "Session..........: hashcat",
        "Hardware.Mon.#1..: Temp: 55c",
        "WPA*01*abcdef0123:hunter2",
    ]
    assert cracking.parse_hashcat(lines) == "hunter2"
    assert cracking.parse_hashcat(lines[:4]) == ""


def test_compact_file_headerless_leaves_no_temp(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    root = tmp_path / "wardrive"
    root.mkdir(parents=True)
    target = root / "wardrive-20260101-000000.csv"
    target.write_text("", encoding="utf-8")
    ok, message = wardrive_tools.compact_file(paths, target.name)
    assert ok is False and "header" in message
    assert list(root.glob(".compact-*.csv")) == []


def test_badusb_teardown_removes_nested_gadget_tree(tmp_path, monkeypatch):
    from cinder.hardware import badusb
    gadget = tmp_path / "gadget"
    (gadget / "configs" / "c.1" / "strings" / "0x409").mkdir(parents=True)
    (gadget / "functions" / "hid.usb0").mkdir(parents=True)
    (gadget / "configs" / "c.1" / "strings" / "0x409" / "configuration"
     ).write_text("x", encoding="utf-8")
    (gadget / "functions" / "hid.usb0" / "report_desc").write_bytes(b"x")
    (gadget / "configs" / "c.1" / "hid.usb0").symlink_to(
        gadget / "functions" / "hid.usb0")
    monkeypatch.setattr(badusb, "GADGET_DIR", gadget)
    badusb.teardown_gadget()
    assert not gadget.exists()


def test_radio_monitor_and_recon_exclude_default_route(monkeypatch):
    rows = [{"name": "wlan0", "type": "managed", "usb": True,
             "monitor": True, "default": True, "driver": "x"}]
    monkeypatch.setattr(radio, "interface_rows", lambda: rows)
    monkeypatch.setattr(radio, "default_iface", lambda: "wlan0")
    assert radio.monitor_iface() == ""
    assert recon._usb_candidates() == []


def test_hits_target_filter_applies_to_cred_lines_and_empty_clients():
    lines = [
        "[cred] " + json.dumps({
            "user": "bob", "password": "pw", "client": "10.0.0.5"}),
        "[cred] " + json.dumps({
            "user": "eve", "password": "pw2", "client": ""}),
        "[dsniff] USER emptyclient",
        "[dsniff] PASS secret",
    ]
    result = hits_parse(lines, target="10.0.0.1")
    assert result.credentials == []
    all_rows = hits_parse(lines)
    assert {row.user for row in all_rows.credentials} == {
        "bob", "eve", "emptyclient"}


def hits_parse(lines, target=""):
    from cinder.hardware import hits
    return hits.parse(lines, target=target)


def test_webterm_close_does_not_signal_reaped_process(monkeypatch):
    from cinder.webterm import WebTerminal

    class Reaped:
        pid = 999999
        returncode = 0

        def poll(self):
            return 0

    calls = []
    monkeypatch.setattr(os, "killpg", lambda *a, **k: calls.append(a))
    term = WebTerminal()
    term.proc = Reaped()
    term.pgid = 999999
    term.fd = None
    term.reader = None
    term._close_locked()
    assert calls == []


def test_wardrive_split_temp_cleaned_if_curl_config_fails(tmp_path,
                                                         monkeypatch):
    from cinder.hardware import wardrive
    paths = SimpleNamespace(data=tmp_path)
    root = tmp_path / "wardrive"
    root.mkdir(parents=True)
    target = root / "wardrive-20260101-000000.csv"
    lines = ["WigleWifi-1.6,appRelease=CINDER\n",
             wardrive.CSV_HEADER + "\n"]
    lines += [
        f"aa:bb:cc:dd:ee:{i:02x},Test,[WPA2][ESS],2026-12-22 18:00:00,"
        "6,2437,-40,1.0,2.0,3.0,5.0,,,WIFI\n" for i in range(8)]
    target.write_text("".join(lines), encoding="utf-8")
    wardrive.save_credentials(paths, "name", "token")
    monkeypatch.setattr(wardrive, "tool", lambda name: "/usr/bin/curl")
    monkeypatch.setattr(wardrive, "WIGLE_MAX_BYTES", 200)
    monkeypatch.setattr(wardrive, "_curl_config",
                        lambda options: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        wardrive.upload(paths, target)
    assert list(root.glob("upload-part-*.csv")) == []
