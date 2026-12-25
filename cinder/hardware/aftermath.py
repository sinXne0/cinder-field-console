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
import re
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
MAX_JS_FILES = 10
MAX_JS_BYTES = 512 * 1024
MAX_API_ENDPOINTS = 250
MAX_GRAPHQL_PROBES = 4
GRAPHQL_PROBE_QUERY = (
    "{__schema{queryType{name fields{name args{name}}} "
    "mutationType{name fields{name args{name}}} types{name kind}}}"
)
API_DOC_TOKENS = ("openapi", "swagger", "api-docs", "swagger.json",
                  "openapi.json", "swagger.yaml", "openapi.yaml")
ENDPOINT_PREFIXES = ("/api", "/v1", "/v2", "/v3", "/rest", "/graphql",
                     "/graphql", "/auth", "/oauth", "/ws", "/socket",
                     "/admin", "/internal", "/openapi", "/swagger")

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
        self.scripts: list[str] = []
        self.inline_scripts: list[str] = []
        self._in_title = False
        self._in_script = False
        self._script_buf: list[str] = []
        self._link: list | None = None
        self._form: _Form | None = None

    def handle_starttag(self, tag, attrs):
        data = {str(key).lower(): ("" if value is None else str(value))
                for key, value in attrs}
        tag = str(tag).lower()
        if tag == "title":
            self._in_title = True
        elif tag == "script":
            src = (data.get("src") or "").strip()
            if src:
                self.scripts.append(src)
                self._in_script = False
            else:
                self._in_script = True
                self._script_buf = []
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
        elif tag == "script" and self._in_script:
            self._flush_script()
        elif tag == "a" and self._link is not None:
            text = " ".join("".join(self._link[1]).split())[:80]
            self.links.append((self._link[0], text))
            self._link = None
        elif tag == "form":
            self._finish_form()

    def handle_data(self, data):
        if self._in_title:
            self.title += str(data)
        if self._in_script:
            self._script_buf.append(str(data))
        if self._link is not None:
            self._link[1].append(str(data))

    def close(self):
        self._flush_script()
        self._finish_form()
        super().close()

    def _flush_script(self):
        if not self._in_script:
            return
        self._in_script = False
        text = "".join(self._script_buf).strip()
        self._script_buf = []
        if text:
            self.inline_scripts.append(text[:MAX_JS_BYTES])

    def _finish_form(self):
        form, self._form = self._form, None
        if form is not None:
            self.forms.append(form)


def parse_page_extended(html_text: str):
    parser = _PageParser()
    try:
        parser.feed(str(html_text or ""))
        parser.close()
    except Exception:
        return "", [], [], [], []
    title = " ".join(str(parser.title).split())[:100]
    return (title, parser.links, parser.forms, parser.scripts,
            parser.inline_scripts)


def parse_page(html_text: str) -> tuple[str, list[tuple[str, str]], list[_Form]]:
    title, links, forms, _scripts, _inline = parse_page_extended(html_text)
    return title, links, forms


