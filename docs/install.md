# Install and first run

## 1. On a CardputerZero that already boots Kali

The device must reach a shell. The verified base image boots Kali with the
CardputerZero graft; CINDER replaces the desktop session, not the OS.

Requirements:

- Python 3.9 or newer (the verified image has 3.13)
- `python3-pil` (Pillow)
- optional: `python3-numpy` for a faster 16-bit framebuffer path
- optional for LoRa/APRS: `python3-spidev`, `python3-smbus2` (Cap LoRa-1262)
- optional for IR: `lirc` tools (`mode2` for receive); IR send uses the kernel
  `gpio-ir-tx` node directly
- optional for RF Ops: `btmon`, `btmgmt`, `scapy`, `aircrack-ng`,
  `hcxdumptool`, `hcxtools`, `hostapd`, `dnsmasq`, `wash`, `reaver`
- optional for Wi-Fi Ops: `hashcat`, `bully`, `hostapd-mana`, `kismet`,
  `tcpdump`, and wordlists under `/usr/share/wordlists` or
  `/var/lib/cinder/wordlists`
- optional for the MITM Console: `dsniff` (provides `arpspoof`) and `tcpdump`
  for capture
- optional for ONSLAUGHT: local wordlists under `/var/lib/cinder/wordlists` or
  `/usr/share/wordlists` (plain text or `.gz`); the built-in candidate list
  needs no extra file
- optional for NFC Ghost: `python3-spidev` and the Cap CC1101 accessory
  (ST25R3916 NFC front-end); seat the cap with the device powered off. The
  runtime SPI overlay is loaded automatically when `/dev/spidev0.2` is absent
- a monitor-capable USB Wi-Fi adapter is optional for Recon (the internal chip
  provides AP-only managed scans) and required for full client/probe capture
  and the Wi-Fi Attack Lab
- systemd

```sh
cd /path/to/cinder
sudo ./packaging/install.sh
sudo systemctl start cinder
```

The installer:

1. copies the app to `/opt/cinder`;
2. creates `/var/lib/cinder` and `/var/log/cinder`;
3. installs `/etc/systemd/system/cinder.service`;
4. masks the desktop display manager, `czctl` if present, and `getty@tty1`;
5. enables `cinder.service` on tty1;
6. when ZeroDesk is installed, prepares the headless Kali XFCE Wayland desktop
   (`kali-desktop.service`) used by ZeroDesk's Linux Desktop window.

It does not modify the kernel, firmware, partition table or boot config.

Check status and logs:

```sh
systemctl status cinder
journalctl -u cinder -f
```

Stop or disable:

```sh
sudo systemctl stop cinder
sudo systemctl disable cinder
```

Re-enable the desktop if you need it:

```sh
sudo systemctl unmask lightdm display-manager
sudo systemctl enable --now lightdm
```

Uninstall (keeps data):

```sh
sudo ./packaging/uninstall.sh
# add --purge to delete /var/lib/cinder and /var/log/cinder
```

## 1a. First boot wizard

If the device has no saved Wi-Fi, `cinder-setup.service` starts a temporary
**`Cinder-Setup`** access point. Its WPA2 password is generated for each
service start and printed to `journalctl -u cinder-setup`; join it from a
phone or laptop and open **`http://192.168.4.1`**.

The wizard collects:

- the real Wi-Fi SSID and password, and the device hostname;
- timezone;
- an optional web UI password and SSH public key for `kali`;
- whether the virtual web UI starts on boot;
- Filming-mode, hostname-masking and web-UI auto-blur defaults;
- an optional release-feed update check.

**Finish setup** joins the network, applies the preferences, restarts CINDER
and turns the setup AP off. Setup forms carry a per-session token. If Wi-Fi is
already configured, the service applies secure defaults and marks the device
provisioned without starting the AP.

## 2. From a checkout, without installing

Use this for development or to review the UI on a workstation:

```sh
python3 -m venv /tmp/cinder-venv
/tmp/cinder-venv/bin/pip install pillow numpy pytest
/tmp/cinder-venv/bin/python bin/cinder --sim
```

`--sim` never opens `/dev/fb0` or `/dev/input`. Add `--stdin` to type commands
into the simulator:

```
down
down
enter
sleep:0.3
esc
```

Commands: `up`, `down`, `left`, `right`, `enter`, `esc`, `tab`, `space`,
`backspace`, `delete`, `home`, `end`, `pageup`, `pagedown`, `text:hello`,
`key:r`, `ctrl:s`, `sleep:0.2`.

For a real window instead of the terminal simulator, use the separate virtual
device project:

**<https://github.com/sinXne0/cinder-virtual-cardputer>**

It runs the real Cinder UI, keeps its own per-user data directory, supports
Cinder OTA and firmware slots, and can use host radio hardware for Wi-Fi
monitor mode and Bluetooth. Active radio/host-changing actions are blocked by
default. IR and GPIO remain simulated.

Render documentation screenshots:

```sh
/tmp/cinder-venv/bin/python tools/render_screens.py
```

Run tests:

```sh
/tmp/cinder-venv/bin/python -m pytest
```

## 3. Controls

| Key | Action |
|---|---|
| Arrows | move / scroll / change a choice |
| `Z` `X` `C` `F` | arrows without Fn: Z=Left, X=Down, C=Right, F=Up |
| `Alt` + `Z/X/C/F` | cursor movement inside a text field |
| Enter | open, run or confirm |
| Esc | back; on Home it opens the session menu |
| Tab | next field or dialog choice |
| `/` | filter the current list |
| `r` | refresh a list or scan |
| `?` | key help |
| `Ctrl+Q` | quit the UI (console use) |
| Fn + Z/X/C/F | real arrow keycodes (still works) |
| Fn + H | help |
| Fn + J | screenshot (kernel `KEY_SYSRQ`) |
| Fn + Y/U | brightness down/up |

