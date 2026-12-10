"""User-hosted sub-GHz pack catalog: load, verify, install and dedupe."""

from __future__ import annotations

import functools
import hashlib
import http.server
import json
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

import pytest

from cinder.app import App
from cinder.hardware import subghz, subghz_packs
from cinder.screens.subghz import SubGhzPacksScreen


_SUB = (
    "Filetype: Flipper SubGhz RAW File\n"
    "Version: 1\n"
    "Frequency: {freq}\n"
    "Preset: FuriHalSubGhzPresetOok650Async\n"
    "Protocol: RAW\n"
    "RAW_Data: 300 -9000 300 -300 300 -900 300 -300 300 -900 300 -900\n"
)


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        return


def _serve(directory: Path):
    handler = functools.partial(_Quiet, directory=str(directory))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/"


def _build_pack(directory: Path):
    archive = directory / "pack.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Sub-GHz/a.sub", _SUB.format(freq=315000000))
        zf.writestr("Sub-GHz/b.sub", _SUB.format(freq=433920000))
        zf.writestr("README.md", "ignored")
    data = archive.read_bytes()
    return {
        "name": "Test pack",
        "version": "1.0",
        "url": "pack.zip",
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
        "count": 2,
    }


def test_catalog_install_and_dedupe(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    server = None
    try:
        web = tmp_path / "web"
        web.mkdir()
        pack = _build_pack(web)
        (web / "packs.json").write_text(json.dumps({"packs": [pack]}))
        server, base = _serve(web)
        app.settings.subghz_pack_url = base + "packs.json"
        catalog = subghz_packs.load_catalog(app.settings)
        assert len(catalog["packs"]) == 1
        entry = catalog["packs"][0]
        assert entry["url"] == base + "pack.zip"
        result = subghz_packs.install_pack(entry, app.paths)
        assert result["imported"] == 2
        assert len(subghz.CaptureStore(app.paths).list()) == 2
        again = subghz_packs.install_pack(entry, app.paths)
        assert again["duplicate"] == 2
        assert len(subghz.CaptureStore(app.paths).list()) == 2
    finally:
        if server is not None:
            server.shutdown()
        app.shutdown()


def test_bad_hash_is_rejected(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    server = None
    try:
        web = tmp_path / "web"
        web.mkdir()
        pack = _build_pack(web)
        pack["sha256"] = "0" * 64
        (web / "packs.json").write_text(json.dumps({"packs": [pack]}))
        server, base = _serve(web)
        app.settings.subghz_pack_url = base + "packs.json"
        entry = subghz_packs.load_catalog(app.settings)["packs"][0]
        with pytest.raises(subghz_packs.PackError):
            subghz_packs.install_pack(entry, app.paths)
        assert subghz.CaptureStore(app.paths).list() == []
    finally:
        if server is not None:
            server.shutdown()
        app.shutdown()


def test_pack_screen_constructs(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.settings.subghz_pack_url = "https://example.invalid/packs.json"
        screen = SubGhzPacksScreen(app)
        app.push(screen)
        screen._on_catalog({"packs": [{
            "name": "My pack", "version": "1", "url": "https://x/p.zip",
            "sha256": "a" * 64, "size": 100, "count": 4, "note": "test",
        }]})
        labels = [item.label for item in screen.all_items]
        assert "My pack" in labels
        assert "Catalog URL" in labels
        app.draw()
    finally:
        app.shutdown()


def test_make_pack_tool(tmp_path):
    source = tmp_path / "src" / "Sub-GHz"
    source.mkdir(parents=True)
    (source / "a.sub").write_text(_SUB.format(freq=315000000))
    (source / "b.sub").write_text(_SUB.format(freq=433920000))
    output = tmp_path / "out.zip"
    catalog = tmp_path / "packs.json"
    tool = Path(__file__).resolve().parent.parent / "tools" / "make-subghz-pack.py"
    result = subprocess.run(
        [sys.executable, str(tool), str(source), "-o", str(output),
         "--name", "Tool pack", "--catalog", str(catalog)],
        capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    entry = json.loads(catalog.read_text())["packs"][0]
    assert entry["count"] == 2
    assert entry["sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
    with zipfile.ZipFile(output) as archive:
        names = archive.namelist()
    assert "a.sub" in names and "b.sub" in names


def test_payload_hub_exposes_subghz_packs(tmp_path):
    from cinder.screens.payload_hub import PayloadHubScreen

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.settings.subghz_pack_url = "https://example.invalid/packs.json"
        screen = PayloadHubScreen(app)
        screen._build()
        labels = [item.label for item in screen.all_items]
        assert "Sub-GHz packs" in labels
    finally:
        app.shutdown()


def test_default_catalog_url():
    class Settings:
        subghz_pack_url = ""

    assert subghz_packs.catalog_url(Settings()).endswith(
        "cinder-sub-gig/main/packs.json")
