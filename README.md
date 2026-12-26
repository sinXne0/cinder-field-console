
# CINDER — Field Console

A keyboard-first, target-aware security-testing console for the **M5Stack
CardputerZero**. CINDER is an independent project: it is not an extension of
any earlier firmware 

> **Cinder OS 0.1.0 image:** a complete bootable Kali-based CardputerZero image
> with Cinder as the system shell is available at
> **[darkseclabs.com/cinder-os](https://darkseclabs.com/cinder-os/)**.
> 5.52 GiB compressed (18.8 GiB raw) · 32 GB+ microSD · Cinder 0.42.3
> (updates to 0.66.0+ over the air) · SHA-256
> `38917a5154914db8786a6d67e2ced49bf151cfc221300f84219ae65fe696c55c`.
> See [Install the Cinder OS image](#install-the-cinder-os-image) for the full
> flash and first-boot steps.

> **Hardware status:** CINDER 0.3.0 has been booted on a physical
> **M5Stack CardputerZero** (CM0 Rev 1.0). Cold boot to the dashboard, the
> 320×170 panel, the TCA8418 keyboard (Z/X/C/F arrows without Fn, plus a Sym
> symbol layer), Wi-Fi (cached + continuous live scan), Bluetooth, IR receive,
> audio playback, battery, RTC, USB, GPIO/I²C, logs and the payload dry run
> were exercised on the device. The 0.5.x target-payload flow is host-tested.
> Camera capture is unavailable on this image/unit, and IR send needs a lircd
> remote database. See [docs/compatibility.md](docs/compatibility.md) and
> [docs/testing.md](docs/testing.md) for exactly what was and was not tested.

At boot, an ARASAKA-themed rain splash plays. The dashboard itself uses one
static ember-fox image behind the carousel, so no rain simulation or particle
updates run while Cinder is idle.

![CINDER dashboard with static ember background](docs/screenshots/34-home-static.png)

> **Current release: 0.83.0** — third whole-device audit hardening release.
> Hardens web Host/Origin validation, login concurrency limits, web terminal
> process lifetime, payload scope/logging, privacy wrapping, corrupt-state
> handling, BSSID scope, radio leases/permissions, default-route adapter
> protection, WIDS bounds, parser crashes and HTTPS/TLS server handshakes.
> See [CHANGELOG.md](CHANGELOG.md).

## What it is

- A 320×170 framebuffer UI written in Python. No X, no Wayland, no desktop.
- A separate **Virtual CardputerZero** desktop app for people without hardware
  and for contributors: it runs the real Cinder UI, can OTA-update Cinder inside
  a virtual device, manages custom firmware slots and can use host USB radio
  adapters for Wi-Fi monitor mode and Bluetooth. See
  [cinder-virtual-cardputer](https://github.com/sinXne0/cinder-virtual-cardputer).
- A category carousel grouped into **Field**, **Network**, **Tools** and
  **System**. Left/right picks a card in the current category; up/down changes
  category. Field holds Wi-Fi scan (live scan → target → payloads), **Recon**
  (passive AP/client/probe mapping with a monitor adapter, or an AP-only managed
  scan on the built-in Wi-Fi chip), **Pwnagotchi** (the maintained upstream
  Pwnagotchi runtime with bettercap), Bluetooth (active
  BLE/Classic recon, defensive adapter posture, paired inventory and
  new-device baseline), LoRa, RF Ops, **Wi-Fi Spectrum** and Planes. Network, Tools and System hold
  the remaining utilities, terminal, payloads, hardware I/O, logs, settings and
  recovery tools.
- A local **Cinder Pet** companion in its own **PET** section: an animated
  charcoal ember-fox with hunger, energy, bond, curiosity, care actions,
  timed strike training, XP/levels, goals, a private category-only journal,
  rare idle moments, cosmetics, four practice-drone skins, optional sounds and
  offline progress. All pet assets and saves stay on the device.
- **Pager-style themes** in Settings → Theme: a theme folder contains
  `theme.json`, JSON components/layers, templates and PNG assets. Built-ins are
  **Cinder Default** and **Pager Amber**; user themes go in
  `/var/lib/cinder/themes/`. **Settings → Dashboard background** switches
  between the static ember-fox art and the theme background. The art is one
  cached 320×170 PNG, rebuilt with `tools/make_home_background.py`. See
  [docs/themes.md](docs/themes.md).
- A **Kali Linux terminal** PTY, running as the `kali` user with the normal
  Kali PATH and profile. Open the **Terminal** card on the home carousel, press
  `t`, or use System → Terminal; `Ctrl+Up` / `Ctrl+Down` scroll back.
- Linux/macOS **network inventory** DuckyScript payloads that run offline in
  the target terminal, with no passwords, PSKs, tokens or keychain data.
- A target payload menu on every scanned AP. **SCALPEL** is the native
  handshake-capture action; Python payloads can declare
  `"targets": ["wifi"]` and receive the AP context through `api.target()`.
- A **BadUSB / Ducky** section in Payloads with a CPython DuckyScript
  interpreter, editable user scripts and a USB HID keyboard gadget.
- A small Python payload runtime with manifests, a documented SDK, dry-run,
  timeouts, memory limits, cancellation and local logs. Payloads are grouped
  by workflow: Wireless, Recon/OSINT, Network, IoT, Hardware and System.
- A signed **Payload Hub** catalog, browsable and installable on the device.
  Anyone can propose a payload by opening a pull request under `payloads/`;
  maintainers review it, rebuild and sign the catalog. See
  [CONTRIBUTING.md](CONTRIBUTING.md) and [docs/payload-hub.md](docs/payload-hub.md).
- **Filming mode** in Settings for filming and screenshots. It masks IPv4/IPv6
  addresses, MAC/BSSIDs, hostnames/domains and learned access-point names with a
  shaded run. Operator-entered SSIDs are added to the mask list too. The top bar
  shows **PRIVACY ON** with an amber frame, and **Auto-blur web UI** turns the
  mask on while a browser is viewing the mirror. The SSID list is in memory only
  and never written to disk.
- **ZeroDesk** module: manages the third-party `zerodesk-cp0` browser
  desktop, shows its local address and can update it. ZeroDesk is an
  independent Store app; Cinder does not build it. It opens on a phone or
  computer at `http://<device-ip>:8686` or `http://zerodesk.local`.
- **LAN Ops** module for the USB Ethernet adapter: link/IP/gateway status,
  `arp-scan` host discovery, top-port `nmap` scans, `enum4linux` SMB/NetBIOS
  enumeration, Responder LLMNR/NBT-NS/mDNS poisoning or passive analysis,
  `tcpdump` captures, NetExec SMB/SSH credential tests, remote command
  execution, payload upload + run, and SMB relay-candidate discovery. All
  active actions stay on the wired interface, require scope confirmation, and
  write to `/var/lib/cinder/loot/lanops`. Passwords are redacted from saved
  LAN output.
- **Cinder NetPoison** (Network) extends the wired LAN lab with rogue IPv6
  router advertisements, DHCPv6 DNS, a WPAD/DNS-rebinding PAC lab, NTLMv1/v2
  hash export for hashcat `5500`/`5600`, and an SMB relay chain screen linking
  candidate discovery, Responder capture, hash export and
  `impacket-ntlmrelayx` (SOCKS or direct mode). Active senders require scope
  and confirmation; output is kept under `/var/lib/cinder/loot/netpoison`.
- **RF Waveform Bench** — Sub-GHz captures and raw IR `mode2` recordings open
  a waveform viewer with protocol/code analysis, frame/repeat counts, zoom,
  timing-jitter and repeat resend profiles. Captures can be compared
  side-by-side, and a captured fixed-code PWM family can be swept with
  per-variant confirmed sends.
- **MITM Console** for authorized LAN testing: pick a managed interface, target
  and gateway, poison both directions with `arpspoof`, watch the packet summary
  live on screen with `t`, optionally capture the forwarded traffic to a pcap,
  harvest cleartext logins and HTTP URLs with `dsniff`/`urlsnarf`, triage them
  into deduplicated **Harvest hits**, summarize a capture with passive
  `tshark` **Capture intel** (DNS/SNI/HTTP/JA3), and forge DNS answers with
  `dnsspoof`. LAN Ops can hand a discovered host straight in with the target,
  interface and gateway prefilled. Restores IPv4 forwarding when the session
  stops. Scope and a single confirm click gate the start. See
  [docs/mitm.md](docs/mitm.md).
- **ONSLAUGHT** (Network) is a scoped HTTP login-storm cockpit for authorized
  login testing. It discovers an HTML login form (hidden fields/CSRF and
  submit buttons included), tests built-in or local wordlist candidates one
  request at a time, and animates the run with a rotating vault dial,
  digital-rain candidate stream and attack-pulse waveform. Auto-detection uses
  a baseline failed login; an optional success keyword overrides it. Stops on
  HTTP 429 or three unreachable tries. Scope + one **Breach** confirm click
  gate every launch; a successful credential is saved locally under
  `loot/onslaught` with mode 0600. Works over the internal Wi-Fi with no
  monitor adapter. See [docs/onslaught.md](docs/onslaught.md).
- **AFTERMATH** (Network) is the authenticated follow-up to ONSLAUGHT. Press
  `a` on a breach result (or load the latest breach) and it logs in once, then
  crawls the same-origin authenticated area with read-only GET requests. Forms
  are recorded but never submitted; logout links, assets and external hosts
  are skipped. A live node map, page stream and risk ledger surface admin,
  config, upload and password forms, and the sitemap is saved locally under
  `loot/aftermath` with mode 0600. Scope + one **Map** confirmation gate the
  start. See [docs/aftermath.md](docs/aftermath.md).
- **NFC GHOST** (Field) drives the ST25R3916 NFC front-end on the Cap CC1101:
  read NFC-A UID/ATQA/SAK, dump Type 2 (NTAG/Ultralight) memory, decode NDEF
  Text/URI/MIME/WiFi records, save local profiles, clone Type 2 user memory or
  write custom NDEF payloads to another tag, and emulate a saved Type 2 card
  as a passive NFC-A listener. The card cockpit shows a chip/contactless card
  with field rings, tag dossier and scrolling hex memory. Every RF/write
  action asks for confirmation; profiles stay in `loot/nfc` (0600). MIFARE
  Classic dumps remain available through the stock RFID app shortcut (`o`).
  See [docs/nfc.md](docs/nfc.md).
- **Wi-Fi Posture Audit** (Field / Wi-Fi) grades each AP from cached scan IEs:
  WPA3/SAE, WPA2/WPA3 transition mode, PMF required/optional/off, WPS, legacy
  WPA/TKIP/WEP, 802.11r/k/v hints and Wi-Fi 6/7 (HE/EHT/MLO). Passive cached
  refresh or a confirmed active scan, exportable to `loot/posture`. See
  [docs/posture.md](docs/posture.md).
- **BLE GATT Lab** (Tools / Bluetooth): scan for BLE devices, connect through
  the bundled Bumble stack, enumerate services/characteristics/descriptors,
  read values, write hex payloads, subscribe to notifications and save local
  profiles under `loot/gatt`. Writes and subscriptions are confirmed and
  `bluetoothd` is restored on disconnect. See [docs/gatt.md](docs/gatt.md).
- **Field Flow 0.80**: **Settings → Workspace profile** switches between
  Field, Lab, Passive and Travel presets (privacy, monitor wardrive, auto-upload
  and motion). **Mission & Report** (Field) starts a named mission/case, keeps
  timestamped redacted notes and exports a report ZIP (Markdown, HTML, manifest,
  timeline and hashed loot index) under `loot/reports`. **Jobs centre**
  (`Ctrl+J`, or System) lists active/recent jobs with progress, cancel and
  output. See [docs/workflows.md](docs/workflows.md).
- **Cinder Doctor / Setup / Caps 0.80**: consolidated self-checks across
  display/input, storage/thermal/battery, radios, toolchain, upload queue,
  API keys, web UI, OTA health and recent errors, each with an action. The
  **Setup wizard** walks hardware, Wi-Fi, GPS, keys, toolchain, theme, web UI
  and diagnostics. **Caps / HATs** shows cap/radio detection and power rails.
  **Config backups** export/restore settings, scope, baselines, themes and
  mission metadata without secrets (restore validates ZIP paths and size).
  **Encrypted vault** locks loot files with OpenSSL AES-256-CBC + PBKDF2.
  **Licenses / SBOM** lists components and notices.
- **Payload Hub 2.0**: installed/update version badges, changelog and
  requirements views, preflight checks that block installs with missing tools
  or payloads, install confirmation showing scopes/requirements/notes, and
  uninstall with scope-grant revocation.
- **OTA 0.80**: stable/beta channel selection (`version.json` /
  `version-beta.json`), release-notes view from the signed manifest, explicit
  opt-in **Apply on charger** (rate-limited, verified, auto-rollback on failed
  verification), rollback showing the backup version, and
  `tools/check-release.py` for release metadata validation.
- **Toolchain 0.80**: per-tool self-tests (`s`) and a confirmed source-build
  helper (`b`, plus Source-build helper screen) for hashcat, hcxdumptool,
  hcxtools, rtl_433 and bettercap.
- **Web parity 0.80**: web UI settings panel (`GET/POST /api/settings`),
  server-sent status events (`/api/events`), installable PWA manifest and
  service worker, config backup export/import and diagnostics ZIP exports,
  plus the existing full mirror/keypad/file manager. See
  [docs/webui.md](docs/webui.md).
- **Design system 0.80**: shared badge/meter/key-value/section primitives in
  `cinder/ui/components.py` and the built-in **Cinder Daylight** theme. See
  [docs/themes.md](docs/themes.md) and [docs/performance.md](docs/performance.md)
  for the performance budgets.
- **Crash recovery 0.80**: the top-level handler writes a redacted
  `logs/crash/crash-*.txt` report, attempts a diagnostics bundle, records a
  recovery notice for the next start, and error Output screens offer `d` to
  generate diagnostics. See [docs/diagnostics.md](docs/diagnostics.md).
- **Auto-upload / retention** (Settings): optionally queue finished recordings
  on stop and upload when on Wi-Fi + charger; delete uploaded CSVs older than
  N days or keep total CSV storage under a MiB cap.
- **Wardrive CSV tools** (Wardrive files → `C`): streaming summary/export,
  merge sessions with dedupe, compact/dedupe files, strip BLE rows into
  Wi-Fi-only copies, remove BLE-only files, and apply retention.
- **Diagnostics bundle** (System): one-button redacted ZIP containing versions,
  toolchain status, capabilities, radio state, upload ledger/queue summary,
  settings, activity and session log tails for troubleshooting. See
  [docs/diagnostics.md](docs/diagnostics.md).
- **Toolchain Health** (System): audits versions of the external tools Cinder
  drives (hcxtools/hcxdumptool 8.x, hashcat 8.x, BlueZ, nmap, tshark, rtl_433,
  and more), flags missing/outdated packages, and runs confirmed apt install or
  upgrade with live output. hcxtools 8 `WPA*03`/`WPA*04` FT-PSK hash lines are
  detected before cracking and require hashcat 8+. See
  [docs/toolchain.md](docs/toolchain.md).
- **Rogue AP / WIDS** (Field / Wi-Fi): save a baseline of known BSSIDs and get
  alerts for evil-twin candidates, security downgrades, SSID/channel changes
  and mixed-security SSID clusters. With a monitor-capable USB adapter, passive
  monitor WIDS also counts deauth/disassoc floods and watches rogue beacons.
  See [docs/wids.md](docs/wids.md).
- **AFTERMATH API surface** (Network): in addition to the HTML sitemap, the
  read-only crawl extracts endpoints from JS bundles and inline scripts, parses
  OpenAPI/Swagger documents and probes detected GraphQL endpoints with a GET
  introspection query. Press `a` for the API view; the sitemap JSON includes
  the API endpoints, docs and schema summary. See [docs/aftermath.md](docs/aftermath.md).
- **IoT / Matter discovery** (Network): confirmed mDNS DNS-SD query burst for
  Matter, Thread Border Router (`_meshcop`), HomeKit, Cast, printers and other
  LAN services, with TXT record decoding and `loot/iot` export. See
  [docs/iot.md](docs/iot.md).
- **RF Sensors** (Field): passive `rtl_433` decoding for 315/433/868/915 MHz
  weather stations, TPMS, remotes, contacts and meters on an RTL-SDR dongle,
  with band switching, per-device latest readings and `loot/rf433` export. See
  [docs/rfsensors.md](docs/rfsensors.md).
- **Store** module: launches the original CardputerZero AppStore natively on
  the device framebuffer, the same app the stock firmware opens. Store tools
  (QR sign-in, permissions, package repair, background installs and service)
  live under **System → Store tools**. The browser store remains at
  `http://<device-ip>:8686/store`.
- **Apps** module: installed launcher apps, categories, desktop/exec details,
  **Launch on device** for native apps (CINDER pauses while the app owns the
  panel) and an Open in ZeroDesk action. **Store** module: Store address,
  one-time sign-in QR, installed apps, cache-permission repair and ZeroDesk
  service state. A **Planes** tile opens Planes Overhead directly; CINDER
  pauses its own drawing while the native app owns `/dev/fb0`.
- Ported Pager tools: **GITGREP**, **PHONEPHREAK**, **IoTJACK Recon**,
  **MIRRORCAST**, the token-gated **PWRLVL9000** web console, **FTKRACK** and
  **SHARD** (both need a monitor adapter), with loot kept in the payload's
  private data directory. SHARD is a separate GPLv3 payload; CINDER itself
  remains MIT. See [docs/ported-payloads.md](docs/ported-payloads.md).
- New payload batch from **[Hackazillarex](https://github.com/Hackazillarex)**:
  **ZillaScan**, **SMB Spy**, **NetHunter**, **Net Worm** and **Responder**,
  adapted to Cinder's payload runtime. Credit and upstream links are in
  [Credits](#credits).
- **System → Loot** browses the local loot tree, previews text/hex, deletes
  files with confirmation and shows the on-device path. The web UI can export
  the whole tree as a ZIP. See [docs/loot.md](docs/loot.md).
- **Mission Control** (Field) shows GPS, receiver identity, Wi-Fi adapters,
  Nightrider, Recon, Pwnagotchi, upload queue and battery/temperature/disk in
  one live screen. **Adapters** lists Wi-Fi, Bluetooth and USB serial receivers
  with prepare-monitor and restore-managed actions.
- **Monitor-mode wardrive** can use a spare USB adapter for passive
  hidden/client/probe capture, with automatic managed-scan fallback. Toggle in
  Settings → Monitor-mode wardrive.
- **GPS diagnostics** shows receiver model/baud, fix state, satellite and
  constellation counts, antenna mode, search timer, position and an NMEA view.
  gpsd auto-starts when USB/cap GPS appears, USB receivers prefer stable
  by-id/by-path identity, and **Wardrive start on fix** avoids empty CSVs.
- Failed wardrive uploads with rows enter a persistent **upload queue** and
  retry WiGLE and WDGWars independently when internet returns. Stopping a
  session shows a summary and saves a `.summary.json` beside the CSV.
- **Command palette** on `Ctrl+K` / `F2` (or `s` / `/` on Home) searches
  modules, actions, loot files, session logs and wardrive CSVs and opens them
  directly. The terminal keeps its own Ctrl+K binding.
- **Activity centre** on `Ctrl+N` / `F3` collects recent uploads, updates, radio
  and storage events with an unread badge on Home.
- **System → Health & storage** shows temperature, battery, memory, disk,
  service state, per-area storage usage and safe cleanup actions.
- The **web UI** includes a live Mission Control panel with GPS/adapters/queue
  status, one-click **Restart GPS** and **Retry uploads**.
- Over-the-air updates from a self-hosted release feed, with free-space
  preflight, staged extraction, install verification and automatic rollback
  (see below).
- Passive by default. Anything that transmits or changes hardware is labelled
  `ACTIVE` and requires explicit confirmation. Scope enforcement is on by
  default and can be toggled in Settings, but confirmation is always required.
  SCALPEL active mode additionally requires typing `SCALPEL`.
- Local-only logs. No telemetry, no cloud, no background activity. Every
  transmitting action is operator-initiated and confirmed; SCALPEL and the
  ported FTKRACK payload are the explicit wireless-attack paths.

## Screens

| | |
|---|---|
| ![Wi-Fi](docs/screenshots/03-wifi.png) | ![Network](docs/screenshots/05-network.png) |
| ![Payloads](docs/screenshots/06-payloads.png) | ![Settings](docs/screenshots/13-settings.png) |
| ![Active confirmation](docs/screenshots/17-active-confirm.png) | ![Help](docs/screenshots/14-help.png) |
| ![ONSLAUGHT running](docs/screenshots/41-onslaught-running.png) | ![ONSLAUGHT breached](docs/screenshots/42-onslaught-breach.png) |
| ![AFTERMATH running](docs/screenshots/43-aftermath-running.png) | ![AFTERMATH pivot ready](docs/screenshots/44-aftermath-pivot.png) |
| ![NFC Ghost card](docs/screenshots/45-nfc-ghost-card.png) | ![NFC Ghost emulating](docs/screenshots/47-nfc-ghost-emulating.png) |

The browser mirror and virtual keypad are shown in
[docs/screenshots/25-virtual-web.png](docs/screenshots/25-virtual-web.png).

## Install

CINDER installs on top of an existing Kali Linux CardputerZero. It is an
application, not an operating-system image: if the device is still on stock
firmware, boot a CardputerZero Kali image first. CINDER does not flash the SD
card or change the kernel, firmware or boot configuration, and it updates in
place with OTA.

### Requirements

- CardputerZero booting Kali Linux with a shell (the tested release is Kali
  Rolling 2026.3 with the CardputerZero graft)
- systemd
- Python 3.9+ and Pillow: `python3`, `python3-pil`
- `git` to fetch the source
- optional: `python3-numpy` for a faster framebuffer path

Optional packages for LoRa, IR, RF Ops, Wi-Fi Ops and monitor-capable USB
adapters are listed in [docs/install.md](docs/install.md). CINDER runs without
them and reports a missing tool instead of faking success.

### 1. Get the source

```sh
git clone https://github.com/sinXne0/cinder-field-console.git
cd cinder-field-console
```

A source tarball from the releases page works the same way.

### 2. Install the dependencies

```sh
sudo apt update
sudo apt install -y git python3 python3-pil python3-numpy
```

On a stock CardputerZero Kali image most of these are already present.

### 3. Install and start

```sh
sudo ./packaging/install.sh
sudo systemctl start cinder
```

The installer:

1. copies the application to `/opt/cinder`;
2. creates `/var/lib/cinder` and `/var/log/cinder`;
3. installs and enables CINDER's systemd units (`cinder`, first-boot
   `cinder-setup`, boot splash, clean, RaspyJack guard and ZeroDesk helper);
4. masks the desktop display manager, `czctl` (Kali Cyberdeck Edition) and
   `getty@tty1`;
5. enables CINDER on tty1;
6. applies safe OS tuning (`gpu_mem=64`, log retention, root `noatime`);
7. prepares the headless Kali desktop only when ZeroDesk is installed.

Reboot once after the first install so `gpu_mem=64` takes effect:

```sh
sudo reboot
```

### 4. First boot and Wi-Fi

CINDER comes up fullscreen on tty1. If the device has no saved Wi-Fi, the
first-boot setup service starts a temporary access point:

1. On a phone or laptop, join **`Cinder-Setup`**. The WPA2 password is
   generated per setup-service start and printed by
   `journalctl -u cinder-setup` (the device's **Wi-Fi** screen is the simpler
   path when you have the console in hand).
2. Open **`http://192.168.4.1`**.
3. Enter the Wi-Fi SSID, password and device name.
4. In the same wizard, set the timezone, an optional web UI password and SSH
   public key, choose whether the web UI starts on boot, and pick the privacy
   defaults (Filming mode, hostname masking and auto-blur for the web UI).
5. Leave **Check the release feed** enabled to see whether a newer CINDER is
   available, then finish.

The device joins that network, applies the preferences, restarts CINDER and the
setup AP turns off. If Wi-Fi is already configured, the setup service applies
secure defaults and marks the device provisioned without starting the AP. You
can also configure Wi-Fi from the **Wi-Fi** screen on the device.

### 5. Check the install

```sh
systemctl status cinder
journalctl -u cinder -f
```

On the device, **Help / Recovery → Run diagnostics** checks the framebuffer,
keyboard, tools and storage. Open **Settings → Virtual web UI** to read the
browser mirror address (`http://cinder.local:8081`; open access by default,
optional password protection).

### 6. Update or remove

Update in place with **System → Updates** on the device; settings, payloads and
loot are kept.

```sh
# remove CINDER, keep settings and loot
sudo ./packaging/uninstall.sh

# remove everything, including /var/lib/cinder and /var/log/cinder
sudo ./packaging/uninstall.sh --purge

# restore the desktop afterwards, if you want it
sudo systemctl unmask lightdm display-manager
sudo systemctl enable --now lightdm
```

Full details, including optional packages and the base-image notes, are in
[docs/install.md](docs/install.md). If CINDER does not start, see
[docs/troubleshooting.md](docs/troubleshooting.md).

## Run from a checkout (host simulator)

```sh
python3 -m venv /tmp/cinder-venv
/tmp/cinder-venv/bin/pip install pillow pytest
/tmp/cinder-venv/bin/python bin/cinder --sim
/tmp/cinder-venv/bin/python -m pytest
/tmp/cinder-venv/bin/python tools/smoke_flow.py
/tmp/cinder-venv/bin/python tools/render_screens.py
```

`--sim` never opens `/dev/fb0` or `/dev/input`; it is safe on a workstation.

## Virtual CardputerZero

The full virtual device lives in its own repository:

**<https://github.com/sinXne0/cinder-virtual-cardputer>**

It runs the real Cinder application in a desktop window and adds:

- **Cinder OTA updates** inside the virtual device, with rollback;
- firmware slots for Cinder releases, custom Cinder checkouts and source
  tarballs;
- external QEMU/emulator slots for user-supplied OS or firmware images;
- optional **host radio mode** for real Wi-Fi monitor mode, Bluetooth and radio
  adapters on the host;
- screenshots and a per-user data directory.

```sh
git clone https://github.com/sinXne0/cinder-virtual-cardputer.git
cd cinder-virtual-cardputer
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
python -m cinder_virtual
```

Active radio and host-changing actions are blocked by default; `--allow-active`
is for isolated test hosts only. IR and GPIO remain simulated because a laptop
usually has neither. See the repository README and
[docs/firmware.md](https://github.com/sinXne0/cinder-virtual-cardputer/blob/main/docs/firmware.md).

![CINDER in the Virtual CardputerZero window](docs/screenshots/40-virtual-cardputer.png)

## Virtual Cardputer web UI

Cinder can show the live device screen in a browser and take key input from it.
The page uses the real Cardputer Zero shell artwork with the live screen and
printed keys overlaid at their exact positions. It is the same framebuffer,
menus, jobs, confirmations and radio state — not a second console.

On the device, open **Settings → Virtual web UI** to start it, then
**Web UI address** to read the URL and password status. The web header also has
**SETTINGS** for shell colour, loot ZIP export and the Kali terminal page. Or
start it from the CLI:

```sh
python3 -m cinder --webui --webui-port 8081
```

The URL is `http://<device-ip>:8081/`. Open access is the default, so the
Store and screen mirror work without a password; enable **Settings →
Password protection** to require one (default **`admin`**). The browser Kali
terminal requires password protection to be enabled. The first-boot setup
wizard keeps `admin` protection when its password field is left blank. The page
has the full keypad, symbol and function layers, modifier latching and a
computer-keyboard path. `Ctrl+Q` cannot quit Cinder from the browser. See
[docs/webui.md](docs/webui.md).

Port `8080` belongs to the separate DarkCard `darkcard-web.service`; Cinder
defaults to `8081`. The Cinder page header says **CINDER // VIRTUAL
CARDPUTER**. If you see **DARKCARD** or **RaspyJack**, you opened the old 8080
service; use the exact URL from **Settings → Web UI address**.

## Wi-Fi Spectrum

**Field → Wi-Fi Spectrum** is a Wi-Fi channel analyzer. It loads a cached scan
and a passive `iw survey dump` snapshot as soon as it opens, so you see
2.4 GHz/5 GHz activity immediately without transmitting.

It blends AP signal strength with real **channel airtime busy %**, noise floor,
AP/client counts, BSS Load, channel width and security. It recommends the best
1/6/11 channel, flags interference and congested channels, **L** opens the
channel table and **A** lists every AP. **S** starts a live scan (confirmed),
**B** switches band, **H** changes the monitor hop dwell, **F** freezes and
**E** exports CSV+JSON.

The internal radio is **2.4 GHz managed-only** and cannot monitor or see 5 GHz.
With a monitor-capable USB adapter, live mode uses monitor capture and channel
hopping, and 5 GHz appears only if that adapter reports it.

If `rtl_power` and an RTL-SDR dongle are installed, **M** switches to a real
frequency sweep for FM, airband, 433/868/915 MHz or 2.4 GHz. See
[docs/spectrum.md](docs/spectrum.md).

![Wi-Fi Spectrum](docs/screenshots/30-spectrum.png)

## Install the Cinder OS image

A complete, bootable **Cinder OS 0.1.0** image is available:

**<https://darkseclabs.com/cinder-os/>**

| | |
|---|---|
| Base | Kali GNU/Linux 2026.3 + CardputerZero |
| Cinder | 0.42.3 (updates to 0.66.0+ over the air) |
| Raw image | 18.8 GiB |
| Compressed | 5.52 GiB (`.img.zst`) |
| Card | 32 GB+ microSD |
| SHA-256 (`.img.zst`) | `38917a5154914db8786a6d67e2ced49bf151cfc221300f84219ae65fe696c55c` |

You need a 32 GB or larger microSD card, a card reader, and either
[balenaEtcher](https://etcher.balena.io/) or `zstd` plus `dd`. Writing the
image erases the selected card; double-check the target before you start.

### 1. Download and verify

Download the compressed image and its checksum from the page above, then
verify the file before writing it:

```sh
sha256sum cinder-os-0.1.0.img.zst
# expected:
# 38917a5154914db8786a6d67e2ced49bf151cfc221300f84219ae65fe696c55c
```

On macOS use `shasum -a 256 cinder-os-0.1.0.img.zst` instead.

### 2. Decompress

```sh
zstd -d cinder-os-0.1.0.img.zst
```

This produces `cinder-os-0.1.0.img` (18.8 GiB). Install `zstd` first if it is
missing (`sudo apt install zstd` or `brew install zstd`). On Windows, 7-Zip or
the official `zstd` build can decompress the file.

### 3. Write the card

**Graphical (recommended):** open balenaEtcher, choose
`cinder-os-0.1.0.img`, select the microSD card, and click **Flash**. Etcher
verifies the write automatically. Eject the card when it finishes.

**Linux command line:**

```sh
lsblk -o NAME,SIZE,MODEL
sudo umount /dev/sdX?* 2>/dev/null || true
sudo dd if=cinder-os-0.1.0.img of=/dev/sdX bs=4M conv=fsync status=progress
sync
```

**macOS command line:**

```sh
diskutil list
diskutil unmountDisk /dev/diskN
sudo dd if=cinder-os-0.1.0.img of=/dev/rdiskN bs=4m
diskutil eject /dev/diskN
```

Replace `/dev/sdX` or `/dev/diskN` with the **whole card**, not a partition
such as `/dev/sdX1`. Writing to the wrong disk destroys its data.

### 4. First boot

1. Power the device off and insert the card.
2. Connect power to **USB-C2** and switch on.
3. Wait through the first boot while the root partition expands to fill the
   card. Leave it powered until Cinder appears.
4. Cinder starts directly on tty1 as the system shell. The Kali kernel and
   CardputerZero drivers remain underneath.
5. Connect Wi-Fi from **Wi-Fi → Connect to network**, then open
   **System → Updates** to apply the latest OTA (0.66.0 or newer).

If you prefer the first-boot setup portal, join the **`Cinder-Setup`** access
point (the per-start WPA2 password is printed by
`journalctl -u cinder-setup`) and open **<http://192.168.4.1>**. The in-device
Wi-Fi screen is the simpler path.

This is an experimental community image. Verify the checksum and keep a
known-good card as a backup.


## Build an SD image

```sh
./tools/build-image.sh --xz
```

The script needs `qemu-img` and `guestfish` but not root. It takes a verified
Kali + CardputerZero base image, injects CINDER, flattens the overlay and
writes a checksum. Read [docs/flashing.md](docs/flashing.md) before writing a
card.

## Over-the-air updates

CINDER updates itself from a small, self-hosted release feed — a `version.json`
manifest plus a source tarball and its SHA-256. Nothing happens automatically:
each step is confirmed, the download is checksum-verified, and the new tree is
staged under `/var/tmp` and checked before a single atomic swap. Free space is
checked before download and again before extraction. The extracted tree must
import and compile; otherwise the previous install is restored automatically.
The previous install becomes the rollback backup, so the running console is
never overwritten file by file.

After a successful apply, the previous install is kept as the single rollback
backup and older backups are pruned automatically. A health marker is written.
A small watchdog runs after the next start: if Cinder is still alive after the
grace period the marker is cleared, and if it is crash-looping the backup is
restored and the service is restarted.

**Publish a release**

```sh
./tools/publish-ota.sh
```

This builds the feed and publishes it to the `gh-pages` branch. The live feed
is:

```text
https://sinXne0.github.io/cinder-field-console/version.json
```

`tools/make-release.sh` alone writes the same files under `build/release/` if
you prefer to host them somewhere else:

- `version.json` / `version-beta.json` — stable/beta manifest with version,
  channel, artifact name and SHA-256 (each with a detached `.sig`)
- `cinder-<version>-source.tar.gz` — the application source
- `cinder-<version>-source.tar.gz.sha256` — checksum

New installs default to that feed. To use a different feed, set
**Settings → Update URL** to its directory URL.

**Update the device**

System → **Updates** → **Check for updates** → **Apply …** → **Restart**.

The updater never touches `/var/lib/cinder` or `/var/log/cinder`, so settings,
payloads and logs survive an update.

## Contribute a payload

The **Payload Hub** is open to pull requests. You do not need the signing key:
add a folder, validate the manifest and open a PR.

```sh
payloads/my-check/
├── manifest.json
└── main.py
```

```sh
python3 tools/hub_catalog.py --check payloads/my-check
```

Open the pull request against
[`sinXne0/cinder-field-console`](https://github.com/sinXne0/cinder-field-console).
CI validates every manifest and never receives the private key. A maintainer
reviews the code for safety and scope, merges it, then rebuilds and signs
`hub/catalog.json` locally. See [CONTRIBUTING.md](CONTRIBUTING.md) and
[docs/payload-hub.md](docs/payload-hub.md) for the manifest fields, scopes and
review checklist.

## Documentation

- [docs/research.md](docs/research.md) — hardware and runtime research, with
  primary sources.
- [docs/compatibility.md](docs/compatibility.md) — what is ready, unverified,
  unavailable or deliberately disabled.
- [docs/themes.md](docs/themes.md) — Pager-style theme folders, palette, components and templates.
- [docs/webui.md](docs/webui.md) — virtual Cardputer screen mirror, browser keypad and password login.
- [docs/ktox.md](docs/ktox.md) — KTOX installer, native app, WebUI services, token URL and loot.
- [docs/wifiops.md](docs/wifiops.md) — PineAP pool, cracking, WPS, EAP, chain, PCAP, dashboard and Kismet.
- [docs/spectrum.md](docs/spectrum.md) — Wi-Fi airtime/channel analyzer and optional RTL-SDR sweeps.
- [docs/performance.md](docs/performance.md) — safe OS tuning: GPU memory, bytecode, logs, noatime, boot wait and service pruning.
- [docs/loot.md](docs/loot.md) — on-device loot browser, previews, deletion and ZIP export.
- [docs/mitm.md](docs/mitm.md) — ARP poisoning, traffic capture, cleartext harvest and hits triage, capture intel, DNS spoof and safe teardown.
- [docs/bluekey.md](docs/bluekey.md) — Bluetooth HID keyboard pairing and DuckyScript injection.
- [docs/plug.md](docs/plug.md) — USB Ethernet implant, capture, NAT and captive page.
- [docs/strike.md](docs/strike.md) — scope-aware web workflow, live console, findings and report.
- [docs/peopleradar.md](docs/peopleradar.md) — retired People Radar, kept for reference.
- [docs/wififinder.md](docs/wififinder.md) — offline Wi-Fi Radar with Geiger clicks.
- [docs/subghz.md](docs/subghz.md) — Cap CC1101 OOK capture, analysis and replay.
- [docs/subghz-packs.md](docs/subghz-packs.md) — host and install your own sub-GHz packs.
- [docs/payload-api.md](docs/payload-api.md) — payload manifest and SDK.
- [docs/payload-hub.md](docs/payload-hub.md) — signed payload catalog, scopes and signing key.
- [CONTRIBUTING.md](CONTRIBUTING.md) — propose a Payload Hub payload or another change.
- [docs/install.md](docs/install.md) — host install, controls and first run.
- [docs/flashing.md](docs/flashing.md) — image writing and first boot.
- [docs/recovery.md](docs/recovery.md) — backup, recovery and reflash.
- [docs/testing.md](docs/testing.md) — test evidence and limitations.
- [docs/troubleshooting.md](docs/troubleshooting.md) — common failures.
- [CHANGELOG.md](CHANGELOG.md) — release history.

## Wi-Fi

**Wi-Fi → Wi-Fi Attack Lab** is the authorized testing tool. It covers
target-specific deauth, PMKID and handshake capture, a rogue AP with a
visit-only landing portal, Scapy beacon flood, and WPS scan/attack. Targets
come from live Recon plus the cached scan list, including client counts. Every
action is confirmed, rate limited and stored locally under
`/var/lib/cinder/loot`. The Attack Lab's rogue portal still does not collect
credentials; use **Evil Portal** for that.

**Wi-Fi → Evil Portal** is a clean-room, behaviour-compatible clone of the Evil
Portal workflow from [Bruce firmware](https://github.com/pr3y/Bruce). The
engine and the templates in `assets/portals/en/` are original and MIT-licensed.
An optional `assets/portals/bruce/` folder also carries verbatim upstream Bruce
templates under **AGPL-3.0** with their own `NOTICE.md` and `LICENSE`; delete
that folder for an AGPL-free build. The portal starts an open `hostapd` AP plus
`dnsmasq`, serves a built-in or custom captive page, answers the common
captive-portal probe URLs, and captures submitted form fields to
`/var/lib/cinder/loot/evilportal/<template>_creds.csv`. A first-line
`<!-- AP="Name" -->` tag sets the default SSID. The screen can mirror a cached
target SSID/channel, deauth the real BSSID from a second monitor adapter, and
verify captured WPA passwords on a spare managed interface. Starting it needs
a confirm click; a random per-run token gates the remote
`/creds`, `/ssid` and `/clear` pages so clients on the captive network cannot
read or clear the loot. Drop custom HTML into `/var/lib/cinder/portals/` or use
the in-app custom path.

**Wi-Fi → Wi-Fi Ops** adds Pineapple-style workflows: a persistent PineAP SSID
pool advertised as a multi-BSSID AP, on-device aircrack-ng/hashcat cracking,
WPS PixieDust/PIN tools, hostapd-mana EAP capture, a guided capture → portal
chain, monitor PCAP/channel statistics, a token-gated LAN dashboard and optional
Kismet capture. Each tool is capability-gated and reports missing packages
instead of faking success. See [docs/wifiops.md](docs/wifiops.md).

**Apps → KTOX** is a standalone, self-installing app for the MIT-licensed
[KTOX / KTOx_Pi](https://github.com/wickednull/KTOX_Pi) suite by wickednull.
Open it from **Apps**; on first launch it offers to download and install KTOX,
then runs KTOX's own 128×128 menu fullscreen with the Cardputer keypad mapped
to its joystick/buttons. **Ctrl+Q closes KTOX and returns to Cinder.** There is
no KTOX card in Tools and no placeholder in Apps; the app entry is the KTOX
app. KTOX's optional WebUI runs on port **8080**; Cinder's web UI is **8081**.
KTOX is not bundled and runs outside Cinder's radio arbiter, so the installer
refuses while Cinder owns the radio and warns you to stop KTOX before resuming
Cinder Wi-Fi work. See [docs/ktox.md](docs/ktox.md).

**Wi-Fi → Radio adapters** shows USB/driver/monitor/AP/default roles and stores
a preferred monitor adapter. The default-route interface is refused for
monitor and AP work. A shared radio lease keeps Recon, SCALPEL and the Attack
Lab from fighting over the same adapter.

`Ctrl+X` or **System → Stop all radio** is the panic stop: it cancels jobs,
stops scans/attacks, removes rogue-AP state and restores monitor interfaces to
managed mode. `cinder.service` also runs `panic-stop` on exit.

The USB Realtek 8812AU/8821AU adapter supports monitor mode and currently
appears as `wlan0`; interface names can swap across boots.

## Recon

**Recon** adapts to the radio it has:

- **With a monitor-capable USB adapter** it hops 2.4/5 GHz channels and builds
  the full passive view: access points, clients and probe requests, plus a live
  packets-per-second graph and JSON export. It does not transmit.
- **Without one** it falls back to a managed AP scan. It prefers a spare USB /
  monitor-capable adapter over the default-route internal radio, merges `iw`
  and NetworkManager results, and rescans every five seconds. This sends scan
  probes, so it is still behind the active confirmation, and it sees access
  points only — clients and probe requests need monitor mode.

Opening an AP shows its **connected clients inline** — MAC, RSSI and vendor —
and **Connected Clients** opens the full list. The Wi-Fi target menu also has
a **Connected clients** entry when Recon has monitor client data; without a
monitor adapter it explains that only the AP's BSS Load count is available.

Either way it records SSID, BSSID, vendor, channel, signal, security and
first/last seen. **Cached AP snapshot** remains available and loads the existing
NetworkManager scan. **Start live recon** creates a monitor interface with
`airmon-ng` when possible, otherwise it starts the managed fallback and reports
the mode on screen. If a monitor interface starts but produces no usable
802.11 frames, Recon logs the reason and automatically falls back to the
managed AP scan instead of sitting empty. **Recon → Settings → Prepare
monitor** explicitly enables monitor mode on a connected adapter and logs the
result, which is useful when Adapter / status says `monitor False`.

**Recon → Pwnagotchi** runs the actual maintained **jayofelony/pwnagotchi**
runtime (GPL-3.0) as a separate process on top of **bettercap**. It is not a
Cinder reimplementation. Cinder prepares the monitor adapter, starts bettercap
on a private API port, starts Pwnagotchi with a generated config, and mirrors
Pwnagotchi's own rendered UI on the panel with a large centered face and
selectable green/amber/cyan/white/red themes. The real Pwnagotchi web UI
is available on port 8080 while armed. It needs a monitor-capable adapter with
injection, such as the ALFA AWUS036ACS (RTL8811AU), plus the packaged runtime:
Cinder stages the tested arm64 bettercap 2.42.0 and Python helpers from
`vendor/pwnagotchi-runtime/`; no distribution bettercap is needed. ARM is explicit; DISARM
stops Pwnagotchi and bettercap and restores the adapter. Captures go to
`loot/handshakes/pwnagotchi` and are visible in Loot. The vendored upstream
source and GPLv3 license live under `vendor/pwnagotchi-src/`.

**Recon → WiGLE wardrive** records AP observations as WiGLE CSV v1.6 with GPS.
With a monitor-capable USB Wi-Fi adapter, Nightrider passively captures
beacons, hidden SSIDs, association/data frames, clients and probe requests
while hopping 2.4/5 GHz channels; without one it falls back to the managed
`iw scan` engine. The live screen shows `MON` or `SCAN` and the stop summary
records the mode, clients and probes.
GPS comes from gpsd (Cap LoRa-1262 on `/dev/serial0`, or a USB GPS dongle on
`/dev/ttyUSB*`/`/dev/ttyACM*`) or from a phone browser that posts geolocation
to CINDER's local HTTPS wardrive page. The Glytch/Pager Quectel LC86 USB mod is
supported as a USB serial dongle. Select **Auto**, **Phone**, **Cap** or
**USB dongle** in Nightrider or Cinder Pet; Auto prefers the dongle, then the
cap, then the phone. Nightrider starts gpsd on Start, `g` cycles sources and
`r` restarts gpsd after plugging a receiver in. The live screen shows satellite
count and the LC86 antenna status, so `0 SAT · ANT OPEN` means the receiver is
connected but has no usable antenna/sky view. That page also stores the WiGLE API name/token and
WDGWars API key and can upload the latest CSV. Credentials stay in
`wardrive/wigle.json` and `wardrive/wdgwars.json`, both mode 0600; uploads
always require confirmation. Uploads show live curl percentage/progress in the
Output screen, use size-scaled timeouts, and split large CSVs into same-header
parts (WDGWars ≤30 MiB under its 35 MB cap; WiGLE ≤160 MiB under its 180 MiB
cap). **Wardrive files** (from Wardrive, Nightrider `f` or the command
palette) manages recordings with checkboxes, per-service WiGLE/WDGWars
uploaded/failed/queued/recording badges, batch upload of selected files, file
details, and confirmed delete that also clears upload history and retry-queue
entries. The web UI mirrors this with per-file checkboxes, select-all,
upload/delete-selected batch actions and status badges. Uploads show speed,
ETA and server counters/quota stats; **TEST WiGLE / TEST WDGWARS** checks keys
before uploading. See [docs/wardrive-files.md](docs/wardrive-files.md). The
internal brcmfmac radio cannot monitor but does support the managed Recon
fallback; USB Realtek 8812AU/8821AU and ALFA AWUS036ACS (RTL8811AU) adapters
are supported by the image's `rtl88XXau` driver for full monitor capture.

## Cinder Pet

**Home → PET → Cinder Pet** is a local companion game built from the supplied
Cinder Pet asset pack. It renders the 160px master frames on the 320×170 panel
and keeps its own atomic save at `/var/lib/cinder/pet/pet.json`.

```text
w      start / stop wardriving (W button)
u      upload the latest CSV (U button)
g      cycle Auto / Phone / Cap / USB dongle GPS (G button)
e      quick-feed the favourite food
f      full food inventory
t      timed strike training
p      pet
n      nap / wake
m      menu: goals, journal, looks, settings, wardrive help
space  strike during training
x      dodge during training
esc    back
```

Hunger and energy fall gently while awake (roughly 3.5 hours from full), and a
nap refills energy in about five minutes. Training earns XP and levels; levels
unlock foods, scarf/goggles/crown/headset looks and the
ember/verdant/frost/nova practice drones. Every completed training round finds
food (kibble each round, berries every second round, fish every fifth). Common
foods also restore a little energy. Goals never expire, the journal stores
category-only local milestones, and offline progress is capped at eight hours
at 8% with hunger/energy/bond floors so a healthy pet is never zeroed. There is
no death or permanent loss. Sound is off by default.
Everything is local; no pet data or event contents are sent over the network.
With event reactions enabled, the pet reacts to local Cinder activity: new
Pwnagotchi handshakes become discoveries, new Recon APs raise an alert, and
WiGLE/WDGWars upload results mark task complete or failed. Payload and SCALPEL
exits are also mapped.

The Pet home screen can also drive the same Nightrider wardrive engine. **W**
starts or stops a Wi-Fi + BLE recording, **U** uploads the latest local CSV
after a confirmation, and **G** changes the GPS source. The recording is a
WiGLE CSV v1.6 with SSID, BSSID/MAC, encryption, channel/frequency, RSSI,
first-seen time and GPS latitude, longitude, altitude and accuracy. WiGLE
receives the whole file; WDGWars receives a Wi-Fi-only subset because it
rejects mixed/BLE-only files. Pet state itself never leaves the device.

Optimized art lives under `assets/pet/`; `tools/prepare_pet_assets.py` rebuilds
it from the source pack.

## LoRa / APRS

**LoRa / APRS** drives the Cap LoRa-1262 SX1262 directly over
`/dev/spidev0.1`, GPIO 22/23/26 and the PI4IOE5V6408 antenna switch at I2C
`0x43`. It offers CINDER text messages, direct callsign destinations, an inbox
with RSSI/SNR, and APRS position beacons using the same GPS fix as wardriving.
Only 868-923 MHz regional profiles are exposed because that is the cap's
front-end range. Starting the radio is receive-only; every transmit is
confirmed. The screen reports a missing cap antenna switch instead of
pretending the radio works.

## RF Ops

**RF Ops** groups two field tools:

- **BLE Trackers** — runs `btmon` alongside `btmgmt`, parses LE advertising
  payloads and flags Apple Find My, Tile, Samsung SmartTag and Chipolo
  patterns. State and sightings persist under `trackers/`; devices can be
  marked known so they stop raising alerts. `FOLLOWING` means repeatedly seen
  nearby.
- **RF Survey** — records GPS-tagged Wi-Fi, BLE and LoRa RSSI, draws an
  offline heatmap and shows channel occupancy. A local HTTPS page on port 8444
  adds a live canvas map, a phone GPS page and CSV/GeoJSON downloads, so the
  map works even when gpsd has no fix.
The Wi-Fi Attack Lab lives in the Wi-Fi module.

## Universal IR remote

**Infrared → Universal remote** sends TV keys from a bundled irdb-derived
database of 58 brands (NEC/NECx, Sony SIRC, RC5 and JVC). It writes raw pulse
trains to `/dev/lirc0` and sets the carrier and duty cycle directly, so lircd
and a remote database are not required. `Infrared → Receive raw` still uses
passive `mode2` on `/dev/lirc1`. **Infrared → Raw capture + waveform** saves
passive `mode2` recordings under `loot/ir/captures`, lists them, opens the
shared waveform bench, compares timings, replays with jitter/repeats and
deletes old captures. A specific television was not available for an
end-to-end key test; the emitter and receiver loopback were exercised.

## RF and IR waveform bench

Open a Sub-GHz capture (`w` from its detail screen) or an IR capture to view
a pulse-train waveform and its edge count, duration, mark/space statistics,
duty cycle, sync gap, detected protocol/code, frame count and repeat count.
`z` cycles zoom views (whole trace, first frame, repeated frames), `j` cycles
timing jitter (0/5/10/20%) and `r` cycles repeats (1/2/3/5) for replay.
`t` sends the resulting profile after confirmation. `c` compares the current
waveform with another saved capture. From a Sub-GHz PWM capture, `b` builds a
fixed-code sweep list starting at the captured code; each variant is sent
only after its own confirmation. The shared backend lives in
`cinder/hardware/waveform.py`; IR timing storage and replay are in
`cinder/hardware/ir.py`.

The remote database contains/accesses irdb by Simon Peter and contributors,
used under permission. For licensing details and for information on how to
contribute to the database, see <https://github.com/probonopd/irdb>.

## NetPoison

**Network → NetPoison** is a wired-LAN lab console for authorized IPv6 and
SMB relay testing. Status shows the Ethernet interface, IPv4/CIDR and which
tools (`scapy`, `dnsmasq`, `responder`, `nxc`, `impacket-ntlmrelayx` and
hashcat) are present. The screen exposes:

- **Rogue IPv6 RA** — sends periodic router advertisements with prefix
  `fd00:c1::/64`, M/O flags, RDNSS and source link-layer option via `scapy`
  over the selected Ethernet interface.
- **DHCPv6 DNS** — runs `dnsmasq` with an IPv6 range `::100-::1ff`, DNS set to
  the server address, RA enabled, temporary `::1/64` address cleanup and log
  output under `loot/netpoison`.
- **WPAD / DNS rebinding lab** — answers `wpad` and the chosen test domain
  with the selected IPv4 address at local TTL 1 while serving a
  `wpad.dat`/`proxy.pac` on port 80 from `loot/netpoison`.
- **Responder poison** — LLMNR/NBT-NS/mDNS poisoning to capture NTLMv2 hashes.
- **Export NTLM hashes** — scans local loot for NTLMv1/v2 hashes, deduplicates
  them and writes hashcat `-m 5600` (NTLMv2) and `-m 5500` (NTLMv1) files.
- **SMB relay chain** — combines candidate discovery (`nxc --gen-relay-list`),
  Responder capture, hash export and `impacket-ntlmrelayx` with an overview,
  target list, SOCKS/direct mode toggle and confirmed relay launch.

Every active action stays on the wired interface, requires scope and explicit
confirmation, and writes configs/logs/targets under
`/var/lib/cinder/loot/netpoison`. Use only on networks you own or have written
authorization to test.

## ZeroDesk

**ZeroDesk** is the CardputerZero browser desktop: Finder, Terminal, the
CardputerZero Store, hardware windows, music, piano and settings in a phone or
computer browser. CINDER manages the `zerodesk-cp0` systemd service, shows a
one-time sign-in QR code, reads its journal, and can install or update the
latest `zerodesk-cp0` `.deb` from GitHub Releases.

Open the module and scan the QR code with a phone camera; it signs that browser
in once. Press `r` for a fresh code. The same screen shows the address:

```text
http://<device-ip>:8686
http://zerodesk.local
http://cardputerzero.local
```

The first browser connection is confirmed on the CardputerZero screen or with
a sign-in code from zerodesk.cc. CINDER itself stays on the device's own
screen; ZeroDesk is the browser view.

ZeroDesk's **Linux Desktop** window shows the real Kali XFCE desktop. It runs
as a headless Wayland session through `labwc` and `wayvnc`, independent of
CINDER's tty1 framebuffer. CINDER installs that session when ZeroDesk is
present; see `packaging/kali-desktop.sh` and `packaging/kali-desktop.service`.

## SCALPEL

**Wi-Fi → Live scan → select an AP → SCALPEL handshake** is a native port of
the Pager SCALPEL payload. It locks one BSSID/channel and captures a WPA/WPA2
handshake, either passively or with a scoped deauth burst in active mode. It
requires a monitor-capable interface; the internal CardputerZero radio reports
managed/AP/IBSS only, so the action stays disabled until an external USB
adapter is attached. WPA3/SAE/OWE, WEP, open and enterprise/EAP targets are
rejected. Active mode requires typing `SCALPEL` to authorize, and all starts,
finishes and exports are recorded locally. Captures and their exports go to
`/var/lib/cinder/loot/handshakes`; the screen shows a
`HANDSHAKE CAPTURED` / `NO HANDSHAKE FOUND` notification when a run finishes.

## BadUSB / Ducky

**Payloads → BadUSB / Ducky scripts** runs plain DuckyScript text files against
the right USB-C device port. Move the small switch above the **left USB-A**
port **up/top (DEVICE)**, plug the target into the **right USB-C** port with a
data cable, then run a script. The right port charges and carries data in
device mode; the left USB-C is host-only. Scripts are grouped into **Windows,
Linux, macOS, Prank and General**. Live injection still uses the normal ACTIVE
confirmation, but no typed token is required. Transcripts are written to
`/var/lib/cinder/loot/ducky`. The HID gadget stays active until you choose
**Disable HID gadget** or flip the switch back to HOST.

CINDER is CPython on Linux; CircuitPython and `usb_hid` are not installed, so
these are DuckyScript text files interpreted by CINDER, not CircuitPython
programs. User scripts live under `/var/lib/cinder/badusb/scripts`; read-only
examples ship under `assets/badusb/`. **Browser upload** starts a local page on
`:8081` (or the next free port); open the tokenized URL shown on the Cinder
screen from a phone/laptop on the same Wi-Fi and drag `.duck`/`.txt` files onto
it. Choose **Windows / Linux / macOS / Prank / General** first; files are saved
into that category folder. The page is reachable at `http://cinder.local:8081`
with its session token on the LAN. The same page can store a Discord webhook
**on the device only** (`/var/lib/cinder/badusb/webhook.txt`, mode 0600), send a
test, preview a transcript and manually send one. Run transcripts are saved to
`/var/lib/cinder/loot/ducky`; nothing is uploaded automatically.

## Cinder BlueKey

**Tools → Cinder BlueKey** turns the CardputerZero into a Bluetooth Classic HID
keyboard.  Start BlueKey, pair **CINDER BlueKey** from a laptop, phone or tablet,
then run the same DuckyScript files used by BadUSB over Bluetooth.  It supports
`STRING`, `STRINGLN`, `DELAY`, `DEFAULT_DELAY`, key combinations and `REPEAT`,
and writes transcripts under `/var/lib/cinder/loot/bluekey`.  **Command runner**
opens a Windows Run dialog, macOS Spotlight/Terminal or a Linux terminal and
types a command into the paired host.

BlueKey pauses `bluetoothd` while active so it can own the HCI adapter, and
restores it on stop or panic.  Pairing always happens on the host; BlueKey does
not bypass pairing or inject silently.  It uses the vendored Bumble stack in
`assets/vendor/` so it works offline.  See [docs/bluekey.md](docs/bluekey.md).

## Cinder Plug

**Network → Cinder Plug** presents the CardputerZero as a USB Ethernet adapter
over the right USB-C port.  Cinder becomes the target's DHCP and DNS gateway on
`10.55.0.1/24` and can:

- capture traffic to a pcap,
- share Cinder's own internet connection through NAT,
- serve a local captive sign-in page with DNS redirect,
- advertise a WPAD PAC and proxy browser traffic through `mitmdump`,
- add a composite USB keyboard and type a selected DuckyScript on plug-in.

Use **ECM** for Linux/macOS and **RNDIS** for Windows.  Start requires a confirm
token `PLUG`; **Stop and clean up** (or Ctrl+X) removes the interface, DHCP,
capture and NAT rules.  See [docs/plug.md](docs/plug.md).

## Cinder Strike

**Network → Cinder Strike** is a scope-aware web engagement workflow. Set a
target, run it, and watch the live console or the local dashboard on a laptop.
It runs non-destructive checks for DNS, TCP ports, HTTP/TLS, security headers,
cookies, CORS, CSP, HSTS, certificate details, technology fingerprints,
admin/login paths, Git/SVN metadata, environment files, backups, manifests,
actuator endpoints, API docs and common discovery files. The result is a
findings set with evidence, remediation, an attack graph and Markdown/JSON/HTML
reports with a risk rating.

The workflow streams the real requests and pauses between phases. Findings are
evidence: Cinder does not extract secrets from responses, dump credential
stores, open a remote session or change target state. Exposure files such as
`.env` are reported with status and metadata only; the body is not stored.

The dashboard is available while a workflow runs:

```text
http://<device-ip>:8095/?token=<per-run-token>
```

See [docs/strike.md](docs/strike.md).

## ONSLAUGHT

**Network → Onslaught** is a scoped HTTP login-storm cockpit for authorized
testing. Set a login URL, usernames, optional wordlist and optional success
keyword, then press `x`: Cinder discovers the form, checks scope, asks for one
**Breach** confirmation and runs a rate-limited credential storm (0.25 s
between attempts, cap 5,000). It aborts on HTTP 429 or three unreachable tries
and keeps successful credentials on-device at
`/var/lib/cinder/loot/onslaught/` (directory 0700, file 0600).

The dashboard animates the storm on the 320×170 panel: a rotating vault lock
with a progress arc and scanner sweep, a digital-rain candidate stream that
splits username and password colours, and an attack-pulse waveform with
attempt/rate/HTTP/stage telemetry. A breach turns the cockpit acid green with
an `ACCESS GRANTED` plate and `VAULT OPEN` lock.

Controls: `x` start/stop, `t` target, `u` usernames, `p` password list,
`k` success keyword, `?` help, `Esc` back/abort. See
[docs/onslaught.md](docs/onslaught.md).

| Running | Breached |
|---|---|
| ![ONSLAUGHT running](docs/screenshots/41-onslaught-running.png) | ![ONSLAUGHT breached](docs/screenshots/42-onslaught-breach.png) |

## AFTERMATH

**Network → Aftermath** carries an ONSLAUGHT breach into the authenticated
side of the target. From a breach result press `a` — or load the latest breach
with `l` — then confirm **Map**. AFTERMATH logs in once through the discovered
form, keeps the session cookie in memory, and follows same-origin links with
read-only GET requests (default cap 80 pages, depth 4, 0.12 s delay). Forms
are listed with their action/method/field names and password/file/risk flags
but never submitted; logout links, static assets and external hosts are
skipped. It stops on HTTP 429 or three unreachable pages.

The cool-toned cockpit shows a live web map (root target at the centre,
discovered pages on rings, risky nodes pulsing amber/red, unreachable nodes
red), a page stream with the current path/title/flags, and a surface/risk
ledger with pages, forms, risky counts and `PIVOT READY` when risks are found.
The sitemap is stored at `/var/lib/cinder/loot/aftermath/` (dir 0700, file
0600); the password is never saved there or logged.

Controls: `x` map/stop, `t` target, `u` username, `p` password (memory only),
`l` latest breach, `m` page cap, `?` help, `Esc` back/abort. See
[docs/aftermath.md](docs/aftermath.md).

| Running | Pivot ready |
|---|---|
| ![AFTERMATH running](docs/screenshots/43-aftermath-running.png) | ![AFTERMATH pivot ready](docs/screenshots/44-aftermath-pivot.png) |

## NFC Ghost

**Field → NFC Ghost** is a native ST25R3916 cockpit for the Cap CC1101 NFC
front-end. It reads NFC-A UID/ATQA/SAK, dumps Type 2 (NTAG / MIFARE Ultralight)
memory page by page and decodes NDEF Text, URI, MIME and WiFi WSC records.
Profiles are saved locally with mode 0600, a saved Type 2 card's user memory
can be cloned onto another tag or a custom URL/Text NDEF written to it, and the
saved profile can be emulated as a passive NFC-A listener that answers
READ/FAST_READ/GET_VERSION to a phone or reader.

The magenta heist-themed screen shows a gold-chip contactless card with
animated field rings/sweep/progress arc, a tag dossier with big UID and record
summary, and a scrolling hex memory X-ray with pages/records/mode/progress
telemetry. Scan, clone, write and emulate each require a confirmation click;
clone/write verify the first written block. NFC-A only; MIFARE Classic sector
dumps stay in the stock RFID app via `o`.

Controls: `x` scan/stop, `s` save profile, `c` clone, `t` NDEF payload,
`e` emulate, `l` next saved profile, `o` stock RFID app, `?` help,
`Esc` back/abort. See [docs/nfc.md](docs/nfc.md).

| Card dossier | Emulating |
|---|---|
| ![NFC Ghost card](docs/screenshots/45-nfc-ghost-card.png) | ![NFC Ghost emulating](docs/screenshots/47-nfc-ghost-emulating.png) |

## People Radar (retired)

People Radar is retired from the Field deck and replaced by **Wi-Fi Radar**.
Its CSI/vitals and zone code remains in the tree for reference, but it is no
longer a home-screen tool. See [docs/peopleradar.md](docs/peopleradar.md) for
the old behavior and limits.

## Sub-GHz (Cap CC1101)

**Field → Sub-GHz** uses the Cap CC1101 (315/433/868/915 MHz) for raw ASK/OOK
capture, PWM analysis and one-shot replay. Probe the cap, pick a band, listen,
press the remote once, save, then replay from **Captures** with one confirm
click. Import Flipper `.sub` (RAW/Key) and HackRF IQ captures, recursively,
with duplicate detection; export replayable captures as Flipper RAW `.sub`.
Upload Flipper `.sub`, HackRF `.raw`/`.iq` or a `.zip` from the web UI, or import
a folder already on the device; duplicates are skipped. The analyzer labels
EV1527/Princeton, CAME/Nice, Linear and Chamberlain PWM.
The capture detail screen opens the **waveform bench** with `w`, compares
timings with `c`, and rebuilds a fixed-code PWM sweep from the captured code.
Replay supports timing jitter and repeat profiles, each send confirmed.
It is fixed-code only: no jamming, noise generation or rolling-code attacks,
and no bundled signal library. Power the device off before swapping the cap
with the LoRa module. See [docs/subghz.md](docs/subghz.md).

## Wi-Fi Radar

**Field → Wi-Fi Radar** is a real signal-strength hunt, not a fake 360° radar.
Lock an SSID/BSSID and walk; the large gauge shows RSSI, peak hold, estimated
distance, uncertainty and a `HOTTER` / `COLDER` trend. Optional **Geiger
clicks** speed up as the signal gets stronger, so you can hunt eyes-free. The
current AP is sampled from `iw link`; other APs use `iw scan dump` (real dBm,
no probes).

The reading is median-filtered and smoothed, with a jitter band and a
least-squares trend; two known-distance calibrations fit the path-loss exponent
for a better range estimate. After you pick a target, its **SSID and BSSID are
hidden** on the radar screens so it is safe to record; toggle **Hide target
name** to show them.

Plug in a monitor-capable USB adapter (for example an Alfa/RTL8812AU) and
Cinder captures per-frame RSSI from the target BSSID at ~10-50 Hz while the
internal radio stays connected. With a directional antenna, rotating for the
peak gives a real bearing; one adapter still cannot range or triangulate on its
own. Without an adapter it falls back to `iw link` / `iw scan dump`.

It works fully offline: only local `iw`, NetworkManager and `aplay` are used.
A single omnidirectional antenna has no bearing. The radar is accurate for
finding the peak signal; it does not invent a direction. See
[docs/wififinder.md](docs/wififinder.md).

## Safety policy

CINDER is a field console with diagnostic tools and explicitly scoped,
authorized offensive-testing tools. It does not implement stealth
persistence, automatic traffic exfiltration, jamming or unattended disruptive
traffic. Active actions are operator-confirmed and, where a network target is
selected, pass the configured scope check.

SCALPEL and the Wi-Fi Attack Lab cover scoped deauthentication, PMKID and
handshake capture, WPS testing, and a visit-only rogue AP. They require a
monitor-capable adapter and a single confirm click where applicable, and are
intended only for networks you own or have written permission to test.
BadUSB live injection requires a confirm click and is intended
only for systems you own or have written permission to test. **Cinder BlueKey**
requires `BLUEKEY` and host-side pairing; **Cinder Plug** requires `PLUG` and can
change the target's network path or capture its traffic. Both are limited to
systems you own or are explicitly authorized to test. The **MITM
Console** poisons a scoped target and its gateway, requires a confirm click
confirmation, restores IPv4 forwarding on stop or panic, and writes only under
`/var/lib/cinder/loot/mitm`. Optional harvest, hits triage, capture intel and
DNS spoof run inside the same session and the same confirmation; the DNS answer
is scope-checked separately and capture intel only reads a local pcap.

**ONSLAUGHT** sends repeated login attempts to a scope-checked target. It
requires an explicit confirm click before the first request, stops on HTTP 429
or three unreachable tries, and saves credentials only under
`/var/lib/cinder/loot/onslaught` with mode 0600. It is intended only for
systems you own or have written permission to test; wrong guesses can lock
accounts.

**AFTERMATH** logs in once with an operator-supplied or ONSLAUGHT-found
credential, is scope-checked and confirm-gated, and performs only read-only
same-origin GET requests. It records form metadata but never submits forms and
skips logout links, assets and external hosts. Only use it on systems you own
or have written permission to test.

**NFC Ghost** energizes the Cap CC1101 NFC field and can overwrite Type 2 tag
user memory when cloning or writing NDEF. Scan, clone, write and emulate each
require an explicit confirmation click; profiles stay locally under
`/var/lib/cinder/loot/nfc` (dir 0700, file 0600). Only read, clone, write or
emulate cards you own or are authorized to test.

**Evil Portal** intentionally captures submitted form fields. It requires a
separate confirm click, writes loot only under
`/var/lib/cinder/loot`, gates the remote admin pages behind a random per-run
token, and should be used only for authorized phishing-awareness or wireless
security testing with written consent from the network owner and the people
involved. Target-aware payloads inherit the same active, scope and dry-run
rules. See [docs/payload-api.md](docs/payload-api.md).

## Credits

Cinder is built on a lot of other people's work. Thank you to:

- **Hackazillarex** — author of **ZillaScan**, **SMB Spy**, **NetHunter**,
  **Net Worm** and **Responder**, ported into Cinder's payload runtime.
  Upstream: <https://github.com/Hackazillarex/Hak5-Pineapple-Pager-Payloads>.
- **sinXne0** — Cinder, SCALPEL, and the ported Pager payloads **GITGREP**,
  **PHONEPHREAK**, **IoTJACK Recon**, **MIRRORCAST**, **PWRLVL9000**,
  **FTKRACK** and **SHARD**. Upstream:
  <https://github.com/sinXne0/pineapple-pager-unleashed>.
- **Mathy Vanhoef and Frank Piessens** — FragAttacks research behind the
  SHARD CVE-2020-24588 payload.
- **Simon Peter and irdb contributors** — the bundled infrared remote
  database. <https://github.com/probonopd/irdb>.
- **Bruce firmware** — the optional AGPL-3.0 captive-portal templates in
  `assets/portals/bruce/`. <https://github.com/pr3y/Bruce>.
- **M5Stack / CardputerZero Community** — the MIT-licensed M5Unit-NFC and
  Cap-CC1101-NFC ST25R3916 reference code behind the NFC Ghost register and
  Type 2 NDEF flow. See [docs/nfc.md](docs/nfc.md).
- The DejaVu font authors, KTOX / KTOx_Pi by wickednull, and the other
  upstream projects named in the docs.

The Hackazillarex payloads are credited to their author; check the upstream
repository for their licensing terms before redistribution.

If a payload or asset is missing from this list, open an issue with the
upstream link so it can be corrected.

## Licensing

Application code is MIT licensed (see `LICENSE`). Bundled DejaVu Sans and
DejaVu Sans Mono fonts are covered by the DejaVu licence in
`assets/fonts/DejaVu-LICENSE.txt`. The optional portal templates in
`assets/portals/bruce/` are verbatim AGPL-3.0 work from Bruce firmware and keep
their own `LICENSE` and `NOTICE.md`; they are not relicensed as MIT. Delete
that folder for an AGPL-free distribution. CardputerZero and M5Stack are
trademarks of their owners; CINDER is not affiliated with them or with Hak5.

