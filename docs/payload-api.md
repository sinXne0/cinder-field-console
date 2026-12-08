# Payload API

A CINDER payload is a folder with a `manifest.json` and an entry script. It runs
in a separate Python process with a hard timeout, a memory ceiling, a private
working directory and an explicit dry-run / active flag.

CINDER deliberately does not run payloads in-process: a crash, a runaway loop
or a broken import must not take the console down.

## Folder layout

```
payloads/my-check/
├── manifest.json
└── main.py
```

User payloads live in `/var/lib/cinder/payloads` on a device, or
`/tmp/cinder-data/payloads` in repo mode. Built-in payloads live in
`/opt/cinder/payloads` and are read-only.

## Manifest

```json
{
  "id": "tls-expiry",
  "name": "TLS expiry check",
  "version": "1.0.0",
  "author": "operator",
  "description": "Connect to an allowed host and report certificate expiry.",
  "category": "network",
  "targets": ["wifi"],
  "risk": "active",
  "timeout": 30,
  "entry": "main.py",
  "requires": [],
  "args": [
    {"name": "host", "label": "Hostname", "default": "example.com"}
  ]
}
```

| Field | Required | Rules |
|---|---|---|
| `id` | yes | lowercase letters, digits and hyphens; 2–48 chars; stable |
| `name` | yes | display name |
| `version` | yes | free-form, usually semver |
| `description` | yes | one line, shown in the UI |
| `risk` | yes | `passive` or `active` |
| `entry` | no | defaults to `main.py`; must stay inside the folder |
| `timeout` | no | 1–600 seconds; further clamped by the settings default |
| `requires` | no | list of executables or absolute paths |
| `args` | no | list of `{name,label,default}` prompts |
| `category` | no | free-form grouping label |
| `targets` | no | list of target kinds, currently `wifi`; controls the target payload menu |
| `scopes` | no | Hub capability scopes: `radio`, `net`, `fs`; omit for an unrestricted local payload |

`risk: active` means the payload may transmit or change hardware. The UI asks
the operator to confirm before every active run, and the SDK refuses active
helpers in dry-run or without that confirmation.

`scopes` is only enforced for payloads installed from the signed Payload Hub.
A Hub payload calling a helper outside its signed grant raises `ScopeError`;
built-in and operator-local payloads without `scopes` stay unrestricted. See
[payload-hub.md](payload-hub.md) for the signing and trust model.

## Payload groups

The Payloads browser groups payloads by their manifest `category`:

| Group | Categories |
|---|---|
| Wireless | `wifi`, `wireless`, `bluetooth` |
| Recon / OSINT | `recon`, `osint` |
| Network | `network` |
| IoT / Devices | `iot` |
| Hardware | `gpio`, `ir`, `usb` |
| System / Diagnostics | `system`, `diagnostics` |
| Custom | `custom` or missing |
| Other | anything unrecognised |

Active payloads are labelled in the group detail. See
[ported-payloads.md](ported-payloads.md) for the Pager tools included in this
release.

## Runtime environment

The runner sets:

| Variable | Meaning |
|---|---|
| `CINDER_PAYLOAD_ID` | current id |
| `CINDER_DRY_RUN` | `1` in dry-run, else `0` |
| `CINDER_ALLOW_ACTIVE` | `1` only after explicit confirmation |
| `CINDER_SCOPE_JSON` | `{"enabled": bool, "allow": ["CIDR", …]}` |
| `CINDER_SCOPES` | signed Hub scopes (`radio`, `net`, `fs`); absent for local payloads |
| `CINDER_HUB` | `1` when installed from the signed Hub |
| `CINDER_DATA_DIR` | private writable directory for this payload |
| `CINDER_ARGS` | JSON object of prompted arguments |
| `CINDER_TARGET` | JSON context for a scanned target (SSID/BSSID/channel/security) |
| `CINDER_LOG_FILE` | session log path (append-only) |
| `PYTHONPATH` | app root + SDK directory |
| `HOME`, `TMPDIR` | confined to the data/cache directories |

Limits applied with `resource.setrlimit`:

- address space: `payload_memory_mb` (default 256 MiB)
- CPU: 300 s
- file size: 64 MiB
- open files: 128
- wall clock: `min(manifest.timeout, settings default × 5)`

The process runs in its own session; cancellation sends `SIGTERM` to the whole
group, then `SIGKILL` after a short grace period.

## SDK (`import cinder_api as api`)

### Identity and control

| Function | Purpose |
|---|---|
| `api.payload_id()` | current id |
| `api.target()` | selected target dict, or `{}` from the generic browser |
| `api.target_value(name, default)` | read one target field |
| `api.dry_run()` | true in dry-run |
| `api.allow_active()` | true only after confirmation |
| `api.stop_requested()` | true after a stop signal |
| `api.sleep(seconds)` | interruptible sleep |
| `api.progress(percent, text)` | update the UI bar (0–100) |
| `api.log(text)` | timestamped log line |
| `api.finish(code)` | emit 100% progress and a final line |

