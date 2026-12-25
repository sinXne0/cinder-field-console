# RF Sensors (rtl_433)

**Field → RF Sensors** turns an RTL-SDR USB dongle into a passive sensor
receiver using `rtl_433`. It decodes common ISM-band devices:

- weather stations (temperature, humidity, rain, wind, pressure),
- tire-pressure monitors (TPMS),
- door/window contacts, remotes, keyfobs and security sensors,
- utility / energy meters,
- other rtl_433 decoders.

## Requirements

- `rtl_433` from the `rtl-433` package (check/install from **System →
  Toolchain health**).
- An RTL-SDR compatible USB dongle; Cinder runs
  `rtl_433 -f <freq> -F json -M time:iso -M level`.
- Receive-only: no RF is transmitted.

## Bands

Press `f` or select **Frequency band** to cycle:

- `433.92M` — ISM 433 MHz (default)
- `315M` — ISM 315 MHz
- `915M` — ISM 915 MHz (US)
- `868.3M` — ISM 868.3 MHz (EU)

## Screen

- **Start rtl_433** (confirmed) launches the receiver; **Stop capture** stops
  it and restores state.
- The list keeps the newest reading per `(model, id, channel)` with
  temperature/humidity, RSSI, code or command in the detail line.
- Enter shows all known fields plus extra JSON fields (for example pressure,
  rain, wind, energy).
- `e` exports the current readings to `loot/rf433/sensors-*.json`
  (directory 0700, file 0600).
- Leaving the screen, panic stop or shutdown stops the receiver.

Only monitor passive RF signals you are authorized to receive.
