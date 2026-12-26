#!/usr/bin/env python3
"""Build a Cinder sub-GHz pack ZIP and catalog entry.

Examples:

    python3 tools/make-subghz-pack.py ~/Flipper/Sub-GHz \
        -o flipper-subghz.zip --name "Flipper Sub-GHz" --catalog packs.json

    python3 tools/make-subghz-pack.py ~/hackrf-captures \
        -o hackrf-pack.zip --name "HackRF captures" --version 2026.12

Upload the ZIP and packs.json to GitHub Pages, raw GitHub or any HTTPS host,
then set the catalog URL in Cinder: Field -> Sub-GHz -> Pack store -> Catalog URL.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path

SUFFIXES = {".sub", ".raw", ".iq", ".bin", ".complex", ".cs8"}


def build(source: Path, output: Path, name: str, version: str) -> dict:
    if not source.is_dir():
        raise SystemExit(f"source folder not found: {source}")
    files = sorted(
        path for path in source.rglob("*")
        if path.is_file() and path.suffix.lower() in SUFFIXES)
    if not files:
        raise SystemExit("no .sub/.raw/.iq/.bin/.complex files found")
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".pack-", suffix=".zip",
                               dir=str(output.parent))
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in files:
                archive.write(path, path.relative_to(source).as_posix())
        os.replace(tmp, output)
        tmp = None
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    data = output.read_bytes()
    return {
        "name": name,
        "version": version,
        "url": output.name,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
        "count": len(files),
    }


def merge_catalog(path: Path, entry: dict) -> None:
    try:
        catalog = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        catalog = {"packs": []}
    if not isinstance(catalog, dict):
        raise SystemExit(f"catalog is not a JSON object: {path}")
    packs = catalog.get("packs")
    if not isinstance(packs, list):
        packs = []
    packs = [row for row in packs
             if not (isinstance(row, dict)
                     and row.get("name") == entry["name"]
                     and row.get("version") == entry["version"])]
    packs.append(entry)
    catalog["packs"] = packs
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".packs-", suffix=".tmp",
                               dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(catalog, indent=2) + "\n")
        os.replace(tmp, path)
        tmp = None
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="folder with .sub/.raw/.iq files")
    parser.add_argument("-o", "--output", type=Path, default=Path("subghz-pack.zip"))
    parser.add_argument("--name", default=None)
    parser.add_argument("--version", default="1.0")
    parser.add_argument("--catalog", type=Path, default=None,
                        help="append/update this packs.json catalog")
    args = parser.parse_args()

    entry = build(args.source, args.output, args.name or args.source.name,
                  args.version)
    if args.catalog:
        merge_catalog(args.catalog, entry)
        entry["catalog"] = str(args.catalog)
    print(json.dumps(entry, indent=2))
    print(f"\nWrote {args.output} ({entry['size']} bytes, {entry['count']} signals)",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
