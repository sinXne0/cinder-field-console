"""Virtual Cardputer Zero web UI: live screen mirror plus key injection.

The service mirrors the *same* Canvas the device draws and feeds browser key
events into the *same* application input loop.  It does not start a second
Cinder and it never touches the framebuffer or evdev directly, so menus, jobs,
confirmations, scope checks and radio state stay shared with the device.

Access uses a web UI password and an HttpOnly session cookie.  The default
password is ``admin`` until changed on the device; a custom password is stored
as a PBKDF2 hash, never in plaintext.  The password is equivalent to physical
access: anyone signed in can press keys, including confirmation dialogs.
Ctrl+Q is deliberately refused so a browser cannot terminate the console.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import io
import json
import math
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from PIL import Image, ImageDraw, ImageFont

from . import theme
from .input.keys import BASE_CHAR, SHIFT_CHAR, KeyEvent, char_for
from .version import __version__
from .webterm import WebTerminal

MAX_BODY = 4096
MAX_UPLOAD = 64 * 1024 * 1024
MODIFIERS = ("shift", "ctrl", "alt")
# The separate DarkCard package installs darkcard-web.service on 8080.  Cinder
# uses 8081 by default so both can run and the two pages are not confused.
DEFAULT_PORT = 8081
DEFAULT_PASSWORD = "admin"
SESSION_COOKIE = "cinder_web"
SESSION_TTL = 12 * 3600
PASSWORD_ITERATIONS = 210_000
LOGIN_WINDOW = 60.0
LOGIN_MAX_FAILURES = 8
LOGIN_MAX_ATTEMPTS = 24
LOGIN_LOCK_SECONDS = 30.0
MAX_SESSIONS = 64
MAX_ZIP_MEMBERS = 512
MAX_ZIP_EXPANDED = 128 * 1024 * 1024


def hash_password(password: str) -> str:
    """Return a PBKDF2 hash suitable for ``Settings.webui_password_hash``."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"),
                                 salt, PASSWORD_ITERATIONS)
    return "pbkdf2_sha256$%d$%s$%s" % (
        PASSWORD_ITERATIONS,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(digest).decode("ascii"),
    )


def verify_password(password: str, stored: str) -> bool:
    """Verify a password against the stored hash, or the default."""
    if not (stored or "").strip():
        return hmac.compare_digest(
            str(password).encode("utf-8"), DEFAULT_PASSWORD.encode("utf-8"))
    try:
        algo, iterations, salt_b64, digest_b64 = stored.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(digest_b64.encode("ascii"))
        actual = hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"),
                                     salt, int(iterations))
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(actual, expected)


def password_is_default(stored: str) -> bool:
    return not (stored or "").strip()

_ALIASES = {
    "ok": "enter",
    "return": "enter",
    "back": "esc",
    "escape": "esc",
    "del": "delete",
    "bs": "backspace",
    "pgup": "pageup",
    "pgdn": "pagedown",
    "spacebar": "space",
}

_NAMED = {
    "esc", "enter", "backspace", "tab", "up", "down", "left", "right",
    "delete", "home", "end", "pageup", "pagedown", "insert", "help", "menu",
}

# Reverse the physical key tables so a typed character becomes the same
# logical key (plus Shift) that the Cardputer keyboard would report.
_CHAR_KEYS: dict[str, tuple[str, bool]] = {}
for _name, _ch in BASE_CHAR.items():
    _CHAR_KEYS.setdefault(_ch, (_name, False))
for _name, _ch in SHIFT_CHAR.items():
    _CHAR_KEYS[_ch] = (_name, True)


def parse_key(raw, mods=None) -> KeyEvent:
    """Convert a browser key name/character into a Cinder ``KeyEvent``."""
    if not isinstance(raw, str):
        raise ValueError("key must be a string")
    text = raw.strip("\r\n")
    if not text or len(text) > 16:
        raise ValueError("key is empty or too long")
    if mods is None:
        mods = []
    if not isinstance(mods, (list, tuple)):
        raise ValueError("mods must be a list")
    clean = [str(value).lower() for value in mods]
    if len(clean) > len(MODIFIERS) or any(value not in MODIFIERS for value in clean):
        raise ValueError("invalid modifier")
    shift = "shift" in clean
    ctrl = "ctrl" in clean
    alt = "alt" in clean

    low = text.strip().lower()
    low = _ALIASES.get(low, low)
    if low in _NAMED or re.fullmatch(r"f(?:[1-9]|1[0-2])", low):
        return KeyEvent(key=low, shift=shift, ctrl=ctrl, alt=alt)

    if len(text) == 1:
        ch = text
        if ch == " ":
            return KeyEvent(key="space", ch=" ", shift=shift, ctrl=ctrl, alt=alt)
        if ch.isalpha():
            return KeyEvent(key=ch.lower(), ch=ch, shift=shift or ch.isupper(),
                            ctrl=ctrl, alt=alt)
        if ch in _CHAR_KEYS:
            key, needs_shift = _CHAR_KEYS[ch]
            return KeyEvent(key=key, ch=ch, shift=shift or needs_shift,
                            ctrl=ctrl, alt=alt)
        # Printable ASCII that is not part of the physical tables (for example
        # a browser character produced by a dead key) is still a valid text
        # character.  Keep the character as its own logical key.
        return KeyEvent(key=ch, ch=ch, shift=shift, ctrl=ctrl, alt=alt)

    if low in BASE_CHAR:
        return KeyEvent(key=low, ch=char_for(low, shift), shift=shift,
                        ctrl=ctrl, alt=alt)
    raise ValueError("unknown key")


def _add_address(found: list[str], address: str) -> None:
    address = str(address or "").strip()
    if not address or ":" in address or address in found:
        return
    if address.startswith(("127.", "169.254.", "0.")):
        return
    if not re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", address):
        return
    found.append(address)


def local_addresses() -> list[str]:
    """All non-loopback IPv4 addresses, without needing a default route.

    A hostname lookup often only returns 127.0.1.1 on these images, so ask the
    interfaces first.  This is the address shown in Settings and printed by the
    CLI; getting it wrong makes the phone URL unreachable.
    """
    found: list[str] = []
    try:
        text = subprocess.run(
            ["hostname", "-I"], capture_output=True, text=True, timeout=3,
            check=False,
        ).stdout
        for token in text.split():
            _add_address(found, token)
    except (OSError, subprocess.SubprocessError):
        pass
    if not found:
        try:
            text = subprocess.run(
                ["ip", "-4", "-o", "addr", "show", "scope", "global"],
                capture_output=True, text=True, timeout=3, check=False,
            ).stdout
            for match in re.finditer(r"inet\s+(\d+\.\d+\.\d+\.\d+)", text):
                _add_address(found, match.group(1))
        except (OSError, subprocess.SubprocessError):
            pass
    if not found:
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None,
                                           socket.AF_INET):
                _add_address(found, info[4][0])
        except OSError:
            pass
    if not found:
        try:
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                probe.connect(("192.0.2.1", 9))  # reserved, no packet is sent
                _add_address(found, probe.getsockname()[0])
            finally:
                probe.close()
        except OSError:
            pass
    return found


def _placeholder_frame() -> Image.Image:
    """Shown until the first real canvas arrives (or if the mirror stalls)."""
    image = Image.new("RGB", (theme.WIDTH, theme.HEIGHT), (7, 10, 11))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, theme.WIDTH - 1, theme.HEIGHT - 1),
                   outline=(31, 110, 100))
    draw.rectangle((0, 0, theme.WIDTH - 1, 3), fill=(54, 201, 178))
    try:
        big = ImageFont.load_default(size=22)
        small = ImageFont.load_default(size=11)
    except TypeError:  # older Pillow
        big = small = ImageFont.load_default()
    draw.text((16, 18), "CINDER", font=big, fill=(54, 201, 178))
    draw.text((16, 50), "waiting for the device frame", font=small,
              fill=(219, 230, 223))
    draw.text((16, 68), "the service is running; Cinder has not drawn yet",
              font=small, fill=(125, 147, 138))
    draw.text((16, theme.HEIGHT - 30),
              "Settings > Virtual Web UI > Web UI address", font=small,
              fill=(78, 96, 88))
    draw.text((16, theme.HEIGHT - 16),
              "this is the Cinder page, not DarkCard/ZeroDesk", font=small,
              fill=(78, 96, 88))
    return image


def loot_archive(paths, max_bytes: int = 512 * 1024 * 1024) -> Path:
    """Build a temporary ZIP of Cinder's local loot tree."""
    root = Path(paths.data) / "loot"
    cache = Path(paths.cache)
    try:
        cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        cache = Path(tempfile.gettempdir())
    fd, name = tempfile.mkstemp(prefix="cinder-loot-", suffix=".zip",
                                dir=str(cache))
    os.close(fd)
    target = Path(name)
    entries: list[str] = []
    try:
        _write_loot_archive(target, root, max_bytes, entries)
    except Exception:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target





def _write_loot_archive(target: Path, root: Path, max_bytes: int,
                        entries: list[str]) -> None:
    count = 0
    total = 0
    truncated = False
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED,
                         compresslevel=6) as zf:
        if root.is_dir():
            try:
                paths_iter = sorted(path for path in root.rglob("*")
                                    if path.is_file())
            except OSError:
                paths_iter = []
            for path in paths_iter:
                try:
                    if path.is_symlink():
                        continue
                    resolved = path.resolve()
                    if root.resolve() not in resolved.parents:
                        continue
                    size = path.stat().st_size
                    if total + size > max_bytes:
                        truncated = True
                        break
                    rel = path.relative_to(root).as_posix()
                except (OSError, ValueError):
                    continue
                try:
                    zf.write(path, "loot/" + rel)
                except OSError:
                    continue
                entries.append(f"{rel}\t{size}")
                total += size
                count += 1
        manifest = [
            "Cinder loot export",
            "generated: " + time.strftime("%Y-%m-%d %H:%M:%S"),
            "host: " + socket.gethostname(),
            f"files: {count}",
            f"bytes: {total}",
            f"truncated: {truncated}",
            "",
            "path\tbytes",
        ] + entries
        zf.writestr("MANIFEST.txt", "\n".join(manifest) + "\n")


