# Changelog

## 0.83.0 — 2026-12-26

Third whole-device audit hardening release. Cinder remains offline-first,
local-only and scope/confirmation-gated; credentials stay private and redacted,
and active actions require explicit confirmation and scope checks.

### Web UI, terminal and payload runtime

- **Web security**: requests validate the Host header against the bound/local
  addresses (blocking DNS rebinding), enforce Origin/Referer and same-origin
  fetch rules, reject ambiguous Content-Length/Transfer-Encoding framing, cap
  concurrent HTTP handlers, add clickjacking headers, and return 401/403
  correctly for terminal sessions. Login attempts reserve in-flight slots so
  concurrent brute force cannot bypass limits, success attempts are rate
  limited, and session count is capped/LRU-evicted. Corrupt `settings.json`
  fails closed to protected mode instead of passwordless access.
- **Login/terminal UX**: login polling intervals start only after auth,
  are cleared on lock/logout, and are not duplicated; terminal state handles
  expired sessions. Web/on-device terminals capture the PTY child pid as its
  own process group (never signalling a reaped/reused PID), join readers before
  closing PTY fds, use nonblocking/partial-safe writes, and skip signalling
  after process exit.
- **Payload safety**: manifest entry paths are resolved and contained before
  reading or inspecting/editing; `save_manifest` validates schema and id;
  active payloads must derive a verifiable scope target (or fail closed),
  manifest `target_arg` is supported, args are validated as objects, secret
  arguments prompt masked, and logs record argument names rather than values.
  Hub SDK blocks shell/interpreter/wrapper commands, scope overrides and
  `env -S`, forces active confirmation for net/radio commands even when
  `active=False`, disables proxy-style DNS rebinding by rechecking the peer
  address, and Hub archives reject non-object manifests/oversized entries.
- **Privacy/rendering/state**: privacy redaction runs on the whole string
  before `fit`/`wrap`, theme/home font sizes are clamped, mission timestamps
  are range/overflow safe, tracker state/device fields are sanitized, radio
  preference and upload-queue screens tolerate non-object/bad values, and pet
  restore filters journal/goal/list corruption.

### Hardware, screens and storage

- **Scope and leases**: SCALPEL passes the target BSSID to `require_active`
  and writes handshakes/exports privately in 0700/0600 paths; EAP/Kismet move
  filesystem setup inside lease `try/finally` and Kismet restores managed mode;
  People Radar start goes through `require_active`; default-route adapters are
  excluded from monitor/USB monitor selection; Recon cancels stale startup and
  completed-job cleanup stops orphaned scanners, publishes sessions safely and
  propagates stop events to managed scans; monitor startup refuses a live old
  capture; WIDS seen/alert maps are bounded; People Radar calibration rejects
  non-object JSON; ZeroDesk QR writes are symlink-safe atomic replacements;
  BadUSB gadget teardown removes the full nested tree; BadUSB/BlueKey REPEAT is
  capped and cancellation-aware; BlueKey stop never restarts bluetoothd while
  its worker is still alive; hits filter applies to `[cred]` and empty-client
  rows; loot clear refuses running jobs/sessions.
- **Parsing/permissions/storage**: hashcat status output is no longer parsed as
  cracked keys; PMF capability bits follow MFPC=0x0040/MFPR=0x0080 with text
  labels taking precedence; compact CSV temp files are cleaned on headerless
  input; wardrive split temps are removed if curl config creation fails;
  Sub-GHz web/pack imports cap member counts and actual expanded bytes and
  stream uploads to disk; diagnostics logs/session logs are 0600 in 0700 dirs
  and redact whitespace/key-found/JSON secrets; token comparisons are UTF-8
  byte-safe for non-ASCII input; HTTPS map/GPS servers perform TLS handshakes
  in worker threads with timeouts/connection caps; CYD TCP mirror defaults to
  localhost with a client cap; payload runner/jobs reap killed children and
  workers; config/diagnostic/mission/backup writes use unique private temps;
  OTA staging uses deterministic private fallback dirs and persists health
  markers before post-update refreshes.

### Tests

- Host suite: **1019 passed, 1 skipped**; new
  `tests/test_hardening_round3.py` adds 29 regression tests for the third-pass
  fixes. `ruff --select F,E9` passes.

## 0.82.0 — 2026-12-25

Second whole-device audit hardening release. Cinder remains offline-first,
local-only and scope/confirmation-gated; secrets stay private, credentials are
never placed in process argv, and diagnostics/backups/reports stay redacted.

### Offensive/RF hardware and screens

- **Evil Portal/MITM recovery and capture filtering**: credential/journal files
  are private and atomic, portal state is persisted for crash recovery (called
  from `panic-stop`), stale redirect/NAT/ip_forward/interface state is cleaned
  on start/recover, verification is serialized, only real form submissions are
  captured (query strings and empty records skipped), MITM state/process start
  times are verified during recovery with TERM/KILL waits and rollback on setup
  or state-write failure.
- **Sub-GHz/NFC/IR/LoRa/Strike/NFC safety**: Sub-GHz listeners use fresh stop
  events and a radio lock, gpiomon stderr is discarded and children are reaped,
  replay/save stops the listener, malformed pack JSONL and `.sub` oversized
  files are rejected; NFC live-card sync only applies to running sessions; IR
  malformed captures and large imports are guarded; LoRa beacons keep the
  chosen interval; Strike snapshots the target at start, rejects target edits
  while running/paused, fixes bare IPv6/port 0 parsing and HTTPS→HTTP port 80
  fallback; APNet only removes rules it added; PineAP releases leases on config
  failure and reaps killed children; KTOX rolls back partial starts.
- **Screens and lifecycle**: WIDS/Recon/RF Sensors/GATT cancel-safe startup
  stops orphans on exit, GATT publishes sessions on the UI thread, Wi-Fi
  manual connect and Wi-Fi Radar respect simulator isolation, ZeroDesk sim no
  longer redraws continuously, Vault picker pops the right screen, Sub-GHz
  packs retry works, payload/tracker screens refresh on enter, WIDS
  analyze/baseline run off the UI thread, jobs show non-zero/false/cancelled
  status as error/cancelled and refresh after the 2000-line log cap, slash/`/?`
  shortcuts normalize, Loot/Nightrider/SimInput key fixes, system restart
  confirmation is no longer doubled, pet mood previews use mood assets, and
  normal shutdown runs radio cleanup.
- **Input/privacy/system facts**: privacy SSID registry is lock-protected;
  system addresses include IPv6; storage reports use per-row deadlines.

### Security, storage, setup and release

- **Credentials and secrets**: wardrive WiGLE/WDGWars keys are written
  atomically in 0700 dirs and passed to curl via private `--config` files, not
  argv; diagnostics redacts JSON-quoted secrets, full Basic/Digest
  Authorization values and numeric sensitive keys; crash temp files are
  unique; vault accepts legacy `Salted__` only when metadata marks the entry
  legacy, closing prefix-strip HMAC bypass; backup import catches
  corrupt/unsupported members and rolls back mid-swap failures.
- **Hub/payloads**: Hub installs bind the entry and digest to the verified
  catalog object, production key path ignores env overrides as root, Hub
  provenance fails closed to no scopes if grants/metadata are removed, grants
  are locked/atomic, imports use unique temp dirs, Hub commands cannot spoof
  scope overrides or run inline shell code, and payload environments no longer
  inherit host secrets with an added `RLIMIT_NPROC`.
- **OTA and health**: OTA manifests must match the selected channel, download
  fallback uses one deterministic private directory, health markers are only
  cleared by the post-start watchdog after a sustained-health check, marker
  identity is rechecked before rollback/clear, malformed markers are removed,
  rollback runs restored `post-update.sh` and refreshes all units/journald.
- **Install/uninstall/tools**: install and image builder install the same unit
  set and sudoers drop-in; uninstall removes units, masks/wants links,
  sudoers, NetworkManager/modprobe/journald configs; tune preserves first
  backups and writes settings atomically; setup portal uses a per-start WPA2
  password and per-session CSRF token, refuses symlinked `authorized_keys`,
  applies secure defaults when already connected and cleans the AP on
  SIGTERM/timeout; OTA publishing preserves the other channel and referenced
  artifact, runs `check-release.py` and Hub signature verification, and
  notification tools follow beta manifests; release notes show `build_date`;
  Hub/pack/pet tooling validates malformed JSON and swaps pet assets
  atomically; CYD servers/flash-sd/panic-stop/crash/updater/Pillow floor are
  hardened.

### Tests

- Host suite: **988 passed, 1 skipped**; `tests/test_hardening.py` now covers
  47 regressions (vault legacy gate, Sub-GHz malformed packs, APNet rule
  preservation, KTOX rollback, Strike IPv6/port validation, OTA channel
  mismatch, diagnostics JSON/Basic/numeric redaction, backup CRC rejection,
  setup symlink refusal, Hub catalog binding/provenance, wardrive curl config
  secrecy, queue malformed rows, Hub SDK scope/shell guards, health marker
  validation, crash state corruption, pet mood previews and more).
  `ruff --select F,E9` passes.

## 0.81.0 — 2026-12-25

Whole-device hardening and reliability release from a full audit of the web,
radio, payload, storage, UI and release paths. Everything remains
offline-first, local-only and scope/confirmation-gated; secrets stay redacted
and excluded from diagnostics, backups and reports.

### Web, authentication and uploads

- **Dashboard POST buttons fixed**: the main web dashboard now defines the
  missing `post()` fetch helper; Save settings/keys, file upload/delete, API
  key test, GPS update/start and Clear loot work again instead of throwing
  `ReferenceError` and showing a misleading link-down error.
- **Terminal requires real protection**: `/terminal` and `/api/terminal/*`
  now require a password-protected authenticated session; open-access mode
  returns HTTP 403 asking the operator to enable Web UI password protection.
  The setup wizard's blank password field now keeps the default `admin`
  protection instead of silently provisioning open access.
- **Form typing preserved**: the global dashboard keydown handler no longer
  steals typing from inputs, selects, buttons, links or editable fields.
- **Upload/export hardening**: Nightrider upload/test-key bodies get size and
  JSON content-type guards, web backup/diagnostics exports clean up their
  temporary ZIPs, backup imports use unique private temp files, and the
  retry-all route refuses concurrent runs.
- **BadUSB upload page**: starts only from the explicit **Browser upload**
  action (not on screen entry), binds the next free port if 8081 is busy, and
  requires a per-session token on the page and every API route. The token is
  shown only in the private screen URL and redacted from logs.

### Radios, wardrive and system lifecycle

- **Scanner/thread safety**: Wi-Fi, Nightrider, Recon, WIDS, People Radar, RF
  survey, RTL-433 sensors, LoRa, GPIO monitor, CSI, Geiger and Wardrive now use
  a fresh stop event per run, join workers with real timeouts and never drop a
  live thread reference or resurrect a stopped worker. `iw`/`nmcli` scans are
  killed promptly on stop.
- **RF survey**: restart resets samples, dedupe, LoRa and GPS caches; JSONL
  files are created exclusively with unique names; phone GPS updates validate
  finite latitude/longitude/accuracy in both Wardrive and RF survey.
- **Wardrive/Nightrider**: unique recording filenames (no same-second
  overwrite), locked atomic upload ledger/queue with unique temp files,
  single-service queue completion, shared target resolution for
  `upload_both`, retention refuses fresh/active files, active recordings are
  blocked from upload, GPS validation is finite/range checked, and Nightrider
  freshness accepts both wall-clock and monotonic scanner stamps correctly.
- **Spectrum/plug/LAN tools**: missing `rtl_power` bins keep their positional
  frequency slots (reported as `missing_bins`), monitor setup/recovery restores
  the adapter on failure and joins recovery threads, export progress uses
  0..1; Plug now stops `mitmdump`, rolls back partial NAT rules and parses
  portal forms with `parse_qs`/`csv.writer`; LAN Ops exercises a process-group
  watchdog against hung children; NetPoison ignores command-log lines when
  finding relay candidates; credential/hash/loot files and folders are 0600/0700;
  BlueKey releases HID keys in `finally`; posture labels Privacy-only WEP
  correctly; tracker state writes are locked/atomic; bracketed IPv6 targets
  parse correctly; wardrive tool temp files are cleaned on error paths; Pwnagotchi
  falls back when `tomllib` is absent and resumes paused desktops off-thread.

### Scope, payloads, vault and OTA

- **Scope enforcement**: Attack Lab passes the actual target BSSID for deauth,
  PMKID, handshake and WPS actions; Evil Portal scope-checks its target BSSID
  for deauth/verification; `ScopeGuard` supports exact BSSID allow entries;
  Onslaught/Aftermath reject off-host login form actions and block redirected
  cross-host requests.
- **Payload safety**: manifest `entry` paths must stay inside the payload
  folder (validated for local/Hub manifests and enforced by the runner);
  Hub install failure preserves the old payload when restore fails, grant
  persistence failures roll back, and deleting a Hub payload revokes its grant;
  the payload SDK infers/requires scopes for Hub commands, blocks off-scope
  redirects and connects/checks resolved scoped addresses.
- **Authenticated vault**: new vault entries use AES-256-CBC + PBKDF2 with an
  HMAC-SHA256 encrypt-then-MAC envelope and a versioned header; legacy
  `Salted__` entries remain readable; wrong passphrases/tampering are rejected
  before writes; failed original unlink rolls the entry back; the passphrase is
  passed over a pipe rather than the environment.
- **Backup/OTA**: backup import prevalidates every member/path (including
  double-slash and backslash tricks) and stages writes privately before
  swapping; OTA staging requires a private owned directory, rechecks SHA-256
  immediately before extraction, serialises apply/restore with a lock, refuses
  auto-apply while a health marker is pending or the version was already
  applied, and passes the resolved upload target to both upload services.
  Release tooling supports `CINDER_RELEASE_CHANNEL=beta` (`version-beta.json`)
  and no longer posts locally to Discord.
- **UI/diagnostics reliability**: per-screen arrow alias overrides keep
  command keys (`c`, `f`, `x`) working where advertised; Doctor/Setup checks and
  Mission counts run in jobs; Home caches slow module statuses; Mission/Pet
  state loading validates types; Sub-GHz listening survives child screens and
  pack delete updates header counts; Jobs centre keeps selection and freezes
  elapsed time; job callbacks marshal to the UI thread; the device terminal no
  longer forks inside a threaded process, reaps children and keeps running
  under overlays; job cancellation handles unmocked/partial jobs gracefully.

### Tests

- Host suite: **962 passed, 1 skipped**; new `tests/test_hardening.py` covers
  the audit regressions (web post/form handling, terminal auth, BadUSB token
  gate, config limits, BSSID scope, vault tamper/rollback, backup prevalidation,
  upload queue single-service/concurrency, upload target, GPS validation,
  unique recordings, retention freshness, thread-safe jobs, off-host forms,
  payload traversal, IPv6 parsing, export cleanup, Sub-GHz pack count, RF survey
  restart, Doctor GPS status, WEP posture and more). `ruff --select F,E9` and
  Node JS syntax checks pass.

## 0.80.0 — 2026-12-25

Consolidated field-flow, Doctor/Setup, web-parity, design-system, ecosystem and
reliability polish release. All new functionality stays offline-first,
local-only, scope-gated and confirm-gated where it acts; secrets remain
redacted and excluded from backups/reports/diagnostics.

### Field flow and workspaces

- **Workspace profiles**: `cinder/profiles.py` adds Field, Lab, Passive and
  Travel presets and `Settings.workspace_profile` (persisted, validated).
  Settings → **Workspace profile** cycles and applies the preset (privacy
  blur/hostnames, monitor wardrive, auto-upload, reduced motion, scope) with a
  toast and event log.
- **Mission & Report**: `cinder/hardware/mission_report.py` and
  `cinder/screens/mission_report.py` add named mission start/stop, case/client,
  redacted notes and timeline notes. Export writes
  `loot/reports/mission-report-*.zip` (0600) with `report.md`, `report.html`,
  `manifest.json`, `timeline.json` and a hashed `loot-index.json`; timeline
  events are limited to the mission window; secrets are redacted.
- **Jobs centre**: `cinder/screens/jobs.py` lists active/recent jobs with
  overall progress, cancel and bounded output detail; `Ctrl+J` opens it from
  any non-terminal screen, and System/command palette link to it. Home adds
  Mission & Report, Cinder Doctor, Jobs, Vault and Licenses modules.

### Doctor, Setup and trust tools

- **Cinder Doctor** (`cinder/hardware/doctor.py`, `cinder/screens/doctor.py`):
  consolidated checks for display/input, storage/thermal/battery, radios, hash
  tools, API keys, retry queue, internet, web UI, OTA health and recent errors,
  with statuses, summary counts, text report, actions and diagnostics.
- **Setup wizard** walks hardware, Wi-Fi, GPS, API keys, toolchain, theme,
  web UI and diagnostics. **Caps / HATs** shows cap/radio detection and power
  rails.
- **Config backups** (`cinder/hardware/backup.py`, `cinder/screens/backup.py`):
  export/import ZIP with manifest, settings (password hash cleared + API keys
  excluded by default), scope, baselines, mission metadata, upload ledger,
  themes and GATT/NFC config. Import validates manifest, paths, member count
  and size, and refuses traversal; optional secret export is explicit.
- **Encrypted vault** (`cinder/hardware/vault.py`, `cinder/screens/vault.py`):
  optional OpenSSL AES-256-CBC + PBKDF2 (200000 iterations, SHA-256) lock for
  loot files; locking removes the original and unlocking verifies the
  passphrase/restores it; passphrases are never stored.
- **Licenses / SBOM** screen lists bundled components, licenses and notices.

### Web parity and companion

- **Web settings API/UI**: authenticated `GET/POST /api/settings` for
  auto-upload, retention/storage cap, filming/hostname privacy, reduced motion,
  clock and workspace profile, with server-side validation; HTML panel added.
- **Live events + PWA**: authenticated SSE `/api/events` streams status,
  upload/files and activity payloads; public `/manifest.webmanifest` and
  `/sw.js` make the dashboard installable with a service-worker shell cache.
- **Web backups and diagnostics**: `GET /api/backup/export`,
  `POST /api/backup/import` (octet-stream ZIP) and `GET /api/diagnostics/export`
  with buttons in the Settings panel. Existing web file manager/key tests
  remain.

### Design system and themes

- **UI components**: `cinder/ui/components.py` provides shared `badge`,
  `status_badge`, `section_label`, `meter` and `key_value` primitives with
  status colour integration.
- **Cinder Daylight** built-in theme (`assets/themes/cinder-daylight/`) adds a
  high-contrast light palette while preserving the Pager theme structure.
- **Performance budgets** documented in `docs/performance.md` and checked by
  host tests (draw budgets, bounded job output/list, scoped report hashing).

### Ecosystem and trust

- **Payload Hub 2.0**: list shows installed → offered versions/state;
  detail adds requirements preflight (tools/payloads, prefixes supported),
  changelog view, install review lines (risk/scopes/files/requirements/notes)
  and uninstall that removes the Hub payload directory and revokes its scope
  grant. `hub.uninstall`, `hub.preflight`, `hub.changelog_lines` and
  `store.revoke_grant` are unit-tested; missing requirements block install.
- **OTA 0.80**: `update.check(..., channel=...)` selects stable
  `version.json` or beta `version-beta.json`; Updates screen adds release
  channel, release notes view from the signed manifest, explicit opt-in
  **Apply on charger** with 6-hour rate limit/state file and automatic
  rollback on failed verification, and rollback detail showing the backup
  version. Settings/worker integration is opt-in and off by default.
- **Toolchain 0.80**: `toolchain.selftest(key)` runs focused version probes
  and flags below-minimum tools; `toolchain.run_source_build` executes fixed
  recipes (hashcat, hcxdumptool, hcxtools, rtl_433, bettercap) through
  confirmed `apt-get`/`git`/`make`/`cmake` steps with cleanup. Toolchain
  screen adds `s` self-test, `b` source build and a Source-build helper screen.
- **Release check**: `tools/check-release.py` validates version consistency
  across `version.py`, `pyproject.toml`, `CHANGELOG.md`, `README.md` and
  `docs/compatibility.md`, ISO build date, performance budget docs and the
  bundled Hub public key.

### Reliability

- **Crash handling**: `cinder/crash.py` writes redacted
  `logs/crash/crash-*.txt` (0700/0600) with traceback plus diagnostics bundle
  attempt; the top-level `main()` catches unexpected exceptions, prints a
  concise error, shuts down and returns 1. The next start records a one-time
  **Recovered from crash** activity. Error Output screens offer `d` to generate
  a diagnostics bundle directly.
- Docs updated: `README.md`, `docs/workflows.md` (new),
  `docs/compatibility.md`, `docs/performance.md`, `docs/webui.md`,
  `docs/diagnostics.md`, `docs/payload-hub.md`, `docs/toolchain.md`.

Added 0.80 tests covering profiles, mission/report export + redaction, jobs
centre/Ctrl+J, Doctor/Setup/Caps, config backups/validation, vault encryption,
web settings/SSE/PWA/backup/diagnostics, Hub preflight/uninstall/changelog,
OTA channels/notes/apply-on-charge/failure rollback, toolchain self-test/source
build, OutputScreen diagnostics, crash report/recovery/top-level handler,
components/daylight theme golden checks, performance budgets and release check;
the suite is 941 passed, 1 skipped.

## 0.75.0 — 2026-12-25

### Upload workflow quick wins

- **Web UI wardrive multi-select**: the Cinder web UI file manager now has
  per-file checkboxes plus SELECT ALL, UPLOAD SELECTED (N) and DELETE
  SELECTED (N) buttons. The backend uploads a selected batch sequentially and
  reports `current (done/total)` progress in `/api/nightrider`; delete handles
  batches and still blocks the active recording. Files show `WiGLE OK/FAIL/-`,
  `WDGWars OK/FAIL/-`, `queued` and `uploaded` badges.
- **Upload speed/ETA and server stats**: curl upload progress now includes
  speed and ETA in the Output screen/labels (`1.8 MB/s · ETA 0:45`) using the
  actual part size, while progress percentages remain mapped to the overall
  bar. WiGLE/WDGWars JSON responses are summarised with numeric counters and
  quota fields (`imported`, `duplicates`, `bad_rows`, `no_gps`, `quota_*`, …)
  in the log, ledger message and details view.
- **Key validator**: added **TEST WiGLE** (GET `/api/v2/profile/user`) and
  **TEST WDGWARS** (GET `/api/me`) buttons to the web UI keys panel, a new
  `/api/nightrider/test-keys` endpoint, `Wardrive files → T` on-device key
  testing, and `wardrive.validate_wigle_key` / `validate_wdgwars_key` /
  `test_keys` helpers. Invalid/missing keys are reported without uploading a
  CSV; the keys themselves are never echoed back.
- **Auto-upload and retention settings**: new Settings → **Auto-upload
  wardrives** (default off), **Wardrive retention** days and **Wardrive
  storage cap** MiB. When auto-upload is enabled, stopping Wardrive/Nightrider
  queues the finished CSV; if on Wi-Fi and charging it starts a background
  upload immediately, otherwise it stays queued with the reason. Retention
  deletes only files uploaded to all configured services, respects the active
  recording, enforces the storage cap oldest-first, and runs from the
  background upload worker and CSV tools.
- **Wardrive CSV tools** (Wardrive files → `C`, command palette): streaming
  summary (rows/WiFi/BLE/BLE-only/upload status), export summary text to
  `loot/wardrive/summary-*.txt`, merge selected/all into a new deduplicated
  CSV, compact/dedupe files atomically (clearing upload ledger/queue for
  changed files), strip BLE rows into new `-wifi.csv` copies, remove BLE-only
  files, and apply retention on demand.
- **Redacted diagnostics bundle**: System → **Diagnostics bundle** writes
  `loot/diagnostics/cinder-diagnostics-*.zip` (0600) with manifest, system
  health, toolchain status, capabilities, radio/Bluetooth state, upload
  keys/ledger/queue summary (booleans only), settings (password hash
  redacted), recent activity and redacted session log tails. API tokens/keys,
  passwords, 64-hex secrets, Authorization values and URL credentials are
  scrubbed; credential files are never included.

Added 16 tests covering upload progress/stats/keys, batch web UI upload/delete
and key checks, auto-queue conditions and worker, retention/cap cleanup,
CSV merge/compact/strip/delete/summary, diagnostics redaction and screens; the
suite is 920 passed, 1 skipped.

## 0.74.0 — 2026-12-25

### Fixed: progress label vs bar, and WDGWars prep/retry

- **Progress label now matches the overall bar.** `_StageJob` maps nested
  stages (batch file → service → CSV part) onto the overall job and rewrites
  the label with the overall percentage. WiGLE finishing first now shows
  `WiGLE 50%` (not `WiGLE 100%` with a half-full bar), then
  `WDGWars starting...`, `WDGWars 75%`, and finally `WDGWars 100%`.
- **WDGWars reliably starts after WiGLE** with explicit log lines
  (`+ WiGLE upload starting`, `+ WDGWars upload starting`,
  `+ preparing WDGWars CSV`) and progress at the stage boundary.
- **Streaming WDGWars preparation for large files.** `_wifi_only_csv` and
  `_split_csv_file` no longer load a 90+ MB CSV into a Python line list; a new
  `_wdgwars_parts` pass filters BLE rows and splits Wi-Fi rows into ≤30 MiB
  same-header parts in one streaming pass, avoiding the memory/SD stall that
  could freeze the device after WiGLE completed. WiGLE splitting also streams.
- **Partial retry queue keeps successful services.** `upload_queue.record_upload`
  parses the `WiGLE: OK/FAIL` / `WDGWars: OK/FAIL` summary lines, so a partial
  batch (WiGLE OK, WDGWars failed) queues only the failed service instead of
  re-uploading the whole file to WiGLE.
- **Invalid WDGWars key warning** in the Wardrive files upload confirmation and
  upload log (`key invalid` vs `key set`).

Added tests for stage label/bar agreement at every sample, both services
running with explicit prep logs, streaming mixed BLE/Wi-Fi splitting, and
partial-queue service preservation; the suite is 904 passed, 1 skipped.

## 0.73.0 — 2026-12-25

### Wardrive file manager: select, upload, status and delete

- Added a shared **Wardrive files** manager reachable from **Recon → Wardrive →
  Wardrive files**, **Nightrider (`f`)**, the command palette, and web-UI
  links. The old plain-text file list has been replaced.
- Shows every local wardrive CSV with date/time, size, selection checkbox and
  per-service status badges: `W✓/W✗/W–` (WiGLE), `D✓/D✗/D–` (WDGWars), `Q`
  (queued for retry) and `REC` (currently recording, locked). The header
  summarises files, uploaded/partial/queued counts and selection count.
- **Multi-select and batch actions**: Space toggles the highlighted file,
  `A` selects/clears all non-recording files, `U` uploads selected files (or
  the current file when none are selected) sequentially through one confirmed
  output job with per-file and overall progress, and `D` deletes selected files
  with one confirmation. Recording files are skipped with a clear message.
- **Persistent upload ledger**: per-service results/messages/timestamps are
  stored in `wardrive/uploads.json` (0600) from manual uploads, batch uploads,
  queued retries and web-UI uploads. Files show uploaded status across
  restarts. Deleting a file removes its CSV, ledger record and retry-queue
  entry together.
- **File details** (`Enter`): size/mtime, WiGLE/WDGWars status and messages,
  queue state/attempts, upload-this-file, toggle selection, delete and a full
  upload-details text view.
- Web UI `nightrider_status` now includes the same upload state per file and
  the web file list shows `WiGLE OK/FAIL/- · WDGWars OK/FAIL/-` plus queue
  status; web deletes use the same ledger/queue cleanup helper.

Added 11 tests covering ledger round-trip/state merging, bad-ledger safety,
upload_both/queue ledger recording, file delete cleanup, statuses/selection,
batch upload output flow, confirmed/active-safe deletion, detail actions,
Wardrive/Nightrider entry points and web-UI status/delete; the suite is 900
passed, 1 skipped.

## 0.72.0 — 2026-12-25

### Fixed: wardrive uploads stuck at 0%

