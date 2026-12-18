"""Native CardputerZero App Store helpers.

The stock ``M5CardputerZero-AppStore`` validates its privilege escalation with
``sudo -k -S -v`` before installing a package.  On CardputerZero, ``kali`` is
already allowed to run commands via NOPASSWD, but ``sudo -v`` still asks for
a password with a plain NOPASSWD rule.  ``Defaults:kali !authenticate`` makes
the validation succeed without a prompt, so the App Store stays passwordless.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

APPSTORE = Path("/usr/share/APPLaunch/bin/M5CardputerZero-AppStore")
SUDOERS_PATH = Path("/etc/sudoers.d/zz-cinder-kali-nopasswd")
SUDOERS_TEXT = (
    "# Installed by CINDER: passwordless sudo for the device user so the\n"
    "# native CardputerZero App Store never prompts for a password.\n"
    "kali ALL=(ALL:ALL) NOPASSWD: ALL\n"
    "Defaults:kali !authenticate\n"
)
#: Existing image drop-ins that should be root-read-only for visudo.
LEGACY_SUDOERS = (Path("/etc/sudoers.d/kali-user"),)

_lock = threading.Lock()


def _permissions_ok(path: Path) -> bool:
    try:
        return (os.stat(path).st_mode & 0o777) == 0o440
    except OSError:
        return False


def _fix_legacy_modes() -> None:
    for legacy in LEGACY_SUDOERS:
        try:
            if legacy.is_file() and not _permissions_ok(legacy):
                os.chmod(legacy, 0o440)
        except OSError:
            pass


def ensure_passwordless_sudo() -> bool:
    """Ensure the passwordless App Store sudoers drop-in is installed."""
    if os.geteuid() != 0:
        return False
    with _lock:
        try:
            if (SUDOERS_PATH.is_file()
                    and SUDOERS_PATH.read_text(encoding="utf-8") == SUDOERS_TEXT
                    and _permissions_ok(SUDOERS_PATH)):
                _fix_legacy_modes()
                return True
        except OSError:
            pass
        _fix_legacy_modes()
        tmp: Path | None = None
        try:
            SUDOERS_PATH.parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(
                prefix=".cinder-sudoers-", dir=str(SUDOERS_PATH.parent))
            tmp = Path(name)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(SUDOERS_TEXT)
            os.chmod(tmp, 0o440)
            visudo = shutil.which("visudo")
            if visudo:
                result = subprocess.run(
                    [visudo, "-cf", str(tmp)], capture_output=True,
                    text=True, timeout=15, check=False)
                if result.returncode != 0:
                    return False
            os.replace(tmp, SUDOERS_PATH)
            os.chmod(SUDOERS_PATH, 0o440)
            tmp = None
            return True
        except (OSError, subprocess.SubprocessError):
            return False
        finally:
            if tmp is not None:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
