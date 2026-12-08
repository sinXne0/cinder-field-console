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
    argv = mitm.traffic_argv("eth0", "host 10.0.0.5 and port 443")
    assert argv[:2] == ["tcpdump", "-i"]
    assert "eth0" in argv
    assert "-l" in argv and "-q" in argv and "-t" in argv
    assert "10.0.0.5" in argv and "443" in argv
    assert "-w" not in argv


def test_traffic_argv_accepts_empty_filter():
    argv = mitm.traffic_argv("eth0", "")
    assert argv == ["tcpdump", "-i", "eth0", "-n", "-l", "-q", "-t"]


def test_harvest_argv_scopes_dsniff_to_target():
    argv = mitm.harvest_argv("eth0", "10.0.0.5")
    assert set(argv) == {"dsniff", "urlsnarf"}
    assert argv["dsniff"][:4] == ["stdbuf", "-oL", "-eL", "dsniff"]
    assert "-c" in argv["dsniff"]
    assert argv["dsniff"][-2:] == ["host", "10.0.0.5"]
    assert argv["urlsnarf"][:4] == ["stdbuf", "-oL", "-eL", "urlsnarf"]
    assert "-i" in argv["urlsnarf"] and "eth0" in argv["urlsnarf"]


def test_dnsspoof_argv_with_and_without_hosts():
    bare = mitm.dnsspoof_argv("eth0", "10.0.0.5")
    assert bare[:4] == ["stdbuf", "-oL", "-eL", "dnsspoof"]
    assert "-f" not in bare
    assert bare[-2:] == ["host", "10.0.0.5"]
    hosted = mitm.dnsspoof_argv("eth0", "10.0.0.5", "/tmp/h.hosts")
    assert hosted[hosted.index("-f") + 1] == "/tmp/h.hosts"


def test_dns_hosts_text_expands_wildcards_and_commas():
    text = mitm.dns_hosts_text("*.example.com, login.test", "10.0.0.10")
    assert text == "10.0.0.10 *.example.com\n10.0.0.10 login.test\n"
    assert mitm.dns_hosts_text("   ", "10.0.0.10") == ""


def test_normalize_filter_rejects_bad_quoting():
    assert mitm.normalize_filter("  host   10.0.0.5  ") == "host 10.0.0.5"
    assert mitm.normalize_filter("") == ""
    with pytest.raises(mitm.MitmError, match="invalid filter"):
        mitm.normalize_filter("host 'unterminated")
    with pytest.raises(mitm.MitmError, match="too long"):
        mitm.normalize_filter("a" * 201)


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


def test_feed_is_bounded_and_logged(tmp_path):
    saved = tmp_path / "feed.log"
    feed = mitm.Feed(str(saved), maxlen=3)
    for index in range(5):
        feed.add(f"line {index}")
    assert feed.snapshot() == ["line 2", "line 3", "line 4"]
    assert feed.count == 5
    feed.close()
    assert saved.read_text(encoding="utf-8").splitlines() == [
        "line 0", "line 1", "line 2", "line 3", "line 4"]


def test_urls_loop_keeps_only_the_target():
    class Paths:
        pass

    feed = mitm.Feed("", maxlen=10)
    reader = FakeReader(7, ["urlsnarf"], [
        '10.0.0.5 - - [05/Dec/2026:10:00:00] "GET http://a/ HTTP/1.1"',
        '10.0.0.9 - - [05/Dec/2026:10:00:01] "GET http://b/ HTTP/1.1"',
    ])
    mitm._urls_loop(reader, feed, "10.0.0.5")
    lines = feed.snapshot()
    assert len(lines) == 1
    assert "http://a/" in lines[0]
    assert lines[0].startswith("[url] 10.0.0.5")


def test_harvest_helpers_read_the_session_feed():
    feed = mitm.Feed("", maxlen=10)
    feed.add("[dsniff] user:pass")
    mitm._SESSION = mitm.Session(running=True, harvest=True, harvest_feed=feed,
                                 harvest_procs=[FakeReader(1, [])])
    assert mitm.harvest_copy() == ["[dsniff] user:pass"]
    assert mitm.harvest_total() == 1
    assert mitm.harvest_active() is True
    mitm.harvest_clear()
    assert mitm.harvest_copy() == []