- Wardrive/Nightrider uploads now stream curl's progress bar into the output
  job: the progress label shows `WiGLE n%` / `WDGWars n%` (or
  `WiGLE 2/3 45%` while chunked) and milestone lines appear in the log instead
  of blocking at `0%` until the request finishes. The progress bar/error
  cleaning never leaks curl's `####` bar into the result text.
- `OutputScreen` now marks itself dirty whenever job progress changes, so the
  percentage and bar redraw as soon as curl reports progress.
- Added size-aware timeouts: uploads get `max(180s, 1800s cap, 60s + size/64
  KiB/s)` per service instead of a fixed 180s, and the output-job timeout is
  raised to cover WiGLE + WDGWars (including large-CSV parts). Cancel (Esc)
  terminates curl and reports `upload cancelled`; timeouts report
  `upload timed out after Ns`.
- Large CSVs are split into same-header temp parts before upload so they stay
  under service limits: WDGWars parts are capped at 30 MiB (under its 35 MB
  `upload-csv` limit) and WiGLE parts at 160 MiB (under its 180 MiB limit).
  Each part has its own progress stage and temp files are removed on success,
  failure or cancel.
- The upload screen logs the file size and per-service timeout before the
  request, and the upload queue retry screens use the same size-aware job
  timeout.
- Diagnosed from a live 93 MB wardrive CSV (`wardrive-20261222-180112.csv`):
  the old fixed 180s `curl` call and blocking `subprocess.run` kept the screen
  at 0%; WDGWars also enforces a 35 MB per-request cap.

Added 9 tests covering size-scaled timeouts, curl progress streaming, staged
progress mapping, cancel/timeout termination, curl-error cleanup, chunked
WDGWars uploads with temp cleanup, and OutputScreen progress redraws; the
suite is 889 passed, 1 skipped.

## 0.71.0 — 2026-12-24

### Rogue AP / WIDS (Field)

- Added **Field → Rogue AP / WIDS** (also **Wi-Fi → Rogue AP / WIDS**).
  **Save baseline** stores known BSSIDs, SSIDs, security and channels at
  `<data>/wids/baseline.json` (0600); **Analyze cached scan** compares the
  passive scan against it and flags evil-twin candidates (known SSID, new
  BSSID, weaker security), security downgrades on known BSSIDs, new BSSIDs for
  known SSIDs, SSID/channel changes, mixed-security SSID clusters and new open
  networks.
- Added a passive **monitor WIDS** receiver for monitor-capable USB adapters:
  channel hopping, raw 802.11 management parsing, deauth flood (12+ in 5s),
  disassoc flood (10+ in 5s), evil-twin/security-downgrade beacons and
  beacon SSID changes. Receive-only; adapter state is restored on stop, panic
  stop or shutdown. Simulator fixture included.

### AFTERMATH API surface discovery

- AFTERMATH now captures an API surface during the same read-only GET crawl:
  script bundles are fetched once (up to 10, 512 KiB each) and scanned for
  quoted endpoint paths; inline scripts and API-like form actions are recorded;
  OpenAPI/Swagger JSON and simple YAML path tables are parsed; GraphQL
  endpoints are probed with one read-only GET introspection query per endpoint
  (up to 4 endpoints) to list query/mutation fields and schema types.
- New `a` API view lists endpoints by kind (`endpoint`, `graphql`, `openapi`,
  `websocket`, `form`), OpenAPI documents and paths, GraphQL fields/types and
  scanned JS bundles. The sitemap JSON now includes an `api` object with
  endpoint/OpenAPI/GraphQL/JS data; forms remain unsubmitted and the password is
  still never written. Help and hints updated.

### IoT / Matter / Thread mDNS discovery (Network)

- Added **Network → IoT / Matter**: sends one confirmed mDNS DNS-SD query burst
  (PTR questions with the unicast-response bit) for Matter operational and
  commissionable services, Thread Border Router (`_meshcop`), HomeKit, Google
  Cast/AirPlay/Spotify, printers and common LAN services.
- Parses DNS compression plus PTR/SRV/TXT/A/AAAA records into service
  instances with category, host, port, IPv4/IPv6 and decoded TXT key/values.
  Card lists services with detail views; exports JSON to `loot/iot` (0600).

### RF Sensors with rtl_433 (Field)

- Added **Field → RF Sensors** for passive RTL-SDR sensor decoding via
  `rtl_433 -F json`: weather stations, TPMS, remotes/contacts, meters and
  other decoders, with model/id/channel latest-value tracking, temperature/
  humidity/RSSI/code details, extra JSON fields, band switching
  (433.92/315/915/868.3 MHz), confirmed start/stop, export to `loot/rf433`
  (0600) and cleanup on leave/panic/shutdown. Simulator fixture included.
- Toolchain Health already lists `rtl_433` and `rtl_power`; use it to install
  or update the `rtl-433` package.

Added 13 tests (WIDS parsing/baseline/monitor/screen, API extraction and
end-to-end mock-server crawl, mDNS parser/compression/screen, rtl_433 parsing/
session/screen/panic); the suite is 880 passed, 1 skipped.

## 0.70.0 — 2026-12-24

### AP posture audit (Field)

- Added **Field → Wi-Fi Posture** and a **Wi-Fi → AP posture audit** entry. It
  parses cached `iw scan dump` blocks and NetworkManager scan rows into a
  per-BSSID security grade (A–F) with findings, without needing a monitor
  adapter or new probe requests.
- Detects WPA3-SAE / SAE-H2E, OWE, WPA2/WPA3 transition mode, PMF
  required/optional/off (RSN capabilities), WPS enabled/locked, legacy
  WPA/TKIP/WEP, 802.11r/k/v hints, and Wi-Fi 6/7 (HE, EHT, MLO) indicators.
- Grades and sorts APs with findings and a summary strip; active fresh scans
  are scope-gated and confirmed, cached refresh is passive. Exports JSON under
  `loot/posture/audit-*.json` (directory 0700, file 0600).

### hcxtools 8.x / hashcat 8 compatibility

- Added a shared `hctools` helper that parses installed versions, inspects
  converted hash files and detects `WPA*03` / `WPA*04` WPA-FT-PSK lines.
  Older hashcat builds reject those lines, so Attack Lab, Cracking and SCALPEL
  now log exact versions and fail early with an actionable message when
  hashcat 8+ is required. hcxdumptool 7/8 capture arguments are centralised and
  kept compatible (band-suffixed channels, `--bpf`, `--rds`).
- Toolchain Health flags hcxdumptool/hcxtools older than 8.1 and hashcat older
  than 8.0, and warns when hcxdumptool and hcxpcapngtool are from mismatched
  releases.

### BLE GATT Lab (Tools)

- Added **Tools → BLE GATT Lab** (also reachable from Bluetooth): scan BLE
  devices, connect through the bundled Bumble HCI stack, enumerate services,
  characteristics and descriptors, read values, write hex payloads, subscribe
  to notifications, inspect UUID/handle/property details and save profiles under
  `loot/gatt/` (0600). `bluetoothd` is paused while connected and restored on
  disconnect, panic stop or exit. Writes, subscriptions and connections require
  scope + confirmation; an in-memory simulator provides a full offline fixture
  for host tests and screenshots.

### System toolchain health

- Added **System → Toolchain health**: audits the versions of 18 external tools
  Cinder drives (hcxdumptool, hcxtools, hashcat, aircrack-ng, reaver, hostapd,
  dnsmasq, bettercap, nmap, tshark, tcpdump, Responder, NetExec, arp-scan,
  rtl_433, rtl_power, BlueZ tools) with grouped status, missing/outdated
  summaries, a full text report, and confirmed **Install missing** /
  **Upgrade outdated** actions that run `apt-get update` + `apt-get install`
  with live output. No packages are removed or configured.

Added 17 tests covering parsing, grading, exports, version/hash compatibility,
cracking rejection, toolchain detection/apt planning, GATT models/session,
screen flows and panic cleanup; the suite is 867 passed, 1 skipped.

## 0.69.0 — 2026-12-22

### AFTERMATH authenticated surface map (Network)

- Added **Network → Aftermath** as the follow-up to ONSLAUGHT: press `a` on a
  breach result, or `l` to load the newest ONSLAUGHT breach, to prefill the
  target, username and password. AFTERMATH logs in once through the discovered
  HTML form and crawls the same-origin authenticated area with read-only GET
  requests.
- Records each page's path, title, HTTP status, size, forms (action, method,
  field names, password/file/risk flags) and risk hints. Forms are never
  submitted; logout links, static assets, external hosts and off-host
  redirects are skipped. Default cap 80 pages (hard 200), depth 4, 0.12 s
  delay, up to 120 links per page; aborts on HTTP 429 or three consecutive
  unreachable pages.
- New cool-toned **web map** cockpit: root target at the centre, discovered
  pages on rings, pulsing risky nodes, scan beam and discovery rings; page
  stream with HTTP chip; surface risk ledger with pages/forms/risky counts and
  `PIVOT READY`. Saves `loot/aftermath/sitemap-*.json` (directory 0700, file
  0600); the password is never written to the sitemap or logs.
- Scope check plus one explicit **Map** confirmation; stop, abort, panic stop
  and shutdown cancel the crawl worker. Controls: `x` map/stop, `t` target,
  `u` username, `p` password (memory only), `l` latest breach, `m` page cap,
  `?` help, `Esc` back/abort. Activity summary and 14 tests with a local mock
  web app.

### NFC GHOST card reader, cloner and emulator (Field)

- Added **Field → NFC Ghost** driving the ST25R3916 NFC front-end on Cap
  CC1101 through `/dev/spidev0.2` (SPI mode 1, 5 MHz, runtime BSP overlay
  `spi0-spidev2-gpio22-overlay`, GPIO26 POWER_EN + EXT 5 V).
- Scan reads NFC-A UID/ATQA/SAK and dumps Type 2 (NTAG/Ultralight) memory page
  by page; decodes NDEF Text, URI, MIME, WiFi WSC SSID/key and raw records.
  Non-Type-2 cards show identity only; `o` opens the stock RFID app for
  MIFARE Classic sector dumps.
- Saves card profiles locally under `loot/nfc/card-*.json` (directory 0700,
  file 0600). Clone writes Type 2 user memory pages 4+ to another
  NDEF-formatted tag with capacity check and first-block verification (target
  UID unchanged); `t` writes a custom URI or Text NDEF payload; `e` emulates a
  saved Type 2 card as a passive NFC-A listener (REQA/WUPA, anticollision,
  SELECT, READ/FAST_READ, GET_VERSION, WRITE ACK, PWD_AUTH, HLTA). `l` cycles
  saved profiles.
- Magenta heist-themed cockpit: gold-chip contactless card with field
  rings/sweep/progress arc, big UID dossier with NDEF summary, scrolling hex
  memory X-ray and pages/records/mode/progress telemetry. Scan, clone, write
  and emulate each require confirmation; clone/write verify the first written
  block.
- Activity summaries and 17 tests using a fake ST25R3916 backend, plus the
  overlay loader and missing-cap fault path verified on the device. Live card
  read/clone/emulate awaits a seated Cap CC1101 (the test unit had the LoRa cap
  attached).

## 0.68.0 — 2026-12-20

### ONSLAUGHT login-storm cockpit (Network)

- **New Network → Onslaught module**: a scope-checked HTTP form login-storm
  tool for authorized testing. It discovers an HTML login form (including
  hidden/CSRF fields and submit buttons), tests usernames and passwords one
  request at a time with a 0.25 s delay, and stops on HTTP 429 or three
  unreachable attempts. Works over managed Wi-Fi or Ethernet with no USB
  monitor adapter.
- **Detection**: without configuration ONSLAUGHT sends one bogus baseline
  login and flags a changed path or sufficiently different response body. An
  optional success keyword overrides auto-detection. A small built-in
  username/password list works out of the box; custom plain-text or `.gz`
  wordlists are streamed from `wordlists/`, `/usr/share/wordlists/` or an
  absolute path and capped at 20,000 unique entries.
- **Animated vault-breach dashboard**: rotating lock dial with progress arc
  and scanner sweep, digital-rain candidate stream with colour-split
  credentials, live attack-pulse waveform, attempt/rate/HTTP/stage telemetry
  and pulsing status frames. A breach flips the cockpit acid green with an
  `ACCESS GRANTED` plate and `VAULT OPEN` lock. Fits 320×170.
- **Safety and storage**: every launch passes Cinder's scope check and one
  explicit **Breach** confirmation. Successful credentials stay on-device in
  `loot/onslaught/breach-*.json` (directory 0700, file 0600); the activity feed
  and session log record the target, username and attempt count without the
  password. Config persists at `cache/onslaught.json` (0600).
- **Controls**: `x` start/stop, `t` target, `u` usernames, `p` wordlist,
  `k` success marker, `?` help, `Esc` back/abort. Leaving the screen, panic
  stop or shutdown aborts a running storm.
- Added 22 tests with a local mock login server covering form parsing and
  discovery, auto-detect and keyword breaches, 0600 loot, exhaustion, HTTP 429
  abort, unreachable targets, stop/cancel, config and wordlist handling,
  activity summaries, screen states/animation, scope blocking, confirm flow
  and panic stop.

## 0.67.4 — 2026-12-18

### Per-device saved Wi-Fi networks

- Saved Wi-Fi profiles are read only from each device's own NetworkManager
  configuration; no SSIDs or credentials are bundled or shipped to other
  users. Replaced example/test network names with generic placeholders in the
  repository docs and fixtures.

## 0.67.3 — 2026-12-18

### Saved Wi-Fi auto-reconnect and upload queue cleanup

- **Previously used Wi-Fi networks are now listed and reconnect without a
  password prompt.** The Wi-Fi screen's Saved networks entry opens the
  NetworkManager profiles, and Connect to Wi-Fi shows saved networks first.
  Selecting one runs `nmcli connection up` with its saved credentials; entering
  a saved SSID manually does the same. New connections are marked
  `autoconnect=yes`.
- **Background auto-reconnect.** When no Wi-Fi link is up, Cinder checks for a
  visible saved NetworkManager profile and reconnects automatically (paused
  while Nightrider/Wardrive or Recon are actively using the radio). Profiles
  left bound to a removed interface such as `wlan1` are unbound for the
  internal radio instead of blocking the connection.
- **Upload queue duplicate cleanup.** WDGWars "already uploaded ... same
  byte-for-byte content" replies are treated as success instead of endless
  retries. Fully successful uploads are removed from the queue; partial
  uploads keep only the unfinished service for retry. The previously stuck
  queue entries clear on the next retry pass.
- Added tests for saved-profile parsing, saved reconnect, background
  reconnection and upload-queue duplicate/partial cleanup.

## 0.67.2 — 2026-12-18

### Fixed wardrive upload feedback and preflight

- Nightrider, Wardrive and Pet uploads now open a live **Output** screen
  showing the target CSV, saved key status, connection/upload progress and
  separate WiGLE/WDGWars results instead of running silently in the background.
- Upload actions preflight missing API keys and refuse uploading the active
  recording file; Wi-Fi without internet now fails visibly after a short
  connect timeout (`curl --connect-timeout 10`) instead of appearing to do
  nothing.
- The Wardrive screen's Upload latest action now sends to WiGLE and WDGWars
  consistently with Nightrider/Pet.
- Added tests for upload preflight, active-file protection, live output and
  curl connect timeout; suite is 783 passed, 1 skipped, ruff clean.

## 0.67.1 — 2026-12-18

### Fixed Payload Hub install crash

- Installing or updating a payload from the signed **Payload Hub** no longer
  crashes Cinder during completion logging (`SessionLog.event() got multiple
  values for argument 'message'`). Hub installs still use the normal one-tap
  confirmation and require no passcode.
- Fixed the same logging-argument collision in payload import/delete and IR
  import/export events.
- Added a regression test for the Hub install callback.

## 0.67.0 — 2026-12-18

### Cap LoRa-1262 GPS/LoRa and passwordless App Store

- **Cap LoRa-1262 GNSS now powers up and starts automatically.** Cardputer
  boots with `ext_5v_out` off, so Cinder's probe never saw the cap and gpsd
  never received NMEA. Shared `cappower` control now enables the EXT/Grove
  5V rails at Cinder startup and before every GPS/LoRa/CC1101 cap probe, and
  keeps them on while gpsd is using the shared cap.
- **GPS hotplug is immediate and wakes the receiver.** The watcher checks at
  startup instead of waiting, configures `/dev/ttyS0` at 115200 8N1, sends
  the CASIC wake query (`$PCAS06,0*1B`), detects the cap by I2C `0x43` or
  live NMEA, and restarts a socket-activated gpsd without `-n` so gpsd
  streams on the cap. The GPS screen shows `cap pwr on` and the NMEA view
  can start gpsd itself.
- **LoRa SX1262 probe and power.** `Sx1262.probe()` powers the cap before
  checking the antenna switch, stale device errors are cleared before the
  TCXO/config sequence, and stopping LoRa no longer cuts the shared rail
  (which also powers the GNSS receiver).
- **All CardputerZero caps.** CC1101 probing powers the shared rail before
  checking for the LoRa cap, and the GPS, LoRa and sub-GHz screens link to
  the stock CardputerZero cap apps (GPS, LoRa, SubG Chat, NFC) through the
  installed APPLaunch entries. Cinder releases its gpsd/radio sessions
  before launching a stock cap app and resumes after it exits.
- **Passwordless App Store.** The stock App Store validates privileges with
  `sudo -v`, which still prompted for a password for `kali` despite
  NOPASSWD. Cinder now installs and repairs
  `/etc/sudoers.d/zz-cinder-kali-nopasswd` (`Defaults:kali !authenticate`)
  at startup and on install/OTA update, so installs never ask for a
  password.
- Added tests for shared cap power, UART wake/prepare, immediate GPS
  hotplug, LoRa/CC1101 probe power ordering and the sudoers drop-in; full
  suite is 778 passed, 1 skipped with `ruff check --select F,E9` clean.

## 0.66.0 — 2026-12-16

### RF waveform bench and Cinder NetPoison

- **RF Waveform Bench** — Sub-GHz capture detail now opens an on-device
  waveform viewer (`w`) with edge/frame statistics, protocol/code decode,
  zoom, timing jitter and repeat profile controls. Captures can be compared
  side-by-side (`c`) and a captured fixed-code PWM family can be rebuilt into
  a sweep list for confirmed transmits.
- **IR waveform captures** — `Infrared -> Raw capture + waveform` records
  passive `mode2` timings to loot, lists saved captures, opens the shared
  waveform viewer, compares captures and replays with the selected jitter and
  repeats. Raw captures can be deleted individually.
- **Cinder NetPoison** — new Network card and LAN Ops handoff for authorized
  wired lab testing: rogue IPv6 router advertisements (`scapy`), DHCPv6 DNS
  (`dnsmasq`, temporary `::1/64` cleanup), WPAD/DNS-rebinding lab with PAC
  server, NTLMv1/v2 hash extraction to hashcat `5500`/`5600` files, and an SMB
  relay chain screen with relay-candidate discovery, Responder poison,
  hash export, SOCKS/direct mode and `impacket-ntlmrelayx` launch. Every active
  sender requires scope and explicit confirmation; output stays under
  `/var/lib/cinder/loot/netpoison`.
- Added `tests/test_waveform.py` and `tests/test_netpoison.py`; full suite is
  767 passed with `ruff check --select F,E9 cinder tests tools` clean.

## 0.65.2 — 2026-12-15

### Monitor-mode wardrive engine

- Nightrider now tries passive monitor capture first when a monitor-capable
  USB Wi-Fi adapter is available. It reuses the Recon Radiotap parser and
  channel hopper for beacons, probe responses, hidden SSIDs, association/data
  frames, clients and probe requests while hopping 2.4/5 GHz.
- Managed `iw scan` is the automatic fallback when no monitor adapter is
  attached or the radio is busy. `Monitor-mode wardrive` is a Settings toggle.
- The Nightrider screen shows `MON` / `SCAN` in the live-feed header and the
  mode on the status line; session summary JSON/text includes Wi-Fi mode,
  client count and probe count.
- Added tests for monitor preference, managed fallback and monitor-only
  failure.

## 0.65.1 — 2026-12-15

### Stop gpsd socket activation from stealing the USB receiver

- `gpsd.socket` is enabled on this image with `DEVICES=/dev/ttyS0` at 115200.
  Probing gpsd could socket-activate it on the LoRa cap even when a USB GPS was
  selected.
- `_gpsd_connect()` now refuses to probe when no gpsd process exists, and
  `gpsd_running()` checks `/proc` before connecting.
- `ensure_gpsd()` reads the running gpsd command line, detects a mismatch with
  the requested receiver, stops `gpsd.socket`/`gpsd.service`, and restarts a
  raw gpsd on the selected USB or cap device.
- The hotplug watcher now reliably starts the Quectel LC86 when it appears.

## 0.65.0 — 2026-12-15

### Mission Control, GPS diagnostics, adapters, upload queue and session summary

- **Mission Control** — new Field card and command-palette action with GPS,
  receiver, Wi-Fi adapter, Nightrider, Recon, Pwnagotchi, upload queue and
  health summary.
- **GPS diagnostics** — receiver model/baud/device, fix/search timer, satellite
  and constellation counts, antenna mode (`OPEN` = internal patch `INT ANT`,
  `OK` = `EXT ANT`, `SHORT` = `ANT SHORT`), position/speed, settings and a
  read-only NMEA view. `r` restarts gpsd, `g` cycles source, `n` opens NMEA.
- **Auto-start gpsd** — background hotplug watcher starts/rebinds gpsd when a
  USB or cap GPS appears. Toggle in Settings.
- **Stable USB GPS identity** — serial receiver ranking prefers CH340/Quectel
  and diagnostics show by-id/by-path aliases.
- **Start on fix** — Nightrider/Pet sessions wait for a fresh GPS fix before
  creating the CSV, avoiding header-only files. Toggle in Settings; status
  shows `waiting for fix`.
- **Offline upload queue** — failed uploads with observations are queued in
  `wardrive/upload-queue.json`. WiGLE and WDGWars are retried independently
  with backoff when internet returns. New Nightrider `l` queue screen and web
  UI retry controls.
- **Wardrive summary** — stopping Nightrider writes `<csv>.summary.json` and
  shows duration, rows, Wi-Fi/BLE counts, unique MACs, fix rows, distance,
  average accuracy and last position.
- **Adapter Manager** — new Tools card listing Wi-Fi interfaces, Bluetooth
  adapter and USB serial receivers, with prepare-monitor and restore-managed
  actions.
- **Web UI 2.0** — live Mission Control panel with GPS/adapters/queue/health,
  Restart GPS and Retry Uploads buttons, plus `/api/mission`,
  `/api/upload-queue`, `/api/upload-queue/retry` and
  `/api/upload-queue/remove`.

## 0.64.9 — 2026-12-13

### GPS reads survive the 1 Hz sentence gap

- `_gpsd_fix()` and GPS diagnostics treated the first short socket timeout as
  end-of-data. With a 1 Hz GPS that meant Cinder often closed the gpsd
  connection before the TPV/SKY/NMEA sentence arrived.
- Both readers now continue waiting until their overall deadline, then parse
  whatever arrived. This is the second half of the gpsd data-path fix.
- Added a regression test with a socket that times out once before delivering
  a valid TPV sentence.

## 0.64.8 — 2026-12-13

### Cinder now talks to gpsd over TCP first

- On this image `/run/gpsd.sock` accepts a connection but answers every
  `?WATCH` with `{"class":"ERROR"}`. Cinder used the Unix socket first, so it
  never received TPV fixes or SKY/antenna diagnostics even while `gpspipe`
  worked over TCP 2947.
- `_gpsd_connect()` now tries `127.0.0.1:2947` first and falls back to the Unix
  socket only if TCP is unavailable.
- Added a regression test for TCP preference.
- This fixes Cinder's gpsd data path; a remaining `0 SAT · ANT OPEN` is still
  a receiver antenna/sky-view issue, not a connection issue.

## 0.64.7 — 2026-12-13

### GPS diagnostics no longer block the dashboard

- Satellite/antenna diagnostics now refresh in a short-lived background thread
  while a Nightrider session is active. The draw loop reads only the cached
  values.
- This keeps the live feed responsive when gpsd has no NMEA sentence to send and
  makes the LC86 `ANTSTATUS` value visible reliably.
- The diagnostics thread stops with the wardrive session.

## 0.64.6 — 2026-12-13

### GPS diagnostics stay visible with scan rows

- The live-feed header now shows satellite count and LC86 antenna state when
  there is no fix, e.g. `0 SAT · ANT OPEN`, even while Wi-Fi/BLE rows are
  already filling the feed.
- The GPS status line keeps the source and `r reconnect` hint.

## 0.64.5 — 2026-12-13

### GPS diagnostics on the Nightrider screen

- The live GPS line now shows satellite count while waiting for a fix:
  `NO FIX · 0 SAT · r reconnect · auto`.
- The live-feed panel explains a missing USB/cap fix and shows the LC86 antenna
  status: `Waiting for GPS fix · 0 SAT · ANT OPEN`.
- This distinguishes “receiver is connected but has no sky view/antenna” from
  “gpsd is not running”, which previously both looked like `NO FIX`.
- Diagnostics are cached briefly so the dashboard does not open a gpsd query
  on every frame.

## 0.64.4 — 2026-12-13

### USB GPS starts with Nightrider

- Starting Nightrider now starts gpsd for Auto, USB dongle and LoRa cap
  sources. Previously the screen opened a session without bringing gpsd up,
  so a plugged-in USB GPS could show NO FIX.
- `g` now skips absent receivers, starts gpsd for the selected one and reports
  what was skipped.
- Added `r` on the Nightrider dashboard to restart gpsd on the current source
  after plugging in a receiver. The NO FIX line points at `r`.
- Documented the Glytch/Pager Quectel LC86 USB GPS: LC86L is 9600, LC86G is
  115200, and gpsd autobauds USB serial devices.
- WiGLE upload now rejects a CSV with no observation rows with a clear
  `check GPS fix and scan` message instead of sending a header-only file.

## 0.64.3 — 2026-12-13

### Update backups are pruned automatically

- Backup retention now lives in the update core, not only the Updates screen.
  After a successful atomic swap, the new rollback backup is kept and every
  older `cinder-backup-*` directory is removed.
- This keeps one rollback point while preventing long-lived devices from
  filling the SD card with one full install copy per update.
- Added a regression test that applies an update over two old backups and
  leaves exactly the new backup.

## 0.64.2 — 2026-12-13

### Storage cleanup is easier to judge

- Health → Prune update backups now shows how many backups are present and
  turns amber when more than three exist.
- The storage breakdown labels the measured total explicitly and explains that
  unmeasured backup trees are skipped for speed.

## 0.64.1 — 2026-12-13

### Health scan stays responsive

- Storage health now uses a shared time budget for normal areas and measures
  old OTA backups with one bounded `du -sb` call. On a device with many backups
  the screen shows `size not scanned` instead of blocking for minutes.
- Activity no longer records both `webui start` and `webui started`.
- Removed the command-palette subtitle so the inline search field has a clean
  line on the 320×170 panel.

## 0.64.0 — 2026-12-13

### Command palette, activity centre, health centre and safer OTA

- **Command palette** — `Ctrl+K` from anywhere, or `s` / `/` on Home. Search
  modules, actions, loot files, session logs and wardrive CSVs with inline
  typing. Results open the relevant screen or preview.
- **Activity centre** — `Ctrl+N` opens the recent local event feed. Uploads,
  updates, Recon/Pwnagotchi/radio state changes and storage actions are
  summarised with a severity and timestamp. Home shows an unread `!N` badge.
- **System → Health & storage** — temperature, throttling, battery, memory,
  disk, service states and a per-area storage breakdown. Safe actions clean the
  OTA cache, prune update backups and purge old logs.
- **OTA resilience** —
  - downloads stage in `/var/tmp/cinder-ota`
  - free-space checks run before download and extraction
  - stale partials and old archives are pruned automatically
  - the new tree must import and compile before it is accepted
  - a failed health check restores the previous install
  - `/opt/cinder/bin/cinder-health` confirms the next start or rolls back a
    crash loop from the recorded backup.
- Multi-listener session logs let the activity feed and Cinder Pet react to the
  same events without overwriting each other.

## 0.63.1 — 2026-12-13

### Lower idle Home redraw rate

- Home now redraws at most once per second while idle instead of twice. The
  static background does not need 2 fps, and the extra frame was pure overhead.
