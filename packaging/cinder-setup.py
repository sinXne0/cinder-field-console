#!/usr/bin/env python3
"""First-boot Wi-Fi and device setup portal for Cinder.

On a fresh image, Cinder starts a temporary AP named ``Cinder-Setup`` and
serves this wizard at ``http://192.168.4.1``.  The user joins the AP, enters
the real Wi-Fi details and a few device preferences, and the service switches
to the client network and marks itself provisioned.  The service exits after
the first successful setup or after its systemd runtime limit.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import pwd
import re
import secrets
import signal
import stat
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template

ROOT = Path("/opt/cinder")
SETTINGS = Path("/var/lib/cinder/settings.json")
MARKER = Path("/var/lib/cinder/.provisioned")
AP_NAME = "Cinder-Setup"
#: Per-process WPA2 passphrase; printed to the local journal at startup so the
#: operator can join the temporary AP without a hardcoded public password.
AP_PSK = secrets.token_urlsafe(12)
AP_ADDR = "192.168.4.1"
PORT = 80
HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
VERSION_RE = re.compile(r'__version__\s*=\s*"([^"]+)"')
UPDATE_URL = "https://sinXne0.github.io/cinder-field-console/version.json"
PASSWORD_ITERATIONS = 210_000  # keep in sync with cinder/webui.py
SSH_PREFIXES = ("ssh-", "ecdsa-", "sk-")
DEFAULT_TZ = "Etc/UTC"
FALLBACK_TIMEZONES = [
    "Etc/UTC", "Europe/London", "Europe/Berlin", "Europe/Paris",
    "Europe/Madrid", "Europe/Rome", "Europe/Amsterdam", "Europe/Warsaw",
    "America/New_York", "America/Chicago", "America/Denver",
    "America/Los_Angeles", "America/Sao_Paulo", "Asia/Tokyo",
    "Asia/Shanghai", "Asia/Singapore", "Asia/Kolkata", "Asia/Dubai",
    "Australia/Sydney", "Pacific/Auckland",
]
SERVER: ThreadingHTTPServer | None = None
_TZ_CACHE: list[str] | None = None


def log(message: str) -> None:
    print(f"cinder-setup: {message}", flush=True)


def run(argv: list[str], timeout: float = 25) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              timeout=timeout, errors="replace")
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, "", str(exc)


def wifi_iface() -> str:
    rc, out, _ = run(["nmcli", "-t", "-f", "DEVICE,TYPE", "device", "status"])
    if rc != 0:
        return ""
    names = []
    for line in out.splitlines():
        parts = line.rsplit(":", 1)
        if len(parts) == 2 and parts[1] == "wifi":
            names.append(parts[0])
    for preferred in ("wlan1", "wlan0"):
        if preferred in names:
            return preferred
    return names[0] if names else ""


def active_client(iface: str) -> bool:
    rc, out, _ = run(["nmcli", "-t", "-f", "NAME,TYPE,DEVICE",
                      "connection", "show", "--active"])
    if rc != 0:
        return False
    for line in out.splitlines():
        parts = line.split(":", 2)
        if len(parts) == 3 and parts[1] == "802-11-wireless" and parts[2] == iface:
            if parts[0] != AP_NAME:
                return True
    return False


def scan_networks(iface: str) -> list[str]:
    run(["nmcli", "device", "wifi", "rescan", "ifname", iface], timeout=20)
    time.sleep(2)
    rc, out, _ = run(["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY",
                      "device", "wifi", "list", "ifname", iface])
    if rc != 0:
        return []
    found = []
    for line in out.splitlines():
        ssid = line.split(":", 1)[0].strip()
        if ssid and ssid not in found and ssid != AP_NAME:
            found.append(ssid)
    return found[:24]


def start_hotspot(iface: str) -> bool:
    run(["nmcli", "connection", "down", AP_NAME])
    run(["nmcli", "connection", "delete", AP_NAME])
    rc, _, err = run([
        "nmcli", "connection", "add", "type", "wifi", "ifname", iface,
        "con-name", AP_NAME, "autoconnect", "no", "ssid", AP_NAME,
    ])
    if rc != 0:
        log(f"cannot create setup AP: {err}")
        return False
    rc, _, err = run([
        "nmcli", "connection", "modify", AP_NAME,
        "802-11-wireless.mode", "ap",
        "ipv4.method", "shared",
        "ipv4.addresses", f"{AP_ADDR}/24",
        "ipv6.method", "ignore",
        "802-11-wireless-security.key-mgmt", "wpa-psk",
        "802-11-wireless-security.psk", AP_PSK,
    ])
    if rc != 0:
        log(f"cannot configure setup AP: {err}")
        return False
    rc, _, err = run(["nmcli", "connection", "up", AP_NAME], timeout=40)
    if rc != 0:
        log(f"cannot start setup AP: {err}")
        return False
    log(f"setup AP {AP_NAME} on {iface}; open http://{AP_ADDR}")
    return True


# ---------------------------------------------------------------------------
# first-boot preferences


def timezone_now() -> str:
    rc, out, _ = run(["timedatectl", "show", "-p", "Timezone", "--value"])
    return out if rc == 0 and out else DEFAULT_TZ


def timezones() -> list[str]:
    global _TZ_CACHE
    if _TZ_CACHE is not None:
        return _TZ_CACHE
    rc, out, _ = run(["timedatectl", "list-timezones"])
    rows = [line.strip() for line in out.splitlines() if line.strip()] \
        if rc == 0 else []
    if not rows:
        rows = list(FALLBACK_TIMEZONES)
    current = timezone_now()
    if current and current not in rows:
        rows.insert(0, current)
    _TZ_CACHE = rows
    return rows


def valid_timezone(value: str) -> bool:
    value = value.strip()
    if not value:
        return True
    return value in timezones()


def hash_password(password: str) -> str:
    """Return the same PBKDF2 format used by cinder/webui.py."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"),
                                 salt, PASSWORD_ITERATIONS)
    return "pbkdf2_sha256$%d$%s$%s" % (
        PASSWORD_ITERATIONS,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(digest).decode("ascii"),
    )


