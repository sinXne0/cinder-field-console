"""Payload folders, manifests and safe import/export."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from ..config import Paths

ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,47}$")
REQUIRED = ("id", "name", "version", "description", "risk")
RISKS = ("passive", "active")
#: Hub scopes gate the SDK helpers a signed payload may use.
SCOPES = ("radio", "net", "fs")

#: Where operator-installed tools usually live.  The root service PATH is
#: minimal, so a CLI installed for ``kali`` under ``~/.local/bin`` looked
#: missing even though it was present.
TOOL_PATHS = (
    "/usr/local/sbin",
    "/usr/local/bin",
    "/usr/sbin",
    "/usr/bin",
    "/sbin",
    "/bin",
    "/home/kali/.local/bin",
    "/root/.local/bin",
)


def tool_path() -> str:
    """Return a PATH that includes the standard bins and operator-local bins."""
    parts = [entry for entry in os.environ.get("PATH", "").split(os.pathsep) if entry]
    for entry in TOOL_PATHS:
        if entry not in parts:
            parts.append(entry)
    return os.pathsep.join(parts)


def find_tool(name: str) -> str | None:
    """Locate a payload requirement, falling back to a broader PATH."""
    if not name:
        return None
    if os.sep in name:
        return name if Path(name).exists() else None
    return shutil.which(name, path=tool_path())


def validate_manifest(manifest: dict, directory: Path | None = None) -> list[str]:
    """Return manifest problems shared by local payloads and the Hub."""
    if not isinstance(manifest, dict):
        return ["manifest must be a JSON object"]
    problems = []
    for key in REQUIRED:
        if key not in manifest:
            problems.append(f"missing key: {key}")
    if not ID_RE.match(str(manifest.get("id", ""))):
        problems.append("id must be lowercase letters, digits and hyphens")
    if manifest.get("risk") not in RISKS:
        problems.append("risk must be passive or active")
    targets = manifest.get("targets", [])
    if not isinstance(targets, list) or any(not isinstance(v, str) for v in targets):
        problems.append("targets must be a list of strings")
    scopes = manifest.get("scopes")
    if scopes is not None:
        if not isinstance(scopes, list) or any(not isinstance(v, str) for v in scopes):
            problems.append("scopes must be a list of strings")
        else:
            unknown = [name for name in scopes if name not in SCOPES]
            if unknown:
                problems.append("unknown scope: " + ", ".join(unknown))
    if not isinstance(manifest.get("version", ""), str):
        problems.append("version must be a string")
    if "timeout" in manifest:
        timeout = manifest.get("timeout")
        if (not isinstance(timeout, int) or isinstance(timeout, bool)
                or timeout < 1 or timeout > 600):
            problems.append("timeout must be an integer from 1 to 600")
    requires = manifest.get("requires")
    if requires is not None and (
            not isinstance(requires, list)
            or any(not isinstance(value, str) for value in requires)):
        problems.append("requires must be a list of strings")
    args = manifest.get("args")
    if args is not None:
        if not isinstance(args, list):
            problems.append("args must be a list")
        else:
            for index, arg in enumerate(args):
                if not isinstance(arg, dict):
                    problems.append(f"args[{index}] must be an object")
                    continue
                name = arg.get("name")
                if not isinstance(name, str) or not name.strip():
                    problems.append(f"args[{index}].name must be a non-empty string")
                for key in ("label", "default", "placeholder"):
                    if key in arg and not isinstance(arg.get(key), str):
                        problems.append(f"args[{index}].{key} must be a string")
    target_arg = manifest.get("target_arg")
    if target_arg is not None and (
            not isinstance(target_arg, str) or not target_arg.strip()):
        problems.append("target_arg must be a non-empty string")
    entry_name = manifest.get("entry", "main.py")
    if (not isinstance(entry_name, str) or not entry_name.strip()
            or "\\" in entry_name or Path(entry_name).is_absolute()):
        problems.append("entry must be a relative path inside the payload")
    elif ".." in Path(entry_name).parts:
        problems.append("entry must stay inside the payload folder")
    elif directory is not None:
        try:
            root = directory.resolve()
            entry = (directory / entry_name).resolve()
            if root not in entry.parents:
                problems.append("entry escapes the payload folder")
            elif not entry.is_file():
                problems.append(f"missing entry: {Path(entry_name).name}")
        except OSError as exc:
            problems.append(f"cannot resolve entry: {exc}")
    return problems


@dataclass
class Payload:
    path: Path
    manifest: dict
    source: str = ""
    error: str = ""
    builtin: bool = False
    manifest_error: str = ""
    hub_meta: dict | None = None
    grant: list[str] | None = None
    hub_provenance: bool = False

    @property
    def id(self) -> str:
        return str(self.manifest.get("id", self.path.name))

    @property
    def name(self) -> str:
        return str(self.manifest.get("name", self.path.name))

    @property
    def risk(self) -> str:
        return str(self.manifest.get("risk", "passive"))

    @property
    def description(self) -> str:
        return str(self.manifest.get("description", ""))

    @property
    def category(self) -> str:
        return str(self.manifest.get("category", "custom")).strip().lower()

    @property
    def version(self) -> str:
        return str(self.manifest.get("version", "0.0.0"))

    @property
    def timeout(self) -> int:
        try:
            return max(1, min(600, int(self.manifest.get("timeout", 60))))
        except (TypeError, ValueError):
            return 60

    @property
    def requires(self) -> list[str]:
        value = self.manifest.get("requires", [])
        return [str(v) for v in value] if isinstance(value, list) else []

    @property
    def args(self) -> list[dict]:
        value = self.manifest.get("args", [])
        return value if isinstance(value, list) else []

    @property
    def targets(self) -> list[str]:
        """Target kinds this payload accepts, such as ``wifi``."""
        value = self.manifest.get("targets", [])
        return [str(v) for v in value] if isinstance(value, list) else []

    @property
    def scopes(self) -> list[str]:
        """SDK capability scopes granted to this payload.

        Hub installs keep the signed scopes in ``hub-meta.json`` so a payload
        cannot widen its own grant by editing its manifest.
        """
        if self.grant is not None:
            return list(self.grant)
        meta = self.hub_meta or {}
        value = meta.get("scopes")
        if isinstance(value, list):
            return [str(v) for v in value]
        if self.hub_provenance or self.manifest.get("hub") is True:
            # Hub provenance with missing metadata fails closed to no scopes.
            return []
        value = self.manifest.get("scopes")
        return [str(v) for v in value] if isinstance(value, list) else []

    @property
    def hub(self) -> bool:
        return (self.grant is not None or bool(self.hub_meta)
                or self.hub_provenance
                or self.manifest.get("hub") is True)

    @property
    def managed_scopes(self) -> list[str] | None:
        """Scopes to enforce, or ``None`` for an unrestricted local payload."""
        if self.grant is not None:
            return list(self.grant)
        if self.hub or isinstance(self.manifest.get("scopes"), list):
            return self.scopes
        return None

    def entry_file(self) -> Path | None:
        """Resolved entry file only if it stays inside the payload folder."""
        return _contained_entry(self.path, self.manifest)

    @property
    def valid(self) -> bool:
        return not self.error and not self.manifest_error


def _contained_entry(directory: Path, manifest: dict) -> Path | None:
    raw = manifest.get("entry", "main.py") if isinstance(manifest, dict) else None
    if (not isinstance(raw, str) or not raw.strip() or "\\" in raw):
        return None
    relative = Path(raw)
    if relative.is_absolute() or ".." in relative.parts:
        return None
    try:
        root = directory.resolve()
        target = (directory / relative).resolve()
    except OSError:
        return None
    if root not in target.parents:
        return None
    return target


def _grants_path(paths: Paths) -> Path:
    return Path(paths.data) / "hub-grants.json"


_GRANTS_LOCK = threading.RLock()


def _provenance_path(paths: Paths) -> Path:
    return Path(paths.payloads_user) / ".hub-provenance.json"


def load_provenance(paths: Paths) -> set[str]:
    try:
        raw = json.loads(_provenance_path(paths).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    rows = raw.get("ids") if isinstance(raw, dict) else raw
    if not isinstance(rows, list):
        return set()
    return {str(value) for value in rows if isinstance(value, str)}


def _save_provenance(paths: Paths, ids: set[str]) -> None:
    target = _provenance_path(paths)
    tmp = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, name = tempfile.mkstemp(prefix=".hub-prov-", suffix=".tmp",
                                    dir=str(target.parent))
        tmp = Path(name)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"ids": sorted(ids)}, indent=2) + "\n")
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


def _write_grants(path: Paths, raw: dict) -> None:
    target = _grants_path(path)
    tmp = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".hub-grants-", suffix=".tmp",
                                    dir=str(target.parent))
        tmp = Path(name)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(raw, indent=2) + "\n")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, target)
        tmp = None
    except OSError:
        raise
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def load_grants(paths: Paths) -> dict[str, list[str]]:
    """Load root-owned Hub scope grants (outside the payload directory)."""
    with _GRANTS_LOCK:
        try:
            raw = json.loads(_grants_path(paths).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
    if not isinstance(raw, dict):
        return {}
    result = {}
    for key, value in raw.items():
        if isinstance(value, dict) and isinstance(value.get("scopes"), list):
            result[str(key)] = [str(scope) for scope in value["scopes"]]
    return result


def record_grant(paths: Paths, payload_id: str, scopes,
                 version: str = "", catalog_sha256: str = "") -> None:
    with _GRANTS_LOCK:
        raw = load_grants(paths)
        raw[str(payload_id)] = {
            "scopes": [str(scope) for scope in (scopes or [])],
            "version": str(version),
            "catalog_sha256": str(catalog_sha256),
            "updated": int(time.time()),
        }
        _write_grants(paths, raw)
        ids = load_provenance(paths)
        ids.add(str(payload_id))
        _save_provenance(paths, ids)


def revoke_grant(paths: Paths, payload_id: str) -> bool:
    """Remove a Hub scope grant when its payload is uninstalled."""
    with _GRANTS_LOCK:
        raw = load_grants(paths)
        if str(payload_id) not in raw:
            return False
        raw.pop(str(payload_id), None)
        try:
            _write_grants(paths, raw)
        except OSError:
            return False
        ids = load_provenance(paths)
        ids.discard(str(payload_id))
        _save_provenance(paths, ids)
        return True


class PayloadStore:
    def __init__(self, paths: Paths):
        self.paths = paths
        paths.payloads_user.mkdir(parents=True, exist_ok=True)
        self.grants = load_grants(paths)

    def scan(self) -> list[Payload]:
        rows: dict[str, Payload] = {}
        provenance = load_provenance(self.paths)
        self._provenance = provenance
        for root, builtin in ((self.paths.payloads_builtin, True),
                              (self.paths.payloads_user, False)):
            if not root.exists():
                continue
            for directory in sorted(p for p in root.iterdir()
                                    if p.is_dir() and not p.name.startswith(".")):
                payload = self._load(directory, builtin)
                # user payloads override same-id built-ins
                if payload.id in rows and builtin:
                    continue
                rows[payload.id] = payload
        return sorted(rows.values(), key=lambda p: (p.risk == "active", p.name.lower()))

    def for_target(self, kind: str) -> list[Payload]:
        """Payloads whose manifest advertises this target kind."""
        return [payload for payload in self.scan() if kind in payload.targets]

    def _load(self, directory: Path, builtin: bool) -> Payload:
        manifest_path = directory / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(manifest, dict):
                raise ValueError("manifest must be a JSON object")
        except (OSError, ValueError) as exc:
            return Payload(directory, {}, builtin=builtin, error="", manifest_error=str(exc))
        hub_meta = None
        if not builtin:
            try:
                meta = json.loads((directory / "hub-meta.json").read_text(encoding="utf-8"))
                hub_meta = meta if isinstance(meta, dict) else None
            except (OSError, ValueError):
                hub_meta = None
        problems = validate_manifest(manifest, directory)
        entry_path = _contained_entry(directory, manifest)
        source = ""
        error = ""
        if entry_path is None:
            error = "entry path escapes the payload folder"
        elif not entry_path.is_file():
            error = f"entry file missing: {entry_path.name}"
        else:
            try:
                source = entry_path.read_text(encoding="utf-8")
            except OSError as exc:
                error = f"entry file unreadable: {exc}"
        pid = str(manifest.get("id", directory.name))
        grant = self.grants.get(pid)
        provenance = bool(pid in getattr(self, "_provenance", set())
                          or directory.name in getattr(self, "_provenance", set()))
        return Payload(directory, manifest, source, error, builtin,
                       "; ".join(problems), hub_meta, grant, provenance)

    def validate(self, directory: Path) -> list[str]:
        try:
            manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return [str(exc)]
        return validate_manifest(manifest, directory)

    def create(self, name: str, risk: str = "passive") -> tuple[Payload | None, str]:
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        if not ID_RE.match(slug):
            return None, "name must produce a 2-48 character slug"
        directory = self.paths.payloads_user / slug
        if directory.exists():
            return None, "a payload with that id already exists"
        directory.mkdir(parents=True)
        manifest = {
            "id": slug,
            "name": name.strip() or slug,
            "version": "0.1.0",
            "author": "operator",
            "description": "New local payload. Edit main.py and manifest.json.",
            "category": "custom",
            "targets": [],
            "risk": risk,
            "timeout": 60,
            "entry": "main.py",
            "requires": [],
            "args": [],
        }
        (directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n",
                                                  encoding="utf-8")
        (directory / "main.py").write_text(TEMPLATE, encoding="utf-8")
        return self._load(directory, False), slug

    def save_source(self, payload: Payload, text: str) -> bool:
        if payload.builtin:
            return False
        entry = Path(str(payload.manifest.get("entry", "main.py")))
        if entry.is_absolute() or ".." in entry.parts or "\\" in str(entry):
            return False
        try:
            root = payload.path.resolve()
            target = (payload.path / entry).resolve()
            if root not in target.parents:
                return False
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            return True
        except OSError:
            return False

    def save_manifest(self, payload: Payload, data: dict) -> tuple[bool, str]:
        if payload.builtin:
            return False, "built-in payloads are read-only"
        if not isinstance(data, dict):
            return False, "manifest must be a JSON object"
        if str(data.get("id") or "") != payload.id:
            return False, "manifest id cannot be changed"
        problems = validate_manifest(data, payload.path)
        if problems:
            return False, "; ".join(problems)
        try:
            (payload.path / "manifest.json").write_text(json.dumps(data, indent=2) + "\n",
                                                       encoding="utf-8")
            return True, "saved"
        except OSError as exc:
            return False, str(exc)

    def delete(self, payload: Payload) -> tuple[bool, str]:
        if payload.builtin:
            return False, "built-in payloads cannot be deleted"
        root = self.paths.payloads_user.resolve()
        try:
            target = payload.path.resolve()
            if target.parent != root:
                return False, "refusing to delete outside the payload folder"
            was_hub = payload.hub
            shutil.rmtree(target)
            if was_hub:
                revoke_grant(self.paths, payload.id)
            return True, "deleted"
        except OSError as exc:
            return False, str(exc)

    def import_path(self, source: str) -> tuple[bool, str]:
        src = Path(source).expanduser()
        if not src.exists():
            return False, f"not found: {src}"
        if src.is_dir():
            return self._import_dir(src)
        if src.suffix.lower() == ".zip":
            return self._import_zip(src)
        if src.is_file():
            return self._import_single(src)
        return False, "unsupported import source"

    def _import_dir(self, src: Path) -> tuple[bool, str]:
        problems = self.validate(src)
        if problems:
            return False, "; ".join(problems)
        if any(path.is_symlink() for path in src.rglob("*")):
            return False, "source contains symlinks"
        slug = src.name
        dest = self.paths.payloads_user / slug
        if dest.exists():
            return False, f"{slug} already exists"
        shutil.copytree(src, dest)
        _normalise_tree(dest)
        return True, f"imported {slug}"

    def _import_zip(self, src: Path) -> tuple[bool, str]:
        temp = Path(tempfile.mkdtemp(prefix=".import-",
                                     dir=str(self.paths.payloads_user)))
        try:
            with zipfile.ZipFile(src) as zf:
                names = zf.namelist()
                if len(names) > 512:
                    return False, "zip has too many entries"
                if not any(n.endswith("manifest.json") for n in names):
                    return False, "zip contains no manifest.json"
                root = ""
                mf = next(n for n in names if n.endswith("manifest.json"))
                if "/" in mf:
                    root = mf.rsplit("/", 1)[0] + "/"
                try:
                    manifest = json.loads(zf.read(mf).decode("utf-8"))
                except (ValueError, UnicodeDecodeError) as exc:
                    return False, f"zip manifest is invalid: {exc}"
                if not isinstance(manifest, dict):
                    return False, "zip manifest is not a JSON object"
                slug = str(manifest.get("id", ""))
                if not ID_RE.match(slug):
                    return False, "zip manifest id is invalid"
                dest = self.paths.payloads_user / slug
                if dest.exists():
                    return False, f"{slug} already exists"
                total = 0
                for name in names:
                    if not name.startswith(root) or name.endswith("/"):
                        continue
                    rel = name[len(root):]
                    if rel.startswith("/") or ".." in Path(rel).parts:
                        return False, "unsafe path in zip"
                    total += int(zf.getinfo(name).file_size)
                    if total > 32 * 1024 * 1024:
                        return False, "zip exceeds the uncompressed size limit"
                    target = temp / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(name) as fh, open(target, "wb") as out:
                        shutil.copyfileobj(fh, out)
            problems = self.validate(temp)
            if problems:
                return False, "; ".join(problems)
            _normalise_tree(temp)
            temp.replace(dest)
            return True, f"imported {slug}"
        except (OSError, ValueError, RuntimeError, zipfile.BadZipFile,
                NotImplementedError) as exc:
            return False, str(exc)
        finally:
            if temp.exists():
                shutil.rmtree(temp, ignore_errors=True)

    def _import_single(self, src: Path) -> tuple[bool, str]:
        if src.name != "manifest.json":
            return False, "import needs a payload folder or .zip"
        return self._import_dir(src.parent)


def _normalise_tree(root: Path) -> None:
    for path in root.rglob("*"):
        try:
            if path.is_dir():
                mode = 0o755
            else:
                mode = 0o755 if path.stat().st_mode & 0o111 else 0o644
            path.chmod(mode)
            if os.geteuid() == 0:
                os.chown(path, 0, 0)
        except OSError:
            pass


TEMPLATE = '''"""CINDER payload.

The SDK is deliberately small.  Read docs/payload-api.md before using active
helpers; dry-run mode is enforced by the runtime for active operations.
"""

import cinder_api as api


def main():
    api.log("hello from a new payload")
    if api.dry_run():
        api.log("dry-run: no traffic will be sent")
    api.progress(100, "done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''
