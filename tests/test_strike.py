"""Cinder Strike target parsing, checks, evidence and screen wiring."""

from __future__ import annotations

from types import SimpleNamespace

from cinder.app import App
from cinder.hardware import strike
from cinder.input.keys import KeyEvent
from cinder.screens.home import MODULES, _make_screen
from cinder.screens.strike import (StrikeFindingScreen, StrikeFindingsScreen,
                                   StrikeLiveScreen, StrikeScreen)


class FakeHeaders:
    def __init__(self, values=None):
        self.values = {key.lower(): value for key, value in (values or {}).items()}
        self.cookies = []

    def get(self, name, default=""):
        return self.values.get(name.lower(), default)

    def get_all(self, name):
        return self.cookies if name.lower() == "set-cookie" else []


class FakeResponse:
    def __init__(self, status=200, body=b"<title>Lab</title>", headers=None):
        self.status = status
        self.body = body
        self.headers = FakeHeaders(headers or {})

    def header(self, name):
        return self.headers.get(name)


def test_target_parse_and_normalization():
    target = strike.Target.parse("example.test")
    assert target.scheme == "https"
    assert target.port == 443
    assert target.base_url == "https://example.test"
    target = strike.Target.parse("http://10.0.0.5:8080/login")
    assert target.host == "10.0.0.5"
    assert target.port == 8080
    assert target.base_url == "http://10.0.0.5:8080"
    target = strike.Target.parse("10.0.0.5:3000")
    assert target.scheme == "http"
    assert target.base_url == "http://10.0.0.5:3000"
    assert target.explicit_scheme is False


def test_web_check_records_headers_cookies_and_tls(monkeypatch):
    session = strike.StrikeSession()
    session.target = strike.Target.parse("https://lab.test")
    response = FakeResponse(headers={
        "server": "Apache/2.4.49",
        "content-type": "text/html",
    })
    response.headers.cookies = ["session=abc"]
    monkeypatch.setattr(strike, "_fetch", lambda *a, **k: response)
    monkeypatch.setattr(strike, "_tls_info", lambda host, port: ("TLSv1.3", "TLS_AES_256_GCM_SHA384"))
    session._check_web()
    titles = {finding.title for finding in session.findings}
    assert "HTTP endpoint reachable" in titles
    assert "Server banner exposes version" in titles
    assert "Missing security headers" in titles
    assert "Weak cookie flags" in titles
    assert any(finding.title == "TLS endpoint" for finding in session.findings)


def test_exposure_check_does_not_store_body(monkeypatch):
    session = strike.StrikeSession()
    session.target = strike.Target.parse("https://lab.test")

    def fake_fetch(url, max_body=4096, timeout=8):
        return FakeResponse(status=200, body=b"SECRET=abc", headers={})

    monkeypatch.setattr(strike, "_fetch", fake_fetch)
    session._check_exposure()
    exposed = [f for f in session.findings if "environment" in f.title.lower()]
    assert exposed
    assert "manual review" in exposed[0].detail.lower()
    assert all("SECRET=abc" not in row for row in exposed[0].evidence)


def test_finding_note_and_report(tmp_path):
    paths = SimpleNamespace(data=tmp_path / "data")
    finding = strike.Finding("Exposed config", "high", "https://lab.test/.env",
                             "manual review", ["GET /.env", "status: 200"])
    path = strike.save_finding_note(paths, finding, "lab-env")
    assert path.is_file()
    assert "Exposed config" in path.read_text(encoding="utf-8")
    session = strike.StrikeSession()
    session.paths = paths
    session.target = strike.Target.parse("https://lab.test")
    session.findings = [finding]
    session.started = 1
    session._write_report()
    assert any("Cinder Strike report" in line for line in session.report_lines)
    assert session.graph_lines()


def test_web_failure_is_a_finding(monkeypatch):
    session = strike.StrikeSession()
    session.target = strike.Target.parse("https://lab.test")

    def fail(*_args, **_kwargs):
        raise strike.StrikeError("timed out")

    monkeypatch.setattr(strike, "_fetch", fail)
    session._check_web()
    assert any(f.title == "HTTP request failed" for f in session.findings)


def test_dashboard_html_contains_token_and_panels():
    page = strike._dashboard_html("secret-token")
    assert "secret-token" in page
    assert "CINDER STRIKE" in page
    assert "Attack graph" in page


