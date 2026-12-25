"""hcxdumptool / hcxtools / hashcat version and hash-format compatibility.

hcxtools 8.x (2026) introduced WPA-FT-PSK hash lines ``WPA*03`` and
``WPA*04`` that only hashcat 8.x can load in mode 22000.  Older hashcat builds
reject the whole file instead of skipping the unsupported lines, so Cinder
inspects converted hash files before launching a crack and reports exact
version mismatches instead of a generic failure.
"""

from __future__ import annotations

import re
from pathlib import Path

from .capability import run, tool

VERSION_RE = re.compile(r"\bv?(\d+)\.(\d+)(?:\.(\d+))?(?:\.(\d+))?")
HASH_TYPE_RE = re.compile(r"^WPA\*(0[1-4])\*")
HASH_TYPE_NAMES = {
    1: "WPA*01 (PMKID)",
    2: "WPA*02 (EAPOL)",
    3: "WPA*03 (FT-PSK PMKID)",
    4: "WPA*04 (FT-PSK EAPOL)",
}


def parse_version(text: str) -> tuple[int, ...] | None:
    """Extract the first dotted version from a ``--version`` output."""
    match = VERSION_RE.search(str(text or ""))
    if not match:
        return None
    parts = [int(part) for part in match.groups() if part is not None]
    return tuple(parts) if parts else None


def version_text(version: tuple[int, ...] | None, fallback: str = "?") -> str:
    if not version:
        return fallback
    return ".".join(str(part) for part in version)


def _padded(version: tuple[int, ...], length: int = 4) -> tuple[int, ...]:
    return tuple(version) + (0,) * max(0, length - len(version))


def version_at_least(version: tuple[int, ...] | None,
                     minimum: tuple[int, ...]) -> bool:
    if not version:
        return False
    size = max(len(version), len(minimum))
    return _padded(version, size) >= _padded(minimum, size)


def parse_tool_version(name: str, timeout: float = 4.0
                       ) -> tuple[tuple[int, ...] | None, str, str]:
    """Return (version tuple, first version line, error) for a tool."""
    path = tool(name)
    if not path:
        return None, "", f"{name} is not installed"
    for flag in ("--version", "-v", "-V"):
        rc, out, err = run([name, flag], timeout=timeout)
        text = ((out or "") + "\n" + (err or "")).strip()
        version = parse_version(text)
        if version is not None:
            line = next((row.strip() for row in text.splitlines()
                         if row.strip()), "")
            return version, line[:120], ""
        if rc == 0 and text:
            # Output did not contain a dotted version; keep looking but
            # remember the text for the error path.
            continue
    return None, "", f"{name} did not report a version"


def inspect_hash_text(text: str) -> dict:
    counts = {f"WPA*0{index}": 0 for index in range(1, 5)}
    total = 0
    for line in str(text or "").splitlines():
        match = HASH_TYPE_RE.match(line.strip())
        if not match:
            continue
        key = f"WPA*{match.group(1)}"
        counts[key] = counts.get(key, 0) + 1
        total += 1
    needs_hashcat8 = bool(counts.get("WPA*03") or counts.get("WPA*04"))
    available = [name for name, count in counts.items() if count]
    return {
        "total": total,
        "counts": counts,
        "formats": available,
        "needs_hashcat8": needs_hashcat8,
        "ft_psk": needs_hashcat8,
    }


def inspect_hash_file(path) -> dict:
    target = Path(path)
    try:
        data = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        data = ""
    info = inspect_hash_text(data)
    info["path"] = str(target)
    info["size"] = 0
    try:
        info["size"] = target.stat().st_size
    except OSError:
        pass
    return info


def format_summary(info: dict) -> str:
    formats = info.get("formats") or []
    if not formats:
        return "no WPA* hash lines found"
    parts = [f"{name}={info['counts'][name]}" for name in formats]
    return ", ".join(parts)


def hashcat_supports_ft(version: tuple[int, ...] | None) -> bool | None:
    """True/False for WPA*03/04 support; None when the version is unknown."""
    if not version:
        return None
    return version_at_least(version, (8, 0, 0))


def compatibility() -> dict:
    """Summarise installed hcxtools/hashcat versions and mismatches."""
    tools = {}
    warnings: list[str] = []
    specs = (
        ("hcxdumptool", (8, 1, 0)),
        ("hcxpcapngtool", (8, 1, 0)),
        ("hashcat", (8, 0, 0)),
    )
    for name, recommended in specs:
        version, line, error = parse_tool_version(name)
        tools[name] = {
            "present": tool(name) is not None,
            "path": tool(name) or "",
            "version": version,
            "text": version_text(version),
            "line": line,
            "error": error,
            "recommended": version_text(recommended),
            "outdated": bool(version and not version_at_least(version, recommended)),
        }
        if not tools[name]["present"]:
            warnings.append(f"{name} is not installed")
        elif version is None:
            warnings.append(f"{name} version could not be determined")
        elif not version_at_least(version, recommended):
            warnings.append(
                f"{name} {version_text(version)} is older than "
                f"{version_text(recommended)}")
    dumptool = tools["hcxdumptool"]["version"]
    pcap = tools["hcxpcapngtool"]["version"]
    if dumptool and pcap and (dumptool[0] != pcap[0] or
                              dumptool[:2] != pcap[:2]):
        warnings.append(
            f"hcxdumptool {version_text(dumptool)} and hcxpcapngtool "
            f"{version_text(pcap)} are from different releases; keep them paired")
    hashcat = tools["hashcat"]["version"]
    ft_support = hashcat_supports_ft(hashcat)
    if hashcat and ft_support is False:
        warnings.append(
            f"hashcat {version_text(hashcat)} cannot load WPA*03/WPA*04 "
            "FT-PSK hashes (requires hashcat 8+)")
    summary = " · ".join(
        f"{name} {tools[name]['text']}" for name, _ in specs
        if tools[name]["present"]
    ) or "hcxtools / hashcat not installed"
    return {
        "tools": tools,
        "warnings": warnings,
        "ft_hash_supported": ft_support,
        "summary": summary,
        "ok": not warnings,
    }


def version_banner() -> str:
    """Short one-line version banner for attack/capture job logs."""
    parts = []
    for name in ("hcxdumptool", "hcxpcapngtool", "hashcat"):
        version, _line, _error = parse_tool_version(name)
        if version:
            parts.append(f"{name} {version_text(version)}")
    return " · ".join(parts) or "tool versions unavailable"


def check_hashcat_file(path, log=None) -> tuple[bool, str]:
    """Check whether the installed hashcat can load a converted hash file."""
    info = inspect_hash_file(path)
    version, _line, _error = parse_tool_version("hashcat")
    summary = format_summary(info)
    if log is not None:
        log(f"# hash file: {summary}")
    if not info.get("needs_hashcat8"):
        return True, summary
    supported = hashcat_supports_ft(version)
    if supported is False:
        message = (f"hashcat {version_text(version)} cannot load WPA*03/WPA*04 "
                   "FT-PSK hashes; install hashcat 8+ (hcxtools 8.x)")
        if log is not None:
            log("!" + message)
        return False, message
    if supported is None and log is not None:
        log("! WPA*03/WPA*04 hashes require hashcat 8+; version unknown")
    return True, summary


def capture_argv(iface: str, channel: str, pcap: str,
                 bpf_path: str | None = None) -> list[str]:
    """Build the hcxdumptool 7/8 capture argument list."""
    argv = ["hcxdumptool", "-i", iface, "-c", channel, "-w", pcap,
            "--rds=1"]
    if bpf_path:
        argv += ["--bpf", bpf_path]
    return argv
