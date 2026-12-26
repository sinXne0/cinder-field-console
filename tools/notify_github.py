#!/usr/bin/env python3
"""Post GitHub push/release updates to the Cinder Discord webhook.

Runs inside GitHub Actions. Webhooks are supplied through repository secrets
as CINDER_DISCORD_WEBHOOK and CINDER_DISCORD_WEBHOOK_2 (or a comma/space list
in CINDER_DISCORD_WEBHOOKS). They are never committed or printed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from notify_release import (  # noqa: E402
    allowed_mentions,
    changelog_section,
    find_webhook,
    mention,
    post,
    valid_webhook,
)

ROOT = Path(__file__).resolve().parent.parent
FEED = "https://sinXne0.github.io/cinder-field-console"
WEBHOOK_ENVS = ("CINDER_DISCORD_WEBHOOK", "CINDER_DISCORD_WEBHOOK_2")


def find_webhooks() -> list[str]:
    """Collect every configured webhook, preserving order and de-duplicating."""
    values: list[str] = []
    for name in WEBHOOK_ENVS:
        value = os.environ.get(name, "").strip()
        if value:
            values.append(value)
    bulk = os.environ.get("CINDER_DISCORD_WEBHOOKS", "").strip()
    if bulk:
        values.extend(re.split(r"[\s,]+", bulk))
    if not values:
        local = find_webhook()
        if local:
            values.append(local)
    out: list[str] = []
    for value in values:
        value = value.strip()
        if valid_webhook(value) and value not in out:
            out.append(value)
    if not out:
        local = find_webhook()
        if valid_webhook(local) and local not in out:
            out.append(local)
    return out


def _version() -> str:
    try:
        text = (ROOT / "cinder" / "version.py").read_text(encoding="utf-8")
    except OSError:
        return ""
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    return match.group(1) if match else ""


def _short_sha(value: str) -> str:
    return str(value or "")[:7]


def _commit_lines(commits: list[dict], head: dict | None) -> list[str]:
    lines = []
    seen = set()
    ordered = ([head] if head else []) + list(commits or [])
    for commit in ordered:
        if not isinstance(commit, dict):
            continue
        sha = str(commit.get("id") or "")
        if sha and sha in seen:
            continue
        if sha:
            seen.add(sha)
        message = str(commit.get("message") or "").strip()
        if not message:
            continue
        lines.append(message)
        if len(lines) >= 8:
            break
    return lines


def _changed_files(commits: list[dict]) -> list[str]:
    found: list[str] = []
    for commit in commits or []:
        if not isinstance(commit, dict):
            continue
        for key in ("added", "modified", "removed"):
            for name in commit.get(key) or []:
                name = str(name)
                if name not in found:
                    found.append(name)
    return found[:16]


def build_push_payload(event: dict, version: str = "") -> dict:
    repo = str((event.get("repository") or {}).get("full_name") or
               os.environ.get("GITHUB_REPOSITORY", "sinXne0/cinder-field-console"))
    after = str(event.get("after") or os.environ.get("GITHUB_SHA", ""))
    branch = str(event.get("ref") or "").replace("refs/heads/", "")
    branch = branch or os.environ.get("GITHUB_REF_NAME", "master")
    commits = event.get("commits") or []
    head = event.get("head_commit") or {}
    messages = _commit_lines(commits, head)
    files = _changed_files(commits)
    compare = str(event.get("compare") or
                  f"https://github.com/{repo}/commit/{after}")
    author = str((head.get("author") or {}).get("name") or "") or \
        str((event.get("pusher") or {}).get("name") or "")
    version = version or _version()
    section = changelog_section(version) if version else ""

    description = "\n\n".join(messages) if messages else "New commits pushed."
    if len(messages) > 1:
        description = "\n".join(
            f"- {line}" for message in messages for line in message.splitlines()[:1]
        )
        if any("\n" in message for message in messages):
            description += "\n\n" + messages[0].split("\n", 1)[-1].strip()
    if files:
        description += "\n\n**Files:** " + ", ".join(f"`{name}`" for name in files[:10])
        if len(files) > 10:
            description += f" +{len(files) - 10} more"
    description = description[:3500]

    fields = [
        {"name": "Branch", "value": branch, "inline": True},
        {"name": "Version", "value": version or "unreleased", "inline": True},
    ]
    if author:
        fields.append({"name": "Author", "value": author, "inline": True})
    if section:
        notes = section[:900] + ("\u2026" if len(section) > 900 else "")
        fields.append({"name": "Release notes", "value": notes, "inline": False})
    fields.append({"name": "Compare", "value": compare, "inline": False})
    note = mention()
    content = f"**Cinder update** `{_short_sha(after)}`"
    if note:
        content = f"{note} {content}"
    return {
        "username": "Cinder Field Console",
        "content": content,
        "allowed_mentions": allowed_mentions(note),
        "embeds": [{
            "title": f"CINDER update \u2014 {branch} @ {_short_sha(after)}",
            "url": compare,
            "description": description or "New commits pushed.",
            "color": 0x36C9B2,
            "fields": fields,
            "footer": {"text": "GitHub push \u00b7 Cinder Field Console"},
            "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
        }],
    }


def build_release_payload(event: dict) -> dict:
    release = event.get("release") or {}
    tag = str(release.get("tag_name") or "")
    name = str(release.get("name") or tag or "release")
    body = str(release.get("body") or release.get("name") or "")
    url = str(release.get("html_url") or FEED)
    version = _version()
    lowered = f"{tag} {name}".lower()
    manifest = "version-beta.json" if "beta" in lowered else "version.json"
    note = mention()
    content = f"**Cinder release {tag or version}**"
    if note:
        content = f"{note} {content}"
    return {
        "username": "Cinder Field Console",
        "content": content,
        "allowed_mentions": allowed_mentions(note),
        "embeds": [{
            "title": f"CINDER release \u2014 {name}",
            "url": url,
            "description": body[:3500] or f"Cinder {version} released.",
            "color": 0x36C9B2,
            "fields": [
                {"name": "Tag", "value": tag or version or "?", "inline": True},
                {"name": "Version", "value": version or "?", "inline": True},
                {"name": "Update feed", "value": f"{FEED}/{manifest}",
                 "inline": False},
            ],
            "footer": {"text": "GitHub release \u00b7 Cinder Field Console"},
            "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
        }],
    }



def build_pr_payload(event: dict) -> dict:
    """Build a PR opened/reopened/closed/merged embed with the PR author."""
    pr = event.get("pull_request") or {}
    action = str(event.get("action") or "opened")
    number = pr.get("number") or event.get("number") or "?"
    title = str(pr.get("title") or f"PR #{number}")
    author = str((pr.get("user") or {}).get("login") or "unknown")
    merged_by = str((pr.get("merged_by") or {}).get("login") or "")
    merged = bool(pr.get("merged")) or bool(pr.get("merged_at"))
    url = str(pr.get("html_url") or event.get("compare") or FEED)
    body = str(pr.get("body") or "").strip()
    base = str((pr.get("base") or {}).get("ref") or "")
    head = str((pr.get("head") or {}).get("label")
               or (pr.get("head") or {}).get("ref") or "")
    labels = ", ".join(str(label.get("name")) for label in pr.get("labels") or []
                       if isinstance(label, dict) and label.get("name"))
    additions = int(pr.get("additions") or 0)
    deletions = int(pr.get("deletions") or 0)
    changed = int(pr.get("changed_files") or 0)
    draft = bool(pr.get("draft"))
    version = _version()

    if merged:
        verb = "merged"
    elif action == "closed":
        verb = "closed"
    elif action == "reopened":
        verb = "reopened"
    else:
        verb = "opened"
    if draft and not merged:
        verb = "draft opened"
    content = f"**Cinder PR #{number} {verb} by {author}**"
    note = mention()
    if note:
        content = f"{note} {content}"
    colour = 0x36C9B2 if verb in ("opened", "reopened", "merged") else 0xE8B254
    description = body[:3000] if body else f"Pull request #{number} {verb}."
    fields = [
        {"name": "Author", "value": author, "inline": True},
        {"name": "Action", "value": verb, "inline": True},
        {"name": "Version", "value": version or "unreleased", "inline": True},
    ]
    if base or head:
        fields.append({"name": "Branch", "value": f"`{head or '?'}` → `{base or '?'}`",
                       "inline": False})
    if changed or additions or deletions:
        fields.append({
            "name": "Changes",
            "value": f"{changed} files · +{additions} / −{deletions}",
            "inline": True,
        })
    if labels:
        fields.append({"name": "Labels", "value": labels[:900], "inline": False})
    if merged and merged_by:
        fields.append({"name": "Merged by", "value": merged_by, "inline": True})
    if merged and pr.get("merge_commit_sha"):
        fields.append({"name": "Merge commit",
                       "value": f"`{str(pr.get('merge_commit_sha'))[:7]}`",
                       "inline": True})
    fields.append({"name": "Pull request", "value": url, "inline": False})
    return {
        "username": "Cinder Field Console",
        "content": content,
        "allowed_mentions": allowed_mentions(note),
        "embeds": [{
            "title": f"CINDER PR #{number} — {title}",
            "url": url,
            "description": description,
            "color": colour,
            "fields": fields,
            "footer": {"text": "GitHub pull request · Cinder Field Console"},
            "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
        }],
    }

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true",
                        help="print the JSON instead of posting")
    args = parser.parse_args(argv)

    webhooks = find_webhooks()
    if not webhooks:
        print("notify_github: no valid Discord webhook configured; skipping")
        return 0

    event_path = os.environ.get("GITHUB_EVENT_PATH", "")
    try:
        event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        event = {}
    if not isinstance(event, dict):
        event = {}
    event_name = os.environ.get("GITHUB_EVENT_NAME", "push")
    if event_name.startswith("pull_request") or "pull_request" in event:
        payload = build_pr_payload(event)
    elif event_name == "release" or "release" in event:
        payload = build_release_payload(event)
    else:
        payload = build_push_payload(event)

    if args.dry_run:
        print(json.dumps(payload, indent=2))
        return 0
    sent = 0
    failed = 0
    for webhook in webhooks:
        status = post(webhook, payload)
        if status in (200, 204):
            sent += 1
        else:
            failed += 1
            print(f"notify_github: a webhook failed with status {status}",
                  file=sys.stderr)
    print(f"notify_github: Discord notification sent to {sent}/{len(webhooks)} webhook(s)")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
