"""Cinder 0.80 tests: field flow, doctor, backups/vault, web parity, hub 2.0,
OTA channels, toolchain self-test/source build, crash recovery and UI golden
checks."""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import stat
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from cinder import __main__ as cinder_main
from cinder import crash, profiles, theme
from cinder.app import App
from cinder.config import Settings, load_settings, save_settings
from cinder.hardware import (
    backup,
    diagnostics,
    doctor,
    loot,
    mission_report,
    toolchain,
    update,
    vault,
)
from cinder.input.keys import KeyEvent
from cinder.jobs import Job
from cinder.payloads import hub
from cinder.payloads.store import load_grants, record_grant
from cinder.screens.base import ListScreen
from cinder.screens.dialogs import DialogScreen, OutputScreen
from cinder.screens.home import MODULES, HomeScreen, _make_screen
from cinder.screens.jobs import JobsScreen
from cinder.screens.payload_hub import HubEntryScreen
from cinder.screens.settings import SettingsScreen
from cinder.screens.system_screen import SystemScreen, UpdatesScreen
from cinder.webui import VirtualWebUI, _dashboard_html

# -- helpers ----------------------------------------------------------------

def _wait_job(app, predicate, timeout=6.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def _finish_screen_job(screen, timeout=6.0):
    deadline = time.monotonic() + timeout
    while screen.job is not None and not screen.job.done \
            and time.monotonic() < deadline:
        time.sleep(0.01)
    if screen.job is not None:
        screen.on_tick(time.monotonic())
        time.sleep(0.01)
        screen.on_tick(time.monotonic())


class _FakeJob(Job):
    def __init__(self, label="job"):
        super().__init__(label, lambda job: None)
        self.cancelled_flag = False

    def cancel(self):
        self.cancelled_flag = True
        self.cancelled = True


def _post_json(base, path, payload):
    request = urllib.request.Request(
        base + path, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    return urllib.request.urlopen(request, timeout=8)


def _post_bytes(base, path, data):
    request = urllib.request.Request(
        base + path, data=data, method="POST",
        headers={"Content-Type": "application/octet-stream"})
    return urllib.request.urlopen(request, timeout=8)


# -- field flow / profiles / mission / jobs ---------------------------------

def test_workspace_profiles_apply_and_settings_screen(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        assert app.settings.workspace_profile == "field"
        key, desc = profiles.apply(app.settings, "travel")
        assert key == "travel" and "Privacy" in desc
        assert app.settings.workspace_profile == "travel"
        assert app.settings.privacy_blur is True
        assert app.settings.privacy_hostnames is True
        assert app.settings.reduced_motion is True
        assert app.settings.wardrive_auto_upload is True
        save_settings(app.paths, app.settings)
        loaded = load_settings(app.paths)
        assert loaded.workspace_profile == "travel"
        raw = json.loads(app.paths.settings.read_text(encoding="utf-8"))
        raw["workspace_profile"] = "nonsense"
        app.paths.settings.write_text(json.dumps(raw), encoding="utf-8")
        assert load_settings(app.paths).workspace_profile == "field"

        screen = SettingsScreen(app)
        app.push(screen)
        labels = [row.label for row in screen.all_items]
        assert "Workspace profile" in labels
        item = next(row for row in screen.all_items
                    if row.label == "Workspace profile")
        assert "Travel" in item.detail
        screen.on_activate(item)
        assert app.settings.workspace_profile == "field"
        assert load_settings(app.paths).workspace_profile == "field"
        assert "workspace" in app.toast_text.lower()
    finally:
        app.shutdown()


def test_mission_report_workspace_export_and_screen(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        mission = mission_report.start(app.paths, "Site survey", "ACME-42")
        assert mission["active"] and mission["client"] == "ACME-42"
        mission_report.add_note(app.paths, "found token=supersecret999")
        mission_report.set_note(app.paths, "note password=hunter2 stays private")
        lootroot = loot.root(app.paths)
        (lootroot / "capture.txt").write_text("evidence", encoding="utf-8")
        ctx = mission_report.build_context(app.paths, app)
        assert ctx["version"]
        assert any(row["rel"] == "capture.txt" for row in ctx["loot"])
        assert ctx["loot"][0]["sha256"] == hashlib.sha256(
            b"evidence").hexdigest()
        assert "supersecret999" not in json.dumps(ctx)
        assert "hunter2" not in json.dumps(ctx)
        target, _message = mission_report.export_report(
            app.paths, app, log=app.log)
        assert target is not None and target.exists()
        assert target.parent == Path(app.paths.data) / "loot" / "reports"
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
        with zipfile.ZipFile(target) as archive:
            names = set(archive.namelist())
            assert {"report.md", "report.html", "manifest.json",
                    "timeline.json", "loot-index.json"} <= names
            text = archive.read("report.md").decode("utf-8")
            html = archive.read("report.html").decode("utf-8")
            for secret in ("supersecret999", "hunter2"):
                assert secret not in text and secret not in html
            assert "Site survey" in text
            assert "capture.txt" in text
        mission_report.stop(app.paths)
        stopped = mission_report.load(app.paths)
        assert stopped["active"] is False and stopped["stopped"] > 0

        screen = _make_screen(app, "missionreport")
        app.push(screen)
        labels = [row.label for row in screen.all_items]
        assert "Start new mission" in labels
        assert "Export report" in labels
        status = HomeScreen(app)._module_status("missionreport", "x")
        assert "Site survey" in status
        app.draw()
    finally:
        app.shutdown()


def test_jobs_centre_ctrl_j_cancel_and_detail(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        running = _FakeJob("Long job")
        running.progress_value = 0.42
        running.progress_text = "working"
        done = _FakeJob("Finished job")
        done.done = True
        done.lines = ["line one", "line two"]
        app.jobs = [running, done]
        assert app.handle_key(KeyEvent("j", ctrl=True)) is True
        assert isinstance(app.screen, JobsScreen)
        screen = app.screen
        assert "1 active" in screen.subtitle
        first = next(row for row in screen.all_items
                     if row.label == "Long job")
        assert "42%" in first.detail
        screen.on_activate(first)
        assert running.cancelled_flag is True
        finished = next(row for row in screen.all_items
                        if row.label == "Finished job")
        screen.on_activate(finished)
        assert isinstance(app.screen, ListScreen) or app.screen is not screen
        assert app.screen.title == "Finished job"
        app.draw()
    finally:
        app.shutdown()


# -- doctor / setup / caps ---------------------------------------------------

def test_doctor_checks_summary_and_screens(tmp_path, monkeypatch):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        rows = doctor.checks(app.paths, app)
        groups = {row["group"] for row in rows}
        assert {"System", "Radios", "Tools", "Uploads", "Services"} <= groups
        summary = doctor.summary(rows)
        assert summary["total"] == len(rows)
        assert summary["issues"] >= 0
        report = "\n".join(doctor.lines(rows))
        assert "# Cinder Doctor" in report

        screen = _make_screen(app, "doctor")
        app.push(screen)
        _finish_screen_job(screen)
        labels = [row.label for row in screen.all_items]
        assert "Diagnostics bundle" in labels
        assert "Run Setup wizard" in labels
        assert "Caps / HATs" in labels
        assert "Full report" in labels
        assert any(label.startswith("System: ") for label in labels)
        app.draw()

        fake = tmp_path / "diag.zip"
        fake.write_bytes(b"zip")
        monkeypatch.setattr(diagnostics, "collect", lambda *a, **k: fake)
        screen._diagnostics()
        out = app.screen
        assert isinstance(out, OutputScreen)
        _finish_screen_job(out)
        assert "diag.zip" in app.toast_text or "saved" in app.toast_text

        setup = _make_screen(app, "setup")
        app.push(setup)
        _finish_screen_job(setup)
        assert any(row.label.startswith("1.") for row in setup.all_items)
        assert any(row.label == "Finish" for row in setup.all_items)
        app.draw()
        caps = _make_screen(app, "caps")
        app.push(caps)
        assert any("Cinder Doctor" == row.label for row in caps.all_items)
        app.draw()
    finally:
        app.shutdown()


# -- backups / vault / licenses ----------------------------------------------

def test_config_backup_export_import_and_validation(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.settings.wardrive_retention_days = 9
        app.settings.webui_password_hash = "pbkdf2_sha256$secret"
        save_settings(app.paths, app.settings)
        target, count = backup.export_backup(app.paths)
        assert count >= 2 and target.exists()
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
        with zipfile.ZipFile(target) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            settings = json.loads(archive.read("settings.json"))
            assert manifest["product"] == "cinder"
            assert manifest["includes_secrets"] is False
            assert settings["webui_password_hash"] == ""
            assert settings["wardrive_retention_days"] == 9
            assert not any(name.startswith("secrets/") for name in archive.namelist())

        app.settings.wardrive_retention_days = 0
        app.settings.webui_password_hash = "keep-me"
        save_settings(app.paths, app.settings)
        ok, message = backup.import_backup(app.paths, target, app=app)
        assert ok is True and "restored" in message
        assert app.settings.wardrive_retention_days == 9
        # An empty password hash in the backup must not erase the live hash.
        assert app.settings.webui_password_hash == "keep-me"

        # Unsafe traversal member is refused before writing anything.
        evil = tmp_path / "evil.zip"
        with zipfile.ZipFile(evil, "w") as archive:
            archive.writestr("manifest.json", json.dumps(
                {"product": "cinder", "includes_secrets": False}))
            archive.writestr("../escape.txt", "bad")
        ok, message = backup.import_backup(app.paths, evil)
        assert ok is False and "unsafe path" in message
        assert not (tmp_path / "escape.txt").exists()

        wrong = tmp_path / "wrong.zip"
        with zipfile.ZipFile(wrong, "w") as archive:
            archive.writestr("manifest.json", json.dumps({"product": "other"}))
        ok, message = backup.import_backup(app.paths, wrong)
        assert ok is False and "not a Cinder" in message

        screen = _make_screen(app, "backup")
        app.push(screen)
        labels = [row.label for row in screen.all_items]
        assert "Export config backup" in labels
        assert target.name in labels
        app.draw()
    finally:
        app.shutdown()


def test_encrypted_vault_roundtrip_and_errors(tmp_path):
    if shutil.which("openssl") is None:
        pytest.skip("openssl is required")
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        assert vault.available() is True
        root = loot.root(app.paths)
        original = root / "capture.txt"
        original.write_text("vault evidence", encoding="utf-8")
        target, message = vault.lock_loot_file(app.paths, "capture.txt",
                                               "correct horse")
        assert target is not None and target.exists()
        assert not original.exists()
        entries = vault.entries(app.paths)
        assert len(entries) == 1 and entries[0]["name"] == "capture.txt"
        restored, message = vault.unlock_entry(
            app.paths, entries[0]["id"], "wrong pass")
        assert restored is None
        assert "wrong passphrase" in message or "decrypt" in message.lower()
        assert vault.entries(app.paths)  # failed unlock keeps the entry
        restored, message = vault.unlock_entry(
            app.paths, entries[0]["id"], "correct horse")
        assert restored == original and original.read_text() == "vault evidence"
        assert vault.entries(app.paths) == []
        bad, message = vault.lock_loot_file(app.paths, "../outside.txt", "x")
        assert bad is None and "inside loot" in message

        screen = _make_screen(app, "vault")
        app.push(screen)
        labels = [row.label for row in screen.all_items]
        assert "Lock a loot file" in labels
        assert "Vault status" in labels
        app.draw()
        lic = _make_screen(app, "licenses")
        app.push(lic)
        text = "\n".join(lic.lines)
        assert "Licenses / SBOM" in text and "MIT" in text
        app.draw()
    finally:
        app.shutdown()


# -- web parity --------------------------------------------------------------

def test_webui_settings_pwa_backup_diagnostics(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    ui = None
    try:
        app.push_initial()
        app.draw()
        ui = VirtualWebUI(app.paths, app, port=0, host="127.0.0.1")
        ui.start()
        base = f"http://127.0.0.1:{ui.port}"
        with urllib.request.urlopen(base + "/manifest.webmanifest", timeout=5) as reply:
            manifest = json.loads(reply.read())
            assert manifest["short_name"] == "CINDER"
        with urllib.request.urlopen(base + "/sw.js", timeout=5) as reply:
            assert b"caches.open" in reply.read()
        html = _dashboard_html(ui)
        for token in ("wsSave", "wsImport", "wsRetention", "wsCap",
                      "manifest.webmanifest", "EventSource", "serviceWorker"):
            assert token in html, token

        with urllib.request.urlopen(base + "/api/settings", timeout=5) as reply:
            body = json.loads(reply.read())
        assert body["workspace_profile"] == "field"
        assert body["wardrive_auto_upload"] is False
        response = _post_json(base, "/api/settings", {
            "wardrive_auto_upload": True,
            "wardrive_retention_days": 14,
            "wardrive_storage_cap_mb": 256,
            "privacy_blur": True,
            "privacy_hostnames": True,
            "reduced_motion": True,
            "show_clock": False,
            "workspace_profile": "travel",
        })
        body = json.loads(response.read())
        assert body["ok"] is True
        saved = load_settings(app.paths)
        assert saved.wardrive_auto_upload is True
        assert saved.wardrive_retention_days == 14
        assert saved.wardrive_storage_cap_mb == 256
        assert saved.privacy_blur and saved.reduced_motion
        assert saved.show_clock is False
        assert saved.workspace_profile == "travel"
        with pytest.raises(urllib.error.HTTPError) as exc:
            _post_json(base, "/api/settings",
                       {"wardrive_retention_days": "not-a-number"})
        assert exc.value.code == 400

        with urllib.request.urlopen(base + "/api/backup/export", timeout=8) as reply:
            assert "application/zip" in reply.headers["Content-Type"]
            exported = reply.read()
        with zipfile.ZipFile(io.BytesIO(exported)) as archive:
            assert "manifest.json" in archive.namelist()
            settings_json = json.loads(archive.read("settings.json"))
            assert settings_json["webui_password_hash"] == ""
            assert settings_json["wardrive_retention_days"] == 14
        app.settings.wardrive_retention_days = 0
        save_settings(app.paths, app.settings)
        response = _post_bytes(base, "/api/backup/import", exported)
        assert json.loads(response.read())["ok"] is True
        assert load_settings(app.paths).wardrive_retention_days == 14

        with urllib.request.urlopen(base + "/api/diagnostics/export", timeout=15) as reply:
            assert "application/zip" in reply.headers["Content-Type"]
            diag = reply.read()
        with zipfile.ZipFile(io.BytesIO(diag)) as archive:
            assert "manifest.json" in archive.namelist()

        payload = ui.events_payload()
        assert {"status", "nightrider", "upload", "files", "activity"} <= set(payload)
    finally:
        if ui is not None:
            ui.stop()
        app.shutdown()


# -- payload hub 2.0 ---------------------------------------------------------

def test_payload_hub_preflight_installed_display_and_uninstall(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        payload_id = "hub-demo"
        directory = Path(app.paths.payloads_user) / payload_id
        directory.mkdir(parents=True)
        manifest = {
            "id": payload_id, "name": "Hub Demo", "version": "1.0.0",
            "description": "demo", "risk": "passive", "scopes": ["net"],
            "entry": "main.py", "requires": [],
        }
        (directory / "manifest.json").write_text(json.dumps(manifest),
                                                 encoding="utf-8")
        (directory / "main.py").write_text("print('ok')\n", encoding="utf-8")
        (directory / hub.META_NAME).write_text(json.dumps({
            "hub": True, "id": payload_id, "version": "1.0.0",
            "scopes": ["net"],
        }), encoding="utf-8")
        record_grant(app.paths, payload_id, ["net"], "1.0.0", "a" * 64)
        assert payload_id in hub.installed(app.paths)
        assert payload_id in load_grants(app.paths)

        entry = {
            "id": payload_id, "name": "Hub Demo", "version": "1.2.0",
            "description": "demo", "risk": "passive", "scopes": ["net"],
            "requires": ["sh", "payload:already-missing-xyz"],
            "files": [], "changelog": "- faster\n- safer",
        }
        pre = hub.preflight(app.paths, entry)
        assert pre["ok"] is False
        assert pre["missing"] == ["already-missing-xyz"]
        assert hub.changelog_lines(entry) == ["- faster", "- safer"]
        assert hub.changelog_lines({"changelog": "one\ntwo"}) == ["one", "two"]
        assert hub.changelog_lines({}) == []

        screen = HubEntryScreen(app, entry, {"_sha256": "x"})
        app.push(screen)
        labels = [row.label for row in screen.all_items]
        assert "Uninstall" in labels and "Requirements" in labels
        assert "Changelog" in labels
        action = next(row for row in screen.all_items
                      if row.label == "Update")
        assert "installed v1.0.0" in action.detail
        assert "v1.2.0" in action.detail
        # Missing requirements block the install before any job starts.
        screen._install()
        dialog = app.screen
        assert isinstance(dialog, DialogScreen)
        assert dialog.title == "Missing requirements"
        app.back()

        uninstall = next(row for row in screen.all_items
                         if row.label == "Uninstall")
        screen.on_activate(uninstall)
        dialog = app.screen
        assert isinstance(dialog, DialogScreen)
        assert "Uninstall" in dialog.title or "Uninstall" in dialog.confirm_label
        dialog._confirm()
        _finish_screen_job(screen)
        assert not directory.exists()
        assert payload_id not in load_grants(app.paths)
        assert payload_id not in hub.installed(app.paths)
        assert "uninstalled" in app.toast_text

        # Local payloads without a hub marker are never uninstallable this way.
        local = Path(app.paths.payloads_user) / "local-only"
        local.mkdir(parents=True)
        (local / "manifest.json").write_text(json.dumps({
            "id": "local-only", "name": "Local", "version": "1.0.0",
            "risk": "passive", "entry": "main.py"}), encoding="utf-8")
        (local / "main.py").write_text("print('ok')\n", encoding="utf-8")
        ok, message = hub.uninstall(app.paths, "local-only")
        assert ok is False and "not a Hub" in message
        assert local.exists()
        ok, message = hub.uninstall(app.paths, "../escape")
        assert ok is False and "invalid payload id" in message
    finally:
        app.shutdown()


# -- OTA 0.80 ----------------------------------------------------------------

def test_ota_channels_notes_and_screen(tmp_path):
    assert update.manifest_filename("stable") == "version.json"
    assert update.manifest_filename("beta") == "version-beta.json"
    assert update.manifest_url("https://example.test/feed/", "beta").endswith(
        "/version-beta.json")
    lines = "\n".join(update.release_notes_lines({
        "version": "0.90.0", "artifact": "cinder-0.90.0-source.tar.gz",
        "sha256": "a" * 64, "channel": "beta", "published": "2026-12-25",
        "notes": "- one\n- two"}))
    assert "CINDER 0.90.0" in lines and "channel    beta" in lines
    assert "- one" in lines and "- two" in lines
    empty = "\n".join(update.release_notes_lines({"version": "1.0.0"}))
    assert "No release notes" in empty

    root = tmp_path / "install"
    (root / "cinder").mkdir(parents=True)
    (root / "cinder" / "version.py").write_text(
        '__version__ = "0.79.0"\n', encoding="utf-8")
    assert update.installed_version(root) == "0.79.0"
    assert update.backup_info(root)["version"] == "0.79.0"
    assert update.installed_version(tmp_path / "missing") == ""

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = UpdatesScreen(app)
        app.push(screen)
        labels = [row.label for row in screen.all_items]
        assert "Release channel" in labels
        assert "Apply on charger" in labels
        channel = next(row for row in screen.all_items
                       if row.label == "Release channel")
        assert "stable" in channel.detail
        screen.on_activate(channel)
        assert app.settings.ota_channel == "beta"
        assert load_settings(app.paths).ota_channel == "beta"
        assert any("beta" in row.detail for row in screen.all_items
                   if row.label == "Release channel")
        screen.latest = {"version": "0.90.0", "notes": "- fixes",
                         "artifact": "a.tar.gz", "sha256": "b" * 64}
        screen._build()
        notes = next(row for row in screen.all_items
                     if row.label == "Release notes")
        screen.on_activate(notes)
        assert app.screen.title == "Release notes"
        assert any("fixes" in line for line in app.screen.lines)
        app.back()
        auto = next(row for row in screen.all_items
                    if row.label == "Apply on charger")
        screen.on_activate(auto)
        assert isinstance(app.screen, DialogScreen)
        assert app.settings.ota_apply_on_charge is False
        app.screen._confirm()
        assert app.settings.ota_apply_on_charge is True
        assert load_settings(app.paths).ota_apply_on_charge is True
        screen.on_activate(next(row for row in screen.all_items
                                if row.label == "Apply on charger"))
        assert app.settings.ota_apply_on_charge is False
        app.draw()
    finally:
        app.shutdown()


def test_ota_auto_apply_flow_rate_limit_and_rollback(tmp_path, monkeypatch):

    class Log:
        def __init__(self):
            self.events = []

        def event(self, kind, message, **fields):
            self.events.append((kind, message, fields))

    data = tmp_path / "data"
    data.mkdir()
    paths = SimpleNamespace(data=data)
    settings = Settings(update_url="https://example.test/feed",
                        ota_channel="beta")
    assert update.auto_apply_if_ready(paths, settings) == "disabled"

    settings.ota_apply_on_charge = True
    assert update.auto_apply_if_ready(
        paths, settings, charger=lambda: False, online=lambda: True,
        now=1000.0) == "not charging"
    assert update.auto_apply_if_ready(
        paths, settings, charger=lambda: True, online=lambda: False,
        now=1000.0) == "offline"

    calls = []
    artifact_sha = __import__("hashlib").sha256(b"tar").hexdigest()
    monkeypatch.setattr(update, "check", lambda base, channel="stable": (
        calls.append((base, channel)) or {
            "version": "9.9.9", "artifact": "cinder-9.9.9-source.tar.gz",
            "sha256": artifact_sha, "notes": "- big"}))
    monkeypatch.setattr(update, "preflight_download", lambda dest: (True, "ok"))
    monkeypatch.setattr(update, "download_dir", lambda p: tmp_path / "dl")

    def fake_download(base, artifact, sha, dest, timeout=300):
        dest.mkdir(parents=True, exist_ok=True)
        target = dest / artifact
        target.write_bytes(b"tar")
        return target

    monkeypatch.setattr(update, "download", fake_download)
    monkeypatch.setattr(update, "preflight_apply", lambda tarball, root: (True, "ok"))
    backup_dir = tmp_path / "cinder-backup-test"
    backup_dir.mkdir()
    (backup_dir / "cinder").mkdir()
    (backup_dir / "cinder" / "version.py").write_text(
        '__version__ = "0.79.0"\n', encoding="utf-8")
    monkeypatch.setattr(update, "apply", lambda tarball, root: backup_dir)
    monkeypatch.setattr(update, "verify_install", lambda root: (True, "ok"))
    monkeypatch.setattr(update, "post_apply", lambda root: ["installed"])
    monkeypatch.setattr(update, "restore",
                        lambda backup, root: calls.append(("restore", backup.name)))
    log = Log()
    result = update.auto_apply_if_ready(
        paths, settings, root=tmp_path / "root", log=log,
        charger=lambda: True, online=lambda: True, now=1000.0)
    assert result == "staged 9.9.9"
    assert calls[0] == ("https://example.test/feed", "beta")
    assert (data / "update-auto.json").is_file()
    state = json.loads((data / "update-auto.json").read_text())
    assert state["offered"] == "9.9.9" and state["last_check"] == 1000.0
    assert any(kind == "update" and message == "auto-apply" and fields.get("ok")
               for kind, message, fields in log.events)
    # Rate limit: same timestamp returns without another network check.
    count = len(calls)
    assert update.auto_apply_if_ready(
        paths, settings, charger=lambda: True, online=lambda: True,
        now=1000.0) == "recently checked"
    assert len(calls) == count

    # Failed verification restores the backup automatically.
    data2 = tmp_path / "data2"
    data2.mkdir()
    paths2 = SimpleNamespace(data=data2)
    monkeypatch.setattr(update, "verify_install", lambda root: (False, "broken"))
    log2 = Log()
    result = update.auto_apply_if_ready(
        paths2, settings, root=tmp_path / "root", log=log2,
        charger=lambda: True, online=lambda: True, now=2000.0)
    assert result.startswith("failed:") and "rolled back" in result
    assert ("restore", backup_dir.name) in calls
    assert data2.joinpath("update-auto.json").is_file()
    state2 = json.loads((data2 / "update-auto.json").read_text())
    assert state2["result"] == "failed"


# -- toolchain ---------------------------------------------------------------

def test_toolchain_selftest_and_source_build(tmp_path, monkeypatch):
    monkeypatch.setattr(toolchain, "tool",
                        lambda name: "/usr/bin/hashcat" if name == "hashcat" else None)
    monkeypatch.setattr(toolchain, "run",
                        lambda argv, timeout=8: (0, "hashcat v8.1.0", ""))
    ok, lines = toolchain.selftest("hashcat")
    assert ok is True and any("passed" in line for line in lines)
    assert "8.1.0" in "\n".join(lines)

    monkeypatch.setattr(toolchain, "run",
                        lambda argv, timeout=8: (0, "v7.1.2", ""))
    ok, lines = toolchain.selftest("hashcat")
    assert ok is False and any("below the required" in line for line in lines)

    monkeypatch.setattr(toolchain, "run",
                        lambda argv, timeout=8: (1, "", ""))
    ok, lines = toolchain.selftest("hashcat")
    assert ok is False
    monkeypatch.setattr(toolchain, "tool", lambda name: None)
    ok, lines = toolchain.selftest("hashcat")
    assert ok is False and any("not installed" in line for line in lines)
    ok, lines = toolchain.selftest("unknown-tool")
    assert ok is False

    assert "hashcat" in toolchain.SOURCE_RECIPES
    helper = "\n".join(toolchain.source_recipes_lines())
    assert "Source-build helper" in helper and "hashcat" in helper
    recipe = "\n".join(toolchain.source_recipe_lines("rtl_433"))
    assert "github.com/merbanan/rtl_433" in recipe and "cmake" in recipe
    assert "No source recipe" in "\n".join(
        toolchain.source_recipe_lines("nope"))

    monkeypatch.setattr(toolchain, "tool", lambda name: "/usr/bin/" + name)
    calls = []

    def runner(job, argv, cwd):
        calls.append(list(argv))
        job.log("$ " + " ".join(argv))
        job.progress(0.5, "step")
        return 0

    job = Job("source", lambda j: None)
    rc = toolchain.run_source_build(job, "hashcat",
                                    work_dir=tmp_path / "src", runner=runner)
    assert rc == 0
    assert calls[0][:2] == ["apt-get", "update"]
    assert calls[1][:4] == ["apt-get", "install", "-y", "--no-install-recommends"]
    assert calls[2][:3] == ["git", "clone", "--depth"]
    assert "https://github.com/hashcat/hashcat.git" in calls[2]
    assert calls[-1] == ["make", "install"]
    assert any("source build complete" in line for line in job.lines)
    assert toolchain.run_source_build(job, "nope", runner=runner) == 2

    # Screen: selecting a tool exposes the self-test/source keys and helper.
    app = App(sim=True, data_dir=tmp_path / "appdata")
    try:
        from cinder.screens.toolchain import ToolchainScreen
        screen = ToolchainScreen(app)
        app.push(screen)
        labels = [row.label for row in screen.all_items]
        assert "Source-build helper" in labels
        hint_keys = {key for key, _desc in screen.hints()}
        assert {"s", "b"} <= hint_keys
        app.draw()
    finally:
        app.shutdown()


# -- output diagnostics / crash recovery -------------------------------------

def test_output_screen_error_offers_diagnostics(tmp_path, monkeypatch):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        fake = tmp_path / "cinder-diagnostics-error.zip"
        fake.write_bytes(b"zip")
        calls = []

        def fake_collect(paths, app=None, log=None):
            calls.append((paths, app, log))
            return fake

        monkeypatch.setattr(diagnostics, "collect", fake_collect)
        app.replace_root(HomeScreen(app))
        screen = OutputScreen(app, "Broken job")
        app.push(screen)
        screen.set_lines(["!something failed"])
        screen.status = "error"
        assert any(key == "d" for key, _desc in screen.hints())
        assert screen.on_key(KeyEvent("d")) is True
        assert _wait_job(
            app, lambda: (app.drain_ui(),
                          calls and "saved" in app.toast_text)[1])
        assert calls and calls[0][1] is app
        assert "saved" in app.toast_text
        app.draw()
    finally:
        app.shutdown()


def test_crash_report_recovery_and_top_level_handler(tmp_path, monkeypatch, capsys):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        secret = "SUPERSECRET999"
        target = crash.write_crash_report(
            app.paths, RuntimeError("boom token=" + secret), app=app)
        assert target.is_file()
        assert target.parent == Path(app.paths.logs) / "crash"
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
        text = target.read_text(encoding="utf-8")
        assert "# CINDER crash report" in text
        assert secret not in text and "<redacted>" in text
        assert "# diagnostics bundle" in text
        reports = crash.crash_reports(app.paths)
        assert target in reports
        found = crash.check_recovery(app.paths, app.activity, app.log)
        assert found == target
        assert any(row.title == "Recovered from crash"
                   for row in app.activity.recent(20))
        assert crash.check_recovery(app.paths, app.activity, app.log) is None
    finally:
        app.shutdown()

    # Top-level main handler catches exceptions, writes a report and returns 1.
    def boom(self):
        raise RuntimeError("top-level token=" + secret)

    monkeypatch.setattr(cinder_main.App, "run", boom)
    code = cinder_main.main(["--sim", "--data-dir", str(tmp_path / "maindata")])
    assert code == 1
    err = capsys.readouterr().err
    assert "cinder: crashed: RuntimeError" in err
    assert "crash report saved" in err
    reports = list((tmp_path / "maindata" / "logs" / "crash").glob("crash-*.txt"))
    assert reports
    report_text = reports[0].read_text(encoding="utf-8")
    assert secret not in report_text
    assert "RuntimeError" in report_text


# -- design system / themes / budgets / release check ------------------------

def test_ui_components_daylight_theme_golden(tmp_path):
    from cinder.theming import load_theme
    from cinder.ui import components
    from cinder.ui.canvas import Canvas
    from cinder.ui.fonts import FontBook

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        theme.reset_palette()
        c = Canvas(FontBook(app.paths.app))
        c.reset()
        red = (200, 50, 40)
        green = (10, 200, 100)
        width = components.badge(c, 10, 10, "LIVE", red, filled=True)
        assert width > 10
        assert c.image.getpixel((12, 14)) == red
        components.status_badge(c, 10, 28, "verified")
        components.section_label(c, 10, 46, "Section", width=200)
        components.meter(c, 10, 60, 100, 0.5, green)
        assert c.image.getpixel((15, 62)) == green
        assert c.image.getpixel((90, 62)) == theme.PANEL
        components.key_value(c, 10, 74, "key", "value", max_w=120)

        names = {row.name for row in __import__(
            "cinder.theming", fromlist=["discover_themes"]).discover_themes(
                app.paths)}
        assert "cinder-daylight" in names
        daylight = load_theme(app.paths, "cinder-daylight")
        assert daylight.info.display_name == "Cinder Daylight"
        assert daylight.color("bg") == (238, 242, 234)
        assert daylight.color("accent") == (10, 120, 105)

        app.settings.theme = "cinder-daylight"
        app.reload_theme()
        assert app.theme is not None and app.theme.info.name == "cinder-daylight"
        assert theme.BG == (238, 242, 234)
        app.replace_root(HomeScreen(app))
        app.draw()
        daylight_frame = app.canvas.image.tobytes()

        app.settings.theme = "cinder-default"
        app.reload_theme()
        app.replace_root(HomeScreen(app))
        app.draw()
        assert app.canvas.image.tobytes() != daylight_frame
        assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
    finally:
        app.shutdown()
        theme.reset_palette()


def test_performance_draw_budget_and_system_search_wiring(tmp_path):
    from cinder.screens.search import SearchScreen

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        app.draw()
        started = time.perf_counter()
        for _ in range(20):
            app.draw()
        average = (time.perf_counter() - started) / 20.0
        assert average < 0.25, f"average home draw {average:.3f}s exceeds budget"

        keys = {row[0] for row in MODULES}
        assert {"missionreport", "doctor", "jobs", "vault",
                "licenses"} <= keys
        system = SystemScreen(app)
        app.push(system)
        labels = [row.label for row in system.all_items]
        for expected in ("Cinder Doctor", "Setup wizard", "Caps / HATs",
                         "Mission & Report", "Jobs centre", "Config backups",
                         "Encrypted vault", "Licenses / SBOM"):
            assert expected in labels
        app.back()
        palette = SearchScreen(app)
        palette.on_enter()
        palette.query = "doctor"
        palette._apply(keep=False)
        assert any(row.label == "Cinder Doctor"
                   for row in palette.all_items)
        palette.query = "vault"
        palette._apply(keep=False)
        assert any(row.label == "Encrypted vault"
                   for row in palette.all_items)

        docs = Path(__file__).resolve().parent.parent / "docs" / "performance.md"
        assert "Performance budgets" in docs.read_text(encoding="utf-8")
    finally:
        app.shutdown()


def test_check_release_script_metadata(tmp_path):
    import importlib.util

    script = Path(__file__).resolve().parent.parent / "tools" / "check-release.py"
    spec = importlib.util.spec_from_file_location("check_release", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    rows = module.check(Path(__file__).resolve().parent.parent)
    failed = [message for passed, message in rows if not passed]
    assert failed == []
    assert module.main(["--quiet"]) == 0

    # A mismatched temp tree fails validation.
    root = tmp_path / "bad"
    (root / "cinder").mkdir(parents=True)
    (root / "cinder" / "version.py").write_text(
        '__version__ = "1.2.3"\nBUILD_DATE = "not-a-date"\n', encoding="utf-8")
    (root / "pyproject.toml").write_text('version = "9.9.9"\n', encoding="utf-8")
    bad = {message: passed for passed, message in module.check(root)}
    assert any(not passed for passed in bad.values())
    assert module.main(["--root", str(root), "--quiet"]) == 1
