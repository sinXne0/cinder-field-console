# Troubleshooting

Start with **Help / Recovery → Run diagnostics** inside CINDER. It checks the
framebuffer, input node, directories, tools, capabilities, storage and network
addresses without transmitting.

## The UI does not start

```sh
systemctl status cinder
journalctl -u cinder -b --no-pager | tail -60
```

Common causes:

| Message | Fix |
|---|---|
| `cannot open /dev/fb0` | framebuffer not exposed; check the display overlay. CINDER also tries `/dev/fb_lcd` and a sysfs panel match |
| `no usable framebuffer` | no `/dev/fb*` has a sysfs entry; check `cat /proc/fb` |
| `ModuleNotFoundError: PIL` | `sudo apt-get install python3-pil` |
| `Permission denied: /dev/input` | run the service as root (default) or add the user to `input` |
| `Address already in use` / flicker | a display manager is still running |

Stop the desktop and start CINDER manually:

```sh
sudo systemctl stop lightdm
sudo systemctl start cinder
```

## Cinder shows briefly then returns to the console

That means the Cinder process exited, or another console UI claimed tty1.
Check both:

```sh
systemctl status cinder --no-pager -l
journalctl -u cinder -b --no-pager | tail -80
systemctl status display-manager lightdm gdm3 sddm --no-pager
```

A display manager must not be enabled on a dedicated console:

```sh
sudo systemctl mask --now display-manager.service lightdm.service \
    gdm3.service sddm.service xdm.service
sudo systemctl mask --now getty@tty1.service
sudo systemctl enable --now cinder.service
```

If this is the **Kali Cyberdeck Edition** image, `czctl` owns the same 320x170
display. Cinder 0.42.2+ masks it automatically in `bin/claim-console`, but on an
older install do it once:

```sh
sudo systemctl mask --now czctl.service flipctl.service cz-ui-ensure.service
rm -f /home/kali/.config/systemd/user/default.target.wants/APPLaunch.service \
      /etc/systemd/user/default.target.wants/APPLaunch.service
sudo systemctl restart cinder
```

If `journalctl` shows a Python traceback, the service is restarting after a
crash and the traceback is the real cause. If it shows a clean exit (`status=0`),
check for a stuck `Ctrl+Q`/keyboard event or another process stopping the unit.
Cinder 0.42.1 runs `bin/claim-console` before startup, masks those units and
restarts on either a crash or a clean exit.

## The panel is black but the backlight is on

This is the signature of a **powered-down framebuffer**, not a dead panel. The
ST7789 DRM fbdev is registered at `blank=4` and `fbcon=map:99` stops the text
console from unblanking it. The backlight is a separate PWM rail, so it stays
lit while the LCD is off.

Check and clear the blank state:

```sh
cat /sys/class/graphics/fb0/blank
sudo sh -c 'echo 0 > /sys/class/graphics/fb0/blank'
```

CINDER 0.1.1 selects the panel fbdev and does this automatically with sysfs
and `FBIOBLANK` before its first frame. If the panel stays black under
CINDER, check the service and the selected node:

```sh
systemctl status cinder --no-pager
journalctl -u cinder -b --no-pager | tail -40
cat /proc/fb
ls -l /dev/fb_lcd /dev/fb0
cat /sys/class/graphics/fb0/name
```

A healthy device reports `panel-mipi-dbid`, `virtual_size=320,170`,
`stride=640`, `bits_per_pixel=16` and `blank=0`.

## The panel has the wrong colours or size

- Inverted or swapped colours: the tested panel is **16 bpp** with stride
  640. CINDER also handles a 32 bpp BGRX fbdev. Report the exact values:

```sh
cat /sys/class/graphics/fb0/bits_per_pixel
cat /sys/class/graphics/fb0/stride
cat /sys/class/graphics/fb0/virtual_size
```

- Wrong size: the panel is 320×170. CINDER does not scale to other geometries.

## Keys do nothing or repeat

```sh
cat /proc/bus/input/devices | grep -i -A4 tca
dmesg | grep -i tca8418
ls -l /dev/input/by-path/
```

The tested unit exposes the keyboard as `/dev/input/event3` (`tca8418c`).
CINDER keeps that node open while running; check:

