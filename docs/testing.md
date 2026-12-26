# Test evidence and limitations

CINDER separates three kinds of evidence:

1. **Physical hardware runs** on a CardputerZero.
2. **Host tests** that exercise the simulator, payload runner and UI.
3. **Image layout checks** that prove files exist, not that hardware works.

This document records what was actually run and keeps the untested paths
explicit.

## 1. Physical hardware run

| Item | Value |
|---|---|
| Date | 2026-12-02 |
| Device | M5Stack CardputerZero, Raspberry Pi CM0 Rev 1.0 |
| Hardware ID | `0x06` |
| RAM / CPU | 512 MB / 1 GHz |
| Storage | 29.1 GB microSD |
| Base | Kali Linux 2026.3 arm64 RPi + CardputerZero graft |
| Kernel | `6.18.39+rpt-rpi-v8` |
| Target Python | 3.14.7 |
| Display | `panel-mipi-dbid`, `/dev/fb0` (alias `/dev/fb_lcd`), 320×170, 16 bpp, stride 640 |
| Keyboard | `tca8418c`, `/dev/input/event3` |
| Network | `wlan0` connected to a local Wi-Fi network, SSH on port 22 |

### 1.1 Cold boot

`cinder.service` was enabled, the temporary display diagnostic was disabled,
and the device was power-cycled. After boot:

```text
systemctl is-enabled cinder.service   -> enabled
systemctl is-enabled cinder-diag.service -> disabled
systemctl is-active cinder.service    -> active
systemctl --failed                    -> 0 loaded units listed
cat /sys/class/graphics/fb0/blank     -> 0
pgrep -af "python3 -m cinder"         -> /usr/bin/python3 -m cinder
```

The user confirmed the CINDER dashboard appeared on the panel without any
manual command, and that it survived a cold boot.

### 1.2 Display root cause and fix

The panel was registered correctly but powered down. The diagnostic log from
the first boot recorded:

```text
/proc/fb: 0 panel-mipi-dbid
fb {'dev': '/dev/fb0', 'name': 'panel-mipi-dbid',
    'virtual_size': '320,170', 'stride': 640, 'bpp': 16, 'blank': '4'}
sysfs /sys/class/graphics/fb0: ... blank=4
```

Writing pixels returned success but nothing appeared, because the backlight
is a separate PWM rail and `fbcon=map:99` suppressed the console takeover
that would normally unblank the framebuffer.

The fix unblanks the selected fbdev before writing:

```text
blank /dev/fb_lcd: before=4 after=0 ioctl=ok
step 1: os.write solid RED   ok bytes=108800 bpp=16
step 2: mmap solid GREEN     ok bytes=108800 bpp=16
step 3: os.write solid BLUE  ok bytes=108800 bpp=16
final blank state: 0
```

The user confirmed red → green → blue → the final DISPLAY TEST card, then the
CINDER dashboard after switching from the diagnostic to `cinder.service`.

### 1.3 Keyboard

The first build opened no input device. A probe showed why:

```text
CINDER EVIOCGNAME constant      0x80006a13  (invalid)
correct EVIOCGNAME(256)         0x81004506
CINDER EVIOCGBIT request        0x80604520  (EV_SYN)
correct EVIOCGBIT(EV_KEY, 96)   0x80604521
```

After fixing both ioctl numbers, CINDER held `/dev/input/event3` open and
accepted keys. Raw capture confirmed Linux keycodes:

```text
code=103 KEY_UP     code=108 KEY_DOWN
code=105 KEY_LEFT   code=106 KEY_RIGHT
code=28  KEY_ENTER  code=1   KEY_ESC
code=14  KEY_BACKSPACE
```

The CardputerZero exposes the arrows on its Fn layer. Without Fn, the same
physical keys emit `Z`/`X`/`C`/`F`; holding Fn makes them emit
Left/Down/Right/Up. The user confirmed Fn arrows and Enter work.

CINDER 0.1.1 adds no-Fn aliases: navigation screens remap unmodified
Z/X/C/F to Left/Down/Right/Up, while prompts and the editor keep the letters
and accept Alt+Z/X/C/F for cursor movement. `tests/test_arrows.py` proves both
behaviours in the simulator. The user then confirmed on the physical device
that Z/X/C/F move the dashboard selection without Fn and that the same keys
still type letters inside a text prompt.