### Confined files

| Function | Purpose |
|---|---|
| `api.data_dir()` | private directory (created) |
| `api.write_text(name, text)` | write inside the data directory |
| `api.read_text(name)` | read inside the data directory |

Paths are resolved and rejected if they escape the data directory.

### Commands

```python
result = api.run(["gpioinfo"], timeout=8)
if result.ok:
    api.log(result.stdout)
```

`run()` never uses a shell. `active=True` applies the same dry-run,
confirmation and scope policy as network helpers, and requires a `target`.

### Network helpers (active)

All of these raise `api.ActiveDenied` in dry-run or without confirmation, and
`api.ScopeError` when the target is outside scope. If the operator turns scope
enforcement off in Settings, `scope_check()` passes and `require_scope()` does
not raise, but confirmation is still required.

| Function | Purpose |
|---|---|
| `api.scope_check(target)` | boolean, no traffic |
| `api.require_scope(target)` | raise `ScopeError` if outside |
| `api.require_active(target=None)` | raise `ActiveDenied` if not allowed |
| `api.http_get(url, …)` | bounded HTTP GET |
| `api.tcp_connect(host, port, …)` | TCP connect check |
| `api.tls_expiry(host, …)` | certificate expiry and subject |
| `api.wifi_networks()` | cached scan list only |
| `api.bluetooth_devices()` | paired/known devices only |

## Complete example

```python
import json
import os

import cinder_api as api


def main():
    try:
        args = json.loads(os.environ.get("CINDER_ARGS", "{}"))
    except ValueError:
        args = {}
    host = str(args.get("host", "example.com")).strip()
    api.log(f"checking TLS certificate for {host}")
    try:
        info = api.tls_expiry(host)
    except api.ScopeError as exc:
        api.log(f"!scope blocked: {exc}")
        return 2
    except api.ActiveDenied as exc:
        api.log(f"!active denied: {exc}")
        return 3
    api.log(f"expires {info['not_after']} ({info['days']} days)")
    api.write_text("tls-expiry.json", json.dumps(info, indent=2) + "\n")
    api.progress(100, "done")
    return 0 if info["days"] > 14 else 5


if __name__ == "__main__":
    raise SystemExit(main())
```

## Target-aware payloads

Add `targets` to the manifest when the payload should appear after selecting a
scanned target:

```json
{
  "id": "wifi-target-report",
  "targets": ["wifi"]
}
```

Then read the context with:

```python
target = api.target()
api.log(f"{target['ssid']} {target['bssid']} ch{target['channel']}")
```

The Wi-Fi live-scan and saved-network screens pass `kind`, `source`, `ssid`,
`bssid`, `channel`, `frequency`, `security`, `signal_dbm`,
`signal_percent`, `vendor` and `clients` when available. The native SCALPEL
action uses the same target context.

## Writing and running

In the Payloads module:

- `n` creates a new payload from the template.
- `i` imports a folder or `.zip` (path traversal is rejected).
- `Enter` opens the detail screen: Run, Dry run, Inspect, Edit source, Edit
  manifest, Delete.
- `Ctrl+S` saves in the editor.
- `Esc` cancels a running job.

Dry run is the right first step for every new payload. It sets
`CINDER_DRY_RUN=1`, so active helpers raise `ActiveDenied` and `api.run()` with
`active=True` refuses to execute.

## CircuitPython compatibility

CINDER runs CPython, not CircuitPython. A CircuitPython script is not
binary-compatible and will usually fail on imports such as `board`, `busio`,
`digitalio`, `displayio`, `usb_hid` or `adafruit_*`.

Porting guide:

| CircuitPython | CINDER / CPython |
|---|---|
| `board`, `digitalio` | `gpiodetect`/`gpioget` via `api.run` (read-only) |
| `busio.I2C` | `i2cdetect` via `api.run` |
| `displayio` | not applicable; the app owns the framebuffer |
| `usb_hid` | not supported as CircuitPython; use Payloads → BadUSB / Ducky scripts for HID automation |
| `time.monotonic/sleep` | `time.monotonic`, `api.sleep` |
| `print` | `api.log` |
| `adafruit_requests` | `api.http_get` (active, scoped) |

If a payload cannot be ported safely, do not run it: the UI will show the
missing import instead of pretending it worked.

## Safety rules for authors

1. Default to passive. If it transmits, set `risk: active`.
2. Never wrap `curl`, `nmap`, `ping` or a socket in a "passive" payload.
3. Put every target through `api.require_active(target)`.
4. Use `api.write_text` for output, not arbitrary absolute paths.
5. Check `api.stop_requested()` in long loops.
6. Do not add credential capture, persistence, evasion or destructive code.
7. Keep logs local and free of secrets.