- The 1-second clock refresh still updates time, battery, RF and TX state. The
  carousel still animates immediately on input, and other screens keep their
  normal 0.5-second idle cadence.

## 0.63.0 — 2026-12-13

### Static dashboard art replaces the rain simulation

- The Home dashboard now uses one cached **320×170 ember-fox image** instead of
  simulating ARASAKA rain, ripples, sparks and a moving scanline every frame.
- Home no longer runs a 5 fps background timer. It only requests a redraw while
  the carousel is moving; the normal clock refresh keeps the status bar live.
- Added `assets/ui/home_background.png` and
  `tools/make_home_background.py` to rebuild the art. A missing image falls
  back to a simple code-drawn grid.
- **Settings → Dashboard background** now switches between the static art and
  the active theme's background. The old `arasa_background` preference is
  migrated automatically.
- The separate ARASAKA boot splash is unchanged; it only runs before Cinder.

## 0.62.9 — 2026-12-13

### Pet food drops fit on the screen

- Training-round messages now use short food names so the reward is visible on
  the 320×170 panel: `+30 XP · kibble + berries`, `+30 XP · kibble + fish`.
- The food is still added to the inventory and appears under `f`.

## 0.62.8 — 2026-12-13

### Training no longer strands a recovering pet

- Training now starts at 10 energy instead of 14, so a pet that just ate the
  one-time care package can begin earning more food immediately.
- Added a regression test for starting a drill at 11 energy.

## 0.62.7 — 2026-12-13

### Gentler needs and a repeatable food loop

- Hunger and energy now decay much more slowly: roughly **3.5 hours** from a
  full bar instead of under 30 minutes. Bond and curiosity also fall gently.
- A nap restores energy in about **five minutes**, and waking no longer costs
  energy.
- Training costs 3 energy per hit instead of 6; a miss costs 1. Completing a
  round returns 3 energy.
- Every completed training round now finds food:
  - charcoal kibble every round
  - heat berries every second round
  - an ember fish strip every fifth round
- Common foods restore a little energy too, and the feed message reports it.
- Offline progress is capped at eight hours at an 8% rate with minimum floors
  (hunger 20, energy 15, bond 20), so a healthy pet is never zeroed while the
  console is off.
- Existing empty saves receive a one-time care package (2 kibble, 1 berries,
  1 water flask) so they are not stuck at zero food and energy.

## 0.62.6 — 2026-12-13

### Wardriving controls on the Cinder Pet screen

- Added a wardrive control strip to **Pet → Cinder Pet**:
  - **W START / W STOP** records the same Wi-Fi + BLE wardrive as Nightrider.
  - **U UPLOAD** sends the latest CSV to WiGLE and WDGWars after a separate
    confirmation.
  - **G AUTO / PHONE / CAP / USB** cycles the GPS source and starts gpsd for
    the LoRa cap or USB dongle.
- Pet wardriving uses the global `gps_source` setting, so Auto, phone, LoRa cap
  and the USB GPS dongle behave exactly like the Nightrider screen.
- The main Pet screen shows live row/Wi-Fi/BLE/GPS state, the latest CSV,
  API-key readiness and a disabled upload button while the active file is
  still recording.
- Upload keys remain root-only under `/var/lib/cinder/wardrive`; the
  confirmation explains that WiGLE receives the full CSV while WDGWars gets a
  Wi-Fi-only subset. Successful/failed Pet uploads also trigger the pet's task
  reaction.
- Added Pet menu help for wardriving and upload contents. Fixed upload log
  events to use a non-conflicting `detail` field.

## 0.62.5 — 2026-12-13

### Pet reactions and quick care

- The pet now watches real local Cinder activity:
  - new Pwnagotchi handshake file → `discovery`
  - new Recon AP (60 s alert cooldown) → `new_alert`
  - WiGLE/WDGWars or Nightrider upload success → `task_complete`
  - upload failure → `task_failed`
  - existing payload and SCALPEL exits remain mapped.
- Added `e` quick-feed, which consumes the favourite available food without
  opening the full inventory. `f` still opens all 16 food items with art.
- The main Pet key hints are now **e Feed · p Pet · n Nap · m Menu**, with
  `esc` in the right-side status.
- The reaction watcher is local-only, runs in the background after the pet is
  loaded, and saves any reaction/mood change.

## 0.62.4 — 2026-12-13

### Larger animated Home preview

- The PET card now draws a 40 px animated Cinder sprite from the real asset
  frames, instead of a generic icon, and shifts the title to make room.
- The Home preview follows the current mood/action and reduced-motion setting.

## 0.62.3 — 2026-12-13

### Cinder Pet animation pass

- The Home PET card now renders the actual animated Cinder frame instead of a
  generic Cinder icon.
- Added **Animation gallery** under Pet → Menu. It plays all eight mood loops
  and every one-shot action/rare-moment animation from the asset pack:
  feeding, training, training target, level-up, miss, exhausted, victory,
  recovery, dodge, task complete/failed, alert reaction, discovery, rare tail,
  rare sneeze and rare play.
- All pet screens continue to honor reduced motion and use the optimized
  160px/80px/32px assets committed under `assets/pet`.

## 0.62.2 — 2026-12-13

### Cinder Pet training safety

- Training wakes a napping pet before starting.
- Two consecutive misses pause training instead of draining energy through an
  endless auto-miss loop. The cue window remains 1.15 s (1.35 s for Bold).
- The HIT/MISS/DODGE result is kept until the next cue.

## 0.62.1 — 2026-12-13

### Cinder Pet training polish

- Widened the strike window to 1.15 s (1.35 s for Bold) so the cue is usable
  on the small panel.
- Training result now shows HIT, MISS or DODGE instead of always HIT.
- Added the per-item food art to the feed screen and kept the 160px action,
  cosmetic and drone art, 32px icons and optional WAV effects in `assets/pet`.

## 0.62.0 — 2026-12-13

### Cinder Pet

- New **PET** section on the Home carousel with an animated ember-fox
  companion: eight mood loops, action animations, rare idle moments, training
  outcomes, cosmetics and four practice-drone skins.
- Care loop: feed from a 16-item catalog, pet, play, nap, timed strike/dodge
  drills, XP and levels, non-expiring goals, a category-only local journal,
  optional sound, reduced motion, high contrast, personality and ember glow.
- Atomic local save at `/var/lib/cinder/pet/pet.json`; offline progress is
  capped at eight hours at 20%. No death or permanent loss.
- The companion reacts to local Cinder payload/task events when event reactions
  are enabled. No network requests are made.
- The supplied art pack is optimized into `assets/pet` (160px mood/action/
  cosmetic frames, 80px drones, 32px icons/food, WAV effects and runtime JSON)
  by `tools/prepare_pet_assets.py`; the full 59 MiB source pack is not needed
  on the device.

## 0.61.7 — 2026-12-13

### Loot key conflict

- The global Loot screen now disables the Z/X/C/F arrow aliases, so `c` opens
  **Clear all** instead of being interpreted as the right-arrow alias. Arrow
  keys themselves still work. This mirrors the earlier `f` fix on Nightrider.

## 0.61.6 — 2026-12-13

### Loot access

- Added a **Loot** card to the Home carousel’s System group, so the global
  clear action is one tap away instead of buried under Settings.
- Fixed the Pwnagotchi Setup menu to expose **Clear Pwnagotchi loot** (the
  handler existed but the item was missing from the list).
- Reminder: System → Loot → `c` clears **all of `/var/lib/cinder/loot`**;
  the web UI has the same action as **CLEAR ALL LOOT**. Both refuse while a
  known capture is active.

## 0.61.5 — 2026-12-13

### Loot clearing

- **System → Loot → `c` (Clear all)** empties the entire local loot tree after
  an explicit danger confirmation. It refuses while a known capture is active,
  keeps the loot directory itself, and never follows symlinks.
- **Recon → Pwnagotchi → Setup → Clear Pwnagotchi loot** deletes Pwnagotchi
  handshakes, session stats and PWND CSV without touching config, logs or the
  staged runtime. It requires Pwnagotchi to be disarmed.
- The Cinder web UI has a **CLEAR ALL LOOT** button (double confirmation) and
  `POST /api/loot/clear`; both use the same guards.
- Cinder’s Kali desktop setup now skips starting XFCE when a Pwnagotchi runtime
  is already active, so an OTA/restart cannot silently reintroduce the memory
  pressure that wedged the device.

## 0.61.4 — 2026-12-13

### Pwnagotchi warm-up and channel strategy

- The RTL8811AU is warmed once per boot before monitor mode (USB reset plus one
  managed scan), then later ARMs reuse the warm adapter. This restores reliable
  AP reception without paying the reset cost every time.
- Restrict the upstream channel strategy to valid 2.4 GHz and non-DFS 5 GHz
  channels. This stops the strategy from adding driver-only channel numbers
  such as 15/18/20/84/92, which bettercap rejects with HTTP 400.
- Fixed the upstream view startup race that logged
  `Display object has no attribute _ignore_changes`.
- The idle Pwnagotchi screen shows the latest adapter/start note instead of a
  stale error line from a previous session.

## 0.61.3 — 2026-12-13

### Pwnagotchi reliability on the 415 MiB CardputerZero

- Pausing XFCE/ZeroDesk while Pwnagotchi is armed frees the memory that was
  causing the device to wedge. The desktop is stopped before bettercap starts
  and restored on DISARM if it was running.
- bettercap is capped at 64 MiB (`GOMEMLIMIT`) with `GOGC=20`; Pwnagotchi uses
  `MALLOC_ARENA_MAX=2`.
- A watchdog stops the runtime and reports an error if Pwnagotchi or bettercap
  exits, instead of leaving a retry loop or a half-dead monitor behind.
- Pwnagotchi now scans an explicit valid channel list (1–13 plus non-DFS 5 GHz)
  instead of the driver’s over-broad channel list, eliminating bettercap
  `400: <n> is not a valid wifi channel` errors.
- Custom face overrides are written as TOML arrays, matching upstream’s face
  handling and avoiding the `String + Array` render exception.

## 0.61.2 — 2026-12-13

### Pwnagotchi screen fit and themes

- The mirrored Pwnagotchi canvas is now 320×145 with the bottom status line
  moved up, so `PWND`/mode are fully visible above Cinder's key bar instead of
  being clipped.
- The face is vertically centered, rendered at a larger size, and unsafe block
  glyphs (`▃`, `■`, `✜`) are replaced with readable Pwnagotchi face variants.
- Pwnagotchi Setup now has a **Theme** entry: green, amber, cyan, white or red.
  The device face recolors immediately and the upstream web UI accent updates
  on the next ARM.
- The Home carousel now adopts an already-running Pwnagotchi runtime and shows
  its live handshake count/state.

## 0.61.1 — 2026-12-13

### Pwnagotchi polish and runtime fixes

- Bundled a tested arm64 **bettercap 2.42.0** build and the small Python
  helpers under `vendor/pwnagotchi-runtime/`. Cinder stages them on first ARM;
  the Kali 2.41.5 package crashes while Pwnagotchi polls `/api/session`.
- Portability patches for the vendored maintained Pwnagotchi: Python 3.14
  asyncio event loops, Pillow 10+ font metrics, local RSA identity generation
  when `pwngrid` is absent, no automatic host rename/reboot, and no mesh polling
  when advertising is disabled.
- The mirrored Pwnagotchi UI now uses a 320×145 canvas so its bottom line is
  fully visible above the Cinder key bar. The face is centered and rendered
  larger; the view refreshes at 1 FPS instead of only on major changes.
- Added Pwnagotchi themes: green, amber, cyan, white and red. The theme colors
  the device face and the upstream web UI accent, and is selected under
  Recon → Pwnagotchi → Setup → Theme.
- Cinder now adopts a Pwnagotchi runtime left by a previous Cinder process and
  DISARM stops it, restores the adapter to managed mode and clears the PIDs.

## 0.61.0 — 2026-12-13

### Real Pwnagotchi runtime

- Replaced the earlier native handshake engine with the actual maintained
  **jayofelony/pwnagotchi** runtime (GPL-3.0), vendored under
  `vendor/pwnagotchi-src` and run as a separate process.
- Cinder prepares the monitor adapter, starts **bettercap** on port 8082, and
  starts Pwnagotchi with a generated config (`ui.display=dummydisplay`,
  `320x153`, web UI on port 8080).
- The Pwnagotchi screen now mirrors Pwnagotchi's own rendered `/ui` PNG instead
  of drawing a Cinder imitation. The full Pwnagotchi web UI remains available
  on `http://<cinder-ip>:8080/` while armed.
- Explicit ARM starts the real runtime; DISARM stops Pwnagotchi and bettercap
  and restores the adapter to managed mode. Captures stay in
  `loot/handshakes/pwnagotchi`.
- Setup exposes the real upstream version/commit and reports missing runtime
  dependencies with the exact install command.

## 0.60.0 — 2026-12-13

### Pwnagotchi autonomous WPA capture

- New **Pwnagotchi** app on the home carousel and under Recon (`p`). It is a
  native implementation of the Pwnagotchi behaviour, not the upstream
  bettercap/TensorFlow runtime.
- Explicit ARM starts monitor mode on the ALFA AWUS036ACS or another
  monitor/injection adapter. It hops 2.4/5 GHz channels, discovers WPA/WPA2
  APs and clients, sends deauth bursts, and keeps handshakes and PMKIDs.
- **DISARM** stops all radio traffic and restores the adapter to managed mode.
  The default-route/home AP is automatically whitelisted; users can add their
  own SSIDs and BSSID prefixes.
- Live face, mood, epoch, PWND/handshake/AP/client/channel counters, adapter
  status and local loot. Captures land in
  `loot/handshakes/pwnagotchi` and appear in the existing Loot screens.
- Configurable bands, auto-deauth, epoch length, capture length and targets per
  epoch. The app reports a missing monitor adapter instead of pretending to
  run on the internal `wlan0`, which cannot monitor or inject.

## 0.59.37 — 2026-12-12

### GPS source routing

- gpsd now runs only the receiver selected by the GPS source. Switching
  between the LoRa cap (115200 on `ttyS0`) and a USB dongle (9600) no longer
  mixes incompatible baud rates when both are attached.
- Auto uses the USB dongle when present, otherwise the cap, and still falls
  back to phone GPS when no receiver is attached.

## 0.59.36 — 2026-12-12

### LoRa cap GPS

- Nightrider can use the GPS on the LoRa cap (`/dev/ttyS0`, 115200) as a
  third source next to phone GPS and the USB dongle.
- GPS source choices are now Auto, Phone, LoRa cap, and USB dongle. Auto
  prefers a fresh phone fix, then gpsd (cap or dongle).
- The receiver is identified from the gpsd `device` field so the active
  source is reported correctly (source routing is refined in 0.59.37).
- The Cinder web UI shows whether the cap is detected and keeps Auto usable
  with phone GPS when no receiver is attached.
- `g` on the Nightrider screen cycles Auto / Phone / LoRa cap / USB dongle.

## 0.59.35 — 2026-12-11

### GPS dongle fixes

- The CYD USB mirror no longer grabs a CH340 GPS. It probes candidate serial
  ports read-only for NMEA/UBX and skips receivers like the Quectel LC86.
- gpsd is started with an explicit `/run/gpsd.sock`, removes stale sockets,
  and Cinder can also read gpsd over its local TCP fallback.
- Dongle detection now works with the CH340-attached Quectel LC86 at 9600.
- GPS source can remain Phone, Auto, or Dongle; the dongle is used when
  selected or when Auto has no fresh phone fix.

## 0.59.34 — 2026-12-11

### Wardrive files hotfix

- `f` is no longer eaten by the arrow-key alias, so the wardrive file library
  opens on the device.
- Per-file upload/delete remains available from the Cinder web UI as well.

## 0.59.33 — 2026-12-11

### Select and manage each wardrive

- Added a wardrive file library on the Nightrider screen (`f`): select a CSV,
  **Enter/u** uploads that file to WiGLE + WDGWars, **d** deletes it.
- The Cinder web UI → Nightrider keys panel lists every wardrive with
  per-file **UP** and **DEL** actions.
- The active recording file is protected: upload/delete are refused until the
  drive is stopped.
- File names are validated against the wardrive directory; path traversal and
  non-wardrive files are rejected.
- Deletions require a confirmation on both the device and the web UI.

## 0.59.32 — 2026-12-11

### Dongle handoff

- `START DONGLE` now switches gpsd to the plugged-in USB receiver even when
  gpsd was already running on another GPS (for example the Cap LoRa GPS).
- The existing gpsd service/socket is stopped, gpsd is started on the first
  `/dev/ttyUSB*` or `/dev/ttyACM*` receiver, and the GPS source is set to
  Dongle.
- No USB receiver is reported clearly; gpsd is never restarted on a guess.

## 0.59.31 — 2026-12-11

### GPS dongle support

- Nightrider GPS source is now selectable: **Auto** (phone first, then dongle),
  **Phone only**, or **GPS dongle** (gpsd).
- The Cinder web UI → Nightrider keys panel has the GPS source selector,
  dongle/gpsd status, and a **Start dongle** action that starts gpsd on the
  first `/dev/ttyUSB*` or `/dev/ttyACM*` receiver.
- The native Nightrider screen shows the active source; `g` cycles
  Auto → Phone → Dongle.
- The choice is saved in Settings and applied immediately to a running
  Nightrider session.
- Phone-only ignores gpsd; dongle-only ignores phone fixes; Auto falls back
  from a stale phone fix to the dongle.

## 0.59.30 — 2026-12-11

### Moving wardrive GPS

- The phone GPS page now takes a screen wake lock, starts watchPosition
  immediately, restarts it when the page becomes visible again, and restarts
  a stalled watch after 25 s. It shows LIVE / STALE / NO UPDATES with the fix
  age.
- Phone location updates are sent on every watch fix; the server still
  refuses to tag observations after 30 s without a fresh fix.
- Only recently seen radios are written while moving: Wi-Fi APs within 8 s and
  BLE devices within 15 s. Cached APs/devices are no longer stamped with a new
  location as the vehicle moves.
- The BLE scan cycle is faster (5 s scan, 2 s pause).

## 0.59.29 — 2026-12-11

### Nightrider web UI hotfix

- Fixed the `w` shortcut crash: `primary_url` is a property, not a method.
- Missing-key messages now point to the Cinder web UI → Nightrider keys.
- The Nightrider page notes that its key form shares the same credentials.

## 0.59.28 — 2026-12-11

### Nightrider keys in the Cinder web UI

- The main Cinder web UI now has a **Nightrider keys** panel for WiGLE API
  name/token and the WDGWars 64-hex key.
- Keys are saved to the same device credential files used by Nightrider and
  the native `u` upload; secrets are never returned to the browser.
- The panel shows WiGLE/WDGWars set status, live Nightrider counts, a link to
  the Nightrider dashboard/phone GPS, and **Upload both**.
- Uploads run in the background and report WiGLE and WDGWars separately.
- Nightrider's `w` key now opens the Cinder web UI directly for keys/upload;
  the live dashboard is linked from that page.

## 0.59.27 — 2026-12-11

### GPS upload fix + WiGLE/WDGWars keys

- Phone GPS updates now use a GET request with an image-beacon fallback
  instead of a JSON POST, fixing `SEND FAILED` on stricter mobile browsers.
  Errors now include the actual HTTP status.
- The Nightrider web page stores both WiGLE API name/token and a 64-hex
  WDGWars API key; the WDGWars key is written mode 600 and never shown back.
- `Upload to WiGLE + WDGWars` is available on the web dashboard and from the
  device with `u`.
- WDGWars uses `https://wdgwars.pl/api/upload-csv` with `X-API-Key` and a
  Wi-Fi-only copy of the CSV (BLE rows are filtered out); WiGLE keeps the full
  mixed CSV.
- Each upload reports its own result, so one service failing does not hide the
  other.

## 0.59.26 — 2026-12-11

### Nightrider polish

- Unnamed BLE devices show a short MAC suffix instead of `<unnamed>`.
- The phone/web QR breadcrumb now points at Field / Wardrive.
- A missing phone fix no longer paints the dashboard error line red; the GPS
  line already shows the lock/stale state.

## 0.59.25 — 2026-12-11

### Nightrider wardriving

- Added Nightrider as a native field module: Wi-Fi + BLE scanning, phone GPS
  over an HTTPS QR page, WiGLE CSV recording and upload.
- The scanner is self-contained and no longer requires Recon to be running.
  It uses managed `iw scan` for real dBm and falls back to `nmcli`.
- BLE scanning uses BlueZ/`btmgmt`; the CSV carries both `WIFI` and `BLE` rows.
- New dashboard: live AP/BLE/open/row counts, GPS lock/stale state, strongest
  live feed, signal bars, web address and capture file.
- New phone page with START/STOP, accuracy, stale protection and manual
  coordinates; the web dashboard shows live counts, feed, WiGLE keys and
  upload.
- Access from Home -> Nightrider or Recon -> Nightrider wardrive.
- Stale fixes never tag captures; the phone page must stay in the foreground.

## 0.59.24 — 2026-12-10

### Live reader, no frozen result

- The reader no longer stops on the first background signal. It stays live
  and keeps the last strong burst visible while updating RSSI and level.
- A stronger fob press replaces the displayed result immediately; `r` clears
  the old code and ignores it for 12 seconds.
- The status row shows `SIGNAL · live · s saves` while a new signal is being
  received, and `HELD · s save · r again` when it has settled.
- Saving uses the latest strong burst, so the fob can be saved even when a
  background device was shown first.

## 0.59.23 — 2026-12-10

### Correct fob band

- The default sub-GHz frequency is now **433.92 MHz**, the common fob band.
- Added 433.92 and 433.42 presets alongside 315, 433, 868.35 and 915.
- The frequency picker accepts fractional presets; the CC1101 filter is only
  58 kHz wide, so receiving 433.92 while tuned to 433.0 was impossible.

## 0.59.22 — 2026-12-10

### Live capture feedback

- While listening, a strong burst now changes the screen to `SIGNAL DETECTED`
  and then `SIGNAL READY` instead of leaving a static panel.
- `SIGNAL READY` means the burst is held; `s` saves it even when the protocol
  did not decode, as a raw pulse train.
- The reading screen keeps running during capture; no service pause or frozen
  display.
- Recent strong bursts are kept for 10 seconds for saving.

## 0.59.21 — 2026-12-10

### Re-arm window

- Pressing `r` now ignores the held code for 12 seconds, giving the operator
  time to press the real remote. A different code locks immediately, even if
  it is weaker than the background signal.
- The re-arm toast says the old signal is ignored.

## 0.59.20 — 2026-12-10

### Stronger press wins

- A stronger fob press replaces a background lock after a 0.4 s settle.
- `r` clears the result and ignores that held code for 1.5 s, so the
  background signal cannot steal the screen back before the fob is pressed.
- A weak background result can still be replaced by a different confirmed
  signal after the short hold.
- Peak RSSI is stored with the locked capture and used for the strength
  comparison.

## 0.59.19 — 2026-12-10

### Fob press takes over

- A strong fob press replaces a weak background lock immediately.
- A different confirmed signal replaces a weak lock after 1.2 s, so a weaker
  fob still wins without turning the screen back into a noise display.
- A strong fob result stays held until `r` or `x`.
- The screen redraws only when a new result is locked, not on every burst.
- `s` saves the held result shown on screen; the capture is no longer cleared
  by returning from a menu.

## 0.59.18 — 2026-12-10

### Fob capture reliability

- A single strong remote press now locks immediately; repeated frames are no
  longer required for a clear, decodable fob signal.
- Repeat matching tolerates an edge of jitter and 8% timing drift, so weaker
  remotes that repeat still lock.
- The receiver samples RSSI during the burst and stores the peak with the
  capture, instead of using a slow idle sample.
- `s` now always saves the locked result; the failure toast says
  `no signal locked yet` when the reader is still waiting.
- Returning from a child screen no longer re-arms the reader and erases the
  capture that was about to be saved.

## 0.59.17 — 2026-12-10

### Sub-GHz is now a reader, not a noise display

- The screen stays on a calm `LISTENING` panel with a scan sweep and live
  RSSI. Raw noise no longer fills the waveform, format chips or counters.
- When a frame repeats like a real remote, the radio locks onto that one
  signal and holds it. The display becomes a clean result: waveform,
  protocol, bit count, key and RSSI.
- The reader shows only one signal at a time. Nothing changes on screen until
  `r` arms another read or `x` stops.
- `r` clears the held result and listens again; `x` stops but keeps the last
  result available for `s`.
- Removed the frame/burst counter and the janky per-burst rescaling from the
  listening state.

## 0.59.16 — 2026-12-10

### Noise rejection

- A frame is now shown only after it repeats: a decoded code twice, a raw
  pulse train three times. Sub-8-bit decodes are rejected outright.
- This stops ambient noise from cycling the FORMAT chip through random PWM
  protocols while listening.
- The screen now asks the operator to hold the remote, matching how real OOK
  remotes repeat their frame.
- The live trace keeps the coarse 25/50/100/200/500 ms timebase from 0.59.15.

## 0.59.15 — 2026-12-10

### Stable Sub-GHz capture

- Ambient noise no longer cycles through bogus `PWM3 3b` / `PWM5 5b` /
  `PWM7 7b` formats. A frame is shown only when it decodes with enough bits
  and edges, or when the same frame repeats within a short window.
- The live trace uses a coarse, stable timebase (25/50/100/200/500 ms) with a
  `100 ms`-style scale label, so it no longer rescales wildly on every burst.
- Repeated updates are limited to one every 0.7 s, keeping the display calm.
- The privacy chip no longer covers the start of the breadcrumb; the clock
  stays visible and the breadcrumb is re-laid out beside the chip.
- The frame counter now counts stable, displayable frames instead of raw
  noise bursts.

## 0.59.14 — 2026-12-10

### Continuous listen + instrument redesign

- Listening now runs until `x` stops it. The 8-second cutoff and the
  `gpiomon` event limit are gone.
- Every complete burst refreshes the display; the newest burst stays live
  instead of being held after the first one.
- `r` restarts listening; `x` stops and leaves the last burst ready to save.
- The Listen screen is rebuilt around the live trace: large frequency header,
  filled OOK envelope, LIVE/IDLE status pill, a large signal card with a
  segmented level meter, and compact burst/format chips.
- The bottom bar travels while listening so it reads as live without implying
  a fixed duration.
- Snapshot now reports the running burst count and whether the session is
  indefinite.

## 0.59.13 — 2026-12-10

### Sub-GHz waveform

- The OOK trace now rises from a visible baseline instead of drawing long idle
  periods at the bottom of the panel, so short or sparse bursts still read as a
  waveform rather than an empty box.

## 0.59.12 — 2026-12-10

### Sub-GHz listen refinements

- The first complete OOK burst is now held; later noise cannot silently
  replace what the screen shows and what `s` saves.
- `r` starts another listen without leaving the screen.
- The signal card shows live measured RSSI while waiting for a burst.
- The format card only shows a short code when it is meaningful.
- Footer keeps Save, Again, Stop and Back visible on the 320 px panel.

## 0.59.11 — 2026-12-10

### Update hotfix

- OTA extraction normalisation no longer strips the executable bit from
  `bin/` and `packaging/` scripts; `claim-console` and the release tools stay
  runnable after an update.
- Payload import normalisation keeps executable bits in the same way.

## 0.59.10 — 2026-12-10

### Sub-GHz listen screen

- Rebuilt the Listen / capture screen as a live instrument panel: a real OOK
  waveform drawn from the captured pulse train, a three-cell signal/burst/format
  strip, and a listening progress bar with elapsed time.
- Shows live measured RSSI while listening, not just after a burst.
- Capture state is explicit (`LIVE`, `CAPTURED`, `STANDBY`) and the live burst
  counters come from the actual capture (edges, length, protocol, bits, code).
- The session snapshot now exposes the live pulse train, protocol, bits, code,
  RSSI, progress and timing for screens and the web UI.
- The screen only redraws while listening, so a held capture does not keep the
  panel busy.
- Saving without a CC1101 session reports it instead of raising.

## 0.59.9 — 2026-12-10

### Full audit pass

**UI / workflow**

- System is inside Settings; the separate System tile is gone.
- Sub-GHz `Captures / replay` opens the library again (label mismatch fixed).
- Replay from a capture confirms, refuses without a session, and reports the
  actual job result instead of claiming success immediately.
