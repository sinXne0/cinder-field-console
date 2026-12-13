"""Over-the-air update client: version compare, checksum and manifest checks."""

from __future__ import annotations

import hashlib
import io
import os
import tarfile
from pathlib import Path
from types import SimpleNamespace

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
    assert update.check("https://example.test/cinder", verify=False) == good

    for missing in ("version", "artifact", "sha256"):
        bad = dict(good)
        bad[missing] = ""
        monkeypatch.setattr(update, "_fetch_json", lambda url, timeout=10, b=bad: b)
        with pytest.raises(ValueError):
            update.check("https://example.test/cinder", verify=False)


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


def _tarball(path, files: dict[str, str]):
    with tarfile.open(path, "w:gz") as tar:
        for name, text in files.items():
            data = text.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return path


def test_apply_stages_and_swaps_without_stale_files(tmp_path):
    root = tmp_path / "cinder"
    (root / "cinder").mkdir(parents=True)
    (root / "cinder" / "version.py").write_text("old", encoding="utf-8")
    (root / "stale.txt").write_text("stale", encoding="utf-8")
    tarball = _tarball(tmp_path / "new.tar.gz", {
        "cinder/version.py": "new",
        "new.txt": "new",
    })

    backup = update.apply(tarball, root)

    assert (root / "cinder" / "version.py").read_text() == "new"
    assert (root / "new.txt").read_text() == "new"
    assert not (root / "stale.txt").exists()
    assert (backup / "cinder" / "version.py").read_text() == "old"
    assert (backup / "stale.txt").exists()
    assert not list(tmp_path.glob(".cinder-update-*"))


def test_apply_rejects_an_escaping_member_and_keeps_the_install(tmp_path):
    root = tmp_path / "cinder"
    root.mkdir()
    (root / "keep.txt").write_text("keep", encoding="utf-8")
    tarball = _tarball(tmp_path / "bad.tar.gz", {"../escape.txt": "bad"})

    with pytest.raises(ValueError, match="escapes target"):
        update.apply(tarball, root)

    assert (root / "keep.txt").read_text() == "keep"
    assert not (tmp_path / "escape.txt").exists()
    assert not list(tmp_path.glob(".cinder-update-*"))
    assert not list(tmp_path.glob("cinder-backup-*"))


def test_apply_rejects_an_escaping_symlink(tmp_path):
    root = tmp_path / "cinder"
    root.mkdir()
    (root / "keep.txt").write_text("keep", encoding="utf-8")
    tarball = tmp_path / "link.tar.gz"
    with tarfile.open(tarball, "w:gz") as tar:
        info = tarfile.TarInfo("cinder/escape")
        info.type = tarfile.SYMTYPE
        info.linkname = "../../etc/passwd"
        tar.addfile(info)

    with pytest.raises(ValueError, match="symlink escapes"):
        update.apply(tarball, root)

    assert (root / "keep.txt").read_text() == "keep"
    assert not list(tmp_path.glob(".cinder-update-*"))


def test_apply_requires_the_package_tree(tmp_path):
    root = tmp_path / "cinder"
    root.mkdir()
    (root / "keep.txt").write_text("keep", encoding="utf-8")
    tarball = _tarball(tmp_path / "wrong.tar.gz", {"README.md": "x"})

    with pytest.raises(ValueError, match="missing cinder/version.py"):
        update.apply(tarball, root)

    assert (root / "keep.txt").read_text() == "keep"
    assert not list(tmp_path.glob(".cinder-update-*"))


def test_download_rejects_an_oversized_artifact(monkeypatch, tmp_path):
    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(update.request, "urlopen",
                        lambda url, timeout=0: Response(b"x" * 100))
    monkeypatch.setattr(update, "MAX_ARTIFACT_BYTES", 10)
    dest = tmp_path / "downloads"

    with pytest.raises(ValueError, match="download limit"):
        update.download("https://example.test/feed",
                        "cinder-0.1.0-source.tar.gz", "a" * 64, dest)

    assert not list(dest.iterdir())


def test_manifest_rejects_an_oversized_document(monkeypatch):
    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(update.request, "urlopen",
                        lambda url, timeout=0: Response(b"{" + b"x" * 1_000_100))
    with pytest.raises(ValueError, match="too large"):
        update._fetch_json("https://example.test/version.json")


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
    assert not list(tmp_path.glob(".cinder-restore-*"))


def test_manifest_signature_verification(tmp_path):
    import subprocess

    key = tmp_path / "key.pem"
    pub = tmp_path / "pub.pem"
    data = tmp_path / "manifest.json"
    sig = tmp_path / "manifest.sig"
    data.write_bytes(b'{"version":"1.0.0"}')
    subprocess.run(["openssl", "genrsa", "-out", str(key), "2048"],
                   check=True, capture_output=True)
    subprocess.run(["openssl", "rsa", "-in", str(key), "-pubout",
                    "-out", str(pub)], check=True, capture_output=True)
    subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(key),
                    "-out", str(sig), str(data)], check=True,
                   capture_output=True)
    assert update.verify_manifest(data.read_bytes(), sig.read_bytes(), pub)
    assert not update.verify_manifest(data.read_bytes() + b" ", sig.read_bytes(), pub)


