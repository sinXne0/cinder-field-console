# Rogue AP / WIDS

**Field → Rogue AP / WIDS** (also under **Wi-Fi → Rogue AP / WIDS**) combines
a baseline diff of scan results with a passive monitor-mode wireless IDS.

## Baseline diff (no extra hardware)

1. Run a Wi-Fi scan or posture audit, then open the screen and press `b`
   (**Save baseline**) to snapshot known BSSIDs, SSIDs, security and channels
   into `<data>/wids/baseline.json` (0600).
2. Later press `a` (**Analyze cached scan**) to compare the current passive
   scan (`iw scan dump` / NetworkManager cache) against that baseline.
3. Alerts raised:
   - **Evil twin candidate** — a new BSSID advertises a known SSID with weaker
     security than the known BSSID(s).
   - **Security downgrade** — a known BSSID drops to a weaker security mode
     (for example WPA3 → WPA2, WPA2 → open).
   - **New BSSID for known SSID** — possible rogue AP, mesh node or repeater.
   - **SSID changed** / **Channel changed** on a known BSSID.
   - **SSID security mismatch** — multiple BSSIDs for one SSID use very
     different security levels in the same scan.
   - **New open network** — unknown open SSID.

## Monitor WIDS (monitor-capable USB adapter)

Press `m` and confirm **Start**. Cinder enables monitor mode on the USB
adapter (via the same path as Recon), hops channels and passively counts
management frames. It raises alerts for:

- **Deauth flood** — 12 or more deauth frames in 5 seconds.
- **Disassoc flood** — 10 or more disassociation frames in 5 seconds.
- **Evil twin beacon** / **Security downgrade** — beacons for a known SSID or
  BSSID that weaken security.
- **Beacon SSID changed** — a BSSID starts advertising a different SSID.

The monitor is receive-only: no frames are transmitted. Stopping the screen,
running monitor stop, panic stop or shutdown closes the socket, stops channel
hopping and restores the adapter to managed mode when Cinder changed it.

## Controls

| Key | Action |
|---|---|
| `a` | Analyze cached scan against the baseline |
| `b` | Save current scan as baseline |
| `m` | Start/stop monitor WIDS (confirmed) |
| `?` / `h` | Help |
| `Esc` | Back (stops monitor WIDS) |

Alerts are stored in memory for the session and shown in the report screen.
Baselines stay local on the device.
