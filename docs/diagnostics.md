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
