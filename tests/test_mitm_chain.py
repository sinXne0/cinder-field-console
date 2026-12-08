"""One-tap chain defaults and rollback tests."""

from __future__ import annotations

import pytest

from cinder.hardware import mitm


class FakeProc:
    def __init__(self, pid: int, code=None):
        self.pid = pid
        self._code = code
        self.terminated = False

    def poll(self):
        return self._code

    def terminate(self):
        self.terminated = True
        self._code = 0

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self._code = -9

    def join(self, timeout=None):
        return None


@pytest.fixture(autouse=True)
def clean_session():
    mitm._SESSION = None
    yield
    mitm._SESSION = None


def test_chain_defaults_pick_gateway_and_first_cached_neighbour(monkeypatch):
    monkeypatch.setattr(mitm, "interfaces", lambda: [
        {"name": "wlan0", "carrier": True, "default": True},
        {"name": "eth0", "carrier": True, "default": False},
    ])
    monkeypatch.setattr(mitm, "gateway", lambda iface: "10.0.0.1")
    monkeypatch.setattr(mitm, "interface", lambda name: {
        "ipv4": "10.0.0.10", "cidr": "10.0.0.10/24"})
    monkeypatch.setattr(mitm, "neighbors", lambda iface: [
        {"ip": "10.0.0.1", "mac": "aa:bb:cc:dd:ee:01"},
        {"ip": "10.0.0.10", "mac": "aa:bb:cc:dd:ee:10"},
        {"ip": "10.0.0.5", "mac": "aa:bb:cc:dd:ee:05"},
    ])

    defaults = mitm.chain_defaults()
    assert defaults["iface"] == "wlan0"
    assert defaults["gateway"] == "10.0.0.1"
    assert defaults["target"] == "10.0.0.5"
    assert defaults["ready"] is True
    assert [row["ip"] for row in defaults["neighbors"]] == ["10.0.0.5"]


def test_chain_defaults_report_not_ready_without_a_neighbour(monkeypatch):
    monkeypatch.setattr(mitm, "interfaces", lambda: [
        {"name": "eth0", "carrier": True, "default": True}])
    monkeypatch.setattr(mitm, "gateway", lambda iface: "10.0.0.1")
    monkeypatch.setattr(mitm, "interface", lambda name: {
        "ipv4": "10.0.0.10", "cidr": "10.0.0.10/24"})
    monkeypatch.setattr(mitm, "neighbors", lambda iface: [])

    defaults = mitm.chain_defaults()
    assert defaults["target"] == ""
    assert defaults["ready"] is False


def test_start_chain_forwards_detected_defaults(monkeypatch):
    calls = []

    monkeypatch.setattr(mitm, "chain_defaults", lambda: {
        "iface": "wlan0", "gateway": "10.0.0.1",
        "target": "10.0.0.5", "ready": True})

    def fake_start(paths, iface, target, gateway, **kwargs):
        calls.append((paths, iface, target, gateway, kwargs))
        return mitm.Session(iface=iface, target_ip=target,
                            gateway_ip=gateway, running=True,
                            chain=kwargs.get("chain", False))

    monkeypatch.setattr(mitm, "start", fake_start)
    session = mitm.start_chain("paths", capture=True, harvest=True)
    assert session.chain is True
    assert calls == [("paths", "wlan0", "10.0.0.5", "10.0.0.1",
                      {"capture": True, "harvest": True, "chain": True})]


def test_start_chain_refuses_without_a_target(monkeypatch):
    monkeypatch.setattr(mitm, "chain_defaults", lambda: {
        "iface": "eth0", "gateway": "10.0.0.1",
        "target": "", "ready": False})
    with pytest.raises(mitm.MitmError, match="Discover hosts"):
        mitm.start_chain("paths")


def test_rollback_restores_forwarding_and_stops_processes(monkeypatch, tmp_path):
    writes = []
    monkeypatch.setattr(mitm, "_write_forward",
                        lambda value: writes.append(value) or True)
    core = [FakeProc(1), FakeProc(2)]
    session = mitm.Session(
        iface="eth0", running=True, previous_forward="1", procs=core,
        log_path=str(tmp_path / "mitm.log"), chain=True)

    mitm._teardown(session, "test")

    assert session.running is False
    assert writes == ["1"]
    assert all(proc.terminated for proc in core)
    assert session.procs == []


def test_teardown_is_idempotent(monkeypatch, tmp_path):
    writes = []
    monkeypatch.setattr(mitm, "_write_forward",
                        lambda value: writes.append(value) or True)
    session = mitm.Session(iface="eth0", running=True, previous_forward="0",
                           procs=[FakeProc(1)],
                           log_path=str(tmp_path / "mitm.log"))

    mitm._teardown(session, "first")
    mitm._teardown(session, "second")

    assert writes == ["0"]