```text
plain Z/X/C/F -> left/down/right/up in menus and scrolling views
plain Z/X/C/F -> literal letters in prompts and the payload editor
Alt + Z/X/C/F -> cursor movement in text fields
```

### 1.4 Hardware inventory exercised

| Subsystem | Observed on the device | Result |
|---|---|---|
| Wi-Fi | `wlan1` internal connected to a local Wi-Fi network; `wlan0` is the USB Realtek 8812AU/8821AU adapter | working; monitor mode on `wlan0` |
| Bluetooth | `hci0` up and running, `F0:40:AF:90:8B:6F`, not blocked; `btmgmt find` returned 8–17 BLE/BR-EDR devices per scan with RSSI and cleaned up to `Discovering: no` | active recon working; no pairing or writes |
| IR receive | `/dev/lirc1` is the RX node; raw `mode2 -H default -d /dev/lirc1` captured 746 pulse/space lines from a remote | working |
| IR send | `/dev/lirc0` is the GPIO transmitter; raw pulse mode, carrier and 50% duty cycle set directly | working; NEC, Sony, RC5 and JVC frames accepted |
| LoRa / APRS | `/dev/spidev0.1` and GPIO 22/23/26 exist, EXT 5 V is on; SX1262 MISO stayed idle and the antenna switch at I2C `0x43` was absent | cap not detected; reseat/power needed |
| BLE tracker detector | `btmon -M` + `btmgmt find` parsed 9-11 advertisements per pass; Find My patterns were identified | working |
| RF survey | 10s session recorded 36 samples (24 Wi-Fi, 12 BLE); HTTPS map and phone GPS returned 200; 12 phone fixes reached `/samples.json` | working |
| Radio arbiter / panic stop | USB `wlan0` selected, default-route `wlan1` refused, lease exclusion tested, panic stop cleared sessions/web/lease | working |
| BLE tracker persistence | state and `sightings.jsonl` written; a restart loaded known devices and suppressed FOLLOWING | working |
| RF Ops / Attack Lab | `wlan0` monitor interface, one deauth frame, PMKID capture file, one beacon, rogue AP portal HTTP 200, WPS scan | working; no real target handshake was cracked |
| GPIO | `gpiochip0` (pinctrl-bcm2835, 54 lines), `gpiochip1` (SPI CS), `gpiochip2` (m5ioe1, 14 lines) | working (read-only) |
| I²C | `i2cdetect -y 1` responded with devices at `0x10`, `0x34`, `0x51`, `0x68` | working (read-only) |
| USB | root hub, Genesys Logic hub, USB Ethernet adapter visible in `lsusb` | working |
| Audio playback | ES8389 card enumerated, default ALSA device is card 1, test tone audible | working |
| Audio record | ES8389 capture device enumerated, microphone not recorded | not tested |
| Battery | `bq27220-0`: 90%, 4.008 V, discharging, health Good | working |
| RTC | `rtc-ds1307 1-0032`, date/time read correctly | working |
| Thermal | thermal zones at 48.3 °C and 35.1 °C | working |
| Camera | IMX219 probe fails with `-121`; no `/dev/video*` capture node, no `rpicam-still`/`libcamera-still` | unavailable |
| Logs | session files created under `/var/log/cinder` for each start | working |
| Storage | rootfs auto-expanded to 28.9 GB; 14 GB free after the image | working |

No active network probe, GPIO write or system power action was performed
during this run. IR key frames were sent to the local emitter and the receiver
loopback saw the carrier, but no television was available for an end-to-end
key test. Bluetooth active discovery was exercised separately for the 0.6.22
check.

### 1.5 Payload runtime on the target

`tools/smoke_flow.py` was copied to the device and run with the target Python
3.14.7:

```text
1. dashboard
  ok  dashboard rendered with the first carousel card selected
  ok  framebuffer canvas is 320x170
  ok  keyboard navigation reached Payloads
  ok  Enter opened the payload list
2. self-test dry run
  ok  dry run opened an output screen
  ok  dry run finished before the timeout
  ok  the runner announced dry-run mode
  ok  the SDK active guard fired
  ok  self-test exited cleanly
3. active confirmation and cancel
  ok  nothing was transmitted before confirmation
  ok  cancel did not start a payload job
  ok  cancel did not increment the TX counter
4. interaction state
  ok  session log was created
smoke flow passed
```

