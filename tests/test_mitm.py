"""ARP MITM command, parsing and session lifecycle tests."""

from __future__ import annotations

import os
import stat

import pytest

from cinder.hardware import mitm


class FakeProc:
    def __init__(self, pid: int, argv: list[str]):
        self.pid = pid
        self.argv = argv
        self._code = None
        self.terminated = False
        self.killed = False

    def poll(self):
        return self._code

    def terminate(self):
        self.terminated = True
        self._code = 0

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.killed = True
        self._code = -9


class FakeReader(FakeProc):
    def __init__(self, pid: int, argv: list[str], lines: list[str] | None = None):
        super().__init__(pid, argv)
        self.stdout = iter(lines or [])


@pytest.fixture(autouse=True)
def clean_session():
    mitm._SESSION = None
    yield
    mitm._SESSION = None


def test_arpspoof_argv_poisons_both_directions():
    first, second = mitm.arpspoof_argv("eth0", "10.0.0.5", "10.0.0.1")
    assert first == ["arpspoof", "-i", "eth0", "-t", "10.0.0.5", "10.0.0.1"]
    assert second == ["arpspoof", "-i", "eth0", "-t", "10.0.0.1", "10.0.0.5"]


def test_capture_argv_writes_a_pcap():
    argv = mitm.capture_argv("eth0", __import__("pathlib").Path("/tmp/a.pcap"))
    assert argv[:5] == ["tcpdump", "-i", "eth0", "-n", "-s"]
    assert argv[argv.index("-w") + 1] == "/tmp/a.pcap"
    assert "-U" in argv


def test_traffic_argv_is_a_line_buffered_summary():
    argv = mitm.traffic_argv("eth0", "10.0.0.5")
    assert argv[:2] == ["tcpdump", "-i"]
    assert "eth0" in argv
    assert "-l" in argv and "-q" in argv and "-t" in argv
    assert argv[argv.index("host") + 1] == "10.0.0.5"
    assert "-w" not in argv


def test_traffic_loop_fills_feed_and_log(tmp_path):
    class Paths:
        data = tmp_path

    key = mitm.capture_argv("eth0", tmp_path / "unused.pcap")  # any argv
    saved = tmp_path / "traffic.log"
    sess = mitm.Session(iface="eth0", traffic=True, traffic_saved=str(saved),
                        traffic_proc=FakeReader(7, key,
                                                ["10.0.0.5.443 > 10.0.0.1.5000: tcp 0",
                                                 "10.0.0.1.5000 > 10.0.0.5.443: tcp 0"]))
    mitm._traffic_loop(sess)
    assert list(sess.traffic_lines) == [
        "10.0.0.5.443 > 10.0.0.1.5000: tcp 0",
        "10.0.0.1.5000 > 10.0.0.5.443: tcp 0",
    ]
    assert sess.traffic_count == 2
    assert saved.read_text(encoding="utf-8").count("\n") == 2
    assert stat.S_IMODE(os.stat(saved).st_mode) == 0o600


def test_neighbors_filter_and_order(monkeypatch):
    monkeypatch.setattr(mitm, "_ip_json", lambda *args: [
        {"dst": "10.0.0.9", "lladdr": "AA:BB:CC:DD:EE:09", "state": ["STALE"]},
        {"dst": "10.0.0.2", "lladdr": "AA:BB:CC:DD:EE:02", "state": ["REACHABLE"]},
        {"dst": "10.0.0.3", "state": ["FAILED"]},
        {"dst": "10.0.0.4", "lladdr": "AA:BB:CC:DD:EE:04", "state": ["INCOMPLETE"]},
        {"dst": "fe80::1", "lladdr": "AA:BB:CC:DD:EE:06", "state": ["REACHABLE"]},
    ])
    rows = mitm.neighbors("eth0")
    assert [row["ip"] for row in rows] == ["10.0.0.2", "10.0.0.9"]
    assert rows[0]["mac"] == "aa:bb:cc:dd:ee:02"


def test_interfaces_skip_virtual_monitor_and_empty(monkeypatch):
    def fake_ip(*args):
        if args[:2] == ("route", "show"):
            return [{"dev": "eth0", "gateway": "10.0.0.1"}]
        return [
            {"ifname": "lo", "addr_info": [{"family": "inet", "local": "127.0.0.1",
                                            "prefixlen": 8}]},
            {"ifname": "docker0", "addr_info": [{"family": "inet",
                                                "local": "172.17.0.1",
                                                "prefixlen": 16}]},
            {"ifname": "eth0", "addr_info": [{"family": "inet", "local": "10.0.0.10",
                                             "prefixlen": 24}]},
            {"ifname": "wlan0mon", "addr_info": [{"family": "inet",
                                                 "local": "10.0.0.20",
                                                 "prefixlen": 24}]},
            {"ifname": "wlan0", "addr_info": [{"family": "inet", "local": "10.0.0.30",
                                              "prefixlen": 24}]},
            {"ifname": "eth1", "addr_info": []},
        ]

    monkeypatch.setattr(mitm, "_ip_json", fake_ip)
    monkeypatch.setattr(mitm, "_read", lambda path, default="": (
        "1" if path.endswith("/carrier") else
        "aa:bb:cc:dd:ee:ff" if path.endswith("/address") else default))

    rows = mitm.interfaces()
    assert [row["name"] for row in rows] == ["eth0", "wlan0"]
    assert rows[0]["default"] is True
    assert rows[1]["wireless"] is True


