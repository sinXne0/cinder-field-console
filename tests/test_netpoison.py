"""NetPoison pure-logic and screen integration tests."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from cinder import theme
from cinder.app import App
from cinder.hardware import lanops, netpoison
from cinder.screens.home import MODULES, HomeScreen, _make_screen
from cinder.screens.netpoison import (
    NetPoisonRelayScreen,
    NetPoisonScreen,
    hash_export_lines,
)

V2 = ("alice::CORP:1122334455667788:"
      "0123456789abcdef0123456789abcdef:"
      "0101000000000000000000000000000000000000")
V1 = ("bob::CORP:1122334455667788:"
      "abcdef0123456789abcdef0123456789:"
      "0101000000000000000000000000000000000000")


def test_link_local_from_mac_flips_u_l_bit():
    assert netpoison.link_local_from_mac("00:11:22:33:44:55") == \
        "fe80::211:22ff:fe33:4455"
    assert netpoison.link_local_from_mac("aa:bb:cc:dd:ee:ff") == \
        "fe80::a8bb:ccff:fedd:eeff"
    assert netpoison.link_local_from_mac("not-a-mac") == "fe80::1"


def test_dhcpv6_plan_config_and_ranges():
    plan = netpoison.dhcpv6_plan("eth0")
    assert plan["iface"] == "eth0"
    assert plan["prefix"] == "fd00:c1::/64"
    assert plan["address"] == "fd00:c1::1"
    assert plan["dns"] == "fd00:c1::1"
    conf = plan["conf"]
    assert "interface=eth0" in conf
    assert "bind-interfaces" in conf
    assert "dhcp-range=::100,::1ff,constructor:eth0,64,1h" in conf
    assert "dhcp-option=option6:dns-server,[fd00:c1::1]" in conf
    assert "enable-ra" in conf

    custom = netpoison.dhcpv6_plan(
        "eth1", prefix="fd00:dead:beef::/64", dns="fd00:dead:beef::53",
        lease="30m", log_path="/tmp/dhcp.log")
    assert custom["address"] == "fd00:dead:beef::1"
    assert custom["dns"] == "fd00:dead:beef::53"
    assert ",[fd00:dead:beef::53]" in custom["conf"]
    assert ",64,30m" in custom["conf"]
    assert "log-facility=/tmp/dhcp.log" in custom["conf"]

    with pytest.raises(ValueError, match="invalid IPv6 prefix"):
        netpoison.dhcpv6_plan("eth0", prefix="10.0.0.0/24")
    with pytest.raises(ValueError, match="invalid DNS IPv6 address"):
        netpoison.dhcpv6_plan("eth0", dns="192.0.2.53")


def test_wpad_plan_and_pac_text():
    plan = netpoison.wpad_plan("eth0", "192.168.50.10",
                               domain="rebind.test.")
    assert plan["ip"] == "192.168.50.10"
    assert plan["domain"] == "rebind.test"
    assert "address=/wpad/192.168.50.10" in plan["conf"]
    assert "address=/rebind.test/192.168.50.10" in plan["conf"]
    assert "local-ttl=1" in plan["conf"]
    assert "interface=eth0" in plan["conf"]
    default_domain = netpoison.wpad_plan("eth0", "10.0.0.2", domain="")
    assert default_domain["domain"] == "rebind.test"
    with pytest.raises(ValueError, match="invalid IPv4"):
        netpoison.wpad_plan("eth0", "not-an-ip")
    pac = netpoison.pac_text("192.168.50.10", 8080)
    assert "function FindProxyForURL(url, host)" in pac
    assert 'PROXY 192.168.50.10:8080; DIRECT' in pac


def test_parse_ntlm_hashes_and_export(tmp_path, monkeypatch):
    text = "\n".join([
        "NTLMv2 Hash : " + V2,
        "NTLMv2-SSP Hash: " + V2,          # duplicate
        "NTLMv1 Hash : " + V1,
        "NTLMv2 Hash : short",
    ])
    rows = netpoison.parse_ntlm_hashes(text)
    assert len(rows) == 2
    assert rows[0]["version"] == "2"
    assert rows[0]["username"] == "alice"
    assert rows[0]["domain"] == "CORP"
    assert rows[1]["version"] == "1"
    assert rows[1]["username"] == "bob"

    paths = SimpleNamespace(data=tmp_path)
    responder = tmp_path / "loot" / "responder"
    responder.mkdir(parents=True)
    (responder / "Responder-Session.txt").write_text(text + "\n",
                                                    encoding="utf-8")
    result = netpoison.export_hashes(paths)
    assert result["count"] == 2
    assert result["v2"] == 1 and result["v1"] == 1
    assert set(result["outputs"]) == {"5600", "5500"}
    assert result["outputs"]["5600"].read_text(encoding="utf-8") == V2 + "\n"
    assert result["outputs"]["5500"].read_text(encoding="utf-8") == V1 + "\n"
    lines = hash_export_lines(result)
    joined = "\n".join(lines)
    assert "NTLMv2 CORP\\alice" in joined
    assert f"-m 5600  {result['outputs']['5600']}" in joined

    monkeypatch.setattr(lanops, "status", lambda name=None: {
        "name": "eth0", "carrier": True, "detail": "eth0 192.168.50.10/24",
        "cidr": "192.168.50.10/24", "gateway": "192.168.50.1",
    })
    monkeypatch.setattr(netpoison, "available", lambda: {
        "scapy": True, "dnsmasq": True, "responder": True, "nxc": True,
        "ntlmrelayx": True,
    })
    chain = "\n".join(netpoison.chain_lines(paths))
    assert "NTLM hashes 2 (1 v2 / 1 v1)" in chain
    assert "impacket-ntlmrelayx" in chain
    assert "Responder poison" in chain


def test_relay_hosts_parsing_and_argv(tmp_path):
    lines = [
        "# comment",
        "SMB 10.0.0.5 signing:false",
        "10.0.0.6",
        "LDAP 10.0.0.5",
        "host.lab",
        "SMB 999.1.1.1 ignored",
    ]
    assert netpoison.relay_hosts(lines) == ["10.0.0.5", "10.0.0.6", "host.lab"]

    targets = tmp_path / "targets.txt"
    argv = netpoison.relay_argv("/usr/bin/impacket-ntlmrelayx", targets)
    assert argv == ["/usr/bin/impacket-ntlmrelayx", "-tf", str(targets),
                    "-smb2support", "-socks"]
    direct = netpoison.relay_argv("/usr/bin/impacket-ntlmrelayx", targets,
                                  socks=False)
    assert "-socks" not in direct


def test_latest_relay_candidates_and_run_relay(tmp_path, monkeypatch):
    class Paths:
        data = tmp_path

    loot = tmp_path / "loot" / "lanops"
    loot.mkdir(parents=True)
    older = loot / "relay-candidates-20260101-000000.txt"
    older.write_text("10.0.0.5\n", encoding="utf-8")
    newer = loot / "relay-candidates-20260102-000000.txt"
    newer.write_text("# list\nSMB 10.0.0.7 signing:false\n10.0.0.8\n",
                     encoding="utf-8")
    older.touch()
    import os
    os.utime(older, (1_700_000_000, 1_700_000_000))
    os.utime(newer, (1_800_000_000, 1_800_000_000))
    path, hosts = netpoison.latest_relay_candidates(Paths())
    assert path == newer
    assert hosts == ["10.0.0.7", "10.0.0.8"]

    captured = {}

    def fake_stream(job, argv, timeout=30.0, **kwargs):
        captured.update(argv=argv, timeout=timeout)
        job.log("$ " + " ".join(argv))
        job.log("+ relayed")
        return 0

    class Job:
        def __init__(self):
            self.lines = []

        def log(self, text):
            self.lines.append(str(text))

    monkeypatch.setattr(netpoison, "relay_tool",
                        lambda: "/usr/bin/impacket-ntlmrelayx")
    monkeypatch.setattr(netpoison, "stream_command", fake_stream)
    code = netpoison.run_relay(Job(), Paths(), newer, socks=True, timeout=30)
    assert code == 0
    argv = captured["argv"]
    assert argv[0] == "/usr/bin/impacket-ntlmrelayx"
    clean = Path(argv[argv.index("-tf") + 1])
    assert clean.read_text(encoding="utf-8").splitlines() == [
        "10.0.0.7", "10.0.0.8"]
    assert "-socks" in argv
    logs = list((tmp_path / "loot" / "netpoison").glob("relay-run-*.log"))
    assert len(logs) == 1


def _status():
    return {
        "name": "eth0", "carrier": True, "operstate": "up",
        "mac": "00:11:22:33:44:55", "ipv4": "192.168.50.10", "prefix": 24,
        "cidr": "192.168.50.10/24", "network": "192.168.50.0/24",
        "gateway": "192.168.50.1", "default": True, "driver": "",
        "speed": "1000", "detail": "eth0 192.168.50.10/24",
    }


def test_netpoison_home_screen_and_relay_screen(monkeypatch, tmp_path):
    monkeypatch.setattr(lanops, "status", lambda name=None: _status())
    monkeypatch.setattr(netpoison, "available", lambda: {
        "dnsmasq": True, "responder": True, "nxc": True, "hashcat": True,
        "tshark": False, "tcpdump": True, "impacket-ntlmrelayx": True,
        "scapy": True, "ntlmrelayx": True,
    })
    monkeypatch.setattr(netpoison, "relay_tool",
                        lambda: "/usr/bin/impacket-ntlmrelayx")
    monkeypatch.setattr(netpoison, "latest_relay_candidates",
                        lambda paths: (None, []))
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        assert any(row[0] == "netpoison" for row in MODULES)
        assert isinstance(_make_screen(app, "netpoison"), NetPoisonScreen)
        screen = NetPoisonScreen(app)
        app.push(screen)
        screen.on_enter()
        labels = {item.label: item for item in screen.all_items}
        for label in ("Rogue IPv6 RA", "DHCPv6 DNS", "WPAD / DNS rebind",
                      "Responder poison", "Export NTLM hashes",
                      "SMB relay chain"):
            assert labels[label].enabled, label
        assert "eth0 192.168.50.10/24" in screen.subtitle
        app.draw()
        assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
        app.pop()

        relay = NetPoisonRelayScreen(app)
        app.push(relay)
        relay.on_enter()
        rlabels = {item.label: item for item in relay.all_items}
        assert rlabels["Find relay candidates"].enabled
        assert rlabels["Responder poison"].enabled
        assert not rlabels["Start SMB relay"].enabled
        assert rlabels["Start SMB relay"].reason == "run relay candidates first"
        assert relay.socks is True
        relay.on_activate(rlabels["Relay mode"])
        assert relay.socks is False
        assert "direct" in {i.label: i for i in relay.all_items}[
            "Relay mode"].detail
        app.draw()
        assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
        app.pop()
    finally:
        app.shutdown()


def test_netpoison_screen_disables_active_items_without_link(monkeypatch, tmp_path):
    monkeypatch.setattr(lanops, "status", lambda name=None: {
        "name": "", "carrier": False, "operstate": "missing", "mac": "",
        "ipv4": "", "prefix": 0, "cidr": "", "network": "", "gateway": "",
        "default": False, "driver": "", "speed": "",
        "detail": "no Ethernet interface",
    })
    monkeypatch.setattr(netpoison, "available", lambda: {
        "dnsmasq": True, "responder": True, "nxc": True, "scapy": True,
        "ntlmrelayx": True,
    })
    monkeypatch.setattr(netpoison, "relay_tool", lambda: "")
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        screen = NetPoisonScreen(app)
        app.push(screen)
        screen.on_enter()
        labels = {item.label: item for item in screen.all_items}
        assert labels["Rogue IPv6 RA"].reason == "connect the Ethernet cable"
        assert not labels["DHCPv6 DNS"].enabled
        assert not labels["WPAD / DNS rebind"].enabled
        assert not labels["Responder poison"].enabled
        assert labels["Export NTLM hashes"].enabled
        assert labels["Status"].status == "degraded"
    finally:
        app.shutdown()
