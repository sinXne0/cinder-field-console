#!/usr/bin/env python3
"""Validate release metadata before publishing an OTA build.

Checks that the version is consistent across cinder/version.py,
pyproject.toml, CHANGELOG.md, README.md and docs/compatibility.md, that the
build date is an ISO date, and that performance budget documentation and the
bundled Hub public key exist.
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION_RE = re.compile(r'^__version__\s*=\s*"([^"]+)"', re.MULTILINE)
BUILD_RE = re.compile(r'^BUILD_DATE\s*=\s*"([^"]+)"', re.MULTILINE)
PYPROJECT_RE = re.compile(r'^version\s*=\s*"([^"]+)"', re.MULTILINE)


def check(root: Path = ROOT) -> list[tuple[bool, str]]:
    rows: list[tuple[bool, str]] = []

    def ok(condition: bool, message: str) -> None:
        rows.append((bool(condition), message))

    version_file = root / "cinder" / "version.py"
    try:
        text = version_file.read_text(encoding="utf-8")
    except OSError as exc:
        return [(False, f"cannot read {version_file}: {exc}")]
    match = VERSION_RE.search(text)
    if not match:
        rows.append((False, "cinder/version.py has no __version__"))
        version = ""
    else:
        version = match.group(1)
        ok(bool(re.fullmatch(r"\d+\.\d+\.\d+", version)),
           f"version format: {version}")
    build_match = BUILD_RE.search(text)
    build = build_match.group(1) if build_match else ""
    valid_date = False
    try:
        dt.date.fromisoformat(build)
        valid_date = True
    except ValueError:
        pass
    ok(valid_date, f"build date: {build or 'missing'}")
    if version:
        pyproject = root / "pyproject.toml"
        try:
            ptext = pyproject.read_text(encoding="utf-8")
        except OSError:
            ptext = ""
        pmatch = PYPROJECT_RE.search(ptext)
        ok(bool(pmatch and pmatch.group(1) == version),
           f"pyproject.toml version matches {version}")
        changelog = root / "CHANGELOG.md"
        try:
            ctext = changelog.read_text(encoding="utf-8")
        except OSError:
            ctext = ""
        ok(bool(re.search(rf"^##\s+{re.escape(version)}\b", ctext, re.MULTILINE)),
           f"CHANGELOG.md has a {version} section")
        for rel in ("README.md", "docs/compatibility.md"):
            path = root / rel
            try:
                body = path.read_text(encoding="utf-8")
            except OSError:
                body = ""
            ok(version in body, f"{rel} mentions {version}")
    perf = root / "docs" / "performance.md"
    try:
        perf_text = perf.read_text(encoding="utf-8").lower()
    except OSError:
        perf_text = ""
    ok("budget" in perf_text, "docs/performance.md documents budgets")
    key = root / "cinder" / "data" / "hub-signing.pem"
    ok(key.is_file() and key.stat().st_size > 0,
       "cinder/data/hub-signing.pem exists")
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    rows = check(args.root)
    failed = [message for passed, message in rows if not passed]
    if not args.quiet:
        for passed, message in rows:
            print(("ok   " if passed else "FAIL ") + message)
    if failed:
        print(f"check-release: {len(failed)} problem(s)", file=sys.stderr)
        return 1
    if not args.quiet:
        print(f"check-release: release metadata ok ({len(rows)} checks)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
