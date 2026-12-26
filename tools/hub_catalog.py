#!/usr/bin/env python3
"""Build, sign and verify the signed Payload Hub catalog.

    ./tools/hub_catalog.py                 # build + sign + verify
    ./tools/hub_catalog.py --verify-only   # verify the committed catalog
    ./tools/hub_catalog.py --check         # validate payloads/ manifests only
    ./tools/hub_catalog.py --stale         # fail if catalog.json is out of date
    ./tools/hub_catalog.py --key ~/.config/cinder/hub-signing-key.pem

The private key is never committed.  The public half lives at
``cinder/data/hub-signing.pem`` and is bundled with CINDER.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cinder.payloads.store import SCOPES, validate_manifest  # noqa: E402

DEFAULT_BASE = (
    "https://raw.githubusercontent.com/sinXne0/cinder-field-console/master"
)
DEFAULT_KEY = Path.home() / ".config" / "cinder" / "hub-signing-key.pem"
DEFAULT_PUBLIC = ROOT / "cinder" / "data" / "hub-signing.pem"
DEFAULT_OUTPUT = ROOT / "hub" / "catalog.json"
SKIP_DIRS = {"__pycache__", ".git", ".pytest_cache", ".ruff_cache"}
SKIP_SUFFIXES = {".pyc", ".pyo"}

RADIO_CATEGORIES = {"wireless", "wifi", "bluetooth"}
NET_CATEGORIES = {"network", "recon", "osint", "iot"}


def _scopes(manifest: dict, source: str) -> list[str]:
    declared = manifest.get("scopes")
    if isinstance(declared, list):
        return sorted({str(value) for value in declared if value in SCOPES})
    found = set()
    category = str(manifest.get("category", "")).strip().lower()
    targets = {str(value).lower() for value in manifest.get("targets") or []}
    if category in RADIO_CATEGORIES or targets & {"wifi", "bluetooth"} \
            or "wifi_networks(" in source or "bluetooth_devices(" in source:
        found.add("radio")
    if category in NET_CATEGORIES or any(
            marker in source for marker in
            ("http_get(", "tcp_connect(", "tls_expiry(")):
        found.add("net")
    if "write_text(" in source or "read_text(" in source:
        found.add("fs")
    return sorted(found & set(SCOPES))


def _payload_files(directory: Path) -> list[Path]:
    rows = []
    for path in sorted(directory.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix in SKIP_SUFFIXES or path.name.startswith("."):
            continue
        rows.append(path)
    return rows


def _entry(directory: Path, base: str) -> dict | None:
    try:
        manifest = json.loads(
            (directory / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"skip {directory.name}: {exc}", file=sys.stderr)
        return None
    if not isinstance(manifest, dict):
        print(f"skip {directory.name}: manifest is not an object",
              file=sys.stderr)
        return None
    problems = validate_manifest(manifest, directory)
    if problems:
        print(f"skip {directory.name}: {'; '.join(problems)}", file=sys.stderr)
        return None
    payload_id = str(manifest["id"])
    source = ""
    for path in directory.rglob("*.py"):
        try:
            source += path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
    files = []
    for path in _payload_files(directory):
        data = path.read_bytes()
        relative = path.relative_to(directory).as_posix()
        files.append({
            "path": relative,
            "url": f"{base}/payloads/{payload_id}/{urllib.parse.quote(relative)}",
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
    try:
        timeout = max(1, min(600, int(manifest.get("timeout", 60) or 60)))
    except (TypeError, ValueError):
        timeout = 60
    requires = manifest.get("requires")
    if not isinstance(requires, list):
        requires = []
    entry = {
        "id": payload_id,
        "name": str(manifest.get("name", payload_id)),
        "version": str(manifest.get("version", "0.0.0")),
        "description": str(manifest.get("description", "")),
        "risk": str(manifest.get("risk", "passive")),
        "category": str(manifest.get("category", "custom")),
        "targets": [str(value) for value in manifest.get("targets") or []],
        "requires": [str(value) for value in requires],
        "timeout": timeout,
        "entry": str(manifest.get("entry", "main.py")),
        "manifest": "manifest.json",
        "scopes": _scopes(manifest, source),
        "files": files,
    }
    changelog = manifest.get("changelog")
    if isinstance(changelog, (str, list)):
        entry["changelog"] = changelog
    return entry


def build(base: str) -> dict:
    payloads_root = ROOT / "payloads"
    entries = []
    for directory in sorted(p for p in payloads_root.iterdir() if p.is_dir()):
        entry = _entry(directory, base)
        if entry is not None:
            entries.append(entry)
    entries.sort(key=lambda entry: (entry["name"].lower(), entry["id"]))
    return {
        "schema": 1,
        "generated": datetime.datetime.now(
            datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": base,
        "payloads": entries,
    }


def _payload_dirs(selection) -> list[Path]:
    if not selection:
        root = ROOT / "payloads"
        if not root.is_dir():
            return []
        return sorted(path for path in root.iterdir() if path.is_dir())
    directories = []
    for raw in selection:
        path = Path(raw)
        if not path.is_absolute():
            path = ROOT / path
        if not path.exists():
            path = ROOT / "payloads" / raw
        directories.append(path)
    return directories


def check(selection) -> int:
    """Validate payload manifests without needing the signing key."""
    directories = _payload_dirs(selection)
    if not directories:
        print("no payload directories found", file=sys.stderr)
        return 1
    ok = 0
    failed = 0
    for directory in directories:
        if not directory.is_dir():
            print(f"FAIL {directory.name}: not a directory", file=sys.stderr)
            failed += 1
            continue
        manifest_file = directory / "manifest.json"
        if not manifest_file.is_file():
            print(f"FAIL {directory.name}: missing manifest.json", file=sys.stderr)
            failed += 1
            continue
        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"FAIL {directory.name}: {exc}", file=sys.stderr)
            failed += 1
            continue
        problems = validate_manifest(manifest, directory)
        if problems:
            print(f"FAIL {directory.name}: {'; '.join(problems)}", file=sys.stderr)
            failed += 1
            continue
        print(f"ok   {manifest['id']}  {manifest.get('name', '')} "
              f"v{manifest.get('version', '?')}")
        ok += 1
    print(f"==> {ok} valid, {failed} failed")
    return 0 if failed == 0 else 1


def stale(output: Path, base: str) -> int:
    """Fail when the committed catalog does not match payloads/."""
    if not output.is_file():
        print(f"stale: catalog not found: {output}", file=sys.stderr)
        return 1
    try:
        committed = json.loads(output.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"stale: cannot read {output}: {exc}", file=sys.stderr)
        return 1
    if not isinstance(committed, dict):
        print(f"stale: {output} is not a JSON object", file=sys.stderr)
        return 1
    rows = committed.get("payloads")
    if not isinstance(rows, list):
        print(f"stale: {output} payloads is not a list", file=sys.stderr)
        return 1
    current = build(base)
    old = {str(entry.get("id")): entry
           for entry in rows if isinstance(entry, dict)}
    new = {str(entry["id"]): entry for entry in current["payloads"]}
    added = sorted(new.keys() - old.keys())
    removed = sorted(old.keys() - new.keys())
    changed = sorted(key for key in new.keys() & old.keys()
                     if new[key] != old[key])
    source_changed = committed.get("source") != current["source"]
    if not (added or removed or changed or source_changed):
        print(f"==> catalog is up to date ({len(new)} payloads)")
        return 0
    print("stale: hub/catalog.json does not match payloads/", file=sys.stderr)
    for label, values in (("added", added), ("removed", removed),
                          ("changed", changed)):
        if values:
            print(f"  {label}: {', '.join(values)}", file=sys.stderr)
    if source_changed:
        print(f"  source: {committed.get('source')!r} -> {current['source']!r}",
              file=sys.stderr)
    print("Run ./tools/hub_catalog.py to rebuild and sign it.", file=sys.stderr)
    return 1


def _openssl() -> str:
    found = shutil.which("openssl")
    if not found:
        raise SystemExit("openssl is required")
    return found


def sign(catalog: Path, key: Path) -> Path:
    if not key.is_file():
        raise SystemExit(f"private key not found: {key}")
    signature = catalog.with_name(catalog.name + ".sig")
    result = subprocess.run(
        [_openssl(), "dgst", "-sha256", "-sign", str(key),
         "-out", str(signature), str(catalog)],
        capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(f"sign failed: {result.stderr.strip()}")
    print(f"==> signed  {signature}")
    return signature


def verify(catalog: Path, public: Path) -> None:
    signature = catalog.with_name(catalog.name + ".sig")
    if not signature.is_file():
        raise SystemExit(f"signature not found: {signature}")
    if not public.is_file():
        raise SystemExit(f"public key not found: {public}")
    result = subprocess.run(
        [_openssl(), "dgst", "-sha256", "-verify", str(public),
         "-signature", str(signature), str(catalog)],
        capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(f"verify failed: {result.stderr.strip()}")
    print(f"==> verified {catalog} with {public}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", action="store_true",
                        help="rebuild catalog.json from payloads/")
    parser.add_argument("--sign", action="store_true",
                        help="sign the catalog with the private key")
    parser.add_argument("--verify-only", action="store_true",
                        help="only verify the existing catalog")
    parser.add_argument("--check", nargs="*", metavar="PAYLOAD",
                        help="validate payload manifests (all, or the named dirs)")
    parser.add_argument("--stale", action="store_true",
                        help="fail if the committed catalog is out of date")
    parser.add_argument("--base-url", default=DEFAULT_BASE)
    parser.add_argument("--key", type=Path, default=DEFAULT_KEY)
    parser.add_argument("--public", type=Path, default=DEFAULT_PUBLIC)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    if args.check is not None:
        return check(args.check)
    if args.stale:
        return stale(args.output, args.base_url.rstrip("/"))

    if args.verify_only:
        verify(args.output, args.public)
        return 0

    do_build = args.build or not (args.sign and not args.build)
    if do_build:
        catalog = build(args.base_url.rstrip("/"))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(catalog, indent=2, sort_keys=True) + "\n",
            encoding="utf-8")
        print(f"==> wrote   {args.output} ({len(catalog['payloads'])} payloads)")
    if do_build or args.sign:
        sign(args.output, args.key)
    verify(args.output, args.public)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