def test_strike_screens_construct(tmp_path):
    assert any(row[0] == "strike" for row in MODULES)
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = StrikeScreen(app)
        assert isinstance(_make_screen(app, "strike"), StrikeScreen)
        app.push(screen)
        app.draw()
        labels = [item.label for item in screen.all_items]
        assert "Target" in labels
        assert "Start workflow" in labels
        assert "Findings" in labels
        session = app.strike_session
        session.target = strike.Target.parse("https://lab.test")
        session.findings = [strike.Finding("Test finding", "high", "https://lab.test",
                                           "detail", ["evidence"])]
        app.push(StrikeFindingsScreen(app))
        app.draw()
        app.push(StrikeFindingScreen(app, session.findings[0]))
        app.draw()
        live = StrikeLiveScreen(app)
        assert live.normalize_key(KeyEvent("f")).key == "f"
        app.push(live)
        app.draw()
        assert live.on_key(KeyEvent("f")) is True
        assert isinstance(app.screen, StrikeFindingsScreen)
    finally:
        app.shutdown()


def test_session_runs_phases_and_stops_dashboard(monkeypatch, tmp_path):
    calls = []

    class FakeDash:
        url = "http://test/?token=x"

        def start(self):
            calls.append("dashboard-start")

        def stop(self):
            calls.append("dashboard-stop")

    monkeypatch.setattr(strike, "StrikeDashboard", lambda _session: FakeDash())
    monkeypatch.setattr(strike.StrikeSession, "_scan_ports",
                        lambda self: calls.append("recon"))
    monkeypatch.setattr(strike.StrikeSession, "_check_web",
                        lambda self: calls.append("web"))
    monkeypatch.setattr(strike.StrikeSession, "_check_exposure",
                        lambda self: calls.append("exposure"))
    monkeypatch.setattr(strike.StrikeSession, "_write_report",
                        lambda self: calls.append("report"))
    paths = SimpleNamespace(data=tmp_path / "data")
    session = strike.StrikeSession()
    session.start(strike.Target.parse("https://lab.test"), paths)
    for _ in range(100):
        if not session.running:
            break
        import time
        time.sleep(0.02)
    assert session.status == "done"
    assert calls[:4] == ["dashboard-start", "recon", "web", "exposure"]
    assert "report" in calls
    assert "dashboard-stop" in calls


def test_web_check_finds_csp_cors_and_tech(monkeypatch):
    session = strike.StrikeSession()
    session.target = strike.Target.parse("http://lab.test")
    response = FakeResponse(body=b"<title>Lab</title><link href='/wp-content/x.css'>",
                            headers={"content-security-policy": "default-src * 'unsafe-inline'",
                                     "x-generator": "WordPress 6.4"})
    options = FakeResponse(status=204, headers={
        "allow": "GET, POST, OPTIONS",
        "access-control-allow-origin": "https://cinder.invalid",
        "access-control-allow-credentials": "true",
    })
    monkeypatch.setattr(strike, "_fetch", lambda *a, **k: response)
    monkeypatch.setattr(strike, "_request", lambda *a, **k: options)
    session._check_web()
    titles = {finding.title for finding in session.findings}
    assert "Weak Content-Security-Policy" in titles
    assert "CORS configuration" in titles
    assert "Technology fingerprint" in titles
    assert "Technology disclosure headers" in titles


def test_report_exports_markdown_json_and_html(tmp_path):
    paths = SimpleNamespace(data=tmp_path / "data")
    finding = strike.Finding("CORS configuration", "medium", "http://lab.test/",
                             "ACAO reflects origin", ["ACAO: x"])
    finding.remediation = "Restrict origins."
    session = strike.StrikeSession()
    session.paths = paths
    session.target = strike.Target.parse("http://lab.test")
    session.findings = [finding]
    session.started = 1
    session._write_report()
    assert session.report_lines
    data = session.report_json()
    assert data["risk"] in ("MEDIUM", "HIGH", "CRITICAL", "LOW", "INFO")
    assert data["findings"][0]["remediation"] == "Restrict origins."
    page = session.report_html()
    assert "Cinder Strike report" in page
    assert "CORS configuration" in page
    assert list((paths.data / "loot" / "strike").glob("strike-*.json"))
    assert list((paths.data / "loot" / "strike").glob("strike-*.html"))