```sh
PID=$(systemctl show -p MainPID --value cinder)
sudo ls -l /proc/$PID/fd | grep input
```

If no TCA8418 node exists, the problem is below CINDER. If a node exists but
CINDER does not react, check whether another process (a getty, a desktop, a
custom daemon) is reading the same device.

**Arrow keys work without Fn** in CINDER. The keyboard legends are on
`Z`/`X`/`C`/`F`; menus and scrollable views treat those plain letters as
arrows:

| Keys | Result |
|---|---|
| Z | Left |
| X | Down |
| C | Right |
| F | Up |
| Alt + Z/X/C/F | cursor movement in a text field |
| Fn + Z/X/C/F | real arrow keycodes (still supported) |

Prompts and the payload editor keep `Z/X/C/F` as letters so text can be typed.
Enter, Esc and Backspace work without Fn everywhere.

## Wi-Fi module says unavailable

```sh
nmcli dev status
iw dev
rfkill list
```

- `nmcli`/`iw` missing: install NetworkManager and `iw`.
- Interface blocked: `sudo rfkill unblock wifi`.
- No interface: check `dmesg` for `brcmfmac` and the SDIO/overlay setup.

The internal CardputerZero brcmfmac radio reports IBSS/managed/AP only. SCALPEL is
therefore disabled on it. Attach a monitor-capable USB adapter and check:

```sh
for i in $(iw dev | awk '/Interface/ {print $2}'); do
  phy=$(iw dev "$i" info | awk '/wiphy/ {print "phy"$2}')
  echo "$i $phy"; iw phy "$phy" info | grep -A8 'interface modes'
done
```

A phy that lists `* monitor` can be used by **Wi-Fi → Live scan → target →
SCALPEL handshake**. The normal Wi-Fi list and scan do not switch monitor mode
by themselves.

## Wi-Fi shows no networks

Cached results may be empty. Use **Wi-Fi → Live scan** (active, confirmed).
It requests ordinary scans and accumulates APs until you stop it. Selecting an
AP opens **Target Payloads**; SCALPEL is a separate, explicitly authorized
capture action.

## BadUSB does not create /dev/hidg0

BadUSB uses the **right USB-C device port**, not the USB-A/left USB-C host
path:

1. Move the small switch above the **left USB-A** port **up/top**
   (DEVICE mode).
2. Put the target cable in the **right USB-C** port — it charges **and**
   carries USB data in device mode.
3. Replug the cable if it was already connected while switching.
4. Run **Payloads → BadUSB / Ducky scripts → HID gadget** to check the state.

HOST mode keeps the USB-A, left USB-C, Ethernet and external Wi-Fi adapter
working, but cannot expose the HID gadget. The left USB-C is host-only. The two
modes are mutually exclusive. CINDER uses CPython; CircuitPython and `usb_hid`
are not installed. DuckyScript transcripts are saved under
`/var/lib/cinder/loot/ducky`.

## Bluetooth unavailable

```sh
systemctl status bluetooth
bluetoothctl show
rfkill list bluetooth
```

`bluetoothctl show` must return an adapter. CINDER does not pair, transfer files
or modify devices. If a scan reports `status 0x0a (Busy)`, run
`bluetoothctl scan off` once; CINDER also performs this cleanup before and after
each active scan.

The defensive baseline is a local JSON file under
`/var/lib/cinder/bluetooth/baseline.json`. Saving it replaces the known set; use
**Scan & compare** to mark devices that were not in that baseline as `NEW`.

## Wi-Fi monitor mode

The CardputerZero's built-in Wi-Fi is a BCM43439 on the Raspberry Pi CM0. It
advertises `IBSS`, `managed`, `AP`, `P2P-client`, `P2P-GO` and `P2P-device`
only, so the internal brcmfmac radio cannot enter monitor mode or inject frames.

A supported USB Wi-Fi adapter is required. The verified Realtek 8812AU/8821AU is
supported by the `rtl88XXau` driver already present in the verified image.
Plug the adapter into a host-mode USB port, then check:

```sh
lsusb
iw dev
iw phy
sudo airmon-ng
```

