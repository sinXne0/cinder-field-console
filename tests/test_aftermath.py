"""AFTERMATH authenticated mapper, safety flow and screen tests."""

from __future__ import annotations

import json
import socket
import stat
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from cinder import theme
from cinder.activity import summarize
from cinder.app import App
from cinder.hardware import aftermath, onslaught
from cinder.input.keys import KeyEvent
from cinder.safety import ScopeGuard
from cinder.screens.aftermath import AftermathScreen
from cinder.screens.dialogs import DialogScreen
from cinder.screens.home import MODULES, HomeScreen, _make_screen

LOGIN_PAGE = """<!doctype html>
<html><head><title>Lab console</title></head>
<body>
<h1>Sign in to lab console</h1>
{error}
<form method="post" action="/login">
  <input type="hidden" name="csrf" value="csrf-123">
  <label>User <input type="text" name="username"></label>
  <label>Pass <input type="password" name="password"></label>
  <input type="submit" name="submit" value="Sign in">
</form>
</body></html>
"""

DASHBOARD = """<!doctype html>
<html><head><title>Control Panel</title></head>
<body>
<h1>Dashboard</h1>
<a href="/profile">Profile</a>
<a href="/admin/users">Users</a>
<a href="/admin/settings">Settings</a>
<a href="/reports">Reports</a>
<a href="/logout">Sign out</a>
<a href="/static/app.css">CSS</a>
<a href="https://external.invalid/landing">Outside</a>
<a href="#section">Jump</a>
<a href="mailto:ops@lab.test">Mail</a>
<form method="get" action="/search">
  <input type="search" name="q">
</form>
</body></html>
"""

PROFILE = """<!doctype html>
<html><head><title>Profile</title></head>
<body>
<h1>Your profile</h1>
<a href="/dashboard">Home</a>
<a href="/messages">Messages</a>
<a href="/logout">Sign out</a>
<form method="post" action="/profile/save">
  <input type="text" name="display_name">
</form>
</body></html>
"""

ADMIN_USERS = """<!doctype html>
<html><head><title>User Management</title></head>
<body>
<h1>Users</h1>
<a href="/dashboard">Home</a>
<form method="post" action="/admin/users/delete">
  <input type="text" name="username">
  <input type="password" name="confirm_password">
  <input type="submit" value="Delete user">
</form>
</body></html>
"""

ADMIN_SETTINGS = """<!doctype html>
<html><head><title>Settings</title></head>
<body>
<h1>System settings</h1>
<a href="/admin/logs">Audit logs</a>
<form method="post" action="/admin/settings/save">
  <input type="checkbox" name="debug">
</form>
</body></html>
"""

ADMIN_LOGS = """<!doctype html>
<html><head><title>Audit Logs</title></head>
<body><h1>Audit logs</h1><a href="/dashboard">Home</a></body></html>
"""

REPORTS = """<!doctype html>
<html><head><title>Reports</title></head>
<body>
<h1>Reports</h1>
<a href="/reports/export?format=csv">Export CSV</a>
<a href="/reports/missing">Missing report</a>
</body></html>
"""

EXPORT = """<!doctype html>
<html><head><title>Export</title></head>
<body><h1>Export data</h1><a href="/dashboard">Home</a></body></html>
"""

MESSAGES = """<!doctype html>
<html><head><title>Messages</title></head>
<body>
<h1>Messages</h1>
<a href="/profile">Profile</a>
<a href="/dashboard">Home</a>
</body></html>
"""


class LabState:
    def __init__(self):
        self.lock = threading.Lock()
        self.requests: list[tuple[str, str, bool]] = []
        self.rate_limit = False
        self.usernames = {"admin": "s3cret"}


