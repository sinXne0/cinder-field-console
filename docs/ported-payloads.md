# Ported payloads

CINDER includes selected tools from
[`sinXne0/pineapple-pager-unleashed`](https://github.com/sinXne0/pineapple-pager-unleashed),
adapted to the CardputerZero payload runtime.

The upstream repository is MIT-licensed. The engine files are kept with a copy
of that licence in each payload folder, and `UPSTREAM-README.md` documents the
original Pager usage. CINDER wrappers replace the Pager's `payload.sh` UI and
LED/display calls with the CINDER payload API.

## Included

| CINDER payload | Upstream | Category | Mode | What changed |
|---|---|---|---|---|
| GITGREP | `user/reconnaissance/gitgrep` 1.1.0 | Recon / OSINT | Active | `main.py` wrapper, loot redirected to the payload data directory, GitHub or local-folder target, optional history |
| PHONEPHREAK | `user/reconnaissance/phonephreak` 1.0.0 | Recon / OSINT | Passive | `main.py` wrapper, loot redirected to the payload data directory, offline report only |
| IoTJACK Recon | `user/interception/iotjack` 1.0.0 | IoT / Devices | Active | `main.py` wrapper, LAN fingerprint scan only; loot redirected to the payload data directory |
| MIRRORCAST | `user/interception/mirrorcast` 1.0.0 | IoT / Devices | Active | `main.py` wrapper for scan/honeypot/castjack; loot redirected; SSDP description fetches parallelised so a busy LAN scan finishes in seconds |
| PWRLVL9000 | `user/interception/pwrlvl9000` 1.0.0 | Wireless | Active | `main.py` wrapper, token-gated API/SSE, LAN or local bind, root shell disabled by default, loot redirected |
| FTKRACK | `user/interception/ftkrack` 1.0.0 | Wireless | Active | `main.py` wrapper around the 802.11r capture/replay engine; monitor auto-detect, target BSSID, sniff window and replay count; loot redirected |
| SHARD | `user/reconnaissance/shard` 1.0.0 | Wireless | Active | GPLv3 payload; `main.py` wrapper around the A-MSDU engine; monitor auto-detect, target AP/client/channel, canary mode and optional tcpdump verification; loot redirected |

## Hackazillarex payloads

The following payloads were authored by
**[Hackazillarex](https://github.com/Hackazillarex)** and adapted to the
Cinder payload runtime. Upstream:
<https://github.com/Hackazillarex/Hak5-Pineapple-Pager-Payloads>.

| Cinder payload | Capability | Mode |
|---|---|---|
| ZillaScan | Multi-mode recon/discovery scanner | Active |
| SMB Spy | SMB host discovery on port 445 | Active |
| NetHunter | FTP/SSH/SMB/HTTP enumeration | Active |
| Net Worm | SSH credential test and callback payload | Active |
| Responder | LLMNR/NBT-NS/mDNS poisoning and hash capture | Active |

These are active, authorized-testing payloads. They inherit Cinder's manifest,
dry-run, timeout, confirmation and logging model. Review the upstream source
and use them only on systems you own or have written permission to test.

ZillaScan uses the external `zillascan` CLI when it is installed. On images
without it, the payload falls back to the standard local recon tools (`dig`,
`whois`, `nmap`, `whatweb`, `curl`, `nuclei`), selected by mode.

### GITGREP

Read-only secret hunter for GitHub users, organisations, single repositories,
local folders and local git history. Secrets are masked in the report by
default. Reports are written under the payload's private data directory:

```text
/var/lib/cinder/payload-data/gitgrep/
```

Arguments:

- `query` — GitHub user/org, `owner/repo`, URL, or an existing local path.
- `history` — `yes` or `no`; scans added lines in git history when enabled.

Requires `curl`. History mode also needs `git`.

### PHONEPHREAK

Offline phone-number OSINT: E.164 normalisation, country and timezone, line
type where the numbering plan allows it, format variants, and an investigation
link pack. No network request is made. Reports are written under:

```text
/var/lib/cinder/payload-data/phonephreak/
```

Argument: `number` in any common format.

### IoTJACK Recon

Threaded LAN sweep and protocol fingerprinting for Kasa, MQTT, UPnP routers,
TR-064 gateways, RTSP cameras, PJL printers and web/SSH services. This port
intentionally exposes **discovery and fingerprinting only**; the upstream
credential-recovery, relay-toggle, MQTT-publish, NAT-mapping and printer-display
actions are not wired into the CINDER UI. Results are written under:

```text
/var/lib/cinder/payload-data/iotjack/
```

Arguments: `iface`, `profile` (`fast`/`full`) and `cidr` prefix (16–30).

### MIRRORCAST

mDNS/SSDP cast and print discovery, a bait display/printer honeypot, and a
castjack action that pushes a media URL to Chromecast, AirPlay, DIAL or DLNA
renderers.

Arguments:

- `mode` — `scan`, `honeypot`, `castjack` or `ifaces`.
- `iface` — interface with an IPv4 address.
- `seconds` — discovery time, or honeypot duration (`0` = until stopped).
- `name` — honeypot display/printer name.
- `url` — media URL for castjack.

The CINDER port parallelises UPnP description fetches, so a busy LAN scan
finishes in seconds rather than minutes.

### PWRLVL9000

Browser pentest console on port 9000. Open the token URL printed by the
payload; the SPA stores the token for API and SSE calls.

Arguments: `bind` (`lan`/`local`), `allow_shell` (`no`/`yes`) and `port`.

### FTKRACK

802.11r Fast Transition key-reinstallation test (CVE-2017-13082). It sniffs for
a valid FT reassociation request, replays that captured management frame
verbatim, and reports `CONFIRMED` only when the AP's response and CCMP PN reuse
prove the result.

Arguments: `iface` (`auto` or a monitor interface), target AP `bssid`, sniff
`seconds` and replay `count`. If no monitor interface exists, the wrapper tries
`airmon-ng start` on the monitor-capable USB Wi-Fi interface and restores it
afterwards.

The internal brcmfmac radio cannot monitor. Use the Realtek 8812AU/8821AU or another
monitor-capable adapter; the image already loads `rtl88XXau`.

### SHARD

802.11 A-MSDU fragment injection test for CVE-2020-24588. Sends one canary
frame (`amsdu`, `dns` or `icmp`) to a selected WPA2 client and optionally runs
a tcpdump verification window.

Arguments: `iface` (`auto` or a monitor interface), target AP `bssid`, target
`client` MAC, `channel`, canary `mode` and `verify` (`yes`/`no`). The wrapper
auto-detects or creates a monitor interface from the USB adapter and
restores it afterwards.

**SHARD is GPLv3.** Its folder carries the upstream `LICENSE` and a `NOTICE.md`.
CINDER invokes SHARD as a separate payload subprocess and remains MIT-licensed.

## PWRLVL9000 safety adaptation

The upstream server has no authentication and exposes a root shell on
`/api/terminal`. The CINDER port changes that:

- Every run generates a random token. Open the printed URL once:
  `http://<device-ip>:9000/?token=...`. The SPA stores it and sends it on API
  and SSE calls.
- `bind=local` listens on `127.0.0.1` only; `bind=lan` listens on all
  interfaces.
- `allow_shell=no` (the default) disables the root shell endpoint.
  `allow_shell=yes` re-enables it for operators who explicitly want it.
- Loot and handshakes go to the payload data directory, not `/root/loot`.

## Not ported

These upstream payloads are not included in this batch because they need
hardware or a policy model that CINDER does not currently expose:

| Upstream payload | Reason |
|---|---|
| SCALPEL | Already implemented natively in CINDER's Wi-Fi target menu |
| VENUS, EVILPORTAL | Require an AP/hostapd/captive-portal stack and credential capture. CINDER now has a separate, native **Evil Portal** under Wi-Fi; it is a clean-room clone of Bruce's workflow, not this upstream payload |
| KEYSMITH | GPLv3 engine; CINDER is MIT, so it needs a deliberate licensing decision. It can be added as a separate GPL payload like SHARD |
| NULLGATE | Unauthenticated RCE exploit against UniFi OS; outside CINDER's current safety policy |
| ELRSJACK | Requires the Glytch Mesh Mod SX1262 hardware, which the CardputerZero does not have |

The remaining tools can be revisited as separate, explicitly scoped ports if
the hardware or policy changes.
