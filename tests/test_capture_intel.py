"""Capture-intel parsing, argv and analysis tests."""

from __future__ import annotations

import io
import json
import os
import stat
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from cinder.hardware import capture_intel, mitm


def row(**values) -> str:
    return "\t".join(str(values.get(name, "")) for name in capture_intel.FIELDS)


def test_tshark_argv_extracts_the_intel_fields(tmp_path):
    path = tmp_path / "capture-1.pcap"
    argv = capture_intel.tshark_argv(path)
    assert argv[:4] == ["tshark", "-r", str(path), "-n"]
    assert argv[argv.index("-T") + 1] == "fields"
    assert "dns.qry.name" in argv
    assert "tls.handshake.extensions_server_name" in argv
    assert "tls.handshake.ja3" in argv
    assert "tls.handshake.ja3s" in argv
    assert "http.request.method" in argv
    assert "http.host" in argv


def test_parse_collects_dns_sni_http_and_ja3():
    text = "\n".join([
        row(**{"frame.time_epoch": "1", "ip.src": "10.0.0.5",
               "dns.qry.name": "example.com"}),
        row(**{"frame.time_epoch": "2", "ip.src": "10.0.0.5",
               "ip.dst": "93.184.216.34",
               "tls.handshake.extensions_server_name": "api.example.com",
               "tls.handshake.ja3": "ja3-abc",
               "tls.handshake.ja3s": "ja3s-abc"}),
        row(**{"frame.time_epoch": "3", "ip.src": "10.0.0.5",
               "ip.dst": "93.184.216.34",
               "http.request.method": "GET",
               "http.request.full_uri": "http://example.com/login",
               "http.request.uri": "/login", "http.host": "example.com",
               "http.user_agent": "Mozilla"}),
        "",
    ])
    intel = capture_intel.parse_text(text)
    data = intel.as_dict(Path("/loot/capture-1.pcap"))
    assert data["packets"] == 3
    assert data["dns"] == [{"name": "example.com", "count": 1}]
    assert data["tls"]["sni"] == [{"name": "api.example.com", "count": 1}]
    assert data["tls"]["ja3"][0]["hash"] == "ja3-abc"
    assert data["tls"]["ja3"][0]["clients"] == ["10.0.0.5"]
    assert data["tls"]["ja3s"][0]["hash"] == "ja3s-abc"
    assert data["http"]["hosts"] == [{"name": "example.com", "count": 1}]
    request = data["http"]["requests"][0]
    assert request["method"] == "GET"
    assert request["url"] == "http://example.com/login"
    assert request["host"] == "example.com"
    assert data["clients"][0] == {
        "ip": "10.0.0.5", "packets": 3, "dns": ["example.com"],
        "sni": ["api.example.com"], "hosts": ["example.com"],
    }


def test_parse_builds_a_url_from_host_and_uri():
    text = row(**{"frame.time_epoch": "4", "ip.src": "10.0.0.5",
                  "http.request.method": "POST",
                  "http.request.uri": "/api", "http.host": "lab.test"})
    data = capture_intel.parse_text(text).as_dict(Path("/x.pcap"))
    assert data["http"]["requests"][0]["url"] == "http://lab.test/api"


def test_format_lines_has_counts_and_sections():
    intel = capture_intel.parse_text(row(
        **{"frame.time_epoch": "1", "ip.src": "10.0.0.5",
           "dns.qry.name": "example.com",
           "tls.handshake.extensions_server_name": "example.com"}))
    lines = capture_intel.format_lines(intel.as_dict(Path("/x.pcap")))
    assert lines[0] == "# capture intel"
    assert any("packets  1" in line for line in lines)
    assert any(line == "# dns queries" for line in lines)
    assert any(line == "# tls server names" for line in lines)


def test_captures_are_loot_scoped(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    root = mitm.loot_dir(paths)
    (root / "capture-a.pcap").write_bytes(b"pcap")
    (root / "notes.txt").write_text("not a pcap", encoding="utf-8")
    outside = tmp_path / "outside.pcap"
    outside.write_bytes(b"pcap")

    assert [path.name for path in capture_intel.captures(paths)] == [
        "capture-a.pcap"]
    with pytest.raises(capture_intel.CaptureIntelError, match="outside"):
        capture_intel._scoped(outside, paths)


class FakeJob:
    def __init__(self):
        self.lines: list[str] = []
        self.progress_value = 0.0
        self.progress_text = ""
        self.cancel_event = threading.Event()

    def log(self, line):
        self.lines.append(str(line))

    def progress(self, fraction, text=""):
        self.progress_value = fraction
        self.progress_text = text


class FakeProc:
    def __init__(self, argv, **kwargs):
        self.argv = argv
        self.pid = 4242
        self.returncode = 0
        self.stdout = io.StringIO(row(
            **{"frame.time_epoch": "1", "ip.src": "10.0.0.5",
               "dns.qry.name": "example.com"}) + "\n")
        self.stderr = io.StringIO("")

    def wait(self, timeout=None):
        return self.returncode


def test_analyze_writes_private_intel_json(monkeypatch, tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    root = mitm.loot_dir(paths)
    pcap = root / "capture-1.pcap"
    pcap.write_bytes(b"")

    monkeypatch.setattr(capture_intel, "available", lambda: True)
    monkeypatch.setattr(capture_intel.subprocess, "Popen", FakeProc)

    job = FakeJob()
    result = capture_intel.analyze(job, pcap, paths)
    assert result is not None
    output = Path(result["file"])
    assert output.parent == root
    assert output.name.startswith("intel-") and output.suffix == ".json"
    assert stat.S_IMODE(os.stat(output).st_mode) == 0o600
    saved = json.loads(output.read_text(encoding="utf-8"))
    assert saved["packets"] == 1
    assert saved["dns"][0]["name"] == "example.com"
    assert any(line.startswith("+ wrote ") for line in job.lines)


def test_analyze_rejects_a_missing_capture(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    missing = mitm.loot_dir(paths) / "missing.pcap"
    with pytest.raises(capture_intel.CaptureIntelError, match="no longer exists"):
        capture_intel.analyze(FakeJob(), missing, paths)
