# MITM Console

**Network → MITM** is a native ARP man-in-the-middle console for authorized
LAN tests. It poisons a target and its gateway in both directions so their
IPv4 traffic passes through the CardputerZero, shows the packet summary live on
the screen, optionally captures that traffic to a pcap, harvests cleartext
credentials and HTTP URLs, can forge DNS answers, and restores the host when the
session stops.

This is an active attack that changes network state. It requires a target
inside **Settings → Scope**, an explicit confirmation, and the typed token
`MITM`. The DNS answer address is also checked against scope. Use it only on
networks you own or have written permission to test.

## Requirements

- `arpspoof` from the `dsniff` package
- `tcpdump` for capture and the live feed (optional; the session still runs
  without it)
- `dsniff` and `urlsnarf` for cleartext credential/URL harvesting (optional)
- `dnsspoof` for forged DNS answers (optional)
- `tshark` for passive capture intelligence (optional)
- an interface that already carries IPv4: wired Ethernet, or the internal
  Wi-Fi chip while it is a managed client
- no monitor interface is ever used

```sh
sudo apt install dsniff tcpdump tshark
```

The service runs as root, so no separate sudo step is needed from the UI.

## Start a session

1. Open **Network → MITM**.
2. **Interface** — pick the interface on the same subnet as the target. The
   default route is shown, and Wi-Fi is labelled. A monitor VIF is not listed.
3. **Target** — pick a host from the ARP table or enter an IPv4 address.
   If the list is empty, run **Network → LAN Ops → Discover hosts** first.
4. **Gateway** — filled from the default route. Override it if the target uses
   a different gateway.
5. **Capture traffic** — on by default when `tcpdump` is present. Turn it off
   for a pure poisoning session.
6. **Harvest creds/URLs** — turn on to run `dsniff` and `urlsnarf` against the
   target for the life of the session.
