"""ZeroDesk service control and installer.

ZeroDesk for CP0 is a browser desktop packaged as ``zerodesk-cp0``.  CINDER
does not reimplement it; this module reports its state, starts/stops the
systemd unit, and can download/install the latest GitHub release.
"""

from __future__ import annotations

import base64
import json
import os
import pwd
import secrets
import tempfile
import socket
import time
from pathlib import Path

from .capability import run, tool

SERVICE = "zerodesk-cp0.service"
BINARY = "zerodesk-cp0"
API = "https://api.github.com/repos/richardhxwang/ZeroDesk/releases/latest"


def installed() -> bool:
    return tool(BINARY) is not None


def version() -> str:
    if not installed():
        return ""
    rc, out, _ = run(["dpkg-query", "-W", "-f=${Version}", "zerodesk-cp0"], timeout=5)
    return out.strip() if rc == 0 else ""


def active() -> bool:
    if not installed():
        return False
    rc, out, _ = run(["systemctl", "is-active", SERVICE], timeout=5)
    return rc == 0 and out.strip() == "active"


def enabled() -> bool:
    if not installed():
        return False
    rc, out, _ = run(["systemctl", "is-enabled", SERVICE], timeout=5)
    return rc == 0 and out.strip() == "enabled"


def local_ip() -> str:
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("192.0.2.1", 9))
            return probe.getsockname()[0]
        finally:
            probe.close()
    except OSError:
        return "127.0.0.1"


def address() -> str:
    return f"http://{local_ip()}:8686"


def control(action: str) -> tuple[bool, str]:
    if action not in ("start", "stop", "restart", "enable"):
        return False, "unsupported action"
    if not installed():
        return False, "ZeroDesk is not installed"
    rc, out, err = run(["systemctl", action, SERVICE], timeout=30)
    message = (out or err).strip()
    if rc == 0:
        return True, f"systemctl {action} ok"
    return False, message or f"systemctl {action} exited {rc}"


def logs(lines: int = 60) -> list[str]:
    if not installed():
        return ["ZeroDesk is not installed."]
    _rc, out, err = run(["journalctl", "-u", SERVICE, "-n", str(lines),
                        "--no-pager", "-o", "short-iso"], timeout=10)
    text = (out or err).strip()
    return text.splitlines() if text else ["no journal entries yet"]


def _release_asset() -> tuple[str, str, str]:
    """Return (version, asset_name, download_url) for the latest full deb."""
    if tool("curl") is None:
        return "", "", ""
    rc, out, err = run(["curl", "-fsSL", API], timeout=25)
    if rc != 0:
        return "", "", (err or out).strip()
    try:
        data = json.loads(out)
    except ValueError:
        return "", "", "invalid GitHub release JSON"
    version = str(data.get("tag_name", "")).lstrip("v")
    for asset in data.get("assets") or []:
        name = str(asset.get("name", ""))
        if name.endswith("+full_arm64.deb") or name.endswith("_arm64.deb"):
            return version, name, str(asset.get("browser_download_url", ""))
    return version, "", "no arm64 .deb in the latest release"


def install_latest(cache: Path, job=None) -> tuple[bool, str]:
    version_text, asset, url = _release_asset()
    if not url:
        return False, asset or "could not resolve the latest ZeroDesk release"
    if job:
        job.log(f"+ ZeroDesk {version_text or '?'} {asset}")
        job.log(f"$ download {url}")
    target = Path(cache) / asset
    target.parent.mkdir(parents=True, exist_ok=True)
    rc, out, err = run(["curl", "-fL", "--retry", "2", "-o", str(target), url],
                       timeout=180)
    if rc != 0 or not target.exists():
        return False, (err or out).strip() or "download failed"
    if job:
        job.log(f"+ downloaded {target.stat().st_size} bytes")
        job.log(f"$ apt-get install -y {target}")
    rc, out, err = run(["apt-get", "install", "-y", str(target)], timeout=300)
    if job:
        for line in (out + "\n" + err).splitlines():
            if line.strip():
                job.log(line.rstrip())
    if rc != 0:
        return False, f"apt-get exited {rc}"
    run(["systemctl", "enable", SERVICE], timeout=20)
    rc, out, err = run(["systemctl", "restart", SERVICE], timeout=30)
    if rc != 0:
        return False, (err or out).strip() or "service restart failed"
    return True, f"installed {version_text or ''}".strip()