This proves the screen stack, subprocess runner and logging work on ARM. It
does not prove an active payload against real network equipment.

### 1.6 Continuous Wi-Fi scan

The 0.3.0 continuous scanner was exercised on the device (a local test network)
from a shell, using the same `parse_iw_scan` and `WifiScanner` code the UI
runs:

```text
ifaces: ['wlan0']
scan rc: 0 bytes: 13113
   78%  -43dBm ch6 WPA2    5c HUMAX Co.              ExampleNet_Guest
   75%  -45dBm ch6 WPA2    9c HUMAX Co.              ExampleNet
   48%  -61dBm ch6 WPA2    3c TP-Link Systems Inc.   ExampleNet
   33%  -70dBm ch6 WPA2    2c TP-Link Systems Inc.   ExampleNet_EXT
   28%  -73dBm ch6 WPA2    0c ?                      NeighborAP
scanner cycles: 1 total_seen: 5 nets: 5
```

This proves the beacon parser extracts BSSID, RSSI in dBm, channel, security,
vendor OUI and the BSS Load client count from real `iw scan` output, and that
the loop accumulates networks. It does **not** prove the on-panel list view
(the UI was not observed on the display during this run); that remains a
physical confirmation item in section 6.

## 2. Host test run

Environment for the recorded host run:

| Item | Value |
|---|---|
| Date | 2026-12-25 |
| Host | x86_64 Linux workstation |
| Python | 3.14.8 |
| pytest | 9.2.0 |
| Pillow | 13.0.0 |
| NumPy | 2.5.5 |
| Command | `/tmp/opencode/cinder-test-venv/bin/python -m pytest -o addopts="" -q` |

Result: **1019 passed, 1 skipped** (0.83.0 third hardening audit; includes 47
tests in `tests/test_hardening.py` plus 29 in `tests/test_hardening_round3.py`).

Static check:

```sh
/tmp/cinder-venv/bin/ruff check --select F,E9 cinder tests tools
# All checks passed!
```

### What the 1019 tests cover