def _handler_for(state: LabState):
    pages = {
        "/dashboard": DASHBOARD,
        "/profile": PROFILE,
        "/admin/users": ADMIN_USERS,
        "/admin/settings": ADMIN_SETTINGS,
        "/admin/logs": ADMIN_LOGS,
        "/reports": REPORTS,
        "/reports/export": EXPORT,
        "/messages": MESSAGES,
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def _send(self, status: int, body: str = "", headers=None):
            raw = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            if raw:
                self.wfile.write(raw)

        def _authed(self) -> bool:
            cookie = self.headers.get("Cookie") or ""
            return "sid=ok" in cookie

        def do_GET(self):
            path = urllib.parse.urlsplit(self.path).path
            authed = self._authed()
            with state.lock:
                state.requests.append(("GET", path, authed))
            if path in ("/", "/login"):
                self._send(200, LOGIN_PAGE.format(error=""))
                return
            if path in pages:
                if not authed:
                    self._send(302, "", {"Location": "/"})
                    return
                self._send(200, pages[path])
                return
            self._send(404, "<html><body>not found</body></html>")

        def do_POST(self):
            path = urllib.parse.urlsplit(self.path).path
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8", "replace")
            fields = urllib.parse.parse_qs(raw, keep_blank_values=True)
            with state.lock:
                state.requests.append(("POST", path, self._authed()))
                rate_limit = state.rate_limit
                usernames = dict(state.usernames)
            if rate_limit:
                self._send(429, "<html><body>slow down</body></html>")
                return
            if path != "/login":
                self._send(404, "<html><body>not found</body></html>")
                return
            if fields.get("csrf") != ["csrf-123"]:
                self._send(403, "<html><body>bad csrf</body></html>")
                return
            user = (fields.get("username") or [""])[0]
            secret = (fields.get("password") or [""])[0]
            if usernames.get(user) == secret:
                self._send(302, "", {"Location": "/dashboard",
                                     "Set-Cookie": "sid=ok; Path=/"})
            else:
                self._send(200, LOGIN_PAGE.format(
                    error="<p>Invalid username or password.</p>"))

    return Handler


@pytest.fixture
def lab_server():
    state = LabState()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler_for(state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield base, state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


class FakeLog:
    def __init__(self):
        self.events: list[tuple[str, str, dict]] = []

    def event(self, kind: str, message: str, **fields) -> None:
        self.events.append((kind, message, fields))


def _paths(tmp_path):
    return SimpleNamespace(data=tmp_path / "data", cache=tmp_path / "cache")


def _wait_done(session: aftermath.AftermathSession,
               timeout: float = 8.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        snap = session.snapshot()
        if not snap["running"]:
            return snap
        time.sleep(0.01)
    raise AssertionError("aftermath session did not finish in time")


# -- parsing and helpers -----------------------------------------------------


def test_parse_page_extracts_title_links_and_forms():
    title, links, forms = aftermath.parse_page("""<html><head>
      <title>  My   Page </title></head><body>
      <a href="/one"> One <b>link</b> </a>
      <a href="">empty</a>
      <form action="/go" method="post">
        <input type="hidden" name="tok" value="x">
        <input type="password" name="pw">
        <input type="file" name="up">
        <button type="submit" name="send">Send</button>
      </form></body></html>""")
    assert title == "My Page"
    assert links[0] == ("/one", "One link")
    assert len(forms) == 1
    form = forms[0].as_dict("http://lab.test/dir/page")
    assert form["action"] == "http://lab.test/go"
    assert form["method"] == "POST"
    assert form["fields"] == ["tok", "pw", "up", "send"]
    assert form["password"] is True and form["file"] is True
    assert form["risky"] is True and form["external"] is False


def test_url_skip_and_risk_classification():
    assert aftermath._skipped_link("http://lab.test/static/a.css", "lab.test")
    assert aftermath._skipped_link("http://lab.test/logout", "lab.test")
    assert aftermath._skipped_link("http://lab.test/signout?x=1", "lab.test")
    assert aftermath._skipped_link("http://other.test/admin", "lab.test")
    assert aftermath._skipped_link("mailto:ops@lab.test", "lab.test")
    assert not aftermath._skipped_link("http://lab.test/admin/users",
                                       "lab.test")
    assert aftermath._canonical("HTTP://Lab.Test/a/#frag") == "http://lab.test/a"
    assert aftermath._display_path("http://lab.test/a/b?x=1#z") == "/a/b?x=1"
    risky, flags = aftermath._classify_page(
        "http://lab.test/admin/users", "Users",
        [{"action": "http://lab.test/admin/users/delete",
          "action_path": "/admin/users/delete", "method": "POST",
          "fields": ["u"], "password": True, "file": False, "risky": True,
          "external": False}])
    assert risky is True
    assert "admin area" in flags
    assert "password form" in flags
    assert any("delete" in flag for flag in flags)
    clean, clean_flags = aftermath._classify_page(
        "http://lab.test/profile", "Profile", [])
    assert clean is False and clean_flags == []


def test_config_round_trip_and_latest_breach(tmp_path):
    paths = _paths(tmp_path)
    assert aftermath.default_config()["max_pages"] == aftermath.MAX_PAGES
    assert aftermath.save_config(paths, {
        "target": " 127.0.0.1:8000/login ", "username": " admin ",
        "max_pages": 999, "password": "must-not-save"})
    path = aftermath.config_path(paths)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    config = aftermath.load_config(paths)
    assert config == {"target": "127.0.0.1:8000/login",
                      "username": "admin",
                      "max_pages": aftermath.HARD_MAX_PAGES}
    assert "must-not-save" not in path.read_text(encoding="utf-8")
    path.write_text("bad json", encoding="utf-8")
    assert aftermath.load_config(paths) == aftermath.default_config()

    assert aftermath.latest_breach(paths) is None
    folder = onslaught.result_dir(paths)
    folder.mkdir(parents=True)
    older = folder / "breach-20260101-000000.json"
    older.write_text(json.dumps({
        "target": "http://10.0.0.5/", "username": "admin",
        "password": "old", "form": "http://10.0.0.5/login"}),
        encoding="utf-8")
    newer = folder / "breach-20260102-000000.json"
    newer.write_text(json.dumps({
        "target": "http://10.0.0.6/", "username": "root",
        "password": "new", "form": "http://10.0.0.6/login"}),
        encoding="utf-8")
    broken = folder / "breach-20260103-000000.json"
    broken.write_text("not json", encoding="utf-8")
    latest = aftermath.latest_breach(paths)
    assert latest is not None
    assert latest["target"] == "http://10.0.0.6/"
    assert latest["username"] == "root"
    assert latest["password"] == "new"


# -- sessions ----------------------------------------------------------------


def test_authenticated_mapping_records_surface_without_submitting_forms(
        tmp_path, lab_server):
    base, state = lab_server
    paths = _paths(tmp_path)
    log = FakeLog()
    session = aftermath.AftermathSession(
        paths, target=base + "/", username="admin", password="s3cret",
        max_pages=20, delay=0.0, timeout=2.0, log=log)
    ok, message = session.start()
    assert ok and "mapping as admin" in message
    snap = _wait_done(session)
    assert snap["state"] == "done"
    assert snap["stage"] == "done"
    assert snap["pages"] == 9
    assert snap["forms"] == 4
    assert snap["risky"] == 4
    assert snap["progress"] == 1.0
    paths_seen = {node["path"] for node in snap["nodes"]}
    assert {"/dashboard", "/profile", "/admin/users", "/admin/settings",
            "/admin/logs", "/reports", "/reports/export?format=csv",
            "/reports/missing", "/messages"} <= paths_seen
    assert "/logout" not in paths_seen
    assert "/static/app.css" not in paths_seen

    with state.lock:
        requests = list(state.requests)
    posts = [path for method, path, _authed in requests if method == "POST"]
    assert posts == ["/login"]
    assert all(authed for method, path, authed in requests
               if method == "GET" and path not in ("/", "/login"))
    requested_paths = [path for _method, path, _authed in requests]
    assert "/logout" not in requested_paths
    assert "/static/app.css" not in requested_paths
    assert "/admin/users/delete" not in requested_paths

    result = snap["result_path"]
    assert result and result.endswith(".json")
    root = aftermath.result_dir(paths)
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    saved = next(root.glob("sitemap-*.json"))
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    raw = saved.read_text(encoding="utf-8")
    assert "s3cret" not in raw
    payload = json.loads(raw)
    assert payload["username"] == "admin"
    assert payload["pages_count"] == 9
    assert payload["forms_count"] == 4
    assert payload["risky_count"] == 4
    nodes = {row["path"]: row for row in payload["pages"]}
    missing = nodes["/reports/missing"]
    assert missing["status"] == 404
    assert missing["risky"] is False
    users = nodes["/admin/users"]
    assert users["risky"] is True
    assert users["forms"][0]["password"] is True
    assert "password form" in users["flags"]
    assert any("delete" in flag for flag in users["flags"])
    export = nodes["/reports/export?format=csv"]
    assert export["risky"] is True
    assert "data export" in export["flags"]
    profile = nodes["/profile"]
    assert profile["risky"] is False

    events = [(kind, msg, fields) for kind, msg, fields in log.events]
    assert any(kind == "aftermath" and msg == "start"
               and fields.get("username") == "admin"
               for kind, msg, fields in events)
    assert any(kind == "aftermath" and msg == "finish"
               and fields.get("state") == "done"
               and fields.get("ok") is True
               and fields.get("pages") == 9
               and fields.get("risky") == 4
               for kind, msg, fields in events)


def test_max_pages_cap_and_rate_limit_abort(tmp_path, lab_server):
    base, state = lab_server
    paths = _paths(tmp_path)
    session = aftermath.AftermathSession(
        paths, target=base + "/", username="admin", password="s3cret",
        max_pages=3, delay=0.0, timeout=2.0)
    assert session.start()[0]
    snap = _wait_done(session)
    assert snap["state"] == "done"
    assert snap["pages"] == 3
    assert snap["progress"] == 1.0

    state.rate_limit = True
    limited = aftermath.AftermathSession(
        paths, target=base + "/", username="admin", password="s3cret",
        max_pages=5, delay=0.0, timeout=2.0)
    assert limited.start()[0]
    snap = _wait_done(limited)
    assert snap["state"] == "failed"
    assert "rate-limited" in snap["error"]
    assert snap["result_path"] == ""


def test_auth_failure_and_unreachable_target(tmp_path, lab_server):
    base, _state = lab_server
    paths = _paths(tmp_path)
    bad = aftermath.AftermathSession(
        paths, target=base + "/", username="admin", password="wrong",
        delay=0.0, timeout=2.0)
    assert bad.start()[0]
    snap = _wait_done(bad)
    assert snap["state"] == "failed"
    assert "authentication failed" in snap["error"]
    assert snap["pages"] == 0
    assert not aftermath.result_dir(paths).exists()

    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    dead = aftermath.AftermathSession(
        paths, target=f"http://127.0.0.1:{port}/", username="admin",
        password="s3cret", delay=0.0, timeout=1.5)
    assert dead.start()[0]
    snap = _wait_done(dead)
    assert snap["state"] == "failed"
    assert snap["error"]


def test_start_rejects_missing_fields_and_stop_saves_partial_map(
        tmp_path, lab_server):
    base, _state = lab_server
    paths = _paths(tmp_path)
    for kwargs, needle in (
        ({"target": "", "username": "admin", "password": "x"}, "empty"),
        ({"target": base, "username": "", "password": "x"}, "username"),
        ({"target": base, "username": "admin", "password": ""}, "password"),
    ):
        ok, message = aftermath.AftermathSession(paths, **kwargs).start()
        assert not ok and needle in message

    session = aftermath.AftermathSession(
        paths, target=base + "/", username="admin", password="s3cret",
        max_pages=20, delay=0.2, timeout=2.0)
    assert session.start()[0]
    deadline = time.time() + 5
    while session.snapshot()["pages"] < 1 and time.time() < deadline:
        time.sleep(0.01)
    session.stop()
    snap = _wait_done(session)
    assert snap["state"] == "cancelled"
    assert snap["stage"] == "aborted"
    assert 1 <= snap["pages"] < 9
    assert snap["result_path"]
    saved = list(aftermath.result_dir(paths).glob("sitemap-*.json"))
    assert saved
    payload = json.loads(saved[-1].read_text(encoding="utf-8"))
    assert payload["state"] == "cancelled"
    assert payload["pages_count"] == snap["pages"]


def test_second_start_while_running_is_rejected(tmp_path, lab_server):
    base, _state = lab_server
    session = aftermath.AftermathSession(
        _paths(tmp_path), target=base + "/", username="admin",
        password="s3cret", max_pages=20, delay=0.15, timeout=2.0)
    assert session.start()[0]
    ok, message = session.start()
    assert not ok and "already running" in message
    session.stop()
    _wait_done(session)


# -- activity summaries ------------------------------------------------------


def test_activity_summaries_for_aftermath():
    assert summarize("aftermath", "start",
                     {"target": "10.0.0.5", "username": "admin"}) == (
        "Aftermath", "10.0.0.5 · as admin", "aftermath", "info")
    done = summarize("aftermath", "finish",
                     {"target": "10.0.0.5", "state": "done", "pages": 12,
                      "risky": 3, "ok": True})
    assert done is not None
    assert done[0] == "Aftermath"
    assert done[1] == "10.0.0.5 · 12 pages · 3 risky"
    assert done[3] == "success"
    failed = summarize("aftermath", "finish",
                       {"target": "10.0.0.5", "state": "failed",
                        "error": "authentication failed", "ok": False})
    assert failed is not None and failed[3] == "error"
    assert "authentication failed" in failed[1]
    cancelled = summarize("aftermath", "finish",
                          {"target": "10.0.0.5", "state": "cancelled",
                           "ok": False})
    assert cancelled is not None and cancelled[3] == "info"


# -- screen ------------------------------------------------------------------


class FakeSession:
    def __init__(self, snap: dict):
        self._snap = dict(snap)
        self.running = bool(snap.get("running"))
        self.stopped = False

    def snapshot(self):
        return dict(self._snap)

    def stop(self):
        self.stopped = True
        self.running = False


def _snap(**overrides) -> dict:
    base = aftermath.idle_status()
    base.update({
        "state": "running", "running": True, "stage": "mapping",
        "target": "http://10.20.30.14/", "target_host": "10.20.30.14",
        "username": "admin", "start_url": "http://10.20.30.14/dashboard",
        "max_pages": 80, "pages": 6, "forms": 2, "risky": 2, "links": 14,
        "queue": 3, "current_url": "http://10.20.30.14/admin/users",
        "current_path": "/admin/users", "current_title": "User Management",
        "current_status": 200, "current_size": 1820,
        "current_flags": ["admin area", "password form",
                          "form POST /admin/users/delete"],
        "progress": 6 / 80, "rate": 2.4, "elapsed": 2.5,
        "nodes": [
            {"url": "http://10.20.30.14/dashboard", "path": "/dashboard",
             "depth": 0, "parent": -1, "status": 200, "title": "Control Panel",
             "size": 1200, "risky": False, "flags": [], "forms": []},
            {"url": "http://10.20.30.14/profile", "path": "/profile",
             "depth": 1, "parent": 0, "status": 200, "title": "Profile",
             "size": 900, "risky": False, "flags": [], "forms": []},
            {"url": "http://10.20.30.14/admin/users", "path": "/admin/users",
             "depth": 1, "parent": 0, "status": 200,
             "title": "User Management", "size": 1820, "risky": True,
             "flags": ["admin area", "password form"], "forms": []},
            {"url": "http://10.20.30.14/admin/settings",
             "path": "/admin/settings", "depth": 1, "parent": 0,
             "status": 200, "title": "Settings", "size": 1100,
             "risky": True, "flags": ["admin area", "settings"],
             "forms": []},
            {"url": "http://10.20.30.14/messages", "path": "/messages",
             "depth": 2, "parent": 1, "status": 200, "title": "Messages",
             "size": 700, "risky": False, "flags": [], "forms": []},
            {"url": "http://10.20.30.14/reports/export", "path": "/reports",
             "depth": 2, "parent": 0, "status": 200, "title": "Reports",
             "size": 640, "risky": False, "flags": [], "forms": []},
        ],
        "logs": ["+ 200 /admin/users !"],
    })
    base.update(overrides)
    return base


def test_home_registration_idle_armed_and_latest_breach(tmp_path):
    assert any(row[0] == "aftermath" and row[4] == "network"
               for row in MODULES)
    app = App(sim=True, data_dir=tmp_path / "app")
    try:
        app.replace_root(HomeScreen(app))
        home = app.screen
        assert home._module_status("aftermath", "auth web map") == "auth web map"
        screen = _make_screen(app, "aftermath")
        assert isinstance(screen, AftermathScreen)
        app.push(screen)
        app.draw()
        assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
        screen.on_key(KeyEvent("?"))
        assert type(app.screen).__name__ == "TextScreen"
        app.pop()

        folder = onslaught.result_dir(app.paths)
        folder.mkdir(parents=True)
        (folder / "breach-20261220-120000.json").write_text(json.dumps({
            "target": "http://10.20.30.14/login", "username": "admin",
            "password": "Pr0tect!99", "form": "http://10.20.30.14/login"}),
            encoding="utf-8")
        screen._load_latest()
        assert screen.config["target"] == "http://10.20.30.14/login"
        assert screen.config["username"] == "admin"
        assert screen._password == "Pr0tect!99"
        status = screen._status()
        assert status["password_set"] is True
        assert screen._state_style(status)[0] == "ARMED"
        app.draw()
        assert any("Aftermath" in key for key, _label in screen.hints()) is False
        screen._set_password("")
        assert screen._state_style(screen._status())[0] == "IDLE"
        screen._set_password("Pr0tect!99")
        screen.on_key(KeyEvent("x"))
        assert isinstance(app.screen, DialogScreen)
        assert app.screen.title == "Confirm active action"
        app.screen.on_key(KeyEvent("esc"))
        assert app.screen is screen
        app.pop()
    finally:
        app.shutdown()


def test_screen_draws_every_state(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "app")
    try:
        app.replace_root(HomeScreen(app))
        screen = _make_screen(app, "aftermath")
        app.push(screen)
        now = 10.0
        for _ in range(4):
            assert screen.on_tick(now)
            now += 0.12
        app.draw()
        assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)

        states = [
            _snap(running=True, stage="authenticating", pages=0, forms=0,
                  risky=0, current_path="", current_title="",
                  current_status=0, current_flags=[], nodes=[], progress=0.0),
            _snap(running=True, stage="mapping", pages=0, nodes=[],
                  current_path="", progress=0.0),
            _snap(),
            _snap(running=True, stage="mapping",
                  current_path="/a/very/long/path/that/needs/fitting/in/the/panel"),
            _snap(running=True, stage="aborting"),
            _snap(running=False, state="done", stage="done", pages=9,
                  forms=4, risky=4, progress=1.0, rate=3.1,
                  result_path="/var/lib/cinder/loot/aftermath/"
                              "sitemap-20261220-130000.json"),
            _snap(running=False, state="done", stage="done", pages=3,
                  forms=1, risky=0, progress=1.0,
                  nodes=_snap()["nodes"][:2]),
            _snap(running=False, state="failed", stage="fault",
                  error="authentication failed: login form returned",
                  pages=0, nodes=[], progress=0.0),
            _snap(running=False, state="cancelled", stage="aborted",
                  pages=2, progress=0.1, forms=0, risky=0,
                  nodes=_snap()["nodes"][:2],
                  result_path="/var/lib/cinder/loot/aftermath/"
                              "sitemap-20261220-130100.json"),
        ]
        for index, snap in enumerate(states):
            fake = FakeSession(snap)
            screen.session = fake
            app.aftermath_session = fake
            screen._last = 0.0
            assert screen.on_tick(20.0 + index * 0.3)
            app.draw()
            assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
        screen.session = None
        app.aftermath_session = None
    finally:
        app.shutdown()


def test_screen_requires_scope_and_confirmation_then_maps(
        tmp_path, lab_server):
    base, _state = lab_server
    app = App(sim=True, data_dir=tmp_path / "app")
    try:
        app.replace_root(HomeScreen(app))
        screen = _make_screen(app, "aftermath")
        app.push(screen)
        screen._set_target(base + "/")
        screen._set_username("admin")
        screen._set_password("s3cret")
        assert screen._status()["password_set"] is True

        app.scope = ScopeGuard(True, ["10.0.0.0/8"])
        screen.on_key(KeyEvent("x"))
        blocked = app.screen
        assert isinstance(blocked, DialogScreen)
        assert blocked.title == "Blocked by scope"
        assert app.aftermath_session is None
        blocked.on_key(KeyEvent("esc"))
        assert app.screen is screen

        app.scope = ScopeGuard(True, ["127.0.0.0/8"])
        screen.on_key(KeyEvent("x"))
        dialog = app.screen
        assert isinstance(dialog, DialogScreen)
        assert dialog.title == "Confirm active action"
        assert dialog.confirm_label == "Map"
        assert app.aftermath_session is None
        dialog.on_key(KeyEvent("esc"))
        assert app.screen is screen

        screen.on_key(KeyEvent("x"))
        dialog = app.screen
        dialog.on_key(KeyEvent("right"))
        dialog.on_key(KeyEvent("enter"))
        session = app.aftermath_session
        assert session is not None and screen.session is session
        snap = _wait_done(session)
        assert snap["state"] == "done"
        assert snap["pages"] == 9
        assert snap["risky"] == 4
        assert screen._status()["state"] == "done"
        app.draw()
        assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
        app.screen.on_tick(30.0)
        app.draw()
        saved = list(aftermath.result_dir(app.paths).glob("sitemap-*.json"))
        assert len(saved) == 1
        assert stat.S_IMODE(saved[0].stat().st_mode) == 0o600
        assert any(item.title == "Aftermath"
                   and "9 pages" in item.detail
                   for item in app.activity.recent(20))
        app.pop()
        screen.session = None
    finally:
        app.shutdown()


def test_onslaught_breach_hands_off_to_aftermath(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "app")
    try:
        app.replace_root(HomeScreen(app))
        from cinder.screens.onslaught import OnslaughtScreen

        screen = OnslaughtScreen(app)
        app.push(screen)
        not_found = FakeSession({
            "state": "idle", "running": False, "found": False,
            "target": "", "username_field": [], "total": 0, "attempts": 0,
            "progress": 0.0, "logs": [], "recent_times": [],
            "password_label": "built-in", "success_keyword": "",
            "result_path": "", "last_note": "", "current_user": "",
            "current_pass": "", "last_user": "", "last_pass": "",
            "status_code": 0, "response_size": 0, "error": "",
        })
        screen.session = not_found
        screen.on_key(KeyEvent("a"))
        assert app.screen is screen
        assert "breach" in app.toast_text

        found = FakeSession({
            "state": "breached", "running": False, "found": True,
            "stage": "breached", "target": "http://10.20.30.14/login",
            "target_host": "10.20.30.14",
            "username_field": ["admin"], "total": 350, "attempts": 3,
            "progress": 1.0, "logs": [], "recent_times": [],
            "password_label": "built-in", "success_keyword": "",
            "found_user": "admin", "found_pass": "Pr0tect!99",
            "result_path": "/var/lib/cinder/loot/onslaught/"
                           "breach-20261220-120000.json",
            "last_note": "", "current_user": "", "current_pass": "",
            "last_user": "admin", "last_pass": "Pr0tect!99",
            "status_code": 200, "response_size": 1200, "error": "",
        })
        screen.session = found
        app.onslaught_session = found
        app.draw()
        assert screen.hints()[0] == ("a", "Aftermath")
        screen.on_key(KeyEvent("a"))
        aftermath_screen = app.screen
        assert isinstance(aftermath_screen, AftermathScreen)
        assert aftermath_screen.config["target"] == "http://10.20.30.14/login"
        assert aftermath_screen.config["username"] == "admin"
        assert aftermath_screen._password == "Pr0tect!99"
        assert aftermath_screen._status()["password_set"] is True
        app.draw()
        assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
    finally:
        app.shutdown()


def test_panic_stop_cancels_aftermath(tmp_path, monkeypatch):
    from cinder.hardware import bluekey, mitm, plug, radio

    monkeypatch.setattr(radio, "cleanup", lambda log=None: None)
    monkeypatch.setattr(mitm, "running", lambda: False)
    monkeypatch.setattr(plug, "stop_from_panic", lambda paths: None)
    monkeypatch.setattr(bluekey, "stop_from_panic", lambda: None)
    app = App(sim=True, data_dir=tmp_path / "app")
    try:
        fake = FakeSession(_snap())
        app.aftermath_session = fake
        app.panic_stop()
        assert fake.stopped is True
        assert app.aftermath_session is None
    finally:
        app.shutdown()