def test_normalise_tree_keeps_executables(tmp_path):
    script = tmp_path / "bin" / "claim-console"
    script.parent.mkdir()
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)
    data = tmp_path / "data.txt"
    data.write_text("x")
    data.chmod(0o644)
    update._normalise_tree(tmp_path)
    assert script.stat().st_mode & 0o111
    assert not data.stat().st_mode & 0o111
    assert data.stat().st_mode & 0o644


def test_download_dir_prefers_configured_ota_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(update, "DEFAULT_OTA_DIR", tmp_path / "ota")
    paths = SimpleNamespace(cache=tmp_path / "cache")
    chosen = update.download_dir(paths)
    assert chosen == tmp_path / "ota"
    assert chosen.is_dir()


def test_preflight_download_cleans_partials_and_checks_space(monkeypatch, tmp_path):
    (tmp_path / "cinder-0.1.0-source.tar.gz").write_bytes(b"x")
    (tmp_path / "old.part").write_bytes(b"partial")
    monkeypatch.setattr(update.shutil, "disk_usage",
                        lambda path: SimpleNamespace(free=200 * 1024 * 1024))
    ok, message = update.preflight_download(tmp_path)
    assert ok and "free" in message
    assert not (tmp_path / "old.part").exists()

    monkeypatch.setattr(update.shutil, "disk_usage",
                        lambda path: SimpleNamespace(free=1))
    ok, message = update.preflight_download(tmp_path)
    assert not ok and "not enough" in message


def test_preflight_apply_checks_expanded_size(monkeypatch, tmp_path):
    root = tmp_path / "cinder"
    root.mkdir()
    tarball = _tarball(tmp_path / "update.tar.gz", {"cinder/version.py": "x" * 50})
    monkeypatch.setattr(update.shutil, "disk_usage",
                        lambda path: SimpleNamespace(free=100 * 1024 * 1024))
    ok, message = update.preflight_apply(tarball, root)
    assert ok and "free" in message

    monkeypatch.setattr(update.shutil, "disk_usage",
                        lambda path: SimpleNamespace(free=1))
    ok, message = update.preflight_apply(tarball, root)
    assert not ok and "not enough" in message


def test_verify_install_rejects_and_accepts(tmp_path):
    root = tmp_path / "cinder"
    (root / "cinder").mkdir(parents=True)
    (root / "cinder" / "version.py").write_text(
        '__version__ = "9.9.9"\n', encoding="utf-8")
    (root / "cinder" / "__init__.py").write_text("", encoding="utf-8")
    ok, message = update.verify_install(root, compile_tree=False)
    assert ok and "imports" in message

    missing = tmp_path / "missing"
    missing.mkdir()
    ok, message = update.verify_install(missing, compile_tree=False)
    assert not ok and "missing" in message


def test_health_marker_round_trip(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    backup = tmp_path / "cinder-backup-20260101-000000"
    backup.mkdir()
    marker = update.write_health_marker(paths, backup, update.__version__)
    assert marker.is_file()
    assert update.pending_update(paths)["backup"] == str(backup)
    assert update.confirm_health(paths)
    assert update.pending_update(paths) is None

    update.write_health_marker(paths, backup, "0.0.0")
    assert not update.confirm_health(paths)
    assert update.pending_update(paths) is not None


def test_health_watchdog_rolls_back(tmp_path):
    import subprocess
    import sys

    root = tmp_path / "opt" / "cinder"
    root.mkdir(parents=True)
    (root / "version").write_text("new", encoding="utf-8")
    backup = tmp_path / "opt" / "cinder-backup-20260101-000000"
    backup.mkdir()
    (backup / "version").write_text("old", encoding="utf-8")
    state = tmp_path / "update-health.json"
    state.write_text('{"backup": "%s", "version": "9.9.9"}' % backup,
                     encoding="utf-8")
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
    assert result.returncode == 0, result.stderr
    assert (root / "version").read_text() == "old"
    assert not state.exists()
    assert not backup.exists()


def test_apply_keeps_only_the_newest_backup(tmp_path):
    root = tmp_path / "cinder"
    (root / "cinder").mkdir(parents=True)
    (root / "cinder" / "version.py").write_text("new", encoding="utf-8")
    for name in ("cinder-backup-20260101-000000",
                 "cinder-backup-20260102-000000"):
        old = tmp_path / name
        old.mkdir()
        (old / "old.txt").write_text(name, encoding="utf-8")
    tarball = _tarball(tmp_path / "update.tar.gz", {
        "cinder/version.py": "newer",
    })

    backup = update.apply(tarball, root)

    backups = sorted(tmp_path.glob("cinder-backup-*"))
    assert backups == [backup]
    assert backup.is_dir()
    assert (backup / "cinder" / "version.py").read_text() == "new"
    assert not (tmp_path / "cinder-backup-20260101-000000").exists()
    assert not (tmp_path / "cinder-backup-20260102-000000").exists()