Use the adapter's own interface in SCALPEL, Recon, FTKRACK or SHARD; do not
put the internal brcmfmac interface into monitor mode. CINDER now finds the
USB-backed `wlanN` from sysfs, because the USB adapter and the internal radio
can swap names between boots. Recon's **Start live recon** creates the monitor
interface with `airmon-ng` and restores it afterwards. If the adapter does not
appear, check `lsusb` and `dmesg` for `88XXau`; a `USB disconnect` line means
the adapter or cable needs reseating. Confirm the left USB switch is in HOST
mode.

## A monitor interface is stuck

Press `Ctrl+X` anywhere, or use **System → Stop all radio**. CINDER cancels
active jobs, stops scans/attacks, kills the rogue AP, removes the survey/rogue
IP and iptables redirect, and restores monitor interfaces to managed mode.

The same cleanup runs at service exit:

```sh
sudo /opt/cinder/bin/panic-stop
```

## RF survey map or phone GPS does not load

The survey web UI uses HTTPS on port **8444** and falls back to HTTP on
**8091** if it cannot bind. Open the QR codes on the survey screen. A phone
may refuse browser geolocation on the self-signed certificate; use the manual
latitude/longitude fields on the phone GPS page instead.

## IR receive shows nothing

The CardputerZero has two LIRC nodes. `/dev/lirc0` is the **transmitter**;
`/dev/lirc1` is the **receiver**. The stock `lirc_options.conf` selects the
`devinput` driver, which cannot read a raw LIRC node, so ask for the `default`
driver explicitly:

```sh
ls -l /dev/lirc*
sudo mode2 -H default -d /dev/lirc1
```

If no `/dev/lirc*` exists, the IR overlay or driver is missing. If `mode2`
prints `pulse`/`space` lines, the receiver works; a remote must be pointed at
the receiver window. CINDER 0.1.1 selects an RX-capable node and uses
`-H default` automatically.

IR send is unavailable until a remote database is installed and lircd is
running:

```sh
ls /etc/lirc/lircd.conf.d/
sudo systemctl restart lircd
irsend LIST "" ""
```

## GPIO read fails

GPIO is intentionally read-only. Writes are not exposed because the
CardputerZero lines overlap the display, keyboard, audio codec and power rails.

For a manual read, use the exact chip name from `gpiodetect`:

```sh
gpiodetect
gpioinfo
gpioget --numeric gpiochip0 17
```

If the line is already claimed by a driver or is output-only, the read fails
with `EBUSY` or a permission error. Do not work around this with `gpioset` on a
live board.

## A payload will not run

- Check **Inspect** for the manifest and entry file.
- Check the `requires` list against `which <tool>`.
- Try **Dry run** first.
- Read the run log; missing imports and tracebacks are streamed there.
- Active payloads require confirmation and a target inside scope.

## An active action is blocked by scope

This is expected while scope enforcement is on. Add the target's network to
**Settings → Scope allowlist** (for example `192.168.1.0/24`), then retry.
CINDER resolves hostnames and re-checks the resolved address, so a name that
resolves off-scope is also blocked.

To allow any target, open **Settings → Scope enforcement** and toggle it off.
The home status strip shows `scope off`, every active action still requires
confirmation, and turning enforcement back on restores the allowlist
immediately. The setting persists across restarts.

## No space left

Delete old logs and captures from the Logs and Camera/Audio modules, or from a
shell:

```sh
du -sh /var/log/cinder /var/lib/cinder
```

The image's first-boot service (`cz-firstboot-resize.service`) grows the root
partition to fill the card once, then creates `/var/lib/cz-graft/.resized`.
The tested 29.1 GB card expanded to a 28.9 GB root filesystem automatically.
If expansion did not happen, check:

```sh
systemctl status cz-firstboot-resize.service
ls -l /var/lib/cz-graft/.resized
df -h /
```

To grow it manually after the fact:

```sh
sudo parted /dev/mmcblk0 resizepart 2 100%
sudo resize2fs /dev/mmcblk0p2
```

## The image will not boot

See [recovery.md](recovery.md). Verify the checksum, try another card, and
record whether the panel, backlight or USB came alive.

## Reporting a problem

Include the output of:

```sh
CINDER version
uname -a
cat /proc/device-tree/model
systemctl status cinder --no-pager
journalctl -u cinder -b --no-pager | tail -100
```

and whether you are on real hardware or the simulator.
