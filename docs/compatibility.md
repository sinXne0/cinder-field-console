# Compatibility and hardware status

This document describes **CINDER 0.83.0**. New in 0.83.0: third deep audit
hardening — web Host/Origin/DNS-rebinding and framing limits, concurrent login
rate limits and session caps, terminal PTY/process lifetime safety, privacy
redaction before text wrapping, payload entry containment/target gating/log
redaction, corrupt-state recovery across mission/tracker/radio/pet/theme and
settings files, SCALPEL BSSID scope and private handshakes, EAP/Kismet lease
cleanup, default-route adapter protection, WIDS state bounds, parser fixes,
bounded archive imports, TLS handshakes off the accept loop, and broader
diagnostics/log redaction. All fixes are host-tested; no physical-device run
was performed in this audit pass.

Status words used everywhere in CINDER:

| Status | Meaning |
|---|---|
| **VERIFIED** | Exercised on a physical CardputerZero (CM0 Rev 1.0) with the recorded image. |
| **READY** | Exercised by the host test suite; no hardware needed. |
| **UNVERIFIED** | Dependencies and device nodes exist, but the physical path has not been exercised. |
| **DEGRADED** | Part of the path is verified and part is not (for example IR receive works but the physical TV path was not exercised). |
| **UNAVAILABLE** | A required dependency, node or piece of hardware is absent in this image/unit. The menu item is disabled with a reason. |
| **DISABLED** | Deliberately not exposed for safety or scope reasons. |

The application never upgrades `UNVERIFIED` to `VERIFIED` on its own. The
hardware evidence behind each **VERIFIED** row is in
[testing.md](testing.md).

## Module matrix

