"""Ethernet LAN Ops command and status tests."""

from __future__ import annotations

from cinder.hardware import lanops


def test_status_without_interface(monkeypatch):
    monkeypatch.setattr(lanops, "ethernet_ifaces", lambda: [])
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