def test_set_traffic_filter_restarts_only_the_feed(monkeypatch):
    writes: list[str] = []
    readers: list[FakeReader] = []

    def spawn_reader(argv):
        proc = FakeReader(5000 + len(readers), argv, [])
        readers.append(proc)
        return proc

    monkeypatch.setattr(mitm, "_spawn_reader", spawn_reader)
    monkeypatch.setattr(mitm, "_write_forward",
                        lambda value: writes.append(value) or True)
    first = FakeReader(4000, ["tcpdump"], [])
    sess = mitm.Session(running=True, traffic=True, iface="eth0",
                        traffic_proc=first, traffic_filter="host 10.0.0.5")
    mitm._SESSION = sess

    label = mitm.set_traffic_filter("udp port 53")
    assert label == "udp port 53"
    assert first.terminated is True
    assert sess.traffic_filter == "udp port 53"
    assert readers and readers[0].argv[-3:] == ["udp", "port", "53"]

    cleared = mitm.set_traffic_filter("")
    assert cleared == "all traffic"
    assert sess.traffic_filter == ""
    assert sess.traffic_proc is readers[1]
    assert "53" not in sess.traffic_proc.argv
    assert writes == []  # the poison/forwarding is untouched


def test_dns_summary_reports_the_forge():
    mitm._SESSION = mitm.Session(dns=True, dns_domains="*.test",
                                 dns_ip="10.0.0.10")
    assert mitm.dns_summary() == "*.test -> 10.0.0.10"
    mitm._SESSION = mitm.Session()
    assert mitm.dns_summary() == ""


def test_start_with_harvest_and_dns(monkeypatch, tmp_path):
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
        proc = FakeReader(2000 + len(readers), argv, [])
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

    session = mitm.start(Paths(), "eth0", "10.0.0.5", "10.0.0.1",
                         harvest=True, dns=True,
                         dns_domains="*.example.com", dns_ip="10.0.0.10")
    assert session.harvest is True
    assert session.dns is True
    assert session.dns_domains == "*.example.com"
    assert session.dns_ip == "10.0.0.10"
    assert session.harvest_saved.endswith(".log")
    assert session.dns_saved.endswith(".log")
    hosts = tmp_path / "loot" / "mitm"
    assert list(hosts.glob("dns-*.hosts"))
    # traffic + dsniff + urlsnarf + protocol parser + dnsspoof readers
    assert len(readers) == 5
    assert session.protocol is True
    assert session.cred_saved.endswith(".jsonl")
    assert any("dsniff" in reader.argv for reader in readers)
    assert any("urlsnarf" in reader.argv for reader in readers)
    assert any("dnsspoof" in reader.argv for reader in readers)

    mitm.stop()
    assert session.harvest is False and session.dns is False
    assert session.harvest_procs == []
    assert session.dns_proc is None


