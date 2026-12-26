"""Configuration backup/restore (secrets excluded)."""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import tempfile
import zipfile
from dataclasses import asdict
from pathlib import Path

from ..config import Settings, load_settings

MAX_MEMBERS = 2000
MAX_BYTES = 32 * 1024 * 1024


def backups_dir(paths) -> Path:
    root = Path(paths.data) / "loot" / "backups"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return root


def _safe_name(name: str) -> bool:
    if not name or name.startswith("/") or "\\" in name or "//" in name:
        return False
    parts = name.split("/")
    return all(part not in ("", ".", "..") for part in parts)


def export_backup(paths, include_secrets: bool = False) -> tuple[Path, int]:
    root = backups_dir(paths)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    target = root / f"cinder-config-{stamp}.zip"
    suffix = 1
    while target.exists():
        suffix += 1
        target = root / f"cinder-config-{stamp}-{suffix}.zip"
    settings = load_settings(paths)
    data = asdict(settings)
    if not include_secrets:
        data["webui_password_hash"] = ""
    files: dict[str, bytes] = {
        "manifest.json": json.dumps({
            "product": "cinder", "created": dt.datetime.now().isoformat(
                timespec="seconds"),
            "includes_secrets": bool(include_secrets),
            "format": 1,
        }, indent=2).encode(),
        "settings.json": (json.dumps(data, indent=2) + "\n").encode(),
    }
    scope = Path(paths.scope)
    if scope.is_file():
        try:
            files["scope.json"] = scope.read_bytes()
        except OSError:
            pass
    # Baselines, mission metadata and local profiles (not credentials).
    for rel in ("wids/baseline.json", "bluetooth/baseline.json",
                "missions/mission.json", "wardrive/uploads.json"):
        path = Path(paths.data) / rel
        if path.is_file():
            try:
                files["data/" + rel] = path.read_bytes()
            except OSError:
                pass
    for folder, prefix in ((Path(paths.data) / "themes", "themes/"),
                           (Path(paths.data) / "loot" / "gatt", "gatt/"),
                           (Path(paths.data) / "loot" / "nfc", "nfc/")):
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*"))[:200]:
            if not path.is_file() or path.is_symlink():
                continue
            try:
                blob = path.read_bytes()
            except OSError:
                continue
            if len(blob) > 2 * 1024 * 1024:
                continue
            files[prefix + path.relative_to(folder).as_posix()] = blob
    if include_secrets:
        for name in ("wigle.json", "wdgwars.json"):
            path = Path(paths.data) / "wardrive" / name
            if path.is_file():
                try:
                    files["secrets/wardrive/" + name] = path.read_bytes()
                except OSError:
                    pass
    total = sum(len(blob) for blob in files.values())
    if total > MAX_BYTES:
        raise ValueError("backup exceeds size limit")
    fd, tmp_name = tempfile.mkstemp(prefix=".backup-", suffix=".tmp",
                                    dir=str(root))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED,
                             compresslevel=6) as archive:
            for name, blob in files.items():
                archive.writestr(name, blob)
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
    return target, len(files)


