# Sub-GHz (Cap CC1101)

**Field → Sub-GHz** uses the M5Stack **Cap CC1101** on the CardputerZero for
raw ASK/OOK capture, analysis and one-shot replay.

The Cap shares the top expansion slot with the Cap LoRa-1262. **Power the device
off before swapping caps.** Hot-swapping can damage the unit.

## Hardware map

From the official CardputerZero CC1101 backend:

| Signal | CardputerZero |
| --- | --- |
| SPI | `/dev/spidev0.1`, mode 0, 500 kHz |
| CC1101 CS | SPI0 CS1 (kernel) |
| GDO0 / TX data | GPIO15 |
| RF_SW0 | GPIO14 |
| RF_SW1 | CC1101 GDO2 (`IOCFG2`) |
| Cap power | `pinctrl` G14/G15, GPIO26 high, `ext_5v_out` |

Bands: **315 / 433 / 868 / 915 MHz**. Use the matching RP-SMA antenna; the
wrong antenna gives very short range.

## Use

1. Power off, seat the Cap CC1101, power on.
2. Open **Field → Sub-GHz → Probe cap**.
3. Select **Frequency** and fit the matching antenna.
4. **Listen / capture**, then press the remote once.
5. Press `s` to save the strongest burst.
6. Open **Captures**, select one and choose **Transmit**.

The live screen shows RSSI, edge count and the captured summary. Saved
captures include the raw mark/space timings, frequency, RSSI, a simple PWM
decode (EV1527/Princeton-style) and an optional label.

## Import and export

Cinder can read the two common community formats:

- **Flipper Zero `.sub`** — RAW captures and Key files. RAW timings replay
  directly; Key-only files are shown for reference but cannot be transmitted
  without a raw waveform.
- **HackRF IQ** — 8-bit signed `.raw`/`.iq` captures. Cinder AM-demodulates the
  envelope, recovers mark/space timings and decodes the burst. Pick the sample
  rate in the import screen (2, 1 or 0.5 Ms/s).

The easiest path is the **Sub-GHz import** panel in the Cinder web UI
(`http://<device-ip>:8081/`): select `.sub`, `.raw`/`.iq` or a `.zip` and press
**Upload & import**. It uploads to the device, converts and deduplicates. No
paths and no SSH copy.

You can also copy files into:

```text
/var/lib/cinder/subghz/import/
```

Then open **Field → Sub-GHz → Import files → Import all**. The scan is
recursive, converts each file, and skips duplicates by a fingerprint of
frequency, modulation and timings. Use **HackRF sample rate** before importing
IQ files.

You can also point directly at a cloned repository:

**Sub-GHz → Import files → Import from path** → enter a folder or one file.
Cinder walks the folder recursively, converts every `.sub`/`.raw`/`.iq` it
finds, and skips duplicates. For example:

```sh
git clone --depth 1 https://github.com/UberGuidoZ/Flipper.git /home/kali/flipper
```

Then import `/home/kali/flipper/Sub-GHz`. Nothing is downloaded or bundled by
Cinder itself; you supply the files.

Press `e` on a capture to export it as a Flipper RAW `.sub` under
`var/lib/cinder/subghz/exports/`.

Cinder does **not** bundle a preloaded library of captured access-control
signals. Import only files you own or are authorized to use. FSK and key-only
captures are viewable but not replayable by the OOK transmitter.

## Safety and limits

- Replay requires a **single confirm click** and is logged as a TX event.
- One press sends **one** capture; there is no repeat or continuous mode.
- This is **fixed-code capture/replay**. It does **not** jam, generate noise,
  brute-force codes, or defeat rolling codes.
- The analyzer recognises EV1527/Princeton-style PWM, CAME/Nice, Linear,
  Chamberlain and generic PWM lengths; the label is best-effort.
- Only capture or replay signals you own or have written permission to test.
  Radio regulations vary by band and country.
- The CC1101 is configured for raw OOK; FSK/LoRa traffic is out of scope (use
  the Cap LoRa-1262 for that).

## Tests

`tests/test_subghz.py` covers the frequency word, antenna/RF-switch truth
table, probe/register configuration, OOK PWM decode, capture storage, the
capture/replay screens and the confirm gate. Hardware RF timing is verified
only when the Cap CC1101 is seated.