- Editor saves are only marked saved when the callback accepts them.
- Update checks no longer report `up to date` on a network/JSON failure.
- Wi-Fi Radar stops the hunt on exit, reports scan failures, gates active
  scans, and updates the Home status from the real session.
- Web UI port changes roll back to the old port when the new one fails.
- Dialog safety text scrolls instead of being silently truncated to 5 lines.
- Menu selection follows a stable key (BSSID/id), not just the label.
- Screen-owned jobs are cancelled when a screen is actually popped.
- Panic/shutdown stop Spectrum and unwind screen resources/jobs.
- Settings reset applies the display-invert state.

**Hardware**

- CC1101 status registers (PARTNUM/VERSION/RSSI/MARCSTATE) use `0xC0|addr`.
- LoRa bandwidth codes corrected (125/250/500 kHz).
- LoRa beacon stop now actually stops its thread.
- LoRa TX/RX are serialized with a radio lock; failed configure closes GPIO/SPI.
- Wi-Fi finder monitor startup cannot outlive stop; nmcli fallback is throttled.
- Rooms convert 0-100 Wi-Fi quality to dBm before fingerprinting.
- CSI closes its UDP socket on error.
- Battery `present=0` is no longer reported as present.
- Sub-GHz pack deletion raises a user-facing error on I/O failure.

**Security / robustness**

- OTA `version.json` is signed with the Cinder Hub key; clients require HTTPS
  and verify the detached signature.
- Provisioned/custom web UI passwords no longer become open access when the
  `webui_passwordless` flag is missing; setup writes it explicitly.
- Settings loading validates types and survives malformed JSON roots.
- Hub scope grants are recorded outside the payload directory and cannot be
  widened by editing the manifest or deleting `hub-meta.json`.
- Payload runner enforces timeout/cancel while a payload is silent.
- Web POSTs check origin/content-type, drain or close bodies, and reject
  chunked bodies; upload filenames/rates are validated.
- Store package removal validates names; icons have a pixel limit and a
  negative cache.
- Payload ZIP import uses a temporary tree, caps size/count and cleans up.
- Update extraction caps member count/size and normalizes ownership/modes.
- Uploaded pack parse caps per-member memory.
- `apps.log` is rotated and tailed by seeking instead of reading it all.
- Web terminal create/start/write/stop is serialized.
- Scope hostnames require every resolved address to be in scope.
- Payload source edits honor the manifest entry path.

## 0.59.8 — 2026-12-10

### Changed

- **System is now inside Settings.** Settings starts with **System** (status,
  capabilities, storage, network, updates, loot, panic, reboot, power off).
  The separate System tile is gone from the dashboard deck.

### Fixed

- Wi-Fi scan refresh no longer raises an undefined-variable error when the
  interface name is empty.
- Pack install cleans up its temp ZIP safely and rejects invalid catalog
  counts cleanly.
- The Pack Store caches its catalog instead of refetching on every entry, and
  Search no longer rebuilds every capture summary per match.

## 0.59.7 — 2026-12-10

### Added

- **Invert display colours** fallback in Settings. If the ST7789 is left in
  INVON after a shared-rail reset, toggle this instead of waiting for a
  power-cycle. A full power-cycle is still the preferred reset.

### Confirmed

- CC1101 detection is fixed: the cap reports `PARTNUM=0x00`, `VERSION=0x14`,
  `MARCSTATE=0x01` and RSSI. The earlier failure was the status-read command,
  not the cap.

## 0.59.6 — 2026-12-10

### Fixed

- **CC1101 detection.** Status registers (PARTNUM, VERSION, RSSI, MARCSTATE)
  were being read with the configuration-register command (`0x80|addr`).
  They require the status-read command (`0xC0|addr`). The cap now reports
  `PARTNUM=0x00`, `VERSION=0x14` and a valid RSSI.
- **Installed signal count.** `Sub-GHz → Captures / replay` now counts pack
  bundles as well as individual files.

## 0.59.5 — 2026-12-10

### Added

- **Replay from the capture list and pack browser.** Select a capture and
  press `t` to replay it from the list, without opening the detail screen.
- **Search all signals** across individual captures and installed packs by
  name, protocol, code or frequency.
- **Pack browser** showing each installed pack and its signals, with its own
  search and `t` replay.

## 0.59.4 — 2026-12-10

### Changed

- **Prebuilt JSONL pack bundles.** Pack catalogs can set `"format": "jsonl"`;
  Cinder downloads the verified bundle and installs it directly, with no
  per-signal parsing on the device.
- The default `cinder-sub-gig` catalog now points at a 23 MiB prebuilt bundle
  with 10,790 fingerprint-unique Flipper signals, so install is download +
  write instead of decoding 11k files on the CM0.

## 0.59.3 — 2026-12-10

### Fixed

- **Large sub-GHz packs install as one bundle.** The 11k-file Flipper pack used
  to create 11k separate JSON files, which saturated the SD card and could hang
  the device. Packs are now stored as a single JSONL bundle: the real 11,252
  file pack imports in ~39 s, deduplicates by timing fingerprint and is read
  lazily by the Captures list.
- **Pack install preserves the pack name** and reports imported/duplicate/
  failed counts.

## 0.59.2 — 2026-12-10

### Added

- **Default Sub-GHz pack catalog.** `Payload Hub → Sub-GHz packs` now points at
  `sinXne0/cinder-sub-gig`: 11,252 unique Flipper `.sub` files (UberGuidoZ/
  Flipper Sub-GHz, GPL-3.0) in a SHA-256-verified ~9.7 MiB ZIP.
- Override or reset the catalog in **Settings → Sub-GHz pack URL**; `default`
  restores the built-in catalog.

## 0.59.1 — 2026-12-10

### Changed

- **Sub-GHz packs is now in the Payload Hub.** The Hub list has a
  **Sub-GHz packs** entry that opens the same user-hosted catalog/install
  screen. Packs remain operator-hosted; Cinder ships no corpus.

## 0.59.0 — 2026-12-10

### Added

- **Sub-GHz pack store.** Cinder can install signal packs from a catalog the
  operator hosts on GitHub Pages/raw GitHub/HTTPS. Packs are SHA-256 verified,
  extracted with path/size checks, imported recursively and deduplicated.
- **`tools/make-subghz-pack.py`** — zip a Flipper/HackRF folder and generate the
  matching `packs.json` entry in one command.
- **Settings → Sub-GHz pack URL** and **Field → Sub-GHz → Pack store**.

### Notes

- Cinder ships no pack URLs and no captured signal corpus; the catalog is
  user-hosted.

## 0.58.3 — 2026-12-10

### Added

- **Sub-GHz drag-and-drop upload in the web UI.** Send Flipper `.sub`, HackRF
  `.raw`/`.iq` or a `.zip` of a repo from the browser; Cinder imports it on the
  device and skips duplicates. ZIPs are extracted with path/size checks and
  only supported signal suffixes are processed.
- IQ sample-rate and centre-frequency selectors in the upload panel.

## 0.58.2 — 2026-12-10

### Fixed

- **Sub-GHz import path clarity.** The import screen now shows the exact
  on-device folder, defaults the path prompt to it, and reports
  `not on device: <path>` instead of a generic failure. Paths are resolved on
  the Cardputer, not on the computer running the browser.

## 0.58.1 — 2026-12-10

### Added

- **Sub-GHz import from path.** Point the import screen at a cloned Flipper or
  HackRF repository (folder or single file); Cinder walks it recursively,
  converts `.sub`/`.raw`/`.iq` files and deduplicates against the library.

## 0.58.0 — 2026-12-10

### Changed

- **Cinder web UI and Store are open by default.** No password is required to
  open the mirror, press keys or use the Store. **Settings → Password
  protection** turns the login back on; the default protected password is
  `admin`, and setting a custom password enables protection automatically.
  The page warns when open access is active.

### Added

- **Flipper and HackRF sub-GHz import/export.** Import Flipper `.sub` RAW and
  Key files plus HackRF 8-bit IQ `.raw`/`.iq` captures, recursively, with
  duplicate detection. Export replayable captures as Flipper RAW `.sub`.
- Broader PWM labels: EV1527/Princeton, CAME/Nice, Linear, Chamberlain and
  generic PWM lengths.
- Sub-GHz import screen with HackRF sample-rate selection (2/1/0.5 Ms/s).

### Notes

- No preloaded library of captured access-control signals is bundled. Import
  only files you own or are authorized to use. FSK and key-only captures are
  viewable but not replayable by the OOK path.

## 0.57.2 — 2026-12-10

### Fixed

- A failed CC1101 probe no longer reports `ready: True`; the session now
  tracks its own ready flag instead of treating the version byte as success.
  The RF switch/GDO0 pins are released back to their alternate function after
  a probe. Probe results with the wrong cap or a missing cap show
  `CC1101 did not answer` and leave Listen disabled.

## 0.57.1 — 2026-12-10

### Fixed

- **Sub-GHz cap safety.** Before powering the CC1101 path, Cinder checks for
  the Cap LoRa-1262 antenna switch at I2C `0x43`. If the LoRa cap is still
  seated (it shares the slot), the probe now refuses and tells the operator to
  power off and swap caps instead of driving GPIO26/EXT5V.

## 0.57.0 — 2026-12-10

### Added

- **Sub-GHz (Cap CC1101).** Raw ASK/OOK capture, PWM/EV1527 analysis and
  one-shot replay on the CardputerZero cap slot. The driver follows the
  official CC1101 mapping: `/dev/spidev0.1`, GDO0 GPIO15, RF_SW0 GPIO14,
  RF_SW1 through GDO2, and the GPIO26/EXT5V power sequence.
- A capture library under `var/lib/cinder/subghz` with 0600 files, and a
  capture/replay UI with a single confirm gate.
- 315/433/868/915 band selection with the correct RF-switch truth table.

### Notes

- Fixed-code capture/replay only. No jamming, noise generation, brute force
  or rolling-code attacks.
- Hardware RF timing needs a seated Cap CC1101; the module reports
  "CC1101 did not answer" with the LoRa cap installed.
- The cap must be swapped with the device powered off.

## 0.56.3 — 2026-12-10

### Fixed

- **Restored the CYD mirror tools.** `cinder-cyd.service` and
  `cinder-cyd-usb.service` are enabled in the base image, but the source
  release had dropped `tools/cyd_mirror_server.py` and
  `tools/cyd_usb_server.py`, so both units failed and restarted every 3 s.
  The tools are packaged again. No user data is touched.

## 0.56.2 — 2026-12-10

### Changed

- The live trend now shows the sustained change next to the label, for example
  `HOTTER +3.3 dB`, so it is clear what moved. `STEADY` stays bare.

## 0.56.1 — 2026-12-10

### Fixed

- **`HOTTER` / `COLDER` no longer flap.** The trend now needs a sustained
  4 s slope, a change at least as large as the recent noise band, and a 1.25 s
  dwell before switching; a short dip will not flip it. Long steady periods
  stay `STEADY` instead of oscillating.

## 0.56.0 — 2026-12-10

### Added

- **External monitor adapter support (Alfa/RTL8812AU and similar).** A
  non-connected, monitor-capable USB adapter is auto-detected when a hunt
  starts. Cinder locks it to the target channel, parses radiotap frames and
  uses per-frame RSSI from the target BSSID at roughly 10-50 Hz. The internal
  radio stays associated, so there are no scan gaps. The adapter is restored
  to managed mode when the hunt stops.
- A **Receiver** row shows whether the internal radio or `wlan1` monitor is in
  use; the live header shows `MON <n>/s`.
- With a directional antenna, rotating for the peak now gives a real bearing.
  One adapter still cannot range or triangulate on its own.

## 0.55.1 — 2026-12-10

### Fixed

- **Jitter band no longer reads 0.0 dB** on stable integer RSSI samples. It now
  uses the standard deviation of the recent window with a 0.3 dB floor, so the
  distance uncertainty is honest.

### Changed

- Non-connected targets refresh on a 3 s scan cadence (was 5 s), and the target
  picker waits briefly for the triggered scan before redrawing.
- Added **Reset calibration** so a bad two-point fit can be cleared without
  changing targets.

## 0.55.0 — 2026-12-10

### Added

- **Recording-safe radar.** After target selection the Wi-Fi Radar hides the
  target SSID and BSSID on the menu and live screens (`target locked`,
  `bssid hidden`). The selection toast is sanitized too. **Hide target name**
  toggles it back on; the target picker still lists networks for selection.

### Changed

- **More stable, better-calibrated signal math.** RSSI now uses a 5-sample
  median plus a light EMA, reports a robust jitter band (`±x.x dB`), computes
  the trend from a ~3 s least-squares slope, and uses a slowly falling peak
  envelope instead of an all-time maximum. Single-packet spikes no longer move
  the gauge or pin the peak.
- **Two-point ranging calibration.** Calibrating at a second known distance
  fits the path-loss exponent `n`; distance uncertainty now comes from the
  measured jitter and fitted model rather than a fixed percentage.
- Non-connected targets use a direct `iw scan trigger` with a slower 5 s
  cadence, and scan dumps are cached for 1 s, so readings are fresher without
  spawning a process four times per second.

## 0.54.0 — 2026-12-10

### Added

- **Geiger clicks in Wi-Fi Radar.** A local `aplay` process clicks faster as
  the tracked signal strengthens (about 60/min far away to ~660/min close),
  so the peak can be hunted eyes-free. Toggle with **Geiger clicks** or `g`;
  the preference is saved. Audio failure degrades to a silent hunt.
- **Offline operation.** The radar uses `iw link`, passive `iw scan dump` and
  NetworkManager locally, with an `iw ... scan trigger` fallback when
  NetworkManager is unavailable. No internet connection is required.

### Changed

- **People Radar is retired from the Field deck.** **Wi-Fi Radar** replaces it
  as the radar tool; the CSI/vitals and zone code remains for reference.
- **No more typed tool-name confirmations.** Destructive and active tools now
  run after a single confirm click; typing `SCALPEL`, `MITM`, `PORTAL` etc. is
  no longer required. Scope checks and confirmation dialogs remain.

## 0.53.2 — 2026-12-10

### Changed

- **Wi-Fi Finder uses `iw scan dump` for other APs.** A passive scan dump
  reports real dBm without sending probes, so non-connected targets track a
  true signal level instead of NetworkManager's saturating quality percent.
  The quality conversion remains as a last-resort fallback.

## 0.53.1 — 2026-12-10

### Fixed

- **Wi-Fi Finder dBm conversion.** Scan-cache APs exposed NetworkManager's
  0-100 quality figure, which the finder previously treated as dBm (e.g. a
  guest AP read "89 dBm"). It now converts quality to approximate dBm, so
  non-connected targets read a real signal level. Connected APs still use
  `iw link` dBm directly.

## 0.53.0 — 2026-12-10

### Added

- **Wi-Fi Finder.** A real signal-strength hunt for a selected SSID/BSSID:
  large 270° gauge, RSSI, peak hold, estimated distance, uncertainty,
  `HOTTER`/`COLDER` trend and RSSI history. The current AP uses `iw link`;
  other APs use the scan cache and periodic rescans.
- Target picker, live full-panel screen, calibration and help.
- This is deliberately not a fake direction-finder: one omnidirectional antenna
  has no bearing.

## 0.52.0 — 2026-12-10

### Added

- **CSI zone learning for one-device location.** Users can record a CSI
  fingerprint for each of nine marked zones. The live radar compares the
  current CSI vector against those measured profiles and draws a `ZONE` blip
  at the weighted position of the trained zones. This is a learned location,
  not a synthetic coordinate.
- A **Learn zones** screen with per-zone training and trained-state display.
- Zone blips on the device radar and the web radar.

## 0.51.0 — 2026-12-10

### Changed

- **Full-screen People Radar by default.** The radar now uses a large
  semicircular sweep across the whole panel, with room, motion, C6 vitals,
  BLE target and AP status in the HUD. Press `f` to toggle the split telemetry
  view.
- Larger motion aura and sweep, a bigger pulsing target blip/trail, and a
  target line that uses the full display width.
- HUD spacing fixed so the bottom bar no longer clips the vitals/AP lines.

## 0.50.1 — 2026-12-10

### Fixed

- **C6 vitals motion mapping.** RuView presence scores are not always 0–1, so
  the fused CSI motion field could saturate at 100%. It now maps the score
  smoothly and still respects the motion flag, giving a usable radar level.

## 0.50.0 — 2026-12-10

### Changed

- **People Radar visual overhaul.** The live screen now uses the full panel:
  a large circular radar with a fading sweep fan, range rings, motion aura,
  pulsing target blip, target trail, room header, C6 vitals and a cleaner
  telemetry column.
- **Detection improvements.** Motion uses median-filtered RSSI, spread plus
  movement, EMA smoothing, presence hysteresis and a confidence score. Fresh
  C6 vitals are fused into the same motion/presence state.
- **Fusion context.** The radar header shows the matched room; the right panel
  shows motion source, BLE range/zone/trend, AP RSSI and C6 breathing/heart
  values (experimental).

## 0.49.0 — 2026-12-10

### Added

- **ESP32-C6 CSI/vitals backend.** Cinder listens on UDP `:5005` for RuView
  packets. Vitals provide presence, motion, breathing BPM and experimental heart
  rate; CSI packets provide rate, RSSI and channel metadata. Fresh C6 data is
  fused with the Wi-Fi motion field.
- **Room / AP fingerprinting.** Learn a room from the visible BSSID/RSSI vector,
  then show the best-matching room, confidence and AP list. This labels the
  sensor's location; it is not person X/Y.
- **C6 vitals screen** and a room/AP screen, plus C6 room/vitals panels on the
  web radar.

## 0.48.0 — 2026-12-10

### Added

- **People Radar research pass.**
  - Robust motion scoring with a short median filter, spike rejection, RSSI
    spread plus movement, STILL/MOTION/ACTIVE labels and signal quality.
  - Two-point BLE range calibration that fits the path-loss exponent, plus
    zone (`near`/`room`/`far`) and trend (`closing`/`leaving`/`steady`) output.
  - Target trail on the device radar and the web radar.
  - Token-gated web radar on `:8096` with a canvas sweep, range rings, target
    range, motion history and a larger laptop/phone view.
  - Motion baseline only adapts while the room is still, so movement does not
    become the new normal immediately.

## 0.47.0 — 2026-12-10

### Added

- **People Radar.** A no-extra-hardware people-sensing module:
  - Wi-Fi RSSI motion field with baseline calibration, motion score, presence
    and history
  - BLE target locking for a phone/watch/earbuds with log-distance range
    estimation, uncertainty and calibration
  - Animated radar with range rings, motion aura, sweep and a range-only target
    blip
  - Live telemetry: motion, target range, RSSI, AP RSSI and sparkline
  - Target selection, calibration and help screens
- The radar is honest about limits: Wi-Fi RSSI gives motion, not X/Y or
  bare-person distance; BLE gives range to a device, not bearing.

## 0.46.0 — 2026-12-09

### Added

- **Cinder Strike depth.** Added DNS resolution/reverse lookup, TLS certificate
  subject/issuer/expiry/SAN/key details, CORS and HTTP method checks, CSP and
  HSTS analysis, technology-disclosure headers, HTML framework fingerprinting,
  more app ports, and a broader exposure list (Git/SVN metadata, SQL dumps,
  manifests, Swagger/OpenAPI, GraphQL, Tomcat, Adminer).
- **Extras phase.** `robots.txt`, `sitemap.xml`, `security.txt`, `humans.txt`,
  crossdomain/clientaccesspolicy and favicon hash discovery.
- **Better report product.** Executive summary, risk rating and score, coverage
  table, findings with remediation, asset inventory, attack graph, method and
  limits, and Markdown + JSON + HTML exports. The dashboard has a REPORT link.
- Static-file exposure findings that return an HTML SPA fallback are downgraded
  to info instead of being reported as a real exposed file.

## 0.45.2 — 2026-12-09

### Fixed

- **Strike live console keys.** The screen inherited Cinder's Z/X/C/F arrow
  aliases, so `f` became “up” and never opened Findings; `x` was also swallowed.
  The live screen now disables those aliases, so `f` opens findings and `x`
  stops the workflow.

## 0.45.1 — 2026-12-09

### Fixed

- **Cinder Strike target handling for lab apps.** If the scheme is omitted,
  Cinder now uses HTTP for non-443/8443 ports instead of trying HTTPS against an
  HTTP-only target. A failed inferred HTTPS request is retried over HTTP once.
- The target port is always included in the connect scan, and common app ports
  such as 3000, 5000, 8000 and 8081 are now covered.
- An HTTP request failure now becomes a finding and the workflow continues to
  the exposure/report phases instead of aborting with a web error.

## 0.45.0 — 2026-12-09

### Added

- **Cinder Strike.** A scope-aware web engagement workflow with a live terminal
  stream, phase timeline, findings cards, attack graph and Markdown report.
  Phases cover common TCP ports, HTTP/TLS, security headers, cookies, admin
  and login paths, Git metadata, environment files, backups and server-status.
- **Local Strike dashboard.** While a workflow runs, a token-gated page on
  `:8095` mirrors the timeline, terminal, findings and graph to a laptop or
  phone.
- **Finding detail and saved notes.** Findings show severity, asset,
  confidence and evidence; `s` saves a Markdown note under `loot/strike/notes`.
- Exposure findings store status and metadata only. Workflows do not extract
  secrets from response bodies, dump credential stores, open remote sessions or
  change target state.

## 0.44.0 — 2026-12-08

### Added

- **BlueKey Command Runner.** Pick Windows, macOS, Linux or generic, enter a
  command, and BlueKey opens the platform's command surface and types it into
  the paired host. It uses `Win+R` + PowerShell on Windows, Spotlight +
  Terminal on macOS, `Ctrl+Alt+T` on Linux, and direct typing for generic
  targets.
- **Plug WPAD proxy.** Serves a PAC file through DNS/DHCP option 252 and runs
  `mitmdump` on `10.55.0.1:8080`, recording HTTP requests and CONNECT hosts in
  `loot/plug/proxy-*.mitm`.
- **Plug HID payload drop.** A composite USB gadget with Ethernet + HID
  keyboard. Select a DuckyScript and Plug types it on plug-in while the target
  receives DHCP/DNS on the new interface.

## 0.43.1 — 2026-12-08

### Fixed

- **Cinder Plug NAT reporting and cleanup.** NAT now reports a missing
  `iptables`, `ip_forward` or rule failure instead of claiming success, rolls
  back partial rules, and restores `/proc/sys/net/ipv4/ip_forward` when the
  previous value was 0. The panic recovery path also kills a leftover
  `dnsmasq` and removes the USB address before deleting the gadget.

## 0.43.0 — 2026-12-08

### Added

- **Cinder BlueKey** — Bluetooth Classic HID keyboard injection. Pair
  **CINDER BlueKey** from a laptop, phone or tablet and run the existing
  DuckyScript library over Bluetooth. Supports `STRING`, `STRINGLN`, `DELAY`,
  `DEFAULT_DELAY`, key combos and `REPEAT`; transcripts go to `loot/bluekey`.
  BlueKey pauses `bluetoothd`, uses the vendored Apache-2.0 Bumble stack in
  `assets/vendor/`, restores the service on stop/panic, and requires the typed
  `BLUEKEY` confirmation.
- **Cinder Plug** — USB Ethernet implant over the right USB-C port. Presents
  ECM (Linux/macOS) or RNDIS (Windows) Ethernet, runs DHCP/DNS on
  `10.55.0.1/24`, and supports pcap capture, NAT internet sharing and a local
  captive sign-in page. Start requires `PLUG`; stop/panic removes every process,
  address, gadget and iptables rule.
- New home modules, capability probes, panic-stop cleanup, tests, and
  `docs/bluekey.md` / `docs/plug.md`.

## 0.42.6 — 2026-12-08

### Fixed

- **Wi-Fi join frees the radio from the first-boot setup AP.** If the
  **Cinder-Setup** access point is still saved or active, **Connect to network**
  takes it down and deletes it before joining the selected network. A successful
  join also writes `/var/lib/cinder/.provisioned`, so the setup portal does not
  start again on the next boot.

## 0.42.5 — 2026-12-08

### Added

- **Connect to Wi-Fi on the device.** **Wi-Fi → Connect to network** scans,
  lists scanned and cached APs, asks for the passphrase (masked input) and joins
  with NetworkManager. Hidden or unlisted networks can be entered by SSID. The
  Wi-Fi screen now shows the active SSID in its subtitle, and the join action
  reports the exact `nmcli` error when a connection fails. This is the
  managed-mode path used to bring up internet for the Payload Hub and OTA
  updates; active testing still uses the separate monitor-mode flows.

### Tests

- Added NetworkManager provisioning tests for interface selection, active SSID
  parsing, passphrase/ifname arguments, open networks and error reporting.

## 0.42.4 — 2026-12-08

### Added

- **Payload Hub diagnostics and offline catalog fallback.** A new **Diagnose
  Hub** action shows the catalog URL, public key, openssl and CA state, and the
  exact network/signature error. If the catalog cannot be fetched, Cinder now
  uses the signed catalog bundled with the install so the Hub remains
  browsable; installing still requires the network. This also makes the Hub
  usable on images that omitted the `hub/` directory.
- **WPS explainer.** **Wi-Fi Ops → WPS tools → What is WPS?** explains Wi-Fi
  Protected Setup, WPS PIN/PixieDust attacks, lockout risk and the authorization
  requirement. The WPS attack prompt now says **Attack time limit (seconds)** so
  it is clear Cinder is not asking for the router’s WPS PIN.

### Changed

- The SD image builder now includes `hub/` (catalog and signature) and
  `CONTRIBUTING.md`, so image installs and the offline Hub fallback match a
  source install.
- Hub network requirements are included in the signing help text.

### Tests

- Added a test for the bundled-catalog fallback and kept the Hub suite green.

## 0.42.3 — 2026-12-08

### Fixed

- **Cinder can now claim the panel on the Kali Cyberdeck Edition image.**
  That image boots into the `czctl` Slint shell, which owns the same 320×170
  DRM/KMS display. The installer and the pre-start `bin/claim-console` guard now
  mask `czctl.service`, `flipctl.service` and `cz-ui-ensure.service`, remove the
  `APPLaunch` user-service wants, and stop `fb_load.service` before Cinder
  starts. A manual recovery command for existing installs is in
  `docs/troubleshooting.md`.
- The installer now masks those Cyberdeck units as part of the normal install,
  so a Cyberdeck system update cannot put `czctl` back on the panel.

### Tests

- Packaging tests cover `czctl`, `flipctl`, `cz-ui-ensure` and `APPLaunch`
  masking in the console-claim path.

## 0.42.2 — 2026-12-08

### Fixed

- **Cinder no longer depends on `/dev/fb0` existing when systemd first checks.**
  The framebuffer device can arrive after the unit is evaluated, or be exposed
  only as `/dev/fb_lcd`. The hard `ConditionPathExists=/dev/fb0` in both Cinder
  units is removed; the app now probes both nodes and the always-restart policy
  retries if the panel is not ready yet.
- **Persistent journald logging.** Boot failures now survive a reboot, so a
  console that disappears can be diagnosed from `/var/log/journal` instead of
  volatile RAM.

## 0.42.1 — 2026-12-08

### Fixed

- **Cinder no longer disappears when a display manager or getty claims tty1.**
  `cinder.service` now runs `bin/claim-console` before Cinder starts. It masks
  `display-manager`, LightDM, GDM, SDDM and XDM, disables `getty@tty1`, selects
  VT 1 and stops the fbcon cursor from drawing over the panel. `install.sh`
  masks those units as well, so a package update cannot silently re-enable a
  desktop.
- **Transient crashes no longer leave a dead panel.** `cinder.service` uses
  `Restart=always` with no start limit. A clean exit (for example a stray
  `Ctrl+Q`) or a crash is retried after two seconds; `systemctl stop cinder`
  still stops it deliberately.

### Tests

- Added a packaging test for the console-claim script, display-manager masks
  and the always-restart policy.

## 0.42.0 — 2026-12-07

### Added