def _device_user() -> tuple[str, int, int]:
    try:
        user = pwd.getpwnam("kali")
        return user.pw_name, user.pw_uid, user.pw_gid
    except KeyError:
        return "", os.getuid(), os.getgid()


def qr_path() -> Path:
    _name, uid, _gid = _device_user()
    return Path(f"/run/user/{uid}") / "zerodesk-qr"


def new_qr(ttl: int = 180) -> tuple[str, int]:
    """Mint a one-time ZeroDesk sign-in QR, like the device screen does."""
    name, uid, gid = _device_user()
    key = base64.b32encode(secrets.token_bytes(10)).decode().rstrip("=").lower()
    expires = int(time.time()) + max(30, ttl)
    path = qr_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        fd, temp_name = tempfile.mkstemp(prefix=".zerodesk-qr-",
                                         dir=str(path.parent))
        tmp = Path(temp_name)
        try:
            os.fchmod(fd, 0o600)
            if os.geteuid() == 0 and name:
                os.fchown(fd, uid, gid)
            with os.fdopen(fd, "w", encoding="ascii") as handle:
                fd = -1
                handle.write(f"{key} {expires}\n")
        finally:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
        # os.replace replaces a symlink itself rather than following it.
        os.replace(tmp, path)
        tmp = None
    except OSError:
        pass
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
    return f"http://{local_ip()}/q/{key}", expires


def qr_matrix(text: str) -> list[list[bool]]:
    try:
        import qrcode
    except ImportError:
        return []
    code = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M,
                         box_size=1, border=0)
    code.add_data(text)
    code.make(fit=True)
    return [[bool(cell) for cell in row] for row in code.get_matrix()]


def ensure_permissions() -> tuple[bool, str]:
    """Make the device user's cache writable by the ZeroDesk service."""
    name, uid, gid = _device_user()
    if not name:
        return False, "no kali user"
    home = Path(pwd.getpwnam(name).pw_dir)
    cache = home / ".cache"
    if not cache.exists():
        return True, "no cache yet"
    changed = False
    for path in (cache, cache / "zerodesk", cache / "zerodesk" / "packages"):
        if not path.exists():
            continue
        try:
            if path.stat().st_uid != uid or path.stat().st_gid != gid:
                os.chown(path, uid, gid)
                changed = True
        except OSError as exc:
            return False, str(exc)
    return True, "cache permissions repaired" if changed else "cache permissions ok"


RASPYJACK_SCRIPT = Path("/usr/share/APPLaunch/apps/raspyjack/run-raspyjack.sh")


