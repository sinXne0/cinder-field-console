"""Discord release notification formatting tests."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "cinder_notify_release", ROOT / "tools" / "notify_release.py")
assert SPEC is not None and SPEC.loader is not None
notify = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(notify)


def test_changelog_section_extracts_only_the_release(tmp_path):
    path = tmp_path / "CHANGELOG.md"
    path.write_text(
        "# Changelog\n\n"
        "## 1.2.3 — today\n\n### Added\n\n- New thing\n\n"
        "## 1.2.2 — yesterday\n\n- Old thing\n",
        encoding="utf-8",
    )
    section = notify.changelog_section("1.2.3", path=path)
    assert "New thing" in section
    assert "Old thing" not in section


def test_release_payload_has_changelog_sha_and_feed():
    payload = notify.build_payload(
        {"version": "1.2.3", "channel": "stable", "sha256": "abc123",
         "artifact": "cinder-1.2.3-source.tar.gz"},
        "### Added\n\n- New thing",
    )
    assert payload["allowed_mentions"] == {"parse": []}
    embed = payload["embeds"][0]
    assert embed["title"] == "CINDER 1.2.3 \u2014 Field Console"
    assert "New thing" in embed["description"]
    names = {field["name"] for field in embed["fields"]}
    assert {"Version", "Channel", "SHA-256", "Artifact", "Update feed"} <= names
    sha = next(field for field in embed["fields"] if field["name"] == "SHA-256")
    assert sha["value"] == "`abc123`"


def test_webhook_validation_and_env(monkeypatch):
    monkeypatch.setenv("CINDER_DISCORD_WEBHOOK",
                       "https://discord.com/api/webhooks/1/token")
    assert notify.find_webhook().endswith("/1/token")
    assert notify.valid_webhook("https://discord.com/api/webhooks/1/token")
    assert not notify.valid_webhook("https://example.com/hook")


def test_here_mention_prefixes_content_and_enables_ping(monkeypatch):
    monkeypatch.setenv("CINDER_DISCORD_MENTION", "@here")
    monkeypatch.delenv("DISCORD_MENTION", raising=False)
    payload = notify.build_payload({"version": "1.2.3"}, "")
    assert payload["content"].startswith("@here ")
    assert payload["allowed_mentions"] == {"parse": ["everyone"]}


def test_role_mention_enables_only_that_role(monkeypatch):
    monkeypatch.setenv("CINDER_DISCORD_MENTION", "<@&123456789012345678>")
    monkeypatch.delenv("DISCORD_MENTION", raising=False)
    assert notify.mention() == "<@&123456789012345678>"
    assert notify.allowed_mentions(notify.mention()) == {
        "parse": [], "roles": ["123456789012345678"]}


def test_invalid_mention_is_ignored(monkeypatch):
    monkeypatch.setenv("CINDER_DISCORD_MENTION", "please ping everyone")
    monkeypatch.delenv("DISCORD_MENTION", raising=False)
    assert notify.mention() == ""
    assert notify.allowed_mentions("") == {"parse": []}
