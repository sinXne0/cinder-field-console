# ONSLAUGHT

**Network → ONSLAUGHT** is a scoped HTTP login-storm cockpit for authorized
security testing. Point it at a login page, confirm scope and launch a
rate-limited credential test while a live vault dashboard shows the run. It
uses only HTTP requests, so it works over the internal managed Wi-Fi or
Ethernet with no USB monitor adapter.

> ONSLAUGHT sends repeated login attempts. Wrong guesses can lock accounts or
> trigger rate limiting. Use it only on systems you own or have explicit
> written permission to test.

![ONSLAUGHT running](screenshots/41-onslaught-running.png)

## Start

1. Open **Network → Onslaught**.
2. Press `t` and enter the login URL. `http://` is assumed when the scheme is
   omitted; `http://` and `https://` are accepted.
3. Press `u` to edit usernames (comma separated). The default is
   `admin, root, user`.
4. Press `p` to choose a password list path. Leave it blank to use the small
   built-in list. Relative paths are looked up under `<data>/wordlists/` and
   then `/usr/share/wordlists/`; absolute paths work too. Plain text and
   `.txt.gz` files are streamed and capped at 20,000 unique entries.
5. Optionally press `k` to set a success keyword. Leave it blank for automatic
   detection.
6. Press `x` to launch. Cinder checks the target host against
   **Settings → Scope** and shows one explicit **Breach** confirmation click.
   No login request is sent until that confirmation is accepted.

Settings persist locally in `<data>/cache/onslaught.json` with mode `0600`.

## Dashboard

![ONSLAUGHT breach](screenshots/42-onslaught-breach.png)

The 320×170 cockpit has three live panels:

- **Vault lock** — rotating dial ticks, counter-rotating inner arcs, a
  progress arc, a sweeping scanner ring and a padlock that lifts on a breach
  with expanding success rings.
- **Candidate stream** — falling glyph rain behind dark credential plates.
  While storming it shows the current `user : pass` with separate colours,
  the latest HTTP status/size and the last completed attempt. On success it
  switches to `ACCESS GRANTED`, the found credential and the local loot path.
- **Attack pulse** — a rolling waveform driven by attempt activity and storm
  phase, with attempts/total, HTTP code, stage and progress telemetry. Idle is
  teal, storming is ember/blood with a pulsing frame, exhaustion/fault is red
  and a breach is acid green.

When the storm ends the screen stays on the final state so the result can be
read. Start again with `x`, or edit the target/wordlist to arm a new plan.

## Form discovery and detection

ONSLAUGHT fetches the target URL first, then the common login paths `/login`,
`/admin`, `/admin/login`, `/wp-login.php`, `/signin`, `/user/login`,
`/accounts/login` and `/manager/html`, stopping at the first page containing
an HTML `<form>` with a password input.

- Hidden inputs are replayed, so cookie/CSRF hidden fields work.
- A submit button/input name and value are included when present.
- The username field is chosen from name/id/placeholder hints (`user`,
  `login`, `email`, `account`, `name`), falling back to the first text field.
- The form is refreshed from intermediate response pages when they contain
  another login form.

With no success keyword, ONSLAUGHT submits one bogus baseline login and
compares each response against it. A different final path, or a body whose
word similarity/size differs enough from the baseline, counts as a breach.
With a keyword set, a case-insensitive substring match in the final response
body (redirects followed) counts as success.

The storm is one request at a time with a 0.25 s delay and a 5,000-attempt
cap. It aborts on HTTP 429 (rate limited) or after three consecutive
unreachable attempts. It does not retry through proxies or rotate source
addresses.

## Storage and logging

Successful credentials are saved only on the device:

```text
/var/lib/cinder/loot/onslaught/breach-YYYYMMDD-HHMMSS.json
```

The `loot/onslaught` directory is mode `0700` and each result file is mode
`0600`. The JSON contains the target URL, form action, username, password,
attempt count, elapsed time, success keyword and local timestamp.

The activity feed records **Onslaught breach** with the target host, username
and attempt count, and the session log records `start`, `breach` and `finish`
events. Neither contains the password. The screen displays the found
credential locally; nothing is uploaded anywhere.

## Controls

| Key | Action |
|---|---|
| `x` / `Enter` / `space` | Start the storm, or ask to stop it while running |
| `t` | Target login URL |
| `u` | Usernames (comma separated) |
| `p` | Password list path (blank = built-in) |
| `k` | Success keyword (blank = auto-detect) |
| `?` / `h` | On-screen help |
| `Esc` | Back, or confirm abort when a storm is running |

While a storm is running, `x` opens a **Stop onslaught** confirmation and
`Esc` opens an **Abort onslaught** confirmation. Leaving the screen, panic
stop (`Ctrl+X` on hardware) and shutdown abort the session and wait for the
worker thread to exit.

## Limits

- Only ordinary HTML login forms with a password input on reachable pages are
  detected. JavaScript-rendered forms, multi-step/SSO logins, CAPTCHAs, MFA,
  per-request rotating tokens that are not refreshed from the returned page,
  and account-lockout policies are not bypassed.
- Auto-detection can produce false positives if every response differs from
  the baseline, or false negatives if the failure page is also very different.
  Set `k` when the target has a known success string.
- The built-in wordlist is deliberately small. Supply a local wordlist for
  broader tests, remembering the 0.25 s delay and 5,000-attempt cap.
- TLS certificates are not verified and the device's resolver settings apply.
  It is not a browser and executes no JavaScript.
- It is not a credential-stuffing or stealth tool. Use it as a rate-limited
  login test against a target inside your configured scope.
