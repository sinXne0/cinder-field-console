#!/usr/bin/env python3
"""Post the current Cinder release to a Discord webhook.

The webhook is read from CINDER_DISCORD_WEBHOOK, then from an untracked local
file:

    secrets/discord-webhook
    ~/.config/cinder/discord-webhook
    /var/lib/cinder/discord-webhook

The webhook URL is never written to the repository or printed.

Usage:
    tools/notify_release.py             post the current stable release
    tools/notify_release.py --channel beta
    tools/notify_release.py --dry-run   print the JSON only
    tools/notify_release.py --test      post a connection test
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
VERSION_JSON = ROOT / "build" / "release" / "version.json"
BETA_JSON = ROOT / "build" / "release" / "version-beta.json"
CHANGELOG = ROOT / "CHANGELOG.md"
MANIFESTS = {"stable": VERSION_JSON, "beta": BETA_JSON}
FEED = "https://sinXne0.github.io/cinder-field-console"
WEBHOOK_ENV = "CINDER_DISCORD_WEBHOOK"
MENTION_ENVS = ("CINDER_DISCORD_MENTION", "DISCORD_MENTION")
MENTION_RE = re.compile(r"^(?:@here|@everyone|<@!?\d{15,25}>|<@&\d{15,25}>)$")
WEBHOOK_PATHS = (
    ROOT / "secrets" / "discord-webhook",
    Path.home() / ".config" / "cinder" / "discord-webhook",
    Path("/var/lib/cinder/discord-webhook"),
)
EMBED_DESCRIPTION_LIMIT = 3500


def find_webhook() -> str:
    value = os.environ.get(WEBHOOK_ENV, "").strip()
    if value:
        return value
    for path in WEBHOOK_PATHS:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if line and not line.startswith("#"):
                return line
    return ""


def valid_webhook(url: str) -> bool:
    return url.startswith(("https://discord.com/api/webhooks/",
                           "https://discordapp.com/api/webhooks/"))


def mention() -> str:
    """Optional ping prefixed to every message.

    Set ``CINDER_DISCORD_MENTION`` (or ``DISCORD_MENTION``) to ``@here``,
    ``@everyone``, ``<@user-id>`` or ``<@&role-id>``.  Webhook posts do not
    push a notification without a mention, so this is how updates actually
    reach the operator's phone or desktop.
    """
    for name in MENTION_ENVS:
        value = os.environ.get(name, "").strip()
        if value:
            return value if MENTION_RE.match(value) else ""
    return ""


def allowed_mentions(value: str) -> dict:
    """Build Discord's allowed_mentions object for one validated mention."""
    if value in ("@here", "@everyone"):
        return {"parse": ["everyone"]}
    if value.startswith("<@&"):
        return {"parse": [], "roles": [value[3:-1]]}
    if value.startswith("<@"):
        return {"parse": [], "users": [value[2:-1].lstrip("!")]}
    return {"parse": []}


def manifest_path(channel: str) -> Path:
    key = str(channel or "stable").lower()
    if key not in MANIFESTS:
        raise SystemExit("notify_release: channel must be stable or beta")
    return MANIFESTS[key]


def load_release(path: Path = VERSION_JSON) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"notify_release: cannot read {path}: {exc}")
    if not isinstance(data, dict):
        raise SystemExit(f"notify_release: {path.name} is not an object")
    return data


def changelog_section(version: str, path: Path = CHANGELOG) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    match = re.search(rf"^##\s+{re.escape(version)}\b.*?$", text, re.M)
    if match is None:
        return ""
    rest = text[match.end():]
    next_heading = re.search(r"^##\s+", rest, re.M)
    body = rest[:next_heading.start()] if next_heading else rest
    return body.strip()[:EMBED_DESCRIPTION_LIMIT]


def build_payload(release: dict, section: str = "",
                  test: bool = False) -> dict:
    version = str(release.get("version", "?"))
    channel = str(release.get("channel", "stable"))
    sha = str(release.get("sha256", ""))
    artifact = str(release.get("artifact", ""))
    note = mention()
    if test:
        description = (
            "Release notifications are connected. New Cinder versions will "
            "post their changelog, feed URL and SHA-256 here."
        )
        title = "CINDER release notifications"
    else:
        body = section or str(release.get("notes", f"CINDER {version}"))
        if len(body) > EMBED_DESCRIPTION_LIMIT:
            body = body[:EMBED_DESCRIPTION_LIMIT - 1] + "\u2026"
        description = f"**Cinder {version} is live.**\n\n{body}"
        title = f"CINDER {version} \u2014 Field Console"
    fields = [
        {"name": "Version", "value": version, "inline": True},
        {"name": "Channel", "value": channel, "inline": True},
    ]
    if sha:
        fields.append({"name": "SHA-256", "value": f"`{sha}`", "inline": False})
    if artifact:
        fields.append({"name": "Artifact", "value": artifact, "inline": False})
    manifest = "version-beta.json" if channel.lower() == "beta" else "version.json"
    feed_url = f"{FEED}/{manifest}"
    fields.append({
        "name": "Update feed",
        "value": feed_url,
        "inline": False,
    })
    content = None if test else f"**Cinder {version} released**"
    if note:
        content = f"{note} {content}" if content else note
    return {
        "username": "Cinder Field Console",
        "content": content,
        "allowed_mentions": allowed_mentions(note),
        "embeds": [{
            "title": title,
            "url": feed_url,
            "description": description,
            "color": 0x36C9B2,
            "fields": fields,
            "footer": {"text": "Cinder OTA release"},
            "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
        }],
    }


def post(url: str, payload: dict, timeout: float = 15.0) -> int:
    body = json.dumps(payload).encode("utf-8")
    request = Request(
        url, data=body, method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": "CinderReleaseNotifier/1.0",
        },
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            response.read()
            return int(response.status)
    except HTTPError as exc:
        print(f"notify_release: Discord HTTP {exc.code} {exc.reason}",
              file=sys.stderr)
        return exc.code or 1
    except (URLError, OSError) as exc:
        print(f"notify_release: Discord request failed: {exc}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test", action="store_true",
                        help="post a connection test instead of the release")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the JSON payload without posting")
    parser.add_argument("--channel", choices=("stable", "beta"), default=None,
                        help="release channel (default: CINDER_RELEASE_CHANNEL or stable)")
    args = parser.parse_args(argv)

    url = find_webhook()
    if not url:
        print("notify_release: no Discord webhook configured "
              f"({WEBHOOK_ENV} or secrets/discord-webhook)", file=sys.stderr)
        return 2
    if not valid_webhook(url):
        print("notify_release: configured URL is not a Discord webhook",
              file=sys.stderr)
        return 2

    if args.test:
        payload = build_payload({"version": "test", "channel": "test"},
                                test=True)
    else:
        channel = (args.channel or os.environ.get("CINDER_RELEASE_CHANNEL")
                   or "stable").lower()
        release = load_release(manifest_path(channel))
        release.setdefault("channel", channel)
        section = changelog_section(str(release.get("version", "")))
        payload = build_payload(release, section)
    if args.dry_run:
        print(json.dumps(payload, indent=2))
        return 0

    status = post(url, payload)
    if status in (200, 204):
        print("notify_release: Discord notification sent")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
