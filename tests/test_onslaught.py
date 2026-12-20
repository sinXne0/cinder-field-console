"""ONSLAUGHT login-storm engine, safety flow and screen tests."""

from __future__ import annotations

import gzip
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
from cinder.hardware import onslaught
from cinder.input.keys import KeyEvent
from cinder.safety import ScopeGuard
from cinder.screens.dialogs import DialogScreen
from cinder.screens.home import MODULES, HomeScreen, _make_screen
from cinder.screens.onslaught import OnslaughtScreen

LOGIN_PAGE = """<!doctype html>
<html><head><title>Lab console</title></head>
<body>
<h1>Sign in to lab console</h1>
{error}
<form method="post" action="/login">
  <input type="hidden" name="csrf" value="csrf-token">
  <label>User <input type="text" id="user" name="username"></label>
  <label>Pass <input type="password" name="password"></label>
  <input type="submit" name="submit" value="Sign in">
</form>
</body></html>
"""

DASHBOARD_PAGE = """<!doctype html>
<html><head><title>Admin</title></head>
<body><h1>Welcome to the control panel</h1>
<p>Admin dashboard is ready.</p></body></html>
"""

BLANK_PAGE = """<!doctype html>
<html><head><title>Welcome</title></head>
<body><h1>Welcome page without a login form</h1></body></html>
"""


class LabState:
    def __init__(self):
        self.lock = threading.Lock()
        self.usernames = {"admin": "s3cret", "root": "toor"}
        self.requests: list[tuple[str, str, dict]] = []
        self.rate_limit = False


def _handler_for(state: LabState):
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

        def do_GET(self):
            path = urllib.parse.urlsplit(self.path).path
            with state.lock:
                state.requests.append(("GET", path, {}))
            if path in ("/", "/login"):
                self._send(200, LOGIN_PAGE.format(error=""))
            elif path == "/dashboard":
                self._send(200, DASHBOARD_PAGE)
            elif path == "/welcome":
                self._send(200, BLANK_PAGE)
            else:
                self._send(404, "<html><body>not found</body></html>")

        def do_POST(self):
            path = urllib.parse.urlsplit(self.path).path
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8", "replace")
            fields = urllib.parse.parse_qs(raw, keep_blank_values=True)
            with state.lock:
                state.requests.append(("POST", path, fields))
                rate_limit = state.rate_limit
                usernames = dict(state.usernames)
            if path == "/locked-post" or rate_limit:
                self._send(429, "<html><body>Too many attempts</body></html>")
                return
            if path != "/login":
                self._send(404, "<html><body>not found</body></html>")
                return
            if fields.get("csrf") != ["csrf-token"]:
                self._send(403, "<html><body>bad csrf</body></html>")
                return
            user = (fields.get("username") or [""])[0]
            secret = (fields.get("password") or [""])[0]
            if usernames.get(user) == secret:
                self._send(302, "", {"Location": "/dashboard"})
            else:
                self._send(200, LOGIN_PAGE.format(
                    error="<p class='error'>Invalid username or password.</p>"))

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


