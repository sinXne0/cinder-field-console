"""Native CardputerZero Store client for Cinder.

The Store UI is normally a browser window served by ZeroDesk.  Cinder can use
the same local API with a short-lived QR session and render the catalog on the
device's own 320x170 screen.
"""

from __future__ import annotations

import http.cookiejar
import json
import time
import urllib.error
import urllib.parse
import urllib.request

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

    def _login(self) -> None:
        url, _expires = zerodesk.new_qr(120)
        path = urllib.parse.urlparse(url).path
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar))
        try:
            with opener.open(BASE + path, timeout=15) as response:
                response.read()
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
            raw = response.read()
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
        if not package:
            job.log("!no package name")
            return 2
        code = stream_command(job, ["apt-get", "remove", "-y", package],
                              timeout=180)
        self.fetched = 0.0
        return code


CLIENT = Client()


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