class FrameMirror:
    """Latest device frame, copied under a lock and cached as PNG."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.image = _placeholder_frame()
        self.version = 0
        self.updated = time.monotonic()
        self._cache = b""
        self._cache_version = -1

    def update(self, image: Image.Image) -> None:
        try:
            # ``Display.present`` hands over a stable RGB snapshot; only
            # convert when a caller supplies another mode.
            frame = image if image.mode == "RGB" else image.convert("RGB")
        except Exception:
            return
        with self.lock:
            self.image = frame
            self.version += 1
            self.updated = time.monotonic()

    def png(self) -> tuple[bytes, int]:
        with self.lock:
            version = self.version
            if self._cache_version == version and self._cache:
                return self._cache, version
            snapshot = self.image.copy()
        buffer = io.BytesIO()
        snapshot.save(buffer, format="PNG", compress_level=1)
        data = buffer.getvalue()
        with self.lock:
            if version == self.version:
                self._cache = data
                self._cache_version = version
        return data, version

    def age(self) -> float:
        return max(0.0, time.monotonic() - self.updated)


class VirtualKeys:
    """Thread-safe queue read by ``InputManager`` alongside the real keyboard."""

    def __init__(self) -> None:
        self._queue: queue.Queue[KeyEvent] = queue.Queue(maxsize=256)
        self.closed = False

    def feed(self, event: KeyEvent) -> bool:
        if self.closed:
            return False
        try:
            self._queue.put_nowait(event)
            return True
        except queue.Full:
            return False

    def poll(self, timeout: float = 0.0) -> list[KeyEvent]:
        events: list[KeyEvent] = []
        while len(events) < 32:
            try:
                events.append(self._queue.get_nowait())
            except queue.Empty:
                break
        if not events and timeout > 0:
            try:
                events.append(self._queue.get(timeout=timeout))
            except queue.Empty:
                pass
        return events

    def close(self) -> None:
        self.closed = True


class WebServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64
    max_clients = 32

    def __init__(self, address, ui: "VirtualWebUI"):
        super().__init__(address, WebHandler)
        self.ui = ui
        self._slots = threading.BoundedSemaphore(self.max_clients)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            try:
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Connection: close\r\nContent-Length: 0\r\n\r\n")
            except OSError:
                pass
            try:
                self.shutdown_request(request)
            except OSError:
                pass
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            try:
                self.shutdown_request(request)
            except OSError:
                pass
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


class WebHandler(BaseHTTPRequestHandler):
    server_version = "CinderVirtual/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep the Cinder log quiet
        return

    def setup(self):
        super().setup()
        try:
            self.connection.settimeout(10)
        except OSError:
            pass

    # -- helpers ---------------------------------------------------------
    def _content_length(self):
        values = self.headers.get_all("Content-Length") or []
        unique = set()
        for value in values:
            for part in str(value).split(","):
                part = part.strip()
                if part:
                    unique.add(part)
        if len(unique) > 1:
            return None
        if not unique:
            return 0
        try:
            length = int(next(iter(unique)))
        except ValueError:
            return None
        return length if length >= 0 else None

    def _framing_ok(self) -> bool:
        if self.headers.get("Transfer-Encoding"):
            return False
        return self._content_length() is not None

    def _host_allowed(self) -> bool:
        raw = (self.headers.get("Host") or "").strip()
        if not raw:
            return False
        try:
            host = (urlparse("//" + raw).hostname or "").strip("[]").lower()
        except ValueError:
            return False
        return bool(host and host in self.server.ui.allowed_hostnames())

    def _same_origin(self) -> bool:
        if not self._host_allowed():
            return False
        site = self.headers.get("Sec-Fetch-Site", "")
        if site in ("cross-site", "same-site"):
            return False
        host_header = (self.headers.get("Host") or "").strip().lower()
        origin = self.headers.get("Origin", "")
        referer = self.headers.get("Referer", "")
        target = origin or referer
        if target:
            try:
                parsed = urlparse(target)
            except ValueError:
                return False
            if parsed.scheme not in ("http", "https"):
                return False
            if parsed.netloc.lower() != host_header:
                return False
        return True

    def _discard(self, length: int) -> None:
        if length <= 0:
            return
        if length > MAX_UPLOAD:
            self.close_connection = True
            return
        try:
            self.rfile.read(length)
        except OSError:
            pass
    def _session_token(self) -> str:
        raw = self.headers.get("Cookie", "")
        for part in raw.split(";"):
            name, _, value = part.strip().partition("=")
            if name == SESSION_COOKIE:
                return value.strip().strip('"')
        return self.headers.get("X-Cinder-Session", "")

    def _allowed(self) -> bool:
        return self.server.ui.valid_session(self._session_token())

    def _terminal_allowed(self) -> bool:
        ui = self.server.ui
        if ui.passwordless:
            return False
        return ui.valid_session(self._session_token())

    def _login_cookie(self, token: str) -> str:
        return (f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; "
                f"SameSite=Strict; Max-Age={SESSION_TTL}")

    def _expire_cookie(self) -> str:
        return (f"{SESSION_COOKIE}=; Path=/; HttpOnly; "
                "SameSite=Strict; Max-Age=0")

    def _client(self) -> str:
        try:
            return str(self.client_address[0])
        except (IndexError, TypeError):
            return "unknown"

    def _send(self, status: int, body, content_type="text/html; charset=utf-8",
              headers: dict | None = None) -> None:
        data = body.encode("utf-8") if isinstance(body, str) else body
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if self.close_connection:
                self.send_header("Connection", "close")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; "
                "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
                "frame-ancestors 'none'",
            )
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _json(self, status: int, payload, headers: dict | None = None) -> None:
        self._send(status, json.dumps(payload) + "\n",
                   "application/json; charset=utf-8", headers)

    # -- routes ----------------------------------------------------------
    def do_GET(self):  # noqa: N802
        if not self._host_allowed():
            self.close_connection = True
            return self._send(400, "invalid host\n",
                              "text/plain; charset=utf-8")
        if not self._same_origin():
            self.close_connection = True
            return self._send(403, "cross-origin request\n",
                              "text/plain; charset=utf-8")
        if not self._framing_ok():
            self.close_connection = True
            return self._send(400, "invalid request framing\n",
                              "text/plain; charset=utf-8")
        length = self._content_length() or 0
        if length > 0:
            self.close_connection = True
        path = urlparse(self.path).path or "/"
        if path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")
        if path == "/device-shell.png":
            asset = Path(self.server.ui.paths.app) / "assets" / "cp0-dark.png"
            try:
                data = asset.read_bytes()
            except OSError:
                return self._send(404, "not found\n",
                                  "text/plain; charset=utf-8")
            return self._send(200, data, "image/png",
                              {"Cache-Control": "public, max-age=3600"})
        ui = self.server.ui
        if path in ("/", "/index.html"):
            # The shell is public. Frames, status and keys need a session, so
            # a bare LAN URL shows the Cardputer with a password prompt.
            return self._send(200, _dashboard_html(ui))
        if path in ("/manifest.webmanifest", "/manifest.json"):
            body = {
                "name": "CINDER Field Console", "short_name": "CINDER",
                "start_url": "/", "display": "standalone",
                "background_color": "#0d0f12", "theme_color": "#36c9b2",
                "icons": [{"src": "/device-shell.png", "sizes": "320x170",
                           "type": "image/png"}],
            }
            return self._send(200, json.dumps(body) + "\n",
                              "application/manifest+json")
        if path == "/sw.js":
            sw = (
                "const C='cinder-shell-v1';"
                "self.addEventListener('install',e=>{"
                "e.waitUntil(caches.open(C).then(c=>c.add('/')));});"
                "self.addEventListener('fetch',e=>{"
                "if(e.request.method!=='GET')return;"
                "e.respondWith(fetch(e.request).catch(()=>caches.match(e.request)"
                ".then(r=>r||caches.match('/'))));});"
            )
            return self._send(200, sw, "application/javascript")
        if path == "/api/events":
            if not self._allowed():
                return self._json(401, {"ok": False, "error": "unauthorized"})
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                for _ in range(12):
                    payload = json.dumps(ui.events_payload())
                    self.wfile.write(
                        f"event: status\ndata: {payload}\n\n".encode())
                    self.wfile.flush()
                    time.sleep(0.8)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            self.close_connection = True
            return
        if path == "/api/backup/export":
            if not self._allowed():
                return self._json(401, {"ok": False, "error": "unauthorized"})
            data, name = ui.export_backup_zip()
            if data is None:
                return self._json(500, {"ok": False, "error": name})
            return self._send(200, data, "application/zip",
                              {"Content-Disposition":
                               'attachment; filename="cinder-config.zip"'})
        if path == "/api/diagnostics/export":
            if not self._allowed():
                return self._json(401, {"ok": False, "error": "unauthorized"})
            data, name = ui.diagnostics_zip()
            if data is None:
                return self._json(500, {"ok": False, "error": name})
            return self._send(200, data, "application/zip",
                              {"Content-Disposition":
                               f'attachment; filename="{name}"'})
        if path == "/terminal":
            if not self._terminal_allowed():
                if self.server.ui.passwordless:
                    return self._send(
                        403, "Enable Web UI password protection in Cinder "
                             "Settings before using the terminal.\n",
                        "text/plain; charset=utf-8")
                return self._send(302, b"", "text/plain; charset=utf-8",
                                  {"Location": "/"})
            return self._send(200, _terminal_html())
        if path == "/export/loot.zip":
            if not self._allowed():
                return self._send(401, "unauthorized\n",
                                  "text/plain; charset=utf-8")
            return self._serve_loot()
        if path == "/api/terminal/state":
            if not self._terminal_allowed():
                if ui.passwordless:
                    return self._json(403, {
                        "ok": False,
                        "error": "enable Web UI password protection"})
                return self._json(401, {"ok": False, "error": "unauthorized"})
            return self._json(200, ui.terminal_state())
        if not self._allowed():
            return self._send(401, "unauthorized\n", "text/plain; charset=utf-8")
        if path in ("/frame.png", "/screen.png"):
            data, seq = ui.mirror.png()
            return self._send(200, data, "image/png", {"X-Cinder-Seq": str(seq)})
        if path == "/api/status":
            return self._json(200, ui.status())
        if path == "/api/nightrider":
            return self._json(200, ui.nightrider_status())
        if path == "/api/mission":
            return self._json(200, ui.mission_status())
        if path == "/api/upload-queue":
            return self._json(200, ui.upload_queue_status())
        if path == "/api/settings":
            return self._json(200, ui.settings_status())
        return self._send(404, "not found\n", "text/plain; charset=utf-8")

    def do_POST(self):  # noqa: N802
        path = urlparse(self.path).path or "/"
        if not self._host_allowed():
            self.close_connection = True
            return self._json(400, {"ok": False, "error": "invalid host"})
        if not self._framing_ok():
            self.close_connection = True
            return self._json(400, {"ok": False,
                                    "error": "invalid request framing"})
        length = self._content_length()
        if length is None:
            self.close_connection = True
            return self._json(400, {"ok": False, "error": "bad length"})
        if not self._same_origin():
            self._discard(length)
            return self._json(403, {"ok": False, "error": "cross-origin request"})
        content_type = self.headers.get("Content-Type", "")
        if path in ("/api/login", "/api/key", "/api/terminal/input",
                    "/api/nightrider/keys", "/api/nightrider/gps",
                    "/api/nightrider/upload", "/api/nightrider/delete",
                    "/api/nightrider/test-keys", "/api/loot/clear",
                    "/api/upload-queue/remove") and "application/json" not in content_type.lower():
            self._discard(length)
            return self._json(415, {"ok": False, "error": "json content-type required"})
        if path == "/api/subghz/upload" and                 "application/octet-stream" not in content_type.lower():
            self._discard(length)
            return self._json(415, {"ok": False, "error": "octet-stream required"})
        if path == "/api/login":
            return self._login(length)
        if path == "/api/logout":
            self._discard(length)
            self.server.ui.drop_session(self._session_token())
            return self._json(200, {"ok": True},
                              {"Set-Cookie": self._expire_cookie()})
        if not self._allowed():
            self._discard(length)
            return self._json(401, {"ok": False, "error": "unauthorized"})
        if path.startswith("/api/terminal/"):
            if not self._terminal_allowed():
                self._discard(length)
                return self._json(403, {
                    "ok": False,
                    "error": ("enable Web UI password protection"
                              if self.server.ui.passwordless
                              else "unauthorized")})
        if path == "/api/settings":
            if length <= 0 or length > MAX_BODY:
                self.close_connection = True
                return self._json(400, {"ok": False, "error": "bad body"})
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("body must be an object")
            except (ValueError, TypeError, UnicodeDecodeError) as exc:
                return self._json(400, {"ok": False, "error": str(exc)})
            ok, message = self.server.ui.save_web_settings(payload)
            return self._json(200 if ok else 400,
                              {"ok": ok, "message": message})
        if path == "/api/backup/import":
            if "application/octet-stream" not in content_type.lower():
                self._discard(length)
                return self._json(415, {"ok": False,
                                        "error": "octet-stream required"})
            if length <= 0 or length > 32 * 1024 * 1024:
                self.close_connection = True
                return self._json(400, {"ok": False, "error": "bad backup size"})
            data = self.rfile.read(length)
            ok, message = self.server.ui.import_backup_bytes(data)
            return self._json(200 if ok else 400,
                              {"ok": ok, "message": message})
        if path == "/api/subghz/upload":
            return self._upload_subghz(length)
        if path == "/api/loot/clear":
            if length <= 0 or length > MAX_BODY:
                self.close_connection = True
                return self._json(400, {"ok": False, "error": "bad body"})
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(payload, dict) or payload.get("confirm") != "CLEAR":
                    raise ValueError("confirmation required")
            except (ValueError, TypeError, UnicodeDecodeError) as exc:
                return self._json(400, {"ok": False, "error": str(exc)})
            ok, message = self.server.ui.clear_loot()
            return self._json(200 if ok else 409,
                              {"ok": ok, "message": message})
        if path == "/api/nightrider/keys":
            if length <= 0 or length > MAX_BODY:
                self.close_connection = True
                return self._json(400, {"ok": False, "error": "bad body"})
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("body must be an object")
            except (ValueError, TypeError, UnicodeDecodeError) as exc:
                return self._json(400, {"ok": False, "error": str(exc)})
            ok, message = self.server.ui.save_nightrider_keys(payload)
            return self._json(200 if ok else 400,
                              {"ok": ok, "message": message})
        if path == "/api/nightrider/upload":
            if length <= 0 or length > MAX_BODY:
                self.close_connection = True
                return self._json(400, {"ok": False, "error": "bad body"})
            payload = {}
            if length:
                try:
                    payload = json.loads(self.rfile.read(length).decode("utf-8"))
                    if not isinstance(payload, dict):
                        raise ValueError("body must be an object")
                except (ValueError, TypeError, UnicodeDecodeError) as exc:
                    return self._json(400, {"ok": False, "error": str(exc)})
            files = payload.get("files")
            if isinstance(files, list):
                ok, message = self.server.ui.start_nightrider_uploads(files)
            else:
                ok, message = self.server.ui.start_nightrider_upload(
                    payload.get("file"))
            return self._json(200 if ok else 409,
                              {"ok": ok, "message": message})
        if path == "/api/nightrider/test-keys":
            if length <= 0 or length > MAX_BODY:
                self.close_connection = True
                return self._json(400, {"ok": False, "error": "bad body"})
            payload = {}
            if length:
                try:
                    payload = json.loads(self.rfile.read(length).decode("utf-8"))
                    if not isinstance(payload, dict):
                        raise ValueError("body must be an object")
                except (ValueError, TypeError, UnicodeDecodeError) as exc:
                    return self._json(400, {"ok": False, "error": str(exc)})
            ok, message = self.server.ui.test_nightrider_keys(payload)
            return self._json(200, {"ok": ok, "message": message})
        if path == "/api/nightrider/delete":
            if length <= 0 or length > MAX_BODY:
                self.close_connection = True
                return self._json(400, {"ok": False, "error": "bad body"})
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("body must be an object")
            except (ValueError, TypeError, UnicodeDecodeError) as exc:
                return self._json(400, {"ok": False, "error": str(exc)})
            files = payload.get("files")
            if isinstance(files, list):
                ok, message = self.server.ui.delete_nightrider_files(files)
            else:
                ok, message = self.server.ui.delete_nightrider_file(
                    payload.get("file"))
            return self._json(200 if ok else 400,
                              {"ok": ok, "message": message})
        if path == "/api/nightrider/gps":
            if length <= 0 or length > MAX_BODY:
                self.close_connection = True
                return self._json(400, {"ok": False, "error": "bad body"})
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("body must be an object")
            except (ValueError, TypeError, UnicodeDecodeError) as exc:
                return self._json(400, {"ok": False, "error": str(exc)})
            ok, message = self.server.ui.save_nightrider_gps(payload.get("source"))
            return self._json(200 if ok else 400,
                              {"ok": ok, "message": message})
        if path == "/api/nightrider/gps/start":
            self._discard(length)
            ok, message = self.server.ui.start_nightrider_gpsd()
            return self._json(200 if ok else 400,
                              {"ok": ok, "message": message})
        if path == "/api/upload-queue/retry":
            self._discard(length)
            ok, message = self.server.ui.retry_upload_queue()
            return self._json(200 if ok else 409,
                              {"ok": ok, "message": message})
        if path == "/api/upload-queue/remove":
            if length <= 0 or length > MAX_BODY:
                self.close_connection = True
                return self._json(400, {"ok": False, "error": "bad body"})
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("body must be an object")
            except (ValueError, TypeError, UnicodeDecodeError) as exc:
                return self._json(400, {"ok": False, "error": str(exc)})
            ok, message = self.server.ui.remove_upload_queue(payload.get("file"))
            return self._json(200 if ok else 404,
                              {"ok": ok, "message": message})
        # Drain the body on routes that do not consume it so the HTTP/1.1
        # connection stays in sync.
        if path not in ("/api/key", "/api/terminal/input"):
            self._discard(length)
        if path == "/api/terminal/start":
            ok = self.server.ui.start_terminal()
            return self._json(200 if ok else 500,
                              {"ok": ok, **self.server.ui.terminal_state()})
        if path == "/api/terminal/input":
            if length <= 0 or length > 8192:
                self.close_connection = True
                return self._json(400, {"ok": False, "error": "bad body"})
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                data = payload.get("data") if isinstance(payload, dict) else None
                if not isinstance(data, str) or len(data) > 8192:
                    raise ValueError("data must be a short string")
            except (ValueError, TypeError, UnicodeDecodeError) as exc:
                return self._json(400, {"ok": False, "error": str(exc)})
            ok = self.server.ui.terminal_write(data)
            return self._json(200 if ok else 503,
                              {"ok": ok, "error": "" if ok else "terminal stopped"})
        if path == "/api/terminal/stop":
            self.server.ui.stop_terminal()
            return self._json(200, {"ok": True})
        if path == "/api/panic":
            self.server.ui.keys.feed(KeyEvent(key="x", ctrl=True))
            return self._json(200, {"ok": True, "action": "panic"})
        if path != "/api/key":
            return self._json(404, {"ok": False, "error": "not found"})
        if length <= 0 or length > MAX_BODY:
            self.close_connection = True
            return self._json(400, {"ok": False, "error": "bad body"})
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("body must be an object")
            event = parse_key(payload.get("key"), payload.get("mods") or [])
            if event.ctrl and event.key == "q":
                raise ValueError("ctrl+q is reserved for the device")
        except (ValueError, TypeError, UnicodeDecodeError) as exc:
            return self._json(400, {"ok": False, "error": str(exc)})
        if not self.server.ui.keys.feed(event):
            return self._json(503, {"ok": False, "error": "key queue full"})
        self.server.ui.keys_sent += 1
        return self._json(200, {"ok": True, "key": event.key,
                                "mods": [m for m in MODIFIERS if getattr(event, m)]})

    def _upload_subghz(self, length: int):
        """Import an uploaded Flipper/HackRF file or a ZIP of a repo."""
        if length <= 0 or length > MAX_UPLOAD:
            self.close_connection = True
            return self._json(413, {"ok": False, "error": "upload too large"})
        query = parse_qs(urlparse(self.path).query)
        try:
            name = Path(query.get("name", ["upload"])[0]).name
        except ValueError:
            return self._json(400, {"ok": False, "error": "bad filename"})
        if not name:
            return self._json(400, {"ok": False, "error": "bad filename"})
        suffix = Path(name).suffix.lower()
        try:
            sample_rate = float(query.get("rate", ["2000000"])[0])
            freq_mhz = float(query.get("freq", ["433.92"])[0])
        except ValueError:
            return self._json(400, {"ok": False, "error": "bad rate/frequency"})
        if not math.isfinite(sample_rate) or not math.isfinite(freq_mhz):
            return self._json(400, {"ok": False, "error": "bad rate/frequency"})
        sample_rate = max(100_000.0, min(10_000_000.0, sample_rate))
        try:
            from .hardware import subghz as sg
        except Exception as exc:
            return self._json(503, {"ok": False, "error": str(exc)})
        store = sg.CaptureStore(self.server.ui.app.paths)
        try:
            with tempfile.TemporaryDirectory(prefix="cinder-subghz-") as tmp:
                upload = Path(tmp) / "upload.bin"
                remaining = length
                with upload.open("wb") as out:
                    while remaining > 0:
                        chunk = self.rfile.read(min(65536, remaining))
                        if not chunk:
                            raise ValueError("short upload body")
                        out.write(chunk)
                        remaining -= len(chunk)
                store._ensure()
                counts = {"imported": 0, "duplicate": 0, "failed": 0}
                if suffix == ".zip":
                    extract = Path(tmp) / "extract"
                    extract.mkdir()
                    expanded = 0
                    with zipfile.ZipFile(upload) as zf:
                        infos = [m for m in zf.infolist() if not m.is_dir()]
                        if len(infos) > MAX_ZIP_MEMBERS:
                            raise ValueError("zip has too many entries")
                        for member in infos:
                            if member.file_size > MAX_UPLOAD:
                                raise ValueError("zip member is too large")
                            relative = Path(member.filename)
                            if relative.is_absolute() or ".." in relative.parts:
                                continue
                            if relative.suffix.lower() not in (
                                    sg._SUB_SUFFIXES + sg._IQ_SUFFIXES):
                                continue
                            target = extract / relative
                            target.parent.mkdir(parents=True, exist_ok=True)
                            with zf.open(member) as src, open(target, "wb") as dst:
                                while True:
                                    chunk = src.read(65536)
                                    if not chunk:
                                        break
                                    expanded += len(chunk)
                                    if expanded > MAX_ZIP_EXPANDED:
                                        raise ValueError(
                                            "zip expands beyond the size limit")
                                    dst.write(chunk)
                    counts = store.import_directory(
                        extract, sample_rate=sample_rate, freq_mhz=freq_mhz)
                elif suffix in sg._SUB_SUFFIXES + sg._IQ_SUFFIXES:
                    temp_path = Path(tmp) / name
                    upload.replace(temp_path)
                    _saved, status = store.import_file(
                        temp_path, sample_rate=sample_rate, freq_mhz=freq_mhz)
                    if status in counts:
                        counts[status] += 1
                    else:
                        counts["failed"] += 1
                else:
                    return self._json(400, {"ok": False,
                                            "error": "unsupported file type"})
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            return self._json(400, {"ok": False, "error": str(exc)[:120]})
        except Exception as exc:
            return self._json(500, {"ok": False, "error": str(exc)[:120]})
        return self._json(200, {"ok": True, "name": name, **counts})

    def _serve_loot(self):
        try:
            archive = loot_archive(self.server.ui.paths)
        except Exception as exc:
            return self._send(500, f"export failed: {exc}\n",
                              "text/plain; charset=utf-8")
        try:
            size = archive.stat().st_size
            name = time.strftime("cinder-loot-%Y%m%d-%H%M%S.zip")
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition",
                             f'attachment; filename="{name}"')
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            with archive.open("rb") as fh:
                shutil.copyfileobj(fh, self.wfile)
        except (OSError, BrokenPipeError, ConnectionResetError):
            pass
        finally:
            try:
                archive.unlink()
            except OSError:
                pass

    def _login(self, length: int):
        if length <= 0 or length > MAX_BODY:
            self.close_connection = True
            return self._json(400, {"ok": False, "error": "bad body"})
        ui = self.server.ui
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("body must be an object")
            password = payload.get("password", "")
        except (ValueError, TypeError, UnicodeDecodeError) as exc:
            return self._json(400, {"ok": False, "error": str(exc)})
        client = self._client()
        if ui.passwordless:
            return self._json(
                200, {"ok": True, "passwordless": True,
                      "password_default": ui.password_is_default})
        if not isinstance(password, str) or not password:
            return self._json(400, {"ok": False, "error": "password is required"})
        if len(password) > 200:
            return self._json(400, {"ok": False, "error": "password is too long"})
        allowed, retry = ui.login_allowed(client)
        if not allowed:
            return self._json(
                429, {"ok": False, "error": "too many attempts",
                      "retry": retry},
                {"Retry-After": str(retry)},
            )
        try:
            valid = ui.check_password(password)
            if not valid:
                locked = ui.record_login_failure(client)
                if locked:
                    return self._json(
                        429, {"ok": False, "error": "too many attempts",
                              "retry": int(LOGIN_LOCK_SECONDS)},
                        {"Retry-After": str(int(LOGIN_LOCK_SECONDS))},
                    )
                return self._json(401, {"ok": False,
                                        "error": "wrong password"})
            ui.clear_login_failures(client)
            token = ui.new_session()
        except Exception:
            ui.cancel_login_attempt(client)
            return self._json(401, {"ok": False, "error": "wrong password"})
        return self._json(
            200, {"ok": True, "passwordless": False,
                  "password_default": ui.password_is_default},
            {"Set-Cookie": self._login_cookie(token)},
        )


class VirtualWebUI:
    """Owns the HTTP server, the frame mirror and the virtual key queue."""

    def __init__(self, paths, app, port: int = DEFAULT_PORT,
                 host: str = "0.0.0.0"):
        self.paths = paths
        self.app = app
        self.host = host
        requested = DEFAULT_PORT if port is None else int(port)
        self.requested_port = max(0, min(65535, requested))
        self.port = self.requested_port
        self.fallback_from = 0
        self.mirror = FrameMirror()
        self.keys = VirtualKeys()
        self._sink = self.mirror.update
        self.server: WebServer | None = None
        self.thread: threading.Thread | None = None
        self.running = False
        self.error = ""
        self.started_at = 0.0
        self.hits = 0
        self.keys_sent = 0
        self._auth_lock = threading.Lock()
        self._addr_lock = threading.Lock()
        self._terminal_lock = threading.RLock()
        self._addr_cache: list[str] = []
        self._addr_at = 0.0
        self.last_client = 0.0
        self.terminal: WebTerminal | None = None
        self.sessions: dict[str, float] = {}
        self._login_failures: dict[str, list[float]] = {}
        self._login_locked: dict[str, float] = {}
        self._login_inflight: dict[str, int] = {}
        self._login_attempts: dict[str, list[float]] = {}
        self._nr_lock = threading.Lock()
        self._nr_upload = {"running": False, "ok": None, "message": "",
                           "file": "", "files": [], "total": 0,
                           "completed": 0, "current": "", "at": 0.0}
        self._mission_gps = None
        self._mission_gps_lock = threading.Lock()
        self._mission_adapters: list[dict] = []
        self._mission_adapters_at = 0.0

    # -- authentication --------------------------------------------------
    @property
    def password_hash(self) -> str:
        return getattr(self.app.settings, "webui_password_hash", "") or ""

    @property
    def passwordless(self) -> bool:
        return bool(getattr(self.app.settings, "webui_passwordless", True))

    @property
    def password_is_default(self) -> bool:
        return password_is_default(self.password_hash)

    def check_password(self, password) -> bool:
        if self.passwordless:
            return True
        return verify_password(password, self.password_hash)

    def new_session(self) -> str:
        token = secrets.token_urlsafe(24)
        now = time.monotonic()
        with self._auth_lock:
            for key, expiry in list(self.sessions.items()):
                if expiry <= now:
                    self.sessions.pop(key, None)
            while len(self.sessions) >= MAX_SESSIONS:
                oldest = min(self.sessions, key=self.sessions.get)
                self.sessions.pop(oldest, None)
            self.sessions[token] = now + SESSION_TTL
        return token

    def valid_session(self, token: str) -> bool:
        if self.passwordless:
            return True
        if not token:
            return False
        empty = False
        with self._auth_lock:
            expiry = self.sessions.get(token)
            if expiry is None:
                return False
            if expiry <= time.monotonic():
                self.sessions.pop(token, None)
                empty = not self.sessions
            else:
                return True
        if empty:
            self.stop_terminal()
        return False

    def drop_session(self, token: str) -> None:
        if not token:
            return
        empty = False
        with self._auth_lock:
            self.sessions.pop(token, None)
            empty = not self.sessions
        if empty:
            self.stop_terminal()

    def clear_sessions(self) -> None:
        with self._auth_lock:
            self.sessions.clear()
        self.stop_terminal()

    def _release_inflight_locked(self, address: str) -> None:
        count = self._login_inflight.get(address, 0)
        if count <= 1:
            self._login_inflight.pop(address, None)
        else:
            self._login_inflight[address] = count - 1

    def login_allowed(self, address: str) -> tuple[bool, int]:
        now = time.monotonic()
        with self._auth_lock:
            until = self._login_locked.get(address, 0.0)
            if until > now:
                return False, max(1, int(until - now) + 1)
            self._login_locked.pop(address, None)
            recent = [stamp for stamp in self._login_failures.get(address, [])
                      if now - stamp < LOGIN_WINDOW]
            if recent:
                self._login_failures[address] = recent
            else:
                self._login_failures.pop(address, None)
            attempts = [stamp for stamp in self._login_attempts.get(address, [])
                        if now - stamp < LOGIN_WINDOW]
            if attempts:
                self._login_attempts[address] = attempts
            else:
                self._login_attempts.pop(address, None)
            inflight = self._login_inflight.get(address, 0)
            if len(recent) + inflight >= LOGIN_MAX_FAILURES:
                wait = (LOGIN_WINDOW - (now - recent[0])
                        if recent else LOGIN_WINDOW)
                return False, max(1, int(wait))
            if len(attempts) + inflight >= LOGIN_MAX_ATTEMPTS:
                wait = (LOGIN_WINDOW - (now - attempts[0])
                        if attempts else LOGIN_WINDOW)
                return False, max(1, int(wait))
            attempts.append(now)
            self._login_attempts[address] = attempts
            self._login_inflight[address] = inflight + 1
            return True, 0

    def cancel_login_attempt(self, address: str) -> None:
        with self._auth_lock:
            self._release_inflight_locked(address)

    def record_login_failure(self, address: str) -> bool:
        now = time.monotonic()
        with self._auth_lock:
            self._release_inflight_locked(address)
            recent = [stamp for stamp in self._login_failures.get(address, [])
                      if now - stamp < LOGIN_WINDOW]
            recent.append(now)
            self._login_failures[address] = recent
            if len(recent) >= LOGIN_MAX_FAILURES:
                self._login_locked[address] = now + LOGIN_LOCK_SECONDS
                self._login_failures[address] = []
                return True
        return False

    def clear_login_failures(self, address: str) -> None:
        with self._auth_lock:
            self._release_inflight_locked(address)
            self._login_failures.pop(address, None)
            self._login_locked.pop(address, None)

    # -- lifecycle -------------------------------------------------------
    def start(self) -> bool:
        if self.running:
            return True
        if self.keys.closed:
            self.keys = VirtualKeys()
        try:
            self.app.display.add_mirror(self._sink)
        except AttributeError:
            pass
        try:
            self.app.input.attach(self.keys)
        except AttributeError:
            pass

        last_error = ""
        server = None
        for candidate in range(self.requested_port, self.requested_port + 4):
            if candidate > 65535:
                break
            try:
                server = WebServer((self.host, candidate), self)
                self.port = int(server.server_address[1])
                break
            except OSError as exc:
                last_error = str(exc)
        if server is None:
            self._detach()
            self.error = last_error or "no free port"
            raise OSError(f"virtual web UI could not bind: {self.error}")
        if self.requested_port and self.port != self.requested_port:
            self.fallback_from = self.requested_port

        self.server = server
        self.thread = threading.Thread(target=server.serve_forever,
                                       name="cinder-webui", daemon=True)
        self.thread.start()
        self.running = True
        self.started_at = time.monotonic()
        self._log("start", port=self.port, host=self.host,
                  requested=self.requested_port,
                  fallback_from=self.fallback_from)
        return True

    def start_terminal(self) -> bool:
        with self._terminal_lock:
            if self.terminal is None:
                self.terminal = WebTerminal()
            return self.terminal.start()

    def terminal_state(self) -> dict:
        with self._terminal_lock:
            if self.terminal is None:
                self.start_terminal()
            if self.terminal is None:
                return {"ok": False, "text": "", "running": False}
            return {"ok": True, **self.terminal.snapshot()}

    def terminal_write(self, data: str) -> bool:
        with self._terminal_lock:
            if self.terminal is None:
                self.start_terminal()
            return bool(self.terminal and self.terminal.write(data))

    def stop_terminal(self) -> None:
        with self._terminal_lock:
            terminal, self.terminal = self.terminal, None
            if terminal is not None:
                try:
                    terminal.close()
                except Exception:
                    pass

    # -- Nightrider keys and uploads ------------------------------------
    def nightrider_status(self) -> dict:
        from .hardware import wardrive
        creds = wardrive.load_credentials(self.paths)
        wdg = wardrive.load_wdgwars_key(self.paths)
        session = getattr(self.app, "nightrider_session", None)
        live = session.status() if session is not None else {}
        web = getattr(session, "web", None) if session is not None else None
        with self._nr_lock:
            upload = dict(self._nr_upload)
        active = (live.get("file", "")
                  if session is not None and session.running else "")
        wardrive_session = getattr(self.app, "wardrive_session", None)
        if not active and wardrive_session is not None and getattr(
                wardrive_session, "running", False):
            try:
                active = str(wardrive_session.status().get("file") or "")
            except Exception:
                active = ""
        from .hardware import upload_queue
        ledger = wardrive.load_upload_ledger(self.paths)
        queue_map = {str(item.get("file")): item
                     for item in upload_queue.load(self.paths)}
        files = []
        for row in wardrive.file_rows(self.paths, 50):
            row["active"] = bool(active and row["name"] == active)
            row["upload"] = wardrive.upload_state(
                self.paths, row["name"], queue_row=queue_map.get(row["name"]),
                ledger=ledger)
            files.append(row)
        return {
            "ok": True,
            "wigle": {
                "name": str(creds.get("name") or ""),
                "set": bool(creds.get("name") and creds.get("token")),
                "donate": bool(creds.get("donate")),
            },
            "wdgwars": {"set": bool(wdg)},
            "session": {
                "running": bool(session is not None and session.running),
                "wifi": live.get("wifi", 0),
                "ble": live.get("ble", 0),
                "open": live.get("open", 0),
                "rows": live.get("rows", 0),
                "file": live.get("file", ""),
            },
            "web": ({
                "url": web.base("/"),
                "gps_url": web.gps_url(),
            } if web is not None else {}),
            "gps_source": live.get(
                "gps_source", getattr(self.app.settings, "gps_source", "auto")),
            "dongle": live.get("dongle") or wardrive.gps_dongle_status(),
            "files": files,
            "upload": upload,
        }

    def _mission_reader(self):
        from .hardware import wardrive
        source = wardrive.GpsReader.normalize_source(
            getattr(self.app.settings, "gps_source", "auto"))
        with self._mission_gps_lock:
            if self._mission_gps is None or self._mission_gps.source != source:
                if self._mission_gps is not None:
                    self._mission_gps.stop_diagnostics()
                self._mission_gps = wardrive.GpsReader(source=source)
                self._mission_gps.start_diagnostics()
            return self._mission_gps

    def mission_status(self) -> dict:
        from .hardware import (health, power, radio, system, upload_queue,
                               wardrive)
        from .version import __version__
        reader = self._mission_reader()
        diag = reader.diagnostics()
        source = getattr(self.app.settings, "gps_source", "auto")
        devices = wardrive.serial_gps_details()
        now = time.monotonic()
        if now - self._mission_adapters_at >= 5.0:
            try:
                self._mission_adapters = radio.interface_rows()
            except Exception:
                self._mission_adapters = []
            self._mission_adapters_at = now
        session = getattr(self.app, "nightrider_session", None)
        live = {}
        if session is not None:
            try:
                live = session.status()
            except Exception:
                live = {}
        scanner = getattr(self.app, "recon_scanner", None)
        pwn = getattr(self.app, "pwnagotchi", None)
        handshakes = 0
        if pwn is not None and getattr(pwn, "running", False):
            try:
                handshakes = len(pwn.handshake_files())
            except Exception:
                handshakes = 0
        queue = upload_queue.load(self.paths)
        battery = power.battery()
        last_upload = ""
        try:
            for item in self.app.activity.recent(20):
                if item.kind in ("nightrider", "wardrive") and item.message == "upload":
                    last_upload = item.detail
                    break
        except Exception:
            pass
        return {
            "ok": True,
            "version": __version__,
            "at": time.time(),
            "gps": {
                "source": source,
                "diagnostics": diag,
                "devices": devices,
                "fix": int(diag.get("mode") or 0) >= 2 and diag.get("lat") is not None,
                "antenna_label": wardrive.antenna_label(
                    str(diag.get("antenna") or "")),
                "gpsd_uptime": wardrive.gpsd_uptime_seconds(),
                "gpsd": wardrive.gpsd_running(),
            },
            "adapters": self._mission_adapters,
            "nightrider": {
                "running": bool(session is not None and session.running),
                "rows": int(live.get("rows") or 0),
                "wifi": int(live.get("wifi") or 0),
                "ble": int(live.get("ble") or 0),
                "file": live.get("file", ""),
                "waiting_for_fix": bool(live.get("waiting_for_fix", False)),
            },
            "recon": {
                "running": bool(scanner is not None and getattr(scanner, "running", False)),
                "mode": getattr(scanner, "mode", "") if scanner is not None else "",
            },
            "pwnagotchi": {
                "running": bool(pwn is not None and getattr(pwn, "running", False)),
                "handshakes": handshakes,
            },
            "upload_queue": queue,
            "online": upload_queue.online(timeout=0.8),
            "last_upload": last_upload,
            "health": {
                "temp_c": system.temperature_c(),
                "battery": battery.capacity if battery is not None else None,
                "battery_status": battery.status if battery is not None else "",
                "disk": health.disk_usage(),
            },
        }

    def upload_queue_status(self) -> dict:
        from .hardware import upload_queue
        return {"ok": True, "online": upload_queue.online(timeout=1.0),
                "items": upload_queue.load(self.paths)}

    def retry_upload_queue(self) -> tuple[bool, str]:
        from .hardware import upload_queue
        if not upload_queue.load(self.paths):
            return False, "upload queue is empty"
        if upload_queue.busy():
            return False, "upload already running"
        if not upload_queue.online():
            return False, "no internet connection"
        threading.Thread(
            target=lambda: upload_queue.process_pending(
                self.paths, log=self.app.log, log_results=True),
            name="cinder-web-retry-queue", daemon=True).start()
        return True, "upload retry started"

    def remove_upload_queue(self, file_name) -> tuple[bool, str]:
        from .hardware import upload_queue
        name = str(file_name or "").strip()
        if not name or not upload_queue.remove(self.paths, name):
            return False, "queued file not found"
        return True, f"removed {name} from queue"

    def save_nightrider_keys(self, payload: dict) -> tuple[bool, str]:
        from .hardware import wardrive
        name = str(payload.get("name") or "").strip()
        token = str(payload.get("token") or "").strip()
        wdg = str(payload.get("wdgwars_key") or "").strip()
        if not name and not token and not wdg:
            return False, "enter a WiGLE or WDGWars key"
        existing = wardrive.load_credentials(self.paths)
        final_name = name or str(existing.get("name") or "")
        final_token = token or str(existing.get("token") or "")
        if (name or token) and not (final_name and final_token):
            return False, "WiGLE needs both the API name and token"
        if wdg and not (len(wdg) == 64
                        and all(ch in "0123456789abcdefABCDEF" for ch in wdg)):
            return False, "WDGWars key must be 64 hex characters"
        if final_name and final_token:
            wardrive.save_credentials(self.paths, final_name, final_token,
                                      bool(existing.get("donate")))
        if wdg:
            wardrive.save_wdgwars_key(self.paths, wdg)
        return True, "keys saved"

    def save_nightrider_gps(self, source) -> tuple[bool, str]:
        from .config import save_settings
        from .hardware import wardrive
        value = str(source or "").strip().lower()
        if value not in ("auto", "phone", "dongle", "cap"):
            return False, "GPS source must be auto, phone, dongle or cap"
        if value == "cap" and not wardrive.cap_gps_present():
            return False, "LoRa cap GPS not detected; attach the cap and retry"
        if value == "dongle" and not wardrive.serial_gps_devices():
            return False, "no USB GPS dongle detected"
        suffix = " · gpsd ready"
        if value in ("cap", "dongle"):
            ok, message = wardrive.ensure_gpsd(restart=True, source=value)
            if not ok:
                return False, message
        elif value == "auto":
            # Auto must still work with phone GPS when no receiver is attached.
            ok, _message = wardrive.ensure_gpsd(restart=True, source=value)
            suffix = " · gpsd ready" if ok else " · phone only"
        self.app.settings.gps_source = value
        try:
            save_settings(self.paths, self.app.settings)
        except OSError as exc:
            return False, str(exc)
        session = getattr(self.app, "nightrider_session", None)
        if session is not None:
            session.set_gps_source(value)
        return True, f"GPS source: {value}{suffix}"

    def start_nightrider_gpsd(self) -> tuple[bool, str]:
        from .hardware import wardrive
        source = getattr(self.app.settings, "gps_source", "auto")
        return wardrive.ensure_gpsd(restart=True, source=source)

    def clear_loot(self) -> tuple[bool, str]:
        """Empty the local loot tree after a web confirmation."""
        from .hardware import loot
        active = loot.active_capture(self.app)
        if active:
            return False, f"stop {active} before clearing loot"
        return loot.clear(self.paths)

    def start_nightrider_upload(self, file_name=None) -> tuple[bool, str]:
        if file_name:
            return self.start_nightrider_uploads([file_name])
        return self.start_nightrider_uploads(None)

    def start_nightrider_uploads(self, file_names=None) -> tuple[bool, str]:
        from .hardware import wardrive
        if file_names is None:
            latest = wardrive.latest_file(self.paths)
            targets = [latest] if latest is not None else []
        else:
            if isinstance(file_names, str):
                file_names = [file_names]
            targets = []
            seen = set()
            for raw in file_names or []:
                target = wardrive.find_file(self.paths, str(raw or ""))
                if target is None or target.name in seen:
                    continue
                seen.add(target.name)
                targets.append(target)
        if not targets:
            return False, (("no wardrive CSV selected" if file_names
                            else "no wardrive CSV to upload")
                           if not targets else "no wardrive CSV selected")
        for attr in ("nightrider_session", "wardrive_session"):
            session = getattr(self.app, attr, None)
            if session is not None and getattr(session, "running", False):
                try:
                    active = str(session.status().get("file") or "")
                except Exception:  # noqa: BLE001
                    active = ""
                if active and any(target.name == active for target in targets):
                    return False, ("stop the active wardrive before "
                                   "uploading it")
        names = [target.name for target in targets]
        with self._nr_lock:
            if self._nr_upload.get("running"):
                return False, "upload already running"
            self._nr_upload = {
                "running": True, "ok": None, "message": "",
                "file": names[0] if len(names) == 1 else f"{len(names)} files",
                "files": names, "total": len(names), "completed": 0,
                "current": names[0], "at": time.time(),
            }

        def work():
            from .hardware import upload_queue
            results = []
            for index, target in enumerate(targets):
                with self._nr_lock:
                    self._nr_upload["current"] = target.name
                    self._nr_upload["completed"] = index
                try:
                    ok, message = wardrive.upload_both(self.paths, target)
                except Exception as exc:  # a broken network must not kill UI
                    ok, message = False, str(exc)
                if upload_queue.record_upload(self.paths, target, ok, message):
                    message = str(message) + "\nQueued for retry when online."
                results.append((target, bool(ok), str(message)))
                with self._nr_lock:
                    self._nr_upload["completed"] = index + 1
            if len(results) == 1:
                message = results[0][2]
                ok_all = results[0][1]
                file_label = results[0][0].name
            else:
                message = "\n\n".join(
                    f"{target.name}\n{msg}"
                    for target, _ok, msg in results)
                ok_all = all(ok for _target, ok, _msg in results)
                file_label = f"{len(results)} files"
            with self._nr_lock:
                self._nr_upload = {
                    "running": False, "ok": bool(ok_all),
                    "message": message, "file": file_label,
                    "files": names, "total": len(names),
                    "completed": len(results), "current": "",
                    "at": time.time(),
                }

        threading.Thread(target=work, name="cinder-nightrider-upload",
                         daemon=True).start()
        if len(targets) == 1:
            return True, f"upload started: {targets[0].name}"
        return True, f"upload started: {len(targets)} files"

    def delete_nightrider_file(self, file_name) -> tuple[bool, str]:
        return self.delete_nightrider_files([file_name])

    def delete_nightrider_files(self, file_names) -> tuple[bool, str]:
        from .hardware import wardrive
        if isinstance(file_names, str):
            file_names = [file_names]
        targets = []
        seen = set()
        for raw in file_names or []:
            target = wardrive.find_file(self.paths, str(raw or ""))
            if target is None or target.name in seen:
                continue
            seen.add(target.name)
            targets.append(target)
        if not targets:
            return False, "select a valid wardrive CSV"
        for attr in ("nightrider_session", "wardrive_session"):
            session = getattr(self.app, attr, None)
            if session is not None and getattr(session, "running", False):
                try:
                    active = str(session.status().get("file") or "")
                except Exception:
                    active = ""
                for target in targets:
                    if active and target.name == active:
                        return False, "stop the active wardrive before deleting it"
        deleted = []
        errors = []
        for target in targets:
            ok, message = wardrive.delete_file(self.paths, target.name)
            if ok:
                deleted.append(target.name)
            else:
                errors.append(message)
        if not deleted:
            return False, errors[0] if errors else "delete failed"
        if len(deleted) == 1 and not errors:
            return True, f"deleted {deleted[0]}"
        message = f"deleted {len(deleted)} file" + (
            "" if len(deleted) == 1 else "s")
        if errors:
            message += f" · {len(errors)} failed"
        return True, message

    def test_nightrider_keys(self, payload: dict | None = None) -> tuple[bool, str]:
        from .hardware import wardrive
        service = str((payload or {}).get("service") or "").strip().lower()
        if service == "wigle":
            return wardrive.validate_wigle_key(self.paths)
        if service in ("wdgwars", "wdg"):
            return wardrive.validate_wdgwars_key(self.paths)
        return wardrive.test_keys(self.paths)

    def settings_status(self) -> dict:
        from .config import load_settings
        s = load_settings(self.paths)
        return {
            "ok": True,
            "privacy_blur": bool(s.privacy_blur),
            "privacy_hostnames": bool(s.privacy_hostnames),
            "reduced_motion": bool(s.reduced_motion),
            "show_clock": bool(s.show_clock),
            "wardrive_auto_upload": bool(s.wardrive_auto_upload),
            "wardrive_retention_days": int(s.wardrive_retention_days),
            "wardrive_storage_cap_mb": int(s.wardrive_storage_cap_mb),
            "wardrive_monitor": bool(s.wardrive_monitor),
            "wardrive_wait_fix": bool(s.wardrive_wait_fix),
            "workspace_profile": str(getattr(s, "workspace_profile", "field")),
        }

    def save_web_settings(self, payload: dict) -> tuple[bool, str]:
        from .config import load_settings, save_settings
        if not isinstance(payload, dict):
            return False, "body must be an object"
        s = load_settings(self.paths)
        if getattr(s, "_corrupt", False):
            return False, ("settings.json is corrupt; repair it on the device "
                           "before saving from the web UI")
        bool_keys = ("privacy_blur", "privacy_hostnames", "reduced_motion",
                     "show_clock", "wardrive_auto_upload",
                     "wardrive_monitor", "wardrive_wait_fix")
        int_keys = {"wardrive_retention_days": (0, 3650),
                    "wardrive_storage_cap_mb": (0, 1048576)}
        changed = 0
        for key in bool_keys:
            if key in payload:
                setattr(s, key, bool(payload.get(key)))
                changed += 1
        for key, (low, high) in int_keys.items():
            if key in payload:
                try:
                    value = int(payload.get(key))
                except (TypeError, ValueError):
                    return False, f"{key} must be a number"
                setattr(s, key, max(low, min(high, value)))
                changed += 1
        if "workspace_profile" in payload:
            from .profiles import apply as apply_profile
            profile, _desc = apply_profile(s, str(payload.get("workspace_profile")))
            changed += 1
            message = f"saved {changed} setting(s) · profile {profile}"
        else:
            message = f"saved {changed} setting(s)"
        save_settings(self.paths, s)
        try:
            self.app.settings = s
            self.app.apply_privacy()
        except Exception:  # noqa: BLE001
            pass
        return True, message

    def export_backup_zip(self) -> tuple[bytes | None, str]:
        from .hardware import backup
        try:
            path, count = backup.export_backup(self.paths)
            try:
                return path.read_bytes(), f"config backup ({count} items)"
            finally:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
        except Exception as exc:  # noqa: BLE001
            return None, str(exc)

    def import_backup_bytes(self, data: bytes) -> tuple[bool, str]:
        import tempfile
        from .hardware import backup
        temp_dir = Path(self.paths.cache) / "import"
        target = None
        try:
            temp_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, name = tempfile.mkstemp(prefix=".backup-upload-", suffix=".zip",
                                        dir=str(temp_dir))
            target = Path(name)
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            try:
                os.chmod(target, 0o600)
            except OSError:
                pass
            return backup.import_backup(self.paths, target, app=self.app)
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)
        finally:
            if target is not None:
                try:
                    target.unlink()
                except OSError:
                    pass

    def diagnostics_zip(self) -> tuple[bytes | None, str]:
        from .hardware import diagnostics
        try:
            target = diagnostics.collect(self.paths, app=self.app, log=self.app.log)
            try:
                return target.read_bytes(), target.name
            finally:
                try:
                    target.unlink(missing_ok=True)
                except OSError:
                    pass
        except Exception as exc:  # noqa: BLE001
            return None, str(exc)

    def events_payload(self) -> dict:
        try:
            status = self.status()
        except Exception:
            status = {}
        try:
            nr = self.nightrider_status()
        except Exception:
            nr = {}
        return {"status": status, "nightrider": nr,
                "upload": nr.get("upload", {}),
                "files": nr.get("files", []),
                "activity": [
                    {"title": item.title, "detail": item.detail,
                     "severity": item.severity, "ts": item.ts}
                    for item in self.app.activity.recent(12)
                ]}

    def stop(self) -> None:
        self.running = False
        if self._mission_gps is not None:
            try:
                self._mission_gps.stop_diagnostics()
            except Exception:
                pass
            self._mission_gps = None
        self.stop_terminal()
        self._detach()
        self.keys.close()
        server, self.server = self.server, None
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
        thread, self.thread = self.thread, None
        if thread is not None and thread is not threading.current_thread():
            try:
                thread.join(timeout=2.0)
            except Exception:
                pass
        self._log("stop")

    def _detach(self) -> None:
        try:
            self.app.display.remove_mirror(self._sink)
        except (AttributeError, ValueError):
            pass
        try:
            self.app.input.detach(self.keys)
        except (AttributeError, ValueError):
            pass

    def _log(self, action: str, **fields) -> None:
        try:
            self.app.log.event("webui", action, **fields)
        except Exception:
            pass

    # -- info ------------------------------------------------------------
    @property
    def addresses(self) -> list[str]:
        if self.host not in ("", "0.0.0.0", "::"):
            return [self.host]
        now = time.monotonic()
        with self._addr_lock:
            if now - self._addr_at < 20.0 and self._addr_cache:
                return list(self._addr_cache)
        found = local_addresses()
        with self._addr_lock:
            self._addr_at = now
            self._addr_cache = list(found)
        return found

    def allowed_hostnames(self) -> set[str]:
        hosts = {"localhost", "127.0.0.1", "::1", "cinder", "cinder.local"}
        bound = str(self.host or "").strip().strip("[]").lower()
        if bound and bound not in ("0.0.0.0", "::"):
            hosts.add(bound)
        name = socket.gethostname().strip().lower()
        if name:
            hosts.add(name)
            hosts.add(name + ".local")
        try:
            hosts.update(str(address).lower() for address in self.addresses)
        except Exception:
            pass
        return hosts

    @property
    def lan_ready(self) -> bool:
        return any(not address.startswith("127.") for address in self.addresses)

    @property
    def mirror_attached(self) -> bool:
        try:
            return self._sink in self.app.display.mirrors
        except Exception:
            return False

    @property
    def urls(self) -> list[str]:
        addresses = self.addresses or ["127.0.0.1"]
        return [f"http://{address}:{self.port}/" for address in addresses]

    @property
    def primary_url(self) -> str:
        return self.urls[0]

    def status(self) -> dict:
        self.last_client = time.monotonic()
        title = ""
        breadcrumb = ""
        try:
            screen = self.app.screen
            title = getattr(screen, "title", "") or ""
            breadcrumb = getattr(screen, "breadcrumb", "") or ""
        except Exception:
            pass
        return {
            "ok": True,
            "product": "cinder",
            "version": __version__,
            "running": self.running,
            "host": self.host,
            "port": self.port,
            "requested_port": self.requested_port,
            "fallback_from": self.fallback_from,
            "addresses": self.addresses,
            "lan_ready": self.lan_ready,
            "mirror_attached": self.mirror_attached,
            "password_default": self.password_is_default,
            "passwordless": self.passwordless,
            "screen": self.mirror.version,
            "width": theme.WIDTH,
            "height": theme.HEIGHT,
            "frame_age": round(self.mirror.age(), 2),
            "screen_title": title,
            "breadcrumb": breadcrumb,
            "keys_sent": self.keys_sent,
            "uptime": int(max(0.0, time.monotonic() - self.started_at)),
        }


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------


def _dashboard_html(ui: VirtualWebUI) -> str:
    if ui.passwordless:
        hint = "No password required. Anyone on this network can control Cinder."
        access = ("Open access: no password is required. Keep the device on a "
                  "trusted network. Enable password protection in Settings.")
    else:
        hint = ("Default password: admin. Change it on the card under "
                "Settings \u2192 Web UI password."
                if ui.password_is_default
                else "Use the password set on the card.")
        access = ("Anyone with this URL still needs the web UI password. "
                  "Sessions last 12 hours. Keep the device on a trusted network.")
    return (_HTML
            .replace("__URL__", html.escape(ui.primary_url))
            .replace("__PASSWORD_HINT__", html.escape(hint))
            .replace("__ACCESS_NOTE__", html.escape(access))
            .replace("__VERSION__", html.escape(__version__)))


_TERMINAL_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark">
<title>Cinder // Kali Terminal</title>
<style>
:root{--bg:#07090a;--panel:#101518;--line:#26333a;--accent:#36c9b2;
      --text:#dbe6df;--dim:#7d938a;--red:#d16b5c;--black:#050707}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--text);
  font:13px/1.45 ui-monospace,DejaVu Sans Mono,monospace;display:flex;
  flex-direction:column;min-height:100vh}
header{display:flex;align-items:center;gap:14px;padding:10px 14px;
  border-bottom:1px solid var(--line);background:var(--panel);flex-wrap:wrap}
h1{margin:0;font-size:14px;letter-spacing:2px;color:var(--accent)}
a{color:var(--dim);text-decoration:none;font-size:11px}
a:hover{color:var(--accent)}
#status{margin-left:auto;color:var(--dim);font-size:11px}
main{flex:1;display:flex;flex-direction:column;min-height:0;padding:10px 12px 14px;gap:8px}
#screen{margin:0;flex:1;min-height:240px;overflow:auto;padding:12px;
  background:var(--black);border:1px solid var(--line);border-radius:6px;
  white-space:pre-wrap;word-break:break-word;color:#cfe8df;font:12px/1.35 ui-monospace,monospace}
.toolbar{display:flex;gap:6px;flex-wrap:wrap}
button{font:11px ui-monospace,monospace;color:var(--text);background:#141c1f;
  border:1px solid var(--line);border-radius:4px;min-height:32px;padding:0 9px;
  cursor:pointer}
button:hover{border-color:var(--accent);color:var(--accent)}
#linebar{display:flex;gap:6px}
#cmd{flex:1;min-height:40px;padding:0 10px;border:1px solid var(--line);
  border-radius:5px;background:#070c0e;color:var(--text);
  font:13px ui-monospace,monospace;outline:none}
#cmd:focus{border-color:var(--accent)}
#linebar button{min-height:40px;padding:0 14px;color:var(--accent);
  border-color:var(--accent-dim);background:#10201f}
.note{color:var(--dim);font-size:10.5px;margin:0}
.note b{color:var(--text)}
</style>
</head>
<body>
<header>
  <a href="/">&larr; CARDPUTER</a>
  <h1>CINDER // KALI TERMINAL</h1>
  <span id="status">starting&hellip;</span>
</header>
<main>
  <pre id="screen">Connecting to the Kali shell&hellip;</pre>
  <div class="toolbar">
    <button data-send="ctrl-c">CTRL+C</button>
    <button data-send="ctrl-d">CTRL+D</button>
    <button data-send="tab">TAB</button>
    <button data-send="esc">ESC</button>
    <button data-send="up">&uarr;</button>
    <button data-send="down">&darr;</button>
    <button data-send="left">&larr;</button>
    <button data-send="right">&rarr;</button>
    <button id="clear">CLEAR</button>
    <button id="restart">RESTART</button>
  </div>
  <form id="linebar" autocomplete="off">
    <input id="cmd" type="text" autocomplete="off" autocapitalize="off"
           autocorrect="off" spellcheck="false"
           placeholder="type a command and press Enter">
    <button type="submit">RUN</button>
  </form>
  <p class="note">Real PTY shell running as <b>kali</b> on the card. Line-based
    input; full-screen TUIs may not render perfectly. Ctrl+C, Tab, Esc and
    arrow buttons send raw terminal keys. Cinder v__VERSION__.</p>
</main>
<script>
const screen = document.getElementById('screen');
const status = document.getElementById('status');
const cmd = document.getElementById('cmd');
let last = '';
let follow = true;
const SPECIAL = {
  'ctrl-c': '\u0003', 'ctrl-d': '\u0004', 'tab': '\t', 'esc': '\u001b',
  'up': '\u001b[A', 'down': '\u001b[B', 'left': '\u001b[D',
  'right': '\u001b[C'
};
async function post(path, payload){
  const r = await fetch(path, {method:'POST', credentials:'same-origin',
    headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload||{})});
  if (r.status === 401 || r.status === 403) { location = '/'; return null; }
  return r;
}
async function send(data){
  if (!data) return;
  try { await post('/api/terminal/input', {data:data}); } catch (_) {}
}
async function start(){
  try { await post('/api/terminal/start', {}); } catch (_) {}
  poll();
}
async function poll(){
  try {
    const r = await fetch('/api/terminal/state', {cache:'no-store',
      credentials:'same-origin'});
    if (r.status === 401 || r.status === 403) { location = '/'; return; }
    const s = await r.json();
    const text = s.text || '';
    if (text !== last) {
      last = text;
      screen.textContent = text || ' ';
      if (follow) screen.scrollTop = screen.scrollHeight;
    }
    status.textContent = s.running ? 'kali shell // running' : 'shell stopped';
  } catch (_) {
    status.textContent = 'connection lost';
  }
  setTimeout(poll, 150);
}
cmd.addEventListener('keydown', (event) => {
  if (event.key === 'Enter') {
    event.preventDefault();
    send(cmd.value + '\r');
    cmd.value = '';
  } else if (event.ctrlKey && event.key.length === 1) {
    event.preventDefault();
    const code = event.key.toLowerCase().charCodeAt(0) - 96;
    if (code > 0 && code < 27) send(String.fromCharCode(code));
  } else if (event.key === 'Tab' || event.key === 'Escape'
             || event.key.startsWith('Arrow')) {
    event.preventDefault();
    const key = event.key === 'Tab' ? 'tab' : event.key === 'Escape' ? 'esc'
      : event.key.replace('Arrow', '').toLowerCase();
    send(SPECIAL[key] || '');
  }
});
document.getElementById('linebar').addEventListener('submit', (event) => {
  event.preventDefault();
  send(cmd.value + '\r');
  cmd.value = '';
});
document.querySelectorAll('[data-send]').forEach((button) => {
  button.addEventListener('click', () => send(SPECIAL[button.dataset.send] || ''));
});
document.getElementById('clear').addEventListener('click', () => {
  screen.textContent = ''; last = '';
});
document.getElementById('restart').addEventListener('click', async () => {
  await post('/api/terminal/stop', {});
  last = '';
  await start();
});
screen.addEventListener('scroll', () => {
  follow = screen.scrollTop + screen.clientHeight >= screen.scrollHeight - 24;
});
screen.addEventListener('click', () => cmd.focus());
start();
</script>
</body>
</html>
"""


