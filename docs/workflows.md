# Field workflows (0.80)

## Workspace profiles

**Settings → Workspace profile** cycles through four presets and persists the
choice in `settings.json`:

| Profile | Behaviour |
|---|---|
| Field | balanced passive capture; monitor wardrive on, auto-upload off |
| Lab | authorized lab testing; broad scope, auto-upload off |
| Passive | receiving only; monitor wardrive off, reduced motion on |
| Travel | filming blur + hostname masking, monitor wardrive, auto-upload on, reduced motion |

Profiles only change documented settings (privacy blur/hostnames, monitor-mode
wardrive, auto-upload, reduced motion, scope enforcement) and record the active
profile name.

## Mission & Report

Open **Field → Mission & Report** (or command palette):

- **Start new mission** prompts for a mission/case name and records a start
  timestamp; optional **Set case/client**, **Set mission note** and
  **Add timeline note** (notes are redacted immediately).
- The workspace summary counts timeline events, wardrive CSVs and loot files
  captured during the mission window.
- **Export report** writes `loot/reports/mission-report-YYYYMMDD-HHMMSS.zip`
  (0600) containing `report.md`, `report.html`, `manifest.json`,
  `timeline.json` and `loot-index.json` (paths, sizes, SHA-256 hashes).
  Reports redact secrets and never include credential files.
- **Stop mission** closes the timeline window; **Mission status** shows it.

## Jobs centre

Press `Ctrl+J` (or **System → Jobs centre**, or command palette) to see active
and recent background jobs with overall progress, elapsed time, state and
errors. Select a running job to cancel it; select a finished job for its
bounded output log. The screen refreshes while jobs run; `App` retains the last
32 jobs and caps each job log at 2000 lines.

## Doctor, Setup, Caps and trust tools

- **System → Cinder Doctor** checks display/input, storage/thermal/battery,
  radios (Wi-Fi, Bluetooth, Recon, IR, LoRa, Sub-GHz, GPS), hash toolchain,
  API keys, retry queue, internet, web UI, OTA health marker and recent errors,
  with a summary and per-row actions. `r` re-checks; `d` writes a diagnostics
  bundle.
- **System → Setup wizard** walks hardware, Wi-Fi, GPS, API keys, toolchain,
  theme/display, web UI and diagnostics.
- **System → Caps / HATs** shows cap/radio detection and power rails.
- **System → Config backups** exports a ZIP (manifest, settings with password
  hash cleared, scope, baselines, mission metadata, upload ledger, themes/gatt/
  nfc config) and restores validated backups from `loot/backups`,
  `loot/import`, `cache/import` or a typed path. Secrets are excluded unless a
  caller explicitly requests them.
- **System → Encrypted vault** locks a loot file into `data/vault` with
  OpenSSL AES-256-CBC + PBKDF2 (200000 iterations, SHA-256) and removes the
  original; unlock verifies the passphrase and restores the file. Passphrases
  are never stored. `openssl` must be installed.
- **System → Licenses / SBOM** lists bundled components, licenses and notices.

## OTA channels and release checks

- **System → Updates → Release channel** switches between stable
  (`version.json`) and beta (`version-beta.json`) on the same signed feed.
- **Check for updates** verifies the signed manifest; **Release notes** shows
  notes, channel, artifact and SHA-256 from the manifest.
- **Apply on charger** is an explicit opt-in setting: at most once per 6 hours
  while charging and online, Cinder checks the selected channel, downloads and
  verifies a newer artifact, backs up the install, applies it, verifies the
  tree (rolling back automatically on failure) and writes the health marker.
- **Rollback last update** shows the backup's version and restores it after
  confirmation.
- Before publishing, run `python3 tools/check-release.py`; it validates the
  version across `cinder/version.py`, `pyproject.toml`, `CHANGELOG.md`,
  `README.md` and `docs/compatibility.md`, the ISO build date, performance
  budget documentation and the bundled Hub public key.
