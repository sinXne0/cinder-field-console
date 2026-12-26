"""Capture discovery and on-device WPA/PMKID cracking queue.

The queue accepts the files the Attack Lab already produces (``.pcap``,
``.pcapng``, ``.cap``, ``.22000``, ``.hccapx``) and runs ``aircrack-ng`` or
``hashcat`` with a local wordlist.  Everything stays on the device.
"""

from __future__ import annotations

import gzip
import os
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from . import attacklab, hctools, scalpel
from .capability import run, tool

CAPTURE_SUFFIXES = {".pcap", ".pcapng", ".cap", ".22000", ".hccapx"}
WORDLIST_SUFFIXES = {".txt", ".lst", ".dict", ".gz"}
SYSTEM_WORDLISTS = (
    Path("/usr/share/wordlists/rockyou.txt"),
    Path("/usr/share/wordlists/fasttrack.txt"),
    Path("/usr/share/seclists/Passwords/Common-Credentials/10-million-password-list-top-1000000.txt"),
)


def loot_dirs(paths) -> list[Path]:
    data = Path(paths.data)
    return [
        scalpel.handshake_dir(data),
        attacklab.loot_root(paths) / "pmkid",
        attacklab.loot_root(paths) / "rogueap",
        data / "loot" / "pcap",
    ]


def cracked_dir(paths) -> Path:
    return attacklab.loot_root(paths) / "cracked"


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def wordlist_dirs(paths) -> list[Path]:
    return [Path(paths.data) / "wordlists"]


def available(paths=None) -> dict[str, bool]:
    return {
        "aircrack-ng": tool("aircrack-ng") is not None,
        "hashcat": tool("hashcat") is not None,
        "hcxpcapngtool": tool("hcxpcapngtool") is not None,
        "wordlists": bool(discover_wordlists(paths)) if paths is not None else True,
    }


def discover_captures(paths) -> list[Path]:
    found: dict[str, Path] = {}
    for root in loot_dirs(paths):
        if not root.is_dir():
            continue
        try:
            candidates = list(root.rglob("*"))
        except OSError:
            continue
        for path in candidates:
            try:
                if (not path.is_file()
                        or path.suffix.lower() not in CAPTURE_SUFFIXES):
                    continue
                key = str(path.resolve())
            except OSError:
                continue
            found[key] = path
    return sorted(found.values(), key=_mtime, reverse=True)


def discover_wordlists(paths) -> list[Path]:
    found: dict[str, Path] = {}
    for root in wordlist_dirs(paths):
        if not root.is_dir():
            continue
        try:
            candidates = list(root.iterdir())
        except OSError:
            continue
        for path in candidates:
            try:
                if (not path.is_file()
                        or path.suffix.lower() not in WORDLIST_SUFFIXES):
                    continue
                key = str(path.resolve())
            except OSError:
                continue
            found[key] = path
    for path in SYSTEM_WORDLISTS:
        try:
            if path.is_file():
                found.setdefault(str(path), path)
        except OSError:
            continue
    if not any(path.suffix != ".gz" for path in found.values()):
        gz = Path("/usr/share/wordlists/rockyou.txt.gz")
        try:
            if gz.is_file():
                found[str(gz)] = gz
        except OSError:
            pass
    return sorted(found.values(), key=lambda path: (path.suffix == ".gz", path.name.lower()))


def prepare_wordlist(paths, path: Path) -> Path:
    """Decompress a .gz wordlist to the private data directory if needed."""
    if path.suffix != ".gz":
        return path
    target = Path(paths.data) / "wordlists" / path.stem
    if target.is_file() and target.stat().st_size:
        return target
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = target.with_suffix(target.suffix + ".part")
    try:
        with gzip.open(path, "rb") as src, open(tmp, "wb") as dst:
            shutil.copyfileobj(src, dst)
        tmp.replace(target)
        return target
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return path


@dataclass
class CrackResult:
    found: bool = False
    key: str = ""
    tool: str = ""
    output: str = ""
    elapsed: float = 0.0
    error: str = ""


def parse_aircrack(lines: list[str]) -> str:
    for line in lines:
        if "KEY FOUND!" in line and "[" in line and "]" in line:
            return line.split("[", 1)[1].rsplit("]", 1)[0].strip()
    return ""


_HASHCAT_STATUS = re.compile(
    r"^(?:Progress|Recovered|Restore\.Point|Candidate\.Engine|Time\.|Speed|"
    r"Status|Guess|Rejected|Hardware\.Mon|Session|Kernel|Iteration|"
    r"Denominator|Threads|Temperature|Utilization|Queue|Started|Stopped|"
    r"Estimated|Cracked|Hash\.Target|Dictionary|Input\.|Potfile|Segment|"
    r"Bit|Salt|Brain|OpenCL|Device|Backend|Watchdog|Log|Build|Host|API|"
    r"Version)", re.IGNORECASE)


