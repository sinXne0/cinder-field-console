"""Cinder 0.71 tests: Rogue AP/WIDS, API surface, mDNS IoT, rtl_433 sensors."""

from __future__ import annotations

import json
import socket
import stat
import struct
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

from cinder.app import App
from cinder.hardware import aftermath, mdns, posture, rfsensors, wids
from cinder.input.keys import KeyEvent
from cinder.screens.base import TextScreen
from cinder.screens.home import MODULES, _make_screen
from cinder.screens.iot import IotScreen
from cinder.screens.rfsensors import RfSensorsScreen
from cinder.screens.wids import WidsScreen


def _paths(tmp_path):
    return SimpleNamespace(data=tmp_path, cache=tmp_path / "cache")


# -- Rogue AP / WIDS --------------------------------------------------------

def _mac(text: str) -> bytes:
    return bytes.fromhex(text.replace(":", ""))


def _deauth_frame(src="AA:BB:CC:DD:EE:FF", bssid="11:22:33:44:55:66",
                  reason=7) -> bytes:
    header = (b"\xc0\x00" + b"\x00\x00" + _mac("FF:FF:FF:FF:FF:FF")
              + _mac(src) + _mac(bssid) + b"\x00\x00")
    return header + struct.pack("<H", reason)


def _disassoc_frame(src="AA:BB:CC:DD:EE:FF",
                    bssid="11:22:33:44:55:66") -> bytes:
    header = (b"\xa0\x00" + b"\x00\x00" + _mac("FF:FF:FF:FF:FF:FF")
              + _mac(src) + _mac(bssid) + b"\x00\x00")
    return header + struct.pack("<H", 8)


def _beacon_frame(bssid="11:22:33:44:55:66", ssid="LabNet",
                  channel=6) -> bytes:
    rsn = (b"\x01\x00" + b"\x00\x0f\xac\x04"
           + b"\x01\x00" + b"\x00\x0f\xac\x04"
           + b"\x01\x00" + b"\x00\x0f\xac\x02" + b"\x00\x00")
    ies = (b"\x00" + bytes([len(ssid)]) + ssid.encode()
           + b"\x01\x04\x82\x84\x8b\x96"
           + b"\x03\x01" + bytes([channel])
           + bytes([48, len(rsn)]) + rsn)
    header = (b"\x80\x00" + b"\x00\x00" + _mac("FF:FF:FF:FF:FF:FF")
              + _mac(bssid) + _mac(bssid) + b"\x00\x00")
    fixed = b"\x00" * 8 + struct.pack("<HH", 100, 0x0411)
    return header + fixed + ies


def test_wids_parse_management_frames():
    deauth = wids.parse_wids_frame(_deauth_frame())
    assert deauth["kind"] == "deauth"
    assert deauth["source"] == "aa:bb:cc:dd:ee:ff"
    assert deauth["bssid"] == "11:22:33:44:55:66"
    assert deauth["reason"] == 7
    disassoc = wids.parse_wids_frame(_disassoc_frame())
    assert disassoc["kind"] == "disassoc" and disassoc["reason"] == 8
    beacon = wids.parse_wids_frame(_beacon_frame())
    assert beacon["kind"] == "beacon"
    assert beacon["ssid"] == "LabNet"
    assert beacon["channel"] == "6"
    assert beacon["security"] == "WPA2"
    assert wids.parse_wids_frame(b"\xc0\x00short") is None


