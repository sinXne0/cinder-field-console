"""Payload folders, manifests and safe import/export."""

from __future__ import annotations

import json
import os
import re
import shutil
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
    if directory is not None:
        entry = directory / str(manifest.get("entry", "main.py"))
        if not entry.exists():
            problems.append(f"missing entry: {entry.name}")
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
        value = self.manifest.get("scopes")
        if isinstance(value, list) and value:
            return [str(v) for v in value]
        meta = self.hub_meta or {}
        value = meta.get("scopes")
        return [str(v) for v in value] if isinstance(value, list) else []

    @property
    def hub(self) -> bool:
        return bool(self.hub_meta) or self.manifest.get("hub") is True

    @property
    def managed_scopes(self) -> list[str] | None:
        """Scopes to enforce, or ``None`` for an unrestricted local payload."""
        if self.hub or isinstance(self.manifest.get("scopes"), list):
            return self.scopes
        return None

    @property
    def valid(self) -> bool:
        return not self.error and not self.manifest_error


class PayloadStore:
    def __init__(self, paths: Paths):
        self.paths = paths
        paths.payloads_user.mkdir(parents=True, exist_ok=True)

    def scan(self) -> list[Payload]:
        rows: dict[str, Payload] = {}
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
        source_path = directory / str(manifest.get("entry", "main.py"))
        source = ""
        error = ""
        try:
            source = source_path.read_text(encoding="utf-8")
        except OSError:
            error = f"entry file missing: {source_path.name}"
        return Payload(directory, manifest, source, error, builtin,
                       "; ".join(problems), hub_meta)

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
        try:
            (payload.path / "main.py").write_text(text, encoding="utf-8")
            return True
        except OSError:
            return False

    def save_manifest(self, payload: Payload, data: dict) -> tuple[bool, str]:
        if payload.builtin:
            return False, "built-in payloads are read-only"
        if data.get("risk") not in RISKS:
            return False, "risk must be passive or active"
        try:
            (payload.path / "manifest.json").write_text(json.dumps(data, indent=2) + "\n",
                                                       encoding="utf-8")
            return True, "saved"
        except OSError as exc:
            return False, str(exc)

    def delete(self, payload: Payload) -> tuple[bool, str]:
        if payload.builtin:
            return False, "built-in payloads cannot be deleted"
        try:
            shutil.rmtree(payload.path)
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
        slug = src.name
        dest = self.paths.payloads_user / slug
        if dest.exists():
            return False, f"{slug} already exists"
        shutil.copytree(src, dest)
        return True, f"imported {slug}"

    def _import_zip(self, src: Path) -> tuple[bool, str]:
        try:
            with zipfile.ZipFile(src) as zf:
                names = zf.namelist()
                if not any(n.endswith("manifest.json") for n in names):
                    return False, "zip contains no manifest.json"
                root = ""
                mf = next(n for n in names if n.endswith("manifest.json"))
                if "/" in mf:
                    root = mf.rsplit("/", 1)[0] + "/"
                slug = Path(root.rstrip("/")).name if root else src.stem
                dest = self.paths.payloads_user / slug
                if dest.exists():
                    return False, f"{slug} already exists"
                dest.mkdir(parents=True)
                for name in names:
                    if not name.startswith(root) or name.endswith("/"):
                        continue
                    rel = name[len(root):]
                    if rel.startswith("/") or ".." in Path(rel).parts:
                        shutil.rmtree(dest, ignore_errors=True)
                        return False, "unsafe path in zip"
                    target = dest / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(name) as fh, open(target, "wb") as out:
                        shutil.copyfileobj(fh, out)
            problems = self.validate(dest)
            if problems:
                return False, "; ".join(problems)
            return True, f"imported {slug}"
        except (OSError, zipfile.BadZipFile) as exc:
            return False, str(exc)

    def _import_single(self, src: Path) -> tuple[bool, str]:
        if src.name != "manifest.json":
            return False, "import needs a payload folder or .zip"
        return self._import_dir(src.parent)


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
