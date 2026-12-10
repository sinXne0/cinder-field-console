# Wi-Fi Radar (signal finder)

**Field → Wi-Fi Radar** locks one SSID/BSSID and tracks its RSSI while you walk.
The signal peaks when you are closest to the transmitter.  It is a real
signal-strength hunt, not a fake 360° radar.

A single omnidirectional antenna cannot provide bearing.  Instead of inventing
coordinates, the radar gives you the thing one antenna *can* measure: signal
strength, peak hold and a hotter/colder trend, plus optional Geiger clicks.

## Use

1. Open **Field → Wi-Fi Radar**.
2. Select **Target** from the cached AP list. Press `r` to scan.
3. Choose **Start hunt**.
4. Walk slowly and watch the gauge, peak and `HOTTER` / `COLDER` trend.
5. **Calibrate range** at a known distance to improve the metre estimate.
6. Press `g` (or **Geiger clicks**) to toggle the audio.

## Recording privacy

After you select a target, the radar hides its **SSID and BSSID**:

- menu subtitle and Target detail show `target locked`
- live screen shows `TARGET LOCKED`, `LOCKED` and `bssid hidden`
- the selection toast says `target locked`, not the network name

The **Target** picker still lists nearby networks so you can choose one; it is
the selection screen, not the hunting screen. Turn **Hide target name** off in
the radar menu to show names again. The global **Settings → Filming mode** also
masks known SSIDs, IPs and MACs everywhere.

## Geiger clicks

The click rate follows signal strength:

- weak / far: about one click per second
- strong / close: up to ~11 clicks per second

Walk toward the faster clicking.  Clicks use `aplay` on the local sound device.
If audio is unavailable the hunt still runs silently.  The preference is saved
in `settings.json`.

## Using an Alpha / external adapter

A monitor-capable USB adapter (for example an Alfa with RTL8812AU) makes the
radar materially more accurate:

- Cinder auto-detects a **non-connected** interface whose phy supports monitor
  mode when the hunt starts.
- It locks that adapter to the target channel and captures every frame sent by
  the target BSSID, so RSSI updates roughly **10-50 times per second** instead
  of every scan.
- The internal radio stays associated, so there are no scan gaps and SSH/UI
  traffic is not interrupted.
- The live header shows `MON <n>/s`; the **Receiver** row shows the adapter.
- When the hunt stops, the adapter is restored to managed mode.

### Direction finding

With a **directional antenna** on the adapter, rotate the antenna slowly and
follow the peak / fastest Geiger clicks. The peak direction is a real bearing —
this is the honest way to get direction from Wi-Fi without inventing a 360°
radar.

One adapter still cannot measure distance or triangulate by itself. For that
you need two or more receivers/nodes at known positions, or a ranging sensor
(60 GHz/UWB).

If the adapter is not detected: leave it disconnected (not associated), check
`iw dev` shows a second interface, and confirm `iw phy <phy> info` lists
`monitor`. Do not run Recon, Attack Lab or Kismet on the same adapter at the
same time.

## Offline

Everything is local and works with no internet connection or server:

- connected AP RSSI from `iw link`
- other APs from per-frame monitor capture when an external adapter is present
- otherwise from a passive `iw scan dump` (real dBm, no probes)
- scan refresh through a direct `iw … scan trigger` (nmcli fallback)
- audio through `aplay`

The only network traffic is the Wi-Fi scan itself, which is how the radio
measures nearby APs.

## What the screen shows

- large 270° signal gauge from −95 to −25 dBm
- current RSSI, smoothed RSSI and peak hold
- estimated distance and uncertainty
- target SSID, BSSID, channel and security
- RSSI history sparkline
- `HOTTER` / `COLDER` / `STEADY` trend
- Geiger click rate in clicks/minute

## Accuracy

The displayed strength is not a raw single-packet sample:

- a 5-sample **median** removes one-packet spikes
- a light **EMA** smooths the median without lagging a walk
- **jitter** is the robust spread (MAD) and is shown as `±x.x dB`
- the **peak** is a slowly falling envelope, so one spike cannot pin it
- the **trend** is a least-squares slope over ~4 s with hysteresis: it needs a
  sustained slope and at least a noise-sized change (plus a 1.25 s dwell) before
  it switches, so `HOTTER`/`COLDER` do not flap on packet noise

For distance, calibrate twice:

1. Stand at 1 m, choose **Calibrate range**, enter `1`.
2. Stand at a second known distance (for example 4 m), calibrate again.

Cinder then fits the path-loss exponent `n`, shown on the live screen. The
uncertainty band comes from the measured jitter and the fitted `n` instead of a
fixed percentage. Indoor RSSI ranging is still approximate: walls, bodies and
antenna orientation add error that no single-antenna model can remove.

The **peak** is the most reliable thing to hunt: walk until the gauge reaches
its maximum, then search around that spot.

A single antenna has no bearing. For actual direction finding you need one of:

- a directional antenna that you rotate
- multiple receivers/antennas
- a Wi-Fi radio with angle-of-arrival support
- an external radar/ToF/UWB sensor

## Tests

- `tests/test_wififinder.py` covers the distance model, passive dBm parsing,
  offline scan fallback, Geiger cadence, simulated sampling, calibration and
  screen wiring.
