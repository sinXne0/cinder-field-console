"""Cinder Plug USB Ethernet implant: config, lifecycle and screen wiring."""

from __future__ import annotations

from types import SimpleNamespace

from cinder.hardware import plug


class FakeProc:
    def __init__(self, *args, **kwargs):
        self.terminated = False
        self.killed = False

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=0):
        return 0

    def kill(self):
        self.killed = True


def test_capability_without_root_is_honest(monkeypatch):
    monkeypatch.setattr(plug.os, "geteuid", lambda: 1000)
    status, detail = plug.capability()
    assert status == "unavailable"
    assert "root" in detail.lower()


def test_dnsmasq_conf_contains_dhcp_and_portal_redirect(tmp_path):
    paths = SimpleNamespace(data=tmp_path / "data")
    (paths.data).mkdir()
    conf = plug._dnsmasq_conf(paths, "usb0", portal=True)
    text = conf.read_text(encoding="utf-8")
    assert "interface=usb0" in text
    assert "dhcp-range=10.55.0.10,10.55.0.50,12h" in text
    assert "address=/#/10.55.0.1" in text
    assert "listen-address=10.55.0.1" in text


def test_default_route_iface_parses_ip_route(monkeypatch):
    monkeypatch.setattr(plug, "_run",
                        lambda argv, timeout=10: (0, "default via 192.168.1.1 dev wlan0 proto dhcp"))
    assert plug._default_route_iface() == "wlan0"


def test_leases_reads_dnsmasq_file(tmp_path):
    paths = SimpleNamespace(data=tmp_path / "data")
    root = paths.data / "plug"
    root.mkdir(parents=True)
    (root / "dnsmasq.leases").write_text(
        "1700000000 aa:bb:cc:dd:ee:ff 10.55.0.20 laptop *\n",
        encoding="utf-8")
    assert plug._leases(paths, "usb0") == ["10.55.0.20  laptop  aa:bb:cc:dd:ee:ff"]


def test_start_and_stop_manage_state_without_hardware(monkeypatch, tmp_path):
    paths = SimpleNamespace(data=tmp_path / "data")
    paths.data.mkdir()
    monkeypatch.setattr(plug, "active", lambda: False)
    monkeypatch.setattr(plug, "capability", lambda: ("ready", "test"))
    monkeypatch.setattr(plug, "_setup_gadget", lambda mode: "usb0")
    monkeypatch.setattr(plug, "_teardown_gadget", lambda: None)
    monkeypatch.setattr(plug, "_run", lambda argv, timeout=10: (0, ""))
    monkeypatch.setattr(plug, "_start_capture", lambda paths, iface: None)
    monkeypatch.setattr(plug.subprocess, "Popen", FakeProc)
    monkeypatch.setattr(plug, "_start_portal",
                        lambda paths: SimpleNamespace(shutdown=lambda: None,
                                                      server_close=lambda: None))

    iface = plug.start(paths, mode="ecm", portal=True, nat=False)
    assert iface == "usb0"
    assert plug.SESSION["iface"] == "usb0"
    assert plug.SESSION["portal"] is not None
    assert plug.SESSION["dnsmasq"] is not None
    plug.stop()
    assert plug.SESSION == {}


def test_status_reports_interface_and_pcap(monkeypatch, tmp_path):
    paths = SimpleNamespace(data=tmp_path / "data")
    (paths.data / "plug").mkdir(parents=True)
    pcap = paths.data / "loot" / "plug" / "plug-1.pcap"
    pcap.parent.mkdir(parents=True)
    pcap.write_bytes(b"1234")
    monkeypatch.setattr(plug, "active", lambda: True)
    monkeypatch.setattr(plug, "interface", lambda: "usb0")
    plug.SESSION.clear()
    plug.SESSION.update({"iface": "usb0", "mode": "ecm", "pcap": pcap})
    monkeypatch.setattr(plug, "_run",
                        lambda argv, timeout=10: (0, "3: usb0    inet 10.55.0.1/24 brd ..."))
    state = plug.status(paths)
    assert state["active"] is True
    assert state["iface"] == "usb0"
    assert state["ip"] == "10.55.0.1/24"
    assert state["pcap_size"] == 4
    plug.SESSION.clear()


def test_plug_screen_constructs(tmp_path):
    from cinder.app import App
    from cinder.screens.home import MODULES, _make_screen
    from cinder.screens.plug import PlugScreen

    assert any(row[0] == "plug" for row in MODULES)
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = PlugScreen(app)
        assert isinstance(_make_screen(app, "plug"), PlugScreen)
        app.push(screen)
        app.draw()
        labels = [item.label for item in screen.all_items]
        assert "Start capture" in labels
        assert "Start + share internet" in labels
        assert "Start + captive page" in labels
        assert "How it works" in labels
    finally:
        app.shutdown()