def _terminal_html() -> str:
    return _TERMINAL_HTML.replace("__VERSION__", html.escape(__version__))


_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark">
<title>Cinder // Virtual Cardputer</title>\n<link rel="manifest" href="/manifest.webmanifest">
<style>
:root{
  --bg:#07090a;--panel:#101518;--panel-2:#0b1012;--line:#26333a;
  --accent:#36c9b2;--accent-dim:#1f6e64;--text:#dbe6df;--dim:#7d938a;
  --faint:#4e6058;--red:#d16b5c;--key:#151d20;--key-hi:#1d292d;
  --black:#050707;
}
*{box-sizing:border-box}
html,body{height:100%}
body{
  margin:0;background:
    radial-gradient(1200px 600px at 50% -20%, #122024 0%, transparent 60%),
    var(--bg);
  color:var(--text);font:14px/1.45 ui-monospace,SFMono-Regular,DejaVu Sans Mono,monospace;
  min-height:100%;
}
body:before{
  content:"";position:fixed;inset:0;pointer-events:none;z-index:9;
  background:repeating-linear-gradient(0deg,rgba(255,255,255,.018) 0 1px,transparent 1px 3px);
  mix-blend-mode:overlay;
}
.top{
  display:flex;align-items:center;gap:14px;flex-wrap:wrap;
  padding:12px 18px;border-bottom:1px solid var(--line);
  background:linear-gradient(#101619,#0b1012);
}
.brand{font-size:15px;letter-spacing:2.5px;color:var(--accent);font-weight:700}
.brand span{color:var(--dim);font-weight:400;letter-spacing:1.5px}
.pill{
  padding:3px 9px;border:1px solid var(--line);border-radius:999px;
  font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--dim);
}
.pill.ok{color:var(--accent);border-color:var(--accent-dim);
  box-shadow:0 0 12px rgba(54,201,178,.12)}
.pill.bad{color:var(--red);border-color:#5c2b25}
.meta{margin-left:auto;color:var(--dim);font-size:11px;text-align:right}
.topbtn{
  margin-left:10px;min-height:26px;padding:0 9px;border-radius:5px;
  border:1px solid var(--line);background:#121a1d;color:var(--dim);
  font:10px ui-monospace,monospace;letter-spacing:.08em;cursor:pointer;
}
.topbtn:hover{border-color:var(--accent-dim);color:var(--accent)}
main{
  display:grid;grid-template-columns:minmax(0,1fr) 330px;gap:18px;
  max-width:1600px;margin:0 auto;padding:18px;align-items:start;
}
@media(max-width:1180px){main{grid-template-columns:1fr}}
.device-wrap{display:flex;justify-content:center}
.device{position:relative;width:100%;max-width:1260px;margin:0 auto;line-height:0;
  filter:drop-shadow(0 30px 45px rgba(0,0,0,.55))}
.device-shell{display:block;width:100%;height:auto;user-select:none;
  -webkit-user-drag:none}
.device-layer{position:absolute;inset:0;line-height:normal}
.screen{
  position:absolute;left:24.6032%;top:5.1852%;width:50.7937%;height:41.9753%;
  background:#000;border-radius:2px;overflow:hidden;
  box-shadow:0 0 0 2px #050705,0 0 14px rgba(0,0,0,.85);
}
#lcd{display:block;width:100%;height:100%;image-rendering:pixelated;background:#000}
.offline{
  position:absolute;inset:0;display:flex;align-items:center;justify-content:center;
  background:rgba(3,6,7,.84);color:var(--dim);font-size:12px;
  letter-spacing:.08em;text-align:center;padding:18px;pointer-events:none;
}
.offline.hidden{display:none}
#device-keys button{
  position:absolute;padding:0;margin:0;min-height:0;background:transparent;
  border:1px solid transparent;border-radius:4px;color:transparent;
  font-size:0;cursor:pointer;
}
#device-keys button:hover,#device-keys button:focus-visible{
  border-color:rgba(54,201,178,.9);background:rgba(54,201,178,.14);outline:none;
}
#device-keys button.active{
  border-color:rgba(54,201,178,.95);background:rgba(54,201,178,.24);
}
#device-keys button.ok:hover,#device-keys button.ok:focus-visible{
  border-color:rgba(219,230,223,.9);background:rgba(219,230,223,.12);
}
.keypad{display:grid;gap:6px}
.krow{display:grid;gap:6px}
.key{
  appearance:none;border:1px solid #35444a;border-radius:6px;
  background:linear-gradient(180deg,#2b3539 0%,#1a2225 52%,#111719 100%);
  color:#d7e2dc;font:10px/1 ui-monospace,monospace;letter-spacing:.04em;
  min-height:40px;padding:0 2px;cursor:pointer;
  border-bottom:2px solid #080c0e;
  box-shadow:0 2px 0 #050809, 0 3px 5px rgba(0,0,0,.5),
             inset 0 1px 0 rgba(255,255,255,.12);
  transition:transform .04s ease, border-color .12s ease, color .12s ease,
             box-shadow .12s ease, background .12s ease;
  user-select:none;touch-action:manipulation;
}
.key:hover{border-color:#4a6a66;color:#8fe0d2;
  background:linear-gradient(#314044,#1d272b)}
.key.down,.key:active{
  transform:translateY(2px);border-bottom-width:0;
  box-shadow:inset 0 2px 6px rgba(0,0,0,.55), 0 0 0 #000;
  background:#101719;border-color:var(--accent);
}
.key.mod{color:#9aac9f;font-size:9px;background:linear-gradient(#232c30,#12181b)}
.key.latched{color:var(--accent);border-color:var(--accent);
  background:#10201f;box-shadow:0 0 10px rgba(54,201,178,.15)}
.key.ok{color:var(--accent);border-color:var(--accent-dim)}
.key.util{font-size:9px;color:#93a39b;background:linear-gradient(#232c30,#12181b)}
.key.space{color:#93a39b;font-size:9px}
.key.layer{color:#8fd8cc;border-color:#244b47;background:#0d1a1b}
.side{display:grid;gap:14px;align-content:start}
.panel{
  border:1px solid var(--line);background:linear-gradient(#101619,#0b1012);
  border-radius:10px;padding:13px 14px;
}
.panel h2{
  margin:0 0 9px;font-size:10px;letter-spacing:1.8px;text-transform:uppercase;
  color:var(--dim);font-weight:600;
}
.legend{color:var(--dim);font-size:11px;margin:0 0 9px}
.legend b{color:var(--text);font-weight:600}
.url{
  display:block;padding:9px;border:1px dashed var(--line);border-radius:6px;
  color:var(--accent);word-break:break-all;font-size:11px;background:#080d0f;
}
.row{display:flex;gap:8px;flex-wrap:wrap;margin-top:9px}
.act{
  flex:1 1 auto;min-height:34px;border-radius:5px;border:1px solid var(--line);
  background:#141c1f;color:var(--text);font:11px ui-monospace,monospace;
  letter-spacing:.06em;cursor:pointer;padding:0 10px;
}
.act:hover{border-color:var(--accent-dim);color:var(--accent)}
.act.danger{color:var(--red);border-color:#4a2723}
.act.danger:hover{background:#1d1211;border-color:var(--red)}
.chips{display:flex;gap:6px;flex-wrap:wrap;min-height:22px}
.chip{
  font-size:10px;letter-spacing:.08em;padding:3px 7px;border-radius:999px;
  border:1px solid var(--line);color:var(--dim);
}
.chip.on{color:var(--accent);border-color:var(--accent-dim)}
.note{color:var(--faint);font-size:10.5px;margin:9px 0 0}
.note b{color:var(--dim);font-weight:600}
.field{display:block;margin-top:8px;color:var(--faint);font-size:9.5px;letter-spacing:.08em;text-transform:uppercase}
.field input{
  width:100%;box-sizing:border-box;min-height:32px;margin-top:3px;border-radius:5px;
  border:1px solid var(--line);background:#080d0f;color:var(--text);
  padding:0 9px;font:12px ui-monospace,monospace;outline:none;
}
.field input:focus,.field select:focus{border-color:var(--accent)}
.field select{
  width:100%;box-sizing:border-box;min-height:32px;margin-top:3px;border-radius:5px;
  border:1px solid var(--line);background:#080d0f;color:var(--text);
  padding:0 9px;font:12px ui-monospace,monospace;outline:none;
}
#nrResult{white-space:pre-line}
.fileitem{display:flex;align-items:center;gap:6px;padding:5px 0;
  border-bottom:1px solid #1c2429;font-size:10px}
.fileitem .name{flex:1 1 auto;min-width:0;overflow-wrap:anywhere;
  font-family:ui-monospace,monospace;color:var(--text)}
.fileitem .meta{flex:0 0 auto;color:var(--faint);font-size:9px}
.fileitem .actions{display:flex;gap:3px;flex:0 0 auto}
.fileitem button{padding:2px 5px;min-height:20px;font-size:8.5px;margin:0}
#nrFiles{max-height:190px;overflow:auto;margin-top:4px}
.fileitem input.filesel{flex:0 0 auto;width:14px;height:14px;
  accent-color:var(--accent);margin:0}
#flash{
  position:fixed;left:50%;bottom:20px;transform:translateX(-50%) translateY(10px);
  background:#0d1719;border:1px solid var(--accent-dim);color:var(--accent);
  padding:8px 14px;border-radius:999px;font-size:11px;opacity:0;pointer-events:none;
  transition:opacity .16s ease, transform .16s ease;z-index:40;
}
#flash.show{opacity:1;transform:translateX(-50%) translateY(0)}
#flash.bad{border-color:#5c2b25;color:var(--red)}
.settings{
  position:fixed;inset:0;z-index:50;display:flex;align-items:center;
  justify-content:center;padding:20px;background:rgba(3,6,7,.82);
  backdrop-filter:blur(2px);
}
.settings.hidden{display:none}
.settings-card{
  width:min(520px,100%);border:1px solid var(--line);border-radius:12px;
  background:linear-gradient(#101619,#0b1012);padding:20px;
  box-shadow:0 24px 60px rgba(0,0,0,.65);
}
.settings-card h2{
  margin:0 0 6px;color:var(--accent);font-size:11px;letter-spacing:2px;
  text-transform:uppercase;
}
.setting-block{border-top:1px solid var(--line);padding:12px 0}
.setting-block .k{
  display:block;color:var(--dim);font-size:10px;letter-spacing:1.2px;
  text-transform:uppercase;margin-bottom:8px;
}
.swatches{display:flex;gap:8px;flex-wrap:wrap}
.swatch{
  width:38px;height:28px;border-radius:5px;border:2px solid transparent;
  cursor:pointer;box-shadow:inset 0 1px 0 rgba(255,255,255,.18);
}
.swatch.active{border-color:var(--text);box-shadow:0 0 0 1px #000,
  inset 0 1px 0 rgba(255,255,255,.22)}
.hue{display:flex;align-items:center;gap:10px;color:var(--dim);
  font-size:10.5px;margin-top:10px}
.hue input{flex:1;accent-color:var(--accent)}
.setting-links{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:4px 0 10px}
.setting-links .act{display:flex;align-items:center;justify-content:center;
  text-decoration:none;text-align:center}
.settings-card .note{color:var(--dim);font-size:10.5px;line-height:1.5;
  margin:10px 0}
.lock{
  position:fixed;inset:0;z-index:30;display:flex;align-items:center;
  justify-content:center;padding:20px;background:rgba(3,6,7,.86);
  backdrop-filter:blur(2px);
}
.lock.hidden{display:none}
.lockcard{
  width:min(430px,100%);border:1px solid var(--line);border-radius:12px;
  background:linear-gradient(#101619,#0b1012);padding:22px;
  box-shadow:0 24px 60px rgba(0,0,0,.6);
}
.lockcard h2{
  margin:0 0 10px;color:var(--accent);font-size:11px;letter-spacing:2px;
  text-transform:uppercase;
}
.lockcard p{color:var(--dim);font-size:11.5px;line-height:1.55;margin:0 0 12px}
.lockcard p b{color:var(--text)}
.lockcard input{
  width:100%;min-height:40px;border-radius:6px;border:1px solid var(--line);
  background:#070c0e;color:var(--text);padding:0 11px;font:13px ui-monospace,monospace;
  letter-spacing:.04em;outline:none;
}
.lockcard input:focus{border-color:var(--accent)}
.lockcard button{width:100%;margin-top:10px}
.lockerror{color:var(--red);font-size:11px;min-height:16px;margin:8px 0 0}
.lockcard .note{margin:12px 0 0}
@media(max-width:520px){
  main{padding:10px;gap:12px}
  .top{padding:9px 12px}
  .brand{font-size:12px;letter-spacing:1.6px}
  .key{min-height:34px;font-size:10px}
  .krow{gap:5px}.keypad{gap:5px}
}
</style>
</head>
<body>
<header class="top">
  <div class="brand">CINDER <span>// VIRTUAL CARDPUTER</span></div>
  <div class="pill" id="state">connecting</div>
  <button class="topbtn" id="settings-open" type="button">SETTINGS</button>
  <div class="meta" id="meta">v__VERSION__</div>
</header>
<main>
  <section class="device-wrap">
    <div class="device" id="device">
      <img class="device-shell" src="/device-shell.png"
           alt="Cardputer Zero shell">
      <div class="device-layer">
        <div class="screen">
          <canvas id="lcd" width="320" height="170"
                  aria-label="Live Cinder device screen"></canvas>
          <div class="offline" id="offline">waiting for the device frame&hellip;</div>
        </div>
        <div id="device-keys" aria-label="Cardputer Zero keypad"></div>
      </div>
    </div>
  </section>
  <aside class="side">
    <section class="panel">
      <h2>Mission Control</h2>
      <p class="note" id="mcSummary">checking&hellip;</p>
      <p class="note" id="mcGps"></p>
      <p class="note" id="mcAdapters"></p>
      <p class="note" id="mcQueue"></p>
      <p class="note" id="mcHealth"></p>
      <div class="row">
        <button class="act" id="mcGpsRestart" type="button">RESTART GPS</button>
        <button class="act" id="mcQueueRetry" type="button">RETRY UPLOADS</button>
        <button class="act" id="mcRefresh" type="button">REFRESH</button>
      </div>
      <p class="note" id="mcResult"></p>
    </section>
    <section class="panel">
      <h2>Keys</h2>
      <p class="legend">Click the virtual keypad or type on your computer.
        <b>SHIFT</b>, <b>CTRL</b> and <b>ALT</b> latch for the next key.
        <b>SYM</b> and <b>FN</b> switch layers. On Home, <b>UP/DN</b> change
        category and <b>LT/RT</b> pick a card; in lists, <b>UP/DN</b> move the
        selection.</p>
      <div class="chips" id="chips"></div>
      <p class="note">last key: <b id="lastKey">-</b></p>
      <div class="row">
        <button class="act" id="base">BASE</button>
        <button class="act" id="sym">SYM</button>
        <button class="act" id="fn">FN</button>
      </div>
      <div class="keypad" id="keypad" style="margin-top:9px"></div>
    </section>
    <section class="panel">
      <h2>Session</h2>
      <code class="url" id="url">__URL__</code>
      <p class="note">__ACCESS_NOTE__</p>
      <p class="note" id="pwdWarning"></p>
      <div class="row">
        <button class="act" id="reload">Reload frame</button>
        <button class="act danger" id="panic">Panic stop</button>
        <button class="act" id="logout">Log out</button>
      </div>
    </section>
    <section class="panel">
      <h2>Nightrider keys</h2>
      <p class="note" id="nrStatus">checking&hellip;</p>
      <label class="field">WiGLE API name<input id="nrWigleName" type="text"
        autocomplete="off" spellcheck="false"></label>
      <label class="field">WiGLE API token<input id="nrWigleToken"
        type="password" autocomplete="off" placeholder="leave blank to keep"></label>
      <label class="field">WDGWars API key (64 hex)<input id="nrWdgKey"
        type="password" autocomplete="off" placeholder="leave blank to keep"></label>
      <label class="field">GPS source<select id="nrGpsSource">
        <option value="auto">Auto — phone, then cap/dongle</option>
        <option value="phone">Phone GPS only</option>
        <option value="cap">LoRa cap GPS (ttyS0)</option>
        <option value="dongle">USB dongle (gpsd)</option>
      </select></label>
      <div class="row">
        <button class="act" id="nrSave" type="button">SAVE KEYS</button>
        <button class="act" id="nrUpload" type="button">UPLOAD BOTH</button>
      </div>
      <div class="row">
        <button class="act" id="nrTestWigle" type="button">TEST WiGLE</button>
        <button class="act" id="nrTestWdg" type="button">TEST WDGWARS</button>
      </div>
      <p class="note" id="nrTestResult"></p>
      <div class="row">
        <button class="act" id="nrGpsSave" type="button">SAVE GPS</button>
        <button class="act" id="nrGpsStart" type="button">START GPS</button>
      </div>
      <p class="note" id="nrGpsStatus"></p>
      <p class="note" id="nrFileTitle">Wardrive files</p>
      <div class="row">
        <button class="act" id="nrSelAll" type="button">SELECT ALL</button>
        <button class="act" id="nrUploadSel" type="button">UPLOAD SELECTED</button>
        <button class="act danger" id="nrDeleteSel" type="button">DELETE SELECTED</button>
      </div>
      <div id="nrFiles"></div>
      <p class="note" id="nrResult"></p>
      <p class="note" id="nrLink"></p>
    </section>
    <section class="panel">
      <h2>Web settings &amp; backups</h2>
      <div class="row">
        <label class="note"><input type="checkbox" id="wsAutoUpload"> Auto-upload wardrives (Wi-Fi + charger)</label>
      </div>
      <div class="row">
        <label class="note">Retention days <input id="wsRetention" type="number" min="0" max="3650" style="width:70px"></label>
        <label class="note">Storage cap MiB <input id="wsCap" type="number" min="0" max="1048576" style="width:90px"></label>
      </div>
      <div class="row">
        <label class="note"><input type="checkbox" id="wsPrivacy"> Filming privacy blur</label>
        <label class="note"><input type="checkbox" id="wsHostnames"> Mask hostnames</label>
        <label class="note"><input type="checkbox" id="wsMotion"> Reduced motion</label>
        <label class="note"><input type="checkbox" id="wsClock"> Clock</label>
      </div>
      <div class="row">
        <button class="act" id="wsSave" type="button">SAVE SETTINGS</button>
        <a class="act" href="/api/backup/export">EXPORT CONFIG</a>
        <label class="act" style="cursor:pointer">IMPORT CONFIG
          <input id="wsImport" type="file" accept=".zip" style="display:none"></label>
        <a class="act" href="/api/diagnostics/export">DIAGNOSTICS ZIP</a>
      </div>
      <p class="note" id="wsResult"></p>
    </section>
    <section class="panel">
      <h2>Sub-GHz import</h2>
      <p class="note">Send Flipper <b>.sub</b>, HackRF <b>.raw/.iq</b>, or a
        <b>.zip</b> of a repo. Files import on the device and duplicates are
        skipped by timing fingerprint.</p>
      <input id="sgFiles" type="file" multiple
             accept=".sub,.raw,.iq,.bin,.complex,.zip">
      <div class="row" style="margin-top:8px">
        <label class="note">IQ rate
          <select id="sgRate">
            <option value="2000000">2 Ms/s</option>
            <option value="1000000">1 Ms/s</option>
            <option value="500000">0.5 Ms/s</option>
          </select>
        </label>
        <label class="note">IQ MHz
          <select id="sgFreq">
            <option>433.92</option><option>315</option><option>433</option>
            <option>868</option><option>915</option>
          </select>
        </label>
      </div>
      <div class="row"><button class="act" id="sgUpload" type="button">
        UPLOAD &amp; IMPORT</button></div>
      <p class="note" id="sgResult"></p>
    </section>
    <section class="panel">
      <h2>How it works</h2>
      <p class="note">The page mirrors the device Canvas and injects keys into
        the running Cinder session. Jobs, loot and radio state are shared; no
        second console is started. Native full-screen apps temporarily replace
        the mirrored frame.</p>
      <p class="note"><b>Ctrl+Q</b> is reserved and cannot quit Cinder from
        the browser. Use the physical device to stop the console.</p>
    </section>
  </aside>
</main>
<div class="lock hidden" id="lock">
  <div class="lockcard">
    <h2>Cinder sign in</h2>
    <p>Enter the web UI password. <span id="passwordHint">__PASSWORD_HINT__</span></p>
    <input id="passwordInput" type="password" autocomplete="current-password"
           spellcheck="false" placeholder="web UI password">
    <button class="act" id="loginGo" type="button">SIGN IN</button>
    <p class="lockerror" id="lockError"></p>
    <p class="note">CINDER v__VERSION__. Change the password on the card under
      <b>Settings &rarr; Web UI password</b>. The page header must say
      <b>CINDER // VIRTUAL CARDPUTER</b>; if you see DARKCARD, you are on the
      old port 8080 service (Cinder uses 8081).</p>
  </div>
</div>
<div class="settings hidden" id="settings">
  <div class="settings-card">
    <h2>Cardputer settings</h2>
    <div class="setting-block">
      <span class="k">Shell colour</span>
      <div class="swatches" id="swatches"></div>
      <label class="hue">Hue
        <input type="range" id="hue" min="0" max="360" step="5" value="0">
      </label>
    </div>
    <div class="setting-links">
      <a class="act" href="/export/loot.zip">EXPORT LOOT (.zip)</a>
      <button class="act danger" id="loot-clear" type="button">CLEAR ALL LOOT</button>
      <a class="act" href="/terminal" target="_blank"
         rel="noopener">KALI TERMINAL</a>
    </div>
    <p class="note">Loot export includes handshakes, captures, PCAPs and portal
      loot from <b>/var/lib/cinder/loot</b>. <b>CLEAR ALL LOOT</b> permanently
      deletes that tree; stop active captures first. The terminal is a real Kali
      shell as <b>kali</b>. Shell colour is saved in this browser.</p>
    <button class="act" id="settings-close" type="button">CLOSE</button>
  </div>
</div>
<div id="flash"></div>
<script>
const lock = document.getElementById('lock');
const lcd = document.getElementById('lcd');
const lcdCtx = lcd.getContext('2d');
lcdCtx.imageSmoothingEnabled = false;
const offline = document.getElementById('offline');
const state = document.getElementById('state');
const meta = document.getElementById('meta');
const flashEl = document.getElementById('flash');
const latches = new Set();
let layer = 'base';
let seq = -1;
let drawnSeq = -1;
let online = false;
let pollTimer = null;
let nrTimer = null;
let mcTimer = null;

const ROWS = {
  base: [
    [['ESC','esc','util'],['TAB','tab','util'],['UP','up','util'],['DN','down','util'],['LT','left','util'],['RT','right','util']],
    [['1','1'],['2','2'],['3','3'],['4','4'],['5','5'],['6','6'],['7','7'],['8','8'],['9','9'],['0','0'],['BS','backspace','util']],
    [['Q','q'],['W','w'],['E','e'],['R','r'],['T','t'],['Y','y'],['U','u'],['I','i'],['O','o'],['P','p'],['-','-'],['=','=']],
    [['CTRL','ctrl','mod'],['A','a'],['S','s'],['D','d'],['F','f'],['G','g'],['H','h'],['J','j'],['K','k'],['L','l'],['ENT','enter','ok']],
    [['SHIFT','shift','mod'],['Z','z'],['X','x'],['C','c'],['V','v'],['B','b'],['N','n'],['M','m'],[',',','],['.', '.'],['/','/']],
    [['SYM','','layer:sym'],['FN','','layer:fn'],['ALT','alt','mod'],['SPACE','space','space'],['OK','enter','ok']]
  ],
  sym: [
    [['BASE','','layer:base'],['!','!'],['@','@'],['#','#'],['$','$'],['%','%'],['^','^'],['&','&'],['*','*'],['(','('],[')',')'],['BS','backspace','util']],
    [['`','`'],['~','~'],['_','_'],['-','-'],['+','+'],['=','='],['[','['],[']',']'],['{','{'],['}','}'],['\\','\\'],['|','|']],
    [['CTRL','ctrl','mod'],[';',';'],[':',':'],["'","'"],['"','"'],['<','<'],['>','>'],['?','?'],['/', '/'],['ESC','esc','util']],
    [['SHIFT','shift','mod'],['ALT','alt','mod'],['FN','','layer:fn'],['SPACE','space','space'],['OK','enter','ok']]
  ],
  fn: [
    [['BASE','','layer:base'],['F1','f1'],['F2','f2'],['F3','f3'],['F4','f4'],['F5','f5'],['F6','f6'],['F7','f7'],['F8','f8'],['F9','f9'],['F10','f10'],['F11','f11']],
    [['F12','f12'],['HOME','home'],['END','end'],['PGUP','pageup'],['PGDN','pagedown'],['INS','insert'],['DEL','delete'],['LT','left'],['UP','up'],['DN','down'],['RT','right'],['ESC','esc','util']],
    [['CTRL','ctrl','mod'],['SHIFT','shift','mod'],['ALT','alt','mod'],['SPACE','space','space'],['OK','enter','ok']]
  ]
};

const DEVICE_KEYS = [
  ["1","1",8,195,50,47],["2","2",65,195,50,47],
  ["3","3",122,195,50,47],["4","4",179,195,50,47],
  ["5","5",236,195,50,47],["6","6",293,195,50,47],
  ["7","7",350,195,50,47],["8","8",407,195,50,47],
  ["9","9",464,195,50,47],["0","0",521,195,50,47],
  ["BS","bs",578,195,50,47],
  ["SYM","sym",8,244,50,47,"mod"],["Q","q",65,244,50,47],
  ["W","w",122,244,50,47],["E","e",179,244,50,47],
  ["R","r",236,244,50,47],["T","t",293,244,50,47],
  ["Y","y",350,244,50,47],["U","u",407,244,50,47],
  ["I","i",464,244,50,47],["O","o",521,244,50,47],
  ["P","p",578,244,50,47],
  ["SHIFT","shift",8,293,50,47,"mod"],["A","a",65,293,50,47],
  ["S","s",122,293,50,47],["D","d",179,293,50,47],
  ["F","f",236,293,50,47],["G","g",293,293,50,47],
  ["H","h",350,293,50,47],["J","j",407,293,50,47],
  ["K","k",464,293,50,47],["L","l",521,293,50,47],
  ["OK","ok",578,293,50,47,"ok"],
  ["FN","fn",8,342,50,47,"mod"],["CTRL","ctrl",65,342,50,47,"mod"],
  ["ALT","alt",122,342,50,47,"mod"],["Z","z",179,342,50,47],
  ["X","x",236,342,50,47],["C","c",293,342,50,47],
  ["V","v",350,342,50,47],["B","b",407,342,50,47],
  ["N","n",464,342,50,47],["M","m",521,342,50,47],
  ["SPACE","space",578,342,50,47],
  ["ESC","esc",8,142,67,52],["TAB","tab",575,142,48,52]
];
const SYM_MAP = {
  "1":"!","2":"@","3":"#","4":"$","5":"%","6":"^","7":"&","8":"*",
  "9":"(","0":")","q":"~","w":"`","e":"_","r":"-","t":"+","y":"=",
  "u":"[","i":"]","o":"{","p":"}","a":";","s":":","d":",","g":"\"",
  "h":"<","j":">","k":"\\","l":"|","z":"'","x":".","c":"/"
};
const deviceKeypad = document.getElementById('device-keys');

function renderDeviceKeys(){
  if (!deviceKeypad) return;
  deviceKeypad.replaceChildren();
  for (const [label, key, x, y, w, h, kind] of DEVICE_KEYS) {
    const b = document.createElement('button');
    b.type = 'button';
    b.style.left = (x / 630 * 100).toFixed(4) + '%';
    b.style.top = (y / 405 * 100).toFixed(4) + '%';
    b.style.width = (w / 630 * 100).toFixed(4) + '%';
    b.style.height = (h / 405 * 100).toFixed(4) + '%';
    b.setAttribute('aria-label', label);
    b.title = label;
    if (kind === 'ok') b.classList.add('ok');
    if (kind === 'mod' && latches.has(key)) b.classList.add('active');
    if ((key === 'sym' || key === 'fn') && layer === key) {
      b.classList.add('active');
    }
    b.addEventListener('click', (event) => {
      event.preventDefault();
      tap(key, kind);
    });
    deviceKeypad.appendChild(b);
  }
}

function renderKeys(){
  const pad = document.getElementById('keypad');
  pad.innerHTML = '';
  for (const row of ROWS[layer]) {
    const div = document.createElement('div');
    div.className = 'krow';
    div.style.gridTemplateColumns = 'repeat(' + row.length + ',minmax(0,1fr))';
    for (const spec of row) {
      const label = spec[0], key = spec[1], kind = spec[2] || '';
      const button = document.createElement('button');
      button.type = 'button';
      button.tabIndex = -1;
      let css = 'key';
      if (kind === 'mod' || kind === 'ok' || kind === 'util' || kind === 'space') css += ' ' + kind;
      else if (kind.startsWith('layer:')) css += ' layer';
      button.className = css;
      if (kind === 'mod' && latches.has(key)) button.classList.add('latched');
      if (kind === 'space') button.textContent = 'SPACE';
      else if (label === '\\') button.innerHTML = '&#92;';
      else button.textContent = label;
      button.addEventListener('pointerdown', () => {
        button.classList.add('down');
      });
      button.addEventListener('pointerup', () => {
        button.classList.remove('down');
      });
      button.addEventListener('pointercancel', () => {
        button.classList.remove('down');
      });
      button.addEventListener('pointerleave', () => button.classList.remove('down'));
      button.addEventListener('click', (event) => {
        event.preventDefault();
        tap(key, kind);
      });
      div.appendChild(button);
    }
    pad.appendChild(div);
  }
  renderChips();
  renderDeviceKeys();
}

function renderChips(){
  const chips = document.getElementById('chips');
  const active = [...latches];
  chips.innerHTML = '';
  const names = {shift:'SHIFT', ctrl:'CTRL', alt:'ALT'};
  for (const mod of ['shift','ctrl','alt']) {
    const chip = document.createElement('span');
    chip.className = 'chip' + (latches.has(mod) ? ' on' : '');
    chip.textContent = names[mod];
    chips.appendChild(chip);
  }
  const layerChip = document.createElement('span');
  layerChip.className = 'chip on';
  layerChip.textContent = layer.toUpperCase();
  chips.appendChild(layerChip);
  if (!active.length) {
    const hint = document.createElement('span');
    hint.className = 'chip';
    hint.textContent = 'NO MODIFIERS';
    chips.appendChild(hint);
  }
}

async function post(path, payload){
  const response = await fetch(path, {method:'POST', credentials:'same-origin',
    headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload||{})});
  if (response.status === 401) { showLock('Session expired. Sign in again.'); return null; }
  return response;
}
function flash(text, bad){
  flashEl.textContent = text;
  flashEl.className = 'show' + (bad ? ' bad' : '');
  clearTimeout(flashEl._timer);
  flashEl._timer = setTimeout(() => { flashEl.className = ''; }, 1800);
}

async function send(key, mods){
  try {
    const response = await fetch('/api/key', {
      method: 'POST',
      credentials: 'same-origin',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({key: key, mods: mods})
    });
    if (response.status === 401) {
      showLock('Session expired. Sign in again.');
      return false;
    }
    if (!response.ok) {
      let detail = 'key rejected';
      try { const body = await response.json(); detail = body.error || detail; }
      catch (_) {}
      document.getElementById('lastKey').textContent = 'rejected';
      flash(detail, true);
      return false;
    }
    document.getElementById('lastKey').textContent =
      key === ' ' ? 'SPACE' : String(key).toUpperCase();
    return true;
  } catch (_) {
    document.getElementById('lastKey').textContent = 'link down';
    flash('link down', true);
    return false;
  }
}

function tap(key, kind){
  kind = kind || '';
  if (navigator.vibrate) {
    try { navigator.vibrate(8); } catch (_) {}
  }
  if (kind.startsWith('layer:')) {
    layer = kind.slice(6);
    renderKeys();
    return;
  }
  if (key === 'sym' || key === 'fn') {
    layer = (layer === key) ? 'base' : key;
    renderKeys();
    return;
  }
  if (kind === 'mod') {
    if (latches.has(key)) latches.delete(key); else latches.add(key);
    renderKeys();
    return;
  }
  let sendKey = key;
  if (layer === 'sym') {
    sendKey = SYM_MAP[key] || key;
  } else if (layer === 'fn' && /^[1-9]$/.test(key)) {
    sendKey = 'f' + key;
  } else if (layer === 'fn' && key === '0') {
    sendKey = 'f10';
  }
  const mods = ['shift','ctrl','alt'].filter((mod) => latches.has(mod));
  send(sendKey, mods);
  latches.clear();
  if (layer !== 'base') layer = 'base';
  renderKeys();
  if (document.activeElement && document.activeElement.blur) {
    document.activeElement.blur();
  }
}

const NAMED = {
  Enter:'enter', Escape:'esc', Backspace:'backspace', Tab:'tab', ' ':'space',
  ArrowUp:'up', ArrowDown:'down', ArrowLeft:'left', ArrowRight:'right',
  Up:'up', Down:'down', Left:'left', Right:'right',
  Esc:'esc', Return:'enter', Spacebar:'space', Del:'delete',
  Delete:'delete', Insert:'insert', Home:'home', End:'end',
  PageUp:'pageup', PageDown:'pagedown'
};
for (let i = 1; i <= 12; i++) NAMED['F' + i] = 'f' + i;

window.addEventListener('keydown', (event) => {
  // While the sign-in overlay is up, let the password field have the keys.
  if (!lock.classList.contains('hidden')) return;
  if (!settingsModal.classList.contains('hidden')) return;
  // Never steal typing from form fields, the terminal, or buttons.
  const target = event.target;
  const tag = (target && target.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'textarea' || tag === 'select' ||
      tag === 'button' || tag === 'a' || (target && target.isContentEditable)) return;
  if (event.ctrlKey && event.key.toLowerCase() === 'q') {
    event.preventDefault();
    flash('ctrl+q is reserved for the device', true);
    return;
  }
  let key = NAMED[event.key];
  if (!key && event.key.length === 1) key = event.key;
  if (!key) return;
  const mods = [];
  if (event.ctrlKey) mods.push('ctrl');
  if (event.altKey) mods.push('alt');
  if (event.shiftKey) mods.push('shift');
  event.preventDefault();
  send(key, mods);
});

function showLock(message){
  clearTimeout(pollTimer);
  pollTimer = null;
  if (nrTimer) { clearInterval(nrTimer); nrTimer = null; }
  if (mcTimer) { clearInterval(mcTimer); mcTimer = null; }
  const wasHidden = lock.classList.contains('hidden');
  lock.classList.remove('hidden');
  document.getElementById('lockError').textContent = message || '';
  state.textContent = 'sign in';
  state.className = 'pill bad';
  const input = document.getElementById('passwordInput');
  if (input && wasHidden) { input.focus(); input.select(); }
}
function startTimers(){
  if (!nrTimer) nrTimer = setInterval(nrRefresh, 3000);
  if (!mcTimer) mcTimer = setInterval(mcRefresh, 4000);
}

async function submitPassword(){
  const input = document.getElementById('passwordInput');
  const value = (input.value || '');
  if (!value) { input.focus(); return; }
  try {
    const response = await fetch('/api/login', {
      method: 'POST',
      credentials: 'same-origin',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({password: value})
    });
    if (!response.ok) {
      let body = {};
      try { body = await response.json(); } catch (_) {}
      showLock(response.status === 429
        ? 'Too many attempts. Wait a moment and try again.'
        : 'Wrong password. Try again.');
      return;
    }
    input.value = '';
    input.blur();
    lock.classList.add('hidden');
    document.body.focus();
    seq = -1;
    startTimers();
    poll();
    nrRefresh();
    mcRefresh();
  } catch (_) {
    showLock('Cannot reach the device.');
  }
}

async function poll(){
  clearTimeout(pollTimer);
  try {
    const response = await fetch('/api/status', {
      cache: 'no-store', credentials: 'same-origin'
    });
    if (response.status === 401) {
      offline.classList.add('hidden');
      showLock('Sign in to the web UI.');
      return;
    }
    if (!response.ok) throw new Error('http ' + response.status);
    const status = await response.json();
    online = true;
    state.textContent = status.mirror_attached ? 'linked' : 'no mirror';
    state.className = status.mirror_attached ? 'pill ok' : 'pill bad';
    const title = status.screen_title || 'screen';
    const portNote = status.fallback_from
      ? 'port ' + status.port + ' (' + status.fallback_from + ' busy)'
      : 'port ' + status.port;
    meta.textContent = [status.version, title, portNote,
                        'seq ' + status.screen].filter(Boolean).join(' \u00b7 ');
    const warning = document.getElementById('pwdWarning');
    if (warning) {
      warning.textContent = status.passwordless
        ? 'Open access: no web UI password. Anyone on this network can control Cinder.'
        : (status.password_default
           ? 'Default password is admin \u2014 change it in Settings \u2192 Web UI password.'
           : '');
    }
    const age = Number(status.frame_age || 0);
    if (!status.mirror_attached) {
      offline.classList.remove('hidden');
      offline.textContent = 'screen mirror not attached \u2014 restart the web UI';
    } else if (!status.screen) {
      offline.classList.remove('hidden');
      offline.textContent = 'waiting for the first Cinder frame\u2026';
    } else if (age > 3) {
      offline.classList.remove('hidden');
      offline.textContent = 'mirror stalled (' + age.toFixed(0) +
        's) \u2014 the device may be in a native full-screen app';
    } else {
      offline.classList.add('hidden');
    }
    if (status.screen !== seq) {
      seq = status.screen;
      drawFrame(seq);
    }
  } catch (err) {
    online = false;
    state.textContent = 'offline';
    state.className = 'pill bad';
    meta.textContent = 'retrying\u2026';
    offline.classList.remove('hidden');
    offline.textContent = 'device link lost \u2014 check that Cinder is still running';
  }
  pollTimer = setTimeout(poll, online ? 150 : 1600);
}

function drawFrame(nextSeq, force=false){
  const url = '/frame.png?seq=' + encodeURIComponent(nextSeq) +
              (force ? '&t=' + Date.now() : '');
  const image = new Image();
  image.onload = () => {
    if (!force && nextSeq < drawnSeq) return;
    try {
      lcdCtx.imageSmoothingEnabled = false;
      lcdCtx.drawImage(image, 0, 0, 320, 170);
      drawnSeq = nextSeq;
      offline.classList.add('hidden');
    } catch (_) {}
  };
  image.onerror = () => {
    if (!lock.classList.contains('hidden')) return;
    offline.classList.remove('hidden');
    offline.textContent = 'frame unavailable';
    seq = -1;
  };
  image.src = url;
}

const settingsModal = document.getElementById('settings');
const settingsOpen = document.getElementById('settings-open');
const settingsClose = document.getElementById('settings-close');
const lootClear = document.getElementById('loot-clear');
if (lootClear) lootClear.addEventListener('click', async () => {
  if (!confirm('Delete EVERY file under /var/lib/cinder/loot?')) return;
  if (!confirm('Last confirmation: permanently clear all loot?')) return;
  try {
    const response = await post('/api/loot/clear', {confirm: 'CLEAR'});
    if (!response) return;
    const data = await response.json().catch(() => ({}));
    flash(data.message || (response.ok ? 'loot cleared' : 'clear failed'),
          !response.ok || !data.ok);
  } catch (_) { flash('link down', true); }
});
const shellImage = document.querySelector('.device-shell');
const hueInput = document.getElementById('hue');
const swatches = document.getElementById('swatches');
const SHELL_PRESETS = [
  ['Graphite', 0], ['Olive', 55], ['Teal', 150],
  ['Blue', 190], ['Violet', 250], ['Crimson', 330]
];
let shellHue = parseInt(localStorage.getItem('cinder.shellHue') || '0', 10);
if (!Number.isFinite(shellHue)) shellHue = 0;

function shellFilter(hue){
  return hue ? 'sepia(.55) saturate(1.7) hue-rotate(' + hue +
               'deg) brightness(.96)' : 'none';
}
function renderSwatches(){
  swatches.innerHTML = '';
  for (const [name, hue] of SHELL_PRESETS) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'swatch' + (shellHue === hue ? ' active' : '');
    b.title = name;
    b.setAttribute('aria-label', name);
    b.style.background = hue ? 'hsl(' + hue + ' 35% 40%)' : '#4a5052';
    b.addEventListener('click', () => applyShell(hue));
    swatches.appendChild(b);
  }
}
function applyShell(hue, save=true){
  shellHue = Math.max(0, Math.min(360, parseInt(hue, 10) || 0));
  if (shellImage) shellImage.style.filter = shellFilter(shellHue);
  if (hueInput) hueInput.value = shellHue;
  renderSwatches();
  if (save) {
    try { localStorage.setItem('cinder.shellHue', String(shellHue)); } catch (_) {}
  }
}
settingsOpen.addEventListener('click', () => settingsModal.classList.remove('hidden'));
settingsClose.addEventListener('click', () => settingsModal.classList.add('hidden'));
settingsModal.addEventListener('click', (event) => {
  if (event.target === settingsModal) settingsModal.classList.add('hidden');
});
hueInput.addEventListener('input', () => applyShell(hueInput.value));
applyShell(shellHue, false);

async function uploadSubGhz(){
  const input = document.getElementById('sgFiles');
  const result = document.getElementById('sgResult');
  const files = input.files;
  if (!files || !files.length) {
    result.textContent = 'Choose a .sub, .raw/.iq or .zip first.';
    return;
  }
  const rate = document.getElementById('sgRate').value;
  const freq = document.getElementById('sgFreq').value;
  const counts = {imported:0, duplicate:0, failed:0};
  result.textContent = 'Uploading\u2026';
  for (const file of files) {
    try {
      const url = '/api/subghz/upload?name=' + encodeURIComponent(file.name) +
                  '&rate=' + encodeURIComponent(rate) +
                  '&freq=' + encodeURIComponent(freq);
      const response = await fetch(url, {
        method: 'POST', body: file,
        headers: {'Content-Type': 'application/octet-stream'}
      });
      if (response.status === 401) {
        showLock('Sign in to import files.');
        return;
      }
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        counts.failed += 1;
        result.textContent = body.error || ('HTTP ' + response.status);
        continue;
      }
      counts.imported += Number(body.imported || 0);
      counts.duplicate += Number(body.duplicate || 0);
      counts.failed += Number(body.failed || 0);
    } catch (_) {
      counts.failed += 1;
    }
  }
  result.textContent = counts.imported + ' new \u00b7 ' +
    counts.duplicate + ' dup \u00b7 ' + counts.failed + ' failed';
}
document.getElementById('sgUpload').addEventListener('click', uploadSubGhz);

const nrName = document.getElementById('nrWigleName');
const nrToken = document.getElementById('nrWigleToken');
const nrWdg = document.getElementById('nrWdgKey');
const nrStatus = document.getElementById('nrStatus');
const nrResult = document.getElementById('nrResult');
const nrLink = document.getElementById('nrLink');
const nrGpsSource = document.getElementById('nrGpsSource');
const nrGpsStatus = document.getElementById('nrGpsStatus');
const nrFiles = document.getElementById('nrFiles');
const nrTestResult = document.getElementById('nrTestResult');
const nrSelAll = document.getElementById('nrSelAll');
const nrUploadSel = document.getElementById('nrUploadSel');
const nrDeleteSel = document.getElementById('nrDeleteSel');
const nrSelected = new Set();
let nrFilesCache = [];

function nrUpdateSelButtons(){
  const selectable = nrFilesCache.filter(file => !file.active)
    .map(file => file.name);
  nrSelected.forEach(name => {
    if (!selectable.includes(name)) nrSelected.delete(name);
  });
  const count = nrSelected.size;
  if (nrUploadSel) {
    nrUploadSel.textContent = 'UPLOAD SELECTED (' + count + ')';
    nrUploadSel.disabled = count === 0;
  }
  if (nrDeleteSel) {
    nrDeleteSel.textContent = 'DELETE SELECTED (' + count + ')';
    nrDeleteSel.disabled = count === 0;
  }
  if (nrSelAll) {
    const all = selectable.length > 0 && selectable.every(name => nrSelected.has(name));
    nrSelAll.textContent = all ? 'CLEAR SELECTION' : 'SELECT ALL';
    nrSelAll.disabled = selectable.length === 0;
  }
}

async function nrRefresh(){
  try {
    const response = await fetch('/api/nightrider', {cache:'no-store',
      credentials:'same-origin'});
    if (response.status === 401) { showLock('Session expired. Sign in again.'); return; }
    if (!response.ok) return;
    const data = await response.json();
    const wigle = data.wigle || {};
    const wdg = data.wdgwars || {};
    const session = data.session || {};
    const upload = data.upload || {};
    if (nrName && document.activeElement !== nrName && !nrName.value) {
      nrName.value = wigle.name || '';
    }
    if (nrToken) {
      nrToken.placeholder = wigle.set ? 'saved — leave blank to keep' : 'WiGLE API token';
    }
    if (nrWdg) {
      nrWdg.placeholder = wdg.set ? 'saved — leave blank to keep' : '64 hex key';
    }
    if (nrGpsSource && document.activeElement !== nrGpsSource) {
      nrGpsSource.value = data.gps_source || 'auto';
    }
    if (nrGpsStatus) {
      const dongle = data.dongle || {};
      const devices = dongle.devices || [];
      nrGpsStatus.textContent = 'gpsd ' +
        (dongle.gpsd ? 'running' : 'stopped') + ' · cap ' +
        (dongle.cap ? 'present' : 'not detected') + ' · USB ' +
        (devices.length ? devices.join(', ') : 'none');
    }
    const bits = ['WiGLE ' + (wigle.set ? 'SET' : 'not set'),
                  'WDGWars ' + (wdg.set ? 'SET' : 'not set')];
    if (session.running) {
      bits.push('LIVE ' + (session.wifi || 0) + ' AP · ' +
                (session.ble || 0) + ' BLE · ' + (session.rows || 0) + ' rows');
    } else {
      bits.push('Nightrider stopped');
    }
    if (nrStatus) nrStatus.textContent = bits.join(' · ');
    renderFiles(data.files || []);
    if (nrResult) {
      if (upload.running) {
        let text = 'uploading ' + (upload.current || upload.file || 'latest');
        if (upload.total > 1) {
          text += ' (' + (upload.completed || 0) + '/' + upload.total + ')';
        }
        nrResult.textContent = text + ' to WiGLE + WDGWars…';
      } else if (upload.message) nrResult.textContent = upload.message;
    }
    if (nrLink) {
      nrLink.replaceChildren();
      const web = data.web || {};
      if (web.url) {
        const a = document.createElement('a');
        a.href = web.url; a.target = '_blank'; a.rel = 'noopener';
        a.textContent = 'Open Nightrider live dashboard';
        a.style.color = 'var(--accent)';
        nrLink.appendChild(a);
        if (web.gps_url) {
          nrLink.appendChild(document.createTextNode(' · '));
          const g = document.createElement('a');
          g.href = web.gps_url; g.target = '_blank'; g.rel = 'noopener';
          g.textContent = 'phone GPS page';
          g.style.color = 'var(--accent)';
          nrLink.appendChild(g);
        }
      } else {
        nrLink.textContent = 'Start Nightrider on the device (s) to enable the live dashboard and phone GPS.';
      }
    }
  } catch (_) {}
}

async function nrSave(){
  const payload = {
    name: nrName ? nrName.value.trim() : '',
    token: nrToken ? nrToken.value.trim() : '',
    wdgwars_key: nrWdg ? nrWdg.value.trim() : ''
  };
  if (!payload.name && !payload.token && !payload.wdgwars_key) {
    flash('enter a key first', true); return;
  }
  try {
    const response = await post('/api/nightrider/keys', payload);
    if (!response) return;
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) {
      flash(data.error || data.message || 'save failed', true); return;
    }
    if (nrToken) nrToken.value = '';
    if (nrWdg) nrWdg.value = '';
    flash('Nightrider keys saved');
    nrRefresh();
  } catch (_) { flash('link down', true); }
}

function nrSize(bytes){
  const n = Number(bytes || 0);
  if (n >= 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + ' MB';
  if (n >= 1024) return (n / 1024).toFixed(1) + ' KB';
  return n + ' B';
}

function renderFiles(files){
  if (!nrFiles) return;
  nrFilesCache = Array.isArray(files) ? files.slice() : [];
  nrUpdateSelButtons();
  nrFiles.replaceChildren();
  if (!nrFilesCache.length) {
    const p = document.createElement('p');
    p.className = 'note';
    p.textContent = 'No wardrive CSV files yet.';
    nrFiles.appendChild(p);
    return;
  }
  for (const file of nrFilesCache) {
    const item = document.createElement('div');
    item.className = 'fileitem';
    const sel = document.createElement('input');
    sel.type = 'checkbox';
    sel.className = 'filesel';
    sel.checked = nrSelected.has(file.name);
    sel.disabled = !!file.active;
    sel.title = file.active ? 'Stop Nightrider first' : 'Select for batch action';
    sel.addEventListener('change', () => {
      if (sel.checked) nrSelected.add(file.name);
      else nrSelected.delete(file.name);
      nrUpdateSelButtons();
    });
    const name = document.createElement('div');
    name.className = 'name';
    name.textContent = file.name + (file.active ? ' (recording)' : '');
    const meta = document.createElement('div');
    meta.className = 'meta';
    const upState = file.upload || {};
    const bits = [nrSize(file.size)];
    bits.push('WiGLE ' + (upState.wigle_ok ? 'OK' : upState.wigle_attempted ? 'FAIL' : '-'));
    bits.push('WDGWars ' + (upState.wdg_ok ? 'OK' : upState.wdg_attempted ? 'FAIL' : '-'));
    if (upState.queued) bits.push('queued');
    if (upState.complete) bits.push('uploaded');
    meta.textContent = bits.join(' · ');
    const actions = document.createElement('div');
    actions.className = 'actions';
    const up = document.createElement('button');
    up.className = 'act'; up.type = 'button'; up.textContent = 'UP';
    up.disabled = !!file.active;
    up.title = file.active ? 'Stop Nightrider first' : 'Upload to WiGLE + WDGWars';
    up.addEventListener('click', () => nrUploadFile(file.name));
    const del = document.createElement('button');
    del.className = 'act danger'; del.type = 'button'; del.textContent = 'DEL';
    del.disabled = !!file.active;
    del.title = file.active ? 'Stop Nightrider first' : 'Delete this wardrive';
    del.addEventListener('click', () => nrDeleteFile(file.name));
    actions.appendChild(up); actions.appendChild(del);
    item.appendChild(sel); item.appendChild(name); item.appendChild(meta);
    item.appendChild(actions);
    nrFiles.appendChild(item);
  }
  nrUpdateSelButtons();
}

async function nrUploadFile(fileName){
  if (!confirm('Upload ' + fileName + ' to WiGLE and WDGWars?')) return;
  try {
    const response = await post('/api/nightrider/upload', {file:fileName});
    if (!response) return;
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) {
      flash(data.error || data.message || 'upload failed', true); return;
    }
    flash('upload started: ' + fileName);
    nrRefresh();
  } catch (_) { flash('link down', true); }
}

async function nrDeleteFile(fileName){
  if (!confirm('Delete ' + fileName + '? This cannot be undone.')) return;
  try {
    const response = await post('/api/nightrider/delete', {file:fileName});
    if (!response) return;
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) {
      flash(data.error || data.message || 'delete failed', true); return;
    }
    flash('deleted ' + fileName);
    nrRefresh();
  } catch (_) { flash('link down', true); }
}

async function nrUploadSelected(){
  const names = [...nrSelected];
  if (!names.length) { flash('select files first', true); return; }
  if (!confirm('Upload ' + names.length + ' selected wardrive file' +
               (names.length === 1 ? '' : 's') + ' to WiGLE and WDGWars?')) return;
  try {
    const response = await post('/api/nightrider/upload', {files: names});
    if (!response) return;
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) {
      flash(data.error || data.message || 'upload failed', true); return;
    }
    flash(data.message || ('upload started: ' + names.length + ' files'));
    nrRefresh();
  } catch (_) { flash('link down', true); }
}

async function nrDeleteSelected(){
  const names = [...nrSelected];
  if (!names.length) { flash('select files first', true); return; }
  if (!confirm('Delete ' + names.length + ' selected wardrive file' +
               (names.length === 1 ? '' : 's') +
               '? This cannot be undone.')) return;
  try {
    const response = await post('/api/nightrider/delete', {files: names});
    if (!response) return;
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) {
      flash(data.error || data.message || 'delete failed', true); return;
    }
    names.forEach(name => nrSelected.delete(name));
    flash(data.message || 'deleted selected');
    nrRefresh();
  } catch (_) { flash('link down', true); }
}

function nrToggleSelectAll(){
  const selectable = nrFilesCache.filter(file => !file.active).map(file => file.name);
  const all = selectable.length > 0 && selectable.every(name => nrSelected.has(name));
  nrSelected.clear();
  if (!all) selectable.forEach(name => nrSelected.add(name));
  renderFiles(nrFilesCache);
}

async function nrTestKey(service){
  if (nrTestResult) nrTestResult.textContent = 'testing ' + service + ' key…';
  try {
    const response = await post('/api/nightrider/test-keys', {service: service});
    if (!response) return;
    const data = await response.json().catch(() => ({}));
    const ok = response.ok && data.ok;
    const message = data.message || (ok ? 'key valid' : 'key check failed');
    if (nrTestResult) nrTestResult.textContent = message;
    flash(message, !ok);
  } catch (_) {
    if (nrTestResult) nrTestResult.textContent = 'link down';
    flash('link down', true);
  }
}

async function nrGpsSave(){
  try {
    const response = await post('/api/nightrider/gps',
      {source: nrGpsSource ? nrGpsSource.value : 'auto'});
    if (!response) return;
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) {
      flash(data.error || data.message || 'GPS source failed', true); return;
    }
    flash(data.message || 'GPS source saved');
    nrRefresh();
  } catch (_) { flash('link down', true); }
}

async function nrGpsStart(){
  try {
    const response = await post('/api/nightrider/gps/start', {});
    if (!response) return;
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) {
      flash(data.error || data.message || 'dongle start failed', true); return;
    }
    flash(data.message || 'gpsd started');
    nrRefresh();
  } catch (_) { flash('link down', true); }
}

async function nrUpload(){
  if (!confirm('Upload the latest Nightrider CSV to WiGLE and WDGWars?')) return;
  try {
    const response = await post('/api/nightrider/upload', {});
    if (!response) return;
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) {
      flash(data.error || data.message || 'upload failed', true); return;
    }
    flash('upload started');
    nrRefresh();
  } catch (_) { flash('link down', true); }
}

if (document.getElementById('nrSave')) {
  document.getElementById('nrSave').addEventListener('click', nrSave);
}
if (document.getElementById('nrUpload')) {
  document.getElementById('nrUpload').addEventListener('click', nrUpload);
}
if (document.getElementById('nrGpsSave')) {
  document.getElementById('nrGpsSave').addEventListener('click', nrGpsSave);
}
if (document.getElementById('nrGpsStart')) {
  document.getElementById('nrGpsStart').addEventListener('click', nrGpsStart);
}
if (nrUploadSel) nrUploadSel.addEventListener('click', nrUploadSelected);
if (nrDeleteSel) nrDeleteSel.addEventListener('click', nrDeleteSelected);
if (nrSelAll) nrSelAll.addEventListener('click', nrToggleSelectAll);
if (document.getElementById('nrTestWigle')) {
  document.getElementById('nrTestWigle').addEventListener(
    'click', () => nrTestKey('wigle'));
}
if (document.getElementById('nrTestWdg')) {
  document.getElementById('nrTestWdg').addEventListener(
    'click', () => nrTestKey('wdgwars'));
}

const wsAuto = document.getElementById('wsAutoUpload');
const wsRetention = document.getElementById('wsRetention');
const wsCap = document.getElementById('wsCap');
const wsPrivacy = document.getElementById('wsPrivacy');
const wsHostnames = document.getElementById('wsHostnames');
const wsMotion = document.getElementById('wsMotion');
const wsClock = document.getElementById('wsClock');
const wsResult = document.getElementById('wsResult');

async function loadWebSettings(){
  try {
    const response = await fetch('/api/settings', {cache:'no-store',
      credentials:'same-origin'});
    if (!response.ok) return;
    const s = await response.json();
    if (wsAuto) wsAuto.checked = !!s.wardrive_auto_upload;
    if (wsRetention) wsRetention.value = Number(s.wardrive_retention_days || 0);
    if (wsCap) wsCap.value = Number(s.wardrive_storage_cap_mb || 0);
    if (wsPrivacy) wsPrivacy.checked = !!s.privacy_blur;
    if (wsHostnames) wsHostnames.checked = !!s.privacy_hostnames;
    if (wsMotion) wsMotion.checked = !!s.reduced_motion;
    if (wsClock) wsClock.checked = !!s.show_clock;
  } catch (_) {}
}

async function saveWebSettings(){
  if (!wsResult) return;
  const payload = {
    wardrive_auto_upload: wsAuto ? wsAuto.checked : false,
    wardrive_retention_days: wsRetention ? Number(wsRetention.value || 0) : 0,
    wardrive_storage_cap_mb: wsCap ? Number(wsCap.value || 0) : 0,
    privacy_blur: wsPrivacy ? wsPrivacy.checked : false,
    privacy_hostnames: wsHostnames ? wsHostnames.checked : true,
    reduced_motion: wsMotion ? wsMotion.checked : false,
    show_clock: wsClock ? wsClock.checked : true
  };
  try {
    const response = await post('/api/settings', payload);
    if (!response) return;
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) {
      wsResult.textContent = data.error || data.message || 'save failed';
      flash(wsResult.textContent, true); return;
    }
    wsResult.textContent = data.message || 'settings saved';
    flash(wsResult.textContent);
    nrRefresh();
  } catch (_) { flash('link down', true); }
}
if (document.getElementById('wsSave')) {
  document.getElementById('wsSave').addEventListener('click', saveWebSettings);
}
const wsImport = document.getElementById('wsImport');
if (wsImport) {
  wsImport.addEventListener('change', async () => {
    const file = wsImport.files && wsImport.files[0];
    if (!file) return;
    try {
      const buf = await file.arrayBuffer();
      const response = await fetch('/api/backup/import', {method:'POST',
        credentials:'same-origin', headers:{'Content-Type':'application/octet-stream'},
        body: buf});
      const data = await response.json().catch(() => ({}));
      if (wsResult) wsResult.textContent = data.message || data.error || 'import done';
      flash(data.message || data.error || 'import done', !response.ok);
      loadWebSettings(); nrRefresh();
    } catch (_) { flash('link down', true); }
    wsImport.value = '';
  });
}
if (window.EventSource) {
  try {
    const events = new EventSource('/api/events');
    events.addEventListener('status', () => { nrRefresh(); mcRefresh(); });
  } catch (_) {}
}
if (navigator.serviceWorker) {
  navigator.serviceWorker.register('/sw.js').catch(() => {});
}
const mcSummary = document.getElementById('mcSummary');
const mcGps = document.getElementById('mcGps');
const mcAdapters = document.getElementById('mcAdapters');
const mcQueue = document.getElementById('mcQueue');
const mcHealth = document.getElementById('mcHealth');
const mcResult = document.getElementById('mcResult');

async function mcRefresh(){
  try {
    const response = await fetch('/api/mission', {cache:'no-store',
      credentials:'same-origin'});
    if (response.status === 401) { showLock('Session expired. Sign in again.'); return; }
    if (!response.ok) return;
    const data = await response.json();
    const gps = data.gps || {};
    const diag = gps.diagnostics || {};
    const devices = gps.devices || [];
    const dev = devices[0] || {};
    const nr = data.nightrider || {};
    const recon = data.recon || {};
    const pwn = data.pwnagotchi || {};
    const health = data.health || {};
    const queue = data.upload_queue || [];
    if (mcSummary) {
      const bits = [
        gps.fix ? 'GPS LOCK' : (devices.length ? 'GPS SEARCH' : 'NO GPS'),
        nr.running ? ('Nightrider ' + (nr.rows || 0) + ' rows') : 'Nightrider idle',
        recon.running ? 'Recon on' : 'Recon off',
        pwn.running ? 'Pwnagotchi armed' : 'Pwnagotchi off',
      ];
      mcSummary.textContent = bits.join(' · ');
    }
    if (mcGps) {
      let line = 'Source ' + (gps.source || 'auto') + ' · ';
      if (devices.length) {
        line += (dev.device || 'USB') + ' ' +
          (diag.driver || dev.by_id || '') + ' · ';
      }
      line += (diag.satellites || 0) + ' SAT · ' +
        (gps.antenna_label || 'antenna ?');
      if (gps.fix && diag.lat != null) {
        line += ' · ' + Number(diag.lat).toFixed(5) + ', ' +
          Number(diag.lon).toFixed(5);
      } else if (devices.length) {
        line += ' · searching ' + (gps.gpsd_uptime || 0) + 's';
      }
      mcGps.textContent = line;
    }
    if (mcAdapters) {
      const rows = data.adapters || [];
      const parts = rows.map(row => (row.name || '?') + ' ' +
        (row.type || '') + (row.monitor ? ' monitor' : '') +
        (row.default ? ' default' : ''));
      mcAdapters.textContent = 'Adapters: ' + (parts.join(' · ') || 'none');
    }
    if (mcQueue) {
      if (queue.length) {
        mcQueue.textContent = 'Upload queue: ' + queue.length + ' waiting' +
          (data.online ? ' (online)' : ' (offline)');
      } else {
        mcQueue.textContent = 'Upload queue: empty' +
          (data.last_upload ? ' · last ' + data.last_upload : '');
      }
    }
    if (mcHealth) {
      const disk = health.disk || {};
      mcHealth.textContent = 'Health: ' +
        (health.temp_c != null ? health.temp_c.toFixed(0) + 'C' : 'temp ?') +
        ' · ' + (health.battery != null ? health.battery + '%' : 'batt ?') +
        ' · ' + Math.round((disk.free || 0) / 1073741824) + 'GB free';
    }
  } catch (_) {}
}

async function mcAction(path, label){
  try {
    const response = await fetch(path, {method:'POST', credentials:'same-origin',
      headers:{'Content-Type':'application/json'}, body:'{}'});
    const data = await response.json();
    if (mcResult) mcResult.textContent =
      (data.ok ? '' : 'error: ') + (data.message || label);
  } catch (e) {
    if (mcResult) mcResult.textContent = 'request failed';
  }
  mcRefresh();
}

if (document.getElementById('mcGpsRestart')) {
  document.getElementById('mcGpsRestart').addEventListener('click',
    () => mcAction('/api/nightrider/gps/start', 'gps'));
}
if (document.getElementById('mcQueueRetry')) {
  document.getElementById('mcQueueRetry').addEventListener('click',
    () => mcAction('/api/upload-queue/retry', 'queue'));
}
if (document.getElementById('mcRefresh')) {
  document.getElementById('mcRefresh').addEventListener('click', mcRefresh);
}

function boot(){
  renderKeys();
  poll();
  nrRefresh();
  mcRefresh();
  startTimers();
}

function setLayer(name){
  layer = name;
  renderKeys();
}
document.getElementById('base').addEventListener('click', () => setLayer('base'));
document.getElementById('sym').addEventListener('click', () => setLayer('sym'));
document.getElementById('fn').addEventListener('click', () => setLayer('fn'));
document.getElementById('reload').addEventListener('click', () => {
  drawFrame(seq, true);
});
document.getElementById('panic').addEventListener('click', async () => {
  if (!confirm('Stop all running jobs and release the radio?')) return;
  try {
    const response = await fetch('/api/panic', {
      method: 'POST', credentials: 'same-origin'
    });
    if (response.status === 401) {
      showLock('Session expired. Sign in again.');
      return;
    }
    flash(response.ok ? 'panic stop sent' : 'panic failed', !response.ok);
  } catch (_) { flash('link down', true); }
});
document.getElementById('logout').addEventListener('click', async () => {
  try {
    await fetch('/api/logout', {method: 'POST', credentials: 'same-origin'});
  } catch (_) {}
  seq = -1;
  showLock('Signed out.');
});
document.getElementById('loginGo').addEventListener('click', submitPassword);
document.getElementById('passwordInput').addEventListener('keydown', (event) => {
  if (event.key === 'Enter') { event.preventDefault(); submitPassword(); }
});
boot();
</script>
</body>
</html>
"""
