"""AFTERMATH: authenticated web surface mapper for authorized testing.

AFTERMATH picks up where ONSLAUGHT left off.  Given a target login URL and a
working credential, it logs in once through the discovered HTML form, keeps
the session cookie in a local HTTP opener, and performs a read-only,
same-origin breadth-first crawl of the authenticated area.

Forms are recorded but never submitted, risky links are skipped and nothing is
uploaded.  The resulting sitemap is written only to the local loot tree with
mode 0600; the password is never written to the sitemap or logs.
"""

from __future__ import annotations

import collections
import html.parser
import json
import os
import threading
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

from . import onslaught

MAX_PAGES = 80
HARD_MAX_PAGES = 200
MAX_DEPTH = 4
MAX_LINKS_PER_PAGE = 120
DEFAULT_DELAY = 0.12
MAX_BODY = 192 * 1024
UI_NODES = 48

SKIP_EXTENSIONS = {
    ".css", ".js", ".mjs", ".map", ".png", ".jpg", ".jpeg", ".gif", ".svg",
    ".ico", ".webp", ".woff", ".woff2", ".ttf", ".eot", ".mp3", ".mp4",
    ".webm", ".ogg", ".wav", ".pdf", ".zip", ".gz", ".tar", ".rar", ".7z",
    ".exe", ".bin", ".iso", ".apk", ".dmg", ".doc", ".docx", ".xls",
    ".xlsx", ".ppt", ".pptx",
}
LOGOUT_TOKENS = ("logout", "log-out", "signout", "sign-out")
RISK_TOKENS = (
    ("admin", "admin area"),
    ("/users", "user management"),
    ("/user/", "user management"),
    ("manage", "management"),
    ("roles", "roles"),
    ("role", "roles"),
    ("permission", "permissions"),
    ("setting", "settings"),
    ("config", "configuration"),
    ("backup", "backup"),
    ("upload", "upload"),
    ("debug", "debug"),
    ("console", "console"),
    ("shell", "shell"),
    ("exec", "execution"),
    ("sql", "database"),
    ("export", "data export"),
    ("import", "import"),
    ("password", "password"),
    ("secret", "secret"),
    ("token", "token"),
    ("/api/", "api endpoint"),
    ("delete", "delete action"),
    ("destroy", "delete action"),
    ("remove", "delete action"),
)
ACTION_TOKENS = (
    "delete", "remove", "destroy", "upload", "exec", "command", "config",
    "setting", "user", "admin", "role", "permission", "import", "export",
    "create", "update", "edit", "reset", "password",
)


class AftermathError(RuntimeError):
    pass


# -- configuration -----------------------------------------------------------


def config_path(paths) -> Path:
    return Path(paths.cache) / "aftermath.json"


def default_config() -> dict:
    return {"target": "", "username": "", "max_pages": MAX_PAGES}


def load_config(paths) -> dict:
    data = default_config()
    try:
        raw = json.loads(config_path(paths).read_text(encoding="utf-8"))
    except (OSError, ValueError, AttributeError):
        return data
    if not isinstance(raw, dict):
        return data
    target = raw.get("target")
    if isinstance(target, str):
        data["target"] = target.strip()[:500]
    username = raw.get("username")
    if isinstance(username, str):
        data["username"] = username.strip()[:120]
    max_pages = raw.get("max_pages")
    try:
        if max_pages is not None:
            data["max_pages"] = max(1, min(HARD_MAX_PAGES, int(max_pages)))
    except (TypeError, ValueError):
        pass
    return data