| File | Tests | Covers |
|---|---:|---|
| `tests/test_keys.py` | 4 | Linux keycodes, Shift/Sym characters, modifier handling |
| `tests/test_scope.py` | 6 | In-scope/out-of-scope IPs, invalid targets, explicit hosts, disabled-scope allow-with-confirmation, persisted Settings toggle |
| `tests/test_zerodesk.py` | 3 | Address format, not-installed status text, unsupported service action |
| `tests/test_apps.py` | 7 | Desktop-file parsing/hidden filtering, Apps and Store screen construction, system/APPLaunch discovery, desktop `Path=`, launch logging, direct Planes launch and full-screen launch action |
| `tests/test_wardrive.py` | 5 | WiGLE auth/frequency/CSV rows, credential mode, phone GPS, wardrive screens |
| `tests/test_aprs.py` | 6 | AX.25 address/frame round trip, APRS position encode/decode, extension bits, invalid callsigns |
| `tests/test_lora.py` | 9 | 868-923 MHz region fit, settings mode 0600 round trip, callsign/SSID, session text/APRS/TX counters, decode, screens, SX1262 read framing and frequency/bandwidth codes |
| `tests/test_ir.py` | 8 | Samsung/LG known NEC codes, Sony/JVC/RC5 framing, irdb brand database, direct raw send, unknown remote handling, universal-remote screens |
| `tests/test_waveform.py` | 6 | OOK PWM analysis and repeat detection, fixed-code sweep variants, IR `mode2` parsing/replay storage, waveform/compare/picker/sweep screen rendering, IR capture list and Sub-GHz/IR screen integration |
| `tests/test_netpoison.py` | 8 | EUI-64 link-local derivation, DHCPv6/WPAD config plans, PAC body, NTLMv1/v2 parsing/export and hashcat files, relay host parsing/argv/launch, chain status, NetPoison home/relay screens and missing-link gating |
| `tests/test_tracker.py` | 4 | btmon advertisement parsing, Find My/Tile/SmartTag classification, sighting history/following, tracker screens |
| `tests/test_rfsurvey.py` | 4 | sample sources, GPS heatmap, CSV/GeoJSON export, channel counts, survey screens |
| `tests/test_attacklab.py` | 5 | channel mapping, tool gates, invalid-target rejection, live-Recon target merge, attack screens and Wi-Fi-module routing |
| `tests/test_theming.py` | 5 | Theme discovery, palette apply/reset, dashboard/status bar rendering, theme picker, custom user theme loading |
| `tests/test_evilportal.py` | 6 | AP-tag parsing, SSID/password modes, template discovery (including the AGPL Bruce source label and CSV prefix) and custom paths, options round trip, CSV capture, token-gated admin/CSV endpoints, captive-probe redirect, screen construction, start gating, NAT and MAC-filter config |
| `tests/test_radio.py` | 3 | monitor/BLE leases, busy exclusion, adapter status lines |
| `tests/test_bluetooth.py` | 10 | Active-scan parsing/dedupe, adapter fields, busy retry, baseline save/compare, posture warnings, screen wiring |
| `tests/test_ktox_app.py` | 8 | Native KTOX key mapping/input datagrams, frame composition and shims, snapshot mode, Apps shortcut/ensure entry, the in-app installer panel/job, Ctrl+Q exit and KTOX process-group cleanup |
| `tests/test_ktox.py` | 7 | KTOX discovery/version, loot listing and safe previews, status/capability, radio-busy refusal, service start/stop logging, installer clone/copy/unit logic and screen construction |
| `tests/test_webui.py` | 20 | Browser key mapping/modifiers, PNG frame encoding/caching, password hashing/defaults, login/logout and session-gated HTTP, key injection into the input loop, panic endpoint, login rate limiting, unknown routes, the Settings password entry, public sign-in shell, web-driven Home/list navigation, address filtering, address caching, canvas shell, loot ZIP export, Kali terminal PTY, terminal line cap and busy-port fallback |
| `tests/test_wifiops.py` | 10 | PineAP pool/config, NAT/filter rules, capture discovery/cracking parsers, vanished-file discovery, WPS commands/parsers, WPS loot listing, EAP config, Kismet loot listing, dashboard HTTP/token/download, Wi-Fi Ops screen construction |
| `tests/test_recon.py` | 21 | Radiotap/802.11 parsing, AP/client/probe tables, per-AP client filtering, managed `iw scan` fallback, NetworkManager fallback/merge, managed interface prep, deaf-adapter USB rebind, once-per-boot warmup and driver-reload fallback, interface pick/default preference, monitor detection via `iw`, Prepare monitor item, managed start fallback, cached AP mode, channel plans, JSON export, recon screens and graph, monitor restore-to-managed |
| `tests/test_loot.py` | 7 | Loot listing/summary scoping, text/binary preview, outside/symlink refusal, guarded delete, loot screen and System entry |
| `tests/test_background.py` | 6 | Static 320×170 asset, cached image drawing, background toggle, carousel-only ticks, missing-art fallback and old-setting migration |
| `tests/test_wifiscan.py` | 2 | Shared scanner per interface and owner reference counting |
| `tests/test_packaging.py` | 11 | Tune/post-update scripts executable, bytecode enabled, log-retention cap, no CPU-governor changes, 88XXau driver preference, packaged Kali XFCE/ZeroDesk setup, first-boot Wi-Fi portal, console-claim/display-manager masking, and releasing the build date from `version.py` |
| `tests/test_privacy.py` | 18 | IP/MAC/SSID masking, domain and labelled-host masking, filename exclusions, hostname toggle, operator-entered SSIDs, settings toggles, web-UI auto-blur and the visible PRIVACY ON indicator |
| `tests/test_setup_wizard.py` | 8 | PBKDF2 compatibility with the web UI, atomic settings writes, SSH-key and timezone validation, update comparison, privacy defaults and the rendered setup page |
| `tests/test_lab_mode.py` | 1 | The virtual-device lab guard blocks actions that would transmit or change host hardware |
| `tests/test_onslaught.py` | 22 | Local mock login server: HTML form/hidden/CSRF/submit parsing and path discovery, baseline auto-detect and keyword breaches, 0600 loot under `loot/onslaught`, wordlist exhaustion, HTTP 429 abort, unreachable target, cancel/stop, config and streamed `.txt`/`.gz` wordlists, activity summaries, every vault/candidate/pulse screen state, scope blocking, confirm flow and panic stop |
| `tests/test_aftermath.py` | 14 | Local authenticated mock web app: login failure detection, same-origin BFS, form metadata without submitting, skipping logout/assets/external/off-host redirects, 404 nodes, risk hints, page cap, 429 abort, unreachable target, cancel + partial sitemap, 0600 sitemap with no password, activity summaries, every web-map/stream/risk screen state, ONSLAUGHT breach handoff, scope blocking and panic stop |
| `tests/test_nfc.py` | 17 | NDEF URI/Text/MIME/WiFi WSC encode/parse, Type 2 TLV/memory parsing, 4-byte and 7-byte NFC-A emulation responder, profile storage 0600, overlay helper, fake ST25R3916 backend scan/clone/NDEF-write/emulate sessions, capacity/type/timeout failures, activity summaries, every NFC Ghost screen state, confirmations, profile save/load and panic stop |
| `tests/test_lanops.py` | 9 | Ethernet status/IP/gateway parsing, wired command lines for arp-scan/nmap/SMB/Responder/tcpdump, NetExec credential/exec/upload commands, password redaction, LAN loot directory creation, the **Poison a host** handoff to a prefilled MITM console, and the packet-capture size cap |
| `tests/test_mitm.py` | 29 | Both-direction `arpspoof` argv, tcpdump capture and live-traffic argv/filter parsing, IPv4 neighbor filtering/order, interface eligibility, start/stop with forwarding restore, live-feed reading/log/clear, cleartext harvest argv and target-filtered URL parsing, DNS hosts/wildcard expansion, DNS spoof argv and scoped-answer rejection, selective traffic-filter restart, identical/off-subnet/unresolved endpoint rejection, crash-recovery state, MITM home card, handoff prefill, harvest-hits screen/list/export, the capture-intel pcap picker, and the capture size guard |
| `tests/test_jobs.py` | 4 | Streaming output, silent-command timeout, pre-start cancel, and the output-file size cap watchdog |
| `tests/test_capture_intel.py` | 7 | tshark field argv, DNS/SNI/HTTP/JA3 aggregation, URL construction, summary formatting, loot-scoped pcap listing and rejection, and private `intel-*.json` output from a fake tshark process |
| `tests/test_hits.py` | 7 | `USER`/`PASS` pairing, urlsnarf dedupe/counts, target filtering, pending-user reset on a new connection, HTTP Basic and URL userinfo decoding, private `hits-*.json` export, and per-hit detail lines |
| `tests/test_store.py` | 4 | Store catalog normalization, installed/update/size detail text, the simulator catalog, and launching the stock AppStore |
| `tests/test_spectrum.py` | 22 | Wi-Fi channel aggregation, survey/BSS Load merge, best-channel/interference flags, channel detail, cached preview, monitor-empty managed fallback, managed default/mode toggle, monitor silence recovery, benign-error filtering, channel cursor, interactive AP list, managed warmup, RTL-SDR CSV parsing, session source/band switching, CSV+JSON export and waterfall rendering |
| `tests/test_gpio_analyzer.py` | 11 | GPIO v1/v2 `gpioinfo` parsing, auto-pin most-active/quiet/no-pin selection, picker/auto screens, edge/frequency/duty math, start/stop, trace window and I2C output parsing |
| `tests/test_notify_github.py` | 11 | Push/release Discord embeds, commit de-duplication, multi-webhook collection/posting, PR opened/merged author fields, missing-secret skip and dry-run |
| `tests/test_release_notify.py` | 3 | Changelog section extraction, Discord embed fields, webhook validation |
| `tests/test_payloads.py` | 11 | Built-in manifest validation, create/delete, duplicate names, read-only built-ins, ZIP path traversal, valid import, ported-payload manifests, workflow grouping, remote-shell dry-run/confirmation, operator-local tool search, and payload child `PATH`/cache environment |
| `tests/test_zillascan_payload.py` | 3 | Manifest has no external CLI gate, mode-to-tool mapping, URL/host extraction, and dry-run without the `zillascan` binary |
| `tests/test_runner.py` | 6 | Dry-run self-test, active denial in dry-run, unconfirmed active payload refusal, missing entry reporting, target context propagation, stdlib import isolation |
| `tests/test_interaction.py` | 5 | Inline command search, active confirmation, out-of-scope block, active payload confirmation before starting, prompt max-length regression |
| `tests/test_arrows.py` | 5 | No-Fn Z/X/C/F navigation, text-entry preservation, Alt cursor movement, scrolling |
| `tests/test_sym.py` | 8 | Sym scan-code table, printed-keycap mapping, punctuation coverage, tap/hold/lock state machine, prompt symbol entry |
| `tests/test_wifi_scan.py` | 15 | `iw scan` beacon/BSS Load/width parsing, survey airtime/noise parsing, 5 GHz frequency-to-channel mapping, security classification, signal mapping, OUI lookup, nmcli escaping, scanner liveness, nmcli fallback when iw scan is busy, live-snapshot merge/de-dupe, TTL expiry, and scanner persistence |
| `tests/test_scalpel.py` | 12 | WPA/WPA2 security gate, `airmon-ng` parsing, scoped `airodump-ng`/`aireplay-ng` commands, monitor detection, handshake detection, confirm-click authorization, loot path, capture result messages/toasts, export naming, simulator screens |
| `tests/test_wifi_target.py` | 8 | scan/saved target conversion, WiFi payload filtering, live-scan/saved-target navigation, target menu, connected-client list, target context in the SDK, and `cinder_api.wifi_networks()` reading the shared live cache |
| `tests/test_badusb.py` | 8 | DuckyScript key mapping, categorized scripts, vanished-script tolerance, dry-run parsing, upload validation, local webhook validation/storage, Payloads-module integration |
| `tests/test_terminal.py` | 6 | PTY key encoding, typed Z/X/C/F letters, arrow passthrough, runaway-line cap, ANSI stripping, CRLF/UTF-8 buffering, scrollback keys |
| `tests/test_hardening.py` | 47 | Audit regressions: config limits, BSSID scope, vault tamper/rollback and legacy-prefix gate, backup prevalidation/CRC/rollback, upload queue single-service/concurrency/malformed rows, upload target resolution and curl-config secrecy, GPS validation, unique recordings, retention freshness, BadUSB upload token gate, password-gated web terminal, dashboard POST/form guards, UI-thread job callbacks, off-host login forms, payload entry traversal and Hub catalog/provenance/scope guards, IPv6 parsing, export cleanup, Sub-GHz pack malformed JSONL, APNet rule preservation, KTOX rollback, Evil Portal/MITM recovery, plug/GATT/update cleanup, setup symlink refusal, health marker validation, crash state corruption, pet mood previews and WEP posture |
| `tests/test_hardening_round3.py` | 29 | Third-audit regressions: privacy wrap/fit redaction, payload entry containment/target gating/args, network option injection, corrupt mission/tracker/radio/pet/upload state, theme size clamps, job timer cleanup, non-ASCII password compare, web Host/Origin/clickjacking, corrupt settings fail-closed, diagnostics/log permissions, Hub API active enforcement and wrappers, EAP/Kismet leases, ZeroDesk/qr symlink safety, calibration parsing, PMF bits, hashcat status lines, compact temp cleanup, BadUSB gadget teardown, monitor default-route exclusion, hits filtering and webterm reaping |
| `tests/test_activity.py` | 6 | Multi-listener session logs, persistent activity feed, unread/read/clear state, noise filtering, Ctrl+N/Ctrl+K hotkeys, inline command search and loot/wardrive search |
| `tests/test_health.py` | 5 | Bounded directory sizing, storage categories, host snapshot/lines, health screen construction and cleanup delegation |
| `tests/test_upgrades.py` | 7 | Antenna labels, independent WiGLE/WDGWars queue retry, fix-before-record, session summary the new Mission Control/GPS/Adapter screens, and monitor-mode wardrive preference/fallback |
| `tests/test_update.py` | 23 | OTA feed, version ordering, checksum, manifest validation, artifact safety, staged atomic apply, escaping paths and symlinks, a missing package tree, bounded downloads, pruning, download/extract preflight, install verification, health marker, watchdog rollback and automatic backup retention |
| `tests/test_ui.py` | 24 | Every module constructs and renders at 320×170, category carousel fit/animation, category switching and direct selection, help, updates, capability/recovery screens, live-scan screen, Wi-Fi-first boot |

