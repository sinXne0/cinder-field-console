"""Ethernet LAN Ops command and status tests."""

from __future__ import annotations

from cinder.hardware import lanops


def test_status_without_interface(monkeypatch):
    monkeypatch.setattr(lanops, "ethernet_ifaces", list)
    st = lanops.status()
    assert st["name"] == ""
    assert st["carrier"] is False
    assert st["detail"] == "no Ethernet interface"


def test_status_reads_ipv4_and_gateway(monkeypatch):
    monkeypatch.setattr(lanops, "ethernet_ifaces", lambda: ["eth0"])
    monkeypatch.setattr(lanops, "_addr_rows", lambda name: [
        {"family": "inet", "local": "192.168.50.10", "prefixlen": 24},
    ])
    monkeypatch.setattr(lanops, "_default_route",
                        lambda: {"dev": "eth0", "gateway": "192.168.50.1"})
    monkeypatch.setattr(lanops, "_read", lambda path, default="": {
        "carrier": "1",
        "operstate": "up",
        "address": "00:11:22:33:44:55",
        "speed": "100",
    }.get(path.rsplit("/", 1)[-1], default))

    st = lanops.status()
    assert st["name"] == "eth0"
    assert st["carrier"] is True
    assert st["cidr"] == "192.168.50.10/24"
    assert st["network"] == "192.168.50.0/24"
    assert st["gateway"] == "192.168.50.1"
    assert st["default"] is True
    assert st["detail"] == "eth0 192.168.50.10/24"


def test_short_status_reports_carrier(monkeypatch):
    monkeypatch.setattr(lanops, "status", lambda name=None: {
        "name": "eth0", "carrier": False, "detail": "eth0 no carrier",
    })
    assert lanops.short_status() == "no carrier"


def test_command_lines_use_the_wired_interface():
    assert lanops.discover_argv("eth0")[:3] == ["arp-scan", "--interface", "eth0"]
    assert "--localnet" in lanops.discover_argv("eth0")

    scan = lanops.port_scan_argv("10.0.0.5", "eth0")
    assert scan[0] == "nmap"
    assert scan[scan.index("-e") + 1] == "eth0"
    assert "10.0.0.5" in scan

    assert lanops.smb_enum_argv("10.0.0.5") == ["enum4linux", "-a", "10.0.0.5"]
    assert lanops.responder_argv("eth0", analyze=False)[:3] == [
        "responder", "-I", "eth0"]
    assert "-w" in lanops.responder_argv("eth0", analyze=False)
    assert "-A" in lanops.responder_argv("eth0", analyze=True)
    assert lanops.capture_argv("eth0", __import__("pathlib").Path("/tmp/a.pcap"))[:3] == [
        "tcpdump", "-i", "eth0"]


def test_loot_dir_is_created(tmp_path):
    class Paths:
        data = tmp_path

    target = lanops.loot_dir(Paths())
    assert target.is_dir()
    assert target.name == "lanops"