def parse_hashcat(lines: list[str]) -> str:
    """Parse a hashcat result/potfile line, ignoring the status block."""
    for line in reversed(lines):
        text = str(line or "").strip()
        if not text or ":" not in text:
            continue
        if text.startswith("[") or ".." in text:
            continue
        prefix, candidate = text.rsplit(":", 1)
        prefix = prefix.strip()
        candidate = candidate.strip()
        if not prefix or not candidate:
            continue
        if _HASHCAT_STATUS.match(prefix):
            continue
        if "(" in candidate or "Running" in candidate or "Exhausted" in candidate:
            continue
        if "Recovered" in candidate:
            continue
        return candidate
    return ""


def _run(argv: list[str], job, timeout: float) -> tuple[int, list[str]]:
    from ..jobs import stream_command
    lines: list[str] = []
    rc = stream_command(job, argv, timeout=max(30.0, timeout), collect=lines)
    return rc, lines


def _convert_to_22000(capture: Path, job) -> Path | None:
    tool_path = tool("hcxpcapngtool")
    if not tool_path:
        return None
    target = capture.with_suffix(".22000")
    if target.exists() and target.stat().st_size:
        return target
    _rc, out, err = run([tool_path, "-o", str(target), str(capture)], timeout=120)
    for line in ((out or "") + "\n" + (err or "")).splitlines():
        if line.strip():
            job.log(line.rstrip())
    if target.exists() and target.stat().st_size:
        info = hctools.inspect_hash_file(target)
        job.log("# converted " + hctools.format_summary(info))
        if info.get("needs_hashcat8"):
            job.log("! FT-PSK hash lines (WPA*03/WPA*04) require hashcat 8+")
        return target
    return None


def crack(paths, capture: Path, wordlist: Path, job,
          tool_name: str = "auto", timeout: float = 1800) -> CrackResult:
    capture = Path(capture)
    wordlist = prepare_wordlist(paths, Path(wordlist))
    if not capture.is_file():
        job.log(f"!capture not found: {capture}")
        return CrackResult(error="capture not found")
    if not wordlist.is_file():
        job.log(f"!wordlist not found: {wordlist}")
        return CrackResult(error="wordlist not found")
    started = time.monotonic()
    suffix = capture.suffix.lower()
    chosen = tool_name
    if chosen == "auto":
        chosen = "hashcat" if suffix in (".22000", ".hccapx") else "aircrack-ng"
        if chosen == "aircrack-ng" and tool("aircrack-ng") is None:
            chosen = "hashcat"
    job.log(f"# cracking {capture.name} with {wordlist.name} ({chosen})")

    lines: list[str] = []
    if chosen == "hashcat":
        if tool("hashcat") is None:
            job.log("!hashcat is missing")
            return CrackResult(error="hashcat missing")
        target = capture
        if suffix not in (".22000", ".hccapx"):
            target = _convert_to_22000(capture, job)
            if target is None:
                job.log("!could not convert capture to 22000")
                return CrackResult(error="conversion failed")
        version, _line, _error = hctools.parse_tool_version("hashcat")
        job.log(f"# hashcat {hctools.version_text(version)}")
        compatible, detail = hctools.check_hashcat_file(target, job.log)
        if not compatible:
            return CrackResult(error=detail, tool="hashcat")
        out_file = cracked_dir(paths) / f"{capture.stem}.hashcat.txt"
        out_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        argv = ["hashcat", "-m", "22000", "--force", "--status",
                "--status-timer", "10", "-o", str(out_file), str(target),
                str(wordlist)]
        _rc, lines = _run(argv, job, timeout)
        key = parse_hashcat(lines)
        if not key and out_file.exists():
            try:
                key = parse_hashcat(out_file.read_text(
                    encoding="utf-8", errors="replace").splitlines())
            except OSError:
                pass
    else:
        if tool("aircrack-ng") is None:
            job.log("!aircrack-ng is missing")
            return CrackResult(error="aircrack-ng missing")
        argv = ["aircrack-ng", "-w", str(wordlist), str(capture)]
        _rc, lines = _run(argv, job, timeout)
        key = parse_aircrack(lines)
        chosen = "aircrack-ng"

    elapsed = time.monotonic() - started
    found = bool(key)
    output = "\n".join(lines[-80:])
    if found:
        job.log(f"+ key found: {key}")
        target = cracked_dir(paths) / f"{capture.stem}.txt"
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            target.write_text(
                f"capture={capture}\nwordlist={wordlist}\ntool={chosen}\n"
                f"key={key}\n",
                encoding="utf-8",
            )
            try:
                os.chmod(target, 0o600)
            except OSError:
                pass
            job.log(f"+ saved {target}")
        except OSError as exc:
            job.log(f"!could not save key: {exc}")
    else:
        job.log("!key not found in this wordlist")
    job.progress(1.0, "cracked" if found else "not found")
    return CrackResult(found=found, key=key, tool=chosen, output=output,
                       elapsed=elapsed)
