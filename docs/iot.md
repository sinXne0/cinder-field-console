# IoT / Matter / mDNS Discovery

**Network → IoT / Matter** sends a small mDNS DNS-SD query burst and builds a
device list from replies. No device is paired, commissioned, joined or changed.

## Protocols

| Service | Category |
|---|---|
| `_matter._tcp`, `_matterc._udp`, `_matterd._udp` | Matter operational / commissionable |
| `_meshcop._udp` | Thread Border Router / MeshCoP |
| `_hap._tcp` | HomeKit accessories |
| `_googlecast._tcp`, `_airplay._tcp`, `_raop._tcp`, `_spotify-connect._tcp` | Cast / media |
| `_ipp._tcp`, `_printer._tcp`, `_http._tcp`, `_https._tcp`, `_ssh._tcp`, `_workstation._tcp` | Other services |
| `_services._dns-sd._udp` | Enumeration queried, hidden from results |

## How it works

- Builds PTR queries for the service types above with the mDNS unicast-response
  (QU) bit set in the question class, then sends them to `224.0.0.251:5353`
  from an ephemeral UDP socket. The socket also attempts to join the multicast
  group to catch normal multicast replies.
- Parses DNS name compression, PTR, SRV, TXT, A and AAAA records and correlates
  service instances, hosts, ports, addresses and TXT key/value fields
  (for example Matter `VP/D/CM/DT`, Thread `nn/xp/tv`, HomeKit `md/pv/ci`).
- The scan is active (multicast packets) and always asks for scope +
  confirmation. Some networks block multicast DNS.

## Controls

| Key | Action |
|---|---|
| `s` | Send a fresh mDNS query burst (confirmed) |
| `e` | Export JSON to `loot/iot/discovery-*.json` (0600) |
| `Enter` | Service details with full TXT records |
| `r` | Refresh from current results |
| `Esc` | Back |