def normalise_ssh_key(text: str) -> str:
    """Return one valid OpenSSH public-key line, or an empty string."""
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    if not lines:
        return ""
    if len(lines) != 1:
        return ""
    parts = lines[0].split()
    if len(parts) < 2 or len(parts) > 3:
        return ""
    kind, blob = parts[0], parts[1]
    if not kind.startswith(SSH_PREFIXES):
        return ""
    try:
        decoded = base64.b64decode(blob.encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError):
        return ""
    if len(decoded) < 32:
        return ""
    return " ".join(parts)


def install_ssh_key(text: str) -> str:
    key = normalise_ssh_key(text)
    if not key:
        return "SSH key skipped: not a valid public key"
    try:
        user = pwd.getpwnam("kali")
    except KeyError:
        user = pwd.getpwuid(os.geteuid())
    home = Path(user.pw_dir)
    ssh_dir = home / ".ssh"
    target = ssh_dir / "authorized_keys"
    try:
        try:
            dir_stat = os.lstat(ssh_dir)
        except FileNotFoundError:
            ssh_dir.mkdir(mode=0o700, parents=True)
        else:
            if stat.S_ISLNK(dir_stat.st_mode) or not stat.S_ISDIR(dir_stat.st_mode):
                return "SSH key not installed: unsafe .ssh directory"
        os.chmod(ssh_dir, 0o700)
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(target, flags, 0o600)
        except OSError as exc:
            return f"SSH key not installed: unsafe authorized_keys ({exc})"
        with os.fdopen(fd, "r+", encoding="utf-8") as handle:
            st = os.fstat(handle.fileno())
            if not stat.S_ISREG(st.st_mode):
                return "SSH key not installed: authorized_keys is not a file"
            existing = handle.read()
            if key not in existing.splitlines():
                if existing and not existing.endswith("\n"):
                    existing += "\n"
                handle.seek(0)
                handle.write(existing + key + "\n")
                handle.truncate()
        os.chmod(target, 0o600)
        os.chown(ssh_dir, user.pw_uid, user.pw_gid,
                 follow_symlinks=False)
        os.chown(target, user.pw_uid, user.pw_gid, follow_symlinks=False)
    except OSError as exc:
        return f"SSH key not installed: {exc}"
    return f"SSH key installed for {user.pw_name}"