def test_wids_baseline_round_trip_and_detection(tmp_path):
    paths = _paths(tmp_path)
    rows = posture.parse_iw_scan_posture(
        """BSS 02:11:22:33:44:55(on wlan0)
\tfreq: 2437
\tsignal: -44.00 dBm
\tSSID: FIELD-LAB
\tDS Parameter set: channel 6
\tRSN:\t * Version: 1
\t\t * Group cipher: CCMP
\t\t * Pairwise ciphers: CCMP
\t\t * Authentication suites: SAE
\t\t * Capabilities: MFP-capable MFP-required (0x00cc)
""")
    path, count = wids.save_baseline(paths, rows)
    assert count == 1 and path.exists()
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    baseline = wids.load_baseline(paths)
    assert "02:11:22:33:44:55" in baseline
    assert baseline["02:11:22:33:44:55"]["ssid"] == "FIELD-LAB"
    assert wids.baseline_info(paths)["count"] == 1
    # Malformed baseline is ignored.
    path.write_text("{bad", encoding="utf-8")
    assert wids.load_baseline(paths) == {}

    base = {
        "02:11:22:33:44:55": {"ssid": "FIELD-LAB", "security": "WPA3",
                               "channel": "6"},
        "02:AA:BB:CC:DD:EE": {"ssid": "cinder-demo", "security": "WPA2/3",
                               "channel": "11"},
        "02:00:00:00:00:30": {"ssid": "warehouse", "security": "WPA2",
                               "channel": "1"},
    }
    current = [
        # Known BSSID downgraded WPA3 -> WPA2 and renamed.
        posture.ApPosture(bssid="02:11:22:33:44:55", ssid="FIELD-LAB-2",
                          security="WPA2", wpa2=True, channel="11",
                          dbm=-40, source="test"),
        # Evil twin: same SSID as a known BSSID, open, new BSSID.
        posture.ApPosture(bssid="02:11:22:33:44:66", ssid="FIELD-LAB",
                          security="open", channel="6", dbm=-50, source="test"),
        # New BSSID with same strong security (mesh/rogue) for known SSID.
        posture.ApPosture(bssid="02:11:22:33:44:77", ssid="cinder-demo",
                          security="WPA3", wpa2=True, wpa3=True, sae=True,
                          channel="11", dbm=-55, source="test"),
        # Known secure SSID downgraded.
        posture.ApPosture(bssid="02:00:00:00:00:30", ssid="warehouse",
                          security="WPA", wpa=True, channel="1", dbm=-60,
                          source="test"),
    ]
    alerts = wids.detect(current, base)
    kinds = {(row.kind, row.bssid) for row in alerts}
    assert ("ssid_changed", "02:11:22:33:44:55") in kinds
    assert ("security_downgrade", "02:11:22:33:44:55") in kinds
    assert ("evil_twin", "02:11:22:33:44:66") in kinds
    assert ("new_bssid", "02:11:22:33:44:77") in kinds
    assert ("security_downgrade", "02:00:00:00:00:30") in kinds
    assert alerts[0].severity in ("critical", "high")
    # Cross-check catches mixed security across current BSSIDs even without baseline.
    clustered = [
        posture.ApPosture(bssid="02:AA:00:00:00:01", ssid="SameNet",
                          security="WPA3", wpa3=True, sae=True, source="test"),
        posture.ApPosture(bssid="02:AA:00:00:00:02", ssid="SameNet",
                          security="open", source="test"),
    ]
    mixed = wids.detect(clustered, {})
    assert any(row.kind == "evil_twin_cluster" for row in mixed)
    text = "\n".join(wids.lines(alerts, base))
    assert "Evil twin" in text and "baseline BSSIDs: 3" in text


def test_wids_monitor_ingest_burst_and_beacon_downgrade():
    baseline = {
        "AA:BB:CC:DD:EE:01": {"ssid": "Office", "security": "WPA3",
                               "channel": "6"},
        "AA:BB:CC:DD:EE:02": {"ssid": "School", "security": "WPA2",
                               "channel": "1"},
    }
    monitor = wids.WidsMonitor(baseline=baseline)
    for _ in range(wids.DEAUTH_THRESHOLD):
        monitor._ingest({"kind": "deauth", "source": "DE:AD:BE:EF:00:01",
                         "bssid": "DE:AD:BE:EF:00:01"})
    for _ in range(wids.DISASSOC_THRESHOLD):
        monitor._ingest({"kind": "disassoc", "source": "DE:AD:BE:EF:00:02",
                         "bssid": "DE:AD:BE:EF:00:02"})
    monitor._ingest({"kind": "beacon", "bssid": "AA:BB:CC:DD:EE:01",
                     "ssid": "Office", "security": "open", "channel": "6"})
    monitor._ingest({"kind": "beacon", "bssid": "AA:BB:CC:DD:EE:09",
                     "ssid": "School", "security": "open", "channel": "1"})
    monitor._ingest({"kind": "beacon", "bssid": "AA:BB:CC:DD:EE:01",
                     "ssid": "Office-Evil", "security": "WPA3", "channel": "6"})
    snap = monitor.snapshot()
    assert snap["deauth"] == wids.DEAUTH_THRESHOLD
    assert snap["disassoc"] == wids.DISASSOC_THRESHOLD
    assert snap["beacons"] == 3
    kinds = {row["kind"] for row in snap["alerts"]}
    assert "deauth_flood" in kinds and "disassoc_flood" in kinds
    assert "security_downgrade" in kinds and "evil_twin" in kinds
    assert "ssid_changed" in kinds


