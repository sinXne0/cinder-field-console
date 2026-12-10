# People Radar

**Field → People Radar** uses the CardputerZero's built-in radios:

- **Wi-Fi motion sensing** — samples the RSSI of the connected AP; movement in
  the room changes the multipath and raises a motion score.
- **BLE range tracking** — scans nearby BLE devices and can lock a phone, watch
  or earbuds as a target. The target's RSSI gives an estimated range.

No extra hardware is required. It does not inject packets, pair, connect, or
collect identity data.

## Start

1. Connect to Wi-Fi.
2. Open **Field → People Radar**.
3. Choose **Start radar** and type `RADAR`.
4. Open **Live radar**.
5. Press `t` to choose a BLE target.

The live screen shows:

- animated range rings from 1m to 6m
- motion aura driven by Wi-Fi RSSI variance
- motion score and history sparkline
- target name, RSSI and estimated range
- AP RSSI

A larger read-only web radar is available while the module runs:

```text
http://<device-ip>:8096/?token=<per-run-token>
```

It is a canvas radar with the same motion field, range rings, sweep, target
range and history. The URL is shown on the device under **Web radar**.

## Range target

The BLE target is range-only. A single antenna cannot provide bearing, so the
target dot is drawn on the radar centreline and the screen says **RANGE ONLY**.
As the device's RSSI changes, the range estimate and the dot move in/out.

Distance is estimated with the log-distance path-loss model:

```text
distance = 10 ^ ((tx_power - rssi) / (10 * n))
```

Default `tx_power` is -59dBm at 1m and `n` is 2.0. Use **Calibrate range** with
the target at a known distance. The first point sets the 1m reference; a second
point at a different distance fits the path-loss exponent for that device and
room. The display includes an uncertainty of roughly ±0.4–1m depending on range.

The radar also shows a **zone** (`near`, `room`, `far`) and a **trend**
(`closing`, `leaving`, `steady`) from the recent range history.

## What it can and cannot do

Can:

- detect movement in a room, including through some walls
- show a motion score and history
- estimate range to a BLE device and update as it moves
- run entirely on the built-in Wi-Fi and Bluetooth

Cannot:

- give true X/Y position or bearing
- measure range to a person without a BLE device
- reliably detect a person sitting completely still
- distinguish a person from a fan, curtain, pet or moving object
- replace a 24GHz/60GHz mmWave radar for precise tracking

## Motion algorithm

The sampler uses a short median filter to reject spikes, then compares the
short-term RSSI spread and movement against a robust baseline. The score is
shown as STILL / MOTION / ACTIVE with a signal-quality percentage. The baseline
only adapts while the room is still, so a person walking does not immediately
become the new normal.

RSSI sensing is sensitive to the AP link and the environment. Practical RSSI
presence work reports good accuracy in stable setups but requires calibration
and can drift over time. This is a motion field, not a position map.

## Limits and setup

- Keep the device still; moving it changes the Wi-Fi baseline.
- Give the radar a stable AP link. A weak or roaming link produces noise.
- Calibrate per target; phone cases, bodies and antenna orientation change RSSI.
- BLE scanning is active and uses the normal adapter. It can conflict with
  another Bluetooth job; stop the radar before starting Bluetooth recon.
- Wi-Fi motion needs a connected AP. AP mode / no link disables the motion
  layer.
- The range target is a device, not a person. Use it on devices you own or have
  permission to test.

## Privacy

The module stores only calibration (`tx_power`) and ephemeral RSSI/motion
samples. It does not save BLE addresses, names or location by default. The
radar screen is local to the device.
