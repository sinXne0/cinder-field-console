# Diagnostics Bundle

**System → Diagnostics bundle** (also command palette → Diagnostics bundle)
creates a redacted ZIP for troubleshooting under
`/var/lib/cinder/loot/diagnostics/cinder-diagnostics-YYYYMMDD-HHMMSS.zip`
(directory 0700, file 0600).

## Contents

- `manifest.json` — product/version/build date, Python/platform.
- `system.json` — uptime, memory, disk, battery, temperature, throttling.
- `tools.json` — hcxtools/hashcat compatibility and audited toolchain versions.
- `capabilities.json` — module capability statuses/details.
- `radios.json` — Wi-Fi adapter rows, radio leases/status, Bluetooth posture.
- `uploads.json` — key set/valid booleans (never the keys), wardrive settings,
  file list with upload states, upload ledger and retry queue.
- `settings.json` — Cinder settings with password hashes redacted.
- `activity.json` — recent activity feed entries.
- `logs-manifest.json` and `logs.txt` — metadata + tail of the newest four
  session logs.
- `README.txt` — bundle description and redaction note.

## Redaction

The bundle scrubs 64-hex secrets, `password=`/`token=`/`api_key=`/`secret=`
patterns, `Authorization` values, `Bearer` tokens and URL credentials.
Credential files (`wardrive/wigle.json`, `wdgwars.json`) are never copied into
the bundle; only boolean key status is included.

## Crash reports and recovery (0.80)

If the UI loop raises an unexpected exception, the top-level handler in
`cinder/__main__.py` writes a redacted report to
`/var/log/cinder/crash/crash-YYYYMMDD-HHMMSS.txt` (directory 0700, file 0600),
attempts a diagnostics bundle under `loot/diagnostics` and returns exit code 1
with a short stderr message. The report includes version, platform, the
redacted exception/traceback and the diagnostics bundle path; tokens,
passwords, 64-hex secrets, bearer values and URL credentials are scrubbed.

On the next start Cinder records a **Recovered from crash** activity entry
once per report so the operator can open **System → Cinder Doctor** or
**Diagnostics bundle**. On an error Output screen (for example a failed job),
press **d** to generate a diagnostics bundle directly.

Tests cover crash report redaction, diagnostics invocation, next-start
recovery activity and the top-level `main()` handler.