def test_packet_capture_passes_the_size_cap(monkeypatch, tmp_path):
    captured = {}

    def fake_stream(job, argv, timeout=30.0, **kwargs):
        captured.update(argv=argv, timeout=timeout, **kwargs)
        return 0

    monkeypatch.setattr(lanops, "tool", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(lanops, "stream_command", fake_stream)

    class Paths:
        data = tmp_path

    class Job:
        def log(self, text):
            pass

    code = lanops.packet_capture(Job(), "eth0", Paths(), seconds=30)
    assert code == 0
    assert captured["size_limit"] == lanops.CAPTURE_LIMIT_BYTES
    assert captured["size_path"].endswith(".pcap")
    assert captured["timeout"] == 33


def test_nxc_credential_and_exec_commands():
    cred = lanops.cred_test_argv("smb", "10.0.0.5", ["admin"], ["pw"])
    assert cred[:4] == ["nxc", "smb", "10.0.0.5", "-u"]
    assert "--local-auth" in cred
    assert "--continue-on-success" in cred

    ssh = lanops.cred_test_argv("ssh", "10.0.0.5", ["root"], ["pw"])
    assert "--local-auth" not in ssh

    run = lanops.remote_exec_argv("smb", "10.0.0.5", ["admin"], ["pw"],
                                  "whoami")
    assert run[run.index("-x") + 1] == "whoami"
    ps = lanops.remote_exec_argv("smb", "10.0.0.5", ["admin"], ["pw"],
                                 "Get-Process", powershell=True)
    assert "-X" in ps and "-x" not in ps


def test_nxc_upload_and_redaction():
    argv = lanops.upload_exec_argv(
        "smb", "10.0.0.5", ["admin"], ["hunter2"],
        "/tmp/payload", "C:\\Windows\\Temp\\payload.exe", "payload.exe")
    assert argv[0] == "nxc"
    assert "--put-file" in argv
    assert "--share" in argv
    assert "hunter2" in argv
    shown = lanops._shown(argv, ["hunter2"])
    assert "hunter2" not in shown
    assert "***" in shown


def test_poison_a_host_hands_off_prefilled_to_mitm(monkeypatch, tmp_path):
    from cinder.app import App
    from cinder.hardware import capture_intel
    from cinder.hardware import mitm as mitm_hw
    from cinder.screens.lanops import LanOpsScreen
    from cinder.screens.mitm import MitmScreen, MitmTargetsScreen

    status = {
        "name": "eth0", "carrier": True, "ipv4": "192.168.50.10",
        "cidr": "192.168.50.10/24", "network": "192.168.50.0/24",
        "gateway": "192.168.50.1", "default": True,
        "detail": "eth0 192.168.50.10/24",
    }
    monkeypatch.setattr(lanops, "status", lambda name=None: dict(status))
    monkeypatch.setattr(lanops, "available", lambda: {
        name: True for name in lanops.TOOLS})
    monkeypatch.setattr(mitm_hw, "neighbors", lambda iface: [
        {"ip": "192.168.50.77", "mac": "aa:bb:cc:dd:ee:77", "state": "REACHABLE"},
    ])
    monkeypatch.setattr(mitm_hw, "interfaces", lambda: [{
        "name": "eth0", "ipv4": "192.168.50.10", "prefix": 24,
        "cidr": "192.168.50.10/24", "mac": "aa:bb:cc:dd:ee:10",
        "carrier": True, "wireless": False, "default": True,
    }])
    monkeypatch.setattr(mitm_hw, "gateway", lambda iface: "192.168.50.1")
    monkeypatch.setattr(mitm_hw, "interface", lambda name: {
        "ipv4": "192.168.50.10", "cidr": "192.168.50.10/24", "carrier": True})
    monkeypatch.setattr(mitm_hw, "mac_for",
                        lambda iface, ip: "aa:bb:cc:dd:ee:77")
    monkeypatch.setattr(mitm_hw, "available", lambda: {
        name: True for name in
        ("arpspoof", "tcpdump", "dsniff", "urlsnarf", "dnsspoof", "tshark")})
    monkeypatch.setattr(mitm_hw, "harvest_files", lambda paths: [])
    monkeypatch.setattr(capture_intel, "captures", lambda paths: [])

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = LanOpsScreen(app)
        app.push(screen)
        poison = next(item for item in screen.all_items
                      if item.label == "Poison a host")
        assert poison.enabled is True
        screen.on_activate(poison)
        assert isinstance(app.screen, MitmTargetsScreen)
        assert app.screen.title == "Poison target"
        host = next(item for item in app.screen.all_items
                    if item.data == "192.168.50.77")
        app.screen.on_activate(host)
        assert isinstance(app.screen, MitmScreen)
        assert app.screen.target == "192.168.50.77"
        assert app.screen.iface == "eth0"
        assert app.screen.gateway == "192.168.50.1"
    finally:
        app.shutdown()
