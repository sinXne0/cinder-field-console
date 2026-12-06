# MITM Console

**Network → MITM** is a native ARP man-in-the-middle console for authorized
LAN tests. It poisons a target and its gateway in both directions so their
IPv4 traffic passes through the CardputerZero, shows the packet summary live on
the screen, optionally captures that traffic to a pcap, and restores the host
when the session stops.

This is an active attack that changes network state. It requires a target
inside **Settings → Scope**, an explicit confirmation, and the typed token
`MITM`. Use it only on networks you own or have written permission to test.

## Requirements

- `arpspoof` from the `dsniff` package
- `tcpdump` for capture (optional; the session still runs without it)
- an interface that already carries IPv4: wired Ethernet, or the internal
  Wi-Fi chip while it is a managed client
- no monitor interface is ever used

```sh
sudo apt install dsniff tcpdump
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
6. **Start ARP poison** → confirm the scope dialog → type `MITM`.

The live screen shows the interface, target and gateway MACs, forwarding state,
uptime, process count, traffic count, capture path and log path. Updates run once
a second.

## Live traffic

Press `t` on the live screen, or open **Live traffic** in the MITM menu, to see
the packets crossing the poisoned pair as they happen. A line-buffered
`tcpdump` feeds a bounded 400-line ring buffer and the screen follows the newest
lines at half-second intervals.

- `up` / `down` scroll; `end` resumes following.
- `c` clears the on-screen feed. The loot log keeps everything.
- `s` stops the session and restores forwarding.
- `Esc` returns to the live status screen; the feed keeps running.

The summary is `tcpdump -n -q -t` filtered to the target, so it shows addresses,
ports, protocol and length, not payloads. The same lines are appended to
`traffic-<stamp>.log` in loot, so a capture can be reviewed later even if the
on-screen ring buffer rolled over.

## What it changes

- sets `/proc/sys/net/ipv4/ip_forward` to `1`, remembering the old value;
- starts two `arpspoof` processes:
  - target → gateway, telling the target this device is the gateway;
  - gateway → target, telling the gateway this device is the target;
- with capture on, starts `tcpdump -i IFACE -n -s 0 -U -w loot/mitm/capture-*.pcap`;
- starts a second `tcpdump -i IFACE -n -l -q -t host TARGET` whose output feeds
  the live traffic screen and `traffic-<stamp>.log`.

On **Stop session** (or the `s` key on the live screen), Cinder terminates the
processes, restores the previous `ip_forward` value and closes the log. The
same teardown runs from `panic-stop` on service shutdown and from a
crash-recovery state file on the next start.

Stopping is always safe to do first if the pair loses connectivity.

## Loot

Everything stays under `/var/lib/cinder/loot/mitm`:

| File | Contents |
|---|---|
| `mitm-<stamp>.log` | commands, endpoints, forwarding changes, stop reason |
| `capture-<stamp>.pcap` | forwarded traffic when capture is on |
| `traffic-<stamp>.log` | line summary of the live feed, plain text |
| `state.json` | only while a session runs; used for crash recovery |

Open **Loot** from the MITM menu to browse the files on the device. To read the
capture on a computer:

```sh
tshark -r capture-*.pcap
# or open the pcap in Wireshark
```

The capture contains forwarded traffic only. HTTPS stays encrypted; this
console does not perform TLS interception, DNS spoofing or SSL stripping.
Pair it with **LAN Ops → Responder** when the engagement calls for NTLM hash
capture, and keep both actions inside scope.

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
| live traffic is empty | the pair may be idle; also check that `tcpdump` is installed and the target is actually sending IPv4 |

## Limitations

- IPv4 only. IPv6 neighbour discovery is not poisoned.
- The internal Wi-Fi chip must be a managed client; monitor interfaces are
  excluded.
- No built-in DNS/HTTP spoofing, TLS interception or credential capture beyond
  the pcap. Those remain separate tools.
- The command construction, parsing, lifecycle and recovery paths are
  host-tested. ARP poisoning itself has not been exercised on hardware in this
  pass; treat the first run as a supervised test.