def write_settings(updates: dict) -> str:
    try:
        current = json.loads(SETTINGS.read_text(encoding="utf-8"))
        if not isinstance(current, dict):
            current = {}
    except (OSError, ValueError):
        current = {}
    current.update(updates)
    tmp = None
    try:
        SETTINGS.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(prefix=".settings-", suffix=".tmp",
                                   dir=str(SETTINGS.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(current, indent=2) + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, SETTINGS)
        tmp = None
    except OSError as exc:
        return f"Settings not saved: {exc}"
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    return "Saved privacy and web UI preferences"


def set_timezone(value: str) -> str:
    value = value.strip()
    if not value:
        return "Timezone unchanged"
    if not valid_timezone(value):
        return "Timezone skipped: unknown zone"
    rc, _, err = run(["timedatectl", "set-timezone", value], timeout=20)
    if rc != 0:
        return f"Timezone not set: {err or rc}"
    return f"Timezone set to {value}"


def local_version() -> str:
    for path in (ROOT / "cinder" / "version.py",
                 Path(__file__).resolve().parent.parent / "cinder" / "version.py"):
        try:
            match = VERSION_RE.search(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        if match:
            return match.group(1)
    return "0.0.0"


def _version_key(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", value)) or (0,)


def check_update() -> str:
    local = local_version()
    request = urllib.request.Request(
        UPDATE_URL, headers={"User-Agent": f"Cinder-Setup/{local}"})
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            data = json.loads(response.read().decode("utf-8", "replace"))
    except Exception as exc:  # network, TLS, JSON; never block setup
        return f"Update check skipped: {type(exc).__name__}"
    remote = str(data.get("version") or "")
    if remote and _version_key(remote) > _version_key(local):
        return f"Update available: {remote} (current {local})"
    return f"Up to date ({local})"


def restart_cinder() -> str:
    rc, _, err = run(["systemctl", "restart", "cinder.service"], timeout=40)
    if rc != 0:
        return "Cinder will apply settings on next start"
    return "Cinder restarted with the new settings"


def apply_preferences(timezone: str, webui_password: str, ssh_key: str,
                      privacy: bool, hostnames: bool, auto_webui: bool,
                      webui_autostart: bool, update_check: bool) -> list[str]:
    details = []
    updates = {
        "first_run": False,
        "privacy_blur": bool(privacy),
        "privacy_hostnames": bool(hostnames),
        "privacy_auto_webui": bool(auto_webui),
        "webui_autostart": bool(webui_autostart),
    }
    if webui_password:
        updates["webui_password_hash"] = hash_password(webui_password)
        updates["webui_passwordless"] = False
    else:
        # The form promises "blank keeps admin": keep the default password
        # protected instead of silently provisioning open access.
        updates["webui_password_hash"] = ""
        updates["webui_passwordless"] = False
    details.append(write_settings(updates))
    details.append(set_timezone(timezone))
    if ssh_key.strip():
        details.append(install_ssh_key(ssh_key))
    if update_check:
        details.append(check_update())
    details.append(restart_cinder())
    return details


# ---------------------------------------------------------------------------
# provisioning


def provision(iface: str, ssid: str, password: str, hostname: str,
              timezone: str = "", webui_password: str = "", ssh_key: str = "",
              privacy: bool = False, hostnames: bool = True,
              auto_webui: bool = True, webui_autostart: bool = False,
              update_check: bool = True) -> tuple[bool, str, list[str]]:
    ssid = ssid.strip()
    hostname = hostname.strip() or "cinder"
    if not ssid or len(ssid) > 32:
        return False, "SSID must be 1-32 characters.", []
    if password and not 8 <= len(password) <= 63:
        return False, "Wi-Fi password must be 8-63 characters, or blank for open.", []
    if not HOST_RE.match(hostname):
        return False, "Hostname must use letters, digits and hyphens.", []
    if not valid_timezone(timezone):
        return False, "Unknown timezone.", []
    if ssh_key.strip() and not normalise_ssh_key(ssh_key):
        return False, "SSH key must be one valid OpenSSH public key.", []
    if webui_password and not 4 <= len(webui_password) <= 64:
        return False, "Web UI password must be 4-64 characters.", []

    run(["nmcli", "connection", "delete", "id", ssid])
    add = ["nmcli", "connection", "add", "type", "wifi", "ifname", iface,
           "con-name", ssid, "ssid", ssid]
    if password:
        add += ["802-11-wireless-security.key-mgmt", "wpa-psk",
                "802-11-wireless-security.psk", password]
    rc, _, err = run(add)
    if rc != 0:
        return False, f"Could not create Wi-Fi profile: {err}", []
    run(["nmcli", "connection", "modify", ssid, "connection.autoconnect", "yes"])

    run(["nmcli", "connection", "down", AP_NAME])
    run(["nmcli", "connection", "delete", AP_NAME])
    rc, _, err = run(["nmcli", "connection", "up", "id", ssid], timeout=60)
    if rc != 0:
        start_hotspot(iface)
        return False, f"Could not join {ssid}: {err}", []

    run(["hostnamectl", "set-hostname", hostname])
    details = apply_preferences(
        timezone, webui_password, ssh_key, privacy, hostnames, auto_webui,
        webui_autostart, update_check)
    try:
        MARKER.parent.mkdir(parents=True, exist_ok=True)
        MARKER.write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ") + "\n",
                          encoding="utf-8")
    except OSError as exc:
        details.append(f"Provision marker not written: {exc}")
    log(f"provisioned ssid={ssid} hostname={hostname}")
    return True, "Connected. You can disconnect from Cinder-Setup.", details


# ---------------------------------------------------------------------------
# web wizard

PAGE = Template("""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Cinder Setup</title>
<style>
:root{color-scheme:dark}body{margin:0;background:#080c10;color:#d8e2e8;
font:16px system-ui,sans-serif}main{max-width:460px;margin:0 auto;padding:28px 20px}
h1{color:#36c9b2;font-size:28px;margin:0 0 6px}h2{color:#b9c7cf;font-size:17px;
margin:26px 0 4px;border-top:1px solid #22313b;padding-top:18px}
p{color:#94a3ad;line-height:1.45}label{display:block;margin:14px 0 6px;
color:#b9c7cf;font-size:14px}label.check{margin:12px 0;color:#d8e2e8}
input[type=text],input[type=password],select,textarea{width:100%;box-sizing:border-box;
padding:12px;border:1px solid #26333c;border-radius:8px;background:#0e151a;
color:#eef5f8;font-size:16px}textarea{min-height:74px;font:13px ui-monospace,monospace}
input[type=checkbox]{margin-right:8px;transform:scale(1.2)}
button{margin-top:24px;width:100%;padding:14px;border:0;border-radius:8px;
background:#36c9b2;color:#04110f;font-size:16px;font-weight:700}
code{color:#d9b45a}.note{background:#101920;border:1px solid #22313b;
padding:12px;border-radius:8px;margin:18px 0}.hint{color:#6f818c;font-size:13px;
margin:6px 0}.ok{color:#9ee86b}.bad{color:#ff7b7b}li{margin:6px 0;color:#b9c7cf}
</style></head><body><main>
<h1>Cinder Setup</h1>
<div class="note"><strong>1. Join this network</strong><br>
Wi-Fi <code>$ap</code> &middot; password <code>$psk</code><br>
Then open <code>http://$addr</code> on this device.</div>
$message
<form method="post" action="/setup">
<input type="hidden" name="token" value="$token">
<h2>2. Connect to Wi-Fi</h2>
<label for="ssid">Wi-Fi network</label>
<input id="ssid" name="ssid" list="nets" required autocomplete="off"
 value="$ssid" placeholder="Your Wi-Fi name">
<datalist id="nets">$options</datalist>
<label for="password">Wi-Fi password</label>
<input id="password" name="password" type="password" autocomplete="off"
 placeholder="Leave blank for open network">
<label for="hostname">Device name</label>
<input id="hostname" name="hostname" value="$hostname" required>

<h2>3. Device preferences</h2>
<label for="timezone">Timezone</label>
<select id="timezone" name="timezone">$timezone_options</select>
<label for="webui_password">Web UI password</label>
<input id="webui_password" name="webui_password" type="password"
 autocomplete="new-password" placeholder="Optional; blank keeps admin">
<p class="hint">4-64 characters. The browser mirror is reachable on your LAN.</p>
<label for="ssh_key">SSH public key</label>
<textarea id="ssh_key" name="ssh_key" spellcheck="false"
 placeholder="ssh-ed25519 AAAA... you@laptop (optional)"></textarea>
<label class="check"><input type="checkbox" name="webui_autostart" $webui_autostart>
Start the virtual web UI on boot</label>

<h2>4. Privacy defaults</h2>
<label class="check"><input type="checkbox" name="privacy" $privacy_checked>
Start with Filming mode on (mask IPs, APs and hosts)</label>
<label class="check"><input type="checkbox" name="hostnames" $hostnames_checked>
Mask hostnames and domains</label>
<label class="check"><input type="checkbox" name="auto_webui" $auto_checked>
Auto-blur while a browser views the virtual web UI</label>

<h2>5. Update check</h2>
<label class="check"><input type="checkbox" name="update_check" $update_checked>
Check the release feed after connecting</label>

<button type="submit">Finish setup</button>
</form>
<div class="note">The setup AP turns off after a successful connection.
Cinder applies the preferences and restarts once.</div>
</main></body></html>""")

RESULT_PAGE = Template("""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Cinder Setup complete</title>
<style>
:root{color-scheme:dark}body{margin:0;background:#080c10;color:#d8e2e8;
font:16px system-ui,sans-serif}main{max-width:460px;margin:0 auto;padding:32px 20px}
h1{color:#36c9b2;font-size:28px;margin:0 0 10px}p{color:#94a3ad;line-height:1.45}
.ok{color:#9ee86b}.note{background:#101920;border:1px solid #22313b;
padding:12px;border-radius:8px;margin:20px 0}li{margin:8px 0;color:#b9c7cf}
code{color:#d9b45a}</style></head><body><main>
<h1>Setup complete</h1>
<p class="ok">$message</p>
<ul>$details</ul>
<div class="note">Disconnect from <code>$ap</code>. The device joins your
Wi-Fi and the setup AP turns off. Open the web UI later from
<strong>Settings &rarr; Web UI address</strong>.</div>
</main></body></html>""")


def _checkbox(value: bool) -> str:
    return "checked" if value else ""


def _timezone_options(current: str) -> str:
    rows = []
    for name in timezones():
        selected = " selected" if name == current else ""
        label = html.escape(name)
        rows.append(f'<option value="{label}"{selected}>{label}</option>')
    return "".join(rows)


def render_page(message: str = "", values: dict | None = None,
                token: str = "") -> str:
    values = values or {}
    current = str(values.get("timezone") or timezone_now())
    return PAGE.substitute(
        ap=AP_NAME, psk=html.escape(AP_PSK, quote=True), addr=AP_ADDR,
        token=html.escape(str(token or ""), quote=True), message=message,
        ssid=html.escape(str(values.get("ssid") or ""), quote=True),
        hostname=html.escape(str(values.get("hostname") or "cinder"),
                            quote=True),
        options=values.get("options") or "",
        timezone_options=_timezone_options(current),
        webui_autostart=_checkbox(bool(values.get("webui_autostart"))),
        privacy_checked=_checkbox(bool(values.get("privacy"))),
        hostnames_checked=_checkbox(bool(values.get("hostnames", True))),
        auto_checked=_checkbox(bool(values.get("auto_webui", True))),
        update_checked=_checkbox(bool(values.get("update_check", True))),
    )


class Handler(BaseHTTPRequestHandler):
    server_version = "CinderSetup/2.0"

    def log_message(self, fmt, *args):
        log(f"http {self.address_string()} {fmt % args}")

    def _send(self, status: int, body: str) -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        if path not in ("/", "/index.html"):
            self._send(404, "<h1>Not found</h1>")
            return
        iface = getattr(self.server, "iface", "")
        nets = scan_networks(iface) if iface else []
        options = "".join(
            f'<option value="{html.escape(net, quote=True)}"></option>'
            for net in nets)
        self._send(200, render_page(
            values={"options": options},
            token=getattr(self.server, "token", "")))

    def do_POST(self):  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        if path != "/setup":
            self._send(404, "<h1>Not found</h1>")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > 16384:
            self._send(400, "<h1>Bad request</h1>")
            return
        body = self.rfile.read(length).decode("utf-8", "replace")
        form = urllib.parse.parse_qs(body)
        expected = str(getattr(self.server, "token", "") or "")
        supplied = str((form.get("token") or [""])[0])
        if not expected or not supplied or not secrets.compare_digest(
                supplied.encode("utf-8"), expected.encode("utf-8")):
            time.sleep(1.0)
            self._send(403, "<h1>Setup token invalid; reload the page.</h1>")
            return
        values = {
            "ssid": (form.get("ssid") or [""])[0],
            "hostname": (form.get("hostname") or ["cinder"])[0],
            "timezone": (form.get("timezone") or [timezone_now()])[0],
            "privacy": "privacy" in form,
            "hostnames": "hostnames" in form,
            "auto_webui": "auto_webui" in form,
            "webui_autostart": "webui_autostart" in form,
            "update_check": "update_check" in form,
        }
        iface = getattr(self.server, "iface", "")
        ok, message, details = provision(
            iface,
            ssid=values["ssid"],
            password=(form.get("password") or [""])[0],
            hostname=values["hostname"],
            timezone=values["timezone"],
            webui_password=(form.get("webui_password") or [""])[0],
            ssh_key=(form.get("ssh_key") or [""])[0],
            privacy=values["privacy"],
            hostnames=values["hostnames"],
            auto_webui=values["auto_webui"],
            webui_autostart=values["webui_autostart"],
            update_check=values["update_check"],
        )
        if ok:
            rows = "".join(f"<li>{html.escape(row)}</li>" for row in details)
            self._send(200, RESULT_PAGE.substitute(
                ap=AP_NAME, message=html.escape(message), details=rows))
            stop_event = getattr(self.server, "stop_event", None)
            if stop_event is not None:
                stop_event.set()
            return
        body = render_page(
            message=f'<p class="bad">{html.escape(message)}</p>',
            values=values, token=expected)
        self._send(200, body)


def main() -> int:
    global SERVER
    if MARKER.exists():
        log("already provisioned")
        return 0
    iface = wifi_iface()
    if not iface:
        log("no Wi-Fi interface")
        return 0
    if active_client(iface):
        details = apply_preferences(
            timezone_now(), "", "", False, True, True, False, False)
        try:
            MARKER.parent.mkdir(parents=True, exist_ok=True)
            MARKER.write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ") + "\n",
                              encoding="utf-8")
        except OSError as exc:
            log(f"provision marker not written: {exc}")
        log("Wi-Fi already connected; applied secure defaults and marked "
            "provisioned")
        for row in details:
            log(row)
        return 0
    if not start_hotspot(iface):
        return 1
    log(f"setup AP {AP_NAME} password {AP_PSK}")
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.iface = iface
    server.token = secrets.token_urlsafe(24)
    server.stop_event = threading.Event()
    server.timeout = 1.0
    SERVER = server

    def _request_stop(_signum=None, _frame=None):
        server.stop_event.set()

    try:
        signal.signal(signal.SIGTERM, _request_stop)
        signal.signal(signal.SIGINT, _request_stop)
    except (ValueError, OSError):
        pass
    log(f"setup page http://{AP_ADDR}")
    try:
        while not server.stop_event.is_set():
            server.handle_request()
    finally:
        server.server_close()
        run(["nmcli", "connection", "down", AP_NAME])
        run(["nmcli", "connection", "delete", AP_NAME])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
