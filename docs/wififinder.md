# Wi-Fi Finder

**Field → Wi-Fi Finder** locks one SSID/BSSID and tracks its RSSI while you
walk. The signal peaks when you are closest to the transmitter.

This is the honest replacement for a fake 360° radar: one omnidirectional
antenna cannot provide bearing. The finder gives you a real signal-strength
hunt instead of invented coordinates.

## Use

1. Open **Field → Wi-Fi Finder**.
2. Select **Target** from the cached AP list. Press `r` to scan.
3. Choose **Start hunt**.
4. Walk slowly and watch the gauge, peak and `HOTTER` / `COLDER` trend.
5. **Calibrate range** at a known distance to improve the metre estimate.

## What the screen shows

- large 270° signal gauge from −95 to −25 dBm
- current RSSI, smoothed RSSI and peak hold
- estimated distance and uncertainty
- target SSID, BSSID, channel and security
- RSSI history sparkline
- `HOTTER` / `COLDER` / `STEADY` trend

The current AP is sampled from `iw link` at high rate. Other APs are read from
`iw scan dump`, which reports real dBm without transmitting; it is refreshed
roughly every 1.5 seconds. NetworkManager's 0-100 quality figure is only a last
resort and is converted to approximate dBm.

## Accuracy

The **peak** is the useful signal: walk until the gauge reaches its maximum,
then search around that spot. Distance from RSSI is an estimate; walls, bodies,
antenna orientation and transmit power all affect it. Calibrate at 1m for better
relative readings.

A single antenna has no bearing. For actual direction finding you need one of:

- a directional antenna that you rotate
- multiple receivers/antennas
- a Wi-Fi radio with angle-of-arrival support
- an external radar/ToF/UWB sensor

## Tests

- `tests/test_wififinder.py` covers the distance model, simulated sampling,
  calibration and screen wiring.
