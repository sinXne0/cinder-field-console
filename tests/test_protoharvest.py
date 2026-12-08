"""Protocol-aware credential parser tests."""

from __future__ import annotations

import base64
import json
from pathlib import Path

from cinder.hardware import hits, protoharvest


def header(src: str, sport: int, dst: str, dport: int) -> str:
    return (f"12:00:00.000000 IP {src}.{sport} > {dst}.{dport}: "
            "Flags [P.], seq 1:8, ack 1, win 502, length 7")


def b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


def parse(*lines: str):
    harvester = protoharvest.Harvester()
    return harvester.feed_text("\n".join(lines))


def test_ftp_user_pass_is_paired_and_deduped():
    lines = [header("10.0.0.5", 40000, "10.0.0.9", 21),
             "USER alice", "PASS s3cret", "USER alice", "PASS s3cret"]
    rows = parse(*lines)
    assert len(rows) == 1
    row = rows[0]
    assert (row.protocol, row.user, row.password) == ("ftp", "alice", "s3cret")
    assert (row.client, row.host, row.port) == ("10.0.0.5", "10.0.0.9", 21)


def test_smtp_auth_plain_decodes_three_part_token():
    token = b64("\x00bob\x00hunter2")
    rows = parse(header("10.0.0.5", 40000, "10.0.0.9", 25),
                 f"AUTH PLAIN {token}")
    assert [(r.protocol, r.user, r.password) for r in rows] == [
        ("smtp", "bob", "hunter2")]


def test_smtp_auth_login_two_step():
    rows = parse(header("10.0.0.5", 40000, "10.0.0.9", 25),
                 "AUTH LOGIN", b64("carol"), b64("pass123"))
    assert [(r.protocol, r.user, r.password) for r in rows] == [
        ("smtp", "carol", "pass123")]


def test_imap_tagged_login():
    rows = parse(header("10.0.0.5", 40000, "10.0.0.9", 143),
                 'a1 LOGIN "dave" "letmein"')
    assert [(r.protocol, r.user, r.password) for r in rows] == [
        ("imap", "dave", "letmein")]


def test_pop3_user_pass():
    rows = parse(header("10.0.0.5", 40000, "10.0.0.9", 110),
                 "USER erin", "PASS mailpass")
    assert [(r.protocol, r.user, r.password) for r in rows] == [
        ("pop3", "erin", "mailpass")]


def test_telnet_prompt_sequence():
    rows = parse(
        header("10.0.0.9", 23, "10.0.0.5", 40000),
        "login:",
        header("10.0.0.5", 40000, "10.0.0.9", 23),
        "frank",
        header("10.0.0.9", 23, "10.0.0.5", 40000),
        "Password:",
        header("10.0.0.5", 40000, "10.0.0.9", 23),
        "telnetpw",
    )
    assert [(r.protocol, r.user, r.password) for r in rows] == [
        ("telnet", "frank", "telnetpw")]


def test_irc_pass_before_nick():
    rows = parse(header("10.0.0.5", 40000, "10.0.0.9", 6667),
                 "PASS serverpass", "NICK grace")
    assert [(r.protocol, r.user, r.password) for r in rows] == [
        ("irc", "grace", "serverpass")]


def test_irc_oper():
    rows = parse(header("10.0.0.5", 40000, "10.0.0.9", 6667),
                 "OPER admin opsecret")
    assert [(r.protocol, r.user, r.password) for r in rows] == [
        ("irc", "admin", "opsecret")]


def test_snmp_community_from_verbose_line():
    line = header("10.0.0.5", 40000, "10.0.0.9", 161) + " C=public"
    rows = parse(line)
    assert [(r.protocol, r.user, r.password, r.port) for r in rows] == [
        ("snmp", "community", "public", 161)]


def test_http_basic_and_form_login():
    token = b64("henry:httpass")
    rows = parse(header("10.0.0.5", 40000, "10.0.0.9", 80),
                 f"Authorization: Basic {token}")
    assert [(r.protocol, r.user, r.password) for r in rows] == [
        ("http", "henry", "httpass")]

    rows = parse(header("10.0.0.5", 40000, "10.0.0.9", 80),
                 "GET /login?username=ivy&password=formpass HTTP/1.1")
    assert [(r.protocol, r.user, r.password) for r in rows] == [
        ("http", "ivy", "formpass")]


def test_placeholder_values_are_skipped():
    rows = parse(header("10.0.0.5", 40000, "10.0.0.9", 21),
                 "USER anonymous", "PASS ***")
    assert rows == []


def test_cred_lines_are_json_and_round_trip_through_hits():
    token = b64("judy:jsonpass")
    captured = []
    harvester = protoharvest.Harvester(sink=captured.append)
    rows = harvester.feed_text("\n".join([
        header("10.0.0.5", 40000, "10.0.0.9", 80),
        f"Authorization: Basic {token}",
    ]))
    assert rows and captured and captured[0].startswith("[cred] ")
    data = json.loads(captured[0][6:])
    assert data["user"] == "judy"
    assert data["password"] == "jsonpass"

    result = hits.parse(captured)
    assert len(result.credentials) == 1
    cred = result.credentials[0]
    assert (cred.protocol, cred.user, cred.password) == (
        "http", "judy", "jsonpass")
    assert cred.endpoint == "10.0.0.5 -> 10.0.0.9:80"


def test_sniffer_argv_targets_login_ports_only():
    argv = protoharvest.sniffer_argv("wlan0", "192.168.1.50")
    joined = " ".join(argv)
    assert argv[:4] == ["stdbuf", "-oL", "-eL", "tcpdump"]
    assert "host 192.168.1.50" in joined
    assert "tcp port 21" in joined
    assert "udp port 161" in joined
    assert "-A" in argv


def test_loot_dir_uses_the_mitm_tree(tmp_path):
    class Paths:
        data = tmp_path

    root = protoharvest.loot_dir(Paths())
    assert root == tmp_path / "loot" / "mitm"
    assert Path(root).is_dir()
