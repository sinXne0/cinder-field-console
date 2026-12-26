"""Wardrive CSV maintenance tools: summary, merge, dedupe, BLE strip.

All operations handle WiGLE CSV v1.6 (two header lines + data rows).  They
stream files line by line so 90+ MB recordings are not loaded into memory.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import os
import re
import time
from pathlib import Path

from . import wardrive

MAC_ROW = re.compile(r"^[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5},")


def _row_type(line: str) -> str:
    return line.rstrip("\r\n").rsplit(",", 1)[-1].strip().upper()


def _valid_row(line: str) -> bool:
    return bool(MAC_ROW.match(line or ""))


def _read_header(handle) -> list[str]:
    header = []
    for _index in range(2):
        line = handle.readline()
        if not line:
            break
        header.append(line)
    if not header:
        return []
    if not header[0].endswith(("\n", "\r")):
        header[0] += "\n"
    if len(header) == 2 and not header[1].endswith(("\n", "\r")):
        header[1] += "\n"
    return header


def _unique_path(directory: Path, prefix: str, suffix: str = ".csv") -> Path:
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate = directory / f"{prefix}{stamp}{suffix}"
    bump = 0
    while candidate.exists():
        bump += 1
        candidate = directory / f"{prefix}{stamp}-{bump}{suffix}"
    return candidate


def summarize(path: Path) -> dict:
    info = {"name": path.name, "size": 0, "mtime": 0.0, "rows": 0,
            "wifi": 0, "ble": 0, "other": 0, "ble_only": False}
    try:
        stat = path.stat()
        info["size"] = stat.st_size
        info["mtime"] = stat.st_mtime
    except OSError:
        return info
    try:
        with open(path, "r", encoding="utf-8", errors="replace",
                  newline="") as handle:
            for index, line in enumerate(handle):
                if index < 2 or not line.strip():
                    continue
                info["rows"] += 1
                kind = _row_type(line)
                if kind == "WIFI":
                    info["wifi"] += 1
                elif kind == "BLE":
                    info["ble"] += 1
                else:
                    info["other"] += 1
    except OSError:
        return info
    info["ble_only"] = bool(info["rows"] and info["wifi"] == 0
                            and info["ble"] > 0)
    return info


def summarize_many(paths, names=None) -> list[dict]:
    targets = _resolve_targets(paths, names)
    return [summarize(path) for path in targets]


def summary_lines(rows: list[dict], paths=None) -> list[str]:
    out = ["# Wardrive CSV summary", ""]
    total_rows = total_size = 0
    wifi = ble = ble_only = 0
    ledger = wardrive.load_upload_ledger(paths) if paths is not None else {}
    for row in rows:
        total_rows += int(row.get("rows") or 0)
        total_size += int(row.get("size") or 0)
        wifi += int(row.get("wifi") or 0)
        ble += int(row.get("ble") or 0)
        ble_only += 1 if row.get("ble_only") else 0
        bits = [f"{row['rows']} rows", f"{row['wifi']} WiFi",
                f"{row['ble']} BLE"]
        if row.get("other"):
            bits.append(f"{row['other']} other")
        if row.get("ble_only"):
            bits.append("BLE-ONLY")
        status = ""
        if paths is not None:
            state = wardrive.upload_state(paths, row["name"], ledger=ledger)
            status = ("uploaded" if state["complete"] else
                      "partial" if state["partial"] else
                      "queued" if state["queued"] else "not uploaded")
        out.append(f"{row['name']}")
        out.append(f"    {wardrive_size(row.get('size', 0))} · "
                   + " · ".join(bits)
                   + (f" · {status}" if status else ""))
    out += ["", (f"files {len(rows)} · rows {total_rows} · "
                 f"WiFi {wifi} · BLE {ble} · BLE-only {ble_only} · "
                 f"size {wardrive_size(total_size)}")]
    if not rows:
        out.append("No wardrive CSV files found.")
    return out


def wardrive_size(size) -> str:
    try:
        value = int(size or 0)
    except (TypeError, ValueError):
        value = 0
    if value >= 1024 * 1024:
        return f"{value / (1024 * 1024):.1f} MB"
    if value >= 1024:
        return f"{value / 1024:.1f} KB"
    return f"{value} B"


def _resolve_targets(paths, names=None) -> list[Path]:
    if names:
        targets = []
        seen = set()
        for name in names:
            target = wardrive.find_file(paths, str(name or ""))
            if target is None or target.name in seen:
                continue
            seen.add(target.name)
            targets.append(target)
        return targets
    return wardrive.files(paths)


def _hash_line(line: str) -> bytes:
    return hashlib.blake2b(line.rstrip("\r\n").encode("utf-8", "replace"),
                           digest_size=16).digest()


def merge_files(paths, names=None, dedupe: bool = True, log=None
                ) -> tuple[Path | None, str]:
    """Merge wardrive CSVs into a new file, optionally de-duplicating rows."""
    targets = _resolve_targets(paths, names)
    if not targets:
        return None, "select at least one wardrive CSV"
    root = wardrive.wardrive_dir(paths)
    out = _unique_path(root, "wardrive-")
    tmp = root / f".merge-{os.getpid()}-{time.time_ns()}.csv"
    seen: set[bytes] = set()
    rows_total = 0
    rows_kept = 0
    duplicates = 0
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as dst:
            header = []
            with open(targets[0], "r", encoding="utf-8", errors="replace",
                      newline="") as src:
                header = _read_header(src)
            if not header:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
                return None, "first CSV has no header"
            dst.writelines(header)
            for target in targets:
                with open(target, "r", encoding="utf-8", errors="replace",
                          newline="") as src:
                    _read_header(src)
                    for line in src:
                        if not _valid_row(line):
                            continue
                        rows_total += 1
                        clean = line if line.endswith(("\n", "\r")) else line + "\n"
                        if dedupe:
                            key = _hash_line(clean)
                            if key in seen:
                                duplicates += 1
                                continue
                            seen.add(key)
                        dst.write(clean)
                        rows_kept += 1
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, out)
    except OSError as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return None, str(exc)
    message = (f"merged {len(targets)} files -> {out.name}: {rows_kept} rows"
               + (f", {duplicates} duplicates removed" if dedupe else ""))
    if log is not None:
        log.event("wardrive", "clean", ok=True, detail=message[:160])
    return out, message


def compact_file(paths, name: str, dedupe: bool = True,
                 wifi_only: bool = False, active_name: str = "",
                 log=None) -> tuple[bool, str]:
    """Rewrite one CSV atomically: valid rows only, optionally dedupe/WiFi."""
    target = wardrive.find_file(paths, name)
    if target is None:
        return False, "select a valid wardrive CSV"
    if target.name == active_name:
        return False, f"{target.name} is recording; stop first"
    root = wardrive.wardrive_dir(paths)
    tmp = root / f".compact-{os.getpid()}-{time.time_ns()}.csv"
    seen: set[bytes] = set()
    kept = skipped = duplicates = 0
    try:
        with open(target, "r", encoding="utf-8", errors="replace",
                  newline="") as src, open(tmp, "w", encoding="utf-8",
                                           newline="") as dst:
            header = _read_header(src)
            if not header:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
                return False, "CSV has no header"
            dst.writelines(header)
            for line in src:
                if not _valid_row(line):
                    skipped += 1
                    continue
                if wifi_only and _row_type(line) != "WIFI":
                    skipped += 1
                    continue
                kept += 1
                clean = line if line.endswith(("\n", "\r")) else line + "\n"
                if dedupe:
                    key = _hash_line(clean)
                    if key in seen:
                        duplicates += 1
                        kept -= 1
                        continue
                    seen.add(key)
                dst.write(clean)
        if kept <= 0:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return False, ("no Wi-Fi rows left" if wifi_only
                           else "no valid rows found")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, target)
    except OSError as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False, str(exc)
    wardrive.clear_upload_record(paths, target.name)
    with contextlib.suppress(Exception):
        from . import upload_queue
        upload_queue.remove(paths, target.name)
    message = (f"{target.name}: {kept} rows kept, {duplicates} duplicates, "
               f"{skipped} skipped" + (" (Wi-Fi only)" if wifi_only else ""))
    if log is not None:
        log.event("wardrive", "clean", ok=True, detail=message[:160])
    return True, message


def strip_ble_file(paths, name: str, log=None) -> tuple[Path | None, str]:
    """Write a Wi-Fi-only copy of one CSV; originals are untouched."""
    target = wardrive.find_file(paths, name)
    if target is None:
        return None, "select a valid wardrive CSV"
    root = wardrive.wardrive_dir(paths)
    base = target.stem + "-wifi"
    candidate = root / (base + ".csv")
    bump = 1
    while candidate.exists():
        bump += 1
        candidate = root / f"{base}-{bump}.csv"
    kept = dropped = 0
    try:
        with open(target, "r", encoding="utf-8", errors="replace",
                  newline="") as src, open(candidate, "w", encoding="utf-8",
                                           newline="") as dst:
            header = _read_header(src)
            if not header:
                try:
                    candidate.unlink(missing_ok=True)
                except OSError:
                    pass
                return None, "CSV has no header"
            dst.writelines(header)
            for line in src:
                if _valid_row(line) and _row_type(line) == "WIFI":
                    clean = line if line.endswith(("\n", "\r")) else line + "\n"
                    dst.write(clean)
                    kept += 1
                else:
                    dropped += 1
        if kept <= 0:
            candidate.unlink(missing_ok=True)
            return None, "file has no Wi-Fi rows (BLE-only)"
        try:
            os.chmod(candidate, 0o600)
        except OSError:
            pass
    except OSError as exc:
        try:
            candidate.unlink(missing_ok=True)
        except OSError:
            pass
        return None, str(exc)
    message = (f"{target.name} -> {candidate.name}: {kept} Wi-Fi rows, "
               f"{dropped} non-Wi-Fi skipped")
    if log is not None:
        log.event("wardrive", "clean", ok=True, detail=message[:160])
    return candidate, message


def find_ble_only(paths, names=None, active_name: str = "") -> list[Path]:
    targets = _resolve_targets(paths, names)
    out = []
    for path in targets:
        if path.name == active_name:
            continue
        info = summarize(path)
        if info.get("ble_only"):
            out.append(path)
    return out


def delete_ble_only(paths, names=None, active_name: str = "",
                    log=None) -> tuple[int, list[str]]:
    targets = find_ble_only(paths, names, active_name)
    deleted = 0
    errors: list[str] = []
    for target in targets:
        ok, message = wardrive.delete_file(paths, target.name)
        if ok:
            deleted += 1
            if log is not None:
                log.event("wardrive", "delete", file=target.name, ok=True,
                          detail=message[:120])
        else:
            errors.append(message)
    return deleted, errors


def export_summary(paths, names=None, log=None) -> tuple[Path | None, str]:
    rows = summarize_many(paths, names)
    folder = Path(paths.data) / "loot" / "wardrive"
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(folder, 0o700)
        except OSError:
            pass
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        target = folder / f"summary-{stamp}.txt"
        suffix = 1
        while target.exists():
            suffix += 1
            target = folder / f"summary-{stamp}-{suffix}.txt"
        lines = summary_lines(rows, paths)
        lines += ["", "generated " + dt.datetime.now().isoformat(
            timespec="seconds")]
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    except OSError as exc:
        return None, str(exc)
    message = f"exported {len(rows)} file summaries to {target.name}"
    if log is not None:
        log.event("wardrive", "export", ok=True, file=target.name)
    return target, message