def save_config(paths, config: dict) -> bool:
    target = config_path(paths)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        try:
            pages = int(config.get("max_pages", MAX_PAGES))
        except (TypeError, ValueError):
            pages = MAX_PAGES
        clean = {
            "target": str(config.get("target") or "").strip()[:500],
            "username": str(config.get("username") or "").strip()[:120],
            "max_pages": max(1, min(HARD_MAX_PAGES, pages)),
        }
        tmp.write_text(json.dumps(clean, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, target)
        return True
    except (OSError, ValueError):
        return False


def result_dir(paths) -> Path:
    return Path(paths.data) / "loot" / "aftermath"


def latest_breach(paths) -> dict | None:
    """Return the newest ONSLAUGHT breach credential, or None."""
    folder = onslaught.result_dir(paths)
    try:
        files = sorted(
            folder.glob("breach-*.json"),
            key=lambda path: (path.stat().st_mtime, path.name),
            reverse=True)
    except OSError:
        return None
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        target = str(data.get("target") or "").strip()
        username = str(data.get("username") or "").strip()
        password = str(data.get("password") or "")
        if target and username and password:
            return {
                "target": target,
                "username": username,
                "password": password,
                "path": str(path),
                "form": str(data.get("form") or ""),
            }
    return None


# -- HTML extraction ---------------------------------------------------------


@dataclass
class _Form:
    action: str
    method: str
    fields: list[tuple[str, str]]
    has_password: bool = False
    has_file: bool = False

    def as_dict(self, page_url: str) -> dict:
        action_url = urllib.parse.urljoin(page_url, self.action or page_url)
        parsed = urllib.parse.urlsplit(action_url)
        action_path = parsed.path or "/"
        tokens = f"{action_path} {self.action}".lower()
        action_risky = any(token in tokens for token in ACTION_TOKENS)
        risky = bool(self.has_password or self.has_file or action_risky)
        return {
            "action": action_url,
            "action_path": action_path,
            "method": self.method,
            "fields": [name for name, _kind in self.fields if name][:24],
            "password": self.has_password,
            "file": self.has_file,
            "risky": risky,
            "external": parsed.netloc.lower() != urllib.parse.urlsplit(
                page_url).netloc.lower(),
        }


class _PageParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.links: list[tuple[str, str]] = []
        self.forms: list[_Form] = []
        self._in_title = False
        self._link: list | None = None
        self._form: _Form | None = None

    def handle_starttag(self, tag, attrs):
        data = {str(key).lower(): ("" if value is None else str(value))
                for key, value in attrs}
        tag = str(tag).lower()
        if tag == "title":
            self._in_title = True
        elif tag == "a":
            href = (data.get("href") or "").strip()
            if href:
                self._link = [href, []]
        elif tag == "form":
            self._finish_form()
            self._form = _Form(
                action=(data.get("action") or "").strip(),
                method=(data.get("method") or "GET").upper(),
                fields=[],
            )
            self._form.method = (self._form.method
                                 if self._form.method in ("GET", "POST")
                                 else "POST")
        elif tag in ("input", "textarea", "select", "button") and self._form is not None:
            typ = (data.get("type") or ("text" if tag != "button" else "submit")).lower()
            name = (data.get("name") or "").strip()
            self._form.fields.append((name, typ))
            if typ == "password":
                self._form.has_password = True
            elif typ == "file":
                self._form.has_file = True

    def handle_endtag(self, tag):
        tag = str(tag).lower()
        if tag == "title":
            self._in_title = False
        elif tag == "a" and self._link is not None:
            text = " ".join("".join(self._link[1]).split())[:80]
            self.links.append((self._link[0], text))
            self._link = None
        elif tag == "form":
            self._finish_form()

    def handle_data(self, data):
        if self._in_title:
            self.title += str(data)
        if self._link is not None:
            self._link[1].append(str(data))

    def close(self):
        self._finish_form()
        super().close()

    def _finish_form(self):
        form, self._form = self._form, None
        if form is not None:
            self.forms.append(form)


def parse_page(html_text: str) -> tuple[str, list[tuple[str, str]], list[_Form]]:
    parser = _PageParser()
    try:
        parser.feed(str(html_text or ""))
        parser.close()
    except Exception:
        return "", [], []
    title = " ".join(str(parser.title).split())[:100]
    return title, parser.links, parser.forms


# -- URL helpers -------------------------------------------------------------


def _host(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url).netloc or "").lower()
    except ValueError:
        return ""


def _canonical(url: str) -> str:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    path = parts.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    return urllib.parse.urlunsplit((scheme, netloc, path, parts.query, ""))


def _display_path(url: str) -> str:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return path


def _skipped_link(url: str, origin_host: str) -> bool:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return True
    if parts.scheme.lower() not in ("http", "https"):
        return True
    if (parts.netloc or "").lower() != origin_host:
        return True
    path = (parts.path or "/").lower()
    if any(token in path for token in LOGOUT_TOKENS):
        return True
    suffix = Path(path).suffix.lower()
    return suffix in SKIP_EXTENSIONS


def _classify_page(url: str, title: str, forms: list[dict]) -> tuple[bool, list[str]]:
    flags: list[str] = []
    path = _display_path(url).lower()
    title_l = title.lower()
    for token, label in RISK_TOKENS:
        if token in path or token in title_l:
            if label not in flags:
                flags.append(label)
    for form in forms:
        if form["password"] and "password form" not in flags:
            flags.append("password form")
        if form["file"] and "file upload" not in flags:
            flags.append("file upload")
        if form["risky"]:
            label = f"form {form['method']} {form['action_path']}"
            if label not in flags:
                flags.append(label)
    risky = bool(flags)
    return risky, flags