- **Host radio mode for virtual devices.** `App.host_radio` separates the
  simulated display/keyboard from radio hardware. Virtual Cinder can use the
  host's Wi-Fi, Bluetooth and radio adapters for real scans, monitor mode and
  active radio work while still rendering into a desktop window. The default
  simulator path is unchanged, and `App.radio_sim` keeps simulated radio data
  when host hardware is not selected.
- **Virtual-device lab guard.** `App.lab_mode` blocks every action that goes
  through `require_active`, with a clear notice, so a desktop virtual device
  cannot start host radio or host-changing operations unless explicitly
  allowed.

### Changed

- The **Virtual CardputerZero** desktop app now lives in its own repository:
  <https://github.com/sinXne0/cinder-virtual-cardputer>. It adds Cinder OTA
  inside the virtual device, firmware slots, host-radio selection, external
  QEMU/emulator slots and a first-run Cinder installer. Cinder releases link to
  that project instead of bundling a second copy of the window.
- README and install/testing docs now point at the separate virtual-device
  project and describe host radio requirements.

### Tests

- Added a lab-mode test and kept the simulator suite green while radio screens
  moved from `app.sim` to `app.radio_sim`.

## 0.41.0 — 2026-12-07

### Added

- **Filming mode.** The Settings bundle now masks IPv4/IPv6 addresses,
  MAC/BSSIDs, hostnames/domains and learned access-point names on every screen,
  dialog and toast. Operator-entered SSIDs are registered from prompts and saved
  PineAP/Evil Portals. The status bar replaces the wordmark with **PRIVACY ON**
  and the frame turns amber. **Mask hostnames** and **Auto-blur web UI** are
  separate toggles; the latter masks while a browser is viewing the mirror and
  restores the previous state after it disconnects.
- **Guided first-boot wizard.** The `Cinder-Setup` portal is now a setup wizard
  that collects Wi-Fi details, hostname, timezone, an optional web UI password
  and SSH public key, web UI autostart, privacy defaults and an update check.
  It applies the preferences, restarts CINDER and shows the result, while
  keeping the AP name, password and `http://192.168.4.1` visible on the page.

### Changed

- Privacy masking now recognises domain names and URL hosts, and masks labelled
  hostnames such as `hostname   kali`. Common source and document filenames like
  `main.py` and `README.md` stay readable.
- The setup service validates every field before joining the network, writes
  settings atomically as `0600`, installs SSH keys for `kali` with `0600`
  permissions, and reports per-item results.

### Tests

- Added privacy tests for domains, filenames, labelled hosts, disable/hostname
  toggles, operator-entered SSIDs, settings toggles and web-UI auto-blur.
- Added setup-wizard tests for PBKDF2 compatibility, atomic settings writes,
  SSH-key validation, timezone validation, update comparison and page fields.

## 0.40.0 — 2026-12-07

### Added

- **Privacy blur for filming.** **Settings → Privacy blur** masks IPv4/IPv6
  addresses, MAC/BSSIDs and learned access-point names with a shaded run on
  every screen, dialog and toast. Masking happens in the canvas render path, so
  no screen has to opt in. The SSID registry is process-local and is never
  written to disk or logs.
- **Payload Hub contributions.** Anyone can propose a payload by opening a pull
  request under `payloads/`. The Hub screen now has a **Submit a payload** guide,
  the repository has `CONTRIBUTING.md` and a pull request template, and CI
  validates manifests on payload PRs without access to the signing key.
  Maintainers review, merge, then rebuild and sign the catalog locally.

### Changed

- `tools/hub_catalog.py` gained `--check` (validate payload manifests without a
  key) and `--stale` (compare the committed catalog with `payloads/`).
  `tools/publish-ota.sh` runs the stale check before building a release.
- README and `docs/payload-hub.md` document the contribution and signing flow.

### Tests

- Added privacy masking tests for IPv4/IPv6, MAC/BSSID, SSID boundaries,
  disabled passthrough, registry reset and canvas measurement.

## 0.39.0 — 2026-12-07

### Added

- **Signed Payload Hub.** **Payloads → Payload Hub** installs optional
  payloads from a GitHub-hosted catalog whose detached RSA/SHA-256 signature
  is verified against a public key bundled with CINDER. Every file is checked
  against its signed size and SHA-256, and the manifest must agree with the
  signed entry before an install is atomically swapped in. A failed upgrade
  leaves the previous install untouched. See
  [docs/payload-hub.md](docs/payload-hub.md).
- **Hub capability scopes.** Signed payloads receive only the `radio`, `net`
  and `fs` scopes recorded in the catalog and a local `hub-meta.json`; the SDK
  raises `ScopeError` for helpers outside the grant. Scope grants live in the
  signed catalog, so a payload cannot widen its own access. Built-in and
  operator-local payloads without scopes stay unrestricted.
- **Protocol-aware credential harvesters in MITM.** The harvest reader now
  parses HTTP Basic, FTP, POP3, IMAP, SMTP, Telnet and IRC authentication with
  a stateful `tcpdump -A` parser, de-duplicates entries, writes clean
  `[cred]` lines to the live feed and a `credentials-*.jsonl` file under loot,
  and surfaces them in the Hits view.
- **One-tap MITM chain with auto-rollback.** **Network → MITM → One-tap
  MITM chain** detects the default interface, gateway and first ARP neighbour,
  then starts poisoning, capture and harvest after one typed confirmation. A
  watchdog rolls the session back if a core process dies unexpectedly. The
  chain never edits routes or iptables; rollback restores only `ip_forward`.
- **Neutral `.ir` IR library.** The Infrared screen can import a `.ir` file
  (merging it into a per-user library) and export any remote, including
  imported signals, as a neutral `.ir` file under `loot/ir`. Parsed NEC,
  NECext, Sony12/15/20, RC5 and JVC signals and raw pulse/space data are
  supported; unknown protocols are reported, not imported.

### Changed

- Payload manifest validation is shared between local payloads and the Hub,
  including scope validation, and hidden staging directories are ignored when
  scanning user payloads.
- The Payloads browser now lists **Payload Hub** first; BadUSB and the grouped
  payloads are unchanged below it.
- The release tarball and installer now include `hub/catalog.json`, its
  signature and the bundled public key.

### Tests

- Added protocol-harvester, one-tap chain, IR library and Payload Hub suites
  covering signature and checksum failures, scope gating, atomic rollback and
  round-trip IR import/export.

## 0.38.9 — 2026-12-07

### Fixed

- **Live Wi-Fi scans now reach passive readers.** NetworkManager's cache is
  often empty while `iw scan` owns the radio, so a scan started from Wi-Fi
  Recon never appeared in target pickers, SCALPEL, Attack Lab or the Wi-Fi
  inventory payload. The live scanner now persists a private, atomic snapshot
  (`wifi-live.json`) every ten seconds and on stop. `cached_networks()` merges
  it with nmcli by BSSID, keeps the stronger signal, and ignores snapshots
  older than five minutes. No new probes are sent.
- **The Wi-Fi inventory payload and `cinder_api.wifi_networks()` read the same
  shared cache**, so payload subprocesses see scan results without shelling
  out to a separate nmcli call. The empty-cache message now points at Live
  scan or Quick rescan.
- **Operator-local tools are found again.** Payload requirement checks used the
  root service's minimal `PATH`, hiding CLIs installed under
  `/home/kali/.local/bin` or `/root/.local/bin`. A shared tool finder now
  searches those paths, and payload children receive the widened `PATH`.
- **ZillaScan works without the external CLI.** The payload no longer shows as
  missing on images that do not ship `zillascan`. It still uses the CLI when
  installed; otherwise it falls back to local `dig`/`whois`/`nmap`/`whatweb`/
  `curl`/`nuclei` recon selected by mode, under the same scope and active
  confirmation checks.

### Added

- Tests for live-snapshot merge/de-duplication and TTL, scanner persistence,
  `cinder_api.wifi_networks()`, operator-local tool search, payload child
  `PATH`/cache environment, and the ZillaScan fallback.

## 0.38.8 — 2026-12-06

### Performance

- **The framebuffer-owner poller is about four times cheaper.** The `/proc`
  scan that detects a native app taking over the panel resolved `/dev/fb0`
  twice for every file descriptor in every process, and read every process's
  command line before looking at its descriptors. It now resolves the panel at
  most once per scan, skips non-device descriptors immediately, and only reads
  a command line when a process actually holds the framebuffer. On the device
  the scan fell from roughly 110 ms to 25 ms per second, taking the idle
  system-monitor thread from about 11% of a core to under 3%.
- Detection behaviour is unchanged: CINDER, ZeroDesk and read-only framebuffer
  handles are still ignored, and the UI still pauses for a real fullscreen
  owner.

### Added

- Regression test asserting the scan resolves the panel device once, not once
  per descriptor.

## 0.38.7 — 2026-12-06

### Performance

- **Every screen redraw is much cheaper.** Text measurement is memoised and
  rendered glyph masks are cached and tinted at blit time. The dashboard's
  steady-state draw dropped from about 27 ms to about 5.5 ms per frame on the
  device. All screens, labels, icons, themes and animations are unchanged;
  the cached output is byte-identical to PIL's renderer.
- **`fit()` and `wrap()` use binary search** instead of trimming long strings
  one character at a time, so changing labels and wide list values no longer
  cost tens of milliseconds per call.
- **RGB565 conversion no longer copies the frame twice.** Frames are converted
  directly from the existing RGB canvas, cutting the pack step roughly in
  half (about 4.3 ms to 2.7 ms per 320x170 frame).
- **The `/proc` framebuffer scan and `iw dev` polling moved off the draw
  loop** into one background monitor thread. The old inline scan blocked
  input and animation for tens of milliseconds every second.
- **Battery sysfs reads are cached for five seconds**, avoiding repeated reads
  from both status-bar renderers on every frame.
- The web mirror reuses the existing RGB frame instead of converting it again.

### Added

- Regression tests covering the measurement/mask caches, binary-search
  `fit`/`wrap` equivalence with the old linear behaviour, RGB565 packing and
  framebuffer-owner polling.

## 0.38.6 — 2026-12-06

### Fixed

- **Launching apps and the browser terminal no longer risks a fork deadlock.**
  Privilege drops and PTY setup used `preexec_fn` while Cinder's web UI, radio
  readers and job watchers were running. They now use Popen's
  `user`/`group`/`extra_groups` arguments and `setsid -c`, which are applied in
  C before exec.
- **Payload resource limits are applied by `prlimit` when available.** The old
  in-child path remains only as a fallback for systems without util-linux.
- **Command and payload stdout lines are capped at 64 KiB.** A tool that emits
  a huge line without a newline can no longer grow memory without bound.
- **Update manifests and Store catalogs are size-capped before parsing**, so a
  bad feed or API response cannot allocate unbounded memory.
- Wi-Fi survey parsing binds each survey block explicitly instead of relying on
  a late-bound loop variable.

### Changed

- Screen key-hint and action lists are immutable tuples, and exceptions raised
  inside handlers now chain their original cause.
- Ignored return values and rebound loop variables were cleaned up across the
  hardware adapters and screens.

### Added

- Regression tests for the privilege-drop helper, payload limit arguments,
  bounded long stdout lines and oversized update manifests.

## 0.38.5 — 2026-12-06

### Fixed

- **Loot and script listings no longer empty out when a file disappears
  mid-scan.** Cracking capture/wordlist discovery, Kismet loot, Wi-Fi Ops
  WPS/EAP loot and the BadUSB script list now skip a vanished entry instead
  of raising or dropping the whole list.

### Added

- Tests for listings that survive a file vanishing mid-scan.

## 0.38.4 — 2026-12-06

### Fixed

- **The terminal now accepts Z/X/C/F as letters.** The no-Fn arrow aliases
  were still active on the Terminal screen, so typing `x` moved the shell
  cursor down instead of writing the character (and `z`/`c`/`f` were
  similarly swallowed). The terminal now opts out of the aliases; real arrow
  keys and Fn+arrow still work.
- **Runaway terminal lines are bounded.** Both the on-device terminal and the
  browser terminal keep a capped tail per line (4 KiB and 8 KiB), so a
  program that emits a huge line without a newline can no longer grow memory
  without limit on the device.

### Added

- Tests for typed Z/X/C/F letters, arrow passthrough and the per-line buffer
  caps.

## 0.38.3 — 2026-12-06

### Fixed

- **OTA apply no longer extracts over the live install.** The verified tarball
  is staged in a hidden sibling, checked for `cinder/version.py`, then swapped
  into place with two atomic renames while the old tree becomes the backup.
  This avoids the BUS crash seen when replacing files under the running Python
  process and removes stale files that an in-place overlay left behind.
  Rollback uses the same swap.
- **Update downloads are bounded** at 512 MB, and a failed or oversized
  download removes its `.part` file so a bad feed cannot fill the SD card.
- **Archive extraction is stricter.** Symlink, hardlink, device and FIFO
  members that escape the staging tree are rejected, and Python 3.12+ also
  applies the PEP 706 `data` filter.
- **File listings tolerate disappearing files** in cracking captures, KTOX
  loot, MITM loot and Media captures; a concurrent delete no longer loses the
  whole list or raises during sorting. Download pruning uses the same guarded
  mtime lookup.

### Added

- Tests for staged apply, escaping archive members, a missing package tree,
  oversized downloads, atomic restore and backup ordering.

## 0.38.2 — 2026-12-06

### Fixed

- **Update backups are ordered by timestamped name, not directory mtime.**
  `copytree` preserves the source tree's metadata, so a freshly created backup
  could sort older than backups it replaces. `latest_backup()` could therefore
  offer a stale rollback, and `prune_backups()` could delete the newest backup
  and keep an obsolete one. Backups now sort by their
  `<name>-backup-YYYYMMDD-HHMMSS` name, and the regression test contradicts
  the mtimes on purpose.

## 0.38.1 — 2026-12-06

### Fixed

- **Silent commands could outlive their timeout.** `stream_command` only
  checked cancel/timeout after `readline()`, so a silent child such as
  `tcpdump -w` ignored the UI timeout and kept writing. A watchdog thread now
  enforces cancel, timeout and an optional output-file size cap even when the
  child produces no stdout.
- **LAN Ops packet capture can no longer grow without bound.** Captures stop at
  256 MB (or the requested duration) and the partial pcap is kept.
- **MITM pcap capture is capped at 256 MB.** Reaching the cap stops only the
  capture; poisoning and the live feed continue, and the log/status report the
  cap.
- **Release `build_date` now comes from `cinder/version.py`** instead of the
  host clock, so the OTA manifest matches Settings and the source tree.
- **Loot listings tolerate files disappearing mid-refresh** in
  `capture_intel.captures()` and `mitm.harvest_files()`.
- Test deprecation warnings: Pillow `getdata` was replaced with `tobytes()`, and
  the Python fork-with-threads warning is filtered for the test run.

### Added

- `tests/test_jobs.py` covers silent-command timeout, cancel, output streaming
  and the size cap. Packaging, LAN Ops and MITM tests cover the new guards.

## 0.38.0 — 2026-12-06

### Added

- **Harvest hits** in the MITM Console. The raw `dsniff`/`urlsnarf` text is
  parsed into deduplicated credentials and HTTP requests with user/password,
  protocol, client/server endpoint, host and seen count. HTTP Basic logins and
  URL userinfo are decoded; entries for other clients are dropped when the
  target is known. Select a hit for detail or export `hits-<stamp>.json` under
  loot (mode `0600`).
- **Capture intel** in the MITM Console. Pick a pcap under `loot/mitm` and a
  passive `tshark` pass extracts DNS names, TLS SNI, HTTP hosts/requests and
  JA3/JA3S fingerprints, grouped by client. The result is written to
  `intel-<stamp>.json` (mode `0600`) and shown as a scrollable summary; no
  traffic is generated or decrypted.
- **LAN Ops → Poison a host** hands an ARP neighbor, the wired interface and its
  gateway to the MITM Console with the target prefilled, then removes the
  picker so Back returns to LAN Ops.
- `tests/test_capture_intel.py`, `tests/test_hits.py` and new MITM/LAN Ops
  screen tests cover parsing, scoping, private export and the handoff.

### Changed

- `tshark` is now an optional MITM capability and is listed in the menu only
  when present.
- The MITM menu and safety screen document harvest triage, capture intel and
  the LAN Ops handoff.
- `docs/mitm.md`, `docs/compatibility.md`, `docs/testing.md` and `README.md`
  describe the new triage and intel paths.

### Notes

- Capture intel is heuristic: it summarizes tshark fields and does not identify
  applications or prove ownership of a hostname.
- Harvest hits and capture intel stay local and mode `0600`; nothing is
  uploaded.

## 0.37.0 — 2026-12-06

### Added

- **Cleartext harvest** in the MITM Console. Enable **Harvest creds/URLs**
  before poisoning to run `dsniff -c` for cleartext logins and `urlsnarf` for
  HTTP request lines, scoped to the target. Press `h` on the live screen, or
  open **Harvest feed**, to watch a bounded live feed written to
  `harvest-<stamp>.log`.
- **DNS spoof** in the MITM Console. Enable it, set one or more domains (or `*`)
  and an answer IPv4 address, and Cinder runs `dnsspoof` inside the poisoned
  session. Explicit domains are written to a hosts(5) file under loot; the
  answer is checked against **Settings → Scope** and cannot be the target.
- `tests/test_mitm.py` now covers harvest argv and target-filtered URL parsing,
  DNS hosts/wildcard expansion, DNS spoof argv and scoped-answer rejection, and
  selective live-feed filter restarts.

### Changed

- The live traffic screen gained `p` to pause/resume the on-screen feed and `f`
  to change the BPF filter. Only the feed `tcpdump` restarts; the pcap capture
  and poisoning continue.
- The MITM live status and menu show harvest state/count and the active DNS
  forge, and the safety screen documents both.

### Notes

- TLS is not decrypted and `sslstrip`/`bettercap` are not required. Harvest and
  DNS spoof only affect cleartext traffic.
- `urlsnarf` cannot be scoped by BPF, so Cinder filters its output to the target
  client address and never logs unrelated LAN URLs.
- The task watchdog used by the KTOX exit path is no longer armed in
  `test_ktox_app`, which previously let an 8-second `os._exit(0)` truncate a
  full pytest run.

## 0.36.1 — 2026-12-06

### Added

- **Live MITM traffic** on the device. Press `t` on the MITM live screen, or
  open **Live traffic** in the MITM menu, to watch the packets crossing the
  poisoned pair. A line-buffered `tcpdump` feeds a 400-line ring buffer that
  follows the newest lines twice a second.
- `tests/test_mitm.py` covers the traffic argv, feed parsing, loot log and
  clearing the on-screen buffer.

### Changed

- Each session now writes `traffic-<stamp>.log` under `loot/mitm` with the same
  summary lines, independent of the pcap capture toggle.
- The MITM live screen shows the feed state and packet count.

## 0.36.0 — 2026-12-06

### Added

- **MITM Console** under **Network**. Pick a managed interface, a target and
  its gateway, then poison both directions with `arpspoof` so IPv4 traffic
  passes through the CardputerZero. Optional `tcpdump` capture is written under
  `loot/mitm`. Scope and a typed `MITM` confirmation gate the start.
- Sessions restore the previous `ip_forward` value on stop. A state file lets
  `panic-stop` and the next start clean up a crashed session, and the Cinder
  panic path stops MITM with the radio leases.
- `tests/test_mitm.py` covers argv construction, neighbor and interface
  parsing, the start/stop lifecycle, forwarding restore and crash recovery.

### Notes

- IPv4 only. The capture is not decrypted; HTTPS, DNS spoofing and TLS
  interception remain separate tools.
- Command construction, parsing, lifecycle and recovery are host-tested. ARP
  poisoning has not been exercised on hardware in this pass.

## 0.35.0 — 2026-12-05

### Added

- **Easy install through Raspberry Pi Imager.** A custom repository manifest
  exposes Cinder as **Cinder Field Console** for the **CardputerZero** device
  and points at the GitHub Release image.
- **First-boot Wi-Fi portal.** A fresh image starts `Cinder-Setup` /
  `cinder-setup`; the phone opens `http://192.168.4.1`, enters the real Wi-Fi
  and device name, and Cinder switches to that network and disables the AP.
- `cinder-setup.service` is installed by `install.sh`, the image builder and
  OTA post-apply. If Wi-Fi is already connected it marks the device
  provisioned and exits.
- `tools/make-imager-manifest.sh` and `tools/publish-image.sh` build the
  Imager manifest and publish the image/manifest.
- README and flashing docs now lead with the Raspberry Pi Imager path.

### Notes

- Cinder OTA is unchanged: `System → Updates` still uses the existing feed.
- ZeroDesk is a third-party Store app. Cinder manages it but does not build it.
- The image is hosted on Cloudflare R2 and streamed by a Worker at
  `download.darkseclabs.com`; the Imager manifest stays on GitHub Pages and
  GitHub still hosts the source/OTA feed.

## 0.34.2 — 2026-12-05

### Changed

- The **Store** tile now launches the original CardputerZero AppStore on the
  device framebuffer, the same native app the stock firmware opens.
- **Apps → Open App Store** and **Store tools → Open Store** do the same.
- QR sign-in, cache permissions, package repair, background installs and
  service controls moved to **System → Store tools**.

### Notes

- The first AppStore launch downloads/prepares its artwork; later opens are
  faster. Install/update still uses the Store's own package checks and apt.

## 0.34.1 — 2026-12-05

### Changed

- The native Store is now a real icon grid instead of a text list:
  - real app icons fetched from the ZeroDesk asset cache
  - 4×2 cards per page, arrow/page navigation
  - installed apps in acid, updates in amber
  - `s` search, `t` Store tools, `enter` app detail
  - install / update / reinstall / uninstall unchanged

## 0.34.0 — 2026-12-05

### Added

- **Native CardputerZero Store on the device screen.** The Store module now
  fetches the ZeroDesk catalog directly and renders it as a Cinder list:
  - browse apps with installed/update/size state
  - app details
  - install or update through ZeroDesk's signed package path
  - uninstall through apt
  - the old Store tools (QR, permissions, package repair, service) remain
    behind **Store tools**
- The Store session is minted locally with a one-time QR key and the catalog
  is cached on-device.

## 0.33.9 — 2026-12-05

### Added

- LAN Ops now delivers and tests through NetExec (`nxc`) on the wired
  interface:
  - SMB/SSH credential test against a host or CIDR
  - remote command execution (`nxc -x`)
  - local payload upload + remote execution (`--put-file` + `-x`)
  - SMB signing / relay-candidate enumeration
- NetExec passwords are redacted from the live job output and saved LAN logs.
- Delivery actions require typed `TEST`, `EXEC` or `DELIVER` confirmation in
  addition to the usual scope check.

### Notes

- Credential testing can lock accounts. Use only with authorization and on
  hosts you own.
- Upload + run uses the credentials and share you provide; nothing is sprayed
  automatically.

## 0.33.8 — 2026-12-05

### Added

- **LAN Ops** module for the wired Ethernet port:
  - Ethernet link, MAC, IPv4/CIDR, gateway and driver status
  - `arp-scan` local-subnet host discovery
  - `nmap` top-200 SYN scan
  - `enum4linux` SMB/NetBIOS enumeration
  - Responder in LLMNR/NBT-NS/mDNS poison or passive analyze mode
  - `tcpdump` packet capture to local loot
- All active LAN actions use the existing scope allowlist and explicit
  confirmation. Responder poisoning also requires typing `POISON`.
- LAN output and captures are stored under `/var/lib/cinder/loot/lanops`.

### Fixed

- Cinder no longer pauses when another process only **reads** `/dev/fb0`.
  This fixes the keyboard/input freeze caused by the CYD screen mirror.

## 0.33.7 — 2026-12-05

### Added

- **Real Kali XFCE desktop in ZeroDesk on the phone.** ZeroDesk's **Linux
  Desktop** window now streams a headless Kali XFCE Wayland session through
  `wayvnc`, instead of staying on “Starting”.
- The update installs `labwc`, `wayvnc`, `xwayland`, `wlr-randr` and `grim`
  only when ZeroDesk is present, installs `kali-desktop.service`, enables
  linger for `kali`, and starts the session.
- Cinder bootstraps the same setup after every update and on service restart,
  so a device updating from an older release still receives it without a
  manual shell step.

### Notes

- The Kali desktop is headless and independent of Cinder on tty1; it does not
  touch `/dev/fb0` or re-enable LightDM.
- Cinder remains fullscreen on the device. No CPU governor or overclock
  changes.

## 0.33.6 — 2026-12-05

### Fixed

- Recon warmup now uses a USB rebind followed by one managed scan, with the
  module reload kept only as a fallback. On the device the first start after
  boot completes in ~11 s and enters monitor mode with 13 APs, 523 packets and
  2,806 raw frames, with the once-per-boot marker set.
- NetworkManager now marks the USB monitor adapter unmanaged by driver, so its
  scans and MAC randomization cannot interfere with Recon or Spectrum.

## 0.33.5 — 2026-12-05

### Fixed

- Warm the radio with one managed scan after the once-per-boot driver reload.
  The first monitor attempt after boot now captures frames instead of falling
  back to managed scan. Verified on the device: 13 APs, 929 packets and 1,736
  raw monitor frames, with no scanner errors.

## 0.33.4 — 2026-12-05

### Fixed

- Driver warmup now unbinds the USB adapter before unloading the module,
  reloads it, then rebinds. This releases the netdev so `modprobe -r` cannot
  be held, and the once-per-boot marker is written only after a successful
  reload. Verified with a 12-AP managed scan and a 490-frame monitor capture.

## 0.33.3 — 2026-12-05

### Fixed

- **The actual deaf-adapter fix:** reload the monitor driver once per boot
  before Recon or Spectrum starts. The 88XXau module can bind before the USB
  device is ready, leaving managed scans empty and monitor RX silent; a module
  reload restores both. A `/run` marker keeps it to one reload per boot.
- Recon/Spectrum still fall back to a single USB rebind retry if the first
  monitor attempt produces no frames.

## 0.33.2 — 2026-12-05

### Fixed

- **Recon AP discovery and monitor mode on the Alfa AWUS036ACS.** The image
  now prefers the `88XXau` DKMS driver, verified on kernel 6.18.39 with a
  12-AP managed scan and an 844-frame monitor capture on 2.4 and 5 GHz.
  The in-kernel `rtw88_8821au` driver is blacklisted: it binds but is deaf in
  monitor mode and can wedge managed scans.
- Managed Recon takes the USB adapter away from NetworkManager and brings it
  up before scanning.
- If the adapter enumerates but comes up deaf, Recon performs one USB rebind
  and retries monitor/managed capture before falling back.
- Recon start/prepare timeouts raised to 90 seconds to cover the rebind.

### Notes

- No CPU governor or overclock changes.

## 0.33.1 — 2026-12-05

### Changed

- **Dashboard rain is cheaper:** 5 fps while active, 2 fps after 8 seconds
  without input, and frozen on low battery or with Reduced motion. Adds
  `arasa_fps`, `arasa_idle_fps`, `arasa_idle_seconds` and `arasa_low_battery`
  settings.
- **OTA now refreshes system units** (`cinder.service`, `cinder-boot.service`
  and the journald drop-in) and runs `systemctl daemon-reload` after extraction.
- **OTA housekeeping:** keeps the two newest downloads and one install backup,
  deleting older copies automatically.
- **Updates screen gains “Rollback last update”** using the newest backup.
- `packaging/post-update.sh` for manual extracts outside the UI.

### Notes

- No CPU governor or overclock changes.
- A reboot is still required for bootloader/kernel changes.

## 0.33.0 — 2026-12-05

### Added

- **Safe OS tuning** via `packaging/tune.sh`, also run by `install.sh`:
  1. `gpu_mem=64` (reboot required)
  2. journald `SystemMaxUse=64M` and Cinder log retention capped at 14 days
  3. `noatime,commit=30` on the root filesystem
  4. disable `NetworkManager-wait-online`, `apt-daily`/`apt-daily-upgrade`,
     `e2scrub_all` and `man-db` timers
  5. remove `PYTHONDONTWRITEBYTECODE` and precompile Cinder/payload/tool bytecode
- **ARASAKA background optimization:** the static grid/wordmark is cached and
  only rain/ripples/scanline are redrawn; animation is 10 fps instead of 12.
- **Shared Wi-Fi scanner:** Live Scan and Spectrum share one ref-counted
  `iw scan` loop per interface instead of running separate scanners.
