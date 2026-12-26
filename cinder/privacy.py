"""Screen privacy masking for filming and screenshots.

When Filming mode is enabled, CINDER replaces IPv4/IPv6 addresses, MAC/BSSID
values, hostnames/domains and known access-point names (SSIDs) with a shaded
run before they reach the framebuffer.  Masking happens in
:class:`cinder.ui.canvas.Canvas`, so every screen, dialog, toast and text view
is covered without per-screen changes.

Known SSIDs are registered by the Wi-Fi and reconnaissance layers as scan
results are parsed, and by operator input in SSID prompts.  The registry is
process-local, in memory only, and is never written to disk or logs.
"""

from __future__ import annotations

import ipaddress
import re
import threading

#: Shaded block: reads as a blur/censor bar in the bundled DejaVu faces.
MASK = "\u2592"

_IPV4_RE = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
_MAC_RE = re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![\w:])")
_IPV6_RE = re.compile(
    r"(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:])")
_DOMAIN_RE = re.compile(
    r"(?<![\w.-])"
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
    r"([A-Za-z]{2,24})"
    r"(?![\w-])")
_LABELED_HOST_RE = re.compile(
    r"(?i)\b(?:host(?:name)?|server|gateway|target|dns)\b"
    r"(?:\s*[:=]\s*|\s{2,})"
    r"([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)")
_URL_HOST_RE = re.compile(
    r"(?i)\bhttps?://([A-Za-z0-9](?:[A-Za-z0-9.-]{0,252}[A-Za-z0-9])?)")

#: File suffixes that should not be mistaken for country-code domains.
_FILE_SUFFIXES = {
    "md", "py", "sh", "js", "ts", "jsx", "tsx", "go", "rs", "rb", "pl",
    "c", "h", "cc", "cpp", "hpp", "java", "kt", "swift", "php", "txt",
    "json", "jsonl", "yaml", "yml", "toml", "ini", "cfg", "conf", "log",
    "csv", "tsv", "xml", "html", "htm", "css", "scss", "png", "jpg",
    "jpeg", "gif", "bmp", "svg", "webp", "ico", "pdf", "zip", "gz",
    "tgz", "bz2", "xz", "tar", "pcap", "pcapng", "cap", "ir", "db",
    "sqlite", "pem", "key", "crt", "cer", "sig", "asc", "service",
    "timer", "socket", "target", "mount", "desktop", "rules", "list",
    "dat", "bin", "so", "o", "a", "d", "tmp", "bak", "swp", "lock",
}
#: Words that can follow a host label but are not hostnames.
_HOST_SKIP = {
    "none", "off", "on", "open", "hidden", "unknown", "default", "active",
    "passive", "ready", "idle", "auto", "manual", "n/a",
}

_ENABLED = False
_HOSTNAMES = True
_SSIDS: dict[str, None] = {}
_SSID_RE: re.Pattern[str] | None = None
_LOCK = threading.RLock()
MAX_SSIDS = 256
MIN_SSID = 3


def enabled() -> bool:
    return _ENABLED


def set_enabled(value: bool) -> None:
    global _ENABLED
    _ENABLED = bool(value)


def hostnames() -> bool:
    return _HOSTNAMES


def set_hostnames(value: bool) -> None:
    global _HOSTNAMES
    _HOSTNAMES = bool(value)


def reset() -> None:
    """Clear the toggle and the learned SSID registry (tests/reloads)."""
    global _ENABLED, _HOSTNAMES, _SSID_RE
    with _LOCK:
        _ENABLED = False
        _HOSTNAMES = True
        _SSIDS.clear()
        _SSID_RE = None


def register_ssid(value) -> None:
    """Remember one access-point name so it can be masked later."""
    global _SSID_RE
    text = str(value or "").strip()
    if len(text) < MIN_SSID or text in ("<hidden>", "<broadcast>"):
        return
    with _LOCK:
        if text not in _SSIDS:
            _SSIDS[text] = None
            # Keep the registry bounded: probe requests are attacker-controlled.
            while len(_SSIDS) > MAX_SSIDS:
                _SSIDS.pop(next(iter(_SSIDS)))
            _SSID_RE = None


