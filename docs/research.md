# Research notes

This document records what was verified before implementation, what was
rejected, and which facts remain uncertain. Sources were checked in December
2026; hardware documentation can change, so re-check before relying on a pin.

## 1. "CricketPython" is not a real runtime

The brief asked to verify whether "CricketPython" exists or means
CircuitPython. It was checked rather than silently substituted:

| Probe | Result |
|---|---|
| PyPI package `cricketpython` | HTTP 404 — no such project |
| GitHub search `CricketPython` | only an unrelated `HandCricketpython` project |
| PyPI package `cricket` | a Python testing/UI tool, not a runtime |
| CircuitPython | real, but MCU firmware, not a Linux userspace runtime |

**Decision:** use CPython 3 (the Kali arm64 image ships Python 3.13) for
payloads and automation. CircuitPython payloads are not binary-compatible with
CPython; [payload-api.md](payload-api.md) documents the small mapping table and
recommends porting rather than pretending to run CircuitPython.

If the intent was a different proprietary product, it is not referenced by any
public package or repository that could be found, so it cannot honestly be
implemented as an exact runtime.

## 2. CardputerZero is not a Cardputer or Cardputer ADV

These are different products:

- **Cardputer / Cardputer ADV** — ESP32-S3 firmware devices. MicroPython,
  Arduino, ESP-IDF. No Linux.
- **CardputerZero** — a Raspberry Pi CM0-class Linux computer in a handheld
  shell. CINDER targets this device only.

CINDER does not target ESP32 boards, and it does not reuse ESP32 Cardputer
firmware or libraries.

## 3. Verified CardputerZero hardware

Primary sources:

- M5Stack documentation: <https://docs.m5stack.com/en/CardputerZero>
- Image/flashing guide: <https://docs.m5stack.com/en/compute/cardputerzero/image>
- Usage guide: <https://docs.m5stack.com/en/compute/cardputerzero/usage>
- M5Stack Linux device-tree overlays:
  <https://github.com/m5stack/m5stack-linux-dtoverlays>
- M5Stack CM0 Kali graft:
  <https://github.com/m5stack/M5CZ-Kali-Graft>

| Block | Part / fact | Source |
|---|---|---|
| Compute | RP3A0 / BCM2837, 4× Cortex-A53 @ 1 GHz | M5Stack docs |
| RAM | 512 MB LPDDR2 | M5Stack docs |
| Storage | microSD | M5Stack docs |
| Display | ST7789v3, 320×170, SPI | overlay + docs |
| Keyboard | TCA8418, 46 keys, I²C | `tca8418_m5stack.dts` |
| Wi-Fi/BT | BCM43439 (2.4 GHz Wi-Fi, Bluetooth) | overlay + docs |
| USB Ethernet | SR9900A | overlay |
| USB hub | GL852G, USB-A + 2× USB-C | overlay + docs |
| Camera | IMX219 (CSI) | overlay + docs |
| Audio | ES8389 codec, AW8737A amp, MEMS mic, TRRS | overlay + docs |
| IMU / magnetometer | BMI270 / BMM150 | overlay |
| RTC | RX8130CE | overlay |
| Battery gauge | BQ27220 | overlay |
| IR | TX GPIO12, RX GPIO13 | overlay |
| Battery | 1750 mAh (official docs) | M5Stack docs |

Uncertainties worth stating rather than smoothing over:

- Some secondary sources list a **1500 mAh** battery. The official
  CardputerZero documentation says **1750 mAh**; the lower figure may refer to
  an earlier revision.
- Bluetooth is described as **4.2/BLE** in the official docs and **5.0** in
  some secondary coverage. Treat the exact version as unconfirmed.
- The verified image exposes `/dev/fb0` at **16 bpp** with a 320×170 panel and
  a 640-byte stride. The overlay and the official pi-gen stage agree on the
  display wiring; the panel and unblank path were confirmed on hardware. The
  DRM fbdev starts at `blank=4`, so userspace must unblank it.

## 4. Keyboard model

`tca8418_m5stack.dts` was read directly. The driver switches keymap tables
when **Fn** or **Sym** is held, so userspace receives ordinary Linux keycodes:

- Fn + arrows produce arrow keycodes (Z=Left, X=Down, C=Right, F=Up).
  CINDER 0.1.1 also aliases plain Z/X/C/F to arrows in navigation views.
- Fn + F-keys produce F1…F12.
- Fn + H produces `KEY_HELP` (138).
- Fn + J produces `KEY_SYSRQ` (99).
- Fn + Y/U produce `KEY_BRIGHTNESSDOWN` / `KEY_BRIGHTNESSUP`.
- Sym provides brackets and symbols.

CINDER reads `/dev/input/event*` with `struct input_event` (`llHHi`, 24 bytes
on 64-bit Linux) because `python3-evdev` is not installed in the verified
image. The reader prefers a device whose `EVIOCGNAME` contains `tca8418`,
`cardputer` or `m5stack`, then falls back to a keyboard-like device.

