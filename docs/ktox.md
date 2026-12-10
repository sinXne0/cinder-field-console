# KTOX

**KTOX is an app in Apps**, installed beside RaspyJack. It is a standalone
fullscreen app: open it, use KTOX, close it with **Ctrl+Q**, and Cinder comes
back. It is not a Cinder Settings page, not a Tools card, and not a placeholder.

KTOX is the separate [KTOX / KTOx_Pi](https://github.com/wickednull/KTOX_Pi)
suite by **wickednull** (MIT). It is not bundled with Cinder. **The first time
you open the KTOX app it offers to install the suite**, then runs KTOX's own
menu.

## First launch

1. Update Cinder and restart it. The KTOX app entry is created automatically.
2. Open **Apps → KTOX**.
3. Press **OK / Enter** to install KTOX.
4. Wait for the fullscreen installer. It clones the suite, installs packages,
   creates tokens and installs the KTOX app.
5. KTOX's own 128×128 menu opens on the Cardputer.
6. **Ctrl+Q** closes KTOX and returns to Cinder.

The installer needs network access and root. It does not run KTOX's full
`install.sh`: it does not enable the Waveshare LCD unit, Nexmon, root SSH,
autologin, Loki or the SDR suite.

If the install fails, the screen shows the last lines and lets you retry with
**OK** or exit with **Esc**. Full logs:

```text
/tmp/ktox-install.log
/tmp/ktox-app.log
```

## What the app does

- Runs KTOX's own 128×128 menu fullscreen on the Cardputer.
- Scales the menu to 320×170 and shows a small status/help panel.
- Sends the Cardputer keys to KTOX's Unix input socket.
- Starts/stops KTOX's device loop with the app; closing the app stops it.
- The optional KTOX WebUI (port 8080) remains available as a separate service.

Cinder does not reimplement KTOX or patch its 80k-line codebase.

## Install details

The in-app installer clones `KTOX_Pi` to `/root/KTOX_Pi`, copies the runtime to
`/root/KTOx`, installs core apt/pip packages, creates the WebUI tokens and
writes `ktox-device`/`ktox-webui` units. It also creates `/root/Raspyjack` as
a payload-compatibility symlink when possible.

KTOX targets **Kali Linux ARM64**. Its main hardware target is a Raspberry Pi
Zero 2W with a Waveshare 1.44" LCD HAT. On a Cardputer Zero, the headless
menu, WebUI and payloads are the usable path; the Waveshare LCD HAT and GPIO
joystick are not present.

The optional WebUI can be started later:

```sh
systemctl start ktox-device ktox-webui
systemctl status ktox-device ktox-webui
```

KTOX's WebUI is `http://<device-ip>:8080/`; Cinder's web UI is 8081.

## The native app

The app entry is:

```text
/usr/local/bin/ktox-app
/usr/share/APPLaunch/applications/ktox.desktop
```

It appears in **Apps** beside RaspyJack and other APPLaunch apps. Cinder
recreates the entry on startup if it is missing. There is no Cinder Tools or
Settings KTOX page.

The native app runs KTOX's **own 128×128 menu** fullscreen on the Cardputer:

- It starts `ktox_device_root.py` with tiny GPIO/LCD/`rj_input` shims.
- KTOX writes frames to `/dev/shm/ktox_last.jpg`; the app scales them to
  320×170 and draws a small status/help panel.
- The Cardputer keys are sent to KTOX's Unix input socket
  (`/dev/shm/ktox_input.sock`).

| Cardputer key | KTOX button |
|---|---|
| Arrow keys / Z X C F | UP, DOWN, LEFT, RIGHT |
| Enter / Space | OK |
| Esc | KEY1 (back) |
| Tab | KEY2 (home) |
| Backspace / Delete | KEY3 (stop/exit payload) |
| Ctrl+Q / Ctrl+C | exit the native app |
| Esc Esc | exit the native app (first Esc is KTOX back) |

The native app requires root and uses `sudo -n` when launched as the `kali`
user. If passwordless sudo is not configured, launch it from a root session or
use the KTOX WebUI instead.

It is a **menu/remote-control bridge**. Text-heavy prompts and full payload
output still belong in the KTOX WebUI or an SSH session. KTOX remains outside
Cinder's radio arbiter.

Closing the app kills the whole KTOX process group, not just the parent. If
KTOX exits on its own, the app auto-closes back to Cinder after two seconds.
An 8-second watchdog force-exits and kills the KTOX group if a cleanup ever
stalls, so Cinder cannot stay paused behind a dead app.

## Open the KTOX WebUI

The optional KTOX WebUI runs on:

```text
http://<device-ip>:8080/
```

KTOX has its own login/token page. The shared token is in:

```text
/root/KTOx/.webui_token
```

It is a separate service, not required for the native app.

The KTOX WebUI is its own virtual pager: live LCD mirror, virtual gamepad,
payload browser/IDE, loot browser and system panels.

### Ports

| Service | Port |
|---|---:|
| KTOX WebUI | 8080 |
| Cinder virtual Cardputer | 8081 |
| Wi-Fi Ops dashboard | 8090 |
| DarkCard `darkcard-web` | 8080 |

KTOX and Cinder can run together because they use different ports. If
`darkcard-web.service` already owns 8080, stop it before starting KTOX:

```sh
systemctl --user stop darkcard-web.service
systemctl --user disable darkcard-web.service
```

## Safety and the radio

KTOX includes ARP/MITM, Wi-Fi, Bluetooth, DoS, credential-capture,
evil-portal and other active tools. Use it only on networks and clients you
own or have **written authorization** to test.

KTOX runs **outside Cinder's radio arbiter**. The Cinder app:

- refuses to start KTOX services while Cinder owns the radio lease;
- requires a confirm click before starting the WebUI;
- never starts a KTOX attack itself;
- shows the KTOX token and a warning to stop Cinder Recon/Attack Lab first.

If you launch a KTOX Wi-Fi attack, **stop KTOX before resuming Cinder Wi-Fi
work**. Cinder's panic stop (`Ctrl+X`) releases Cinder's own jobs and leases;
it does not stop KTOX. Use the app's stop action or:

```sh
sudo systemctl stop ktox-webui ktox-device ktox
```

## Loot

KTOX writes under `/root/KTOx/loot/`. KTOX loot lives under `/root/KTOx/loot/`; recent
files and previews text-like outputs. Binary captures should be downloaded
through KTOX's own WebUI or SSH.

## Status

The optional service status is available with:

- install path and version
- WebUI URL and token
- `ktox-device`, `ktox-webui`, `ktox`, `ktox-with-m5`, `ktox-sdr` states
- `nmap`, `aircrack-ng`, `hostapd`, `dnsmasq`, `php`, `hashcat`, `tshark`,
  `Responder` and `scapy` presence
- the loot path and the radio-arbiter warning

Use `systemctl status` and the app's install log for live diagnostics.

## Tests

`tests/test_ktox.py` covers discovery and version parsing, loot listing and
safe previews, status/capability output, refusing to start while Cinder owns
the radio, service start/stop logging and KTOX screen construction.
