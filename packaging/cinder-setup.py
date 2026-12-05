#!/usr/bin/env python3
"""First-boot Wi-Fi setup portal for Cinder.

On a fresh image, Cinder starts a temporary AP named ``Cinder-Setup`` and
serves this page at ``http://192.168.4.1``.  The user joins the AP, enters the
real Wi-Fi SSID/password and a hostname, and the device switches to the client
network and marks itself provisioned.  The service exits after the first
successful setup or after its systemd runtime limit.
"""

from __future__ import annotations

import html
import re
import subprocess
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template

MARKER = Path("/var/lib/cinder/.provisioned")
AP_NAME = "Cinder-Setup"
AP_PSK = "cinder-setup"
AP_ADDR = "192.168.4.1"
PORT = 80
HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
SERVER: ThreadingHTTPServer | None = None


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


def provision(iface: str, ssid: str, password: str, hostname: str) -> tuple[bool, str]:
    ssid = ssid.strip()
    hostname = hostname.strip() or "cinder"
    if not ssid or len(ssid) > 32:
        return False, "SSID must be 1-32 characters."
    if password and not 8 <= len(password) <= 63:
        return False, "Wi-Fi password must be 8-63 characters, or blank for open."
    if not HOST_RE.match(hostname):
        return False, "Hostname must use letters, digits and hyphens."

    run(["nmcli", "connection", "delete", "id", ssid])
    add = ["nmcli", "connection", "add", "type", "wifi", "ifname", iface,
           "con-name", ssid, "ssid", ssid]
    if password:
        add += ["802-11-wireless-security.key-mgmt", "wpa-psk",
                "802-11-wireless-security.psk", password]
    rc, _, err = run(add)
    if rc != 0:
        return False, f"Could not create Wi-Fi profile: {err}"
    run(["nmcli", "connection", "modify", ssid, "connection.autoconnect", "yes"])

    run(["nmcli", "connection", "down", AP_NAME])
    run(["nmcli", "connection", "delete", AP_NAME])
    rc, _, err = run(["nmcli", "connection", "up", "id", ssid], timeout=60)
    if rc != 0:
        start_hotspot(iface)
        return False, f"Could not join {ssid}: {err}"

    run(["hostnamectl", "set-hostname", hostname])
    MARKER.parent.mkdir(parents=True, exist_ok=True)
    MARKER.write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ") + "\n", encoding="utf-8")
    log(f"provisioned ssid={ssid} hostname={hostname}")
    return True, "Connected. You can disconnect from Cinder-Setup and use the device."


PAGE = Template("""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Cinder Setup</title>
<style>
:root{color-scheme:dark}body{margin:0;background:#080c10;color:#d8e2e8;
font:16px system-ui,sans-serif}main{max-width:420px;margin:0 auto;padding:28px 20px}
h1{color:#36c9b2;font-size:28px;margin:0 0 6px}p{color:#94a3ad;line-height:1.45}
label{display:block;margin:18px 0 6px;color:#b9c7cf;font-size:14px}
input{width:100%;box-sizing:border-box;padding:12px;border:1px solid #26333c;
border-radius:8px;background:#0e151a;color:#eef5f8;font-size:16px}
button{margin-top:22px;width:100%;padding:14px;border:0;border-radius:8px;
background:#36c9b2;color:#04110f;font-size:16px;font-weight:700}
code{color:#d9b45a}.note{background:#101920;border:1px solid #22313b;
padding:12px;border-radius:8px;margin:18px 0}.ok{color:#9ee86b}.bad{color:#ff7b7b}
</style></head><body><main>
<h1>Cinder Setup</h1>
<p>Connect this phone to Wi-Fi <code>$ap</code> (password <code>$psk</code>),
then enter your real Wi-Fi below.</p>
$message
<form method="post" action="/setup">
<label for="ssid">Wi-Fi network</label>
<input id="ssid" name="ssid" list="nets" required autocomplete="off"
 value="$ssid" placeholder="Your Wi-Fi name">
<datalist id="nets">$options</datalist>
<label for="password">Wi-Fi password</label>
<input id="password" name="password" type="password" autocomplete="off"
 placeholder="Leave blank for open network">
<label for="hostname">Device name</label>
<input id="hostname" name="hostname" value="$hostname" required>
<button type="submit">Connect Cinder</button>
</form>
<div class="note">The setup AP turns off after a successful connection.</div>
</main></body></html>""")


class Handler(BaseHTTPRequestHandler):
    server_version = "CinderSetup/1.0"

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
        self._send(200, PAGE.substitute(ap=AP_NAME, psk=AP_PSK, message="",
                                        ssid="", hostname="cinder",
                                        options=options))

    def do_POST(self):  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        if path != "/setup":
            self._send(404, "<h1>Not found</h1>")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > 8192:
            self._send(400, "<h1>Bad request</h1>")
            return
        form = urllib.parse.parse_qs(
            self.rfile.read(length).decode("utf-8", "replace"))
        ssid = (form.get("ssid") or [""])[0]
        password = (form.get("password") or [""])[0]
        hostname = (form.get("hostname") or ["cinder"])[0]
        iface = getattr(self.server, "iface", "")
        ok, message = provision(iface, ssid, password, hostname)
        colour = "ok" if ok else "bad"
        body = PAGE.substitute(
            ap=AP_NAME, psk=AP_PSK,
            message=f'<p class="{colour}">{html.escape(message)}</p>',
            ssid=html.escape(ssid, quote=True),
            hostname=html.escape(hostname, quote=True),
            options="",
        )
        self._send(200, body)
        if ok:
            threading.Thread(target=self.server.shutdown, daemon=True).start()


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
        MARKER.parent.mkdir(parents=True, exist_ok=True)
        MARKER.write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ") + "\n",
                          encoding="utf-8")
        log("Wi-Fi already connected; marked provisioned")
        return 0
    if not start_hotspot(iface):
        return 1
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.iface = iface
    SERVER = server
    log(f"setup page http://{AP_ADDR}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        run(["nmcli", "connection", "down", AP_NAME])
        run(["nmcli", "connection", "delete", AP_NAME])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