The tests do not require `/dev/fb0`, `/dev/input`, root, a radio or a network
connection. Network-facing active helpers are either dry-run or expected to be
refused.

## 3. Scripted simulator flow

`tools/smoke_flow.py` drives the real screen stack and payload runner in
simulator mode:

```sh
/tmp/cinder-venv/bin/python tools/smoke_flow.py
```

Recorded host result: **passed**. The same flow also passed on the target
(see section 1.5). It moves the dashboard selection to **Payloads**, opens the
self-test, runs a dry run, opens an active payload, verifies the safe
confirmation choice, cancels, and checks that no job or TX counter was
started.

## 4. Screenshots

`tools/render_screens.py` draws every screen through the same canvas code used
on the device, at 3× scale (960×510):

```sh
/tmp/cinder-venv/bin/python tools/render_screens.py
```

The output is 31 device PNGs in `docs/screenshots/`. The virtual web UI
screenshot `25-virtual-web.png` is captured separately from a headless browser
rather than by `render_screens.py`.

| File | Screen |
|---|---|
| `01-home.png` | Dashboard |
| `02-home-payloads.png` | Dashboard with Payloads selected |
| `03-wifi.png` | Wi-Fi recon |
| `04-bluetooth.png` | Bluetooth inventory |
| `05-network.png` | Network utilities |
| `06-payloads.png` | Payload list |
| `07-infrared.png` | Infrared |
| `08-usb-serial.png` | USB / serial |
| `09-gpio.png` | GPIO / I²C |
| `10-camera-audio.png` | Camera / audio |
| `11-logs.png` | Local logs |
| `12-system.png` | System |
| `13-settings.png` | Settings |
| `14-help.png` | Key help |
| `15-recovery.png` | Help / recovery |
| `16-payload-output.png` | Payload output and progress |
| `17-active-confirm.png` | Active-action confirmation |
| `18-updates.png` | Update policy and image marker |
| `19-wifi-live-scan.png` | Continuous Wi-Fi live scan |
| `20-evil-portal.png` | Evil Portal settings and start screen |
| `21-home-amber.png` | Alternate Pager Amber theme on Home |
| `22-themes.png` | Theme picker in Settings |
| `23-recon-managed.png` | Recon AP scan on the built-in Wi-Fi chip |
| `24-wifi-ops.png` | Wi-Fi Ops hub |
| `41-onslaught-running.png` | ONSLAUGHT login storm in progress |
| `42-onslaught-breach.png` | ONSLAUGHT breach vault open |
| `43-aftermath-running.png` | AFTERMATH authenticated surface map running |
| `44-aftermath-pivot.png` | AFTERMATH pivot-ready web map |
| `45-nfc-ghost-card.png` | NFC Ghost tag dossier with saved card |
| `46-nfc-ghost-cloning.png` | NFC Ghost cloning pages to a target tag |
| `47-nfc-ghost-emulating.png` | NFC Ghost emulating a Type 2 card |

