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

## Geiger clicks

The click rate follows signal strength:

- weak / far: about one click per second
- strong / close: up to ~11 clicks per second

Walk toward the faster clicking.  Clicks use `aplay` on the local sound device.
If audio is unavailable the hunt still runs silently.  The preference is saved
in `settings.json`.

## Offline

Everything is local and works with no internet connection or server:

- connected AP RSSI from `iw link`
- other APs from a passive `iw scan dump` (real dBm, no probes)
- scan refresh through NetworkManager, falling back to `iw … scan trigger`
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

The **peak** is the useful signal: walk until the gauge reaches its maximum,
then search around that spot.  Distance from RSSI is an estimate; walls, bodies,
antenna orientation and transmit power all affect it.  Calibrate at 1 m for
better relative readings.

A single antenna has no bearing. For actual direction finding you need one of:

- a directional antenna that you rotate
- multiple receivers/antennas
- a Wi-Fi radio with angle-of-arrival support
- an external radar/ToF/UWB sensor

## Tests

- `tests/test_wififinder.py` covers the distance model, passive dBm parsing,
  offline scan fallback, Geiger cadence, simulated sampling, calibration and
  screen wiring.