def _wait_done(session: onslaught.OnslaughtSession, timeout: float = 8.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        snap = session.snapshot()
        if not snap["running"]:
            return snap
        time.sleep(0.01)
    raise AssertionError("onslaught session did not finish in time")


def _paths(tmp_path):
    data = tmp_path / "data"
    cache = tmp_path / "cache"
    return SimpleNamespace(data=data, cache=cache)


def _wordlist(data_root, name: str, lines: list[str]) -> str:
    folder = data_root / "wordlists"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return name


# -- parsing and discovery ---------------------------------------------------


def test_parse_login_form_reads_fields_hidden_action_and_submit():
    html = """<form action="submit?x=1" method="get">
      <input type="hidden" name="tok" value="abc">
      <input type="email" id="email_addr" name="email"
             placeholder="you@example.test">
      <input type="password" name="pw">
      <button type="submit" name="go" value="1">Enter</button>
    </form>"""
    form = onslaught.parse_login_form(html, "http://lab.test/account/login")
    assert form is not None
    assert form.action_url == "http://lab.test/account/submit?x=1"
    assert form.method == "GET"
    assert form.username_field == "email"
    assert form.password_field == "pw"
    assert form.hidden == {"tok": "abc"}
    assert form.submit_name == "go"
    assert form.submit_value == "1"


def test_parse_login_form_requires_password_and_handles_button_defaults():
    assert onslaught.parse_login_form("<form><input name='q'></form>") is None
    form = onslaught.parse_login_form(
        "<form action='/go' method='post'><input name='login'>"
        "<input type='password' name='pass'>"
        "<input type='submit' value='Go'></form>",
        "http://lab.test/")
    assert form is not None
    assert form.username_field == "login"
    assert form.password_field == "pass"
    assert form.submit_name == ""
    assert form.submit_value == "Go"


def test_discover_login_form_walks_known_paths(lab_server):
    base, _state = lab_server
    form, page, _body = onslaught.discover_login_form(
        onslaught._build_opener(), base + "/welcome")
    assert page == base + "/login"
    assert form.action_url == base + "/login"
    assert form.method == "POST"
    assert form.username_field == "username"
    assert form.password_field == "password"
    assert form.hidden == {"csrf": "csrf-token"}
    assert form.submit_name == "submit"
    assert form.submit_value == "Sign in"


def test_discover_login_form_raises_when_no_form_exists():
    class FakeResponse:
        status = 200

        def geturl(self):
            return "http://lab.test/"

        def read(self, _limit):
            return b"<html><body>just a page</body></html>"

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    class FakeOpener:
        def open(self, _request, timeout=8):
            return FakeResponse()

    with pytest.raises(onslaught.OnslaughtError, match="no HTML login form"):
        onslaught.discover_login_form(FakeOpener(), "http://lab.test/")


def test_success_heuristics_and_status_guards():
    baseline = onslaught._Baseline(200, "/login", 100,
                                   {"sign", "in", "invalid"})
    same = onslaught._Response(200, "http://lab.test/login", "/login",
                               "sign in invalid", 16, {"sign", "in", "invalid"})
    assert not onslaught._looks_like_success("", baseline, same)
    moved = onslaught._Response(200, "http://lab.test/dashboard", "/dashboard",
                                "welcome admin", 13, {"welcome", "admin"})
    assert onslaught._looks_like_success("", baseline, moved)
    assert onslaught._looks_like_success("WELCOME", None, moved)
    assert not onslaught._looks_like_success("welcome", baseline, same)
    assert not onslaught._looks_like_success(
        "welcome", baseline,
        onslaught._Response(500, "http://lab.test/", "/", "welcome", 7,
                            {"welcome"}))
    assert not onslaught._looks_like_success(
        "welcome", baseline,
        onslaught._Response(429, "http://lab.test/", "/", "welcome", 7,
                            {"welcome"}))
    changed = onslaught._Response(200, "http://lab.test/login", "/login",
                                  "sign in invalid too many words", 30,
                                  {"sign", "in", "invalid", "too", "many",
                                   "words"})
    assert onslaught._looks_like_success("", baseline, changed)


# -- config, targets and wordlists -------------------------------------------


def test_target_and_username_normalization():
    assert onslaught.normalize_target("lab.test/login") == "http://lab.test/login"
    assert onslaught.normalize_target(
        "https://lab.test:8443/login") == "https://lab.test:8443/login"
    assert onslaught.target_host("http://10.0.0.5:8080/login") == "10.0.0.5"
    for bad in ("", "   ", "ftp://lab.test/", "http://", "http://" + "a" * 600):
        with pytest.raises(onslaught.OnslaughtError):
            onslaught.normalize_target(bad)
    assert onslaught.normalize_usernames("admin, root\nadmin user") == [
        "admin", "root", "user"]
    many = [f"user{i}" for i in range(30)]
    assert len(onslaught.normalize_usernames(many)) == 20
    assert onslaught.normalize_usernames(None) == []


def test_config_round_trip_scrubs_and_uses_private_mode(tmp_path):
    paths = _paths(tmp_path)
    assert onslaught.default_config()["usernames"] == ["admin", "root", "user"]
    saved = onslaught.save_config(paths, {
        "target": "  http://10.0.0.5/login  ",
        "usernames": ["admin", "admin", " root "],
        "password_list": "  lists/lab.txt ",
        "success_keyword": " Welcome ",
    })
    assert saved
    path = onslaught.config_path(paths)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    config = onslaught.load_config(paths)
    assert config == {
        "target": "http://10.0.0.5/login",
        "usernames": ["admin", "root"],
        "password_list": "lists/lab.txt",
        "success_keyword": "Welcome",
    }
    path.write_text("not json", encoding="utf-8")
    assert onslaught.load_config(paths) == onslaught.default_config()


def test_wordlists_builtin_relative_gzip_and_errors(tmp_path):
    paths = _paths(tmp_path)
    default = onslaught.load_passwords("", paths)
    assert default == list(onslaught.DEFAULT_PASSWORDS)
    assert len(default) >= 60
    assert "admin" in default and "password" in default

    name = _wordlist(tmp_path / "data", "lab.txt",
                     ["wrong", "wrong", "s3cret", ""])
    assert onslaught.load_passwords(name, paths) == ["wrong", "s3cret"]

    gz_path = tmp_path / "data" / "wordlists" / "lab.txt.gz"
    with gzip.open(gz_path, "wt", encoding="utf-8") as fh:
        fh.write("alpha\nalpha\nbeta\n")
    assert onslaught.load_passwords("lab.txt.gz", paths) == ["alpha", "beta"]

    with pytest.raises(onslaught.OnslaughtError, match="not found"):
        onslaught.load_passwords("missing.txt", paths)
    empty = tmp_path / "data" / "wordlists" / "empty.txt"
    empty.write_text("\n\n", encoding="utf-8")
    with pytest.raises(onslaught.OnslaughtError, match="empty"):
        onslaught.load_passwords("empty.txt", paths)

    big_path = tmp_path / "data" / "wordlists" / "big.txt"
    big_path.write_text("\n".join(f"pw{i}" for i in range(20020)) + "\n",
                        encoding="utf-8")
    big = onslaught.load_passwords("big.txt", paths)
    assert len(big) == onslaught.MAX_PASSWORDS


def test_plan_counts(tmp_path):
    _wordlist(tmp_path / "data", "plan.txt", ["one", "two", "three"])
    paths = _paths(tmp_path)
    assert onslaught.plan_counts(paths, ["admin", "root"], "plan.txt") == (
        2, 3, 6)
    assert onslaught.plan_counts(paths, ["admin"], "missing.txt") == (
        1, 0, 0)


# -- sessions ----------------------------------------------------------------


def test_auto_detect_breach_saves_private_result_and_logs(tmp_path, lab_server):
    base, state = lab_server
    paths = _paths(tmp_path)
    _wordlist(tmp_path / "data", "lab.txt", ["wrong", "s3cret"])
    log = FakeLog()
    session = onslaught.OnslaughtSession(
        paths, target=base + "/", usernames=["admin", "root"],
        password_list="lab.txt", delay=0.0, timeout=2.0, log=log)
    ok, message = session.start()
    assert ok and "storm started" in message
    snap = _wait_done(session)
    assert snap["state"] == "breached"
    assert snap["found"] is True
    assert snap["found_user"] == "admin"
    assert snap["found_pass"] == "s3cret"
    assert snap["attempts"] == 3
    assert snap["total"] == 4
    assert snap["progress"] == 1.0
    assert snap["form"] == base + "/login"
    assert "form POST" in "\n".join(snap["logs"])

    result = snap["result_path"]
    assert result and result.endswith(".json")
    result_path = onslaught.result_dir(paths)
    assert result_path.is_dir()
    assert stat.S_IMODE(result_path.stat().st_mode) == 0o700
    saved = next(result_path.glob("breach-*.json"))
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    payload = json.loads(saved.read_text(encoding="utf-8"))
    assert payload["target"] == base + "/"
    assert payload["form"] == base + "/login"
    assert payload["username"] == "admin"
    assert payload["password"] == "s3cret"
    assert payload["attempts"] == 3

    posts = [fields for method, path, fields in state.requests
             if method == "POST" and path == "/login"]
    assert len(posts) == 4  # one baseline probe + three attempts
    assert all(fields.get("csrf") == ["csrf-token"] for fields in posts)
    assert all(fields.get("submit") == ["Sign in"] for fields in posts)
    assert posts[0]["username"][0].startswith("cinder_probe_")

    events = [(kind, msg, fields) for kind, msg, fields in log.events]
    assert any(kind == "onslaught" and msg == "breach"
               and fields.get("ok") is True
               and fields.get("username") == "admin"
               and fields.get("saved") == result
               for kind, msg, fields in events)
    assert any(kind == "onslaught" and msg == "finish"
               and fields.get("state") == "breached"
               and fields.get("ok") is True
               for kind, msg, fields in events)


def test_keyword_mode_breach(tmp_path, lab_server):
    base, _state = lab_server
    paths = _paths(tmp_path)
    _wordlist(tmp_path / "data", "kw.txt", ["wrong", "s3cret"])
    session = onslaught.OnslaughtSession(
        paths, target=base + "/login", usernames=["admin"],
        password_list="kw.txt", success_keyword="Welcome", delay=0.0,
        timeout=2.0)
    ok, _message = session.start()
    assert ok
    snap = _wait_done(session)
    assert snap["state"] == "breached"
    assert snap["found_user"] == "admin"
    assert snap["found_pass"] == "s3cret"
    assert snap["attempts"] == 2
    assert snap["result_path"]


def test_exhausted_wordlist_reports_locked(tmp_path, lab_server):
    base, _state = lab_server
    paths = _paths(tmp_path)
    _wordlist(tmp_path / "data", "bad.txt", ["nope", "still-nope"])
    session = onslaught.OnslaughtSession(
        paths, target=base + "/", usernames=["admin", "root"],
        password_list="bad.txt", delay=0.0, timeout=2.0)
    ok, _message = session.start()
    assert ok
    snap = _wait_done(session)
    assert snap["state"] == "exhausted"
    assert snap["found"] is False
    assert snap["attempts"] == 4
    assert snap["progress"] == 1.0
    assert snap["result_path"] == ""
    assert not onslaught.result_dir(paths).exists()
    assert "exhausted" in "\n".join(snap["logs"])


def test_http_429_aborts_the_storm(tmp_path, lab_server):
    base, state = lab_server
    state.rate_limit = True
    paths = _paths(tmp_path)
    session = onslaught.OnslaughtSession(
        paths, target=base + "/", usernames=["admin"],
        success_keyword="Welcome", delay=0.0, timeout=2.0)
    ok, _message = session.start()
    assert ok
    snap = _wait_done(session)
    assert snap["state"] == "failed"
    assert "rate-limited" in snap["error"]
    assert snap["attempts"] == 1
    assert snap["found"] is False
    assert snap["status_code"] == 429


def test_unreachable_target_fails_cleanly(tmp_path):
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    paths = _paths(tmp_path)
    session = onslaught.OnslaughtSession(
        paths, target=f"http://127.0.0.1:{port}/", usernames=["admin"],
        success_keyword="Welcome", delay=0.0, timeout=1.5)
    ok, _message = session.start()
    assert ok
    snap = _wait_done(session)
    assert snap["state"] == "failed"
    assert snap["found"] is False
    assert snap["error"]


def test_start_rejects_invalid_config_and_stop_cancels(tmp_path, lab_server):
    base, _state = lab_server
    paths = _paths(tmp_path)
    bad = onslaught.OnslaughtSession(paths, target="", usernames=["admin"])
    ok, message = bad.start()
    assert not ok and "empty" in message
    bad = onslaught.OnslaughtSession(paths, target=base, usernames=[],
                                     delay=2.0)
    ok, message = bad.start()
    assert not ok and "username" in message

    _wordlist(tmp_path / "data", "slow.txt",
              [f"pw{i}" for i in range(80)])
    session = onslaught.OnslaughtSession(
        paths, target=base + "/", usernames=["admin"],
        password_list="slow.txt", success_keyword="Welcome", delay=0.08,
        timeout=2.0)
    ok, _message = session.start()
    assert ok
    deadline = time.time() + 4
    while session.snapshot()["attempts"] < 1 and time.time() < deadline:
        time.sleep(0.01)
    session.stop()
    snap = _wait_done(session)
    assert snap["state"] == "cancelled"
    assert snap["stage"] == "aborted"
    assert snap["attempts"] < 80
    assert snap["found"] is False


def test_second_start_while_running_is_rejected(tmp_path, lab_server):
    base, _state = lab_server
    _wordlist(tmp_path / "data", "slow2.txt",
              [f"pw{i}" for i in range(30)])
    session = onslaught.OnslaughtSession(
        _paths(tmp_path), target=base + "/", usernames=["admin"],
        password_list="slow2.txt", success_keyword="Welcome", delay=0.08)
    assert session.start()[0]
    ok, message = session.start()
    assert not ok and "already running" in message
    session.stop()
    _wait_done(session)


# -- activity summary --------------------------------------------------------


def test_activity_summaries_for_onslaught():
    assert summarize("onslaught", "start",
                     {"target": "10.0.0.5", "attempts": 350}) == (
        "Onslaught", "10.0.0.5 · 350 tries", "onslaught", "info")
    breach = summarize("onslaught", "breach",
                       {"target": "10.0.0.5", "username": "admin",
                        "attempts": 3, "ok": True})
    assert breach is not None
    assert breach[0] == "Onslaught breach"
    assert "admin" in breach[1] and "3 tries" in breach[1]
    assert breach[3] == "success"
    finish = summarize("onslaught", "finish",
                       {"target": "10.0.0.5", "state": "exhausted",
                        "attempts": 350, "ok": False})
    assert finish is not None and finish[3] == "info"
    failed = summarize("onslaught", "finish",
                       {"target": "10.0.0.5", "state": "failed", "ok": False})
    assert failed is not None and failed[3] == "error"
    assert summarize("onslaught", "finish",
                     {"state": "breached", "ok": True})[3] == "success"


# -- screen, scope and confirmation ------------------------------------------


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
    data = {
        "state": "running", "running": True, "stage": "storming",
        "error": "", "target": "http://127.0.0.1:8080/login",
        "target_host": "127.0.0.1", "username_field": ["admin", "root"],
        "password_label": "built-in (70)", "success_keyword": "",
        "form": "http://127.0.0.1:8080/login", "attempts": 12,
        "total": 350, "progress": 12 / 350, "rate": 3.4, "elapsed": 3.5,
        "pages": 14, "current_user": "admin", "current_pass": "s3cret",
        "last_user": "root", "last_pass": "toor", "found": False,
        "found_user": "", "found_pass": "", "status_code": 200,
        "response_size": 1820, "last_note": "HTTP 200 · 1820B",
        "result_path": "", "recent_times": [], "logs": ["+ form POST /login"],
    }
    data.update(overrides)
    return data


def test_home_module_registration_and_idle_draw(tmp_path):
    assert any(row[0] == "onslaught" and row[4] == "network"
               for row in MODULES)
    app = App(sim=True, data_dir=tmp_path / "app")
    try:
        app.replace_root(HomeScreen(app))
        home = app.screen
        assert home._module_status("onslaught", "login storm") == "login storm"
        screen = _make_screen(app, "onslaught")
        assert isinstance(screen, OnslaughtScreen)
        app.push(screen)
        app.draw()
        assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
        screen.on_key(KeyEvent("?"))
        assert type(app.screen).__name__ == "TextScreen"
        app.pop()
        assert app.screen is screen

        fake = FakeSession(_snap(running=True))
        app.onslaught_session = fake
        assert home._module_status("onslaught", "login storm") == "12/350"
        fake._snap = _snap(found=True, running=False, state="breached")
        fake.running = False
        assert home._module_status("onslaught", "login storm") == "breached"
        app.onslaught_session = None
        app.pop()
    finally:
        app.shutdown()


def test_screen_draws_every_state_and_animates(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "app")
    try:
        app.replace_root(HomeScreen(app))
        screen = _make_screen(app, "onslaught")
        app.push(screen)
        now = 10.0
        for _ in range(4):
            assert screen.on_tick(now)
            now += 0.12
        app.draw()
        assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)

        states = [
            _snap(running=True, state="running", stage="scouting",
                  current_user="", current_pass="", attempts=0,
                  status_code=0, response_size=0, last_note="",
                  last_user="", last_pass="", logs=[]),
            _snap(running=True, state="running", stage="probing",
                  current_user="", current_pass="", attempts=0,
                  status_code=200, last_note="HTTP 200 · 1820B"),
            _snap(running=True, state="running", stage="storming"),
            _snap(running=True, state="running", stage="aborting"),
            _snap(running=True, state="running", stage="storming",
                  current_user="a_very_long_username_that_needs_fitting",
                  current_pass="a_very_long_password_that_needs_fitting",
                  last_user="someone", last_pass="with_a_long_password"),
            _snap(running=False, state="breached", stage="breached",
                  found=True, found_user="admin", found_pass="s3cret",
                  attempts=3, progress=1.0,
                  result_path="/var/lib/cinder/loot/onslaught/"
                              "breach-20261220-120000.json"),
            _snap(running=False, state="breached", stage="breached",
                  found=True, found_user="very_long_administrator_account",
                  found_pass="an_even_longer_password_value_here",
                  attempts=3, progress=1.0,
                  result_path="/var/lib/cinder/loot/onslaught/"
                              "breach-with-a-very-long-name-20261220-120000.json"),
            _snap(running=False, state="exhausted", stage="exhausted",
                  attempts=350, progress=1.0, current_user="admin"),
            _snap(running=False, state="failed", stage="fault",
                  error="request failed: connection refused on target",
                  attempts=0, progress=0.0),
            _snap(running=False, state="cancelled", stage="aborted",
                  attempts=7, progress=0.1),
        ]
        for index, snap in enumerate(states):
            fake = FakeSession(snap)
            screen.session = fake
            screen._last = 0.0
            assert screen.on_tick(20.0 + index * 0.3)
            app.draw()
            assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
        screen.session = None
    finally:
        app.shutdown()