Screenshots are rendered from simulator fixtures. They show layout; the
physical dashboard was confirmed separately.

## 5. Image build and structural verification

Build command:

```sh
./tools/build-image.sh
```

Base: a verified Kali Linux 2026.3 arm64 Raspberry Pi image with the
CardputerZero graft (`../build/darkcard.img`, kernel
`6.18.39+rpt-rpi-v8`). The builder uses a qcow2 overlay, `guestfish` file
injection and `qemu-img convert`; it does not need root and does not execute
arm64 binaries on the host.

Recorded artifact from the 0.1.1 build:

| Item | Value |
|---|---|
| Path | `build/cinder-cardputerzero.img` |
| Format | raw |
| Virtual size | 20,220,215,296 bytes (18.8 GiB / 19,283 MiB) |
| Checksum | `build/cinder-cardputerzero.img.sha256` |

The checksum changes whenever the image is rebuilt. Verify the artifact you
actually have rather than copying a hash from prose:

```sh
cd build
sha256sum -c cinder-cardputerzero.img.sha256
```

What the builder verifies with a read-only `guestfish` mount:

- `/opt/cinder` exists and contains the application, payloads, docs and tools;
- `/opt/cinder/cinder/__main__.py` and the built-in self-test manifest exist;
- `/opt/cinder/assets/fonts/DejaVuSansMono.ttf` exists (the panel font);
- `/opt/cinder/assets/portals/en/google.html` and the portal README exist;
- the optional AGPL `assets/portals/bruce/` set, its `NOTICE.md` and `LICENSE`
  exist;