def import_backup(paths, source, app=None) -> tuple[bool, str]:
    source = Path(source)
    if not source.is_file():
        return False, "backup file not found"
    try:
        archive = zipfile.ZipFile(source)
    except (OSError, zipfile.BadZipFile) as exc:
        return False, f"not a valid backup ZIP: {exc}"
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_MEMBERS:
            return False, "backup has too many entries"
        total = 0
        for info in infos:
            if not _safe_name(info.filename):
                return False, f"unsafe path in backup: {info.filename}"
            total += info.file_size
            if total > MAX_BYTES:
                return False, "backup expands beyond size limit"
        names = set(info.filename for info in infos)
        if "manifest.json" not in names:
            return False, "not a Cinder config backup (manifest missing)"
        try:
            manifest = json.loads(archive.read("manifest.json").decode())
        except (OSError, ValueError, RuntimeError,
                zipfile.BadZipFile, NotImplementedError):
            return False, "invalid backup manifest"
        if not isinstance(manifest, dict) or str(
                manifest.get("product") or "") != "cinder":
            return False, "not a Cinder config backup"

        def read_member(name: str) -> bytes | None:
            nonlocal total
            try:
                data = archive.read(name)
            except (OSError, KeyError, RuntimeError, zipfile.BadZipFile,
                    NotImplementedError) as exc:
                raise ValueError(f"cannot read {name}: {exc}") from exc
            actual = getattr(read_member, "_actual", 0) + len(data)
            read_member._actual = actual  # type: ignore[attr-defined]
            if actual > MAX_BYTES:
                raise ValueError("backup expands beyond size limit")
            return data

        try:
            writes: list[tuple[Path, bytes]] = []
            restored = 0
            if "settings.json" in names:
                raw = json.loads(read_member("settings.json").decode())
                if not isinstance(raw, dict):
                    raise ValueError("settings not an object")
                defaults = asdict(Settings())
                current = {key: value for key, value in
                           asdict(load_settings(paths)).items()
                           if key in raw or key in defaults}
                for key, value in raw.items():
                    if key not in defaults:
                        continue
                    if key == "webui_password_hash" and not value:
                        continue
                    current[key] = value
                writes.append((Path(paths.settings),
                               (json.dumps(current, indent=2) + "\n").encode(
                                   "utf-8")))
                restored += 1
            if "scope.json" in names:
                scope_data = json.loads(read_member("scope.json").decode())
                if isinstance(scope_data, dict):
                    writes.append((Path(paths.scope),
                                   (json.dumps(scope_data, indent=2) + "\n").encode(
                                       "utf-8")))
                    restored += 1
            for info in infos:
                name = info.filename
                if info.is_dir() or name in ("manifest.json", "settings.json",
                                             "scope.json"):
                    continue
                if name.startswith("themes/"):
                    base = Path(paths.data) / "themes"
                    rel = name[len("themes/"):]
                elif name.startswith("gatt/"):
                    base = Path(paths.data) / "loot" / "gatt"
                    rel = name[len("gatt/"):]
                elif name.startswith("nfc/"):
                    base = Path(paths.data) / "loot" / "nfc"
                    rel = name[len("nfc/"):]
                elif name.startswith("data/"):
                    rel = name[len("data/"):]
                    if rel not in ("wids/baseline.json", "bluetooth/baseline.json",
                                   "missions/mission.json",
                                   "wardrive/uploads.json"):
                        continue
                    base = Path(paths.data)
                elif name.startswith("secrets/wardrive/") and manifest.get(
                        "includes_secrets"):
                    base = Path(paths.data) / "wardrive"
                    rel = name.rsplit("/", 1)[-1]
                    if rel not in ("wigle.json", "wdgwars.json"):
                        continue
                else:
                    continue
                if not rel or not _safe_name(rel):
                    return False, f"unsafe restore path: {name}"
                root = base.resolve()
                target = (base / rel).resolve()
                if root not in target.parents:
                    return False, f"unsafe restore path: {name}"
                data = read_member(name)
                if data is None:
                    continue
                writes.append((target, data))
                restored += 1
        except (OSError, ValueError, TypeError, zipfile.BadZipFile,
                NotImplementedError) as exc:
            return False, f"backup restore failed: {exc}"

        # Stage every file privately first, then swap them in with rollback
        # copies so a mid-swap failure restores the prior config set.
        staged: list[tuple[Path, Path, Path | None]] = []
        swapped: list[tuple[Path, Path, Path | None]] = []
        try:
            for target, data in writes:
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                fd, tmp = tempfile.mkstemp(prefix=".restore-", suffix=".tmp",
                                           dir=str(target.parent))
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                try:
                    os.chmod(tmp, 0o600)
                except OSError:
                    pass
                prior = None
                if target.is_file():
                    pfd, pname = tempfile.mkstemp(
                        prefix=".restore-bak-", suffix=".tmp",
                        dir=str(target.parent))
                    os.close(pfd)
                    prior = Path(pname)
                    shutil.copy2(target, prior)
                    try:
                        os.chmod(prior, 0o600)
                    except OSError:
                        pass
                staged.append((Path(tmp), target, prior))
            for tmp, target, prior in staged:
                os.replace(tmp, target)
                swapped.append((tmp, target, prior))
            for _tmp, _target, prior in swapped:
                if prior is not None:
                    try:
                        prior.unlink(missing_ok=True)
                    except OSError:
                        pass
            staged.clear()
            swapped.clear()
        except OSError as exc:
            for _tmp, target, prior in reversed(swapped):
                try:
                    if prior is not None:
                        os.replace(prior, target)
                    else:
                        target.unlink(missing_ok=True)
                except OSError:
                    pass
            return False, f"backup restore failed: {exc}"
        finally:
            for tmp, _target, prior in staged:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
                if prior is not None:
                    try:
                        prior.unlink(missing_ok=True)
                    except OSError:
                        pass

    if app is not None:
        try:
            app.settings = load_settings(paths)
            from ..safety import ScopeGuard
            app.scope = ScopeGuard(app.settings.scope_enabled,
                                   app.settings.scope_allow)
            app.apply_privacy()
            app.reload_theme()
        except Exception:  # noqa: BLE001, S110
            pass
    return True, f"restored {restored} config item(s) from backup"