def test_start_and_stop_lifecycle(monkeypatch, tmp_path):
    class Paths:
        data = tmp_path

    procs: list[FakeProc] = []
    readers: list[FakeReader] = []
    writes: list[str] = []

    def spawn(argv, handle):
        proc = FakeProc(1000 + len(procs), argv)
        procs.append(proc)
        return proc

    def spawn_reader(argv):
        proc = FakeReader(2000 + len(readers), argv,
                          ["10.0.0.5.443 > 10.0.0.1.5000: tcp 0"])
        readers.append(proc)
        return proc

    monkeypatch.setattr(mitm, "_spawn", spawn)
    monkeypatch.setattr(mitm, "_spawn_reader", spawn_reader)
    monkeypatch.setattr(mitm, "_iface_exists", lambda name: True)
    monkeypatch.setattr(mitm, "tool", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(mitm, "resolve_mac", lambda iface, ip: "aa:bb:cc:dd:ee:ff")
    monkeypatch.setattr(mitm, "_read_forward", lambda: "0")
    monkeypatch.setattr(mitm, "_write_forward",
                        lambda value: writes.append(value) or True)
    monkeypatch.setattr(mitm, "interface",
                        lambda name: {"ipv4": "10.0.0.10",
                                      "cidr": "10.0.0.10/24"})

    session = mitm.start(Paths(), "eth0", "10.0.0.5", "10.0.0.1")
    assert session.running is True
    assert len(session.procs) == 3
    assert len(readers) == 1
    assert writes == ["1"]
    assert mitm.running() is True
    assert session.capture_path.endswith(".pcap")
    assert session.traffic is True
    assert session.traffic_saved.endswith(".log")
    assert (mitm.loot_dir(Paths()) / "state.json").is_file()
    assert stat.S_IMODE(os.stat(session.log_path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(session.capture_path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(session.traffic_saved).st_mode) == 0o600

    mitm.stop()
    assert mitm.running() is False
    assert writes[-1] == "0"
    assert all(proc.terminated for proc in procs)
    assert readers[0].terminated is True
    assert session.traffic is False
    assert not (mitm.loot_dir(Paths()) / "state.json").exists()


def test_traffic_clear_empties_the_feed(monkeypatch):
    mitm._SESSION = mitm.Session(traffic_lines=mitm.deque(["a", "b"]))
    mitm.traffic_clear()
    assert mitm.traffic_copy() == []


def test_start_rejects_identical_endpoints(monkeypatch, tmp_path):
    class Paths:
        data = tmp_path

    monkeypatch.setattr(mitm, "_iface_exists", lambda name: True)
    monkeypatch.setattr(mitm, "tool", lambda name: "/usr/bin/" + name)
    with pytest.raises(mitm.MitmError, match="differ"):
        mitm.start(Paths(), "eth0", "10.0.0.1", "10.0.0.1")


def test_start_rejects_off_subnet_endpoints(monkeypatch, tmp_path):
    class Paths:
        data = tmp_path

    monkeypatch.setattr(mitm, "_iface_exists", lambda name: True)
    monkeypatch.setattr(mitm, "tool", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(mitm, "interface",
                        lambda name: {"ipv4": "10.0.0.10",
                                      "cidr": "10.0.0.10/24"})
    with pytest.raises(mitm.MitmError, match="must be on"):
        mitm.start(Paths(), "eth0", "192.168.1.5", "192.168.1.1")


def test_start_rejects_unresolved_target(monkeypatch, tmp_path):
    class Paths:
        data = tmp_path

    monkeypatch.setattr(mitm, "_iface_exists", lambda name: True)
    monkeypatch.setattr(mitm, "tool", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(mitm, "resolve_mac", lambda iface, ip: "")
    monkeypatch.setattr(mitm, "interface",
                        lambda name: {"ipv4": "10.0.0.10"})
    with pytest.raises(mitm.MitmError, match="cannot resolve"):
        mitm.start(Paths(), "eth0", "10.0.0.5", "10.0.0.1")


def test_recover_restores_forward_and_removes_state(monkeypatch, tmp_path):
    class Paths:
        data = tmp_path

    root = mitm.loot_dir(Paths())
    (root / "state.json").write_text(
        '{"previous_forward": "0", "pids": []}', encoding="utf-8")
    writes: list[str] = []
    monkeypatch.setattr(mitm, "_write_forward",
                        lambda value: writes.append(value) or True)

    assert mitm.recover(Paths()) is True
    assert writes == ["0"]
    assert not (root / "state.json").exists()


def test_home_has_mitm_card():
    from cinder.screens.home import MODULES

    assert any(row[0] == "mitm" for row in MODULES)
