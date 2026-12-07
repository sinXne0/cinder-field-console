"""Payload runner: dry-run, isolation and limits on the host."""

from __future__ import annotations

import json
from pathlib import Path

from cinder.config import Paths, Settings
from cinder.jobs import Job
from cinder.payloads import runner as runner_module
from cinder.payloads.runner import PayloadRunner
from cinder.payloads.store import PayloadStore

ROOT = Path(__file__).resolve().parent.parent


def make_paths(tmp_path: Path) -> Paths:
    data = tmp_path / "data"
    logs = tmp_path / "logs"
    paths = Paths(
        app=ROOT,
        payloads_builtin=ROOT / "payloads",
        data=data,
        payloads_user=data / "payloads",
        logs=logs,
        cache=data / "cache",
        settings=data / "settings.json",
        scope=data / "scope.json",
    )
    paths.ensure()
    return paths


def builtin(paths: Paths, payload_id: str):
    return next(p for p in PayloadStore(paths).scan() if p.id == payload_id)


def test_selftest_payload_passes(tmp_path):
    paths = make_paths(tmp_path)
    payload = builtin(paths, "payload-selftest")
    job = Job("selftest", lambda j: None)
    code = PayloadRunner(paths, Settings()).run(payload, job, dry_run=True)
    text = "\n".join(job.lines)
    assert code == 0, text
    assert "dry-run: True" in text
    assert "active guard fired as expected" in text
    assert (paths.data / "payload-data" / payload.id / "selftest.txt").exists()


def test_active_payload_dry_run_denies_network(tmp_path):
    paths = make_paths(tmp_path)
    payload = builtin(paths, "tls-expiry")
    job = Job("tls", lambda j: None)
    code = PayloadRunner(paths, Settings()).run(payload, job, dry_run=True,
                                                 args={"host": "example.com"})
    text = "\n".join(job.lines)
    assert code == 3, text
    assert "dry-run" in text.lower()


def test_active_payload_requires_confirmation(tmp_path):
    paths = make_paths(tmp_path)
    payload = builtin(paths, "tls-expiry")
    job = Job("tls", lambda j: None)
    code = PayloadRunner(paths, Settings()).run(payload, job, dry_run=False,
                                                 allow_active=False)
    assert code == 4
    assert "not confirmed" in "\n".join(job.lines)


def test_target_context_reaches_payload(tmp_path):
    paths = make_paths(tmp_path)
    payload = builtin(paths, "wifi-target-report")
    job = Job("target", lambda j: None)
    target = {
        "kind": "wifi",
        "ssid": "FIELD-LAB",
        "bssid": "02:11:22:33:44:55",
        "channel": "6",
        "security": "WPA2",
    }
    code = PayloadRunner(paths, Settings()).run(payload, job, dry_run=True,
                                                 target=target)
    assert code == 0, "\n".join(job.lines)
    saved = paths.data / "payload-data" / payload.id / "wifi-target.json"
    assert json.loads(saved.read_text()) == target


def test_payload_pythonpath_does_not_shadow_stdlib(tmp_path):
    paths = make_paths(tmp_path)
    directory = paths.payloads_user / "stdlib-logging"
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text(json.dumps({
        "id": "stdlib-logging",
        "name": "stdlib logging",
        "version": "1.0.0",
        "description": "regression: logging must be the stdlib module",
        "category": "system",
        "risk": "passive",
    }), encoding="utf-8")
    (directory / "main.py").write_text(
        "import logging\n"
        "print('logger', logging.getLogger('payload').name)\n",
        encoding="utf-8",
    )
    payload = next(p for p in PayloadStore(paths).scan() if p.id == "stdlib-logging")
    job = Job("stdlib", lambda j: None)
    code = PayloadRunner(paths, Settings()).run(payload, job)
    text = "\n".join(job.lines)
    assert code == 0, text
    assert "logger payload" in text


def test_missing_entry_is_reported(tmp_path):
    paths = make_paths(tmp_path)
    payload = builtin(paths, "system-report")
    payload.path = tmp_path / "gone"
    job = Job("missing", lambda j: None)
    code = PayloadRunner(paths, Settings()).run(payload, job, dry_run=True)
    assert code == 2
    assert "not found" in "\n".join(job.lines)


def test_payload_limits_prefer_prlimit(tmp_path, monkeypatch):
    runner = PayloadRunner(make_paths(tmp_path), Settings())

    monkeypatch.setattr(runner_module.shutil, "which", lambda name: None)
    assert runner._prlimit_argv() == []

    monkeypatch.setattr(runner_module.shutil, "which",
                        lambda name: "/usr/bin/prlimit")
    argv = runner._prlimit_argv()
    assert argv[0] == "/usr/bin/prlimit"
    assert any(arg.startswith("--as=") for arg in argv)
    assert "--cpu=300" in argv
    assert "--nofile=128" in argv