| Module | Backend | Status | Notes |
|---|---|---|---|
| Framebuffer UI | `/dev/fb_lcd` → panel fb → `/dev/fb0`, Pillow | VERIFIED | 320×170, 16 bpp, stride 640; unblanked via sysfs + `FBIOBLANK`; cold boot to dashboard confirmed |
| Theme engine | Pager-style theme folders + JSON layers + PNG assets | READY | Host-tested: theme discovery, palette apply/reset, dashboard background, status bar states, custom user theme, and live picker. Cinder Default and Pager Amber render in the simulator; the on-device theme switch was not exercised in this pass |
| Keyboard | raw `/dev/input/event*` | VERIFIED | TCA8418 at `event3`; Fn arrows plus no-Fn Z/X/C/F navigation, Enter, Esc, Backspace and letter keys captured |
| Wi-Fi inventory | `nmcli`, `iw` | VERIFIED | `nmcli dev wifi` listed APs; no automatic monitor switch. Internal radio is 2.4 GHz 802.11 b/g/n only |
| Wi-Fi live rescan | `nmcli dev wifi rescan` | UNVERIFIED | **ACTIVE**, confirmed, scope-gated; shell scan worked, menu action not run |
| Wi-Fi continuous scan | `iw dev wlan0 scan` loop | VERIFIED | Beacon parser and scan loop exercised on device (§1.6); on-panel list view not yet observed |
| Wi-Fi link diagnostics | `iw dev link/info`, `nmcli dev show` | VERIFIED | Link and address read from the connected `wlan0` |
| Recon (AP/client/probe + managed fallback) | raw `AF_PACKET` monitor capture + `iw` channel hop; managed `iw scan`/NetworkManager fallback | READY | Parser, scanner, monitor detection via `iw`, monitor self-test/fallback, raw-frame and parse counters, managed `iw`/NetworkManager fallback and merge, managed interface pick (USB preferred), per-AP client filtering, cached AP mode, export and UI are host-tested. Monitor capture was not exercised in this pass; without a usable adapter Recon uses the internal managed AP scan. AP detail shows client MACs inline when monitor data exists |
| WiGLE wardrive | gpsd/phone GPS + WiGLE CSV v1.6 | DEGRADED | CSV, GPS, credentials, local HTTPS keys/GPS UI and upload path implemented. Streaming curl progress, size-scaled timeouts, cancellation and large-CSV chunking (WDGWars 30 MiB parts, WiGLE 160 MiB parts) are host-tested; live upload needs the operator's WiGLE/WDGWars keys. A live 93 MB upload on 0.71.0 exposed the old fixed-timeout/blocking-progress bug, fixed in 0.72.0. Wardrive files manager (multi-select, batch upload, persistent upload ledger, per-service status badges, delete) is host-tested and integrated in Wardrive/Nightrider/web UI. 0.74.0 aligns stage progress labels with the overall bar and streams WDGWars BLE filtering/part splitting so large CSVs reach WDGWars without loading the whole file into RAM; live WDGWars/WiGLE upload remains operator-key dependent. 0.75.0 adds web multi-select batch upload/delete, speed/ETA/server stats, key validation endpoints, auto-upload/retention, CSV merge/compact/strip/summary tools and a redacted diagnostics ZIP; all host-tested |
| Monitor capability | `iw dev` + `iw phy info` | VERIFIED | Alfa AWUS036ACS (RTL8811AU, `0bda:0811`) uses the `88XXau` DKMS driver: managed scan (12 APs), monitor mode (844-frame capture), channel change and 5 GHz verified. The in-kernel `rtw88_8821au` driver binds but is deaf in monitor mode on kernel 6.18.39, so it is blacklisted. Internal brcmfmac is 2.4 GHz managed/AP/IBSS only and cannot monitor |
| SCALPEL capture | `airmon-ng`, `airodump-ng`, `aireplay-ng`, `wpapcap2john` | UNVERIFIED | Command construction, gating and confirm-click authorization are host-tested; no hardware capture was run because this unit has no monitor interface |
| Wi-Fi target payloads | live/saved scan → target menu → payloads | READY | Target context, manifest filtering, `CINDER_TARGET` and the native SCALPEL action are host-tested; on-panel flow not yet observed |
| BadUSB / DuckyScript | right USB-C HID gadget + CPython interpreter | UNVERIFIED | Parser, dry-run, explicit token-gated LAN upload page and transcript guards are host-tested; live HID needs the physical left switch in SLAVE and a target on the right USB-C |
| Bluetooth inventory | `bluetoothctl` | VERIFIED | `hci0` up, `F0:40:AF:90:8B:6F` |
| Bluetooth active recon | `btmgmt find` (LE + BR/EDR), `bluetoothctl` fallback | VERIFIED | **ACTIVE**, confirmed, 8 s; repeated scans returned 8–17 devices with RSSI/type/flags; `bluetoothctl scan off` cleanup keeps later scans working |
| Bluetooth baseline | local `<data>/bluetooth/baseline.json` | VERIFIED | Save, reload and `NEW` comparison exercised on the device; no cloud or network storage |
| DNS lookup | `getaddrinfo` | READY | Local resolver only, no packets sent by CINDER |
| Ping / TCP / HTTP / traceroute | `ping`, socket, `curl`, `traceroute` | UNVERIFIED | **ACTIVE**, confirmed, scope-gated; not sent in the hardware run |
| Payload runtime | `python3` subprocess | VERIFIED | Self-test dry run, SDK guard, active-confirmation cancel and logging passed on target Python 3.14.7 |
| Terminal | PTY `bash -l -i` as `kali` | VERIFIED | Login shell, Kali PATH, `nmap`, home directory and prompt exercised on the device; root supplementary groups cleared |
| GITGREP | ported engine + `curl` | VERIFIED | Local-folder scan and a public `octocat/Hello-World` repository scan completed on the device; reports written under payload data |
| PHONEPHREAK | ported offline engine | VERIFIED | UK and US example numbers parsed and reported on the device with no network access |
| CardputerZero Store | original `M5CardputerZero-AppStore` launcher app | VERIFIED | Cinder launches the stock native AppStore on the device framebuffer (same UI as the original firmware); first-run artwork prep completes and the 313-app store opens; Store tools remain under System |
| LAN Ops (Ethernet) | `arp-scan`, `nmap`, `enum4linux`, Responder, `tcpdump`, `nxc` | VERIFIED | Wired `eth0` detected as the USB Ethernet adapter; host discovery, top-port SYN scan, SMB/NetBIOS enum, Responder, PCAP capture (duration and 256 MB cap, with a silent-command watchdog), NetExec credential tests, remote command, upload + run and SMB relay-candidate discovery are wired to the active Ethernet interface with scope + confirmation. **Poison a host** picks an ARP neighbor and hands a prefilled target/interface/gateway to the MITM console |
| MITM Console | `arpspoof` (dsniff), `tcpdump`, `dsniff`, `urlsnarf`, `dnsspoof`, `tshark` (all but arpspoof optional) | READY | Scope + confirm-click gate; both-direction poisoning, neighbor/interface parsing, pcap capture (capped at 256 MB), live traffic feed/filter/pause and log, cleartext credential/URL harvest, structured harvest-hits triage with JSON export, passive tshark capture intel (DNS/SNI/HTTP/JA3), DNS spoof with a scoped answer, LAN Ops handoff, stop/teardown and crash recovery are host-tested. ARP poisoning was not exercised on hardware in this pass |
| ONSLAUGHT | stdlib HTML form discovery + urllib HTTP client; optional local wordlist | READY | Scope + one **Breach** confirm click gate every launch. Host-tested against a local mock login server: form/hidden/CSRF/submit parsing, common-path discovery, baseline auto-detect and keyword breaches, 0600 loot under `loot/onslaught`, exhaustion, HTTP 429 abort, unreachable target, stop/cancel, config round trip, streamed `.txt`/`.gz` wordlists, activity summaries, all vault/candidate/pulse screen states, scope blocking and panic stop. Live third-party login targets were not tested |
| AFTERMATH | stdlib HTML form login + urllib same-origin crawler | READY | Scope + one **Map** confirm click gate. Host-tested against a local authenticated mock web app: login failure detection, same-origin BFS, form metadata capture without submitting, skipping logout/assets/external/off-host redirects, 404 nodes, risky flags, page cap, HTTP 429 abort, unreachable target, cancel with partial sitemap, 0600 sitemap under `loot/aftermath` with no password, activity summaries, all graph/page-stream/risk-ledger states, ONSLAUGHT breach handoff, scope blocking and panic stop. Live third-party web targets were not tested |
| NFC Ghost | ST25R3916 over `/dev/spidev0.2` + BSP overlay; stdlib Type 2/NDEF/emulation | UNVERIFIED | Host-tested with a fake ST25R3916 backend: NDEF URI/Text/MIME/WiFi WSC encode/parse, Type 2 TLV/memory parsing, 4-byte and 7-byte NFC-A emulation responder (REQA/anticollision/SELECT/READ/FAST_READ/GET_VERSION/WRITE/HLTA), profile storage 0600, scan/clone/NDEF-write/emulate sessions, error/timeout paths, screen states and confirmations. On the device, the runtime SPI overlay loader and ST25R3916 missing-cap fault path were exercised; live card read/clone/emulate was not tested because the unit had the LoRa cap attached |
| IoTJACK Recon | ported LAN scan engine | VERIFIED | Loopback scan completed on the device; full LAN sweep is operator-run |
| MIRRORCAST | ported mDNS/SSDP engine | VERIFIED | `ifaces` and a live LAN scan completed on the device; honeypot ran in the host lab |
| PWRLVL9000 | ported web console + token gate | VERIFIED | Console served, API rejected without token, accepted with token, shell-disabled response confirmed on the device |
| FTKRACK | ported 802.11r capture/replay engine | READY | Hardware-free engine suite passes; dry-run and monitor detection verified. monitor adapter detected; live capture/replay not exercised in this pass |
| SHARD | ported A-MSDU injection engine (GPLv3) | READY | Simulated engine flow and dry-run verified; monitor adapter detected; live injection not exercised in this pass |
| Wi-Fi Posture Audit | `iw scan dump` + NetworkManager cache + RSN/WPA/vendor IE parser | READY | Host-tested: RSN/WPA parsing (WPA3/SAE, transition mode, PMF required/optional/off, WPS, TKIP, 802.11r/k/v, HE/EHT/MLO), grading, sorting, cached fallback, active-scan argv, JSON export 0600, screen states and AP detail. No monitor adapter needed; physical on-panel run not yet observed |
| hcxtools 8 / hashcat 8 compatibility | version parsing + `WPA*01`–`WPA*04` hash inspection | READY | Host-tested: version parsing, WPA*03/04 detection, hashcat 8+ gating, attack-lab/cracking/SCALPEL wiring. Live captures were not available in this pass |
| BLE GATT Lab | bundled Bumble HCI central + stdlib models | UNVERIFIED | Host-tested with in-memory GATT fixtures: UUID/property parsing, hex encode/decode, read/write/subscribe, profile 0600, screen flow, BT lease and panic cleanup. Live BLE peripheral connection not exercised on hardware in this pass |
| Toolchain Health | tool version probes + `apt-get` install/upgrade | READY | Host-tested: version parsing, outdated/missing classification, summary, apt argv, apt-get update job, simulator screen, report and detail screens. Live apt install/upgrade not run in this pass |
| Rogue AP / WIDS | cached scan + baseline diff; passive monitor AF_PACKET/radiotap parser | READY | Host-tested: baseline 0600 round-trip, baseline diff rules, evil-twin clusters, deauth/disassoc burst thresholds, beacon downgrade/SSID-change ingest, frame parser, simulator screen flow, monitor start/stop and panic cleanup. Live monitor-mode hardware run not exercised in this pass |
| AFTERMATH API surface | HTML script refs + JS endpoint extractor + OpenAPI/Swagger parser + GET GraphQL introspection | READY | Host-tested end-to-end against a local authenticated mock app: JS bundle fetch/limit, inline scripts, API-like forms, OpenAPI JSON/YAML, GraphQL schema parsing, sitemap `api` 0600 payload with no password, screen API view. Live third-party API apps were not tested |
| IoT / Matter mDNS discovery | stdlib UDP mDNS query + DNS compression/PTR/SRV/TXT/A/AAAA parser | READY | Host-tested: query builder, record parser, compression pointers, Matter/Thread/HomeKit TXT decode, summary, JSON export 0600, simulator screen and detail views. Live LAN multicast discovery was not exercised on hardware in this pass |
| RF Sensors (rtl_433) | `rtl_433 -F json` subprocess + JSON reader + simulator fixture | UNVERIFIED | Host-tested: JSON parse/classification, extras, argv, session reader/state, export 0600, screen capture/band/export/detail and panic cleanup with a fake process. Live RTL-SDR decode requires an RTL-SDR dongle + rtl_433 |
| ZeroDesk | `zerodesk-cp0` service | VERIFIED | Installed 0.4.3 on the device, serves HTTP on ports 80 and 8686; CINDER reports/controls the unit and prepares the headless Kali XFCE Wayland session used by its Linux Desktop window |
| ZeroDesk Store install | browser Store → apt/dpkg | VERIFIED | Cache ownership repaired; installed the `2048` Store package end to end on the device |
| Apps / Store modules | `.desktop` inventory + ZeroDesk URLs | VERIFIED | Installed launcher apps parsed on the device; Store address/QR/permission actions wired |
| Planes Overhead | static APPLaunch app + adsb.lol | VERIFIED | Installed 0.1.1; CINDER hands `/dev/fb0` to it and resumes on exit; live feed reachable. Launch output/exit code is logged to `/var/log/cinder/apps.log` and shown in Apps → Planes → Launch log |
| IR receive | `mode2 -H default` + RX `/dev/lirc*` | VERIFIED | RX is `/dev/lirc1`; 746 raw pulse/space lines captured from a remote |
| IR universal remote | raw pulse send on `/dev/lirc0` + irdb database | READY | 58-brand NEC/NECx, Sony SIRC, RC5 and JVC database host-tested; raw send exercised on the device and the receiver saw the carrier. No television was available for an end-to-end key test. Contains/accesses irdb by Simon Peter and contributors, used under permission |
| BLE tracker detector | `btmon -M` + `btmgmt find` advertisement parser | READY | Find My/Tile/SmartTag/Chipolo patterns, persistent state/sightings and known-device suppression host-tested; live BLE scan and restart persistence exercised on the device |
| Wi-Fi Spectrum | cached/managed 2.4 GHz scan; monitor + channel hop on a USB adapter; optional `rtl_power` + RTL-SDR | VERIFIED on AWUS036ACS for monitor/hop; RTL-SDR host-tested | Host-tested: cached snapshot bars, survey/busy/noise merge, BSS Load and width parsing, best-channel scoring, interference/congested flags, channel/AP detail, AP list, monitor-entry conversion, band detection, waterfall rendering, RTL-SDR CSV parsing, source/band switching and CSV+JSON export. Internal radio is 2.4 GHz managed-only; 5 GHz and monitor hopping need a compatible USB adapter. Channel occupancy is not a raw FFT; a real spectrum needs an RTL-SDR dongle |
| RF survey | Wi-Fi/BLE/LoRa RSSI + GPS → JSONL/CSV/GeoJSON | VERIFIED | On-device HTTPS map and phone GPS page returned 200; a 12-sample survey received 12 phone GPS fixes. Panel heatmap/channel view, restart reset, unique JSONL files, GPS validation and exports are host-tested |
| Wi-Fi Attack Lab | airmon-ng/aireplay-ng, hcxdumptool, hostapd/dnsmasq, Scapy, wash/reaver | VERIFIED | Monitor setup on `wlan0`, deauth, PMKID capture file, beacon flood, rogue AP portal and WPS scan were exercised with a self-test target. Targets merge live Recon and cache; radio leases and panic stop are host-tested and exercised on device. No real target handshake was cracked |
| Evil Portal | hostapd/dnsmasq + Python captive HTTP server | READY | Host-tested: template discovery and `<!-- AP="..." -->` parsing, form capture to CSV, password modes, token-gated `/creds`/`/ssid`/`/clear`, captive-probe redirects, screen construction and run gating. Live AP, deauth and password verification were not exercised in this pass. The engine and `assets/portals/en/` are original MIT work; the optional `assets/portals/bruce/` templates are verbatim AGPL-3.0 with their own NOTICE/licence |
| Wi-Fi Ops | PineAP pool/responder, cracking queue, WPS, EAP, chain, PCAP/channels, dashboard, Kismet | READY | Host-tested: pool persistence/config, MAC filters and NAT rules, capture discovery/cracking parsers, WPS parsers, dashboard HTTP/token/download, screen construction. Live AP/cracking/EAP/Kismet paths need external tools and were not exercised in this pass |
| KTOX bridge | installed KTOX suite + systemd WebUI services + native app | READY | Host-tested: discovery/version, loot listing/safe previews, status/capability, radio-busy refusal, start/stop logging and screen construction. KTOX itself is not bundled; the self-installer clone/copy/unit logic and native frame/input bridge are host-tested with fakes/shims/snapshots, but a live GitHub install, KTOX process and attacks were not exercised in this pass |
| Virtual Cardputer web UI | in-process Canvas mirror + virtual input source + password/session HTTP | READY | Host-tested: key mapping/modifiers, PNG frame caching, password hashing/defaults, login/logout sessions, session-gated frames/status, dashboard POST controls, form typing preservation, password-protected web terminal, key injection into `InputManager`, web-driven Home/list navigation, panic endpoint, login rate limiting, Settings password entry, sign-in shell, address filtering, busy-port fallback, and a headless-browser render. The physical-device screen/evdev path uses the same `Display`/`InputManager` hooks but was not observed in this pass |
| Radio arbiter / panic stop | monitor+BLE leases, interface picker, `panic-stop` | VERIFIED | Preferred USB `wlan0` selected, default-route `wlan1` refused, lease exclusion tested, and panic stop released the survey server/threads/lease on device |
| LoRa / APRS | SX1262 over `/dev/spidev0.1` + GPIO 22/23/26 + PI4IOE 0x43 | UNVERIFIED | Region/APRS/session/UI code is host-tested; the Cap LoRa-1262 antenna switch was not detected at I2C `0x43` during the hardware run. Reseat the cap and check EXT 5 V |
| USB inventory | `lsusb`, `lsblk` | VERIFIED | Root hub, Genesys hub and USB Ethernet adapter enumerated |
| Serial ports | `/dev/ttyACM*`, `ttyUSB*`, … | VERIFIED | No serial device was attached; presence scan returned none |
| GPIO read | `gpiodetect`, `gpioinfo`, `gpioget` | VERIFIED | `gpiochip0/1/2` and 54+1+14 lines reported |
| GPIO write | — | DISABLED | Not exposed in this release |
| I²C scan | `i2cdetect -y 1` | VERIFIED | Responded on `0x10`, `0x34`, `0x51`, `0x68` |
| Camera capture | `rpicam-still` / `libcamera-still` | UNAVAILABLE | No CLI; IMX219 probe fails with `-121` on this unit |
| Audio playback | `aplay` | VERIFIED | ES8389 is the default card; test tone was audible |
| Audio record | `arecord` | UNVERIFIED | Capture device enumerated; microphone not recorded |
| Battery / charger | `/sys/class/power_supply` | VERIFIED | BQ27220: 90%, 4.008 V, discharging, health Good |
| Thermal | `/sys/class/thermal` | VERIFIED | Two zones read (48.3 °C and 35.1 °C during the run) |
| RTC | `/sys/class/rtc/rtc0` | VERIFIED | `rtc-ds1307 1-0032` returned a valid date/time |
| Loot browser | local `/var/lib/cinder/loot` + preview/delete | READY | Host-tested: scoped listing/summary, text and bounded hex preview, outside-path/symlink refusal, guarded delete and the System entry. Loot is local only; the web UI can export a ZIP |
| Logs | local filesystem | VERIFIED | Session files written under `/var/log/cinder` on the device |
| Settings | JSON file | READY | Atomic write; 0.80 adds workspace profile, OTA channel and opt-in apply-on-charge settings, plus web GET/POST `/api/settings` |
| Workspace profiles / Field Flow | Settings presets + Mission & Report + Jobs centre | READY | Host-tested: Field/Lab/Passive/Travel presets with persisted `workspace_profile`, named mission start/stop/notes, redacted Markdown/HTML/manifest/timeline/loot-index report ZIP under `loot/reports`, Jobs centre (`Ctrl+J`) active/recent/cancel/detail. No physical-device pass |
| Cinder Doctor / Setup wizard / Caps | capability probes, health snapshot, toolchain, upload state | READY | Host-tested: grouped checks with status/action, summary, text report, diagnostics action, guided Setup wizard, cap/radio/power rail view. Simulator reports degraded/unverified hardware rows by design |
| Config backups | ZIP manifest + settings.json + baselines/themes/mission/ledger | READY | Host-tested: export excludes password hash/API keys by default, optional secret export is explicit, import validates manifest/paths/size and restores settings/scope/baselines/themes/mission; web export/import + on-device Backup screen |
| Encrypted vault | OpenSSL AES-256-CBC + PBKDF2 (200k, SHA-256) + HMAC-SHA256 envelope | READY | Host-tested: lock removes original loot file, tamper/wrong passphrase rejected before writes, legacy `Salted__` entries remain readable, failed unlink rolls back the entry, unlock restores loot path; passphrase never stored (passed via pipe); requires `openssl` CLI |
| Licenses / SBOM | bundled component inventory + notices | READY | Host-tested screen listing app, PAGERCTL, Bumble, Pillow, Pwnagotchi and upstream components with license/author notes |
| Cinder Daylight theme + UI components | Pager theme palette + `cinder/ui/components.py` | READY | Host-tested: built-in theme discovery/load/palette, Home render with daylight, badge/meter/key-value/section pixel checks, performance draw budgets |
| Payload Hub 2.0 | signed catalog + hub-meta + grants + preflight | READY | Host-tested: installed/update version display, requirements preflight (tools/payloads), changelog view, install confirmation with scopes/notes, uninstall removes payload dir and revokes scope grant |
| OTA 0.80 | signed feed channel manifests + auto-apply worker | READY | Host-tested: stable/beta manifest selection, release notes view, apply-on-charge disabled/charging/up-to-date/staged/failure-rollback, state file, rate limit, backup version detail, rollback UX |
| Toolchain self-test / source build | version probes + confirmed apt/git/make/cmake runner | READY | Host-tested with injected tool/run/runner: selftest pass/outdated/missing, recipe text, ordered source-build steps and cleanup; no real network/source build run in this pass |
| Web UI 0.80 | HTTP + SSE + PWA + config/diagnostics export | READY | Host-tested: manifest/service worker public routes, authenticated settings GET/POST validation, backup export/import, diagnostics ZIP download, events payload + 401 gate, HTML controls. Live browser/device pass not re-run |
| Crash recovery | top-level handler + local report + diagnostics | READY | Host-tested: redacted crash report 0600, diagnostics bundle attempt, next-start recovery activity once, error Output screen `d` diagnostics action, `main()` catches top-level exceptions and returns 1 |
| Release metadata check | `tools/check-release.py` | READY | Host-tested: version consistency across version.py/pyproject/CHANGELOG/README/compatibility, build date, performance budgets doc and bundled Hub public key |
| System actions | `systemctl reboot/poweroff` | UNVERIFIED | Confirmed before acting; not triggered in the hardware run |

