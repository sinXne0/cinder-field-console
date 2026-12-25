"""Configuration backup/restore (secrets excluded)."""

from __future__ import annotations

import datetime as dt
import json
import os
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
    path = Path(name)
    return bool(name) and not path.is_absolute() and ".." not in path.parts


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
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED,
                         compresslevel=6) as archive:
        for name, blob in files.items():
            archive.writestr(name, blob)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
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
        if "manifest.json" not in archive.namelist():
            return False, "not a Cinder config backup (manifest missing)"
        try:
            manifest = json.loads(archive.read("manifest.json").decode())
        except (OSError, ValueError):
            return False, "invalid backup manifest"
        if str(manifest.get("product") or "") != "cinder":
            return False, "not a Cinder config backup"
        restored = 0
        if "settings.json" in archive.namelist():
            try:
                raw = json.loads(archive.read("settings.json").decode())
                if not isinstance(raw, dict):
                    raise TypeError("settings not an object")
                defaults = asdict(Settings())
                current = asdict(load_settings(paths))
                for key, value in raw.items():
                    if key not in defaults:
                        continue
                    if key == "webui_password_hash" and not value:
                        continue
                    current[key] = value
                tmp = Path(paths.settings).with_name(".import-settings.json")
                tmp.write_text(json.dumps(current, indent=2) + "\n",
                               encoding="utf-8")
                try:
                    os.chmod(tmp, 0o600)
                except OSError:
                    pass
                tmp.replace(paths.settings)
                restored += 1
            except (OSError, ValueError, TypeError) as exc:
                return False, f"settings restore failed: {exc}"
        if "scope.json" in archive.namelist():
            try:
                scope_data = json.loads(archive.read("scope.json").decode())
                if isinstance(scope_data, dict):
                    tmp = Path(paths.scope).with_name(".import-scope.json")
                    tmp.write_text(json.dumps(scope_data, indent=2) + "\n",
                                   encoding="utf-8")
                    tmp.replace(paths.scope)
                    restored += 1
            except (OSError, ValueError):
                pass
        for info in infos:
            name = info.filename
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
            if not rel or info.is_dir():
                continue
            target = (base / rel).resolve()
            root = base.resolve()
            if root not in target.parents and target != root:
                return False, f"unsafe restore path: {name}"
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            target.write_bytes(archive.read(name))
            try:
                os.chmod(target, 0o600)
            except OSError:
                pass
            restored += 1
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