def test_screen_keys_edit_config_and_running_controls(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "app")
    try:
        app.replace_root(HomeScreen(app))
        screen = _make_screen(app, "onslaught")
        app.push(screen)

        # Target / users / wordlist / keyword prompts persist to config.
        _wordlist(tmp_path / "app", "app.txt", ["one", "two"])
        screen._set_target("127.0.0.1:9000/login")
        assert screen.config["target"] == "http://127.0.0.1:9000/login"
        screen.on_key(KeyEvent("t"))
        assert app.screen.__class__.__name__ == "PromptScreen"
        app.pop()
        screen._set_users("admin, root")
        assert screen.config["usernames"] == ["admin", "root"]
        screen._set_password_list("app.txt")
        assert screen.config["password_list"] == "app.txt"
        assert screen._planned_passwords == 2
        screen._set_keyword("Welcome")
        assert screen.config["success_keyword"] == "Welcome"
        saved = onslaught.load_config(app.paths)
        assert saved["target"] == "http://127.0.0.1:9000/login"
        assert saved["usernames"] == ["admin", "root"]
        assert saved["password_list"] == "app.txt"
        assert saved["success_keyword"] == "Welcome"
        app.draw()

        # Running session: x opens a stop confirm and the confirm stops it.
        fake = FakeSession(_snap(running=True))
        screen.session = fake
        app.onslaught_session = fake
        assert screen.on_key(KeyEvent("x")) is True
        assert isinstance(app.screen, DialogScreen)
        assert app.screen.title == "Stop onslaught"
        app.screen.on_key(KeyEvent("right"))
        app.screen.on_key(KeyEvent("enter"))
        assert fake.stopped is True
        assert app.screen is screen

        # Esc while running asks before leaving.
        fake = FakeSession(_snap(running=True))
        screen.session = fake
        app.onslaught_session = fake
        assert screen.on_key(KeyEvent("esc")) is True
        assert isinstance(app.screen, DialogScreen)
        assert app.screen.title == "Abort onslaught"
        app.screen.on_key(KeyEvent("esc"))  # cancel keeps the screen
        assert app.screen is screen
        assert not fake.stopped

        # on_removed stops a running session.
        screen.session = fake
        app.onslaught_session = fake
        screen.on_removed()
        assert fake.stopped is True
        app.onslaught_session = None
        screen.session = None
        app.pop()
    finally:
        app.shutdown()


