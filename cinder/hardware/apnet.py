"""Shared hostapd filters and optional internet sharing for Cinder APs."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .capability import run, tool


@dataclass
class NatState:
    enabled: bool = False
    upstream: str = ""
    ap_iface: str = ""
    previous_forward: str = ""
    rules: list[list[str]] = field(default_factory=list)


def _ensure_rule(argv: list[str], timeout: float = 8) -> tuple[bool, bool]:
    """Return (ok, newly_added); pre-existing rules are not ours to delete."""
    rc, _, _ = run(["iptables", "-C"] + argv, timeout=timeout)
    if rc == 0:
        return True, False
    rc, _, _ = run(["iptables", "-A"] + argv, timeout=timeout)
    return rc == 0, rc == 0


def enable_nat(upstream: str, ap_iface: str, job) -> NatState:
    """Forward AP clients to an upstream interface with MASQUERADE."""
    state = NatState(upstream=upstream, ap_iface=ap_iface)
    if not upstream or not ap_iface or upstream == ap_iface:
        job.log("!NAT needs a separate upstream interface")
        return state
    if tool("iptables") is None:
        job.log("!iptables is missing")
        return state
    try:
        state.previous_forward = Path("/proc/sys/net/ipv4/ip_forward").read_text().strip()
    except OSError:
        state.previous_forward = "0"
    rc, _, err = run(["sysctl", "-w", "net.ipv4.ip_forward=1"], timeout=5)
    if rc != 0:
        job.log(f"!ip_forward: {(err or '').strip() or 'failed'}")
        return state
    rules = [
        ["-t", "nat", "POSTROUTING", "-o", upstream, "-j", "MASQUERADE"],
        ["FORWARD", "-i", ap_iface, "-o", upstream, "-j", "ACCEPT"],
        ["FORWARD", "-i", upstream, "-o", ap_iface, "-m", "conntrack",
         "--ctstate", "RELATED,ESTABLISHED", "-j", "ACCEPT"],
    ]
    for rule in rules:
        ok, added = _ensure_rule(rule)
        if ok:
            if added:
                state.rules.append(rule)
        else:
            job.log(f"!iptables failed: {' '.join(rule)}")
    state.enabled = True
    if state.rules:
        job.log(f"+ NAT {ap_iface} -> {upstream}")
    else:
        job.log("!NAT rules could not be installed")
    return state


def disable_nat(state: NatState, job=None) -> None:
    if not state.enabled:
        return
    for rule in state.rules:
        run(["iptables", "-D"] + rule, timeout=8)
    if state.previous_forward in ("0", "1"):
        run(["sysctl", "-w", f"net.ipv4.ip_forward={state.previous_forward}"], timeout=5)
    if job is not None:
        job.log("+ NAT removed")


def apply_hostapd_filters(lines: list[str], run_dir: Path,
                          allow_macs: list[str] | None = None,
                          deny_macs: list[str] | None = None,
                          max_clients: int = 0,
                          isolate: bool = False) -> list[str]:
    """Append hostapd MAC/client filter directives."""
    allow = [" ".join(str(value).split()) for value in (allow_macs or [])
             if str(value).strip()]
    deny = [" ".join(str(value).split()) for value in (deny_macs or [])
            if str(value).strip()]
    try:
        run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        pass
    if allow:
        path = run_dir / "allow_macs.txt"
        try:
            path.write_text("\n".join(allow) + "\n", encoding="utf-8")
            lines += ["macaddr_acl=1", f"accept_mac_file={path}"]
        except OSError:
            pass
    elif deny:
        path = run_dir / "deny_macs.txt"
        try:
            path.write_text("\n".join(deny) + "\n", encoding="utf-8")
            lines += ["macaddr_acl=0", f"deny_mac_file={path}"]
        except OSError:
            pass
    if max_clients:
        try:
            limit = max(1, min(128, int(max_clients)))
        except (TypeError, ValueError):
            limit = 0
        if limit:
            lines.append(f"max_num_sta={limit}")
    if isolate:
        lines.append("ap_isolate=1")
    return lines


def dnsmasq_upstream_conf(nat: bool, gateway: str) -> list[str]:
    """dnsmasq directives for NAT mode versus captive-only mode."""
    if nat:
        return []
    return ["no-resolv", f"address=/#/{gateway}"]
