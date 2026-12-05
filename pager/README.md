# Cinder Spectrum for the WiFi Pineapple Pager

Payloads that bring Cinder's Wi-Fi Spectrum and passive recon ideas to the
Hak5 WiFi Pineapple Pager, running entirely on the Pager.

## Current payloads

| Payload | Status | Purpose |
|---|---|---|
| `cinder-spectrum-probe` | Ready to run | Read-only capability report: radios, monitor/survey, 6 GHz, recon DB, Python, sqlite, display/GUI runtime and tools |

## Target feature set (full payload)

- 2.4 / 5 / 6 GHz channel and AP inventory.
- Airtime, noise, BSS Load and channel width where the Pager exposes them.
- Best-channel recommendation and congestion/interference scoring.
- Live AP/client/probe list with detail.
- Native recon DB integration (`/root/recon/recon.db`) plus `iw`/`iwinfo`
  fallbacks.
- Text dashboard by default; optional 480×222 graphical dashboard when the
  pinned `pagerctl` runtime is available.
- LED / vibration / ringtone alerts for thresholds.
- CSV / JSON / PCAP export and persistent history.
- Safe cleanup: restore bands, hopping and monitor state on exit.

## Install location

User payloads live under:

```text
/root/payloads/user/reconnaissance/<payload-name>/
```

Copy a payload folder there and make `payload.sh` executable.

## Legal

For authorized testing and passive observation only. No deauthentication,
injection or destructive behavior. You are responsible for complying with the
laws and authorization requirements of your environment.