def register_networks(rows) -> None:
    """Learn SSIDs/probe names from ``WifiNetwork``, ``AP`` or dict rows."""
    for row in rows or []:
        if isinstance(row, dict):
            register_ssid(row.get("ssid", ""))
            probes = row.get("probed_ssids")
        else:
            register_ssid(getattr(row, "ssid", ""))
            probes = getattr(row, "probed_ssids", None)
        if probes:
            for value in probes:
                register_ssid(value)


def _valid_ipv4(token: str) -> bool:
    parts = token.split(".")
    return len(parts) == 4 and all(
        part.isdigit() and int(part) <= 255 for part in parts)


def _valid_ipv6(token: str) -> bool:
    try:
        ipaddress.ip_address(token)
    except ValueError:
        return False
    return True


def _valid_domain(match: re.Match[str]) -> bool:
    token = match.group(0)
    tld = match.group(1).lower()
    if tld not in _FILE_SUFFIXES:
        return True
    parts = token.lower().split(".")
    # ``README.md`` and ``main.py`` are files; ``sub.example.sh`` is a host.
    if len(parts) == 2:
        return False
    if len(parts) >= 3 and parts[-2] in _FILE_SUFFIXES:
        return False
    return True


def _valid_host(token: str) -> bool:
    value = token.strip().strip(".")
    if len(value) < 2 or len(value) > 253:
        return False
    if value.lower() in _HOST_SKIP:
        return False
    if not re.search(r"[A-Za-z]", value):
        return False
    if ":" in value or "/" in value:
        return False
    return True


def _ssid_pattern() -> re.Pattern[str] | None:
    global _SSID_RE
    with _LOCK:
        if _SSID_RE is not None:
            return _SSID_RE
        if not _SSIDS:
            return None
        parts = []
        for ssid in sorted(_SSIDS, key=len, reverse=True)[:MAX_SSIDS]:
            piece = re.escape(ssid)
            if ssid[0].isalnum():
                piece = r"(?<![A-Za-z0-9])" + piece
            if ssid[-1].isalnum():
                piece = piece + r"(?![A-Za-z0-9])"
            parts.append(piece)
        _SSID_RE = re.compile("|".join(parts), re.IGNORECASE)
        return _SSID_RE


def _mark(spans: list[bool], start: int, end: int) -> None:
    for index in range(start, end):
        spans[index] = True


def redact(text: str) -> str:
    """Return ``text`` with addresses and known AP names obscured."""
    if not _ENABLED or not text:
        return text
    value = str(text)
    spans = [False] * len(value)

    for match in _MAC_RE.finditer(value):
        _mark(spans, match.start(), match.end())
    for match in _IPV4_RE.finditer(value):
        if _valid_ipv4(match.group()):
            _mark(spans, match.start(), match.end())
    for match in _IPV6_RE.finditer(value):
        if not any(spans[match.start():match.end()]) and _valid_ipv6(match.group()):
            _mark(spans, match.start(), match.end())

    if _HOSTNAMES:
        for match in _DOMAIN_RE.finditer(value):
            if _valid_domain(match):
                _mark(spans, match.start(), match.end())
        for match in _LABELED_HOST_RE.finditer(value):
            if _valid_host(match.group(1)):
                _mark(spans, match.start(1), match.end(1))
        for match in _URL_HOST_RE.finditer(value):
            if _valid_host(match.group(1)):
                _mark(spans, match.start(1), match.end(1))

    pattern = _ssid_pattern()
    if pattern is not None:
        for match in pattern.finditer(value):
            _mark(spans, match.start(), match.end())

    out: list[str] = []
    index = 0
    while index < len(value):
        if not spans[index]:
            out.append(value[index])
            index += 1
            continue
        end = index
        while end < len(value) and spans[end]:
            end += 1
        out.append(MASK * (end - index))
        index = end
    return "".join(out)