def test_start_rejects_dns_answer_equal_to_target(monkeypatch, tmp_path):
    class Paths:
        data = tmp_path

    monkeypatch.setattr(mitm, "_iface_exists", lambda name: True)
    monkeypatch.setattr(mitm, "tool", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(mitm, "resolve_mac", lambda iface, ip: "aa:bb:cc:dd:ee:ff")
    monkeypatch.setattr(mitm, "interface",
                        lambda name: {"ipv4": "10.0.0.10",
                                      "cidr": "10.0.0.10/24"})
    with pytest.raises(mitm.MitmError, match="cannot be the target"):
        mitm.start(Paths(), "eth0", "10.0.0.5", "10.0.0.1",
                   dns=True, dns_ip="10.0.0.5")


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


def test_mitm_screen_accepts_handoff_prefill(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from cinder.hardware import capture_intel
    from cinder.screens.mitm import MitmScreen

    monkeypatch.setattr(mitm, "interfaces", lambda: [{
        "name": "eth0", "ipv4": "10.0.0.10", "prefix": 24,
        "cidr": "10.0.0.10/24", "mac": "aa:bb:cc:dd:ee:10",
        "carrier": True, "wireless": False, "default": True,
    }])
    monkeypatch.setattr(mitm, "gateway", lambda name: "10.0.0.1")
    monkeypatch.setattr(mitm, "interface", lambda name: {
        "ipv4": "10.0.0.10", "cidr": "10.0.0.10/24", "carrier": True})
    monkeypatch.setattr(mitm, "mac_for",
                        lambda iface, ip: "aa:bb:cc:dd:ee:05")
    monkeypatch.setattr(mitm, "available", lambda: {
        name: True for name in
        ("arpspoof", "tcpdump", "dsniff", "urlsnarf", "dnsspoof", "tshark")})
    monkeypatch.setattr(mitm, "harvest_files", lambda paths: [])
    monkeypatch.setattr(capture_intel, "captures", lambda paths: [])

    class FakeApp:
        def __init__(self):
            self.paths = SimpleNamespace(data=tmp_path)
            self.messages = []

        def invalidate(self):
            pass

        def toast(self, text):
            self.messages.append(text)

    app = FakeApp()
    screen = MitmScreen(app, target="10.0.0.5", iface="eth0",
                        gateway="10.0.0.1")
    assert (screen.iface, screen.target, screen.gateway) == (
        "eth0", "10.0.0.5", "10.0.0.1")
    screen.refresh()
    labels = [item.label for item in screen.all_items]
    assert "Harvest hits" in labels
    assert "Capture intel" in labels
    start = next(item for item in screen.all_items
                 if item.label == "Start ARP poison")
    assert start.enabled is True


def test_hits_screen_lists_and_exports_parsed_hits(tmp_path):
    from types import SimpleNamespace

    from cinder.screens.mitm import MitmHitsScreen

    paths = SimpleNamespace(data=tmp_path)
    root = mitm.loot_dir(paths)
    (root / "harvest-1.log").write_text(
        "[dsniff] 10.0.0.5.50123 -> 10.0.0.1.21 (ftp)\n"
        "[dsniff] USER bob\n"
        "[dsniff] PASS s3cret\n"
        '[url] 10.0.0.5 - - [05/Dec/2026:10:00:00 +0000] "GET '
        'http://example.com/login HTTP/1.1" 200 123 "-" "x"\n',
        encoding="utf-8")

    class FakeApp:
        def __init__(self):
            self.paths = paths
            self.messages = []
            self.events = []
            self.pushed = None
            self.log = SimpleNamespace(
                event=lambda *args, **kwargs: self.events.append((args, kwargs)))

        def invalidate(self):
            pass

        def toast(self, text):
            self.messages.append(text)

        def push(self, screen):
            self.pushed = screen

    app = FakeApp()
    screen = MitmHitsScreen(app)
    screen.refresh()
    labels = [item.label for item in screen.all_items]
    assert "bob:s3cret" in labels
    assert any(label.startswith("GET http://example.com/login")
               for label in labels)
    export = next(item for item in screen.all_items
                  if item.label == "Export hits JSON")
    assert export.enabled is True
    screen.on_activate(export)
    assert list(root.glob("hits-*.json"))
    assert app.events


def test_intel_screen_lists_loot_captures(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from cinder.hardware import capture_intel
    from cinder.screens.mitm import MitmIntelScreen

    monkeypatch.setattr(capture_intel, "available", lambda: True)
    paths = SimpleNamespace(data=tmp_path)
    (mitm.loot_dir(paths) / "capture-9.pcap").write_bytes(b"")

    class FakeApp:
        def __init__(self):
            self.paths = paths

        def invalidate(self):
            pass

        def toast(self, text):
            pass

    screen = MitmIntelScreen(FakeApp())
    screen.refresh()
    labels = [item.label for item in screen.all_items]
    assert "capture-9.pcap" in labels
    assert "Analyze newest" in labels


def test_capture_guard_stops_only_the_capture_at_the_cap(monkeypatch, tmp_path):
    import threading
    from types import SimpleNamespace

    monkeypatch.setattr(mitm, "CAPTURE_CHECK_SECONDS", 0.01)
    monkeypatch.setattr(mitm, "CAPTURE_LIMIT_BYTES", 10)
    path = tmp_path / "capture-1.pcap"
    path.write_bytes(b"x" * 64)
    log = tmp_path / "mitm.log"
    proc = FakeProc(100, ["tcpdump"])
    sess = SimpleNamespace(
        capture_stop=threading.Event(), running=True, capture_proc=proc,
        capture_path=str(path), capture_capped=False, log_path=str(log))

    worker = threading.Thread(target=mitm._capture_guard, args=(sess,))
    worker.start()
    worker.join(timeout=3)

    assert worker.is_alive() is False
    assert sess.capture_capped is True
    assert proc.terminated is True
    assert "capture stopped" in log.read_text(encoding="utf-8")