def ensure_raspyjack_vfb() -> tuple[bool, str]:
    """Keep RaspyJack in ZeroDesk's virtual framebuffer when launched there.

    The upstream launcher calls sudo, which drops ZeroDesk's LD_PRELOAD and
    ZD_VFB variables; the app then draws directly on /dev/fb0 over CINDER.
    """
    if not RASPYJACK_SCRIPT.exists():
        return True, "RaspyJack not installed"
    text = RASPYJACK_SCRIPT.read_text(encoding="utf-8")
    if "sudo env LD_PRELOAD=" in text:
        return True, "RaspyJack launcher already fixed"
    old = '''  exec sudo RJ_GPIO_BACKEND="$RJ_GPIO_BACKEND" PYTHONUNBUFFERED=1 \\
       PYTHONPATH="$APP_DIR" XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR" \\
       PULSE_SERVER="$PULSE_SERVER" SDL_AUDIODRIVER="$SDL_AUDIODRIVER" \\
       python3 "$APP_DIR/raspyjack.py"'''
    new = '''  exec sudo env LD_PRELOAD="${LD_PRELOAD:-}" ZD_VFB="${ZD_VFB:-}" \\
       ZD_VKBD="${ZD_VKBD:-}" LV_LINUX_MOUSE_DEVICE="${LV_LINUX_MOUSE_DEVICE:-}" \\
       ZD_W="${ZD_W:-}" ZD_H="${ZD_H:-}" ZD_STRIDE="${ZD_STRIDE:-}" \\
       RJ_GPIO_BACKEND="$RJ_GPIO_BACKEND" PYTHONUNBUFFERED=1 \\
       PYTHONPATH="$APP_DIR" XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR" \\
       PULSE_SERVER="$PULSE_SERVER" SDL_AUDIODRIVER="$SDL_AUDIODRIVER" \\
       python3 "$APP_DIR/raspyjack.py"'''
    if old not in text:
        return False, "RaspyJack launcher pattern changed"
    RASPYJACK_SCRIPT.write_text(text.replace(old, new), encoding="utf-8")
    return True, "RaspyJack launcher patched for ZeroDesk"


def raspyjack_window_active() -> bool:
    rc, _, _ = run(["pgrep", "-f", "/usr/share/APPLaunch/apps/raspyjack/raspyjack.py"],
                   timeout=3)
    return rc == 0


def stop_raspyjack_windows() -> tuple[bool, str]:
    if not raspyjack_window_active():
        return True, "no RaspyJack window running"
    run(["pkill", "-f", "/usr/share/APPLaunch/apps/raspyjack/raspyjack.py"],
        timeout=5)
    run(["pkill", "-f", "run-raspyjack.sh"], timeout=5)
    return True, "RaspyJack window stopped"


def background_install_active() -> bool:
    rc, out, _ = run(["systemctl", "is-active", "raspyjack-provision.service"],
                     timeout=5)
    return rc == 0 and out.strip() in ("active", "activating")


def stop_background_installs() -> tuple[bool, str]:
    if not background_install_active():
        return True, "no background install running"
    if package_lock_held():
        return False, ("a package install is in progress; let it finish before "
                       "stopping provisioning")
    rc, out, err = run(["systemctl", "stop", "raspyjack-provision.service"],
                       timeout=60)
    return rc == 0, (out or err).strip() or "provisioning stopped"


def package_lock_held() -> bool:
    rc, _, _ = run(["fuser", "/var/lib/dpkg/lock-frontend"], timeout=3)
    return rc == 0


def repair_packages(job=None, wait: int = 180) -> bool:
    """Finish interrupted apt/dpkg installs left half-configured."""
    deadline = time.time() + max(0, wait)
    while package_lock_held() and time.time() < deadline:
        if job:
            job.log("+ waiting for the background package install to finish")
        time.sleep(2)
    ok = True
    for argv in (["dpkg", "--configure", "-a"],
                 ["apt-get", "-f", "install", "-y"]):
        if job:
            job.log("$ " + " ".join(argv))
        rc, out, err = run(argv, timeout=300)
        text = ((out or "") + "\n" + (err or "")).strip()
        if job and text:
            for line in text.splitlines():
                job.log(line.rstrip())
        if rc != 0:
            ok = False
            if job:
                job.log(f"!{' '.join(argv)} exited {rc}")
    return ok


def status_lines() -> list[str]:
    if not installed():
        return [
            "# ZeroDesk",
            "installed  no",
            "",
            "Use Install / update to download the latest",
            "zerodesk-cp0 .deb from GitHub Releases.",
        ]
    return [
        "# ZeroDesk",
        "installed  yes",
        f"version    {version() or '?'}",
        f"service    {'active' if active() else 'stopped'}",
        f"enabled    {enabled()}",
        f"address    {address()}",
        "also       http://zerodesk.local",
    ]