7. **DNS spoof** — turn on, then set **DNS domain** (a name, a list, or `*`)
   and **DNS answer** (defaults to this interface's IPv4 address).
8. **Start ARP poison** → confirm the scope dialog → type `MITM`.

From **Network → LAN Ops → Poison a host** the target/interface/gateway fields
are prefilled from the wired link, so a discovery-to-poison flow does not
require retyping addresses.

The live screen shows the interface, target and gateway MACs, forwarding state,
uptime, process count, traffic count, harvest count, DNS forge, capture path and
log path. Updates run once a second.

## Live traffic

Press `t` on the live screen, or open **Live traffic** in the MITM menu, to see
the packets crossing the poisoned pair as they happen. A line-buffered
`tcpdump` feeds a bounded 400-line ring buffer and the screen follows the newest
lines at half-second intervals.

- `up` / `down` scroll; `end` resumes following.
- `p` pauses or resumes the on-screen feed without touching the capture.
- `f` changes the BPF filter; only the feed `tcpdump` restarts, not the pcap.
- `c` clears the on-screen feed. The loot log keeps everything.
- `s` stops the session and restores forwarding.
- `Esc` returns to the live status screen; the feed keeps running.

The summary starts as `tcpdump -n -q -t host TARGET`, so it shows addresses,
ports, protocol and length, not payloads. Set the filter to an empty string to
watch all forwarded traffic, or use any tcpdump expression such as
`udp port 53` or `tcp port 80`. The same lines are appended to
`traffic-<stamp>.log` in loot, so a capture can be reviewed later even if the
on-screen ring buffer rolled over.

## Harvest cleartext

Turn on **Harvest creds/URLs** before starting the session. Cinder then runs:

- `dsniff -c -i IFACE host TARGET` for cleartext logins (FTP, Telnet, SMTP,
  HTTP, POP, IMAP, SNMP, and more). `-c` is needed because poisoned half-duplex
  routing splits each TCP direction.
- `urlsnarf -n -i IFACE` for HTTP request lines. urlsnarf has no pcap filter, so
  Cinder keeps only lines whose client address is the target.

Press `h` on the live screen, or open **Harvest feed**, to watch the combined
feed. `p` pauses, `c` clears the screen, and `s` stops the session.

TLS is not decrypted. Only cleartext protocols and HTTP URLs are captured;
HTTPS payloads stay opaque.

## Harvest triage (hits)

**Harvest hits** turns the raw `dsniff`/`urlsnarf` feed into a short, ranked
list. It reads the newest harvest log (or the live feed if the log is still
buffered) and:

- pairs `USER`/`PASS` lines on the same connection, including a pending user
  that is followed by the next password;
- decodes HTTP `Authorization: Basic` logins and `user:password@host` URL
  userinfo;
- parses urlsnarf common-log lines into method, URL and host;
- keeps only the poisoned target's client address when a target is known;
- deduplicates by credential or request and shows a count and endpoint.

Select a row for the full detail, or **Export hits JSON** to write
`hits-<stamp>.json` under loot (mode `0600`). The export is local-only; nothing
is uploaded. **Raw harvest feed** jumps back to the unfiltered live text.

## Capture intel

When capture is on, the pcap can be summarized without reading a binary file on
the device. Open **Capture intel**, pick a pcap (or **Analyze newest**), and
Cinder runs a passive `tshark` pass over that one file:

| Field | Source |
|---|---|
| DNS names | `dns.qry.name` |
| TLS server names | `tls.handshake.extensions_server_name` |
| JA3 / JA3S | `tls.handshake.ja3`, `tls.handshake.ja3s` |
| HTTP hosts | `http.host` |
| HTTP requests | `http.request.method`, `full_uri`/`uri`, user-agent |
| Clients | `ip.src`, grouped with the names each client used |

Only pcaps under `loot/mitm` are accepted. The result is written to
`intel-<stamp>.json` (mode `0600`) and shown as a scrollable summary with the
top names, fingerprints, requests and clients. `tshark` reads the file; it does
not decrypt TLS, touch the live interface, or generate traffic. Press `l` on
the result to jump to **Loot**.

## DNS spoof

Turn on **DNS spoof**, then set:

- **DNS domain** — one name, a comma/space separated list, or `*` for every A
  query. Wildcards such as `*.example.com` are allowed.
- **DNS answer** — the IPv4 address to return. It defaults to the selected
  interface address and must be inside **Settings → Scope**.

`*` with the interface address uses `dnsspoof`'s default behavior: every address
query answered with this device. Any other combination writes a hosts(5) file
and runs `dnsspoof -i IFACE -f loot/mitm/dns-<stamp>.hosts host TARGET`.

DNS spoofing only redirects name resolution; the victim still has to connect to
the forged address. Combine it with a listener or the live feed to see where the
client goes next.

## What it changes

- sets `/proc/sys/net/ipv4/ip_forward` to `1`, remembering the old value;
- starts two `arpspoof` processes:
  - target → gateway, telling the target this device is the gateway;
  - gateway → target, telling the gateway this device is the target;
- with capture on, starts `tcpdump -i IFACE -n -s 0 -U -w loot/mitm/capture-*.pcap`,
  capped at 256 MB of pcap; reaching the cap stops only the capture,
  poisoning and the live feed continue;
- starts a second `tcpdump -i IFACE -n -l -q -t host TARGET` whose output feeds
  the live traffic screen and `traffic-<stamp>.log`;
- with harvest on, starts `dsniff -c` and `urlsnarf` and tee their output to the
  harvest feed and `harvest-<stamp>.log`;
- with DNS spoof on, writes a hosts file if needed and starts `dnsspoof`
  scoped to the target, logging to `dns-<stamp>.log`.

On **Stop session** (or the `s` key on the live screen), Cinder terminates every
process, flushes and closes each feed, restores the previous `ip_forward` value
and closes the log. The same teardown runs from `panic-stop` on service shutdown
and from a crash-recovery state file on the next start.

Stopping is always safe to do first if the pair loses connectivity.

## Loot

Everything stays under `/var/lib/cinder/loot/mitm`:

| File | Contents |
|---|---|
| `mitm-<stamp>.log` | commands, endpoints, forwarding changes, stop reason |
| `capture-<stamp>.pcap` | forwarded traffic when capture is on (capped at 256 MB) |
| `traffic-<stamp>.log` | line summary of the live feed, plain text |
| `harvest-<stamp>.log` | dsniff logins and urlsnarf HTTP lines, plain text |
| `dns-<stamp>.log` | dnsspoof output when DNS spoof is on |
| `dns-<stamp>.hosts` | hosts(5) map used for explicit DNS domains |
| `hits-<stamp>.json` | deduplicated credentials and URLs exported from triage |
| `intel-<stamp>.json` | DNS/SNI/HTTP/JA3 summary from one capture |
| `state.json` | only while a session runs; used for crash recovery |

Files are created mode `0600`. Open **Loot** from the MITM menu to browse them
on the device. To read the capture on a computer:

```sh
tshark -r capture-*.pcap
# or open the pcap in Wireshark
```

The capture contains forwarded traffic only. HTTPS stays encrypted; this
console does not perform TLS interception or SSL stripping. Pair it with
**LAN Ops → Responder** when the engagement calls for NTLM hash capture, and
keep both actions inside scope.

## Stop conditions

- **Stop session** in the menu, or `s` on the live screen.
- **Esc** leaves the live screen but keeps the session running; the home card
  and the Session item show it is active.
- Service stop, a crash, or `panic-stop` restores forwarding from `state.json`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `arpspoof is missing (install dsniff)` | `sudo apt install dsniff`, then reopen the screen |
| `cannot resolve <ip>` | the target is not in the ARP table; run LAN Ops discovery or ping it once |
| gateway is empty | the interface is not the default route; type the gateway manually |
| target and gateway lose connectivity | stop the session; forwarding is restored |
| `processes stopped unexpectedly` | read the session log under `loot/mitm`; the interface or adapter probably went away |
| capture is off | `tcpdump` is missing or the toggle is off |
| capture stopped early | the 256 MB cap was reached; the pcap is kept and the log records the size |
| live traffic is empty | the pair may be idle; also check that `tcpdump` is installed and the target is actually sending IPv4 |
| harvest feed is empty | no cleartext protocol has been used yet; `dsniff`/`urlsnarf` may be missing |
| harvest hits is empty | nothing parsed yet; refresh after traffic, or check the raw feed |
| capture intel is unavailable | `tshark` is missing; `sudo apt install tshark` |
| capture intel finds nothing | the pcap may be empty or only encrypted payloads; TLS SNI still needs a ClientHello |
| DNS spoof does nothing | the target may cache answers or use DoH; `dnsspoof` only sees plain UDP/53 |
| answer rejected | the DNS answer must be IPv4, in scope, and not the target address |

## Limitations

- IPv4 only. IPv6 neighbour discovery is not poisoned.
- The internal Wi-Fi chip must be a managed client; monitor interfaces are
  excluded.
- No TLS interception or SSL stripping. Harvest and DNS spoof only work on
  cleartext traffic.
- `urlsnarf` cannot be scoped by BPF; Cinder filters its output to the target
  client address instead, so unrelated LAN URLs are never shown or logged.
- `dnsspoof` only answers plain DNS; DoH, DoT and cached answers bypass it.
- The pcap capture is capped at 256 MB. A longer engagement needs multiple
  sessions or an external capture; the cap protects the SD card.
- Capture intel is heuristic: it aggregates tshark fields and does not decrypt
  TLS, identify applications, or prove that a host is the real owner of a name.
- The command construction, parsing, lifecycle and recovery paths are
  host-tested. ARP poisoning itself has not been exercised on hardware in this
  pass; treat the first run as a supervised test.
