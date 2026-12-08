"""ZillaScan payload: built-in fallback when the external CLI is absent."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_payload():
    path = ROOT / "payloads" / "zillascan" / "main.py"
    spec = importlib.util.spec_from_file_location("zillascan_main", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    import sys
    sys.path.insert(0, str(ROOT / "cinder" / "payloads"))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.pop(0)
    return module


def test_zillascan_manifest_has_no_external_requirement(tmp_path):
    from cinder.config import Paths
    from cinder.payloads.store import PayloadStore

    data = tmp_path / "data"
    paths = Paths(
        app=ROOT,
        payloads_builtin=ROOT / "payloads",
        data=data,
        payloads_user=data / "payloads",
        logs=tmp_path / "logs",
        cache=data / "cache",
        settings=data / "settings.json",
        scope=data / "scope.json",
    )
    payload = next(p for p in PayloadStore(paths).scan() if p.id == "zillascan")
    assert payload.valid
    assert payload.requires == []


def test_fallback_modes_select_local_tools():
    module = load_payload()
    assert module._host("https://example.com/path") == "example.com"
    assert module._host("10.0.0.5:8080") == "10.0.0.5"

    recon = {label: argv for label, argv, _timeout in
             module._fallback_commands("example.com", "recon")}
    assert recon["DNS"][:2] == ["dig", "+short"]
    assert recon["whois"][:2] == ["whois", "example.com"]
    assert recon["top ports"][0] == "nmap"

    discovery = {label: argv for label, argv, _timeout in
                 module._fallback_commands("192.168.1.0/24", "discovery")}
    assert discovery["host discovery"] == ["nmap", "-sn", "-T4", "192.168.1.0/24"]

    redteam = {label: argv for label, argv, _timeout in
               module._fallback_commands("example.com", "redteam")}
    assert redteam["services"][:3] == ["nmap", "-Pn", "-sV"]

    extinction = {label: argv for label, argv, _timeout in
                  module._fallback_commands("example.com", "extinction")}
    assert extinction["vulnerability templates"][0] == "nuclei"


def test_dry_run_works_without_the_cli(monkeypatch):
    module = load_payload()
    monkeypatch.setenv("CINDER_DRY_RUN", "1")
    monkeypatch.setenv("CINDER_ARGS",
                       '{"target": "example.com", "mode": "recon"}')
    monkeypatch.setattr(module.shutil, "which", lambda _name: None)

    lines: list[str] = []
    monkeypatch.setattr(module.api, "log", lines.append)
    assert module.main() == 0
    assert any("built-in recon" in line for line in lines)
