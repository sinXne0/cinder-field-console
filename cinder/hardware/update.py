"""Over-the-air update client.

CINDER updates itself from a small, self-hosted release feed: a JSON manifest
plus a source tarball and its SHA-256.  The client only ever *checks*, then
*downloads and verifies*, then *applies* — and only the first of those is
passive.  Nothing runs automatically: the operator confirms each step, the
download is checksum-verified before extraction, and the previous install is
backed up so a failed update can be rolled back.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import stat
import tarfile
import tempfile
import threading
import time
from pathlib import Path
from urllib import request

from ..version import __version__

MANIFEST_NAME = "version.json"
BETA_MANIFEST_NAME = "version-beta.json"
CHANNELS = ("stable", "beta")
AUTO_APPLY_INTERVAL = 6 * 3600
MAX_ARTIFACT_BYTES = 512 * 1024 * 1024
MAX_UPDATE_MEMBERS = 20_000
MAX_UPDATE_BYTES = 512 * 1024 * 1024
DEFAULT_OTA_DIR = Path("/var/tmp/cinder-ota")
MIN_DOWNLOAD_FREE = 96 * 1024 * 1024
MIN_APPLY_FREE = 32 * 1024 * 1024
#: Keep one previous install for rollback; older backups are removed after a
#: successful swap so long-lived devices do not fill the SD card.
KEEP_BACKUPS = 1


def _version_key(version: str) -> tuple[int, ...]:
    parts: list[int] = []
    for chunk in str(version).split("."):
        digits = "".join(c for c in chunk if c.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def _fetch_bytes(url: str, timeout: float = 10.0,
                 limit: int = 1_000_000) -> bytes:
    with request.urlopen(url, timeout=timeout) as resp:  # noqa: S310
        raw = resp.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("update manifest is too large")
    return raw


def _fetch_json(url: str, timeout: float = 10.0) -> dict:
    return json.loads(_fetch_bytes(url, timeout).decode("utf-8"))


def verify_manifest(data: bytes, signature: bytes, key_path=None) -> bool:
    """Verify the detached signature of a release manifest."""
    try:
        from ..payloads import hub
        return hub.verify_signature(data, signature, key_path)
    except Exception as exc:
        raise ValueError(f"update signature check failed: {exc}") from exc


def manifest_filename(channel: str = "stable") -> str:
    return BETA_MANIFEST_NAME if str(channel).lower() == "beta" else MANIFEST_NAME


def manifest_url(base_url: str, channel: str = "stable") -> str:
    return base_url.rstrip("/") + "/" + manifest_filename(channel)


def check(base_url: str, timeout: float = 10.0, verify: bool = True,
          channel: str = "stable") -> dict:
    """Fetch, authenticate and validate the release manifest.

    A signed release feed requires ``https://`` and a detached
    ``version.json.sig`` made by the bundled CINDER Hub key.  ``verify=False``
    is only for tests and local tooling.  ``channel="beta"`` selects
    ``version-beta.json`` from the same signed feed.
    """
    url = manifest_url(base_url, channel)
    if verify:
        if not str(base_url).startswith("https://"):
            raise ValueError("update feed must use https")
        data = _fetch_bytes(url, timeout)
        signature = _fetch_bytes(url + ".sig", timeout, limit=32 * 1024)
        if not verify_manifest(data, signature):
            raise ValueError("update manifest signature is invalid")
        manifest = json.loads(data.decode("utf-8"))
    else:
        manifest = _fetch_json(url, timeout)
    for field in ("version", "artifact", "sha256"):
        if field not in manifest or not manifest[field]:
            raise ValueError(f"update manifest missing field {field!r}")
    wanted = str(channel or "stable").lower()
    offered = manifest.get("channel")
    if offered is None:
        if verify:
            raise ValueError("update manifest missing field 'channel'")
    elif str(offered).lower() != wanted:
        raise ValueError(
            f"update manifest is for channel {offered!r}, not {wanted!r}")
    return manifest


def newer(manifest_version: str, current: str = __version__) -> bool:
    return _version_key(manifest_version) > _version_key(current)


def installed_version(root: Path) -> str:
    """Read the version string from an install or backup tree."""
    path = Path(root) / "cinder" / "version.py"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("__version__"):
            parts = line.split("=", 1)
            if len(parts) == 2:
                return parts[1].strip().strip("\"'")
    return ""


def backup_info(backup: Path) -> dict:
    backup = Path(backup)
    return {"name": backup.name, "path": str(backup),
            "version": installed_version(backup)}


def release_notes_lines(manifest: dict) -> list[str]:
    """Human-readable release notes for the Updates screen."""
    if not isinstance(manifest, dict):
        return ["# Release notes", "No manifest loaded."]
    version = manifest.get("version", "?")
    lines = [
        f"# CINDER {version}",
        f"channel    {manifest.get('channel', 'stable')}",
        f"artifact   {manifest.get('artifact', '-')}",
        f"sha256     {str(manifest.get('sha256', '-'))[:32]}",
    ]
    for key in ("build_date", "published", "date", "released"):
        if manifest.get(key):
            lines.append(f"{key:<10} {manifest[key]}")
            break
    lines.append("")
    notes = manifest.get("notes") or manifest.get("changelog") or ""
    if isinstance(notes, list):
        note_lines = [str(row) for row in notes]
    else:
        note_lines = str(notes).splitlines()
    if not note_lines or not any(line.strip() for line in note_lines):
        lines += ["No release notes supplied for this", "version.",
                  "The manifest still carries the signed", "artifact SHA-256."]
    else:
        lines += ["# notes", ""] + note_lines
    return lines


def verify_sha256(path: Path, expected: str) -> bool:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest().lower() == str(expected).strip().lower()


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _private_staging_dir(candidate: Path) -> bool:
    """Create/verify a staging directory owned by us and not writable by others."""
    try:
        if candidate.is_symlink():
            return False
        candidate.mkdir(parents=True, exist_ok=True, mode=0o700)
        st = candidate.lstat()
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            return False
        if st.st_uid != os.geteuid():
            return False
        try:
            os.chmod(candidate, 0o700)
        except OSError:
            pass
        st = candidate.lstat()
        if st.st_mode & 0o022:
            return False
        probe = candidate / ".cinder-write-test"
        probe.write_text("x", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def download_dir(paths) -> Path:
    """Return a private staging directory for verified update downloads."""
    candidates = [Path(DEFAULT_OTA_DIR), Path(paths.cache) / "updates"]
    data_dir = getattr(paths, "data", None)
    if data_dir:
        candidates.append(Path(data_dir) / "ota")
    for candidate in candidates:
        if _private_staging_dir(candidate):
            return candidate
    raise OSError("no private OTA staging directory is available")


def _human_bytes(value: int) -> str:
    value = max(0, int(value))
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{value} B"
        value /= 1024
    return f"{value} B"


_DOWNLOAD_LOCK = threading.RLock()


def clean_partials(dest_dir: Path) -> list[Path]:
    removed: list[Path] = []
    try:
        patterns = ("*.part", ".cinder-dl-*.tmp")
        for pattern in patterns:
            for path in dest_dir.glob(pattern):
                try:
                    path.unlink()
                    removed.append(path)
                except OSError:
                    pass
    except OSError:
        pass
    return removed


def cleanup_downloads(dest_dir: Path, keep: int = 1) -> list[Path]:
    """Remove stale partials and all but the newest verified downloads."""
    removed = clean_partials(dest_dir)
    removed.extend(prune_downloads(dest_dir, keep=keep))
    return removed


def preflight_download(dest_dir: Path,
                       needed: int = MIN_DOWNLOAD_FREE) -> tuple[bool, str]:
    """Prepare the download directory and check free space."""
    try:
        with _DOWNLOAD_LOCK:
            dest_dir.mkdir(parents=True, exist_ok=True)
            clean_partials(dest_dir)
            prune_downloads(dest_dir, keep=1)
            free = shutil.disk_usage(dest_dir).free
    except OSError as exc:
        return False, f"cannot prepare {dest_dir}: {exc}"
    if free < needed:
        return False, (f"not enough free space in {dest_dir}: "
                       f"{_human_bytes(free)} free, need {_human_bytes(needed)}")
    return True, f"{_human_bytes(free)} free in {dest_dir}"


def archive_expanded_bytes(tarball: Path) -> int:
    with tarfile.open(tarball, "r:*") as tar:
        members = tar.getmembers()
        if len(members) > MAX_UPDATE_MEMBERS:
            raise ValueError("update archive has too many members")
        total = sum(member.size for member in members if member.isfile())
    if total > MAX_UPDATE_BYTES:
        raise ValueError("update archive expands beyond the size limit")
    return total


def preflight_apply(tarball: Path, root: Path) -> tuple[bool, str]:
    """Check that the install filesystem has room for the staged tree."""
    if root.is_symlink() or not root.is_dir():
        return False, f"install root missing: {root}"
    try:
        expanded = archive_expanded_bytes(tarball)
        free = shutil.disk_usage(root.parent).free
    except (OSError, ValueError, tarfile.TarError) as exc:
        return False, f"cannot inspect update: {exc}"
    needed = expanded + MIN_APPLY_FREE
    if free < needed:
        return False, (f"not enough space beside {root}: "
                       f"{_human_bytes(free)} free, need {_human_bytes(needed)}")
    return True, f"{_human_bytes(free)} free beside {root}"


def verify_install(root: Path, compile_tree: bool = True) -> tuple[bool, str]:
    """Reject an extracted tree that cannot even import its version module."""
    root = Path(root)
    required = (root / "cinder" / "version.py",
                root / "cinder" / "__init__.py")
    for path in required:
        if not path.is_file():
            return False, f"missing {path.relative_to(root)}"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(root)
    try:
        result = subprocess.run(
            [sys.executable, "-c",
             "import cinder.version as v; print(v.__version__)"],
            cwd=str(root), env=env, capture_output=True, text=True,
            timeout=30, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"version import failed: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        return False, "version import failed" + (
            ": " + detail[-1] if detail else "")
    if compile_tree:
        try:
            result = subprocess.run(
                [sys.executable, "-m", "compileall", "-q",
                 str(root / "cinder")],
                capture_output=True, text=True, timeout=90, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"compile check failed: {exc}"
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip().splitlines()
            return False, "compile check failed" + (
                ": " + detail[-1] if detail else "")
    return True, "install imports and compiles"


def health_marker_path(paths) -> Path:
    return Path(paths.data) / "update-health.json"


def write_health_marker(paths, backup: Path, version: str,
                        root: Path | str = "/opt/cinder") -> Path:
    target = health_marker_path(paths)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": str(version),
        "backup": str(backup),
        "root": str(root),
        "at": time.time(),
    }
    fd, name = tempfile.mkstemp(prefix=".update-health-", suffix=".tmp",
                                dir=str(target.parent))
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2) + "\n")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, target)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target


def pending_update(paths) -> dict | None:
    try:
        raw = json.loads(health_marker_path(paths).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def clear_health_marker(paths) -> None:
    try:
        health_marker_path(paths).unlink(missing_ok=True)
    except OSError:
        pass


def confirm_health(paths) -> bool:
    """Clear a pending marker only when the running code matches it."""
    marker = pending_update(paths)
    if marker is None:
        return False
    if str(marker.get("version") or "") != __version__:
        return False
    clear_health_marker(paths)
    return True


def download(base_url: str, artifact: str, sha256: str, dest_dir: Path,
             timeout: float = 180.0) -> Path:
    """Download the artifact to ``dest_dir`` and verify its checksum."""
    # Only allow a plain filename, never a path, in the manifest.
    name = Path(artifact).name
    if not name or name != artifact:
        raise ValueError(f"invalid artifact name {artifact!r}")
    with _DOWNLOAD_LOCK:
        dest_dir.mkdir(parents=True, exist_ok=True)
        target = dest_dir / name
        fd, tmp_name = tempfile.mkstemp(prefix=".cinder-dl-", suffix=".tmp",
                                        dir=str(dest_dir))
        os.close(fd)
        tmp = Path(tmp_name)
        url = base_url.rstrip("/") + "/" + artifact
        written = 0
        try:
            with request.urlopen(url, timeout=timeout) as resp, open(tmp, "wb") as fh:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > MAX_ARTIFACT_BYTES:
                        raise ValueError(
                            f"artifact exceeds the {MAX_ARTIFACT_BYTES} byte "
                            "download limit")
                    fh.write(chunk)
            if not verify_sha256(tmp, sha256):
                raise ValueError("checksum mismatch; downloaded file was rejected")
            os.replace(tmp, target)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        return target


def _safe_members(tar: tarfile.TarFile, root: Path) -> None:
    """Reject archive members that could escape ``root``."""
    root_resolved = root.resolve()

    def inside(path: Path) -> bool:
        return path == root_resolved or root_resolved in path.parents

    for member in tar.getmembers():
        dest = (root / member.name).resolve()
        if not inside(dest):
            raise ValueError(f"archive member escapes target: {member.name!r}")
        if member.issym():
            if not inside((dest.parent / member.linkname).resolve()):
                raise ValueError(
                    f"archive symlink escapes target: {member.name!r}")
        elif member.islnk():
            if not inside((root / member.linkname).resolve()):
                raise ValueError(
                    f"archive hardlink escapes target: {member.name!r}")
        elif member.isdev() or member.isfifo():
            raise ValueError(
                f"archive member is not a regular file: {member.name!r}")


def _normalise_tree(root: Path) -> None:
    for path in root.rglob("*"):
        try:
            if path.is_dir():
                mode = 0o755
            else:
                # Keep the archive's executable bit: bin/ and packaging/
                # scripts must still run after an OTA update.
                mode = 0o755 if path.stat().st_mode & 0o111 else 0o644
            path.chmod(mode)
            if os.geteuid() == 0:
                os.chown(path, 0, 0)
        except OSError:
            pass


def _extract(tarball: Path, dest: Path) -> None:
    with tarfile.open(tarball, "r:*") as tar:
        members = tar.getmembers()
        if len(members) > MAX_UPDATE_MEMBERS:
            raise ValueError("update archive has too many members")
        total = sum(member.size for member in members if member.isfile())
        if total > MAX_UPDATE_BYTES:
            raise ValueError("update archive expands beyond the size limit")
        _safe_members(tar, dest)
        # PEP 706 filters are available on Python 3.12+; keep the manual
        # checks above as the fallback for older runtimes.
        if hasattr(tarfile, "data_filter"):
            tar.extractall(dest, filter="data")
        else:
            tar.extractall(dest)
    _normalise_tree(dest)


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _unique(path: Path) -> Path:
    """Return ``path`` or the first free ``path-N`` sibling."""
    if not path.exists():
        return path
    for index in range(2, 100):
        candidate = path.with_name(f"{path.name}-{index}")
        if not candidate.exists():
            return candidate
    raise ValueError(f"could not find a free name for {path}")


_UPDATE_LOCK = threading.Lock()


def apply(tarball: Path, root: Path) -> Path:
    """Apply one verified update under the process-wide update lock."""
    with _UPDATE_LOCK:
        return _apply_locked(tarball, root)


def _apply_locked(tarball: Path, root: Path) -> Path:
    """Stage and swap in the verified tarball without touching ``root``.

    Extracting over a running install replaces files underneath the live
    Python process (and can crash it on a mapped asset).  Instead, extract
    into a hidden sibling, rename the old tree to the backup, then move the
    staged tree into place.  Both renames are atomic on one filesystem.

    Returns the backup directory so a failed update can be restored.
    """
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"install root missing: {root}")
    staging = _unique(root.parent / f".{root.name}-update-{_stamp()}")
    backup = _unique(root.parent / f"{root.name}-backup-{_stamp()}")
    staging.mkdir(parents=True)
    try:
        os.chmod(staging, 0o755)
    except OSError:
        pass
    try:
        _extract(tarball, staging)
        if not (staging / "cinder" / "version.py").is_file():
            raise ValueError("update archive is missing cinder/version.py")
        root.rename(backup)
        try:
            staging.rename(root)
        except OSError:
            # Put the old install back before propagating the failure.
            backup.rename(root)
            raise
        # Retention is part of the update core, not only the UI path.  The
        # backup just created is newest and is the one kept for rollback.
        try:
            prune_backups(root, keep=KEEP_BACKUPS)
        except Exception:
            pass
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return backup


def _restore(backup: Path, root: Path) -> None:
    if not backup.is_dir():
        raise ValueError(f"backup missing: {backup}")
    retired = _unique(root.parent / f".{root.name}-restore-{_stamp()}")
    moved = False
    if root.exists():
        root.rename(retired)
        moved = True
    try:
        backup.rename(root)
    except OSError:
        if moved:
            retired.rename(root)
        raise
    if moved:
        shutil.rmtree(retired, ignore_errors=True)


def restore(backup: Path, root: Path) -> None:
    """Restore a previous install (used by the Updates rollback action)."""
    with _UPDATE_LOCK:
        _restore(backup, root)


def _backups(root: Path) -> list[Path]:
    """Backup directories ordered oldest to newest by timestamped name.

    Directory mtimes are unreliable here: ``copytree`` preserves the source
    tree's metadata, so a fresh backup can look older than the install it
    replaces.  Names are ``<root>-backup-YYYYMMDD-HHMMSS`` and sort correctly.
    """
    return sorted(root.parent.glob(f"{root.name}-backup-*"),
                  key=lambda path: path.name)


def latest_backup(root: Path) -> Path | None:
    """Newest ``<root>-backup-*`` directory beside the install, if any."""
    backups = _backups(root)
    return backups[-1] if backups else None


def prune_downloads(dest_dir: Path, keep: int = 2) -> list[Path]:
    """Keep only the newest ``keep`` downloaded source archives."""
    keep = max(1, keep)
    tarballs = sorted(dest_dir.glob("cinder-*-source.tar.gz"),
                      key=_mtime, reverse=True)
    removed: list[Path] = []
    for old in tarballs[keep:]:
        for candidate in (old, Path(str(old) + ".sha256")):
            try:
                candidate.unlink()
                removed.append(candidate)
            except OSError:
                pass
    return removed


def prune_backups(root: Path, keep: int = 1) -> list[Path]:
    """Keep only the newest ``keep`` install backups."""
    keep = max(1, keep)
    backups = _backups(root)
    removed: list[Path] = []
    for old in backups[:-keep]:
        try:
            shutil.rmtree(old)
            removed.append(old)
        except OSError:
            pass
    return removed


def _module_available(name: str) -> bool:
    try:
        return subprocess.run(
            ["modinfo", name], stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=10, check=False,
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _start_kali_desktop_setup(root: Path) -> str:
    """Prepare ZeroDesk's headless Kali XFCE session after an update.

    Run the idempotent helper as a transient unit so a package install cannot
    hold up the update job or the Cinder service cgroup.  The cinder.service
    ExecStartPost hook retries the same helper on the next restart.
    """
    script = root / "packaging" / "kali-desktop.sh"
    if not script.is_file() or os.geteuid() != 0:
        return ""
    if not Path("/run/systemd/system").is_dir():
        return "Kali desktop setup needs systemd; skipped"
    try:
        result = subprocess.run(
            ["systemd-run", "--unit=cinder-kali-desktop-setup", "--collect",
             "--no-block", str(script)],
            capture_output=True, text=True, timeout=15, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return f"could not start Kali desktop setup: {exc}"
    if result.returncode == 0:
        return "started Kali desktop setup"
    detail = (result.stderr or result.stdout).strip()
    return f"could not start Kali desktop setup: {detail or result.returncode}"


def post_apply(root: Path) -> list[str]:
    """Refresh system units that live outside the extracted tree.

    OTA extraction only replaces ``root``.  Without this step a future
    ``cinder.service`` change would stay in ``/opt/cinder/packaging`` and
    never reach systemd.
    """
    messages: list[str] = []
    pairs = (
        (root / "packaging" / "cinder.service",
         Path("/etc/systemd/system/cinder.service")),
        (root / "packaging" / "cinder-boot.service",
         Path("/etc/systemd/system/cinder-boot.service")),
        (root / "packaging" / "cinder-clean.service",
         Path("/etc/systemd/system/cinder-clean.service")),
        (root / "packaging" / "cinder-setup.service",
         Path("/etc/systemd/system/cinder-setup.service")),
        (root / "packaging" / "cinder-raspyjack-guard.service",
         Path("/etc/systemd/system/cinder-raspyjack-guard.service")),
        (root / "packaging" / "cinder-raspyjack-guard.path",
         Path("/etc/systemd/system/cinder-raspyjack-guard.path")),
        (root / "packaging" / "cinder-zerodesk-install.service",
         Path("/etc/systemd/system/cinder-zerodesk-install.service")),
        (root / "packaging" / "kali-desktop.service",
         Path("/etc/systemd/system/kali-desktop.service")),
        (root / "packaging" / "journald" / "cinder.conf",
         Path("/etc/systemd/journald.conf.d/cinder.conf")),
        (root / "packaging" / "networkmanager" / "99-cinder-wifi.conf",
         Path("/etc/NetworkManager/conf.d/99-cinder-wifi.conf")),
    )
    if _module_available("88XXau"):
        pairs += (
            (root / "packaging" / "modprobe.d" / "cinder-rtw88.conf",
             Path("/etc/modprobe.d/cinder-rtw88.conf")),
            (root / "packaging" / "modules-load.d" / "cinder-rtw88.conf",
             Path("/etc/modules-load.d/cinder-rtw88.conf")),
        )
    def _atomic_copy(source: Path, target: Path,
                     mode: int | None = None) -> None:
        fd, name = tempfile.mkstemp(prefix=f".{target.name}-",
                                    suffix=".tmp", dir=str(target.parent))
        os.close(fd)
        tmp = Path(name)
        try:
            shutil.copy2(source, tmp)
            if mode is not None:
                os.chmod(tmp, mode)
            os.replace(tmp, target)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    for source, target in pairs:
        if not source.is_file() or not target.parent.is_dir():
            continue
        try:
            _atomic_copy(source, target)
            messages.append(f"refreshed {target}")
        except OSError as exc:
            messages.append(f"could not refresh {target}: {exc}")
    sudoers = root / "packaging" / "sudoers" / "cinder-kali-nopasswd"
    sudoers_target = Path("/etc/sudoers.d/zz-cinder-kali-nopasswd")
    if sudoers.is_file() and sudoers_target.parent.is_dir():
        try:
            _atomic_copy(sudoers, sudoers_target, mode=0o440)
            legacy = Path("/etc/sudoers.d/kali-user")
            if legacy.is_file():
                legacy.chmod(0o440)
            messages.append(f"refreshed {sudoers_target}")
        except OSError as exc:
            messages.append(f"could not refresh {sudoers_target}: {exc}")
    if messages and Path("/run/systemd/system").is_dir():
        try:
            subprocess.run(["systemctl", "daemon-reload"], check=False,
                           timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass
        for unit in ("cinder-setup.service", "cinder-clean.service",
                     "cinder-raspyjack-guard.path",
                     "cinder-zerodesk-install.service"):
            if Path("/etc/systemd/system", unit).is_file():
                try:
                    subprocess.run(["systemctl", "enable", unit],
                                   check=False, timeout=30)
                except (OSError, subprocess.SubprocessError):
                    pass
        if Path("/etc/systemd/journald.conf.d/cinder.conf").is_file():
            try:
                subprocess.run(["systemctl", "restart", "systemd-journald"],
                               check=False, timeout=30)
            except (OSError, subprocess.SubprocessError):
                pass
        if Path("/etc/NetworkManager/conf.d/99-cinder-wifi.conf").is_file():
            try:
                subprocess.run(["systemctl", "reload", "NetworkManager"],
                               check=False, timeout=30)
            except (OSError, subprocess.SubprocessError):
                pass
    setup = _start_kali_desktop_setup(root)
    if setup:
        messages.append(setup)
    return messages


def auto_apply_state_path(paths) -> Path:
    return Path(paths.data) / "update-auto.json"


def _load_auto_state(paths) -> dict:
    try:
        raw = json.loads(auto_apply_state_path(paths).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _save_auto_state(paths, state: dict) -> None:
    target = auto_apply_state_path(paths)
    tmp = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".update-auto-", suffix=".tmp",
                                    dir=str(target.parent))
        tmp = Path(name)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(state, indent=2) + "\n")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, target)
        tmp = None
    except OSError:
        pass
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def _online(host: str, timeout: float = 1.5) -> bool:
    import socket
    try:
        with socket.create_connection((host, 443), timeout=timeout):
            return True
    except OSError:
        return False


def _charging() -> bool:
    try:
        from .wardrive import charger_connected
        return bool(charger_connected())
    except Exception:  # noqa: BLE001
        return False


_AUTO_LOCK = threading.Lock()


def auto_apply_if_ready(paths, settings, root: Path = Path("/opt/cinder"),
                        log=None, charger=None, online=None,
                        now: float | None = None,
                        force: bool = False) -> str:
    """Apply a newer verified update while charging (explicit opt-in).

    Controlled by the ``ota_apply_on_charge`` setting.  The check is rate
    limited to one network pass per ``AUTO_APPLY_INTERVAL``.  The current
    install is backed up and verified before the health marker is written;
    a failed verification restores the backup automatically.
    """
    if not _AUTO_LOCK.acquire(blocking=False):
        return "already running"
    try:
        return _auto_apply_if_ready(paths, settings, root=root, log=log,
                                    charger=charger, online=online, now=now,
                                    force=force)
    finally:
        _AUTO_LOCK.release()


def _auto_apply_if_ready(paths, settings, root: Path = Path("/opt/cinder"),
                         log=None, charger=None, online=None,
                         now: float | None = None,
                         force: bool = False) -> str:
    if not getattr(settings, "ota_apply_on_charge", False):
        return "disabled"
    stamp_now = time.time() if now is None else float(now)
    state = _load_auto_state(paths)
    last = float(state.get("last_check") or 0.0)
    if not force and last and stamp_now - last < AUTO_APPLY_INTERVAL:
        return "recently checked"
    if pending_update(paths) is not None:
        return "restart required"
    charger_check = charger or _charging
    if not charger_check():
        return "not charging"
    base = str(getattr(settings, "update_url", "") or "")
    if not base:
        return "no update feed"
    channel = str(getattr(settings, "ota_channel", "stable") or "stable")
    from urllib.parse import urlparse
    host = urlparse(base).hostname or "sinXne0.github.io"
    online_check = online or (lambda: _online(host))
    if not online_check():
        return "offline"
    state["last_check"] = stamp_now
    try:
        manifest = check(base, channel=channel)
        state["offered"] = str(manifest.get("version", ""))
        if state.get("applied") == str(manifest.get("version", "")):
            state["result"] = "restart required"
            _save_auto_state(paths, state)
            return "restart required"
        if not newer(manifest["version"]):
            state["result"] = "up to date"
            _save_auto_state(paths, state)
            return "up to date"
        dest = download_dir(paths)
        ok, message = preflight_download(dest)
        if not ok:
            raise ValueError(message)
        tarball = download(base, manifest["artifact"], manifest["sha256"], dest,
                           timeout=300)
        if not verify_sha256(tarball, manifest["sha256"]):
            raise ValueError("checksum changed before extraction; rejected")
        ok, message = preflight_apply(tarball, Path(root))
        if not ok:
            raise ValueError(message)
        backup = apply(tarball, Path(root))
        ok, message = verify_install(Path(root))
        if not ok:
            restore(backup, Path(root))
            raise ValueError("verification failed; rolled back: " + message)
        try:
            write_health_marker(paths, backup, manifest["version"], root=root)
        except Exception:
            restore(backup, Path(root))
            raise
        try:
            post_lines = post_apply(Path(root))
        except Exception as exc:  # noqa: BLE001 - install is already verified
            post_lines = [f"post-apply refresh failed: {exc}"]
        for line in post_lines:
            if log is not None:
                try:
                    log.event("update", "post-apply", detail=str(line)[:160])
                except Exception:  # noqa: BLE001
                    pass
        state["result"] = f"applied {manifest['version']}"
        state["applied"] = str(manifest.get("version", ""))
        _save_auto_state(paths, state)
        if log is not None:
            try:
                log.event("update", "auto-apply", ok=True,
                          version=str(manifest.get("version", "")),
                          detail=f"backup {backup.name}")
            except Exception:  # noqa: BLE001
                pass
        return f"staged {manifest['version']}"
    except Exception as exc:  # noqa: BLE001 - background worker boundary
        state["result"] = "failed"
        state["last_error"] = str(exc)[:200]
        _save_auto_state(paths, state)
        if log is not None:
            try:
                log.event("update", "auto-apply", ok=False,
                          detail=str(exc)[:160])
            except Exception:  # noqa: BLE001
                pass
        return "failed: " + str(exc)