## 5. Kernel and userspace facts

The verified image is Kali Linux 2026.3 arm64 for Raspberry Pi with:

- kernel `6.18.39+rpt-rpi-v8`
- `CONFIG_BRCMFMAC=m`, `CONFIG_BT_HCIUART_BCM=y`
- `CONFIG_USB_NET_SR9700=m`, `CONFIG_IR_GPIO_CIR=m`, `CONFIG_IR_GPIO_TX=m`
- `CONFIG_VIDEO_IMX219=m`, `CONFIG_DRM_V3D=m`

Tools present: `nmcli`, `iw`, `bluetoothctl`, `aplay`, `arecord`, `mode2`,
`irsend`, `lircd`, `gpiodetect`, `gpioinfo`, `gpioget`, `gpioset`,
`i2cdetect`, `lsusb`, `lsblk`, `ethtool`, `ping`, `traceroute`, `nmap`,
`curl`, `tcpdump`, `tshark`, Python 3, Pillow, NumPy, `bwrap`, `ffmpeg`,
`udisksctl`, `python3-serial`.

Missing: `ir-ctl`, `libcamera-still`, `rpicam-still`, `python3-evdev`.

Consequences for CINDER:

- Camera capture is **unavailable** unless a verified capture CLI is added.
- IR receive uses `mode2`; IR send needs a loaded `lircd` remote database.
  Direct LIRC ioctl is possible but unverified, so it is not shipped as a
  pretend feature.
- GPIO writes are **disabled by design**: a wrong write can blank the panel or
  brown out the board. Reads use `gpioget`.
- The UI draws directly to `/dev/fb0`; it does not require X/Wayland.

## 6. Distribution choice

Kali Linux 2026.3 arm64 was chosen because the base already carries the CM0
graft, kernel modules and the tool set above. The image is built with the
desktop disabled and CINDER on tty1. A stock Raspberry Pi OS image would also
work, but would need more package work and would lose the verified graft.

The build keeps the official conventions from the pi-gen CardputerZero stage:
the display overlay, `cfg80211.ieee80211_regdom`, `quiet fbcon=map:99`,
`gpu_mem=128`, `dma-64`, and the graft's first-boot rootfs resize. CINDER does
not change the partition table, firmware or kernel; the base first-boot
service expands the root filesystem once.

## 7. What was not copied

Only hardware knowledge and build conventions were reused. No DarkCard
application code, no earlier `wifite-studio` code, and no Hak5 code, branding,
menu assets or payloads are part of CINDER.

## 8. Wi-Fi band and monitor-mode limits

Checked again in December 2026 before changing Spectrum:

- M5Stack's official CardputerZero specification lists **2.4 GHz Wi-Fi
  802.11 b/g/n** only. It does not list a 5 GHz band.
  <https://docs.m5stack.com/en/CardputerZero>
- The radio is the Infineon/Cypress **CYW43439** (BCM43439 family). Infineon
  describes it as **single-band 2.4 GHz, Wi-Fi 4 (802.11n)**.
  <https://www.infineon.com/part/CYW43439>
- The stock Linux `brcmfmac` driver does not advertise monitor mode for this
  class of Broadcom/Cypress part. `iw list` lacks a `monitor` interface mode.
  Monitor/injection requires a patched firmware (Nexmon) or a different
  adapter. Nexmon support for BCM43439 was not found in this pass, so CINDER
  does not claim it.
- A USB monitor adapter (for example Alfa AWUS036ACS, RTL8811AU `0bda:0811`)
  is required for passive monitor capture, channel hopping and, if the adapter
  supports it, 5 GHz. The internal radio can still do a managed `iw scan` on
  2.4 GHz.
- The AWUS036ACS uses the **`88XXau` DKMS driver** on kernel 6.18.39:
  managed scan, channel change, 2.4/5 GHz and monitor RX are verified
  (12 APs, 844 frames in a real `tcpdump` capture). The in-kernel
  `rtw88_8821au` driver binds but is deaf in monitor mode on this kernel
  and can wedge managed scans, so Cinder blacklists rtw88 and loads 88XXau.
  If the adapter enumerates but comes up deaf after boot, Cinder performs
  one USB rebind before falling back.

Consequences for Cinder:

- **Wi-Fi Spectrum** uses monitor + channel hopping when a monitor adapter is
  available. Otherwise it uses the internal managed scan and exposes only
  2.4 GHz.
- Radio Recon already follows this split: monitor capture when possible,
  managed AP scan otherwise.
- Attack Lab / SCALPEL deauth, PMKID and WPS paths stay unavailable on the
  internal radio because it cannot monitor/inject.
- 5 GHz in Spectrum is shown only when the active PHY reports 5 GHz support.