# -- session -----------------------------------------------------------------


class AftermathSession:
    """One authenticated, read-only web mapping session with live telemetry."""

    def __init__(self, paths, target: str = "", username: str = "",
                 password: str = "", max_pages: int = MAX_PAGES,
                 delay: float = DEFAULT_DELAY, timeout: float = 8.0,
                 max_depth: int = MAX_DEPTH, log=None, opener_factory=None):
        self.paths = paths
        self.target = str(target or "").strip()
        self.username = str(username or "").strip()
        self.password = str(password or "")
        self.max_pages = max(1, min(HARD_MAX_PAGES, int(max_pages)))
        self.delay = max(0.0, min(5.0, float(delay)))
        self.timeout = max(1.5, min(30.0, float(timeout)))
        self.max_depth = max(0, min(8, int(max_depth)))
        self.log = log
        self._opener_factory = opener_factory or onslaught._build_opener
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._reset()

    def _reset(self) -> None:
        with getattr(self, "_lock", threading.RLock()):
            self.state = "idle"
            self.stage = "ready"
            self.error = ""
            self.running = False
            self.target = self.target
            self.start_url = ""
            self.current_url = ""
            self.current_path = ""
            self.current_title = ""
            self.current_status = 0
            self.current_size = 0
            self.current_flags: list[str] = []
            self.nodes: list[dict] = []
            self.forms_total = 0
            self.risky_total = 0
            self.links_total = 0
            self.queue_size = 0
            self.result_path = ""
            self.started_at = 0.0
            self.finished_at = 0.0
            self.recent_times: collections.deque[float] = collections.deque(maxlen=60)
            self.logs: collections.deque[str] = collections.deque(maxlen=60)

    def _event(self, message: str, **fields) -> None:
        if self.log is None:
            return
        try:
            self.log.event("aftermath", message, **fields)
        except Exception:
            pass

    def _log(self, line: str) -> None:
        with self._lock:
            self.logs.append(str(line))

    def start(self) -> tuple[bool, str]:
        with self._lock:
            if self.running:
                return False, "aftermath is already running"
        try:
            target = onslaught.normalize_target(self.target)
        except onslaught.OnslaughtError as exc:
            return False, str(exc)
        username = self.username.strip()
        if not username:
            return False, "enter a username"
        if not self.password:
            return False, "enter the account password"
        self.target = target
        self.username = username
        self._reset()
        self._stop.clear()
        with self._lock:
            self.target = target
            self.running = True
            self.state = "running"
            self.stage = "authenticating"
            self.started_at = time.monotonic()
            self._log(f"$ aftermath {onslaught.target_host(target)} as {username} "
                      f"(cap {self.max_pages} pages)")
        self._event("start", target=onslaught.target_host(target),
                    username=username, max_pages=self.max_pages)
        self._thread = threading.Thread(
            target=self._run, args=(target, username, self.password),
            name="cinder-aftermath", daemon=True)
        self._thread.start()
        return True, f"mapping as {username} · cap {self.max_pages} pages"

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            if self.running:
                self.stage = "aborting"

    def _run(self, target: str, username: str, password: str) -> None:
        state = "done"
        error = ""
        result_path = ""
        try:
            opener = self._opener_factory()
            self._log("+ opening session and discovering login form")
            form, page, _body = onslaught.discover_login_form(
                opener, target, timeout=self.timeout)
            if self._stop.is_set():
                state = "cancelled"
                with self._lock:
                    self.state = "cancelled"
                    self.stage = "aborted"
                    self._log("! mapping aborted by operator")
                return
            with self._lock:
                self._log(f"+ login form {form.method} {form.action_url}")
                self.stage = "authenticating"
            response = onslaught._submit(
                opener, form, username, password, timeout=self.timeout)
            if self._stop.is_set():
                state = "cancelled"
                with self._lock:
                    self.state = "cancelled"
                    self.stage = "aborted"
                    self._log("! mapping aborted by operator")
                return
            if response.status == 429:
                raise AftermathError(
                    "target rate-limited the map (HTTP 429); aborted")
            if response.status in (401, 403):
                raise AftermathError(
                    f"authentication failed (HTTP {response.status})")
            if response.status >= 500:
                raise AftermathError(
                    f"target returned HTTP {response.status} during login")
            if onslaught.parse_login_form(response.body,
                                          response.final_url) is not None:
                login_paths = {
                    onslaught._url_path(form.page_url),
                    onslaught._url_path(form.action_url),
                }
                if response.path in login_paths:
                    raise AftermathError(
                        "authentication failed: login form returned")
            origin_host = _host(target)
            start_url = response.final_url or form.page_url or target
            if _host(start_url) != origin_host:
                start_url = target
            start_url = _canonical(start_url)
            with self._lock:
                self.start_url = start_url
                self.stage = "mapping"
                self._log(f"+ authenticated · starting at {_display_path(start_url)}")

            visited: set[str] = {start_url}
            queue: collections.deque[tuple[str, int, int]] = collections.deque(
                [(start_url, 0, -1)])
            indexed: list[dict] = []
            consecutive_errors = 0
            while queue:
                if self._stop.is_set():
                    state = "cancelled"
                    break
                if len(indexed) >= self.max_pages:
                    break
                url, depth, parent = queue.popleft()
                if len(indexed) > 0 and self.delay > 0:
                    if self._stop.wait(self.delay):
                        state = "cancelled"
                        break
                parent_index = parent if 0 <= parent < len(indexed) else -1
                try:
                    status, final_url, body = onslaught._request(
                        opener, url, timeout=self.timeout)
                except onslaught.OnslaughtError as exc:
                    consecutive_errors += 1
                    self._add_failure(indexed, url, depth, parent_index, str(exc))
                    if consecutive_errors >= 3:
                        raise AftermathError(
                            f"target unreachable after 3 pages: {exc}") from exc
                    continue
                consecutive_errors = 0
                if status == 429:
                    raise AftermathError(
                        "target rate-limited the map (HTTP 429); aborted")
                node_index = len(indexed)
                title = ""
                links: list[tuple[str, str]] = []
                form_dicts: list[dict] = []
                same_origin_redirect = _host(final_url) == origin_host
                if status < 400 and same_origin_redirect:
                    title, raw_links, raw_forms = parse_page(body[:MAX_BODY])
                    form_dicts = [raw.as_dict(final_url) for raw in raw_forms]
                    links = raw_links
                risky, flags = _classify_page(final_url, title, form_dicts)
                node = {
                    "url": final_url,
                    "canonical": _canonical(final_url),
                    "path": _display_path(final_url),
                    "depth": depth,
                    "parent": parent_index,
                    "status": int(status),
                    "title": title or "(untitled)",
                    "size": len(body.encode("utf-8", "replace")),
                    "risky": risky,
                    "flags": flags,
                    "forms": form_dicts,
                    "links": len(links),
                    "error": "" if same_origin_redirect else "redirected off-host",
                }
                indexed.append(node)
                now = time.monotonic()
                with self._lock:
                    self.nodes = indexed
                    self.current_url = final_url
                    self.current_path = node["path"]
                    self.current_title = node["title"]
                    self.current_status = int(status)
                    self.current_size = node["size"]
                    self.current_flags = list(flags)
                    self.forms_total = sum(len(row["forms"]) for row in indexed)
                    self.risky_total = sum(1 for row in indexed if row["risky"])
                    self.recent_times.append(now)
                    self._log(f"+ {status} {node['path']}"
                              + (" !" if risky else ""))
                if (status < 400 and same_origin_redirect
                        and depth < self.max_depth):
                    added = 0
                    for href, _text in links:
                        if added >= MAX_LINKS_PER_PAGE:
                            break
                        absolute = urllib.parse.urljoin(final_url, href)
                        if _skipped_link(absolute, origin_host):
                            continue
                        clean = _canonical(absolute)
                        if clean in visited:
                            continue
                        visited.add(clean)
                        self.links_total += 1
                        queue.append((clean, depth + 1, node_index))
                        added += 1
                with self._lock:
                    self.queue_size = len(queue)
            if state == "cancelled":
                with self._lock:
                    self.state = "cancelled"
                    self.stage = "aborted"
                    self._log("! mapping aborted by operator")
            else:
                with self._lock:
                    self.state = "done"
                    self.stage = "done"
                    self._log(f"+ surface mapped · {len(indexed)} pages · "
                              f"{self.risky_total} risky")
            if indexed:
                result_path = self._save_result(
                    target, start_url, username, indexed,
                    time.monotonic() - self.started_at, state)
                with self._lock:
                    self.result_path = result_path
        except AftermathError as exc:
            state = "failed"
            error = str(exc)
            with self._lock:
                self.state = "failed"
                self.stage = "fault"
                self.error = error
                self._log("!" + error)
        except Exception as exc:
            state = "failed"
            error = f"{type(exc).__name__}: {exc}"
            with self._lock:
                self.state = "failed"
                self.stage = "fault"
                self.error = error
                self._log("!" + error)
        finally:
            with self._lock:
                self.running = False
                self.finished_at = time.monotonic()
                self.queue_size = 0
                if self.state == "running":
                    self.state = state
                pages = len(self.nodes)
                risky = self.risky_total
            self._event("finish", target=onslaught.target_host(target),
                        state=state, ok=state == "done", pages=pages,
                        risky=risky, error=error[:120])

    def _add_failure(self, indexed: list[dict], url: str, depth: int,
                     parent: int, message: str) -> None:
        node = {
            "url": url, "canonical": _canonical(url), "path": _display_path(url),
            "depth": depth, "parent": parent, "status": 0,
            "title": "unreachable", "size": 0, "risky": False, "flags": [],
            "forms": [], "links": 0, "error": message[:120],
        }
        indexed.append(node)
        with self._lock:
            self.nodes = indexed
            self.current_url = url
            self.current_path = node["path"]
            self.current_title = node["title"]
            self.current_status = 0
            self.current_size = 0
            self.current_flags = []
            self._log("!" + node["path"] + " · " + message[:60])

    def _save_result(self, target: str, start_url: str, username: str,
                     indexed: list[dict], elapsed: float, state: str) -> str:
        root = result_dir(self.paths)
        try:
            root.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                os.chmod(root, 0o700)
            except OSError:
                pass
            stamp = time.strftime("%Y%m%d-%H%M%S")
            path = root / f"sitemap-{stamp}.json"
            suffix = 1
            while path.exists():
                suffix += 1
                path = root / f"sitemap-{stamp}-{suffix}.json"
            payload = {
                "target": target,
                "start_url": start_url,
                "username": username,
                "state": state,
                "pages_count": len(indexed),
                "forms_count": sum(len(row["forms"]) for row in indexed),
                "risky_count": sum(1 for row in indexed if row["risky"]),
                "elapsed": round(elapsed, 2),
                "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "pages": indexed,
            }
            path.write_text(json.dumps(payload, indent=2) + "\n",
                            encoding="utf-8")
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            return str(path)
        except OSError:
            return ""

    def snapshot(self) -> dict:
        now = time.monotonic()
        with self._lock:
            started = self.started_at or now
            elapsed = ((self.finished_at or now) - started) if started else 0.0
            if not self.running and not self.finished_at and not self.started_at:
                elapsed = 0.0
            pages = len(self.nodes)
            progress = ((pages / self.max_pages) if self.max_pages else 0.0)
            if self.state == "done":
                progress = 1.0
            return {
                "state": self.state,
                "running": self.running,
                "stage": self.stage,
                "error": self.error,
                "target": self.target,
                "target_host": onslaught.target_host(self.target),
                "username": self.username,
                "start_url": self.start_url,
                "max_pages": self.max_pages,
                "pages": pages,
                "forms": self.forms_total,
                "risky": self.risky_total,
                "links": self.links_total,
                "queue": self.queue_size,
                "current_url": self.current_url,
                "current_path": self.current_path,
                "current_title": self.current_title,
                "current_status": self.current_status,
                "current_size": self.current_size,
                "current_flags": list(self.current_flags),
                "nodes": [dict(node) for node in self.nodes[:UI_NODES]],
                "result_path": self.result_path,
                "progress": max(0.0, min(1.0, progress)),
                "elapsed": max(0.0, elapsed),
                "rate": (pages / elapsed) if elapsed > 0.05 else 0.0,
                "recent_times": list(self.recent_times),
                "logs": list(self.logs)[-8:],
            }


def idle_status() -> dict:
    return {
        "state": "idle", "running": False, "stage": "ready", "error": "",
        "target": "", "target_host": "", "username": "", "start_url": "",
        "max_pages": MAX_PAGES, "pages": 0, "forms": 0, "risky": 0,
        "links": 0, "queue": 0, "current_url": "", "current_path": "",
        "current_title": "", "current_status": 0, "current_size": 0,
        "current_flags": [], "nodes": [], "result_path": "", "progress": 0.0,
        "elapsed": 0.0, "rate": 0.0, "recent_times": [], "logs": [],
    }