- Image build applies the GPU/fstab/journald settings and the requested timer
  removals directly.
- `docs/performance.md`, packaging guardrails, shared-scanner and background
  cache tests.

### Notes

- No CPU governor or overclock changes.
- A reboot is required for `gpu_mem=64` and full `noatime` effect.
- Automatic apt timers are disabled; run package updates manually.
- Revert files are left as `*.cinder-bak`.

## 0.32.7 — 2026-12-05

### Added

- **Interactive access-point list** in Spectrum. **A** now opens a live,
  scrollable list of APs with SSID, channel, RSSI, security and client count.
- Enter opens an AP detail page with BSSID, frequency, signal, security,
  channel width, AP-reported BSS Load and vendor.
- AP rows now carry vendor and frequency metadata.
- The list refreshes while monitor/managed scan is running.

## 0.32.6 — 2026-12-05

### Fixed

- Spectrum no longer shows a red error for benign monitor channel-plan noise
  such as `channel is disabled` / `Invalid argument (-22)` while hopping.
  Real monitor failures are still shown.

### Added

- **Left/right channel cursor** in Spectrum. The footer shows the selected
  channel's AP count and strongest signal.
- **Enter** opens the selected channel with APs, noise, busy %, BSS Load,
  clients and width.
- The cursor is drawn as a bright vertical marker; hints/help updated.
- Added benign-error filtering and cursor navigation tests.

## 0.32.5 — 2026-12-05

### Fixed

- **Monitor mode no longer dies silently.** On rtw88, repeated mode switches
  can leave the adapter in monitor mode but receiving zero frames. If no frames
  arrive for 4 seconds, Spectrum now rebinds the USB device in a background
  thread, retries monitor mode once, and only then falls back to managed.
- Monitor setup now releases only the target adapter from NetworkManager and
  uses `iw dev <iface> set monitor control`, instead of `airmon-ng` taking the
  whole radio path and leaving wpa_supplicant interfering.
- Restoring from monitor now also returns the adapter to NetworkManager.
- Added a monitor-silence recovery test.

## 0.32.4 — 2026-12-05

### Fixed

- **Alfa AWUS036ACS / RTL8811AU now uses the in-kernel `rtw88_8821au`
  driver.** The legacy `88XXau` DKMS module bound the adapter but could not
  scan, change channel or receive frames.
- Added `packaging/modprobe.d/cinder-rtw88.conf` to blacklist `88XXau` and
  `packaging/modules-load.d/cinder-rtw88.conf` to load `rtw88_8821au`.
  `install.sh` and the image build apply both and remove the old override.
- Fixed monitor cleanup when `airmon-ng` changes the same interface type:
  Recon/SCALPEL now restore it to managed mode on stop.
- Verified on the device: managed scan, monitor mode, channel 11 and 5 GHz
  channels 36/149, 11 APs, 807 captured frames, clean restore to managed.
- Added a restore-to-managed regression test.

## 0.32.3 — 2026-12-05

### Changed

- **Spectrum defaults to managed scan**, which is the reliable path on the
  internal radio. Press **I** to switch to monitor mode, then **S** to start.
- The mode/interface remains visible in the subtitle and footer.
- Monitor mode is still attempted only when explicitly selected; an adapter
  that sees no APs falls back to managed after 8 seconds.
- Documented the 8812AU deaf-monitor case: enumerate + monitor mode can work
  while RF capture still returns zero frames; check the antenna or replace the
  adapter.

## 0.32.2 — 2026-12-05

### Fixed

- **Spectrum now prefers the connected default Wi-Fi interface for managed
  scan.** On the test device the USB `wlan1` adapter was selected but returned
  zero BSS records, while the connected internal `wlan0` returned five APs.
- The USB adapter is still used for monitor mode/channel hopping when it works;
  otherwise Spectrum falls back to the working managed interface.
- Documented that multiple APs sharing one channel produce one waterfall bar;
  **A** shows the full AP list.
- Added a default-interface preference test.

## 0.32.1 — 2026-12-05

### Fixed

- **Wi-Fi Spectrum AP discovery when `iw scan` returns EBUSY.** The managed
  scanner now falls back to `nmcli dev wifi list --rescan yes` for APs, which
  is the common path on a connected brcmfmac interface.
- The fallback runs in the scanner thread, not the UI thread, and keeps the
  normal scan cadence.
- The on-screen error now shows the actual `iw` failure if both paths fail.
- The first managed sample keeps the cached AP row until the first scan
  completes, instead of briefly replacing it with an empty spectrum.
- Added busy-`iw`/nmcli fallback and managed-warmup tests.

## 0.32.0 — 2026-12-05

### Added

- **Live ARASAKA rain dashboard background.** The boot splash's visual language
  now continues behind the home carousel: dark corporate grid, red rain,
  ground ripples, a slow scanline and a faint ARASAKA wordmark.
- The header, carousel, indicator, footer and all keys render on top and keep
  working normally.
- Animation is capped at about 12 fps to stay light on the CM0.
- **Settings → Dashboard background** toggles between ARASAKA rain and the
  theme's own background.
- Added background rendering/toggle tests, screenshot and docs.

## 0.31.1 — 2026-12-04

### Fixed

- **Wi-Fi Spectrum no longer stays empty when the monitor path starts but sees
  no APs.** After 8 seconds it stops the monitor capture and falls back to the
  managed scan on the working interface, then remembers that choice for the
  session, and keeps the cached AP row on screen while the monitor warms up
  instead of blanking the view.
- Spectrum now surfaces the active mode/interface and clears the stale monitor
  error after a successful managed fallback.
- Documented the empty-cached state and the monitor fallback.
- Added a monitor-empty fallback test.

## 0.31.0 — 2026-12-04

### Added

- **Connected clients in the AP view.** Opening an AP in Recon now shows its
  client MACs, RSSI and vendor inline, in addition to the full **Connected
  Clients** action.
- **Connected clients in Wi-Fi target menus.** The target screen now has a
  **Connected clients** entry that reads the live Recon snapshot.
- When no monitor data is available, the Wi-Fi screen explains that only the
  AP's BSS Load count is known; it does not invent client identities.
- Added per-AP client filtering and target-screen tests.

## 0.30.3 — 2026-12-04

### Added

- **Discord PR notifications** for pull requests **opened**, **reopened** and
  **closed/merged**.
- PR embeds include the **author**, action, source/target branches, changed
  files/lines, labels, PR link and, when merged, the merger and merge commit.
- PR workflows use `pull_request_target` so fork PRs can access the webhook
  secrets. The workflow checks out the **base** branch only and never executes
  PR head code.
- Added PR payload and routing tests; docs updated.

### Notes

- A merged PR can still produce the normal push notification as well, because
  the merge is also a push to `master`.

## 0.30.2 — 2026-12-04

### Added

- GitHub push/release updates can post to **two Discord webhooks**. The
  workflow reads `DISCORD_WEBHOOK` and `DISCORD_WEBHOOK_2`, and the notifier
  de-duplicates them.
- `CINDER_DISCORD_WEBHOOKS` accepts a comma- or space-separated list for
  one-off multi-channel runs.
- Both webhook URLs stay in GitHub Actions secrets; neither is committed or
  printed.
- Updated release-notification docs and tests.

### Notes

- A partial delivery failure is reported in the workflow log and exits
  non-zero; a missing secret still skips cleanly.

## 0.30.1 — 2026-12-04

### Added

- Merged the **Hackazillarex** payload batch: **ZillaScan**, **SMB Spy**,
  **NetHunter**, **Net Worm** and **Responder**, with author metadata and
  upstream credit.
- README **Credits** section and a dedicated Hackazillarex section in
  `docs/ported-payloads.md`.
- Updated the payload-group test for the additional Recon/OSINT entry.

### Notes

- The Hackazillarex payloads are active, authorized-testing tools. Check the
  upstream repository for their licensing terms before redistribution.

## 0.30.0 — 2026-12-04

### Added

- **Monitor-mode Spectrum with channel hopping** when a monitor-capable USB
  adapter is present. Cinder starts a monitor capture, hops the configured
  channels and feeds every AP it hears into the same waterfall.
- **AP list** with **A**: every detected SSID, channel, dBm, security, width,
  client count and BSSID. The per-channel view aggregates APs; this is the
  full list.
- **Hop dwell control** with **H** (0.15/0.35/0.75/1.5 s).
- **Adapter-aware bands**: 5 GHz appears only when the active PHY reports it.
  The internal radio is correctly shown as 2.4 GHz managed-only.
- Spectrum startup is now a background job, so enabling monitor mode or
  falling back to managed scan does not freeze the UI.
- `docs/research.md` records the official CardputerZero/CYW43439 2.4 GHz spec
  and the brcmfmac monitor-mode limit, with sources.

### Fixed

- Wi-Fi Spectrum no longer pretends the internal BCM43439 has 5 GHz or monitor
  mode. 5 GHz and monitor capture require a compatible USB adapter.
- The AP list now explains why multiple APs can share one channel bar.

### Tests

- Added PHY band parsing, monitor-snapshot conversion, adapter-band selection,
  hop-dwell and AP-list tests.

## 0.29.0 — 2026-12-04

### Added

- **System → Loot** is now an on-device browser for `/var/lib/cinder/loot`.
  It lists captures, handshakes, PCAPs, portal captures, Recon exports, Ducky
  transcripts, payload artifacts and KTOX loot, newest first.
- Text files open directly; binary files show a bounded hex dump. Nothing is
  executed or uploaded.
- **D** deletes a file after confirmation. Deletion is restricted to the loot
  tree; the root and symlinks are refused.
- **P** shows the loot path, file count, total size and policy.
- `docs/loot.md` documents browsing, previews, deletion and the existing web UI
  ZIP export.

### Tests

- Added loot scoping/summary, text/binary preview, outside-path/symlink
  refusal, guarded delete, loot screen and System-entry tests.

## 0.28.0 — 2026-12-04

### Added

- **Wi-Fi Spectrum now uses real airtime and noise**, not just AP counts:
  `iw survey dump` provides per-channel busy %, active time and noise floor.
- **BSS Load and channel width** are parsed from AP beacons: station count,
  channel utilization (0–255) and 20/40/80/160 MHz width.
- **Best-channel recommendation** for 2.4 GHz uses only the non-overlapping
  1/6/11 candidates and accounts for adjacent-channel overlap. 5 GHz scores
  every channel.
- **Interference and congestion flags**: high airtime with no AP is labelled
  interference; high airtime with APs is labelled congested.
- **Channel/AP detail** with **L** or **Enter**: per-channel APs, strongest
  dBm, noise, busy %, BSS Load, clients, width, security mix and top APs.
- **CSV + JSON export** now includes busy/noise columns and the full channel,
  AP, best-channel and security metadata.
- Cached opening now includes a passive survey snapshot, so airtime/noise
  appear immediately without transmitting.

### Changed

- Waterfall colour blends AP signal with real airtime, so weak APs on busy
  channels are visible.
- The footer shows noise, busy %, best channel and interference/congestion.
- Survey counters refresh every few seconds during a live scan.

### Notes

- `iw survey dump` is driver-dependent. If it is unavailable, the screen falls
  back to signal-only data and says so.
- BSS Load is optional in beacons; APs that omit it show 0%.
- This is still channel occupancy/airtime, not a raw FFT. A true spectrum needs
  an RTL-SDR dongle.

### Tests

- Added survey/busy/noise merge, BSS Load, width, best-channel, interference,
  detail rendering and CSV+JSON export tests.

## 0.27.3 — 2026-12-04

### Changed

- **Wi-Fi Spectrum** is now clearly the Wi-Fi feature. It lives under
  **Field**, is named **Wi-Fi Spectrum**, and loads a cached Wi-Fi scan as soon
  as it opens so the channel waterfall appears without transmitting.
- Press **S** to start a live scan; **B** switches 2.4/5 GHz, **F** freezes and
  **E** exports CSV.
- Removed the **Logic** card from the main deck. It was a GPIO pin monitor, not
  a Wi-Fi tool, and it did not belong next to the field radios.
- Removed the synthetic demo trace. The logic monitor code is no longer exposed
  in the UI; GPIO keeps its read-only line/I2C inventory.

### Tests

- Added cached Wi-Fi preview coverage and updated the module/deck tests.

## 0.27.2 — 2026-12-04

### Fixed

- **Logic no longer needs a pin selection.** **Tools → Logic** opens in
  **Auto** mode, samples the readable input pins and traces the most active
  one.
- If no pin changes, or no readable pin exists, it shows a clearly labelled
  **DEMO** trace instead of a flat, confusing screen.
- **P** still opens the picker for a specific pin, **A** re-runs Auto after you
  connect a signal, and **D** switches to the demo.
- Auto detection is read-only and samples for well under a second.

### Tests

- Added most-active, quiet-pin and no-readable-pin auto-detection tests.

## 0.27.1 — 2026-12-04

### Fixed

- **Logic monitor no longer asks for a chip and line.** Cinder discovers the
  GPIO pins with `gpioinfo` and shows a list of unused input pins.
- Lines already claimed by the display, keyboard, IR or another driver are
  filtered out, and the picker explains when no readable pins are available.
- Added a synthetic **Demo trace** so the screen can be tried without wiring
  anything.
- Starting a pin now reads it once first. If it fails, the screen shows the
  real error and offers **P** (pick another pin) or **D** (demo), instead of a
  blank trace.
- The main entry is **Tools → Logic**; **Tools → GPIO → Pin monitor** is the
  same picker.

### Tests

- Added libgpiod v1/v2 `gpioinfo` parsing, demo-screen and pin-picker tests.

## 0.27.0 — 2026-12-04

### Added

- **Spectrum** under **Field** with a live Wi-Fi channel waterfall for 2.4 GHz
  and 5 GHz. It shows channel occupancy, the strongest AP, the peak channel,
  the quietest channel and AP counts.
- Optional **RTL-SDR** source through `rtl_power`, with FM, airband, 433, 868,
  915 and 2.4 GHz presets and CSV export. Receive-only.
- **GPIO → Logic monitor**: a read-only live trace of one GPIO line with
  transitions, estimated frequency, duty cycle and sample count.
- **GPIO → I2C devices**: a named inventory for common addresses on bus 1.
- `docs/spectrum.md`, `docs/gpio-analyzer.md` and screenshots.

### Notes

- The built-in BCM43439 is not an SDR. The Wi-Fi view is channel occupancy,
  not a raw FFT. A true spectrum needs an RTL-SDR dongle.
- The GPIO monitor polls `gpioget` at roughly 30 Hz. It is not a UART/SPI
  decoder, and GPIO writes remain disabled by design.

### Tests

- Added spectrum aggregation, RTL-SDR parsing, session/export, waterfall
  rendering, GPIO edge/frequency, I2C parsing and screen tests.

## 0.26.2 — 2026-12-04

### Changed

- **Discord updates are now posted by GitHub**, not by the local release
  script. `.github/workflows/discord-update.yml` runs on every push to
  `master`, on a published GitHub release and on manual dispatch.
- `tools/notify_github.py` builds the push/release message from the GitHub
  event: commit messages, changed files, branch, version, release notes and
  the compare URL.
- `tools/publish-ota.sh` no longer posts directly, so publishing a release
  does not double-post.
- The notifier skips cleanly when the repository secret is not configured.

### Security

- The webhook lives only in the GitHub Actions secret `DISCORD_WEBHOOK`. It is
  not in the repository, workflow file or OTA source tarball, and it is not
  printed in workflow logs.

### Tests

- Added push/release payload tests, commit de-duplication, missing-secret skip
  and dry-run coverage.

## 0.26.1 — 2026-12-04

### Added

- **Discord release notifications** after a new OTA release is published.
  `tools/publish-ota.sh` posts the version, changelog summary, artifact name,
  SHA-256 and feed URL.
- `tools/notify_release.py` supports `--dry-run` and `--test`.
- Release notes are read from the matching `CHANGELOG.md` section.
- `docs/release-notifications.md`.

### Security

- The webhook is read from `CINDER_DISCORD_WEBHOOK` or an ignored local file
  (`secrets/discord-webhook`, `~/.config/cinder/discord-webhook`,
  `/var/lib/cinder/discord-webhook`). It is never committed or included in the
  OTA tarball.
- Notification failures do not block or roll back a published release.

## 0.26.0 — 2026-12-03

### Added

- **Remote shell (callback)** payload under **Payloads → Network**. It opens
  an interactive PTY shell back to an operator-controlled listener.
- Args: listener host, listener port and `bash`/`sh`.
- The payload requires the normal active confirmation and checks the callback
  host against Cinder's scope allowlist before connecting.
- 300-second limit, cancellation cleanup, dry-run support and an explicit
  “authorized callback” log line.
- `docs/remote-shell.md` with listener, scope, firewall and safety steps.

### Security

- No persistence, hidden accounts, bind listener or obfuscation.
- Runs as the payload user (`kali`), not root.
- Active confirmation and scope checks are required before any connection.

## 0.25.3 — 2026-12-03

### Fixed

- Restored the **Apps** filter. System-installed desktop apps no longer flood
  the Apps list when APPLaunch apps exist.
- Device-native system apps — **Planes Overhead** and **RaspyJack** — stay
  visible through a small allowlist, so Planes is still discoverable and the
  direct tile keeps working.
- Added a regression test that a generic system app (Calculator) stays out of
  Apps while Planes remains listed.

## 0.25.2 — 2026-12-03

### Fixed

- Native apps launched as `kali` now keep the user's supplementary groups
  (video/input/etc.) instead of clearing them. Hardware apps such as Planes
  Overhead can now open the framebuffer and input devices when those groups
  grant access.
- Capture every native app's stdout/stderr to
  `/var/log/cinder/apps.log`, with the command, working directory and exit code.
- If a native app exits non-zero, Cinder opens a **failure screen** with the
  exit code, command and last output instead of only saying “exited”.
- Desktop entries now honour `Path=` as the app working directory. **Apps →
  Planes Overhead → Launch log** shows the last launch output.
- The Kali terminal also preserves the kali user's supplementary groups.

## 0.25.1 — 2026-12-03

### Fixed

- **Planes Overhead now opens.** Cinder’s app discovery dropped every
  system-installed `.desktop` entry whenever any APPLaunch app existed, which
  hid Planes if it was installed under `/usr/share/applications`.
- **Launch on device** is now enabled for system desktop entries too, not just
  APPLaunch entries. `Exec` field codes such as `%U` are stripped.
- The **Planes** home tile now launches Planes Overhead directly instead of
  opening a details screen first. If launch fails it falls back to details with
  a toast.
- When a native full-screen app exits, Cinder shows a **“<name> exited”**
  toast, making an immediate crash visible instead of looking like nothing
  happened.
- Added regression tests for system app discovery, direct Planes launch and the
  system-app launch action.

## 0.25.0 — 2026-12-03

### Added

- **Web SETTINGS menu** with Cardputer shell colour presets (Graphite, Olive,
  Teal, Blue, Violet, Crimson) and a hue slider. Saved per browser; only the
  shell is tinted, not the live screen.
- **EXPORT LOOT (.zip)** button and `/export/loot.zip`: session-gated ZIP of
  `/var/lib/cinder/loot` with a manifest, covering handshakes, PMKID captures,
  PCAPs, portal credentials and other loot.
- **Kali terminal page** at `/terminal` with a real PTY shell as `kali`,
  line-based input, Ctrl+C/D, Tab, Esc, arrow toolbar, clear and restart.
- Terminal API: `/api/terminal/start`, `/state`, `/input`, `/stop`.
- Settings and terminal screenshots plus docs.

### Security

- Loot export and terminal routes require the web session.
- The terminal runs as `kali`, not root, and is documented as equivalent to
  physical keyboard access.

## 0.24.1 — 2026-12-03

### Fixed

- **Normal keypad keys now send.** `tap()` assumed every key had a `kind`
  string and called `kind.startsWith(...)`. Normal letters, numbers and shell
  keys have no `kind`, so the handler threw before sending. Modifier/OK keys
  with a `kind` happened to work. Added `kind = kind || ''`.
- This fixes the printed Cardputer shell keys and the normal side-keypad keys.
- Added a page assertion so the guard cannot regress.

## 0.24.0 — 2026-12-03

### Changed

- The virtual Cardputer now uses the **real Cardputer Zero shell image**
  (`cp0-dark.png`) from the DarkCard UI, with the live 320×170 screen and
  transparent key hit areas overlaid at the exact printed positions.
- The side keypad remains for arrows, modifiers and the symbol/function layers.
- Restored the side `#keypad` container that the shell redesign had dropped;
  this also fixes the page script stopping before the shell keys rendered.
- Added `bs` as a backspace alias.

### Added

- `/device-shell.png` serves the shell artwork.
- Shell key overlay coordinates and hit areas match DarkCard’s
  `DEVICE_KEYS` layout.
- SYM/FN mapping for the printed shell keys.

## 0.23.1 — 2026-12-03

### Fixed

- **KTOX now closes on Ctrl+Q.** The app also accepts Ctrl+C and a double Esc
  (the first Esc is KTOX back). This prevents the device being left on the
  KTOX frame with Cinder paused.
- Closing kills the entire KTOX process group, not just the parent, so payload
  children cannot keep the session alive.
- If the KTOX process exits on its own, the app auto-closes back to Cinder after
  two seconds.
- An 8-second watchdog force-exits and SIGKILLs the KTOX group if cleanup
  stalls.
- Exit/cleanup events are written to `/tmp/ktox-app.log`, and a
  **Closing KTOX...** screen is shown immediately after Ctrl+Q.
- Cinder recognizes both `/dev/fb0` and `/dev/fb_lcd` when pausing for a
  fullscreen app, so the KTOX frame cannot be drawn over by a second owner.
- The first-run install offer starts on any key (the “no OK” screen).

## 0.23.0 — 2026-12-03

### Changed

- Rebuilt the virtual Cardputer page as a **Cardputer Zero device**: M5 badge,
  model plate, recessed glass screen, power button, screws, status LEDs,
  speaker grille and a deeper keycap keyboard.
- The screen is now a double-buffered `<canvas>` instead of a reloading
  `<img>`, so frames do not flicker or reflow.

### Fixed

- **UP/DN now work reliably.** Keypad activation is click-only again; the
  pointer drag threshold that could drop normal thumb taps is gone.
- Dialogs accept **UP/DN** as well as LEFT/RIGHT.
- Status polling no longer runs `hostname -I`/`ip` on every request; LAN
  addresses are cached for 20 seconds.
