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
import math
import os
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
MAX_PACK_MEMBERS = 1024
MAX_PACK_EXPANDED = 128 * 1024 * 1024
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
    try:
        rate = float(pack.get("rate", 2_000_000) or 2_000_000)
        freq = float(pack.get("freq", 433.92) or 433.92)
        count = int(pack.get("count", 0) or 0)
    except (TypeError, ValueError):
        raise PackError(f"pack {name}: rate/freq/count is invalid")
    if (not math.isfinite(rate) or not math.isfinite(freq)
            or rate <= 0 or freq <= 0 or count < 0):
        raise PackError(f"pack {name}: rate/freq/count is invalid")
    pack_format = str(pack.get("format", "zip") or "zip").lower()
    if pack_format not in ("zip", "jsonl"):
        raise PackError(f"pack {name}: format must be zip or jsonl")
    return {
        "id": str(pack.get("id") or name).strip(),
        "name": name,
        "version": str(pack.get("version", "")).strip(),
        "url": url,
        "sha256": digest,
        "size": size,
        "count": count,
        "note": str(pack.get("note", "")).strip(),
        "rate": rate,
        "freq": freq,
        "format": pack_format,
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


def _temp_zip(data: bytes) -> Path:
    handle = tempfile.NamedTemporaryFile(prefix="cinder-pack-", suffix=".zip",
                                         delete=False)
    try:
        os.chmod(handle.name, 0o600)
    except OSError:
        pass
    with handle:
        handle.write(data)
    return Path(handle.name)


def _extract(zip_path: Path, destination: Path) -> int:
    count = 0
    seen = 0
    expanded = 0
    with zipfile.ZipFile(zip_path) as archive:
        infos = archive.infolist()
        if len(infos) > MAX_PACK_MEMBERS:
            raise PackError("pack has too many entries")
        for member in infos:
            if member.is_dir():
                continue
            seen += 1
            if seen > MAX_PACK_MEMBERS:
                raise PackError("pack has too many entries")
            relative = Path(member.filename)
            if relative.is_absolute() or ".." in relative.parts:
                continue
            if relative.suffix.lower() not in (
                    subghz._SUB_SUFFIXES + subghz._IQ_SUFFIXES):
                continue
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with archive.open(member) as src, open(target, "wb") as dst:
                while True:
                    chunk = src.read(65536)
                    if not chunk:
                        break
                    written += len(chunk)
                    expanded += len(chunk)
                    if written > 32 * 1024 * 1024 or expanded > MAX_PACK_EXPANDED:
                        raise PackError("uncompressed pack exceeds the size limit")
                    dst.write(chunk)
            count += 1
    return count


def install_pack(pack: dict, paths, job=None) -> dict:
    _progress(job, 0.05, "download")
    data = _fetch(pack["url"], MAX_PACK_BYTES, timeout=300)
    if pack.get("size") and len(data) != int(pack["size"]):
        raise PackError(
            f"size mismatch: got {len(data)} bytes, expected {pack['size']}")
    _progress(job, 0.3, "verify")
    digest = hashlib.sha256(data).hexdigest()
    if digest != pack["sha256"]:
        raise PackError("SHA-256 mismatch; pack rejected")
    if pack.get("format", "zip") == "jsonl":
        _progress(job, 0.6, "install bundle")
        try:
            header = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise PackError(f"not a JSONL pack: {exc}") from exc
        if (not isinstance(header, dict)
                or header.get("type") != "cinder-subghz-pack"):
            raise PackError("JSONL pack header is invalid")
        _path, imported, duplicate = subghz.CaptureStore(paths).save_bundle_bytes(
            data, pack.get("name", "pack"), pack["sha256"])
        _progress(job, 1.0, "done")
        return {"imported": imported, "duplicate": duplicate, "failed": 0}
    _progress(job, 0.45, "parse")
    rate = float(pack.get("rate", 2_000_000) or 2_000_000)
    freq = float(pack.get("freq", 433.92) or 433.92)
    captures = []
    failed = 0
    total = 0
    archive = None
    try:
        archive = _temp_zip(data)
        with zipfile.ZipFile(archive) as zf:
            members = [m for m in zf.infolist() if not m.is_dir()]
            if len(members) > MAX_PACK_MEMBERS:
                raise PackError("pack has too many entries")
            for member in members:
                if member.file_size > 32 * 1024 * 1024:
                    failed += 1
                    continue
                total += member.file_size
                if total > MAX_PACK_EXPANDED:
                    raise PackError("uncompressed pack exceeds the size limit")
                relative = Path(member.filename)
                if relative.is_absolute() or ".." in relative.parts:
                    continue
                suffix = relative.suffix.lower()
                if suffix not in subghz._SUB_SUFFIXES + subghz._IQ_SUFFIXES:
                    continue
                try:
                    with zf.open(member) as src:
                        raw = src.read(32 * 1024 * 1024 + 1)
                    if len(raw) > 32 * 1024 * 1024:
                        failed += 1
                        continue
                    if suffix in subghz._SUB_SUFFIXES:
                        capture = subghz.parse_flipper_sub(
                            raw.decode("utf-8", errors="replace"),
                            fallback_freq=freq, decode=False)
                    else:
                        capture = subghz.parse_hackrf_iq(
                            raw, rate, freq_mhz=freq)
                    capture.label = capture.label or relative.stem[:48]
                    captures.append(capture)
                except Exception:
                    failed += 1
    except zipfile.BadZipFile as exc:
        raise PackError(f"not a ZIP pack: {exc}") from exc
    finally:
        if archive is not None:
            try:
                archive.unlink(missing_ok=True)
            except Exception:
                pass
    if not captures:
        raise PackError("pack contains no usable .sub/.raw/.iq files")
    _progress(job, 0.7, f"import {len(captures)}")
    _saved, imported, duplicate = subghz.CaptureStore(paths).save_bundle(
        captures, pack.get("name", "pack"))
    _progress(job, 1.0, "done")
    return {"imported": imported, "duplicate": duplicate, "failed": failed}