def test_wids_screen_sim_monitor_analyze_and_panic(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = WidsScreen(app)
        app.replace_root(screen)
        screen.on_enter()
        app.draw()
        assert screen.scan_alerts
        labels = [item.label for item in screen.all_items]
        assert any("Evil twin" in label for label in labels)
        assert any("Start monitor WIDS" == label for label in labels)
        screen.on_key(KeyEvent("m"))
        assert app.wids_monitor is not None and app.wids_monitor.running
        app.screen.on_tick(time.monotonic() + 1.0)
        app.draw()
        assert any("Stop monitor WIDS" == item.label for item in screen.all_items)
        screen._save_baseline()
        assert wids.baseline_info(app.paths)["count"] >= 1
        report = next(item for item in screen.all_items if item.label == "Report")
        screen.on_activate(report)
        assert isinstance(app.screen, TextScreen)
        app.pop()
        alert_item = next(item for item in screen.all_items
                          if isinstance(item.data, wids.Alert))
        screen.on_activate(alert_item)
        assert isinstance(app.screen, TextScreen)
        app.pop()
        app.draw()
        assert app.canvas.image.size == (320, 170)
        app.panic_stop()
        assert app.wids_monitor is None
    finally:
        app.shutdown()


# -- API surface ------------------------------------------------------------

def test_extract_js_endpoints_and_openapi_and_graphql():
    js = """
    const a = "/api/users";
    const b = '/api/orders?limit=5';
    const c = "/graphql";
    const d = "https://other.test/api/ignore";
    const e = "https://lab.test/api/absolute";
    const f = "/static/app.css";
    const g = "/dashboard";
    const h = `/api/template/${id}`;
    fetch("/v1/status");
    """
    paths = aftermath.extract_js_endpoints(js, "http://lab.test/",
                                           "lab.test")
    assert "/api/users" in paths
    assert "/api/orders" in paths
    assert "/graphql" in paths
    assert "/api/absolute" in paths
    assert "/v1/status" in paths
    assert "/api/ignore" not in paths
    assert "/static/app.css" not in paths
    assert not any("${" in path for path in paths)
    doc = aftermath.parse_openapi(json.dumps({
        "openapi": "3.0.2", "info": {"title": "Lab API"},
        "paths": {"/api/users": {"get": {}, "post": {}},
                  "/api/orders": {"get": {}}},
    }))
    assert doc["title"] == "Lab API" and doc["version"] == "3.0.2"
    assert {row["path"] for row in doc["paths"]} == {"/api/users", "/api/orders"}
    yaml_doc = aftermath.parse_openapi(
        "openapi: 3.1.0\ninfo:\n  title: Y\npaths:\n  /api/a:\n    get: {}\n")
    assert yaml_doc["title"] == "Y" and yaml_doc["paths"][0]["path"] == "/api/a"
    assert aftermath.parse_openapi("not a spec") is None
    gql = aftermath.parse_graphql_json(json.dumps({"data": {"__schema": {
        "queryType": {"name": "Query", "fields": [{"name": "me"},
                                                   {"name": "orders"}]},
        "mutationType": {"name": "Mutation", "fields": [{"name": "create"}]},
        "types": [{"name": "Query"}, {"name": "Order"}],
    }}}))
    assert gql["ok"] and gql["queries"] == ["me", "orders"]
    assert gql["mutations"] == ["create"] and gql["type_count"] == 2
    assert aftermath.parse_graphql_json('{"data":{"__typename":"Query"}}')["typename"] == "Query"
    assert aftermath.parse_graphql_json(
        '{"errors":[{"message":"denied"}]}')["errors"] == ["denied"]


LOGIN = """<html><head><title>Sign in</title></head><body>
<form method="post" action="/login">
<input type="hidden" name="csrf" value="tok">
<input name="username"><input name="password" type="password">
<button type="submit">Sign in</button></form></body></html>"""

DASHBOARD = """<html><head><title>Dashboard</title></head><body>
<h1>Dashboard</h1>
<a href="/openapi.json">API docs</a>
<script src="/static/app.js"></script>
<script>const inlineApi = "/api/inline";</script>
<form method="post" action="/api/token"><input name="label"></form>
</body></html>"""

APP_JS = """
async function load(){
  fetch("/api/users");
  fetch('/api/orders?limit=5');
  const graph = "/graphql";
  const ignored = "/static/logo.png";
}
"""

OPENAPI = {
    "openapi": "3.0.2", "info": {"title": "Lab API"},
    "paths": {"/api/users": {"get": {}, "post": {}},
              "/api/orders": {"get": {}}},
}

GQL_RESPONSE = {"data": {"__schema": {
    "queryType": {"name": "Query", "fields": [{"name": "me"},
                                               {"name": "orders"}]},
    "mutationType": {"name": "Mutation", "fields": [{"name": "createOrder"}]},
    "types": [{"name": "Query"}, {"name": "Mutation"}, {"name": "Order"}],
}}}


class ApiLabState:
    def __init__(self):
        self.lock = threading.Lock()
        self.requests = []


def _api_handler(state: ApiLabState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def _send(self, status, body="", headers=None):
            raw = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            if raw:
                self.wfile.write(raw)

        def _authed(self):
            return "sid=ok" in (self.headers.get("Cookie") or "")

        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            with state.lock:
                state.requests.append(("GET", path, self._authed()))
            if path in ("/", "/login"):
                self._send(200, LOGIN)
                return
            if not self._authed():
                self._send(302, "", {"Location": "/"})
                return
            if path == "/dashboard":
                self._send(200, DASHBOARD)
            elif path == "/static/app.js":
                self._send(200, APP_JS, {"Content-Type": "application/javascript"})
            elif path == "/openapi.json":
                self._send(200, json.dumps(OPENAPI),
                           {"Content-Type": "application/json"})
            elif path == "/graphql":
                self._send(200, json.dumps(GQL_RESPONSE),
                           {"Content-Type": "application/json"})
            else:
                self._send(404, "not found")

        def do_POST(self):
            path = urllib.parse.urlsplit(self.path).path
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8", "replace")
            fields = urllib.parse.parse_qs(raw, keep_blank_values=True)
            with state.lock:
                state.requests.append(("POST", path, self._authed()))
            if path == "/login":
                if fields.get("username") == ["admin"] and \
                        fields.get("password") == ["s3cret"]:
                    self._send(302, "", {"Location": "/dashboard",
                                         "Set-Cookie": "sid=ok; Path=/"})
                else:
                    self._send(200, LOGIN)
                return
            self._send(404, "not found")

    return Handler


def test_aftermath_api_surface_end_to_end(tmp_path):
    state = ApiLabState()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _api_handler(state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    paths = _paths(tmp_path)
    try:
        session = aftermath.AftermathSession(
            paths, target=base + "/", username="admin", password="s3cret",
            max_pages=12, delay=0.0, timeout=2.0)
        ok, message = session.start()
        assert ok, message
        deadline = time.time() + 8
        snap = session.snapshot()
        while snap["running"] and time.time() < deadline:
            time.sleep(0.02)
            snap = session.snapshot()
        assert snap["state"] == "done", snap
        endpoints = {row["path"]: row["kind"] for row in snap["api_endpoints"]}
        assert endpoints.get("/api/users") in ("endpoint", "openapi")
        assert endpoints.get("/api/orders") in ("endpoint", "openapi")
        assert endpoints.get("/api/inline") == "endpoint"
        assert endpoints.get("/api/token") == "form"
        assert endpoints.get("/graphql") == "graphql"
        assert snap["openapi"] and snap["openapi"][0]["title"] == "Lab API"
        assert {row["path"] for row in snap["openapi"][0]["paths"]} == {
            "/api/users", "/api/orders"}
        assert snap["graphql"]
        server_info = snap["graphql"][0]
        assert server_info["url"].endswith("/graphql")
        assert "me" in server_info["queries"]
        assert "createOrder" in server_info["mutations"]
        assert any(url.endswith("/static/app.js") for url in snap["js_files"])
        assert snap["api_total"] >= 5
        saved = list(aftermath.result_dir(paths).glob("sitemap-*.json"))
        assert saved
        raw = saved[-1].read_text(encoding="utf-8")
        assert "s3cret" not in raw
        payload = json.loads(raw)
        assert payload["api"]["endpoints_count"] >= 5
        assert payload["api"]["openapi"][0]["title"] == "Lab API"
    finally:
        server.shutdown()
        server.server_close()


def test_aftermath_screen_api_view(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = _make_screen(app, "aftermath")
        app.replace_root(screen)
        snapshot = aftermath.idle_status()
        snapshot.update({
            "api_total": 2,
            "api_endpoints": [
                {"path": "/api/users", "kind": "endpoint", "source": "/app.js"},
                {"path": "/graphql", "kind": "graphql", "source": "/app.js"},
            ],
            "openapi": [{"url": "http://lab/openapi.json", "title": "Lab",
                         "version": "3.0", "paths": [
                             {"path": "/api/users", "methods": ["GET"]}]}],
            "graphql": [{"url": "http://lab/graphql", "query_type": "Query",
                         "mutation_type": "Mutation", "queries": ["me"],
                         "mutations": ["create"], "types": ["Query"],
                         "type_count": 5, "errors": [], "typename": ""}],
            "js_files": ["http://lab/app.js"],
        })

        class Fake:
            running = False

            def snapshot(self):
                return snapshot

        screen.session = Fake()
        assert ("a", "API") in screen.hints()
        assert screen.on_key(KeyEvent("a"))
        assert isinstance(app.screen, TextScreen)
        text = "\n".join(app.screen.lines)
        assert "/api/users" in text and "Lab (3.0)" in text and "create" in text
        app.pop()
        app.draw()
        assert app.canvas.image.size == (320, 170)
    finally:
        app.shutdown()


# -- mDNS / Matter / Thread -------------------------------------------------

def _rr(name, rtype, rdata):
    return (mdns.encode_name(name)
            + struct.pack("!HHIH", rtype, 1, 120, len(rdata)) + rdata)


def _txt(entries):
    out = b""
    for entry in entries:
        raw = entry.encode()
        out += bytes([len(raw)]) + raw
    return out


def _mdns_response():
    instance = "Cinder Light._matterc._udp.local"
    host = "cinder-light.local"
    records = [
        _rr("_matterc._udp.local", 12, mdns.encode_name(instance)),
        _rr(instance, 33,
            struct.pack("!HHH", 0, 0, 5540) + mdns.encode_name(host)),
        _rr(instance, 16,
            _txt(["D=3840", "VP=0xFFF1+8001", "DN=Cinder Light"])),
        _rr(host, 1, socket.inet_aton("192.168.1.50")),
        _rr("_meshcop._udp.local", 12,
            mdns.encode_name("OTBR._meshcop._udp.local")),
        _rr("OTBR._meshcop._udp.local", 33,
            struct.pack("!HHH", 0, 0, 49191) + mdns.encode_name("otbr.local")),
        _rr("OTBR._meshcop._udp.local", 16, _txt(["nn=FieldNet", "tv=1.4"])),
        _rr("otbr.local", 1, socket.inet_aton("192.168.1.2")),
    ]
    header = struct.pack("!HHHHHH", 0, 0x8400, 0, len(records), 0, 0)
    return header + b"".join(records)


def test_mdns_query_parse_compression_and_build_services():
    query = mdns.build_query(["_matterc._udp.local"])
    assert query[:2] == b"\x00\x00"
    assert struct.unpack_from("!H", query, 4)[0] == 1
    raw = _mdns_response()
    message = mdns.parse_message(raw)
    assert len(message["records"]) == 8
    rows = mdns.build_services(message["records"])
    by_name = {row.name: row for row in rows}
    light = by_name["Cinder Light._matterc._udp.local"]
    assert light.category == "Matter"
    assert light.service == "_matterc._udp.local"
    assert light.port == 5540 and light.ipv4 == ["192.168.1.50"]
    assert light.txt["D"] == "3840" and light.txt["VP"] == "0xFFF1+8001"
    assert "3840" in light.detail
    otbr = by_name["OTBR._meshcop._udp.local"]
    assert otbr.category == "Thread" and otbr.port == 49191
    assert otbr.txt["nn"] == "FieldNet"
    stats = mdns.summary(rows)
    assert stats["matter"] == 1 and stats["thread"] == 1
    # DNS name compression pointer: second name points at offset 12.
    compressed = struct.pack("!HHHHHH", 0, 0x8400, 0, 1, 0, 0)
    compressed += _rr("_hap._tcp.local", 12, b"")[:-0]
    # Build a simple compression case: label at offset 12, PTR rdata pointer to it.
    label = mdns.encode_name("x._hap._tcp.local")
    question_like = label + struct.pack("!HHIH", 12, 1, 60, 2) + b"\xc0\x0c"
    msg2 = struct.pack("!HHHHHH", 0, 0x8400, 0, 1, 0, 0) + question_like
    parsed = mdns.parse_message(msg2)
    assert parsed["records"][0]["data"] == "x._hap._tcp.local"


def test_mdns_save_and_screen_sim_flow(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = IotScreen(app)
        app.replace_root(screen)
        assert isinstance(screen, IotScreen)
        assert len(screen.rows) == 5
        assert screen.stats["matter"] == 1 and screen.stats["thread"] == 1
        app.draw()
        labels = [item.label for item in screen.all_items]
        assert any("Matter: Cinder Light" in label for label in labels)
        assert any("Thread:" in label for label in labels)
        screen.on_key(KeyEvent("e"))
        saved = list((app.paths.data / "loot" / "iot").glob("discovery-*.json"))
        assert len(saved) == 1
        assert stat.S_IMODE(saved[0].stat().st_mode) == 0o600
        payload = json.loads(saved[0].read_text(encoding="utf-8"))
        assert payload["summary"]["total"] == 5
        item = next(item for item in screen.all_items
                    if isinstance(item.data, mdns.ServiceRecord))
        screen.on_activate(item)
        assert isinstance(app.screen, TextScreen)
        app.pop()
        screen.on_key(KeyEvent("s"))
        app.draw()
        assert app.canvas.image.size == (320, 170)
    finally:
        app.shutdown()
    report = "\n".join(mdns.lines(mdns.sim_services()))
    assert "Matter" in report and "Thread" in report and "HomeKit" in report
    assert any(row[0] == "iot" and row[4] == "network" for row in MODULES)


# -- rtl_433 RF sensors -----------------------------------------------------

def test_rfsensors_parse_and_helpers(tmp_path):
    lines = [
        json.dumps({"time": "2026-12-24 12:00:01", "model": "Acurite-986",
                    "id": 123, "channel": "A", "freq": "433.92",
                    "rssi": -61.5, "snr": 12.0, "temperature_C": 21.5,
                    "humidity": 48, "battery_ok": 1}),
        "not json",
        json.dumps({"model": "Schrader-TPMS", "id": "0x4a2b", "freq": "315",
                    "rssi": -58, "temperature_C": 27.0,
                    "pressure_kPa": 235.0}),
        json.dumps({"model": "Interlogix-Security", "id": "0x0a",
                    "code": "0x5c1a2", "command": "open", "tamper": 0}),
        "{}",
    ]
    rows = rfsensors.parse_rtl433_lines(lines)
    assert len(rows) == 3
    weather, tpms, remote = rows
    assert weather.kind == "Weather" and weather.temperature_c == 21.5
    assert weather.humidity == 48 and weather.battery_ok is True
    assert "21.5°C" in weather.detail and "123" in weather.display
    assert tpms.kind == "TPMS" and tpms.extras["pressure_kPa"] == 235.0
    assert remote.kind == "Remote" and remote.code == "0x5c1a2"
    assert rfsensors.parse_line("bad") is None
    argv = rfsensors.rtl433_argv("433.92M")
    assert argv[:7] == ["rtl_433", "-f", "433.92M", "-F", "json", "-M",
                        "time:iso"]
    assert "-R" not in argv and "-T" not in argv
    assert "-R" in rfsensors.rtl433_argv("315M", protocols="42")
    assert "-T" in rfsensors.rtl433_argv("315M", timeout=30)
    paths = _paths(tmp_path)
    path = rfsensors.save_readings(paths, rows, "433.92M")
    assert path.exists() and stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["count"] == 3 and payload["freq"] == "433.92M"
    reloaded = rfsensors.load_readings(
        [row.as_dict() for row in rows])
    assert len(reloaded) == 3 and reloaded[0].model == "Acurite-986"
    report = "\n".join(rfsensors.lines(rows, "433.92M"))
    assert "Weather" in report and "TPMS" in report


class _FakeStdout:
    def __init__(self, lines):
        self._lines = list(lines)

    def __iter__(self):
        return iter(self._lines)

    def close(self):
        pass


class _FakeProc:
    def __init__(self, lines):
        self.stdout = _FakeStdout(lines)
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.returncode = 0
        return 0

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def kill(self):
        self.terminated = True
        self.returncode = -9


def test_rfsensors_session_reads_rtl433_json(tmp_path, monkeypatch):
    lines = [
        json.dumps({"model": "Fineoffset-WH24", "id": 77, "channel": "1",
                    "temperature_C": 19.8, "humidity": 52}) + "\n",
        "Diagnostic: using device 0\n",
        json.dumps({"model": "Fineoffset-WH24", "id": 77, "channel": "1",
                    "temperature_C": 20.1, "humidity": 51}) + "\n",
    ]
    created = {}

    def fake_popen(argv, **kwargs):
        created["argv"] = argv
        return _FakeProc(lines)

    monkeypatch.setattr(rfsensors, "tool", lambda name: "/usr/bin/rtl_433")
    monkeypatch.setattr(rfsensors.subprocess, "Popen", fake_popen)
    session = rfsensors.SensorSession(freq="433.92M")
    session.start()
    deadline = time.time() + 2
    while session._thread is not None and session._thread.is_alive() \
            and time.time() < deadline:
        time.sleep(0.01)
    snap = session.snapshot()
    assert snap["packets"] == 2
    assert len(snap["readings"]) == 1
    assert snap["readings"][0]["temperature_c"] == 20.1
    assert snap["state"] == "stopped"
    assert created["argv"][:3] == ["rtl_433", "-f", "433.92M"]
    paths = _paths(tmp_path)
    exported = rfsensors.save_readings(
        paths, rfsensors.load_readings(snap["readings"]), "433.92M")
    assert exported.exists()


def test_rfsensors_screen_sim_capture_band_export_and_panic(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = RfSensorsScreen(app)
        app.replace_root(screen)
        app.draw()
        assert len(screen.readings) == 4
        labels = [item.label for item in screen.all_items]
        assert any("Acurite-986" in label for label in labels)
        screen.on_key(KeyEvent("x"))
        assert app.rf_sensor_session is not None
        screen.on_key(KeyEvent("f"))
        assert screen.freq == "315M"
        assert app.rf_sensor_session is None
        screen.on_key(KeyEvent("x"))
        assert app.rf_sensor_session is not None
        screen.on_key(KeyEvent("e"))
        saved = list((app.paths.data / "loot" / "rf433").glob("sensors-*.json"))
        assert len(saved) == 1
        item = next(item for item in screen.all_items
                    if isinstance(item.data, rfsensors.SensorReading))
        screen.on_activate(item)
        assert isinstance(app.screen, TextScreen)
        app.pop()
        app.draw()
        assert app.canvas.image.size == (320, 170)
        app.panic_stop()
        assert app.rf_sensor_session is None
        assert any(row[0] == "rfsensors" and row[4] == "field"
                   for row in MODULES)
    finally:
        app.shutdown()


def test_new_modules_register_and_construct(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        expected = {"wids": "field", "iot": "network", "rfsensors": "field"}
        for key, category in expected.items():
            assert any(row[0] == key and row[4] == category
                       for row in MODULES)
            screen = _make_screen(app, key)
            assert screen is not None
            app.replace_root(screen)
            app.draw()
            assert app.canvas.image.size == (320, 170)
    finally:
        app.shutdown()
