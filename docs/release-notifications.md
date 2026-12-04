# Discord release notifications

Cinder posts a Discord notification from **GitHub Actions** whenever `master`
is pushed or a GitHub release is published. The message includes the commit,
changed files, version and release notes.

## Setup

The webhooks live in GitHub repository secrets:

- **`DISCORD_WEBHOOK`** — primary channel
- **`DISCORD_WEBHOOK_2`** — optional second channel

They are not in the repository, source tarball or workflow file. The updater
posts the same payload to both. Set or rotate them with the GitHub CLI:

```sh
gh secret set DISCORD_WEBHOOK \
  --repo sinXne0/cinder-field-console \
  --body "$(cat secrets/discord-webhook)"

gh secret set DISCORD_WEBHOOK_2 \
  --repo sinXne0/cinder-field-console \
  --body "$(cat secrets/discord-webhook-2)"
```

Or use **GitHub → Settings → Secrets and variables → Actions → New repository
secret**. The local `secrets/discord-webhook` and
`secrets/discord-webhook-2` files are only conveniences for setting the
secrets; they are gitignored.

For a one-off list, `CINDER_DISCORD_WEBHOOKS` accepts comma- or space-separated
webhooks. The notifier de-duplicates them.

## Test it

Print the exact payload without posting:

```sh
tools/notify_release.py --dry-run
```

Post a one-off connection test:

```sh
tools/notify_release.py --test
```

## Automatic posting

`.github/workflows/discord-update.yml` runs on:

- every push to `master`
- a pull request **opened**, **reopened** or **closed/merged**
- a published GitHub release
- manual **Run workflow**

Pull requests use `pull_request_target` so fork PRs can see the webhook
secrets. The workflow only checks out and runs the base-branch notifier; it
never checks out or executes the PR head.

It runs `tools/notify_github.py`, which reads the push/release event, the
current `cinder/version.py` and the matching `CHANGELOG.md` section. The
message includes commit messages, changed files, version and compare URL. PR
messages include the **PR author**, action, branches, changes, labels and the
merge commit when merged. The same payload is posted to every configured
webhook.

The local `tools/publish-ota.sh` no longer posts, so a release push does not
double-post. The manual notifier remains available for testing the webhook:

```sh
tools/notify_release.py --test
```

Write release notes under:

```markdown
## 0.26.2 — 2026-12-04

### Added
...
```

## Security

A webhook URL is equivalent to a posting credential for that channel. Both are
stored only as GitHub Actions secrets, never in the repository or OTA tarball.
Workflow logs do not print the URLs. If no secret is configured, the workflow
exits successfully and skips the post. A partial delivery failure is reported
in the log and exits non-zero so the run is visible.
