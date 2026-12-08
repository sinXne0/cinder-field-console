"""GitHub push/release Discord payload tests."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SPEC = importlib.util.spec_from_file_location(
    "cinder_notify_github", ROOT / "tools" / "notify_github.py")
assert SPEC is not None and SPEC.loader is not None
notify = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(notify)


def push_event() -> dict:
    return {
        "ref": "refs/heads/master",
        "after": "0123456789abcdef0123456789abcdef01234567",
        "compare": "https://github.com/sinXne0/cinder-field-console/compare/a...b",
        "repository": {"full_name": "sinXne0/cinder-field-console"},
        "pusher": {"name": "sinXne0"},
        "head_commit": {
            "id": "0123456789abcdef0123456789abcdef01234567",
            "message": "0.26.2: post GitHub updates\n\nMore detail here.",
            "author": {"name": "CINDER project"},
            "added": ["docs/release-notifications.md"],
            "modified": ["tools/notify_github.py"],
            "removed": [],
        },
        "commits": [
            {
                "id": "0123456789abcdef0123456789abcdef01234567",
                "message": "0.26.2: post GitHub updates\n\nMore detail here.",
                "added": ["docs/release-notifications.md"],
                "modified": ["tools/notify_github.py"],
                "removed": [],
            },
            {
                "id": "fedcba9876543210fedcba9876543210fedcba98",
                "message": "tests: cover the notifier",
                "modified": ["tests/test_notify_github.py"],
            },
        ],
    }


def test_push_payload_includes_commits_files_and_compare(monkeypatch):
    monkeypatch.setattr(notify, "changelog_section",
                        lambda _version: "### Added\n\n- GitHub posts updates.")
    payload = notify.build_push_payload(push_event(), version="0.26.2")
    assert payload["allowed_mentions"] == {"parse": []}
    assert "0123456" in payload["content"]

    embed = payload["embeds"][0]
    assert "master" in embed["title"]
    assert embed["url"] == push_event()["compare"]
    assert "post GitHub updates" in embed["description"]
    assert "docs/release-notifications.md" in embed["description"]
    assert "tests/test_notify_github.py" in embed["description"]

    fields = {field["name"]: field["value"] for field in embed["fields"]}
    assert fields["Branch"] == "master"
    assert fields["Version"] == "0.26.2"
    assert fields["Author"] == "CINDER project"
    assert fields["Compare"] == push_event()["compare"]
    assert fields["Release notes"] == "### Added\n\n- GitHub posts updates."


def test_push_payload_deduplicates_the_head_commit():
    event = push_event()
    payload = notify.build_push_payload(event, version="0.26.2")
    description = payload["embeds"][0]["description"]
    assert description.count("post GitHub updates") == 1


def test_push_payload_mentions_here_when_configured(monkeypatch):
    monkeypatch.setenv("CINDER_DISCORD_MENTION", "@here")
    monkeypatch.delenv("DISCORD_MENTION", raising=False)
    payload = notify.build_push_payload(push_event(), version="0.26.2")
    assert payload["content"].startswith("@here ")
    assert payload["allowed_mentions"] == {"parse": ["everyone"]}


def test_release_payload_uses_tag_body_and_feed():
    event = {
        "release": {
            "tag_name": "v0.26.2",
            "name": "Cinder 0.26.2",
            "body": "GitHub now posts the release update.",
            "html_url": "https://github.com/sinXne0/cinder-field-console/releases/v0.26.2",
        }
    }
    payload = notify.build_release_payload(event)
    embed = payload["embeds"][0]
    assert payload["content"] == "**Cinder release v0.26.2**"
    assert embed["description"] == "GitHub now posts the release update."
    assert embed["url"] == event["release"]["html_url"]

    fields = {field["name"]: field["value"] for field in embed["fields"]}
    assert fields["Tag"] == "v0.26.2"
    assert fields["Update feed"].endswith("/version.json")


def test_find_webhooks_reads_both_envs(monkeypatch):
    monkeypatch.setenv("CINDER_DISCORD_WEBHOOK",
                       "https://discord.com/api/webhooks/1/token")
    monkeypatch.setenv("CINDER_DISCORD_WEBHOOK_2",
                       "https://discord.com/api/webhooks/2/token")
    monkeypatch.delenv("CINDER_DISCORD_WEBHOOKS", raising=False)
    assert notify.find_webhooks() == [
        "https://discord.com/api/webhooks/1/token",
        "https://discord.com/api/webhooks/2/token",
    ]


def test_find_webhooks_dedupes_and_skips_invalid(monkeypatch):
    one = "https://discord.com/api/webhooks/1/token"
    two = "https://discord.com/api/webhooks/2/token"
    monkeypatch.setenv("CINDER_DISCORD_WEBHOOK", one)
    monkeypatch.setenv("CINDER_DISCORD_WEBHOOK_2", "https://example.com/hook")
    monkeypatch.setenv("CINDER_DISCORD_WEBHOOKS", f"{one} {two}")
    assert notify.find_webhooks() == [one, two]


def test_main_posts_to_every_webhook(monkeypatch, tmp_path):
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(push_event()), encoding="utf-8")
    urls = ["https://discord.com/api/webhooks/1/token",
            "https://discord.com/api/webhooks/2/token"]
    posted = []
    monkeypatch.setattr(notify, "find_webhooks", lambda: urls)
    monkeypatch.setattr(notify, "post",
                        lambda url, _payload: posted.append(url) or 204)
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    assert notify.main([]) == 0
    assert posted == urls


def test_main_skips_without_a_webhook(monkeypatch, capsys):
    monkeypatch.setattr(notify, "find_webhooks", lambda: [])
    assert notify.main([]) == 0
    assert "skipping" in capsys.readouterr().out


def test_main_dry_run_does_not_post(monkeypatch, capsys, tmp_path):
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(push_event()), encoding="utf-8")
    monkeypatch.setattr(notify, "find_webhooks",
                        lambda: ["https://discord.com/api/webhooks/1/token"])
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setattr(notify, "post", lambda *_args, **_kwargs: 500)

    assert notify.main(["--dry-run"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["embeds"][0]["description"]


def pr_event(merged: bool = False, action: str = "opened") -> dict:
    return {
        "action": action,
        "number": 12,
        "pull_request": {
            "number": 12,
            "title": "Add ZillaStrike payloads",
            "body": "Adds five payloads and docs.",
            "html_url": "https://github.com/sinXne0/cinder-field-console/pull/12",
            "state": "closed" if action == "closed" else "open",
            "merged": merged,
            "merged_at": "2026-12-04T20:00:00Z" if merged else None,
            "merge_commit_sha": "abcdef1234567890" if merged else None,
            "draft": False,
            "additions": 120,
            "deletions": 4,
            "changed_files": 9,
            "user": {"login": "Hackazillarex"},
            "merged_by": {"login": "sinXne0"} if merged else None,
            "base": {"ref": "master"},
            "head": {"ref": "master", "label": "Hackazillarex:master"},
            "labels": [{"name": "payloads"}],
        },
    }


def test_pr_opened_payload_includes_author():
    payload = notify.build_pr_payload(pr_event())
    assert payload["allowed_mentions"] == {"parse": []}
    assert payload["content"] == "**Cinder PR #12 opened by Hackazillarex**"
    embed = payload["embeds"][0]
    assert "Add ZillaStrike payloads" in embed["title"]
    fields = {field["name"]: field["value"] for field in embed["fields"]}
    assert fields["Author"] == "Hackazillarex"
    assert fields["Action"] == "opened"
    assert fields["Branch"] == "`Hackazillarex:master` → `master`"
    assert "9 files" in fields["Changes"]
    assert fields["Pull request"].endswith("/pull/12")


def test_pr_merged_payload_includes_merged_by():
    payload = notify.build_pr_payload(pr_event(merged=True, action="closed"))
    assert payload["content"] == "**Cinder PR #12 merged by Hackazillarex**"
    fields = {field["name"]: field["value"] for field in payload["embeds"][0]["fields"]}
    assert fields["Action"] == "merged"
    assert fields["Author"] == "Hackazillarex"
    assert fields["Merged by"] == "sinXne0"
    assert fields["Merge commit"] == "`abcdef1`"


def test_main_selects_pr_payload(monkeypatch, tmp_path):
    event_path = tmp_path / "pr.json"
    event_path.write_text(json.dumps(pr_event()), encoding="utf-8")
    posted = []
    monkeypatch.setattr(
        notify, "find_webhooks",
        lambda: ["https://discord.com/api/webhooks/1/token"])
    monkeypatch.setattr(
        notify, "post",
        lambda _url, payload: posted.append(payload) or 204)
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request_target")
    assert notify.main([]) == 0
    assert posted and "PR #12" in posted[0]["content"]
    assert "Hackazillarex" in posted[0]["content"]
