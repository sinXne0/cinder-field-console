"""Over-the-air update client: version compare, checksum and manifest checks."""

from __future__ import annotations

import hashlib
import os

import pytest

from cinder.config import Settings
from cinder.hardware import update


def test_default_feed_is_configured():
    assert Settings().update_url == "https://sinXne0.github.io/cinder-field-console"


def test_version_ordering():
    assert update._version_key("0.3.0") < update._version_key("0.4.0")
    assert update._version_key("0.3.0") < update._version_key("0.10.0")
    assert update._version_key("0.3.0") == update._version_key("0.3.0")
    assert update.newer("0.4.0", "0.3.0")
    assert not update.newer("0.3.0", "0.3.0")
    assert not update.newer("0.2.0", "0.3.0")


def test_verify_sha256(tmp_path):
    data = b"cinder update payload"
    path = tmp_path / "a.tar.gz"
    path.write_bytes(data)
    expected = hashlib.sha256(data).hexdigest()
    assert update.verify_sha256(path, expected)
    assert not update.verify_sha256(path, "0" * 64)
    assert update.verify_sha256(path, expected.upper())  # case-insensitive


def test_manifest_validation(monkeypatch):
    good = {"version": "0.4.0", "artifact": "cinder-0.4.0-source.tar.gz",
            "sha256": "a" * 64}
    monkeypatch.setattr(update, "_fetch_json", lambda url, timeout=10: good)
    assert update.check("https://example.test/cinder") == good

    for missing in ("version", "artifact", "sha256"):
        bad = dict(good)
        bad[missing] = ""
        monkeypatch.setattr(update, "_fetch_json", lambda url, timeout=10, b=bad: b)
        with pytest.raises(ValueError):
            update.check("https://example.test/cinder")


def test_download_rejects_path_in_artifact_name():
    with pytest.raises(ValueError):
        update.download("https://example.test/cinder", "../evil.tar.gz", "a" * 64, __import__("pathlib").Path("/tmp"))


def test_prune_downloads_keeps_newest(tmp_path):
    names = ["cinder-0.1.0-source.tar.gz", "cinder-0.2.0-source.tar.gz",
             "cinder-0.3.0-source.tar.gz"]
    for index, name in enumerate(names):
        path = tmp_path / name
        path.write_bytes(b"x")
        (tmp_path / (name + ".sha256")).write_text("x")
        path.touch()
        os.utime(path, (index, index))
    removed = update.prune_downloads(tmp_path, keep=2)
    assert len(removed) == 2
    assert not (tmp_path / names[0]).exists()
    assert (tmp_path / names[2]).exists()


def test_prune_backups_keeps_newest(tmp_path):
    root = tmp_path / "cinder"
    root.mkdir()
    names = ("cinder-backup-20260101-000000",
             "cinder-backup-20260102-000000",
             "cinder-backup-20260103-000000")
    for index, name in enumerate(names):
        path = tmp_path / name
        path.mkdir()
        # copytree preserves the source tree metadata, so a fresh backup can
        # look older than the install it replaces.  Names must decide.
        stamp = len(names) - index
        os.utime(path, (stamp, stamp))
    removed = update.prune_backups(root, keep=1)
    assert len(removed) == 2
    assert not (tmp_path / names[0]).exists()
    assert not (tmp_path / names[1]).exists()
    assert (tmp_path / names[2]).is_dir()
    assert update.latest_backup(root).name == names[2]


def test_restore_replaces_tree(tmp_path):
    root = tmp_path / "cinder"
    root.mkdir()
    (root / "version").write_text("new")
    backup = tmp_path / "cinder-backup-old"
    backup.mkdir()
    (backup / "version").write_text("old")
    update.restore(backup, root)
    assert (root / "version").read_text() == "old"
    assert not backup.exists()