## Application compatibility

| Item | Requirement |
|---|---|
| OS | Debian/Kali arm64 with systemd |
| Python | 3.9+ (verified image ships 3.14.7) |
| Python packages | `Pillow` required; `numpy` optional (faster RGB565) |
| Display | Linux framebuffer; prefers `CINDER_FB`, `/dev/fb_lcd`, a sysfs panel match, then `/dev/fb0`. 16 bpp RGB565 and 32 bpp BGRX are supported |
| Input | Linux evdev keyboard; TCA8418 preferred, keyboard-like fallback |
| Payload packages | Standard library by default; extra modules must be installed in the image |
| Architecture | aarch64 target; host tests run on x86_64 |

## CardputerZero revision caveats

- Official docs: 1750 mAh battery. Some secondary sources: 1500 mAh.
- Official docs: Bluetooth 4.2/BLE. Some secondary sources: Bluetooth 5.0.
- The 320×170 geometry is confirmed on the tested unit. Colour order, gamma
  and long-term backlight behaviour were not measured.
- The arrow glyphs are printed on Z/X/C/F. The keyboard only emits real
  arrow keycodes while Fn is held, so CINDER aliases the plain letters in
  navigation views. Text fields keep the letters and accept Alt+Z/X/C/F for
  cursor movement.
- The standard model has a camera connector and IR transceiver; the tested
  unit's IMX219 probe failed, so camera support cannot be assumed.

## Known limitations

1. **Camera is unavailable** on this image/unit: no tested capture CLI and the
   IMX219 probe fails.
2. **IR send** uses a direct `gpio-ir-tx` pulse path, so lircd is no longer
   required. The bundled database covers common TV brands.
3. **GPIO writes** are intentionally absent.
4. **Internal Wi-Fi monitor mode** is unavailable: the CM0's BCM43439 `wlan0`
   advertises IBSS/managed/AP/P2P only. A monitor-capable USB adapter is
   required; the verified kernel loads `rtl88XXau`. SCALPEL, SHARD and FTKRACK
   must use the adapter interface, not `wlan0`. Active SCALPEL sends scoped
   deauth frames and requires a confirm click; it is not a
   background or automatic path.
5. **Active network probes** were not sent during the hardware run; their
   code paths remain host-tested and scope-gated.
6. **Full text entry and editor use** were not exhaustively exercised on the
   physical keyboard.
