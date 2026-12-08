"""Payload store, manifest and import tests."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from cinder.config import Paths
from cinder.payloads.store import ID_RE, PayloadStore

ROOT = Path(__file__).resolve().parent.parent


def make_paths(tmp_path: Path) -> Paths:
    data = tmp_path / "data"
    logs = tmp_path / "logs"
    return Paths(
        app=ROOT,
        payloads_builtin=ROOT / "payloads",
        data=data,
        payloads_user=data / "payloads",
        logs=logs,
        cache=data / "cache",
        settings=data / "settings.json",
        scope=data / "scope.json",
    )


def test_builtins_scan_and_validate(tmp_path):
    store = PayloadStore(make_paths(tmp_path))
    payloads = store.scan()
    ids = {p.id for p in payloads}
    assert {"system-report", "payload-selftest", "wifi-inventory"} <= ids
    for payload in payloads:
        assert not payload.manifest_error, payload.id
        assert not payload.error, payload.id
        assert payload.risk in ("passive", "active")


def test_create_and_delete(tmp_path):
    store = PayloadStore(make_paths(tmp_path))
    payload, slug = store.create("My Test Payload")
    assert payload is not None
    assert slug == "my-test-payload"
    assert ID_RE.match(payload.id)
    assert (payload.path / "manifest.json").exists()
    ok, message = store.delete(payload)
    assert ok, message
    assert not payload.path.exists()


def test_duplicate_create_is_rejected(tmp_path):
    store = PayloadStore(make_paths(tmp_path))
    store.create("Twice")
    payload, message = store.create("Twice")
    assert payload is None
    assert "already exists" in message


def test_builtin_is_read_only(tmp_path):
    store = PayloadStore(make_paths(tmp_path))
    builtin = next(p for p in store.scan() if p.builtin)
    assert store.save_source(builtin, "x") is False
    assert store.save_manifest(builtin, {})[0] is False
    assert store.delete(builtin)[0] is False


def test_import_zip_rejects_unsafe_path(tmp_path):
    src = tmp_path / "evil.zip"
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("evil/manifest.json", json.dumps({
            "id": "evil", "name": "Evil", "version": "1.0.0",
            "description": "x", "risk": "passive",
        }))
        zf.writestr("evil/../../etc/passwd", "nope")
    store = PayloadStore(make_paths(tmp_path))
    ok, _message = store.import_path(str(src))
    assert not ok
    assert not (tmp_path / "data" / "payloads" / "evil").exists()


def test_new_pager_payloads_are_valid(tmp_path):
    store = PayloadStore(make_paths(tmp_path))
    by_id = {p.id: p for p in store.scan()}
    for pid in ("gitgrep", "phonephreak", "iotjack", "mirrorcast",
                "pwrlvl9000", "ftkrack", "shard"):
        payload = by_id[pid]
        assert not payload.manifest_error, pid
        assert not payload.error, pid
        assert payload.category
        assert payload.args


def test_payloads_screen_groups_by_workflow(tmp_path):
    from cinder.app import App
    from cinder.screens.home import HomeScreen
    from cinder.screens.payloads import PayloadGroupScreen, PayloadsScreen

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        screen = PayloadsScreen(app)
        app.push(screen)
        labels = [item.label for item in screen.all_items]
        assert labels[0] == "Payload Hub"
        assert "BadUSB / Ducky scripts" in labels
        assert "Wireless" in labels
        assert "Recon / OSINT" in labels
        assert "IoT / Devices" in labels
        group = next(item for item in screen.all_items if item.label == "Recon / OSINT")
        assert group.detail.startswith("3 ")
        screen.on_activate(group)
        assert isinstance(app.screen, PayloadGroupScreen)
        names = [item.label for item in app.screen.all_items]
        assert "GITGREP" in names
        assert "PHONEPHREAK" in names
    finally:
        app.shutdown()


def test_import_valid_directory(tmp_path):
    src = tmp_path / "good"
    src.mkdir()
    (src / "manifest.json").write_text(json.dumps({
        "id": "good", "name": "Good", "version": "1.0.0",
        "description": "ok", "risk": "passive",
    }), encoding="utf-8")
    (src / "main.py").write_text("print('ok')\n", encoding="utf-8")
    store = PayloadStore(make_paths(tmp_path))
    ok, message = store.import_path(str(src))
    assert ok, message
    assert (tmp_path / "data" / "payloads" / "good" / "main.py").exists()


def test_remote_shell_active_payload_dry_run(tmp_path):
    from cinder.config import Settings
    from cinder.jobs import Job
    from cinder.payloads.runner import PayloadRunner

    paths = make_paths(tmp_path)
    store = PayloadStore(paths)
    payload = next(p for p in store.scan() if p.id == "remote-shell")
    assert payload.valid
    assert payload.risk == "active"
    assert {"host", "port", "shell"} <= {arg["name"] for arg in payload.args}

    runner = PayloadRunner(paths, Settings())
    job = Job("remote-shell dry run", lambda _job: None)
    code = runner.run(payload, job, dry_run=True,
                      args={"host": "10.0.0.2", "port": "4444",
                            "shell": "bash"})
    assert code == 0
    assert any("dry-run: would connect" in line for line in job.lines)

    blocked = Job("remote-shell unconfirmed", lambda _job: None)
    code = runner.run(payload, blocked, dry_run=False, allow_active=False,
                      args={"host": "10.0.0.2", "port": "4444",
                            "shell": "bash"})
    assert code == 4
    assert any("not confirmed" in line for line in blocked.lines)


def test_tool_search_includes_operator_local_bin(tmp_path, monkeypatch):
    from cinder.payloads import store as payload_store

    tool = tmp_path / "zillascan"
    tool.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setattr(payload_store, "TOOL_PATHS",
                        ("/usr/bin", "/bin", str(tmp_path)))

    assert payload_store.find_tool("zillascan") == str(tool)
    assert payload_store.find_tool("definitely-not-installed") is None
    assert str(tmp_path) in payload_store.tool_path().split(":")
    assert "/home/kali/.local/bin" not in payload_store.tool_path()


def test_payload_runner_env_includes_cache_and_tool_path(tmp_path, monkeypatch):
    import os
    import sys

    from cinder.config import Settings
    from cinder.jobs import Job
    from cinder.payloads import runner as runner_mod

    paths = make_paths(tmp_path)
    payload_dir = paths.payloads_user / "env-dump"
    payload_dir.mkdir(parents=True)
    (payload_dir / "manifest.json").write_text(json.dumps({
        "id": "env-dump", "name": "Env dump", "version": "1.0.0",
        "description": "print env", "risk": "passive", "entry": "main.py",
        "requires": [], "args": [],
    }), encoding="utf-8")
    (payload_dir / "main.py").write_text(
        "import os\n"
        "from pathlib import Path\n"
        "out = Path(os.environ['CINDER_DATA_DIR']) / 'env.txt'\n"
        "out.write_text(os.environ.get('CINDER_CACHE_DIR', '') + '\\n'"
        " + os.environ.get('PATH', ''))\n", encoding="utf-8")
    store = PayloadStore(paths)
    payload = next(p for p in store.scan() if p.id == "env-dump")

    expected_path = os.path.dirname(sys.executable) + ":/opt/test/bin"
    monkeypatch.setattr(runner_mod, "tool_path", lambda: expected_path)
    runner = runner_mod.PayloadRunner(paths, Settings())
    job = Job("env dump", lambda _job: None)
    assert runner.run(payload, job) == 0
    env_text = (paths.data / "payload-data" / "env-dump" / "env.txt").read_text(
        encoding="utf-8").splitlines()
    assert env_text[0] == str(paths.cache)
    assert env_text[1] == expected_path
