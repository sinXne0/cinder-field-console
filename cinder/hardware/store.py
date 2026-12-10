"""Native CardputerZero Store client for Cinder.

The Store UI is normally a browser window served by ZeroDesk.  Cinder can use
the same local API with a short-lived QR session and render the catalog on the
device's own 320x170 screen.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import http.cookiejar
import io
import re
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image

Image.MAX_IMAGE_PIXELS = 20_000_000
PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]*$")

from ..jobs import stream_command
from . import zerodesk

BASE = "http://127.0.0.1:8686"
CACHE_SECONDS = 90.0


class StoreError(RuntimeError):
    pass


def size_text(value) -> str:
    try:
        value = int(value)
    except (TypeError, ValueError):
        value = 0
    if value <= 0:
        return ""
    if value < 1024 * 1024:
        return f"{value / 1024:.0f} KiB"
    return f"{value / (1024 * 1024):.1f} MiB"


def normalize_apps(data) -> list[dict]:
    if not isinstance(data, dict):
        return []
    rows = data.get("apps")
    if not isinstance(rows, list):
        return []
    out = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        app = dict(row)
        app["title"] = str(app.get("title") or app.get("package") or "?")
        app["summary"] = str(app.get("summary") or "")
        app["package"] = str(app.get("package") or "")
        app["version"] = str(app.get("version") or "")
        app["installed"] = str(app.get("installed") or "")
        out.append(app)
    return out


def app_detail(app: dict) -> str:
    installed = app.get("installed") or ""
    bits = []
    if installed:
        bits.append(f"installed {installed}")
        if app.get("update"):
            bits.append("update")
    else:
        bits.append("not installed")
    size = size_text(app.get("size"))
    if size:
        bits.append(size)
    return " · ".join(bits)


class Client:
    def __init__(self):
        self.opener: urllib.request.OpenerDirector | None = None
        self.apps: list[dict] = []
        self.fetched = 0.0
        self._login_lock = threading.Lock()

    def _login(self) -> None:
        with self._login_lock:
            if self.opener is not None:
                return
            url, _expires = zerodesk.new_qr(120)
            path = urllib.parse.urlparse(url).path
            jar = http.cookiejar.CookieJar()
            opener = urllib.request.build_opener(
                urllib.request.HTTPCookieProcessor(jar))
            try:
                with opener.open(BASE + path, timeout=15) as response:
                    response.read(64 << 10)
            except (urllib.error.URLError, OSError) as exc:
                raise StoreError(f"ZeroDesk sign-in failed: {exc}") from exc
            self.opener = opener

    def _open(self, path: str, data: bytes | None = None,
              timeout: float = 120):
        for attempt in range(2):
            if self.opener is None:
                self._login()
            request = urllib.request.Request(
                BASE + path, data=data,
                headers={"Content-Type": "application/json"} if data else {})
            try:
                return self.opener.open(request, timeout=timeout)
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403) and attempt == 0:
                    self.opener = None
                    continue
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", "replace")[:160]
                except OSError:
                    pass
                raise StoreError(f"Store API {exc.code}: {detail or exc.reason}") from exc
            except (urllib.error.URLError, OSError) as exc:
                raise StoreError(f"Store API unavailable: {exc}") from exc
        raise StoreError("Store API authentication failed")

    def catalog(self, job=None, force: bool = False) -> list[dict]:
        if (not force and self.apps
                and time.monotonic() - self.fetched < CACHE_SECONDS):
            return self.apps
        if job:
            job.log("+ fetching CardputerZero Store catalog")
        query = "?refresh=1" if force else ""
        with self._open("/api/store/catalog" + query, timeout=120) as response:
            raw = response.read((16 << 20) + 1)
        if len(raw) > 16 << 20:
            raise StoreError("Store catalog is too large")
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError as exc:
            raise StoreError("Store catalog is not valid JSON") from exc
        apps = normalize_apps(data)
        if not apps:
            raise StoreError("Store catalog is empty")
        self.apps = apps
        self.fetched = time.monotonic()
        if job:
            job.log(f"+ {len(apps)} apps")
        return apps

    def install(self, job, app_id: str) -> int:
        body = json.dumps({"id": app_id, "password": ""}).encode("utf-8")
        with self._open("/api/store/install", data=body, timeout=1260) as response:
            for raw in response:
                line = raw.decode("utf-8", "replace").rstrip()
                if line:
                    job.log(line)
        self.fetched = 0.0
        return 0

    def uninstall(self, job, package: str) -> int:
        if not package or not PACKAGE_RE.match(package) or package.startswith("-"):
            job.log("!invalid package name")
            return 2
        code = stream_command(job, ["apt-get", "remove", "-y", "--", package],
                              timeout=180)
        self.fetched = 0.0
        return code

    def icon(self, url: str, size: int = 40) -> Image.Image | None:
        if not url:
            return None
        path = url if url.startswith("/") else "/api/store/asset?u=" + urllib.parse.quote(url, safe="")
        try:
            with self._open(path, timeout=30) as response:
                data = response.read(4 << 20)
            image = Image.open(io.BytesIO(data))
            if image.width * image.height > 20_000_000:
                return None
            image = image.convert("RGB")
        except (StoreError, OSError, ValueError, Image.DecompressionBombError):
            return None
        image.thumbnail((size, size), Image.LANCZOS)
        canvas = Image.new("RGB", (size, size), (0, 0, 0))
        canvas.paste(image, ((size - image.width) // 2,
                             (size - image.height) // 2))
        return canvas


CLIENT = Client()
ICON_DIR = Path("/var/lib/cinder/cache/store-icons")


class IconCache:
    """Fetch Store icons off the UI thread, one page at a time."""

    def __init__(self):
        self._mem: dict[str, Image.Image] = {}
        self._pending: set[str] = set()
        self._failed: dict[str, float] = {}
        self._lock = threading.Lock()
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)

    def get(self, app: dict, size: int = 40, notify=None):
        url = str(app.get("icon") or "")
        if not url:
            return None
        key = hashlib.sha1(f"{url}|{size}".encode()).hexdigest() + ".png"
        path = ICON_DIR / key
        with self._lock:
            if key in self._mem:
                return self._mem[key]
            if key in self._pending:
                return None
            if self._failed.get(key, 0.0) > time.monotonic():
                return None
            self._pending.add(key)
        if path.exists():
            try:
                image = Image.open(path).convert("RGB")
            except OSError:
                image = None
            if image is not None:
                with self._lock:
                    self._mem[key] = image
                    self._pending.discard(key)
                return image
            with self._lock:
                self._pending.discard(key)

        def work():
            image = None
            try:
                ICON_DIR.mkdir(parents=True, exist_ok=True)
                image = CLIENT.icon(url, size)
                if image is not None:
                    image.save(path)
            except OSError:
                image = None
            finally:
                with self._lock:
                    if image is not None:
                        self._mem[key] = image
                        self._failed.pop(key, None)
                    else:
                        self._failed[key] = time.monotonic() + 60.0
                    self._pending.discard(key)
                if image is not None and notify is not None:
                    try:
                        notify()
                    except Exception:
                        pass

        self._pool.submit(work)
        return None


ICONS = IconCache()


def sim_catalog() -> list[dict]:
    return [
        {"id": "sim-worldradio", "title": "WorldRadio", "package": "worldradioapp",
         "version": "1.1.0-rev1", "installed": "1.1.0-rev1", "size": 1506304,
         "summary": "Internet radio player for the CardputerZero.",
         "author": "kowloonet"},
        {"id": "sim-freedoom", "title": "Freedoom Zero", "package": "0freedoom",
         "version": "1.0.0", "installed": "", "size": 18 * 1024 * 1024,
         "summary": "Complete Doom shooter, 68 levels, no game files needed.",
         "author": "CardputerZero"},
        {"id": "sim-2048", "title": "2048", "package": "2048", "version": "1.0.0",
         "installed": "", "size": 512 * 1024,
         "summary": "Slide the tiles and reach 2048.", "author": "CardputerZero"},
    ]