- The mirror redraws at ~10 fps while a browser is connected (instead of the
  device's 2 fps idle rate), and PNGs use fast compression.
- The browser polls status every 150 ms and keeps the previous frame on screen
  while the next one loads, removing stutter.
- The KTOX install offer accepts **any key** (the “no OK” first-run screen).

### Added

- Canvas frame-ordering guard so late frames cannot overwrite newer ones.
- Haptic tick on supported phones.
- Updated screenshot and web UI tests.

## 0.22.0 — 2026-12-03

### Changed

- KTOX is now a **standalone Apps app**, not a Cinder Settings or Tools page.
  It is opened and closed like RaspyJack; **Ctrl+Q** returns to Cinder.
- The Cinder Settings KTOX page and the placeholder Apps entry are gone.
- The KTOX app entry is created automatically at Cinder startup, so it is
  always available in **Apps**.

### Added

- First-launch installer inside the KTOX app: **OK** downloads and installs the
  suite, with a fullscreen progress bar, log tail, cancel and retry.
- The app installs KTOX's headless runtime, tokens, units and `/root/KTOx`,
  then starts KTOX's own menu.
- `cinder/ktox_app.py` now has an install state machine and in-app installer
  canvas; tests cover the panel and job.

### Fixed

- KTOX is no longer mistaken for a Cinder feature that replaces the console.
  Cinder pauses while the app runs and resumes when it exits.

## 0.21.0 — 2026-12-03

### Changed

- Removed the KTOX card from **Tools** and the placeholder KTOX entry from
  **Apps**. KTOX now appears in Apps only after it is actually installed.
- **Settings → KTOX suite** is the installer and manager entry point.

### Added

- Real KTOX installer: clones `KTOX_Pi`, copies the runtime to `/root/KTOx`,
  installs core apt/pip packages, creates WebUI tokens, writes headless
  `ktox-device`/`ktox-webui` units and adds the native Apps shortcut.
- The installer requires a typed `KTOX` confirmation, refuses while Cinder
  owns the radio, and never runs KTOX's full LCD/SSH/Nexmon/autologin install.
- The KTOX screen's primary action is now **Install KTOX** when missing.
- `Settings` shows installed/not-installed status for the KTOX suite.

### Fixed

- KTOX discovery no longer treats a bare git checkout as a complete install;
  the installer ensures `/root/KTOx` exists before reporting success.

## 0.20.0 — 2026-12-03

### Added

- **KTOX native app** (`cinder.ktox_app`) that runs KTOX's own 128×128 menu
  fullscreen on the Cardputer display, like an APPLaunch app.
- A tiny GPIO/LCD/rj_input shim lets KTOX's device loop run headless and feed
  `/dev/shm/ktox_last.jpg` frames.
- Cardputer keys map to KTOX's UP/DOWN/LEFT/RIGHT, OK, KEY1, KEY2 and KEY3
  buttons through KTOX's Unix input socket.
- **Tools → KTOX → Install Apps shortcut** writes `/usr/local/bin/ktox-app`
  and a `ktox.desktop` entry so KTOX appears in **Apps** and can be launched
  beside RaspyJack.
- The app shows a waiting/status panel, frame rate, input readiness and the
  KTOX install path; Ctrl+Q exits and Cinder redraws.
- `tests/test_ktox_app.py`, docs and build-image checks.

### Notes

- The native app is a menu/remote-control bridge. Text-heavy KTOX prompts and
  full payload output still belong in KTOX's WebUI or SSH.
- It requires root and KTOX installed separately; KTOX remains MIT-licensed and
  outside Cinder's radio arbiter.

## 0.19.0 — 2026-12-03

### Added

- **Tools → KTOX** app for the separate MIT-licensed
  [KTOX / KTOx_Pi](https://github.com/wickednull/KTOX_Pi) suite by wickednull.
- KTOX discovery under `/root/KTOx`, `/opt/KTOx`, `/root/KTOX_Pi`,
  `/opt/KTOX_Pi`, `/usr/local/share/KTOX_Pi`, `/home/kali/...` or `KTOX_HOME`.
- Start/stop KTOX's `ktox-device`, `ktox-webui`, `ktox`, `ktox-with-m5` and
  `ktox-sdr` units, with the KTOX WebUI URL and `.webui_token`.
- KTOX module catalogue, service/tool status, loot browser with text previews
  and install/safety screens.
- KTOX capability probe and a Home **Tools** card.
- `docs/ktox.md` and `tests/test_ktox.py`.

### Safety

- The KTOX app refuses to start while Cinder owns the radio lease.
- Starting the KTOX WebUI requires a typed `KTOX` confirmation plus the normal
  ACTIVE dialog.
- The app never starts a KTOX attack itself and warns that KTOX runs outside
  Cinder's radio arbiter.
- KTOX's WebUI is documented on port 8080 (Cinder is 8081, Wi-Fi Ops 8090).

## 0.18.1 — 2026-12-03

### Fixed

- Virtual keypad keys now activate reliably on phones. Pointer release sends
  the key, a normal click is kept as a fallback, and a drag/scroll started on a
  key is ignored instead of sending it.
- Removed `preventDefault()` from the keypad's pointer handlers, which could
  suppress the synthetic click on mobile browsers and made keys such as
  **UP** and **DN** appear dead.
- The password field is blurred after sign-in, and computer-keyboard input is
  gated on the sign-in overlay rather than on any focused input. Arrow keys and
  letters now work immediately after logging in.
- Added aliases for `Up`/`Down`/`Left`/`Right`, `Esc`, `Return`, `Spacebar` and
  `Del` so browser variants map to the same logical keys.
- Added a **last key** indicator under the keypad to confirm browser input
  reaches the device.
- Handled keys now mark the app dirty, so list moves and scrolling redraw
  immediately instead of waiting for the half-second idle frame.
- Added an end-to-end test that sends web `up`/`down` events through the real
  input queue and checks Home category and list selection changes.

## 0.18.0 — 2026-12-03

### Changed

- The virtual web UI no longer uses a random token in the URL. It now has a
  normal **password sign-in** with an `HttpOnly`, `SameSite=Strict` session
  cookie valid for 12 hours.
- The default password is **`admin`**. Change it under
  **Settings → Web UI password**; a custom password is stored as a salted
  PBKDF2-SHA256 hash, never plaintext. Entering `default` resets it to `admin`.
- Changing the password signs out every existing browser session.
- Login attempts are rate-limited: eight failures from one address in 60
  seconds lock that address out for 30 seconds.
- **Settings → Web UI address** now shows the password status and warns when
  the default password is still in use.
- The page URL is now just `http://<device-ip>:8081/`; no credential appears in
  the URL, history or referrer.
- `docs/webui.md`, README, install docs, tests and the screenshot now describe
  the password flow.

### Security

- The password is never logged or written to settings in plaintext.
- Sessions are held in memory and disappear when Cinder or the service
  restarts.
- Unauthenticated API and frame requests still return HTTP 401; locked-out
  login attempts return HTTP 429.

## 0.17.1 — 2026-12-03

### Fixed

- Cinder's virtual web UI now defaults to **8081**. The separate DarkCard
  package installs `darkcard-web.service` on **8080**, and opening that page
  showed the DarkCard launcher (including RaspyJack) instead of Cinder.
- LAN address discovery now asks `hostname -I` and `ip -4 addr` before a
  hostname lookup, so the URL shown for a phone is reachable even when the
  hostname only resolves to `127.0.1.1`.
- A bare LAN URL now serves the Cardputer shell with an access-token prompt
  instead of a plain error page; the token can be pasted and is remembered by
  that browser.
- The page reports the actual/fallback port, mirror attachment, frame sequence
  and frame age. It shows `waiting for the first Cinder frame` or `mirror
  stalled` instead of a silent black screen.
- **Settings → Web UI address** now warns about the 8080/DarkCard conflict, a
  missing LAN address, a detached mirror, no frames yet or a stalled frame.
- Added a "Port conflicts" section to `docs/webui.md`.

## 0.17.0 — 2026-12-03

### Added

- **Virtual Cardputer web UI** (`Settings → Virtual web UI`) that mirrors the
  live 320×170 device Canvas in a browser and injects browser key events into
  the running Cinder session.
- A full on-screen keypad with modifier latching, symbol and function layers,
  arrow/escape/tab keys and a computer-keyboard path.
- Token-gated HTTP routes for the page, PNG frames, status, key injection and a
  panic-stop action.
- `--webui`, `--webui-port` and `--webui-host` CLI options.
- **Web UI autostart**, port and address controls in Settings.
- `docs/webui.md`, tests and a release screenshot of the virtual page.

### Changed

- `Display.present()` now notifies registered frame mirrors without affecting
  the panel path.
- `InputManager.poll()` can drain virtual key sources alongside evdev, so web
  and physical keyboards share the same screen stack.
- Settings now persists `webui_autostart` and `webui_port`.

### Fixed

- `tools/smoke_flow.py` uses the category carousel selector instead of
  assuming Payloads is the fourth card.

### Security

- The web UI requires a random per-run token for every route, refuses
  `Ctrl+Q`, caps POST bodies and sends `Referrer-Policy: no-referrer`,
  `X-Content-Type-Options: nosniff` and a restrictive CSP.
- The token is documented as equivalent to physical access; the service binds
  the LAN but is intended for trusted networks.

## 0.16.0 — 2026-12-03

### Added

- **Wi-Fi Ops hub** under **Wi-Fi → Wi-Fi Ops** with Pineapple-style workflows.
- **PineAP SSID pool/responder**: import probed SSIDs or add them manually,
  then advertise the pool as an open multi-BSSID AP with optional NAT, MAC
  allow/deny filters, max clients and client isolation.
- **Cracking queue**: discover handshake/PMKID/PCAP loot, choose a local
  wordlist, and run aircrack-ng or hashcat. Recovered keys are saved locally.
- **WPS tools**: wash survey plus automatic PixieDust → PIN attempts through
  reaver, with bully fallback, lockout/rate-limit detection and loot.
- **EAP capture**: hostapd-mana WPA-Enterprise capture on an AP-capable adapter,
  capability-gated.
- **Attack chain**: guided target → deauth/PMKID/handshake → Evil Portal
  workflow with the existing confirmations.
- **PCAP recording and channel activity** in Recon, including per-channel frame
  and AP counts and PCAPs under `loot/pcap`.
- **Token-gated Wi-Fi Ops web dashboard** on port 8090 with live Recon state and
  local loot downloads.
- **Kismet capture** wrapper for a separate monitor-mode engine.
- **Rogue AP NAT and filters** exposed through Evil Portal options and Wi-Fi
  Ops, backed by a shared IPv4 forwarding/iptables and hostapd filter module.
- `docs/wifiops.md` and a Wi-Fi Ops screenshot.

### Changed

- Attack Lab WPS now uses the automatic PixieDust/PIN helper.
- Evil Portal gains NAT, MAC allow/deny, max clients and client isolation.
- The default wordlist directory is `/var/lib/cinder/wordlists`.

## 0.15.3 — 2026-12-03

### Fixed

- **Managed Recon could use the weaker internal radio even with a USB adapter
  plugged in**: managed interface selection now prefers a spare USB /
  monitor-capable adapter, then a monitor-capable managed interface, then the
  default route.
- Managed scans now merge `iw` results with NetworkManager results when `iw`
  returns fewer than eight APs, improving coverage on adapters/drivers with
  small scan result sets.
- A failed monitor start or self-test now restores the monitor adapter to
  managed mode before the fallback scan, so the same adapter can be used
  instead of dropping to the internal radio.
- Managed scan interval is five seconds instead of seven.

### Changed

- Adapter / status shows managed scan count and the number of APs returned by
  the last scan.

## 0.15.2 — 2026-12-03

### Fixed

- **Adapter not recognised as present**: monitor candidates now use `iw`/phy
  capability as well as sysfs, so USB adapters with non-`wlan` names are
  recognised. The status note now lists each adapter with driver and whether
  it advertises monitor mode.
- `monitor False` is now clearly reported as “adapter present but monitor
  off” when a usable adapter is detected, rather than “no adapter”.

### Added

- **Recon → Settings → Prepare monitor** explicitly enables monitor mode,
  holds the radio lease while doing it, and logs the exact `airmon-ng` result.
- Adapter / status now lists every wireless interface with
  driver/USB/monitor/AP/default flags and the `lsusb` inventory.

## 0.15.1 — 2026-12-03

### Fixed

- **Monitor-mode Recon produced no APs**: monitor interfaces are now detected
  through `iw dev` as well as sysfs, brought up explicitly, and set to a
  starting channel. The capture path counts raw frames and parse failures,
  logs socket errors, and falls back to the managed AP scan if a monitor
  interface starts but produces no usable 802.11 frames.
- Monitor adapter cleanup now stops `airmon-ng` before deleting any leftover
  monitor VIF and brings the base interface back up.

### Changed

- Recon's empty state now distinguishes “no frames received”, “frames received
  but parse failed”, and “managed scan still running”.
- Adapter / status shows raw-frame and parse-failure counters.

## 0.15.0 — 2026-12-03

### Added

- **Recon managed fallback**: when no monitor-capable adapter is present,
  Recon now uses the internal brcmfmac Wi-Fi chip in managed mode via
  `iw scan`, with a NetworkManager scan fallback. It detects access points and
  keeps the same AP table, graph, export and detail screens. Clients and probe
  requests still require a monitor adapter.
- Managed scan failures are logged and surfaced in the Recon status screen;
  the AP list header shows the active mode.

### Changed

- Recon start now prefers monitor capture but automatically falls back to the
  managed AP scan. The confirmation explains that the managed fallback sends
  scan probes.
- The Recon status line shows the selected mode and interface, and the default
  graph metric switches to access points in managed mode.
- README, compatibility and testing docs cover the managed fallback.

## 0.14.0 — 2026-12-03

### Added

- **Pager-style theme engine**: themes are folders with `theme.json`,
  `components/*.json` and `assets/*`. The manifest registers the dashboard,
  status bar and named templates, and holds the named RGB palette.
- **Settings → Theme** picker with live apply/rescan. Built-in
  **Cinder Default** and **Pager Amber** themes; user themes load from
  `/var/lib/cinder/themes/`.
- JSON **layers** support text, image, variable, `rect` and `line`; images can
  be recoloured through the palette; variables use string, toggle, radio and
  signal templates.
- The status bar is now a theme component with state-specific items for
  battery, RF, TX and the Sym indicator.
- The home dashboard background and carousel geometry/typography are read from
  the dashboard component; the module data and carousel behaviour stay native.
- `docs/themes.md` documents the Cinder adaptation and differences from the
  Pager format.

### Changed

- The global Cinder palette is applied from the selected theme, so every
  existing screen picks up theme colours immediately.
- The canvas and widget helpers now resolve palette defaults at draw time.
- Added theme screenshots and theme build-image verification.

## 0.13.0 — 2026-12-03

### Changed

- **Category carousel**: the home deck is grouped into **Field**, **Network**,
  **Tools** and **System**. Left/right picks a card inside the current
  category; up/down switches category. The header shows the category name and
  position in a category colour, card accents match the category, and the
  indicator only spans the current 4–6 card deck.
- Search results now show the module category.
- Updated the home screenshots and the control documentation.

## 0.12.0 — 2026-12-03

### Changed

- **Home carousel**: the crowded 4×5 module grid is now a cover-flow carousel
  with one large selected card, peeking previous/next cards, a segmented
  position strip and a page counter. Left/right slides one card with an
  animation; up/down jumps four cards and lands immediately. The top bar keeps
  battery, RF and clock, while the compact header keeps the scope state.
- Updated the home screenshots and the module-grid wording in the docs.

## 0.11.0 — 2026-12-03

### Added

- **Evil Portal** in the **Wi-Fi** module, a clean-room behavioural clone of
  the Evil Portal workflow from Bruce firmware. It starts an open
  `hostapd`/`dnsmasq` AP, serves a built-in or custom captive page, answers the
  common captive-portal probes, and captures submitted form fields to
  `/var/lib/cinder/loot/evilportal`. Supports first-line `<!-- AP="..." -->`
  SSIDs, cached evil-twin SSID/channel mirroring, optional deauth from a second
  monitor adapter, optional WPA password verification on a spare managed
  interface, password display modes, and token-gated `/creds`, `/ssid` and
  `/clear` endpoints. Five original MIT templates ship under
  `assets/portals/en/`. An optional `assets/portals/bruce/` folder carries
  verbatim upstream Bruce templates under AGPL-3.0, with the upstream licence,
  commit, SHA-256 list and a separate `NOTICE.md`; the CINDER engine and
  original templates remain MIT. Delete the `bruce/` folder for an AGPL-free
  build.

### Changed

- Panic-stop cleanup now removes the additional Evil Portal gateway addresses
  (`172.0.0.1/24`, `192.168.4.1/24`) as well as `10.0.0.1/24`.
- The Wi-Fi menu and Attack Lab both link to the new portal; the existing
  rogue AP landing page remains visit-only.

## 0.10.0 — 2026-12-03

Reliability pass for RF Ops and the Attack Lab.

### Added

- **RF survey phone UI**: local HTTPS page on port 8444 with a live
  canvas heatmap, phone GPS page, CSV/GeoJSON downloads and a QR code in the
  survey screen. Works when gpsd has no fix.
- **Panic stop**: `Ctrl+X`, **System → Stop all radio**, and a
  `panic-stop` service hook cancel jobs, stop sessions, kill the rogue AP,
  remove `10.0.0.1`/iptables redirects and restore monitor interfaces.
- **Radio arbiter**: one monitor lease shared by Recon, SCALPEL and the
  Attack Lab; BLE scans use a separate lease. The default-route interface is
  refused for monitor/AP work.
- **Radio adapters** picker in Wi-Fi. It shows USB/driver/monitor/AP/default
  roles and stores a preferred monitor adapter.
- **Attack Lab target selection** now merges live Recon APs with the cached
  scan list, includes client counts, and enables deauth for open targets while
  keeping PMKID/handshake/WPS to WPA targets.
- **Persistent BLE tracker history**: state and sightings are saved under
  `trackers/`; devices can be marked known so they stop raising alerts.

### Verified on the device

- Survey HTTPS map and phone GPS returned 200; a 12-sample survey received 12
  phone GPS fixes and served `/samples.json`.
- Radio picker selected USB `wlan0` (`rtl88XXau`) and refused the internal
  default-route `wlan1`.
- Panic stop released the survey web server, stopped threads and cleared the
  radio lease.
- BLE state and `sightings.jsonl` survived a monitor restart; a known Find My
  device stopped being flagged.

## 0.9.1 — 2026-12-03

Wi-Fi module placement.

### Changed

- Moved **Wi-Fi Attack Lab** from RF Ops into the **Wi-Fi** module, next to
  live scan, target payloads and SCALPEL.
- RF Ops now contains **BLE Trackers** and **RF Survey** only.
- Updated breadcrumbs, help text and docs to match.

## 0.9.0 — 2026-12-03

RF Ops: BLE trackers, GPS RF survey and the Wi-Fi Attack Lab.

### Added

- **RF Ops** home module with three field tools.
- **BLE Tracker Detector**: runs `btmon -M` alongside `btmgmt find`, parses
  LE advertising payloads, and classifies Apple Find My, Tile, Samsung
  SmartTag and Chipolo patterns. Keeps a local sighting history and marks a
  tracker `FOLLOWING` when it is seen repeatedly nearby.
- **RF Survey**: GPS-tagged Wi-Fi, BLE and LoRa RSSI with live sample counts,
  source/unique-device totals, channel occupancy, an offline heatmap, and
  CSV/GeoJSON export under `/var/lib/cinder/rfsurvey`.
- **Wi-Fi Attack Lab**, with target-specific and typed-confirmation actions:
  - Phase 1: rate-limited deauth burst, PMKID capture with
    `hcxdumptool`/`hcxpcapngtool`, and handshake capture/export.
  - Phase 2: open rogue AP with `hostapd`/`dnsmasq` and a landing portal that
    logs visits only, not credentials.
  - Phase 3: Scapy beacon flood, `wash` WPS scan and `reaver` WPS attack.
- All captures and logs stay local under `/var/lib/cinder/loot`.

### Verified on the device

- USB Realtek 8812AU/8821AU adapter appears as `wlan0` and creates a monitor
  interface; the internal brcmfmac radio remains `wlan1`.
- BLE scan parsed 9-11 advertisements per pass and found Find My patterns.
- Deauth frame send, PMKID capture, beacon flood, rogue AP portal (`HTTP 200`),
  WPS scan and monitor cleanup were exercised with a self-test target.
- LoRa/APRS still reports the missing cap at I2C `0x43`.

## 0.8.1 — 2026-12-03

LoRa status polish.

### Changed

- The LoRa start row now says `cap missing` instead of truncating the full
  I2C `0x43` diagnostic; the full reason remains on the hardware-check and
  diagnostics screens.

## 0.8.0 — 2026-12-03

LoRa / APRS and the universal IR remote.

### Added

- **LoRa / APRS** module for the Cap LoRa-1262. Direct SX1262 control over
  `/dev/spidev0.1`, GPIO 22/23/26 and the PI4IOE5V6408 antenna switch at I2C
  `0x43`; no LVGL app or Meshtastic daemon is needed.
- Regional 868-923 MHz profiles for US, ANZ, EU 868, Russia, Brazil, Japan,
  Korea, Taiwan, Singapore, Malaysia, the Philippines and Thailand.
- CINDER LoRa text messages (`CINDER|source|text`) with broadcast and direct
  callsign destinations, an inbox, RSSI/SNR and TX/RX counters.
- APRS AX.25 UI-frame encoder/decoder and position beacons using the GPS fix
  from gpsd or the Recon phone-GPS page. Manual beacons and an automatic
  beacon interval are both confirmed before the first transmission.
- **Infrared → Universal remote**. A bundled irdb-derived database with 58 TV
  brands and NEC/NECx, Sony SIRC, RC5 and JVC codes.
- Direct raw IR send on `/dev/lirc0` (`gpio-ir-tx`) with carrier and 50% duty
  cycle control. lircd and a loaded remote database are no longer required.
- Brand search, key list, remote info, database/status screens and the existing
  passive `mode2` receive path.

### Notes

- The Cap LoRa-1262 antenna switch was not detected at I2C `0x43` during the
  hardware verification run. The LoRa screen reports that honestly and keeps
  transmit disabled until the cap answers; reseat the cap and check EXT 5 V.
- IR key transmission was exercised on `/dev/lirc0`; the receiver saw the
  carrier on `/dev/lirc1`. A specific television was not available for an
  end-to-end key test.

## 0.7.2 — 2026-12-03

Boot splash preview.

### Added

- **System → Preview boot screen** runs the ARASAKA rain splash on demand.
  CINDER suspends its drawing while it plays and resumes after it exits.

## 0.7.1 — 2026-12-03

ARASAKA boot screen.

### Added

- Animated 320×170 boot splash before CINDER starts: dark corporate grid,
  sharp red rain, expanding ground ripples at impact, scanline sweep,
  ARASAKA crest/title, boot progress and a CINDER footer.
- `cinder-boot.service` runs the splash once at boot and clears to black before
  CINDER takes the framebuffer.
- `bin/boot-splash --snapshot DIR --frames N` renders frames for preview.

## 0.7.0 — 2026-12-03

WiGLE wardriving in Recon.

### Added

- **Recon → WiGLE wardrive** (or `w` from Recon). Records every observed AP
  as WiGLE CSV v1.6 with BSSID, SSID, auth mode, UTC timestamp, channel,
  frequency, RSSI and GPS latitude/longitude/altitude/accuracy.
- GPS sources: gpsd (Cap LoRa-1262 GPS on `/dev/serial0`) or a phone browser
  posting geolocation to CINDER.
- Local HTTPS wardrive web UI: WiGLE API name/token + donate flag, upload
  button, latest-file status and phone GPS page with a manual lat/lon fallback.
- **Upload latest** sends the CSV to `api.wigle.net/api/v2/file/upload` with
  the saved API key, only after explicit confirmation.
- Credentials are stored locally in `wardrive/wigle.json` mode 0600; no keys
  are logged.
- Phone GPS QR and keys-UI QR screens.

## 0.6.48 — 2026-12-03

Recon failure reason.

### Fixed

- When live recon fails to start, the toast now shows the real reason (for
  example `no USB monitor adapter detected; reseat the AWUS036ACS`) instead of
  only "recon failed to start".

## 0.6.47 — 2026-12-03

Recon monitor fallback.

### Fixed

- If `airmon-ng` does not create a monitor interface, Recon now tries
  `iw dev <usb> interface add <name> type monitor` directly. This avoids
  NetworkManager/wpa_supplicant management interference.
- Monitor teardown tries `iw dev <mon> del` before `airmon-ng stop`, so a
  directly-created VIF is removed and the base USB interface is brought back
  up.

## 0.6.46 — 2026-12-03

Recon adapter detection fix.

### Fixed

- Recon no longer assumes the internal radio is `wlan0`. The USB adapter and
  the brcmfmac radio can swap names across boots. Monitor creation now finds
  USB-backed `wlanN` interfaces from sysfs and uses the correct one for
  `airmon-ng`.
- The no-adapter message now names the detected interfaces and asks to reseat
  the AWUS036ACS instead of blaming a hardcoded `wlan0`.

## 0.6.45 — 2026-12-03

Framebuffer ownership guard.

### Fixed

- CINDER now checks `/proc` once a second for a native app (Planes Overhead,
  RaspyJack or another APPLaunch binary) that owns `/dev/fb0`. While such an
  app runs, CINDER stops drawing and reading input, so the app gets a stable
  panel; CINDER resumes when the app exits. This also covers apps launched
  from ZeroDesk, including static binaries that ignore `LD_PRELOAD`.

## 0.6.44 — 2026-12-03

Planes Overhead and native app launch.

### Fixed

- Planes Overhead is a static binary, so ZeroDesk's `LD_PRELOAD` virtual
  framebuffer cannot intercept it. It was writing directly to `/dev/fb0` and
  fighting CINDER. Added a **Planes** home module and **Apps → Launch on
  device**, which suspends CINDER's drawing and input loop, hands the panel to
  the app, then resumes CINDER when the app exits.
- Added a direct Planes tile when the app is installed.

## 0.6.43 — 2026-12-03

RaspyJack guard path-unit fix.

### Fixed

- The RaspyJack guard now uses `PathChanged` only, with the start limit
  disabled. The previous `PathExists` + `PathChanged` combination retriggered
  continuously and hit systemd's start limit on the device.

## 0.6.42 — 2026-12-03

RaspyJack launcher guard.

### Fixed

- Added `cinder-raspyjack-guard.path`/`.service`. When RaspyJack is installed
  or updated, the launcher is patched automatically to preserve ZeroDesk's
  virtual framebuffer variables through `sudo`, so it no longer draws over
  CINDER. **Store → Stop app screen flicker** remains as a manual recovery.

## 0.6.41 — 2026-12-03

RaspyJack framebuffer fix.

### Fixed

- RaspyJack launched from ZeroDesk Apps dropped ZeroDesk's `LD_PRELOAD` and
  `ZD_VFB` when its launcher called `sudo`, so two RaspyJack windows drew
  directly on `/dev/fb0` over CINDER and made the screen blink between the two.
- CINDER now patches the RaspyJack launcher to pass the virtual framebuffer,
  keyboard and pointer variables through `sudo`. **Store → Stop app screen
  flicker** kills any stray RaspyJack window; the RaspyJack device/WebUI/Caddy
  services are left running.
- Verified `/dev/fb0` is held only by CINDER after closing the app windows.

## 0.6.40 — 2026-12-03

Store install lock handling.

### Fixed

- RaspyJack's first-boot provisioning runs apt and holds the dpkg lock for
  several minutes. Store installs and repair now detect this:
  - `/etc/apt/apt.conf.d/99-cinder-lock` sets `DPkg::Lock::Timeout "600"` so
    Store apt installs wait for the provisioning job instead of failing.
  - Repair waits for the background install to finish before running.
  - Store shows **Background installs**, and refuses to stop provisioning while
    apt/dpkg is mid-install so the package database is not corrupted.
- Installer failures from interrupted RaspyJack configuration can be recovered
  with **Store → Repair package state**.

## 0.6.39 — 2026-12-03

RaspyJack Store recovery.

### Fixed

- RaspyJack installs could stop with `nmap`/`zenmap` half-configured after an
  interrupted Store run. Added **Store → Repair package state**, which runs
  `dpkg --configure -a` and `apt-get -f install -y`.
- Verified RaspyJack 0.1.4 is installed, with the device server on 8765, WebUI
  on 8080, Caddy on 443, and the APPLaunch entry present.

## 0.6.38 — 2026-12-02

Store install permissions, Apps and Store modules.

### Fixed

- ZeroDesk Store installs failed with `mkdir /home/kali/.cache/zerodesk:
  permission denied` because the base image left `/home/kali/.cache` owned by
  root. CINDER now repairs the cache ownership when opening ZeroDesk or Store,
  before an install, and in the first-boot cleanup. Install verified with the
  Store package `2048`.

### Added

- **Apps** home module: installed launcher apps, categories, source, desktop
  file and executable details, plus an **Open in ZeroDesk** action.
- **Store** home module: Store address, one-time sign-in QR, installed apps,
  fix-permissions action, ZeroDesk service state and install explanation.
- Home grid now uses 5 rows for 17 modules.

## 0.6.37 — 2026-12-02

ZeroDesk sign-in QR.

### Added

- The ZeroDesk module now shows a real one-time sign-in QR code for
  `http://<device-ip>/q/<key>`, generated in the same format the ZeroDesk
  device screen uses. Scanning it with a phone signs that browser in once.
- `r` regenerates the QR; it renews automatically after three minutes or after
  the previous code is used.
- The module keeps the left-side service/address/action panel and uses the
  right side for the QR.

## 0.6.36 — 2026-12-02

Remove DarkCard-era firmware from the device and image.

### Fixed

- `darkcard-tools` is purged, its launcher entries, images, boot unit and user
  units are removed, and the old M5 APPLaunch user service is masked so it
  cannot draw over the CINDER framebuffer.
- `/etc/issue` and `/etc/motd` now identify CINDER instead of DarkCard.
- Old `root@darkcard` SSH public-key comments and the stale `mode2.log` cache
  are cleaned.
- The image now carries a one-shot `cinder-clean.service` that performs the
  same cleanup before CINDER starts on first boot.

## 0.6.35 — 2026-12-02

ZeroDesk in the SD image.

### Added

- The image now carries the ZeroDesk 0.4.3 CP0 package under
  `/opt/cinder/assets/zerodesk/` and a first-boot
  `cinder-zerodesk-install.service`. It installs the package, enables
  `zerodesk-cp0.service`, and leaves a marker so it only runs once.
- The CINDER ZeroDesk module remains the status/start/stop/log/update path.

## 0.6.34 — 2026-12-02

ZeroDesk module and Recon polish.

### Added

- **ZeroDesk** home module for the `zerodesk-cp0` browser desktop: service
  status, local address, start/stop/restart, journal, install/update from the
  latest GitHub release, and `http://zerodesk.local` guidance.
- ZeroDesk 0.4.3 installed on the test device; serves HTTP on ports 80 and
  8686 and starts with the system.

### Changed

- Recon graph gains a dark grid texture, page-summary pill, selected-row accent
  bars, larger graph and clearer `-45s`/`NOW` separation.
- Home grid now includes ZeroDesk.

## 0.6.33 — 2026-12-02

Pager-style Recon visuals.

### Changed

- Recon now opens on a full-width traffic graph, matching the Pager layout:
  green/blue bars, red CPU trace, y-axis scale, `-45s` / `NOW` markers, large
  metric title and total/average line.
- Left/right cycles Packets/s, APs, Clients and Probes/s.
- Live device rows sit under the graph with signal bars, SSID, BSSID, RSSI,
  channel and security; AP list uses the Pager's two-line rows and
  `1/N` summary with a LIVE/HOLD refresh icon.
- AP and client detail screens now use the Pager's split layout: left data
  panel with signal/encryption/frequency/channel/packets/clients, vertical
  divider, right action menu.
- Added a Recon settings menu for start/stop, bands, cached APs, lists, export
  and adapter status.

## 0.6.32 — 2026-12-02

Recon cached-AP fix.

### Fixed

- `cached_networks()` now parses nmcli terse output with escaped colons
  (`Cafe\:Guest`, `6c\:4b\:...`). Recon's cached AP snapshot previously kept
  the backslashes in SSIDs and BSSIDs.

## 0.6.31 — 2026-12-02

Pager-style Recon module.

### Added

- **Recon** home module with passive monitor capture and an AP-only cached
  fallback.
- Radiotap + 802.11 parser for beacons, probe responses, probe requests,
  association frames and data frames.
- AP table (SSID/BSSID/vendor/channel/signal/security/frame counts/clients),
  client table (MAC/vendor/randomized/signal/AP/probes), probe-SSID table,
  hidden-AP decloaking and client-to-AP mapping.
- 2.4/5 GHz channel hopping with optional DFS, live packets-per-second graph,
  JSON export, and target actions from an AP detail screen.
- `Start live recon` creates a monitor interface with `airmon-ng` when a USB
  adapter is present and restores it on stop. `Cached AP snapshot` works
  without a monitor adapter.

## 0.6.30 — 2026-12-02

SHARD port as a separate GPLv3 payload.

### Added

- **SHARD 1.0.0** — 802.11 A-MSDU fragment injection test (CVE-2020-24588).
  Select an AP BSSID, client MAC and channel; send one `amsdu`, `dns` or
  `icmp` canary and optionally verify with tcpdump. Monitor auto-detect and
  `airmon-ng` setup work the same way as FTKRACK.
- Fixed SHARD's `interface_exists()` check, which compared every interface to
  `ARPHRD_ETHER` and would have rejected a radiotap monitor interface.

### Licensing

- SHARD is kept as a **separate GPLv3 payload** with its upstream `LICENSE`
  and a `NOTICE.md`. CINDER remains MIT and launches SHARD as a payload
  subprocess. This avoids relicensing either project.

## 0.6.29 — 2026-12-02

FTKRACK port and monitor-adapter support.

### Added

- **FTKRACK 1.0.0** — 802.11r Fast Transition key-reinstallation test.
  Captures one valid FT reassociation request, replays it verbatim, and reports
  `CONFIRMED` only from an AP response plus CCMP PN reuse or regression.
  `iface=auto` finds a monitor interface or creates one with `airmon-ng` from a
  non-`wlan0` USB adapter, then restores it.
- Documented the Alfa AWUS036ACS (RTL8811AU) and the `rtl88XXau` driver already
  present in the image.

### Notes

- The internal BCM43439 `wlan0` cannot monitor or inject.
- SHARD is not included: its engine is GPLv3 while CINDER is MIT. Relicense it
  to MIT or explicitly move the combined distribution to GPLv3 before porting.

## 0.6.28 — 2026-12-02

MIRRORCAST and PWRLVL9000 ports.

### Added

- **MIRRORCAST 1.0.0** — mDNS/SSDP cast and print discovery, bait
  display/printer honeypot, and castjack for Chromecast, AirPlay, DIAL and
  DLNA. UPnP description fetches run in parallel so busy-LAN scans finish in
  seconds.
- **PWRLVL9000 1.0.0** — browser pentest console on port 9000. The CINDER port
  adds a per-run token for API/SSE calls, `lan`/`local` binding, and disables
  the upstream unauthenticated root shell unless `allow_shell=yes` is chosen.
- Payload groups now include both tools: MIRRORCAST under IoT/Devices and
  PWRLVL9000 under Wireless.

## 0.6.27 — 2026-12-02

IoTJACK memory fit.

### Fixed

- IoTJACK's scan pool reserved 96 full-size thread stacks, which exceeded the
  payload runner's 256 MiB address-space limit and failed with
  `can't start new thread`. The scan now uses 48 workers with 512 KiB stacks
  and completes under the same limit.

## 0.6.26 — 2026-12-02

Payload runtime stdlib shadowing fix.

### Fixed

- The payload runner put `cinder/` on `PYTHONPATH`, so `cinder/logging.py`
  shadowed the standard-library `logging` module for payload children.
  `import logging` from IoTJACK therefore failed under the runner even though
  the engine ran from a shell. `PYTHONPATH` now uses the package parent, and a
  regression test runs a payload that imports `logging`.

## 0.6.25 — 2026-12-02

Ported Pager payloads and a grouped Payloads module.

### Added

- **GITGREP 1.1.0** — read-only GitHub/git secret hunter with masked reports,
  local-folder, remote-repo and optional git-history modes.
- **PHONEPHREAK 1.0.0** — offline phone-number OSINT: E.164, country,
  timezone, line type, format variants and investigation links.
- **IoTJACK Recon 1.0.0** — threaded LAN sweep and IoT protocol fingerprinting
  (Kasa, MQTT, routers, cameras, printers and web devices).
- Payloads are grouped into Wireless, Recon/OSINT, Network, IoT, Hardware,
  System/Diagnostics, Custom and Other. Pager engines and their MIT licence
  live with each payload; CINDER wrappers keep loot in the payload data
  directory.

### Notes

- IoTJACK exposes discovery and fingerprinting only. The upstream credential,
  relay, MQTT-publish, NAT-mapping and printer-display actions are not wired
  into CINDER.
- VENUS, EVILPORTAL, MIRRORCAST, PWRLVL9000, KEYSMITH, SHARD, NULLGATE,
  ELRSJACK and FTKRACK need AP, monitor-mode or special hardware, carry a
  different licence, or fall outside the current safety policy. See
  `docs/ported-payloads.md`.

## 0.6.24 — 2026-12-02

Terminal module and full Kali shell startup.

### Added

- **Terminal** tile on the home grid, alongside the existing `t` shortcut and
  **System → Terminal**. The grid is now four columns and fits all 13 modules.
- Terminal scrollback with `Ctrl+Up` / `Ctrl+Down`; normal input returns to the
  live bottom and the header shows the scroll position.
- Kali login shell (`bash -l -i`) with the normal Kali PATH and profile, so
  `nmap`, `sqlmap`, `msfconsole`, `vi`, `nano` and the rest of the installed
  toolset are available.
- The terminal drops from root to the `kali` user and clears root supplementary
  groups; if that drop fails it exits instead of falling through to a root
  shell.

### Fixed

- Correct CRLF and lone-carriage-return handling for progress output.
- Incremental UTF-8 decoding across PTY reads.

## 0.6.23 — 2026-12-02

Scope enforcement toggle.

### Added

- **Settings → Scope enforcement** shows `on`/`off` and toggles immediately.
  The choice persists in `settings.json`, updates the live `ScopeGuard`, the
  home status strip (`scope on` / `scope off`) and the payload SDK's
  `CINDER_SCOPE_JSON`.
- Turning enforcement off allows any non-empty target, but active actions
  still require explicit confirmation. Turning it on restores the allowlist.
- A test covers the toggle, persistence, live guard update and confirmation
  path.

## 0.6.22 — 2026-12-02

Bluetooth active recon and defensive posture.

### Added

- **Active recon** for BLE and Classic devices through `btmgmt find`, with
  address type, RSSI, signal strength, advertising flags, vendor OUI, and a
  `bluetoothctl` fallback. Scans are active, explicitly confirmed and cleaned
  up so BlueZ does not stay busy between runs.
- **Defensive posture** screen: adapter name/address, powered, discoverable,
  pairable, discovering and role warnings, plus paired, connected and trusted
  inventory.
- **Device baseline**: save the current nearby set to
  `<data>/bluetooth/baseline.json`, then scan and compare to mark `NEW`
  devices. Device details show name, address, type, RSSI, signal, vendor,
  pairing/connection/trust state and flags.
- Bluetooth tests for scan parsing, adapter fields, baselines, posture and
  screen wiring.

### Safety

- Recon only. No jamming, spoofing, pairing bypass, GATT exploitation or
  device modification. Active scans require confirmation and are scope-logged.

## 0.6.21 — 2026-12-02

Short offline Linux network inventory.

### Fixed

- Replaced the long downloaded Linux inventory command with a compact direct
  command that prints host, user, kernel, interfaces, routes, cached Wi-Fi,
  ports, neighbours and disk usage. No curl, DNS or server dependency.
- The prank remains in the Prank section unchanged.

## 0.6.20 — 2026-12-02

Offline Linux/macOS network inventory.

### Fixed

- Removed the network download from the Linux and macOS network-inventory
  DuckyScripts. They now run a compact read-only inventory command directly in
  the target terminal, so there is no curl/DNS/transport error path.
- Inventory still shows interfaces, routes, cached Wi-Fi details, listening
  sockets, neighbours and storage; no passwords or PSKs.

## 0.6.19 — 2026-12-02

Force IPv4 for local DuckyScript delivery.

### Fixed

- Prank and network-inventory commands now use `curl -4` with
  `http://cinder.local:8081`. Avahi can advertise IPv6 while the local server
  listens on IPv4, which caused transport-shutdown errors on some targets.

## 0.6.18 — 2026-12-02

mDNS-hosted DuckyScript delivery.

### Changed

- Hosted prank and network-inventory scripts now use
  `http://cinder.local:8081/...` instead of a hardcoded IP.
- `avahi-daemon` is enabled by the installer and image build so `cinder.local`
  resolves from Linux and macOS targets.

## 0.6.17 — 2026-12-02

LAN-hosted DuckyScript delivery.

### Fixed

- Hosted prank and network-inventory payloads now fetch from the Cardputer's
  own `:8081` server (`http://192.168.1.244:8081/...`) instead of GitHub Pages,
  avoiding proxy/transport failures on the target.
- Opening BadUSB starts the local upload/script server automatically.
- The server serves only `darkseclabz.sh` and `network-inventory.sh` as static
  scripts.

## 0.6.16 — 2026-12-02

Harden hosted DuckyScript downloads.

### Fixed

- Hosted prank and network-inventory commands now use `curl --noproxy '*'`,
  retry twice and force HTTP/1.1. This avoids proxy/transport-shutdown failures
  (`error 108`) on hosts with broken proxy settings.

## 0.6.15 — 2026-12-02

Redacted Linux/macOS network inventory.

### Added

- Linux and macOS DuckyScript network inventory payloads.
- Hosted `network-inventory.sh`: interfaces, IPs, routes, DNS, cached/current
  Wi-Fi details, listening sockets, neighbours and storage.
- Saves a local report in the target user's home and prints it in color.
- Explicitly excludes passwords, PSKs, tokens and keychain data.

## 0.6.14 — 2026-12-02

Reliable DarkSecLabz takeover delivery.

### Fixed

- The target no longer types a long base64 payload. It runs a short hidden
  command that downloads `darkseclabz.sh` from the CINDER Pages feed and pipes
  it to `bash`.
- The shell script is published alongside the OTA feed and restores terminal
  echo on exit.

## 0.6.13 — 2026-12-02

Ghost-typed DarkSecLabz takeover.

### Changed

- The prank now disables terminal echo, types a short compressed command
  invisibly, then clears into the banner. The target no longer shows the long
  printf/art command being entered.
- HID typing is faster so the invisible command completes promptly.

## 0.6.12 — 2026-12-02

Single-command DarkSecLabz takeover.

### Fixed

- The prank now types one multi-part shell command and presses Enter once.
  `clear` removes the prompt/command line before the banner, so the target sees
  a full-screen takeover instead of one prompt per art line.
- Welcome text blinks in place using carriage return and erase-line.

## 0.6.11 — 2026-12-02

Colorful DarkSecLabz terminal takeover.

### Changed

- DarkSecLabz prank now has a cyan figlet banner, magenta borders, a blinking
  yellow welcome line, fake module-loading dots, live host/user/kernel/time
  details and hidden cursor during the sequence.
- Linux and macOS variants use the same safe `printf` command structure.

## 0.6.10 — 2026-12-02

Fix DarkSecLabz terminal art.

### Fixed

- Replaced the heredoc in the DarkSecLabz prank with one `printf` command per
  art line, so the target shell does not execute each ASCII line as a command.
  The macOS script uses the same safe commands.

## 0.6.9 — 2026-12-02

Prank category and DarkSecLabz terminal art.

### Added

- **Prank** category in BadUSB and the browser upload selector.
- `darkseclabz-linux.duck` and `darkseclabz-macos.duck`: open a terminal, clear
  it, draw DarkSecLabz ASCII art and print `Welcome to DarkSecLabz`.
- Terminal handles clear-screen escape sequences.

## 0.6.8 — 2026-12-02

Category-aware DuckyScript uploads.

### Changed

- The browser upload page now has a **Windows / Linux / macOS / General**
  selector. Dropped `.duck`/`.txt` files are saved into
  `/var/lib/cinder/badusb/scripts/<category>/` and appear in that category on
  the device.
- Invalid category names are rejected.

## 0.6.7 — 2026-12-02

Kali Linux terminal.

### Added

- **Terminal.** A real PTY running `/bin/bash` as the `kali` user inside the
  CINDER framebuffer UI. Open it from **System → Terminal** or press `t` on the
  home screen. Supports Enter, Backspace, Tab, arrows, Ctrl+C/D/Z and normal
  printable input. `Esc` returns to CINDER.

## 0.6.6 — 2026-12-02

Expanded safe official DuckyScript set.

### Added

- Windows: Talking Duck, RickRoll ASCII, Physical Rick Roll, Hotfix Warning.
- macOS: macOS RickRoll.
- All built-in examples continue to dry-run through the CINDER interpreter.

### Excluded

Credential access, exfiltration, backdoor/remote-access, security-disabling and
destructive upstream payloads remain excluded.

## 0.6.5 — 2026-12-02

Device-local webhook configuration in the Ducky upload page.

### Added

- **Webhook settings in the browser page.** The local `:8081` page now has a
  Discord webhook field, a test action, transcript preview and a manual Send
  button. The URL is stored only on the device at
  `/var/lib/cinder/badusb/webhook.txt` with mode `0600`.
- **Manual transcript sharing.** Choose a transcript, preview it, then press
  Send. Nothing is uploaded automatically.

## 0.6.4 — 2026-12-02

Browser drag-and-drop DuckyScript uploads.

### Added

- **Browser upload page.** BadUSB can start a local page on port 8081; open it
  from a phone or computer on the same Wi-Fi and drag `.duck`/`.txt` files onto
  it. Files are written to `/var/lib/cinder/badusb/scripts`, never executed
  automatically.
- **Safety limits.** Uploaded names are sanitized, only `.duck`/`.txt` are
  accepted, and files are capped at 256 KB.

### Removed

- The restricted-payload catalog was removed; it is not part of CINDER.

## 0.6.3 — 2026-12-02

DuckyScript loot transcripts and simpler runs.

### Changed

- **No typed BADUSB token.** Live injection still uses the normal ACTIVE
  confirmation, but the extra typed word is removed.
- **Local DuckyScript transcripts.** Every run writes a timestamped transcript
  to `/var/lib/cinder/loot/ducky` with the script name, parsed commands,
  delays, unknown commands and result. Dry runs are logged too.
- The BadUSB examples stay in Windows / Linux / macOS / General categories.

### Safety

- No automatic webhook upload or network exfiltration is included. Script
  output stays local on the device.

## 0.6.2 — 2026-12-02

Official DuckyScript categories.

### Added

- **BadUSB categories.** Scripts are grouped into Windows, Linux, macOS and
  General, with a category browser instead of one flat list.
- **Official Hak5 examples** adapted to CINDER's DuckyScript 1.0 subset:
  Windows MonaLisa and BSOD prank, Linux KDE wallpaper, macOS MacTalk and
  Open4Gmail. Source and author comments are preserved in
  `assets/badusb/OFFICIAL.md`.
- Credential, exfiltration, persistence, backdoor and destructive upstream
  payloads are deliberately excluded.

## 0.6.1 — 2026-12-02

Fix BadUSB switch detection.

### Fixed

- **BadUSB falsely reported HOST mode.** The code was reading the
  `ext_usb_gpio_fun` LED, which controls the EXT-HAT USB path, not the
  left-side HOST/DEVICE switch. CINDER no longer blocks on that value; it
  attempts to bind the HID gadget and reports the UDC state instead.
- The on-screen instructions now say “switch up/top (DEVICE)” and clarify that
  the right USB-C is both the charging port and the device/data port.

## 0.6.0 — 2026-12-02

BadUSB / DuckyScript in the Payloads module.

### Added

- **BadUSB / Ducky scripts.** Payloads now opens a BadUSB screen with user
  `.duck`/`.txt` scripts and read-only examples. The engine is a native
  CPython DuckyScript interpreter and drives a Linux USB HID boot keyboard at
  `/dev/hidg0`.
- **Right USB-C device port.** The left-side hardware switch must be in
  `SLAVE` mode and the target cable in the right USB-C port. CINDER does not
  alter the boot configuration or force the USB mux; it creates the HID gadget
  and binds the existing UDC.
- **Script management.** New/import/edit/delete user scripts, copy examples,
  inspect, dry-run and typed `BADUSB` authorization for live injection. Gadget
  status and a disable action are included.
- **Example scripts** for Windows Notepad, Linux terminal and macOS Terminal.

### Note

CINDER is CPython/Linux. CircuitPython and `usb_hid` are not present, so these
are plain DuckyScript text files interpreted by CINDER, not CircuitPython
scripts. The internal USB path is host-mode for USB-A/left USB-C and the
external Wi-Fi adapter; HID requires the physical SLAVE switch and right USB-C.

## 0.5.4 — 2026-12-02

Correct Sym layer keycaps.

### Fixed

- **Sym+B now produces `.`.** The hand-built symbol table did not match the
  printed blue keycap legends. The full 32-symbol map is corrected:
  - QWERTY row: ``~ ` _ - + = [ ] { }``
  - home row: `; : , " < > \ |`
  - bottom row: `' . / ?`
  This also fixes the Help screen's Sym legend and adds keycap regression
  tests.

## 0.5.3 — 2026-12-02

Clean handshake export names.

### Fixed

- **Double `.hccapx` suffix.** `aircrack-ng -j` appends `.hccapx` itself, so
  passing a name that already ended in `.hccapx` produced
  `...-01.hccapx.hccapx`. SCALPEL now passes a stem and records the produced
  `.hccapx` file.

## 0.5.2 — 2026-12-02

Loot folder and capture notifications.

### Added

- **Loot storage.** Every SCALPEL capture and export now goes to
  `/var/lib/cinder/loot/handshakes`. The directory is created automatically
  at startup, and the in-app Handshake folder view shows the loot and
  handshake paths.
- **Capture notifications.** When a capture finishes, CINDER shows
  `HANDSHAKE CAPTURED`, `NO HANDSHAKE FOUND`, `CAPTURE CANCELLED` or
  `CAPTURE FAILED` as a toast and writes the same result to the run log.
- Handshake file listing is recursive so exports and future per-target
  subfolders remain visible.

## 0.5.1 — 2026-12-01

OTA enabled out of the box.

### Changed

- **Default update feed.** New settings and devices default to
  `https://sinXne0.github.io/cinder-field-console`, so **System → Updates**
  works without manually setting the Update URL.
- `tools/publish-ota.sh` publishes the current release to the `gh-pages`
  branch and prints the live feed URL.

## 0.5.0 — 2026-12-01

Target-aware Wi-Fi payloads and SCALPEL.

### Added

- **Live scan → target → payloads.** Pressing Enter on an AP in the live scan
  (or a saved-network entry) now opens a target payload menu instead of a
  plain detail screen. The menu carries the selected SSID, BSSID, channel,
  frequency, security, signal, vendor and client count.
- **SCALPEL in the target menu.** SCALPEL is a native target payload again,
  with passive and active deauth capture. Active mode still requires the
  typed `SCALPEL` acknowledgment and a monitor-capable adapter.
- **Target-aware Python payloads.** Manifests may declare
  `"targets": ["wifi"]`; those payloads appear in the target menu and receive
  `CINDER_TARGET` JSON plus `api.target()` / `api.target_value()`.
- **Wi-Fi target report** payload saves the selected AP context locally.
  `wifi-inventory` also declares Wi-Fi target support and logs the selected
  target when launched from the AP menu.
- OTA release packaging now includes SCALPEL and the target-aware payload
  files; the previous repository exclusion is removed.
- `tools/publish-ota.sh` publishes the signed manifest/artifact pair to the
  `gh-pages` feed at `https://sinXne0.github.io/cinder-field-console`.

### Safety

- SCALPEL remains the only deauthentication path. It is scoped to one BSSID,
  starts only after explicit confirmation, requires the typed token in active
  mode, logs locally, and stays disabled on the internal managed/AP/IBSS radio.
- Target payloads inherit the existing active confirmation, scope and dry-run
  rules; target context does not bypass them.

## 0.4.2 — 2026-12-01

### Changed

- **Live scan is front and centre.** The Wi-Fi module now lists *Live scan*
  (continuous, "scan until you stop") first, followed by *Saved networks* and a
  one-shot *Quick rescan*, so the live view is the obvious first choice. The
  live scanner itself updates signal levels every pass and accumulates networks
  as they are discovered.

## 0.4.1 — 2026-12-01

### Fixed

- **Prompts crashed the app.** `App.prompt()` did not forward the `max_len`
  argument that `PromptScreen` accepts, so opening a prompt with a length limit
  (Settings → Scope allowlist / Update URL, System → Updates → Update feed)
  raised `TypeError` and systemd restarted the service — appearing as
  "everything bounces back to the dashboard". The argument is now forwarded,
  with a regression test.

## 0.4.0 — 2026-12-01

Repository, README and over-the-air updates.

### Added

- **Over-the-air updates.** A new *Updates* screen (System → Updates) checks a
  self-hosted release feed, downloads the source tarball, verifies its SHA-256,
  backs up `/opt/cinder` and applies the update, then restarts on request.
  Nothing runs automatically and `/var/lib/cinder` and `/var/log/cinder` are
  never touched. `tools/make-release.sh` produces the feed (`version.json` +
  tarball); the feed URL is set in Settings → Update URL.
- **Repository hygiene.** A `.gitignore` and a rewritten `README.md` document
  the read-only console, install, image build and OTA publishing flow.
- Host tests cover version ordering, checksum verification, manifest
  validation and artifact-name validation (`tests/test_update.py`).

### Removed

- DarkCard remnants (launcher, web UI, boot splash, services, app data and the
  `darkcard` hostname) are no longer part of the device; the console boots
  directly into CINDER.

## 0.3.0 — 2026-12-01

Continuous Wi-Fi scanning and a Wi-Fi-first boot.

### Added

- **Continuous live scan.** The Wi-Fi module gains a "Continuous scan" entry
  that loops `iw dev wlan0 scan` until the operator presses esc. Each pass is
  parsed from raw beacons into BSSID, SSID, RSSI in dBm, a 0–100 signal
  figure, channel, security (WPA/WPA2/WPA2-EAP/WPA3/WPA2+WPA3/open), vendor
  (IEEE OUI) and the associated-client count from the BSS Load element.
  Results are accumulated by BSSID, pruned when a network disappears, and
  shown as a live-scrolling list with a running "seen" total and elapsed time.
  Enter opens a full detail screen.
- **Boot into Wi-Fi.** A new *Start screen* setting (dashboard or Wi-Fi)
  makes the console open on the Wi-Fi module when set, instead of the
  dashboard. Esc still returns to the dashboard.
- Host tests cover beacon parsing, security classification, signal mapping and
  the Wi-Fi-first boot path (`tests/test_wifi_scan.py`, `tests/test_ui.py`).

### Safety

- The continuous scan transmits probe requests, so it is gated behind the
  same explicit confirmation and scope check as the existing live rescan.
  It remains read-only otherwise: no association, handshake capture,
  deauthentication, injection or monitor mode.

## 0.2.0 — 2026-12-01

Readable type and a working Sym key.

### Changed

- **Proportional UI font.** Menus, titles, dialogs, the dashboard and the
  status bars now render in DejaVu Sans at larger sizes (11 pt body, 16 pt
  title, 9 pt small). Logs, prompts and the payload editor keep DejaVu Sans
  Mono so columns and the caret stay aligned. `assets/fonts` ships both faces
  plus their bold variants.
- **Higher-contrast palette.** Text, lines and accent colours were lifted for
  the ST7789's washed, slightly tinted gamut; the deterministic grain was
  removed so large charcoal areas stay clean.
- **Larger layout metrics.** Taller top/bottom bars, roomier menu rows,
  wider tile and panel spacing, and text measured with `anchor` so every line
  is clipped (with ellipsis) instead of overflowing.

### Added

- **Sym symbol layer.** The Sym key now produces a full ASCII punctuation set
  from the physical TCA8418 scan codes (`EV_MSC`/`MSC_SCAN`) instead of the
  stock keypad/media layer. Tap once for one-shot, hold to keep the layer
  while held, double-tap to lock, tap again while locked to cancel. A `SYM` /
  `SYM L` indicator appears in the top bar. The Help screen documents the
  layout.
- `SymLayer` state machine is a pure, host-tested class mirroring the driver's
  tap/hold/lock timing; `tests/test_sym.py` covers the symbol table and the
  state transitions.
- Layout and overlap audits now run over every screen with zero out-of-bounds
  or overlapping text; the screenshot renderer tolerates output paths outside
  the repository.

### Known limitations

Unchanged from 0.1.1. Sym key behaviour and the larger type still need a
final visual pass on the physical panel.

## 0.1.1 — 2026-12-02

Hardware-validated maintenance release.

### Fixed

- **Black panel with the backlight on.** The ST7789 DRM fbdev registers at
  `blank=4` (powerdown) and `fbcon=map:99` suppresses the console takeover
  that would normally unblank it. `Display` now selects the panel node
  (`CINDER_FB`, `/dev/fb_lcd`, sysfs panel name, `/dev/fb0`) and unblanks it
  through sysfs and `FBIOBLANK` before the first frame. Verified on hardware.
- **Keyboard was never opened.** The raw evdev reader used an invalid
  `EVIOCGNAME` constant and queried `EVIOCGBIT` for `EV_SYN` instead of
  `EV_KEY`, so no device matched. Both ioctl numbers are now built correctly;
  the TCA8418 node is selected and navigation/Enter work on hardware.
- **IR receive opened the transmitter.** `/dev/lirc0` is the GPIO IR
  transmitter on the CardputerZero; the receiver is `/dev/lirc1`. CINDER now
  selects an RX-capable node and forces `mode2 -H default`, because the stock
  `lirc_options.conf` uses the `devinput` driver that cannot read raw LIRC.
- **Fonts were missing from installs and images.** `assets/` was not copied by
  the installer or image builder, so the panel used PIL's fallback bitmap
  font. Both paths now ship the DejaVu Mono files and `LICENSE`.

### Added

- **Arrow keys without Fn.** Navigation and scrolling views treat plain
  Z/X/C/F as Left/Down/Right/Up, matching the arrow legends on the keyboard.
  Prompts and the payload editor keep the letters and accept Alt+Z/X/C/F for
  cursor movement. The Fn arrow keycodes still work.
- Capability status now distinguishes `VERIFIED` hardware from `UNVERIFIED`
  or `DEGRADED` paths, with accurate notes for IR receive and audio playback.
- Physical hardware test evidence in `docs/testing.md` and a `VERIFIED`
  status in `docs/compatibility.md`.
- Documented key layout in Help, `README.md` and troubleshooting.
- IR receiver and transmitter identification in the IR status screen.

### Verified on hardware

- Cold boot to the CINDER dashboard on a CM0 Rev 1.0.
- 320×170 panel at 16 bpp, stride 640, unblanked automatically.
- TCA8418 keyboard (`/dev/input/event3`): Z/X/C/F arrows without Fn, Fn
  arrow keycodes, Enter, Esc, Backspace and text keys. The user confirmed
  that Z/X/C/F navigate menus and still type letters in a text prompt.
- Wi-Fi link and scan list, Bluetooth adapter, battery gauge, RTC, thermal
  zones, USB inventory, GPIO/I²C inventory, IR receive, audio playback,
  session logs and the payload self-test dry run.

### Known limitations

- Camera capture remains unavailable: the image has no `rpicam-still` or
  `libcamera-still`, and the IMX219 probe fails on this unit.
- IR send remains unavailable until a lircd remote database is installed and
  lircd is running.
- GPIO writes intentionally disabled.
- Wi-Fi monitor mode, packet injection, deauthentication and jamming are
  intentionally absent.
- Full text entry, audio recording, active network probes, Bluetooth
  discovery and power actions were not exhaustively exercised.

### Security posture

Unchanged: passive by default, explicit confirmation and scope checks for
active actions, no credential capture, stealth persistence, unauthorized
access, exfiltration, deauthentication, jamming or disruptive traffic.

## 0.1.0 — 2026-12-01

First independent CINDER release.

### Added

- Framebuffer UI at 320×170 with a charcoal / muted-teal visual language.
- Keyboard-first navigation, global search, help, dialogs, editors and
  progress/error states.
- Modules: Dashboard, Wi-Fi recon, Bluetooth, Network utilities, Python
  payloads, Infrared, USB/serial, GPIO/I²C, Camera/Audio, Logs, System
  (including update status), Settings and Help/Recovery.
- Python payload runtime with manifests, SDK, dry-run, argument prompts,
  timeout, memory/CPU/file limits, process-group cancellation and local
  artifacts.
- Built-in payloads: `system-report`, `wifi-inventory`, `dns-audit`,
  `tls-expiry`, `gpio-snapshot`, `ir-capture`, `payload-selftest`.
- Scope guard and explicit confirmation for every active action.
- Local timestamped session logs with review, deletion and retention.
- Rootless image builder (`tools/build-image.sh`) and SD writer
  (`tools/flash-sd.sh`).
- Host test suite, screenshot renderer and a scripted simulator smoke flow.

### Known limitations

- Not booted or operated on physical CardputerZero hardware.
- Camera capture unavailable (no `rpicam-still` / `libcamera-still`).
- IR send needs a lircd remote database.
- GPIO writes intentionally disabled.
- Wi-Fi monitor mode and packet injection intentionally absent.
- Bluetooth version and battery capacity reported differently by some
  secondary sources; see `docs/research.md`.

### Security posture

Passive by default. No credential capture, stealth persistence, unauthorized
access, exfiltration, deauthentication, jamming or disruptive traffic.