- `/opt/cinder/assets/themes/cinder-default/theme.json` and
  `/opt/cinder/assets/themes/pager-amber/theme.json` exist;
- the Wi-Fi Ops modules (`pineap.py`, `cracking.py`, `wifiops.py`) and
  `docs/wifiops.md` exist;
- `/etc/systemd/system/cinder.service` exists;
- `/var/lib/cinder` and `/var/log/cinder` exist;
- `cinder.service` is linked into `multi-user.target.wants`;
- `display-manager.service` and `getty@tty1` are removed/disabled.

This is a filesystem-layout check. The 0.1.1 code was also booted from an
updated card; see section 1.

## 6. What is still unverified

| Area | Status | Why |
|---|---|---|
| Panel colour order / gamma | UNVERIFIED | The dashboard and test card look correct, but no colourimeter or reference test was used |
| Full text entry | PARTIAL | No-Fn arrows and letter typing were confirmed, but a long editor session was not run |
| Wi-Fi live rescan from the UI | UNVERIFIED | `nmcli` scanning was exercised from a shell, not by the menu action |
| Continuous Wi-Fi scan (on-panel list) | UNVERIFIED | Scanner backend verified on device (§1.6); the live list view was not observed on the display |
| Wi-Fi target payload menu (on-panel) | UNVERIFIED | Target conversion, payload filtering and navigation are host-tested; the full scan → target → payload flow was not observed on the display |
| SCALPEL capture | UNVERIFIED | The internal radio has no monitor mode; command construction and gating are host-tested, but no monitor-capable adapter was attached |
| Recon managed fallback | READY | Internal `iw scan`/NetworkManager fallback and managed interface pick are host-tested, including ingest and snapshots; the on-device managed Recon screen was not observed in this pass |
| Wi-Fi Ops radio paths | READY | PineAP config/filters/NAT commands, cracking/WPS parsers, dashboard HTTP and screen construction are host-tested; live PineAP/EAP/cracking/Kismet runs were not exercised in this pass |
| NFC Ghost live card path | UNVERIFIED | NDEF/Type 2 parsing, emulation responses, sessions and screens are host-tested with a fake ST25R3916 backend; the runtime SPI overlay loader and missing-cap fault path were exercised on the device, but a live ST25R3916 read/clone/write/emulate run awaits a seated Cap CC1101 (the test unit had the LoRa cap attached) |
| AFTERMATH web crawl | READY | Host-tested against a local authenticated mock web app; no live third-party site was crawled in this pass |
| Boot into Wi-Fi (cold boot) | UNVERIFIED | The setting is tested in the simulator; not yet observed across a reboot |
| Active network probes | UNVERIFIED | Ping/TCP/HTTP/traceroute were not sent during the hardware run |
| Bluetooth active recon | VERIFIED | `btmgmt find` returned BLE/BR-EDR addresses, type, RSSI and flags across repeated scans; discovery was stopped cleanly; no pairing was performed |
| Ported Pager payloads | GITGREP, PHONEPHREAK, IoTJACK Recon, MIRRORCAST, PWRLVL9000 | VERIFIED | Engines run through the CINDER runner; GITGREP scanned a public repo, MIRRORCAST scanned the LAN, PWRLVL served a token-gated console with shell disabled |
| IR universal remote | READY | 58-brand database and raw pulse send are host-tested; NEC/Sony/RC5/JVC frames were accepted by `/dev/lirc0`, but no TV was available for an end-to-end key test |
| IR receive with a named remote | PARTIAL | Raw pulses were captured; no remote definition was decoded |
| LoRa / APRS | UNVERIFIED | SX1262 did not respond on SPI and the antenna switch at I2C `0x43` was not detected; reseat the cap and check EXT 5 V |
| Audio record | UNVERIFIED | Capture device enumerated, microphone not recorded |
| Camera | UNAVAILABLE | No capture CLI; IMX219 probe fails on this unit |
| GPIO writes | DISABLED | Deliberately not exposed |
| Active payload against equipment | UNVERIFIED | Only the self-test dry run was executed |
| Poweroff / reboot actions | UNVERIFIED | Not triggered from the UI |
| Thermal / battery endurance | UNVERIFIED | One snapshot only; no drain or stress test |

## 7. Honest limits of these tests

- Host unit tests run on x86_64; the target smoke flow ran on ARM.
- The target run used one CM0 unit and one microSD card.
- The simulator uses fixture data; it does not call real radios.
- The image layout check cannot detect a kernel/overlay mismatch.
- No thermal, power, startup-time or battery-drain measurement has been made.
- A passing test is not a promise that a different unit or card will behave
  identically.
