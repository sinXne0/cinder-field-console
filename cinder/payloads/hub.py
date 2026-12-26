"""Signed Payload Hub.

The Hub is a GitHub-hosted catalog of optional payloads.  Trust comes from two
independent checks before anything is written under ``payloads_user``:

1. ``catalog.json`` must carry a detached OpenSSL signature made by the CINDER
   Hub key (public half bundled at ``cinder/data/hub-signing.pem``).
2. Every downloaded file must match the SHA-256 and size recorded in that
   signed catalog.

Each catalog entry pins an exact payload version and its manifest.  The entry
also declares the SDK scopes (``radio``, ``net``, ``fs``) granted to the
payload; the runner passes that grant to ``cinder_api`` and the SDK refuses
helpers outside it.  Nothing is downloaded, installed or overwritten until the
operator confirms on the Hub screen.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from .store import ID_RE, RISKS, SCOPES, validate_manifest

DEFAULT_URL = (
    "https://raw.githubusercontent.com/sinXne0/cinder-field-console/"
    "master/hub/catalog.json"
)
SCHEMA = 1
MAX_CATALOG_BYTES = 2 * 1024 * 1024
MAX_SIGNATURE_BYTES = 16 * 1024
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_FILES = 64
USER_AGENT = "CINDER-payload-hub/1"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
PUBLIC_KEY = Path(__file__).resolve().parent.parent / "data" / "hub-signing.pem"
#: Metadata file written locally after a verified install.  It is deliberately
#: outside the signed file list so the grant cannot be widened by the payload.
META_NAME = "hub-meta.json"


class HubError(Exception):
    """A user-facing reason the catalog or a payload cannot be trusted."""


def _log(job, text: str) -> None:
    if job is not None:
        try:
            job.log(text)
        except Exception:
            pass


def _progress(job, fraction: float, text: str = "") -> None:
    if job is not None:
        try:
            job.progress(fraction, text)
        except Exception:
            pass


def catalog_url(settings) -> str:
    value = str(getattr(settings, "payload_hub_url", "") or "").strip()
    return value or DEFAULT_URL


def public_key_path() -> Path:
    # Test/tooling override only for unprivileged callers; the device service
    # runs as root and must trust only the bundled key.
    override = os.environ.get("CINDER_HUB_PUBKEY")
    if override and os.geteuid() != 0:
        return Path(override)
    return PUBLIC_KEY


def fetch_bytes(url: str, timeout: float = 30.0,
                max_bytes: int = MAX_FILE_BYTES) -> bytes:
    """Download one HTTPS URL with a hard size cap."""
    if not str(url).startswith(("https://", "http://")):
        raise HubError("Hub URLs must use http(s)")
    request = urllib.request.Request(
        str(url),
        headers={"User-Agent": USER_AGENT, "Cache-Control": "no-cache"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            data = response.read(max_bytes + 1)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise HubError(f"download failed: {exc}") from exc
    if len(data) > max_bytes:
        raise HubError("download exceeds the size limit")
    return data


def _openssl() -> str:
    found = shutil.which("openssl")
    if not found:
        raise HubError("openssl is required to verify Hub signatures")
    return found


def verify_signature(data: bytes, signature: bytes,
                     key_path: Path | None = None) -> bool:
    """Verify a detached SHA-256 signature with the bundled public key."""
    key = key_path or public_key_path()
    if not key.is_file():
        raise HubError(f"Hub public key missing: {key}")
    if not signature:
        raise HubError("catalog signature is empty")
    with tempfile.TemporaryDirectory(prefix="cinder-hub-") as tmp:
        catalog = Path(tmp) / "catalog.json"
        sig = Path(tmp) / "catalog.json.sig"
        catalog.write_bytes(data)
        sig.write_bytes(signature)
        try:
            result = subprocess.run(
                [_openssl(), "dgst", "-sha256", "-verify", str(key),
                 "-signature", str(sig), str(catalog)],
                capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.SubprocessError) as exc:
            raise HubError(f"openssl failed: {exc}") from exc
    return result.returncode == 0


def catalog_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_relative(path: str) -> bool:
    value = Path(str(path))
    return bool(path) and not value.is_absolute() and ".." not in value.parts \
        and not str(path).startswith("/")


def _validate_file(item: dict, seen: set[str]) -> list[str]:
    problems = []
    if not isinstance(item, dict):
        return ["file entry must be an object"]
    path = str(item.get("path", ""))
    if not _safe_relative(path):
        problems.append(f"unsafe file path: {path!r}")
    elif path in seen:
        problems.append(f"duplicate file path: {path}")
    else:
        seen.add(path)
    if not str(item.get("url", "")).startswith(("https://", "http://")):
        problems.append(f"file URL must be http(s): {path}")
    if not SHA256_RE.match(str(item.get("sha256", ""))):
        problems.append(f"bad sha256: {path}")
    try:
        size = int(item.get("size", -1))
    except (TypeError, ValueError):
        size = -1
    if size < 0 or size > MAX_FILE_BYTES:
        problems.append(f"bad size: {path}")
    return problems


def validate_entry(entry: dict) -> list[str]:
    """Validate one signed catalog entry before trusting its file list."""
    if not isinstance(entry, dict):
        return ["catalog entry must be an object"]
    problems = []
    if not ID_RE.match(str(entry.get("id", ""))):
        problems.append("entry id is invalid")
    raw_entry = entry.get("entry", "main.py")
    if (not isinstance(raw_entry, str) or not raw_entry or "\\" in raw_entry
            or Path(raw_entry).is_absolute() or ".." in Path(raw_entry).parts):
        problems.append("entry path is unsafe")
    requires = entry.get("requires")
    if requires is not None and (
            not isinstance(requires, list)
            or any(not isinstance(value, str) for value in requires)):
        problems.append("entry requires must be a list of strings")
    changelog = entry.get("changelog")
    if changelog is not None and not isinstance(changelog, (str, list)):
        problems.append("entry changelog must be text or a list")
    for key in ("name", "version"):
        if not isinstance(entry.get(key), str) or not entry.get(key):
            problems.append(f"entry {key} is required")
    if entry.get("risk") not in RISKS:
        problems.append("entry risk must be passive or active")
    scopes = entry.get("scopes")
    if not isinstance(scopes, list) or any(not isinstance(v, str) for v in scopes):
        problems.append("entry scopes must be a list of strings")
    else:
        unknown = [name for name in scopes if name not in SCOPES]
        if unknown:
            problems.append("unknown scope: " + ", ".join(unknown))
    files = entry.get("files")
    if not isinstance(files, list) or not files:
        problems.append("entry files must be a non-empty list")
        return problems
    if len(files) > MAX_FILES:
        problems.append("entry has too many files")
    seen: set[str] = set()
    for item in files:
        problems += _validate_file(item, seen)
    entry_path = str(entry.get("manifest", "manifest.json"))
    if entry_path not in seen:
        problems.append("manifest.json must be one of the signed files")
    if str(entry.get("entry", "main.py")) not in seen:
        problems.append("entry file must be one of the signed files")
    return problems


def parse_catalog(data: bytes) -> dict:
    try:
        catalog = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise HubError(f"catalog is not valid JSON: {exc}") from exc
    if not isinstance(catalog, dict):
        raise HubError("catalog must be a JSON object")
    if catalog.get("schema") != SCHEMA:
        raise HubError(f"unsupported catalog schema: {catalog.get('schema')!r}")
    payloads = catalog.get("payloads")
    if not isinstance(payloads, list):
        raise HubError("catalog payloads must be a list")
    problems: list[str] = []
    ids: set[str] = set()
    for entry in payloads:
        problems += validate_entry(entry)
        if isinstance(entry, dict):
            entry_id = str(entry.get("id", ""))
            if entry_id in ids:
                problems.append(f"duplicate entry id: {entry_id}")
            ids.add(entry_id)
    if problems:
        raise HubError("; ".join(problems))
    return catalog


def _read(reader, url: str, max_bytes: int) -> bytes:
    try:
        return reader(url, max_bytes=max_bytes)
    except TypeError:
        return reader(url)


def _local_catalog(paths) -> tuple[bytes, bytes] | None:
    """Return a bundled catalog and signature when the network is unavailable."""
    root = Path(getattr(paths, "app", "")) / "hub"
    if not str(getattr(paths, "app", "") or ""):
        root = Path(paths.payloads_builtin).parent / "hub"
    catalog = root / "catalog.json"
    signature = root / "catalog.json.sig"
    if not catalog.is_file() or not signature.is_file():
        return None
    try:
        return catalog.read_bytes(), signature.read_bytes()
    except OSError:
        return None


def load_catalog(paths, settings, job=None, fetch=None) -> dict:
    """Fetch, verify and parse the signed catalog.

    If the network is unavailable, a signed catalog bundled with Cinder is
    used so the Hub remains browsable.  Installs still require the network.
    """
    url = catalog_url(settings)
    reader = fetch or fetch_bytes
    _log(job, f"$ catalog {url}")
    offline = False
    try:
        data = _read(reader, url, MAX_CATALOG_BYTES)
        signature = _read(reader, url + ".sig", MAX_SIGNATURE_BYTES)
    except HubError:
        bundled = _local_catalog(paths)
        if bundled is None:
            raise
        data, signature = bundled
        offline = True
        _log(job, "!network unavailable; using bundled catalog")
    if not verify_signature(data, signature):
        raise HubError("catalog signature does not match the CINDER Hub key")
    _log(job, "+ signature verified")
    catalog = parse_catalog(data)
    catalog["_sha256"] = catalog_digest(data)
    catalog["_url"] = url
    catalog["_offline"] = offline
    _log(job, f"+ {len(catalog['payloads'])} payloads"
             + (" (offline)" if offline else ""))
    return catalog


def _version_tuple(value: str) -> tuple:
    return tuple(int(part) for part in re.findall(r"\d+", str(value))[:4])


def installed(paths) -> dict[str, dict]:
    """Return locally installed Hub payloads keyed by id."""
    rows: dict[str, dict] = {}
    root = Path(paths.payloads_user)
    if not root.is_dir():
        return rows
    for directory in sorted(root.iterdir()):
        if not directory.is_dir() or directory.name.startswith("."):
            continue
        try:
            meta = json.loads((directory / META_NAME).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict):
            continue
        entry_id = str(meta.get("id") or directory.name)
        rows[entry_id] = meta
    return rows


def state_for(entry: dict, metas: dict[str, dict]) -> str:
    """Return ``installed``, ``update``, ``older`` or ``new``."""
    meta = metas.get(str(entry.get("id", "")))
    if not meta:
        return "new"
    current = str(meta.get("version", "0"))
    offered = str(entry.get("version", "0"))
    if _version_tuple(offered) == _version_tuple(current):
        return "installed"
    return "update" if _version_tuple(offered) > _version_tuple(current) else "older"


def uninstall(paths, entry_id: str) -> tuple[bool, str]:
    """Remove a Hub-installed payload and revoke its stored scope grant."""
    eid = str(entry_id or "")
    if not ID_RE.match(eid):
        return False, "invalid payload id"
    root = Path(paths.payloads_user)
    dest = (root / eid).resolve()
    try:
        if dest.parent != root.resolve():
            return False, "unsafe payload path"
    except OSError:
        return False, "unsafe payload path"
    if not dest.is_dir():
        return False, f"{eid} is not installed"
    try:
        meta = json.loads((dest / META_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    if not isinstance(meta, dict) or not meta.get("hub"):
        return False, "not a Hub-installed payload"
    try:
        shutil.rmtree(dest)
    except OSError as exc:
        return False, f"uninstall failed: {exc}"
    try:
        from .store import revoke_grant
        revoke_grant(paths, eid)
    except Exception:  # noqa: BLE001 - removal already succeeded
        pass
    return True, f"uninstalled {eid}"


def preflight(paths, entry: dict) -> dict:
    """Check declared requirements before downloading a Hub payload."""
    from ..hardware.capability import tool

    rows: list[dict] = []
    installed_rows = installed(paths)
    builtin = Path(paths.payloads_builtin)
    user = Path(paths.payloads_user)
    for raw in entry.get("requires") or []:
        text = str(raw or "").strip()
        if not text:
            continue
        kind = "tool"
        name = text
        if text.startswith("payload:"):
            kind, name = "payload", text.split(":", 1)[1].strip()
        elif text.startswith("tool:"):
            kind, name = "tool", text.split(":", 1)[1].strip()
        elif (text in installed_rows or (builtin / text).is_dir()
              or (user / text).is_dir()):
            kind = "payload"
        if kind == "payload":
            ok = ((user / name).is_dir() or (builtin / name).is_dir())
            detail = "installed payload" if ok else "install payload " + name
        else:
            path = tool(name)
            ok = path is not None
            detail = path or "missing tool " + name
        rows.append({"kind": kind, "name": name, "ok": bool(ok),
                     "detail": detail})
    missing = [row["name"] for row in rows if not row["ok"]]
    return {"ok": not missing, "requirements": rows, "missing": missing}


def changelog_lines(entry: dict) -> list[str]:
    raw = entry.get("changelog") or entry.get("release_notes") or ""
    if isinstance(raw, list):
        return [str(line) for line in raw]
    return str(raw).splitlines()


def _stage(paths) -> Path:
    root = Path(paths.data) / ".hub-staging"
    root.mkdir(parents=True, exist_ok=True)
    try:
        root.chmod(0o700)
    except OSError:
        pass
    return root


def _write_file(root: Path, relative: str, data: bytes) -> Path:
    target = (root / relative).resolve()
    base = root.resolve()
    if base not in target.parents and target != base:
        raise HubError(f"unsafe file path: {relative}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def _read_manifest(root: Path, entry: dict) -> dict:
    path = root / str(entry.get("manifest", "manifest.json"))
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise HubError(f"manifest is not valid JSON: {exc}") from exc
    if not isinstance(manifest, dict):
        raise HubError("manifest must be a JSON object")
    problems = validate_manifest(manifest, root)
    if problems:
        raise HubError("; ".join(problems))
    if str(manifest.get("id")) != str(entry.get("id")):
        raise HubError("manifest id does not match the signed catalog")
    if str(manifest.get("version")) != str(entry.get("version")):
        raise HubError("manifest version does not match the signed catalog")
    if manifest.get("risk") != entry.get("risk"):
        raise HubError("manifest risk does not match the signed catalog")
    declared = manifest.get("scopes")
    if declared is not None:
        if sorted(str(v) for v in declared) != sorted(str(v) for v in entry["scopes"]):
            raise HubError("manifest scopes do not match the signed catalog")
    return manifest


def _catalog_entry_matches(catalog, entry: dict, digest: str) -> list[str]:
    if not isinstance(catalog, dict):
        return ["verified catalog is missing"]
    problems = []
    catalog_digest = str(catalog.get("_sha256") or "")
    if not SHA256_RE.match(catalog_digest):
        return ["catalog digest is missing"]
    if str(digest) != catalog_digest:
        return ["catalog digest does not match the verified catalog"]
    rows = catalog.get("payloads")
    if not isinstance(rows, list) or not any(
            isinstance(row, dict) and row == entry for row in rows):
        problems.append("entry is not in the verified catalog")
    return problems


def install(paths, entry: dict, digest: str, fetch=None, job=None,
            catalog: dict | None = None) -> tuple[bool, str]:
    """Download, verify and atomically install one signed catalog entry."""
    problems = validate_entry(entry)
    if catalog is not None:
        problems += _catalog_entry_matches(catalog, entry, digest)
    elif not SHA256_RE.match(str(digest)):
        problems.append("catalog digest is invalid")
    if problems:
        return False, "; ".join(problems)
    requirements = preflight(paths, entry)
    if not requirements["ok"]:
        message = "missing requirements: " + ", ".join(requirements["missing"])
        _log(job, "!" + message)
        return False, message
    reader = fetch or fetch_bytes
    stage = _stage(paths)
    entry_id = str(entry["id"])
    token = f"{entry_id}-{os.getpid()}-{int(time.time() * 1000)}"
    tmp = stage / token
    backup = stage / ("backup-" + token)
    dest = Path(paths.payloads_user) / entry_id
    try:
        tmp.mkdir(parents=True)
        files = entry["files"]
        for index, item in enumerate(files):
            relative = str(item["path"])
            _log(job, f"$ get {relative}")
            data = _read(reader, str(item["url"]), MAX_FILE_BYTES)
            if len(data) != int(item["size"]):
                raise HubError(f"size mismatch: {relative}")
            actual = hashlib.sha256(data).hexdigest()
            if actual != str(item["sha256"]):
                raise HubError(f"checksum mismatch: {relative}")
            _write_file(tmp, relative, data)
            _progress(job, 0.1 + 0.75 * (index + 1) / len(files),
                      f"verified {index + 1}/{len(files)}")
        _read_manifest(tmp, entry)
        meta = {
            "hub": True,
            "id": entry_id,
            "version": str(entry["version"]),
            "scopes": [str(v) for v in entry["scopes"]],
            "catalog_sha256": digest,
            "catalog_url": str(entry.get("source", "")),
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        (tmp / META_NAME).write_text(json.dumps(meta, indent=2) + "\n",
                                     encoding="utf-8")
        _progress(job, 0.9, "installing")
        if backup.exists():
            shutil.rmtree(backup)
        keep_backup = False
        moved = False
        if dest.exists():
            dest.replace(backup)
            moved = True
        try:
            tmp.replace(dest)
        except OSError as exc:
            if moved and backup.exists():
                try:
                    backup.replace(dest)
                    moved = False
                except OSError as restore_exc:
                    keep_backup = True
                    _log(job, f"!restore failed; old payload kept at {backup}")
                    raise HubError(
                        f"install failed and restore failed: {restore_exc}") from exc
            raise
        try:
            from .store import record_grant
            record_grant(paths, entry_id, entry.get("scopes") or [],
                         str(entry["version"]), digest)
        except Exception as exc:
            _log(job, "!could not record scope grant: " + str(exc))
            shutil.rmtree(dest, ignore_errors=True)
            if moved and backup.exists():
                try:
                    backup.replace(dest)
                    moved = False
                except OSError as restore_exc:
                    keep_backup = True
                    _log(job, f"!restore failed; old payload kept at {backup}")
                    raise HubError(
                        f"grant failed and restore failed: {restore_exc}") from exc
            raise HubError(f"could not record scope grant: {exc}") from exc
        if backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        _progress(job, 1.0, "installed")
        _log(job, f"+ installed {entry_id} {entry['version']}")
        return True, f"installed {entry_id} {entry['version']}"
    except HubError as exc:
        _log(job, "!" + str(exc))
        return False, str(exc)
    except OSError as exc:
        _log(job, "!" + str(exc))
        return False, str(exc)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
        if backup.exists() and not keep_backup:
            shutil.rmtree(backup, ignore_errors=True)
