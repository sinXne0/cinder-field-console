"""Harvest triage parsing and export tests."""

from __future__ import annotations

import json
import os
import stat
from types import SimpleNamespace

from cinder.hardware import hits, mitm

LINES = [
    "[dsniff] 10.0.0.5.50123 -> 10.0.0.1.21 (ftp)",
    "[dsniff] USER bob",
    "[dsniff] PASS s3cret",
    (
        '[url] 10.0.0.5 - - [05/Dec/2026:10:00:00 +0000] "GET '
        'http://example.com/login HTTP/1.1" 200 123 "-" "Mozilla/5.0"'
    ),
    (
        '[url] 10.0.0.5 - - [05/Dec/2026:10:01:00 +0000] "GET '
        'http://example.com/login HTTP/1.1" 200 123 "-" "Mozilla/5.0"'
    ),
]


def test_pairs_user_and_pass_on_the_same_connection():
    result = hits.parse(LINES, target="10.0.0.5")
    assert len(result.credentials) == 1
    cred = result.credentials[0]
    assert (cred.user, cred.password) == ("bob", "s3cret")
    assert cred.protocol == "ftp"
    assert cred.host == "10.0.0.1" and cred.port == 21
    assert cred.endpoint == "10.0.0.5 -> 10.0.0.1:21"
    assert result.protocols["ftp"] == 1


def test_urls_are_deduplicated_and_counted():
    result = hits.parse(LINES, target="10.0.0.5")
    assert len(result.urls) == 1
    url = result.urls[0]
    assert url.method == "GET"
    assert url.url == "http://example.com/login"
    assert url.host == "example.com"
    assert url.count == 2
    assert result.hosts["example.com"] == 2
    assert hits.summary(result) == "1 credentials · 1 URLs · 2 hosts"


def test_target_filter_drops_other_clients():
    result = hits.parse(LINES + [
        (
            '[url] 10.0.0.9 - - [05/Dec/2026:10:02:00 +0000] "GET '
            'http://other.test/ HTTP/1.1" 200 1 "-" "x"'
        ),
    ], target="10.0.0.5")
    assert all(url.client == "10.0.0.5" for url in result.urls)
    assert "other.test" not in result.hosts


def test_a_new_connection_resets_the_pending_user():
    result = hits.parse([
        "[dsniff] 10.0.0.5.1 -> 10.0.0.1.21 (ftp)",
        "[dsniff] USER alice",
        "[dsniff] 10.0.0.5.2 -> 10.0.0.2.23 (telnet)",
        "[dsniff] PASS nope",
    ])
    assert result.credentials == []


def test_http_basic_auth_and_url_userinfo_are_decoded():
    result = hits.parse([
        "[dsniff] 10.0.0.5.40000 -> 10.0.0.1.80 (http)",
        "[dsniff] Authorization: Basic Ym9iOnMzY3JldA==",
        (
            '[url] 10.0.0.5 - - [05/Dec/2026:10:03:00 +0000] "GET '
            'http://alice:pw@example.com/ HTTP/1.1" 200 1 "-" "x"'
        ),
    ], target="10.0.0.5")
    pairs = {(row.user, row.password) for row in result.credentials}
    assert ("bob", "s3cret") in pairs
    assert ("alice", "pw") in pairs


def test_save_writes_private_json(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    result = hits.parse(LINES, target="10.0.0.5")
    output = hits.save(paths, result, "10.0.0.5")
    assert output.parent == mitm.loot_dir(paths)
    assert output.name.startswith("hits-") and output.suffix == ".json"
    assert stat.S_IMODE(os.stat(output).st_mode) == 0o600
    saved = json.loads(output.read_text(encoding="utf-8"))
    assert saved["target"] == "10.0.0.5"
    assert saved["credentials"][0]["user"] == "bob"
    assert saved["urls"][0]["count"] == 2


def test_detail_lines_show_the_selected_hit():
    result = hits.parse(LINES, target="10.0.0.5")
    cred = hits.detail_lines(result, "cred", 0)
    url = hits.detail_lines(result, "url", 0)
    assert any("user       bob" == line for line in cred)
    assert any("password   s3cret" == line for line in cred)
    assert any("url        http://example.com/login" == line for line in url)
    assert hits.detail_lines(result, "cred", 99) == ["# no hit selected"]
