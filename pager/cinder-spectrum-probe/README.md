# Cinder Spectrum Probe

Read-only capability probe for the **Hak5 WiFi Pineapple Pager**. This is the
first step toward the full Cinder Spectrum payload. It tells us exactly which
radio, survey, 6 GHz, recon-database, Python and display interfaces are
available on your Pager so the full payload is built against the real system
instead of guesses.

## What it collects

- Pager firmware, kernel, CPU, memory, storage and installed tools.
- `iw dev`, `iw phy`, `iw list`, `iwinfo`, `ip link`, `rfkill`.
- `wlan1mon`: interface info, `survey dump`, station dump, `iwinfo` info and a
  short `tcpdump` capture to confirm frames arrive.
- A temporary managed `wlan1cli` VIF on `phy1`: `iw` scan, `iwinfo` scan,
  `iw` survey, `iwinfo` survey and frequency list. The VIF is removed on exit.
- Native `/root/recon/recon.db`: tables, schema, counts, band counts
  (2.4/5/6 GHz), recent APs and recent clients/probes.
- Python version and whether `sqlite3`, `ssl`, `json`, `struct`, `socket`,
  `ctypes`, `PIL` and `pagerctl` are available.
- Framebuffer size/stride, `UI_TAKEOVER`, `PROMPT_IMAGE`, and any pinned
  `pagerctl` runtime.
- PineAP/recon processes, loot directories and UCI recon/band hints.

It does **not** attack, deauthenticate, change bands/channels, stop PineAP or
modify the recon database. It only writes a report under loot.

## Install

1. Connect to the Pager over USB or its management AP.
2. Copy this folder to:

```sh
/root/payloads/user/reconnaissance/cinder-spectrum-probe/
```

Example:

```sh
scp -r cinder-spectrum-probe root@172.16.52.1:/root/payloads/user/reconnaissance/
ssh root@172.16.52.1 'chmod +x /root/payloads/user/reconnaissance/cinder-spectrum-probe/payload.sh'
```

3. On the Pager: **Payloads → reconnaissance → Cinder Spectrum Probe**.

## Report

The payload writes:

```text
/mmc/root/loot/cinder-spectrum/probe_YYYYMMDD_HHMMSS/report.txt
/mmc/root/loot/cinder-spectrum/probe_YYYYMMDD_HHMMSS/raw/
```

or `/root/loot/...` if MMC loot is not available. Copy `report.txt` and the
`raw/` folder back with SCP or Virtual Pager.

## What happens next

Once we have the report, the full payload will use the exact interfaces that
are actually present:

- 2.4/5/6 GHz channel and AP inventory.
- Airtime/noise from `survey` if the driver exposes it.
- BSS Load and channel width from beacons/scans if available.
- Native recon DB data for APs/clients/probes when available.
- A live text dashboard and, if `pagerctl` is present, a 480×222 graphical
  spectrum dashboard.
- Best-channel, congestion/interference scoring, alerts, JSON/CSV/PCAP export.
