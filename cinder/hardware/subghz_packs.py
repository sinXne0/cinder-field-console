"""User-hosted sub-GHz pack catalog.

The operator publishes a small JSON catalog and one or more ZIP packs on their
own GitHub (or any HTTPS host).  Cinder only downloads what the operator
explicitly selects, verifies the SHA-256, extracts safely and imports the
signals into the local Sub-GHz library.

No pack URLs or captured signals are bundled with Cinder.
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from . import subghz

DEFAULT_URL = (
    "https://raw.githubusercontent.com/sinXne0/cinder-sub-gig/main/packs.json"
)
MAX_CATALOG_BYTES = 1024 * 1024
MAX_PACK_BYTES = 256 * 1024 * 1024
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
USER_AGENT = "CINDER-subghz-packs/1"


class PackError(RuntimeError):
    pass


def catalog_url(settings) -> str:
    value = str(getattr(settings, "subghz_pack_url", "") or "").strip()
    return value or DEFAULT_URL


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


def _fetch(url: str, max_bytes: int, timeout: float) -> bytes:
    if not url.startswith(("https://", "http://")):
        raise PackError("pack URLs must use http(s)")
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            data = response.read(max_bytes + 1)
    except Exception as exc:
        raise PackError(f"download failed: {exc}") from exc
    if len(data) > max_bytes:
        raise PackError("download exceeds the size limit")
    return data


def _validate(pack: dict) -> dict:
    if not isinstance(pack, dict):
        raise PackError("pack entry must be an object")
    name = str(pack.get("name", "")).strip()
    url = str(pack.get("url", "")).strip()
    digest = str(pack.get("sha256", "")).strip().lower()
    if not name:
        raise PackError("pack name is required")
    if not url:
        raise PackError("pack url is required")
    if not SHA256_RE.match(digest):
        raise PackError(f"pack {name}: sha256 is required")
    try:
        size = int(pack.get("size", 0) or 0)
    except (TypeError, ValueError):
        size = 0
    if size < 0 or size > MAX_PACK_BYTES:
        raise PackError(f"pack {name}: size is invalid")
    return {
        "id": str(pack.get("id") or name).strip(),
        "name": name,
        "version": str(pack.get("version", "")).strip(),
        "url": url,
        "sha256": digest,
        "size": size,
        "count": int(pack.get("count", 0) or 0),
        "note": str(pack.get("note", "")).strip(),
    }


def load_catalog(settings, job=None) -> dict:
    base = catalog_url(settings)
    if not base:
        raise PackError("set a pack catalog URL first")
    _progress(job, 0.1, "catalog")
    data = _fetch(base, MAX_CATALOG_BYTES, timeout=20)
    try:
        raw = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise PackError(f"catalog is not valid JSON: {exc}") from exc
    rows = raw.get("packs") if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        raise PackError("catalog must contain a packs list")
    packs = []
    for row in rows:
        try:
            pack = _validate(row)
        except PackError as exc:
            _log(job, f"! {exc}")
            continue
        pack["url"] = urllib.parse.urljoin(base, pack["url"])
        packs.append(pack)
    _progress(job, 1.0, "ready")
    return {"packs": packs, "base": base}


def pack_detail(pack: dict) -> str:
    bits = []
    if pack.get("version"):
        bits.append(f"v{pack['version']}")
    if pack.get("count"):
        bits.append(f"{pack['count']} signals")
    if pack.get("size"):
        bits.append(f"{pack['size'] / (1024 * 1024):.1f} MiB")
    bits.append(pack.get("note") or "verified ZIP")
    return " · ".join(bits)


def _extract(zip_path: Path, destination: Path) -> int:
    total = 0
    count = 0
    with zipfile.ZipFile(zip_path) as archive:
        for member in archive.infolist():
            if member.is_dir():
                continue
            if member.file_size > MAX_PACK_BYTES:
                continue
            total += member.file_size
            if total > MAX_PACK_BYTES * 2:
                raise PackError("uncompressed pack exceeds the size limit")
            relative = Path(member.filename)
            if relative.is_absolute() or ".." in relative.parts:
                continue
            if relative.suffix.lower() not in (
                    subghz._SUB_SUFFIXES + subghz._IQ_SUFFIXES):
                continue
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as src, open(target, "wb") as dst:
                dst.write(src.read())
            count += 1
    return count


def install_pack(pack: dict, paths, job=None) -> dict:
    _progress(job, 0.05, "download")
    data = _fetch(pack["url"], MAX_PACK_BYTES, timeout=300)
    if pack.get("size") and len(data) != int(pack["size"]):
        raise PackError(
            f"size mismatch: got {len(data)} bytes, expected {pack['size']}")
    _progress(job, 0.35, "verify")
    digest = hashlib.sha256(data).hexdigest()
    if digest != pack["sha256"]:
        raise PackError("SHA-256 mismatch; pack rejected")
    _progress(job, 0.5, "extract")
    with tempfile.TemporaryDirectory(prefix="cinder-pack-") as tmp:
        archive = Path(tmp) / "pack.zip"
        archive.write_bytes(data)
        extract = Path(tmp) / "extract"
        extract.mkdir()
        try:
            count = _extract(archive, extract)
        except zipfile.BadZipFile as exc:
            raise PackError(f"not a ZIP pack: {exc}") from exc
        if count == 0:
            raise PackError("pack contains no .sub/.raw/.iq files")
        _progress(job, 0.65, f"import {count}")
        result = subghz.CaptureStore(paths).import_directory(extract)
    _progress(job, 1.0, "done")
    return result