def test_onslaught_requires_scope_and_explicit_confirm(tmp_path, lab_server):
    base, _state = lab_server
    app = App(sim=True, data_dir=tmp_path / "app")
    try:
        app.replace_root(HomeScreen(app))
        screen = _make_screen(app, "onslaught")
        app.push(screen)
        _wordlist(tmp_path / "app", "app.txt", ["wrong", "s3cret"])
        screen._set_users("admin, root")
        screen._set_password_list("app.txt")
        screen._set_target(base + "/")

        # Out of scope -> blocked dialog, no session created.
        app.scope = ScopeGuard(True, ["10.0.0.0/8"])
        assert screen.on_key(KeyEvent("x")) is True
        blocked = app.screen
        assert isinstance(blocked, DialogScreen)
        assert blocked.title == "Blocked by scope"
        assert app.onslaught_session is None
        blocked.on_key(KeyEvent("esc"))
        assert app.screen is screen

        # In scope -> confirmation dialog first; no traffic until confirmed.
        app.scope = ScopeGuard(True, ["127.0.0.0/8"])
        assert screen.on_key(KeyEvent("x")) is True
        dialog = app.screen
        assert isinstance(dialog, DialogScreen)
        assert dialog.title == "Confirm active action"
        assert dialog.confirm_label == "Breach"
        assert "authorized" in dialog.body
        assert app.onslaught_session is None
        assert dialog.on_key(KeyEvent("esc")) is True  # cancel
        assert app.screen is screen
        assert app.onslaught_session is None

        # Confirm: right selects the danger button, enter starts the storm.
        screen.on_key(KeyEvent("x"))
        dialog = app.screen
        assert isinstance(dialog, DialogScreen)
        dialog.on_key(KeyEvent("right"))
        dialog.on_key(KeyEvent("enter"))
        session = app.onslaught_session
        assert session is not None
        assert screen.session is session
        snap = _wait_done(session)
        assert snap["state"] == "breached"
        assert snap["found_user"] == "admin"
        assert snap["found_pass"] == "s3cret"
        # Baseline + three attempts (admin:wrong, root:wrong, admin:s3cret).
        assert snap["attempts"] == 3
        assert screen._status()["found"] is True

        saved = list(onslaught.result_dir(app.paths).glob("breach-*.json"))
        assert len(saved) == 1
        assert stat.S_IMODE(saved[0].stat().st_mode) == 0o600
        payload = json.loads(saved[0].read_text(encoding="utf-8"))
        assert payload["username"] == "admin"
        assert payload["password"] == "s3cret"

        app.draw()
        assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
        app.screen.on_tick(30.0)
        app.draw()
        # The breach lands in the local activity feed.
        assert any(item.title == "Onslaught breach"
                   and "admin" in item.detail
                   for item in app.activity.recent(20))
        app.pop()
        screen.session = None
    finally:
        app.shutdown()


def test_panic_stop_cancels_onslaught(tmp_path, monkeypatch):
    from cinder.hardware import bluekey, mitm, plug, radio

    monkeypatch.setattr(radio, "cleanup", lambda log=None: None)
    monkeypatch.setattr(mitm, "running", lambda: False)
    monkeypatch.setattr(plug, "stop_from_panic", lambda paths: None)
    monkeypatch.setattr(bluekey, "stop_from_panic", lambda: None)
    app = App(sim=True, data_dir=tmp_path / "app")
    try:
        fake = FakeSession(_snap(running=True))
        app.onslaught_session = fake
        app.panic_stop()
        assert fake.stopped is True
        assert app.onslaught_session is None
    finally:
        app.shutdown()