def _endpoint_path(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if text.startswith(("http://", "https://")):
        try:
            text = urllib.parse.urlsplit(text).path or ""
        except ValueError:
            return ""
    elif not text.startswith("/"):
        if text.startswith(("api/", "v1/", "v2/", "v3/", "rest/")):
            text = "/" + text
        else:
            return ""
    text = text.split("?", 1)[0].split("#", 1)[0]
    if not text.startswith("/") or text.startswith("//"):
        return ""
    if len(text) > 180 or not re_full_path(text):
        return ""
    if len(text) > 1 and text.endswith("/"):
        text = text.rstrip("/")
    if not text or text == "/":
        return ""
    lower = text.lower()
    if any(lower.endswith(suffix) for suffix in SKIP_EXTENSIONS):
        return ""
    return text


def re_full_path(text: str) -> bool:
    return all(ch.isalnum() or ch in "/._~{}:-" for ch in text)


def classify_endpoint(path: str) -> str:
    lower = str(path or "").lower()
    if "graphql" in lower:
        return "graphql"
    if any(token in lower for token in API_DOC_TOKENS):
        return "openapi"
    if "/ws" == lower or "/socket" in lower:
        return "websocket"
    return "endpoint"


def extract_js_endpoints(text: str, page_url: str = "",
                         origin_host: str = "") -> list[str]:
    """Extract quoted URL path candidates from a JavaScript bundle."""
    host = (origin_host or _host(page_url)).lower()
    candidates: list[str] = []
    seen: set[str] = set()
    for match in re.finditer(r"""["'`]([^"'`\r\n]{1,240})["'`]""",
                                           str(text or "")):
        raw = match.group(1)
        if not raw or any(token in raw for token in ("${", "<", ">", "\\")):
            continue
        if raw.startswith(("http://", "https://")):
            try:
                parsed = urllib.parse.urlsplit(raw)
            except ValueError:
                continue
            if (parsed.netloc or "").lower() != host:
                continue
            raw = parsed.path or ""
        elif not raw.startswith("/"):
            continue
        path = _endpoint_path(raw)
        if not path:
            continue
        lower = path.lower()
        if any(lower.startswith(token) for token in ENDPOINT_PREFIXES) or \
                path.count("/") >= 2:
            if path in seen:
                continue
            seen.add(path)
            candidates.append(path)
            if len(candidates) >= MAX_API_ENDPOINTS:
                break
    return candidates


def parse_openapi(text: str) -> dict | None:
    """Parse an OpenAPI/Swagger JSON or simple YAML document's paths."""
    body = str(text or "").strip()
    if not body:
        return None
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        data = None
    if isinstance(data, dict):
        version = data.get("openapi") or data.get("swagger")
        paths = data.get("paths")
        info = data.get("info") if isinstance(data.get("info"), dict) else {}
        if isinstance(paths, dict) and (version or info):
            rows = []
            for path, methods in paths.items():
                if not isinstance(path, str) or not path.startswith("/"):
                    continue
                verbs = []
                if isinstance(methods, dict):
                    verbs = [str(name).upper() for name in methods
                             if str(name).lower() in ("get", "post", "put",
                                                      "patch", "delete",
                                                      "head", "options")]
                rows.append({"path": path, "methods": verbs})
                if len(rows) >= MAX_API_ENDPOINTS:
                    break
            if rows:
                return {
                    "version": str(version or "swagger"),
                    "title": str(info.get("title") or ""),
                    "paths": rows,
                }
        return None
    if not ("openapi:" in body or "swagger:" in body or
            re.search(r"(?m)^paths:\s*$", body)):
        return None
    rows = []
    in_paths = False
    for line in body.splitlines():
        if re.match(r"^paths:\s*$", line):
            in_paths = True
            continue
        if in_paths:
            if line and not line.startswith((" ", "\t")):
                break
            match = re.match(r"^  (/[^:\s]+):\s*$", line)
            if match:
                rows.append({"path": match.group(1), "methods": []})
                if len(rows) >= MAX_API_ENDPOINTS:
                    break
    if not rows:
        return None
    version = "yaml"
    match = re.search(r"(?m)^(?:openapi|swagger):\s*(\S+)", body)
    if match:
        version = match.group(1).strip("'\"")
    title = ""
    match = re.search(r"(?m)^\s{2}title:\s*(.+)$", body)
    if match:
        title = match.group(1).strip("'\"")
    return {"version": version, "title": title, "paths": rows}


def parse_graphql_json(text: str) -> dict | None:
    """Recognise a GraphQL introspection/typename response."""
    try:
        data = json.loads(str(text or ""))
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    payload = data.get("data")
    errors = data.get("errors")
    if isinstance(payload, dict):
        schema = payload.get("__schema")
        if isinstance(schema, dict):
            query_type = schema.get("queryType") if isinstance(
                schema.get("queryType"), dict) else {}
            mutation_type = schema.get("mutationType") if isinstance(
                schema.get("mutationType"), dict) else {}
            query_fields = query_type.get("fields") if isinstance(
                query_type.get("fields"), list) else []
            mutation_fields = mutation_type.get("fields") if isinstance(
                mutation_type.get("fields"), list) else []
            types = schema.get("types") if isinstance(schema.get("types"), list) else []
            return {
                "ok": True,
                "query_type": str(query_type.get("name") or ""),
                "mutation_type": str(mutation_type.get("name") or ""),
                "queries": [str(row.get("name")) for row in query_fields
                            if isinstance(row, dict) and row.get("name")][:40],
                "mutations": [str(row.get("name")) for row in mutation_fields
                              if isinstance(row, dict) and row.get("name")][:40],
                "types": [str(row.get("name")) for row in types
                          if isinstance(row, dict) and row.get("name")][:60],
                "type_count": len(types),
            }
        if "__typename" in payload:
            return {"ok": True, "typename": str(payload.get("__typename") or "")}
        if payload:
            return {"ok": True, "keys": list(payload.keys())[:12]}
    if isinstance(errors, list) and errors:
        messages = [str(row.get("message") or row) if isinstance(row, dict)
                    else str(row) for row in errors[:3]]
        return {"ok": True, "errors": messages}
    return None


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
            self.api_endpoints: list[dict] = []
            self.openapi_docs: list[dict] = []
            self.graphql_servers: list[dict] = []
            self.js_files: list[str] = []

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

    def _add_endpoint(self, path: str, source: str = "",
                      kind: str | None = None) -> None:
        normalized = _endpoint_path(path)
        if not normalized:
            return
        endpoint_kind = kind or classify_endpoint(normalized)
        with self._lock:
            if len(self.api_endpoints) >= MAX_API_ENDPOINTS:
                return
            for row in self.api_endpoints:
                if row["path"] == normalized and row["kind"] == endpoint_kind:
                    return
            self.api_endpoints.append({
                "path": normalized,
                "kind": endpoint_kind,
                "source": str(source or "")[:180],
            })

    def _add_openapi(self, url: str, doc: dict) -> None:
        with self._lock:
            if any(row.get("url") == url for row in self.openapi_docs):
                return
            paths = list(doc.get("paths") or [])[:MAX_API_ENDPOINTS]
            self.openapi_docs.append({
                "url": url,
                "version": str(doc.get("version") or ""),
                "title": str(doc.get("title") or ""),
                "paths": paths,
            })
        for row in paths:
            self._add_endpoint(row.get("path", ""), source=url, kind="openapi")

    def _add_graphql(self, url: str, info: dict) -> None:
        with self._lock:
            if any(row.get("url") == url for row in self.graphql_servers):
                return
            self.graphql_servers.append({
                "url": url,
                "query_type": str(info.get("query_type") or ""),
                "mutation_type": str(info.get("mutation_type") or ""),
                "queries": list(info.get("queries") or [])[:40],
                "mutations": list(info.get("mutations") or [])[:40],
                "types": list(info.get("types") or [])[:60],
                "type_count": int(info.get("type_count") or 0),
                "errors": list(info.get("errors") or []),
                "typename": str(info.get("typename") or ""),
            })

    @staticmethod
    def _detect_openapi(url: str, body: str) -> dict | None:
        path = _display_path(url).lower()
        prefix = str(body or "")[:600].lower()
        looks = (any(token in path for token in API_DOC_TOKENS)
                 or ("openapi" in prefix and "paths" in prefix)
                 or ("swagger" in prefix and "paths" in prefix)
                 or (prefix.lstrip().startswith("openapi:")
                     or prefix.lstrip().startswith("swagger:")))
        if not looks:
            return None
        return parse_openapi(str(body or "")[:MAX_BODY])

    def _scan_js(self, opener, origin_host: str,
                 pending: list[str]) -> None:
        if not pending:
            return
        limit = min(len(pending), MAX_JS_FILES)
        self._log(f"+ scanning {limit} JS bundle(s) for API endpoints")
        for url in pending[:limit]:
            if self._stop.is_set():
                return
            if self.delay > 0 and self._stop.wait(self.delay * 0.5):
                return
            try:
                status, final_url, body = onslaught._request(
                    opener, url, timeout=self.timeout)
            except onslaught.OnslaughtError:
                continue
            if status != 200 or _host(final_url) != origin_host:
                continue
            with self._lock:
                if final_url not in self.js_files and len(self.js_files) < MAX_JS_FILES:
                    self.js_files.append(final_url)
            for path in extract_js_endpoints(body[:MAX_JS_BYTES], final_url,
                                             origin_host):
                self._add_endpoint(path, source=final_url)
            self._log(f"+ js · {_display_path(final_url)}")

    def _probe_graphql(self, opener, start_url: str) -> None:
        with self._lock:
            paths = []
            for row in self.api_endpoints:
                if ((row["kind"] == "graphql"
                     or "graphql" in row["path"].lower())
                        and row["path"] not in paths):
                    paths.append(row["path"])
            for node in self.nodes:
                path = node.get("path") or ""
                if "graphql" in path.lower() and path.split("?", 1)[0] not in paths:
                    paths.append(path.split("?", 1)[0])
        if not paths:
            return
        parts = urllib.parse.urlsplit(start_url)
        base = f"{parts.scheme}://{parts.netloc}"
        for path in paths[:MAX_GRAPHQL_PROBES]:
            if self._stop.is_set():
                return
            url = base + path
            separator = "&" if "?" in url else "?"
            probe = (url + separator + "query="
                     + urllib.parse.quote(GRAPHQL_PROBE_QUERY))
            try:
                status, _final, body = onslaught._request(
                    opener, probe, timeout=self.timeout)
            except onslaught.OnslaughtError:
                continue
            if status != 200:
                continue
            info = parse_graphql_json(body)
            if not info or not info.get("ok"):
                continue
            self._add_graphql(url, info)
            queries = len(info.get("queries") or [])
            mutations = len(info.get("mutations") or [])
            self._log(f"+ graphql · {path} · {queries} queries, "
                      f"{mutations} mutations")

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
            pending_scripts: list[str] = []
            queued_scripts: set[str] = set()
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
                script_refs: list[str] = []
                inline_js: list[str] = []
                api_doc = None
                same_origin_redirect = _host(final_url) == origin_host
                if status < 400 and same_origin_redirect:
                    (title, raw_links, raw_forms, script_refs,
                     inline_js) = parse_page_extended(body[:MAX_BODY])
                    form_dicts = [raw.as_dict(final_url) for raw in raw_forms]
                    links = raw_links
                    for script in script_refs:
                        absolute = urllib.parse.urljoin(final_url, script)
                        try:
                            parsed_script = urllib.parse.urlsplit(absolute)
                        except ValueError:
                            continue
                        if (parsed_script.netloc.lower() != origin_host
                                or parsed_script.path.lower().endswith(
                                    (".css", ".png", ".jpg", ".svg", ".ico"))):
                            continue
                        clean = _canonical(absolute)
                        if clean in queued_scripts or clean in visited:
                            continue
                        queued_scripts.add(clean)
                        if len(pending_scripts) < 32:
                            pending_scripts.append(clean)
                    for inline in inline_js:
                        for endpoint in extract_js_endpoints(
                                inline, final_url, origin_host):
                            self._add_endpoint(endpoint, source=final_url)
                    for form in form_dicts:
                        action_path = str(form.get("action_path") or "")
                        if any(token in action_path.lower()
                               for token in ("/api", "graphql", "/v1", "/v2",
                                             "/v3", "/rest")):
                            self._add_endpoint(action_path, source=final_url,
                                               kind="form")
                    api_doc = self._detect_openapi(final_url, body)
                risky, flags = _classify_page(final_url, title, form_dicts)
                if api_doc:
                    self._add_openapi(final_url, api_doc)
                    if "api documentation" not in flags:
                        flags.append("api documentation")
                    risky = True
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
                    "scripts": len(script_refs),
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
            if state != "cancelled":
                self._scan_js(opener, origin_host, pending_scripts)
                if self._stop.is_set():
                    state = "cancelled"
                else:
                    self._probe_graphql(opener, start_url)
                    if self._stop.is_set():
                        state = "cancelled"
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
                    if self.api_endpoints or self.openapi_docs or self.graphql_servers:
                        self._log(f"+ api surface · {len(self.api_endpoints)} "
                                  f"endpoints · {len(self.openapi_docs)} docs · "
                                  f"{len(self.graphql_servers)} graphql")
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
                "api": {
                    "endpoints_count": len(self.api_endpoints),
                    "endpoints": list(self.api_endpoints),
                    "openapi": list(self.openapi_docs),
                    "graphql": list(self.graphql_servers),
                    "js_files": list(self.js_files),
                },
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
                "api_total": len(self.api_endpoints),
                "api_endpoints": [dict(row) for row in self.api_endpoints[:120]],
                "openapi": [dict(row) for row in self.openapi_docs],
                "graphql": [dict(row) for row in self.graphql_servers],
                "js_files": list(self.js_files),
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
        "api_total": 0, "api_endpoints": [], "openapi": [], "graphql": [],
        "js_files": [],
    }
