"""Signed Payload Hub catalog, install and scope tests."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from cinder.payloads import cinder_api, hub
from cinder.payloads.store import PayloadStore

CATALOG_URL = "https://example.test/hub/catalog.json"


class Paths:
    def __init__(self, root: Path):
        self.app = root
        self.data = root / "data"
        self.payloads_user = self.data / "payloads"
        self.payloads_builtin = root / "payloads"
        self.cache = self.data / "cache"
        self.data.mkdir(parents=True, exist_ok=True)
        self.payloads_user.mkdir(parents=True, exist_ok=True)
        self.payloads_builtin.mkdir(parents=True, exist_ok=True)
        self.cache.mkdir(parents=True, exist_ok=True)


@pytest.fixture
def paths(tmp_path):
    return Paths(tmp_path)


@pytest.fixture(scope="session")
def keypair(tmp_path_factory):
    if shutil.which("openssl") is None:
        pytest.skip("openssl is required")
    root = tmp_path_factory.mktemp("hub-keys")
    private = root / "private.pem"
    public = root / "public.pem"
    subprocess.run(["openssl", "genrsa", "-out", str(private), "2048"],
                   check=True, capture_output=True)
    subprocess.run(["openssl", "rsa", "-in", str(private), "-pubout",
                    "-out", str(public)], check=True, capture_output=True)
    return private, public


def sign(data: bytes, private: Path, workdir: Path) -> bytes:
    workdir.mkdir(parents=True, exist_ok=True)
    catalog = workdir / "catalog.json"
    signature = workdir / "catalog.json.sig"
    catalog.write_bytes(data)
    subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(private),
                    "-out", str(signature), str(catalog)],
                   check=True, capture_output=True)
    return signature.read_bytes()


def payload_entry(payload_id: str = "hub-demo", version: str = "1.0.0",
                  scopes: list[str] | None = None) -> tuple[dict, dict]:
    manifest = {
        "id": payload_id,
        "name": "Hub Demo",
        "version": version,
        "description": "signed demo",
        "risk": "passive",
        "category": "system",
        "targets": [],
        "entry": "main.py",
        "requires": [],
        "timeout": 30,
    }
    files = {
        "manifest.json": (json.dumps(manifest, indent=2) + "\n").encode(),
        "main.py": b'import cinder_api as api\napi.log("hub")\n',
    }
    base = f"https://example.test/hub/{payload_id}/{version}"
    rows = []
    for name, data in files.items():
        rows.append({
            "path": name,
            "url": f"{base}/{name}",
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
    entry = {
        "id": payload_id,
        "name": "Hub Demo",
        "version": version,
        "description": "signed demo",
        "risk": "passive",
        "category": "system",
        "targets": [],
        "requires": [],
        "timeout": 30,
        "entry": "main.py",
        "manifest": "manifest.json",
        "scopes": scopes or [],
        "files": rows,
    }
    return entry, files


def build_catalog(entry: dict) -> bytes:
    return json.dumps({"schema": 1, "payloads": [entry]}).encode()


def fetcher(files: dict[str, bytes], catalog: bytes, signature: bytes):
    mapping = dict(files)
    mapping[CATALOG_URL] = catalog
    mapping[CATALOG_URL + ".sig"] = signature
    for row in json.loads(catalog)["payloads"][0]["files"]:
        mapping[row["url"]] = files[row["path"]]

    def fetch(url: str, max_bytes: int = 0) -> bytes:
        if url not in mapping:
            raise hub.HubError(f"not found: {url}")
        data = mapping[url]
        if max_bytes and len(data) > max_bytes:
            raise hub.HubError("too large")
        return data

    return fetch


def test_validate_entry_rejects_traversal_and_bad_hash():
    entry, _files = payload_entry()
    entry["files"][0]["path"] = "../escape"
    entry["files"][1]["sha256"] = "not-a-hash"
    problems = hub.validate_entry(entry)
    assert any("unsafe file path" in problem for problem in problems)
    assert any("bad sha256" in problem for problem in problems)


def test_parse_catalog_requires_manifest_and_entry_files():
    entry, files = payload_entry()
    entry["files"] = [row for row in entry["files"]
                      if row["path"] != "main.py"]
    with pytest.raises(hub.HubError, match="entry file"):
        hub.parse_catalog(build_catalog(entry))


def test_signature_accepts_valid_and_rejects_tampered(keypair, tmp_path):
    private, public = keypair
    data = b'{"schema": 1, "payloads": []}'
    signature = sign(data, private, tmp_path)
    assert hub.verify_signature(data, signature, public) is True
    assert hub.verify_signature(data + b" ", signature, public) is False
    assert hub.verify_signature(data, b"junk", public) is False


def test_load_catalog_verifies_and_returns_entries(paths, keypair, tmp_path,
                                                  monkeypatch):
    private, public = keypair
    monkeypatch.setenv("CINDER_HUB_PUBKEY", str(public))
    entry, files = payload_entry(scopes=["net"])
    catalog = build_catalog(entry)
    signature = sign(catalog, private, tmp_path)
    settings = SimpleNamespace(payload_hub_url=CATALOG_URL)

    loaded = hub.load_catalog(paths, settings,
                              fetch=fetcher(files, catalog, signature))
    assert loaded["payloads"][0]["scopes"] == ["net"]
    assert loaded["_sha256"] == hashlib.sha256(catalog).hexdigest()
    assert loaded["_offline"] is False


def test_load_catalog_falls_back_to_bundled_copy(paths, keypair, tmp_path,
                                                  monkeypatch):
    private, public = keypair
    monkeypatch.setenv("CINDER_HUB_PUBKEY", str(public))
    entry, _files = payload_entry(scopes=["net"])
    catalog = build_catalog(entry)
    signature = sign(catalog, private, tmp_path)
    bundled = paths.app / "hub"
    bundled.mkdir()
    (bundled / "catalog.json").write_bytes(catalog)
    (bundled / "catalog.json.sig").write_bytes(signature)
    settings = SimpleNamespace(payload_hub_url=CATALOG_URL)

    def offline(*_args, **_kwargs):
        raise hub.HubError("offline")

    loaded = hub.load_catalog(paths, settings, fetch=offline)
    assert loaded["_offline"] is True
    assert loaded["payloads"][0]["id"] == "hub-demo"


def test_install_writes_files_meta_and_is_seen_by_store(paths, keypair,
                                                        tmp_path, monkeypatch):
    private, public = keypair
    monkeypatch.setenv("CINDER_HUB_PUBKEY", str(public))
    entry, files = payload_entry(scopes=["radio", "fs"])
    catalog = build_catalog(entry)
    signature = sign(catalog, private, tmp_path)

    ok, message = hub.install(paths, entry, hub.catalog_digest(catalog),
                              fetch=fetcher(files, catalog, signature))
    assert ok is True
    assert message == "installed hub-demo 1.0.0"

    installed_dir = paths.payloads_user / "hub-demo"
    assert (installed_dir / "main.py").read_bytes() == files["main.py"]
    meta = json.loads((installed_dir / "hub-meta.json").read_text())
    assert meta["scopes"] == ["radio", "fs"]

    payloads = PayloadStore(paths).scan()
    assert len(payloads) == 1
    payload = payloads[0]
    assert payload.hub is True
    assert payload.scopes == ["radio", "fs"]
    assert payload.managed_scopes == ["radio", "fs"]
    assert payload.valid is True


def test_install_checksum_mismatch_keeps_existing_install(paths, keypair,
                                                          tmp_path,
                                                          monkeypatch):
    private, public = keypair
    monkeypatch.setenv("CINDER_HUB_PUBKEY", str(public))
    entry, files = payload_entry()
    catalog = build_catalog(entry)
    signature = sign(catalog, private, tmp_path)

    existing = paths.payloads_user / "hub-demo"
    existing.mkdir(parents=True)
    (existing / "main.py").write_text("old\n", encoding="utf-8")

    tampered = dict(files)
    tampered["main.py"] = bytes([files["main.py"][0] ^ 0xFF]) + files["main.py"][1:]
    ok, message = hub.install(paths, entry, hub.catalog_digest(catalog),
                              fetch=fetcher(tampered, catalog, signature))
    assert ok is False
    assert "checksum mismatch" in message
    assert (existing / "main.py").read_text(encoding="utf-8") == "old\n"
    assert not any(path.name.startswith("backup-")
                   for path in (paths.data / ".hub-staging").iterdir())


def test_install_refuses_when_manifest_disagrees_with_catalog(paths, keypair,
                                                              tmp_path,
                                                              monkeypatch):
    private, public = keypair
    monkeypatch.setenv("CINDER_HUB_PUBKEY", str(public))
    entry, files = payload_entry(version="2.0.0")
    catalog = build_catalog(entry)
    signature = sign(catalog, private, tmp_path)
    broken = dict(files)
    manifest = json.loads(broken["manifest.json"])
    manifest["version"] = "1.0.0"
    broken["manifest.json"] = (json.dumps(manifest) + "\n").encode()
    rows = []
    for row in entry["files"]:
        data = broken[row["path"]]
        rows.append({**row, "size": len(data),
                     "sha256": hashlib.sha256(data).hexdigest()})
    entry["files"] = rows

    ok, message = hub.install(paths, entry, hub.catalog_digest(catalog),
                              fetch=fetcher(broken, catalog, signature))
    assert ok is False
    assert "version does not match" in message
    assert not (paths.payloads_user / "hub-demo").exists()


def test_state_for_versions():
    entry = {"id": "demo", "version": "1.2.0"}
    assert hub.state_for(entry, {}) == "new"
    assert hub.state_for(entry, {"demo": {"version": "1.2.0"}}) == "installed"
    assert hub.state_for(entry, {"demo": {"version": "1.1.0"}}) == "update"
    assert hub.state_for(entry, {"demo": {"version": "2.0.0"}}) == "older"


def test_sdk_scope_gate_blocks_ungranted_helpers(monkeypatch, tmp_path):
    monkeypatch.setenv("CINDER_SCOPES", json.dumps(["radio"]))
    monkeypatch.setenv("CINDER_DATA_DIR", str(tmp_path))
    assert cinder_api.scopes() == ["radio"]
    assert cinder_api.hub_managed() is True
    cinder_api.require_scope_kind("radio")
    with pytest.raises(cinder_api.ScopeError, match="net"):
        cinder_api.require_scope_kind("net")
    with pytest.raises(cinder_api.ScopeError, match="fs"):
        cinder_api.write_text("note.txt", "hello")
    assert not (tmp_path / "note.txt").exists()


def test_sdk_without_scopes_is_unrestricted(monkeypatch, tmp_path):
    monkeypatch.delenv("CINDER_SCOPES", raising=False)
    monkeypatch.setenv("CINDER_DATA_DIR", str(tmp_path))
    assert cinder_api.hub_managed() is False
    cinder_api.require_scope_kind("net")
    cinder_api.write_text("note.txt", "hello")
    assert (tmp_path / "note.txt").read_text(encoding="utf-8") == "hello"


def test_shipped_catalog_signature_matches_bundled_key():
    catalog = Path(__file__).resolve().parent.parent / "hub" / "catalog.json"
    signature = catalog.with_name(catalog.name + ".sig")
    if not catalog.is_file() or not signature.is_file():
        pytest.skip("hub catalog not built")
    assert hub.verify_signature(catalog.read_bytes(), signature.read_bytes(),
                                hub.PUBLIC_KEY) is True
    parsed = hub.parse_catalog(catalog.read_bytes())
    assert parsed["schema"] == 1
    assert parsed["payloads"]
    for entry in parsed["payloads"]:
        assert entry["scopes"] == sorted(entry["scopes"])


def test_hub_scope_grant_cannot_be_widened(paths):
    payload_id = "scope-demo"
    directory = paths.payloads_user / payload_id
    directory.mkdir()
    manifest = {
        "id": payload_id, "name": "Scope demo", "version": "1.0.0",
        "description": "test", "risk": "passive", "scopes": ["net"],
        "entry": "main.py",
    }
    (directory / "manifest.json").write_text(json.dumps(manifest))
    (directory / "main.py").write_text("print('ok')\n")
    (directory / "hub-meta.json").write_text(json.dumps(
        {"hub": True, "id": payload_id, "scopes": ["net"]}))
    from cinder.payloads.store import record_grant
    record_grant(paths, payload_id, ["net"], "1.0.0", "a" * 64)

    payload = PayloadStore(paths).scan()[0]
    assert payload.scopes == ["net"]
    assert payload.hub is True
    assert payload.managed_scopes == ["net"]

    # A payload editing its own manifest cannot widen the grant.
    manifest["scopes"] = ["net", "fs", "radio"]
    (directory / "manifest.json").write_text(json.dumps(manifest))
    payload = PayloadStore(paths).scan()[0]
    assert payload.scopes == ["net"]
    assert payload.managed_scopes == ["net"]

    # Removing the marker does not turn it into an unrestricted local payload.
    (directory / "hub-meta.json").unlink()
    payload = PayloadStore(paths).scan()[0]
    assert payload.hub is True
    assert payload.scopes == ["net"]
    assert payload.managed_scopes == ["net"]


def test_hub_install_callback_logs_without_crashing(tmp_path):
    from cinder.app import App
    from cinder.screens.payload_hub import HubEntryScreen

    entry, _files = payload_entry()
    app = App(sim=True, data_dir=tmp_path / "data")
    events = []

    def event(kind, message, **fields):
        events.append((kind, message, fields))

    app.log.event = event
    try:
        screen = HubEntryScreen(app, entry, {"_sha256": "x"})
        screen._installed((True, "installed ok"))
        assert events[-1][0] == "payload"
        assert events[-1][1] == "hub-install"
        assert events[-1][2]["detail"] == "installed ok"
        assert events[-1][2]["ok"] is True
    finally:
        app.shutdown()
