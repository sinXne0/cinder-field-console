"""Scope policy and active-action gating.

CINDER is passive by default.  An action marked active (anything that sends a
probe, changes a radio, or writes a pin) must:
  1. pass the local scope check,
  2. be confirmed by the operator, and
  3. be recorded in the session log.

There is no hidden bypass.  Payloads that use the CINDER SDK are held to the
same policy; direct process spawning is visible in the manifest's risk field
and in the run log.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass


HOSTNAME_RE = re.compile(r"^(?=.{1,253}$)([a-zA-Z0-9_](?:[a-zA-Z0-9_-]{0,61}[a-zA-Z0-9_])?\.)*[a-zA-Z0-9_](?:[a-zA-Z0-9_-]{0,61}[a-zA-Z0-9_])?\.?$")
MAC_RE = re.compile(r"^[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}$")


@dataclass
class Decision:
    allowed: bool
    reason: str = ""


class ScopeGuard:
    def __init__(self, enabled: bool, allow: list[str]):
        self.enabled = enabled
        self.allow = [a.strip() for a in allow if a.strip()]
        self._nets: list[ipaddress._BaseNetwork] = []
        self._hosts: set[str] = set()
        for entry in self.allow:
            try:
                self._nets.append(ipaddress.ip_network(entry, strict=False))
            except ValueError:
                self._hosts.add(entry.lower().rstrip("."))

    def check(self, target: str) -> Decision:
        target = (target or "").strip()
        if not target:
            return Decision(False, "no target given")
        if not self.enabled:
            return Decision(True, "scope enforcement is off; operator confirmation still required")
        # Wi-Fi BSSID / MAC target rung.  Allow entries are matched either as
        # exact MAC addresses or with the radio target added by the operator.
        if MAC_RE.match(target):
            bare_mac = target.lower()
            if bare_mac in self._hosts:
                return Decision(True, f"{bare_mac} is explicitly allowed")
            return Decision(False, f"{bare_mac} is outside the allowed scope")
        # IP literal
        try:
            ip = ipaddress.ip_address(target)
        except ValueError:
            ip = None
        if ip is not None:
            for net in self._nets:
                if ip.version == net.version and ip in net:
                    return Decision(True, f"{ip} is inside {net}")
            return Decision(False, f"{ip} is outside the allowed scope")
        # hostname
        if not HOSTNAME_RE.match(target):
            return Decision(False, "not a valid hostname or IP address")
        bare = target.lower().rstrip(".")
        if bare in self._hosts:
            return Decision(True, f"{bare} is explicitly allowed")
        # Resolve and re-check, but never allow a name that resolves off-scope.
        try:
            infos = socket.getaddrinfo(bare, None, proto=socket.IPPROTO_TCP)
        except OSError:
            return Decision(False, f"cannot resolve {bare}")
        resolved = []
        for info in infos:
            try:
                resolved.append(ipaddress.ip_address(info[4][0]))
            except ValueError:
                continue
        if not resolved:
            return Decision(False, f"{bare} has no usable address")
        outside = [ip for ip in resolved
                   if not any(ip.version == net.version and ip in net
                              for net in self._nets)]
        if outside:
            return Decision(
                False, f"{bare} resolves outside the allowed scope: "
                       + ", ".join(str(ip) for ip in outside[:3]))
        return Decision(True, f"{bare} resolves only inside the scope")


PASSIVE_HINT = (
    "Passive actions only listen, read local interfaces, or query files. "
    "Active actions transmit and need confirmation."
)
