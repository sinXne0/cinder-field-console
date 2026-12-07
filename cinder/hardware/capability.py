"""Capability model shared by every adapter."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field


@dataclass
class Capability:
    key: str
    label: str
    status: str  # verified | ready | available | unverified | degraded | unavailable | error | denied
    detail: str = ""
    tools: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status in ("verified", "ready", "available", "unverified", "degraded")

    def as_text(self) -> str:
        return f"{self.label}: {self.status}" + (f" ({self.detail})" if self.detail else "")


def tool(name: str) -> str | None:
    return shutil.which(name)


def have(*names: str) -> tuple[bool, list[str]]:
    found = [n for n in names if shutil.which(n)]
    return len(found) == len(names), found


def cap(key: str, label: str, tools: list[str], *, node: str | None = None,
        hardware: bool = True, verified: bool = False, note: str = "") -> Capability:
    """Build a capability from tool and device-node probes.

    ``available`` means the local dependency exists but the physical path has
    not been exercised on this exact build.  ``ready`` is reserved for
    file-only features that were actually exercised by the test suite.
    ``verified`` is only passed for paths that were exercised on the physical
    CardputerZero, or on the target Python for the payload runtime.
    """
    missing = [t for t in tools if shutil.which(t) is None]
    if node is not None:
        import os
        if not os.path.exists(node):
            missing.append(node)
    if missing:
        return Capability(key, label, "unavailable", "missing " + ", ".join(missing), tools)
    if verified:
        return Capability(key, label, "verified", note or "exercised on this device", tools)
    status = "unverified" if hardware else "ready"
    detail = note or ("dependency present; physical path unverified" if hardware else "")
    return Capability(key, label, status, detail, tools)


def run(argv: list[str], timeout: float = 8.0, input_text: str | None = None) -> tuple[int, str, str]:
    """Run a command without a shell and never raise."""
    try:
        proc = subprocess.run(
            argv,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            errors="replace",
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", f"{argv[0]}: not found"
    except subprocess.TimeoutExpired:
        return 124, "", f"{argv[0]}: timed out after {timeout:.1f}s"
    except OSError as exc:
        return 126, "", str(exc)
