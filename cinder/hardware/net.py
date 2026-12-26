"""Network utilities.  Every transmitting action is active and scope-checked."""

from __future__ import annotations

import ipaddress
import socket

from .capability import tool


def resolve(name: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(name, None, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        return [f"!{name}: {exc}"]
    seen = []
    for info in infos:
        addr = info[4][0]
        if addr not in seen:
            seen.append(addr)
    return [f"{name} -> {addr}" for addr in seen] or [f"!{name}: no addresses"]


def _safe_target(value: str) -> str:
    text = str(value or "").strip()
    if (not text or text.startswith("-")
            or any(ch.isspace() or ord(ch) < 32 for ch in text)):
        return ""
    return text


def ping(target: str, count: int = 4, job=None) -> int:
    from ..jobs import stream_command
    target = _safe_target(target)
    if tool("ping") is None:
        if job:
            job.log("!ping is not installed")
        return 127
    if not target:
        if job:
            job.log("!invalid ping target")
        return 2
    return stream_command(job, ["ping", "-c", str(count), "-W", "2", "--", target],
                          timeout=count * 3 + 4)


def traceroute(target: str, job=None) -> int:
    from ..jobs import stream_command
    target = _safe_target(target)
    if tool("traceroute") is None:
        if job:
            job.log("!traceroute is not installed")
        return 127
    if not target:
        if job:
            job.log("!invalid traceroute target")
        return 2
    return stream_command(job, ["traceroute", "-w", "2", "-q", "1", "-m", "12",
                                "--", target],
                          timeout=50)


def http_head(url: str, job=None) -> int:
    from ..jobs import stream_command
    if tool("curl") is None:
        if job:
            job.log("!curl is not installed")
        return 127
    value = str(url or "").strip()
    if value.startswith("-"):
        if job:
            job.log("!invalid HTTP URL")
        return 2
    if not (value.startswith("http://") or value.startswith("https://")):
        value = "https://" + value
    return stream_command(job, ["curl", "-sS", "-I", "--max-time", "12", "--", value],
                          timeout=16)


def tcp_check(host: str, port: int, timeout: float = 3.0) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, f"{host}:{port} accepted"
    except OSError as exc:
        return False, f"{host}:{port} failed: {exc}"


def parse_target_port(text: str, default_port: int = 443) -> tuple[str, int] | None:
    text = text.strip()
    if not text:
        return None
    if text.startswith("["):
        close = text.find("]")
        if close < 0:
            return None
        host = text[1:close]
        tail = text[close + 1:]
        if not tail:
            return host, default_port
        if not tail.startswith(":"):
            return None
        try:
            port = int(tail[1:])
        except ValueError:
            return None
        if not 0 < port <= 65535:
            return None
        return host, port
    if text.count(":") == 1:
        host, port = text.rsplit(":", 1)
        try:
            port_num = int(port)
        except ValueError:
            return None
        if not host or not 0 < port_num <= 65535:
            return None
        return host, port_num
    return text.strip("[]"), default_port


def ip_literal(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False