Menus and scrollable views treat plain `Z/X/C/F` as arrows. Text-entry screens
(prompts and the payload editor) keep those letters for typing; use
`Alt+Z/X/C/F` or the Fn arrows to move the cursor there.

On Home, left/right moves between cards in the current category and up/down
switches between **Field**, **Network**, **Tools** and **System**. The category
name and accent colour change with the deck.

**Settings → Virtual web UI** starts a browser mirror of the same screen with a
full virtual keypad. Open the URL from **Settings → Web UI address** on a
phone or laptop on the same network and open the web UI (open access by
default; password protection is optional, default `admin`; the first-boot
setup wizard keeps `admin` protection when left blank; the browser terminal
requires password protection). The CLI equivalent is
`python3 -m cinder --webui --webui-port 8081`. See
[docs/webui.md](webui.md).

**Settings → Filming mode** masks IPv4/IPv6 addresses, MAC/BSSIDs,
hostnames/domains and known access-point names on every screen. The status bar
shows **PRIVACY ON** with an amber frame while it is active. **Mask hostnames**
and **Auto-blur web UI** control the extra coverage; auto-blur turns masking on
while a browser is viewing the mirror and restores the previous state when it
disconnects.

Every destructive action is confirmed. Active actions show an `ACTIVE` badge
and require explicit confirmation before they can transmit.

## 4. First run

1. Home shows the category carousel (Field, Network, Tools, System) and a
   safety banner.
2. Open **Settings** and review **Scope enforcement** and **Scope allowlist**.
   Enforcement is on by default and the allowlist covers RFC1918 IPv4 ranges
   only. Turning enforcement off still requires confirmation for active
   actions. **Settings → Theme** switches between the built-in Cinder Default
   and Pager Amber themes, or any Pager-style folder under
   `/var/lib/cinder/themes/`.
3. Open **Recon** and choose **Start live recon**. It uses a monitor adapter
   when present for APs, clients and probe requests; otherwise it falls back to
   an AP-only managed scan on the internal Wi-Fi chip. **Cached AP snapshot**
   loads the existing NetworkManager scan without starting recon.
4. Open **ZeroDesk** to check the browser desktop service and its address,
   then open `http://<device-ip>:8686` from a phone or computer on the same
   network.
5. Open **Help / Recovery → Run diagnostics** to confirm the framebuffer,
   keyboard node, tools and storage.
6. Open **Payloads → Payload self-test → Dry run**. It should pass without
   sending traffic.
7. Open **Wi-Fi → Live scan**, highlight an access point and press Enter. The
   **Target Payloads** menu carries that AP's SSID, BSSID, channel, security
   and signal into every action.
8. **SCALPEL handshake** is the native target action. It is disabled unless a
   monitor-capable adapter is attached; the internal radio is managed/AP/IBSS
   only. Active mode sends a scoped deauth burst and requires typing
   `SCALPEL` to authorize; use it only on networks you own or have written
   permission to test.
9. Other payloads appear under the same target menu when their manifest
   declares `"targets": ["wifi"]`. They can read the AP context with
   `api.target()`.
10. Open the **Terminal** card on the home carousel, press `t`, or use
   **System → Terminal**, for a real Kali Linux login shell as the `kali` user.
   `Ctrl+Up` / `Ctrl+Down` scroll back.
11. **Payloads → BadUSB / Ducky scripts** is the USB HID keyboard path. Move the
   small switch above the **left USB-A** port **up/top (DEVICE)**, put a data
   cable in the **right USB-C** port, and run a script. Scripts are grouped into
   **Windows**, **Linux**, **macOS**, **Prank** and **General**. Live injection uses the
   normal ACTIVE confirmation click; nothing is typed. Transcripts go to
   `/var/lib/cinder/loot/ducky`. **Browser upload** opens a drag-and-drop page
   on port 8081 for `.duck`/`.txt` files, with a Windows / Linux / macOS /
   Prank / General destination selector, plus device-local webhook settings and
   manual transcript sharing. Start it explicitly with **Browser upload** and
   open the tokenized URL shown on Cinder (the page and its API require the
   session token; port 8081 or the next free port).
   This is CPython DuckyScript, not CircuitPython.

## 5. Runtime paths

| Path | Contents |
|---|---|
| `/opt/cinder` | application, built-in payloads, docs |
| `/var/lib/cinder` | settings, user payloads, captures, payload data |
| `/var/lib/cinder/loot/handshakes` | SCALPEL captures and hash exports |
| `/var/lib/cinder/loot/mitm` | MITM session logs, pcaps and crash-recovery state |
| `/var/lib/cinder/badusb/scripts` | user DuckyScript `.duck`/`.txt` files |
| `/var/log/cinder` | session logs (plain text) |
| `/var/lib/cinder/settings.json` | settings |
| `/var/lib/cinder/payloads` | user payload folders |

Repo mode uses `/tmp/cinder-data` unless `CINDER_DATA` / `CINDER_LOGS` are set.

## 6. Resource profile

CINDER is a single Python process that redraws only when state changes (with a
500 ms heartbeat). It does not start a browser, compositor or desktop. Payloads
are the only additional processes, and they are capped by memory, CPU, file
size and wall clock. Actual RAM, heat and battery impact still need a hardware
measurement; see [testing.md](testing.md).
