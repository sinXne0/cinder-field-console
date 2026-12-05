# Wi-Fi Spectrum

**Field → Wi-Fi Spectrum** is Cinder's Wi-Fi channel analyzer. It has two
sources:

- **Wi-Fi** — cached + managed scan on the built-in 2.4 GHz radio, or
  monitor capture + channel hopping with a USB adapter.
- **RTL-SDR** — a real frequency sweep when `rtl_power` and a compatible
  RTL-SDR dongle are installed. Receive-only.

![Wi-Fi Spectrum cached snapshot](screenshots/30-spectrum.png)

![Channel and AP detail](screenshots/31-wifi-channels.png)

![Live waterfall with max-hold envelope](screenshots/32-wifi-live.png)

![Access-point list](screenshots/33-wifi-aps.png)

## Adapter and bands

The built-in radio is **2.4 GHz only** and runs a managed scan. It cannot
monitor or inject, and it has no 5 GHz band. This is the official M5Stack /
CYW43439 hardware limit, not a Cinder setting.

With a **monitor-capable USB adapter**, live mode uses monitor capture and
channel hopping, and the 5 GHz band appears only if that PHY reports it. Use
`iw list` to confirm the adapter supports monitor mode and the bands you need.

If you see one bar but several APs, that is the per-channel view: they share a
channel. Press **A** for the full AP list, or **L** for the channel table. On
the test CardputerZero, five visible APs all sit on channel 11, so they produce
one bar but five entries in **A**.

For managed scan, Spectrum prefers the connected default interface (the one
that actually returns scan results) and keeps the USB adapter for monitor
mode. This avoids selecting a USB adapter that is present but sees no APs.

## Wi-Fi source

Opening the screen loads a cached scan and a passive `iw survey dump`
snapshot, so it shows data immediately without transmitting.

Each column is a 2.4 GHz or 5 GHz channel. The view combines:

- **Strongest AP** on the channel, in dBm.
- **Survey airtime** — channel busy time / active time from the driver.
- **Noise floor** in dBm.
- **AP count**, client count and AP-reported BSS Load.
- **Channel width** when the AP advertises it.
- **Security mix**, including open and WEP networks.
- **Best channel** recommendation and **interference/congested** warnings.
- **Max-hold envelope** (amber dots) across the visible history, so short
  peaks do not disappear when the waterfall scrolls.

The colour is a blend of signal strength and real airtime. A weak AP on a busy
channel therefore still stands out, which is the point of a spectrum view.
Left/right moves the bright channel cursor; the footer shows that channel's AP
count and strongest signal. Enter opens its AP list.

Press **S** to start a live scan. Managed scan is the default because it is the
reliable path on the internal radio. Press **I** to switch to monitor mode,
then **S** again; monitor mode is only useful when the USB adapter actually
receives frames.

If a monitor adapter starts but sees no frames for 4 seconds, Spectrum rebinds
the USB device once in the background, retries monitor mode, then falls back to
managed scan if it is still silent. This recovers the adapter’s “deaf after
boot / repeated mode switches” state without a physical replug. The image now
prefers the `88XXau` DKMS driver, which is the verified monitor path on kernel
6.18.39.

If a monitor adapter starts but sees no APs for 8 seconds, Spectrum
automatically falls back to the managed scan on the working interface and
remembers that choice for the session. The subtitle and footer show the active
mode and interface.

### Channel detail

Press **L** or **Enter** for a scrollable channel/AP table with:

- per-channel APs, strongest dBm, noise, busy %, BSS Load, clients and width
- the recommended channel and score
- interference and congested channels
- security counts
- the strongest visible APs with SSID, channel, security and width

Press **L** again after a live scan to refresh the table.

### Cached vs live

| State | Meaning |
|---|---|
| `CACHED` | a passive cached scan + survey snapshot; no probe requests |
| `LIVE` | live scan or monitor channel hopping is running |
| `FROZEN` | the history is paused; the last frame stays on screen |

## RTL-SDR source

Install the RTL-SDR tools on the device:

```sh
sudo apt update
sudo apt install rtl-sdr
```

Plug in a compatible dongle, then press **M** to switch sources. Presets:

| Preset | Range | Typical use |
|---|---|---|
| FM | 88–108 MHz | Broadcast FM |
| AIR | 118–137 MHz | Airband voice |
| 433 | 430–440 MHz | 433 MHz ISM remotes/sensors |
| 868 | 863–870 MHz | EU ISM |
| 915 | 902–928 MHz | US ISM |
| 2.4G | 2400–2500 MHz | Wi-Fi/BLE band |

The preset is only a sweep range; Cinder does not demodulate audio in this
release. The SDR path is passive.

## Keys

| Key | Action |
|---|---|
| `S` | Start / stop live Wi-Fi scan |
| `M` | Switch Wi-Fi / RTL-SDR source |
| `B` | Cycle band or SDR preset |
| `←` / `→` | Select a channel |
| `Enter` | Open the selected channel |
| `L` | Full channel detail table |
| `A` | Interactive access-point list |
| `I` | Managed / monitor mode |
| `H` | Monitor channel-hop dwell |
| `F` | Freeze / unfreeze |
| `E` | Export CSV + JSON |
| `?` | Help |
| `Esc` | Back |

Exports are written to:

```text
/var/lib/cinder/spectrum/spectrum-<timestamp>.csv
/var/lib/cinder/spectrum/spectrum-<timestamp>.json
```

The CSV has per-channel dBm, normalised level, busy % and noise. The JSON also
includes the full metadata, AP rows, best channel and security counts.

## Limits

- This is **channel occupancy and airtime, not a raw FFT**. The BCM43439 is a
  Wi-Fi radio, not an SDR. A true spectrum needs an RTL-SDR dongle.
- `iw scan` can return `EBUSY` on a managed interface. Spectrum falls back to
  `nmcli dev wifi list --rescan yes` for APs in that case.
- `iw survey dump` is driver-dependent. If it reports nothing, the screen says
  `signal only` and still shows AP/channel data.
- BSS Load is optional in beacons. APs that do not advertise it show 0%.
- Cached `nmcli` data has no BSS Load or channel width; the survey snapshot
  still provides busy/noise.
- Managed Wi-Fi history updates at scan speed, not FFT speed. Monitor mode adds channel hopping and all APs the adapter hears, but it is still not an FFT.
- RTL-SDR needs USB power and a free dongle. If `rtl_power` is missing, **M**
  reports that the source is unavailable.
