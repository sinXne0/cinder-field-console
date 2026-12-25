# Virtual Cardputer web UI

Cinder can mirror the live device screen to a browser and accept key events
from that browser. The page is a virtual Cardputer Zero: the same 320×170
framebuffer, the same menus, jobs, confirmations and radio state.

It is deliberately **not** a second console. The service shares the running
`App` instance, so opening a menu, answering a dialog or pressing a keypad
button in the browser acts on the device session. Nothing is launched twice.

![Virtual Cardputer web UI](screenshots/25-virtual-web.png)

## Start it

On the device:

1. Open **Settings → Virtual Web UI**.
2. Select **Virtual Web UI** to start it.
3. Select **Web UI address** to show the URL and password status.
4. Open that URL on a phone or laptop on the same network. No sign-in is
   required by default.

From a checkout or a headless simulator:

```sh
python3 -m cinder --sim --webui
python3 -m cinder --webui --webui-port 8081
```

The CLI prints the URL:

```text
CINDER virtual web UI: http://192.168.1.50:8081/
```

Settings:

| Setting | Meaning |
|---|---|
| **Virtual Web UI** | Starts or stops the service for this session. |
| **Web UI address** | Shows the URL, password status, frame health and warnings. |
| **Web UI port** | Preferred TCP port (1024–65535). The service falls back to the next three ports if it is busy. |
| **Web UI autostart** | Starts the service when Cinder boots. |
| **Password protection** | Off by default (open access). Turn on to require a password. |
| **Web UI password** | Sets a custom password when protection is on. **`default`** resets it to `admin`. |

Open access is the default: the Store, screen mirror, keys and panic endpoint
work without a password. This is convenient on a trusted network but means
anyone who can reach the URL can control Cinder. Turn on **Password
protection** if that is not acceptable; the default password is then
**`admin`**. Passwords are stored as a PBKDF2-SHA256 hash, not plaintext.
Setting a new password enables protection and signs out every existing browser
session. The first-boot setup wizard keeps `admin` protection on when its
web UI password field is left blank. The web Kali terminal requires password
protection (it returns HTTP 403 while open access is active).

The default port is `8081`. The separate DarkCard package runs
`darkcard-web.service` on `8080`, so Cinder deliberately uses the next port;
the Wi-Fi Ops dashboard uses `8090`. If 8081 is busy, Cinder tries 8082-8084
and the Settings screen shows the actual port.

## Sub-GHz upload

The web UI has a **Sub-GHz import** panel. Select or drag `.sub`, HackRF
`.raw`/`.iq`, or a `.zip` of a repository; Cinder uploads the file to the
device, converts it and skips duplicates by timing fingerprint. No path
typing and no SSH copy needed.

- RAW Flipper files become replayable captures.
- Key-only and FSK `.sub` files are indexed but not replayable.
- For HackRF IQ, pick the sample rate and centre frequency in the panel.
- ZIP files are extracted safely (no absolute paths or `..`, supported
  suffixes only, size-capped) and imported recursively.

The panel uses the same open access as the rest of the web UI; enable
**Settings → Password protection** if the device is reachable by others.

## Settings, shell colour and loot export

The header has a **SETTINGS** button. It opens a drawer with:

- **Shell colour** — Graphite, Olive, Teal, Blue, Violet and Crimson presets,
  plus a hue slider. The tint is applied to the Cardputer shell only (not the
  live screen) and is remembered in that browser.
- **EXPORT LOOT (.zip)** — downloads everything under
  `/var/lib/cinder/loot/` as a ZIP with a `MANIFEST.txt`: handshakes, PMKID
  captures, PCAPs, portal credentials and other local loot.
- **KALI TERMINAL** — opens the browser terminal page.

![Web settings](screenshots/26-web-settings.png)

The loot export is session-gated. It contains sensitive captures and
credentials; treat the ZIP like the device itself.

## Kali terminal page

**SETTINGS → KALI TERMINAL** opens `/terminal`, a real PTY-backed Kali shell on
the card. It runs as the `kali` user with the Kali tool path, the same user as
the on-device terminal.

![Web terminal](screenshots/27-web-terminal.png)

The input is line-based: type a command and press Enter. The toolbar sends
Ctrl+C, Ctrl+D, Tab, Esc and arrow keys directly. Full-screen/ncurses programs
may render imperfectly; use SSH for those.

The terminal requires password protection and an authenticated session, and
closes when the web UI stops. While open access is active, `/terminal` and
`/api/terminal/*` return HTTP 403 with a reminder to enable password
protection. It is a real shell on the card, so the password grants the same
access as the physical keyboard.

## Security model

The service binds `0.0.0.0` so a phone can reach it. The page and
`/api/login` are public; every other route requires a signed-in session:

```text
http://<device-ip>:8081/
```

With **Password protection** on, sign-in creates an `HttpOnly`,
`SameSite=Strict` session cookie valid for 12 hours. The cookie is stored in
memory, so restarting Cinder signs everyone out. Eight failed logins from one
address in 60 seconds lock that address out for 30 seconds.

The default protected password is **`admin`**. **Change it** under
**Settings → Web UI password**. A custom password is stored as a salted
PBKDF2-SHA256 hash; the URL does not contain the password. If the password
is changed, all existing sessions are invalidated.

**Web access is equivalent to physical access.** Anyone who can open the page
can press keys, including confirmation dialogs for active radio actions. Open
access is intended for a trusted network; enable password protection if the
device is reachable by others. The page sets `Referrer-Policy: no-referrer`, a restrictive
Content-Security-Policy and `Cache-Control: no-store`.

`Ctrl+Q` is refused by the server and the page so a browser cannot terminate
the Cinder console. Stop the service from Settings or stop Cinder on the
device. The **Panic stop** button sends `Ctrl+X`, which is the same panic stop
as the physical keyboard.

The page is served over plain HTTP, so the password is not encrypted in
transit. Put it behind an SSH tunnel or a TLS reverse proxy if the network is
not trusted. Do not reuse a sensitive password here.

## Keypad

The page uses the actual **Cardputer Zero shell** (`assets/cp0-dark.png`, the
project’s DarkCard render) with the live screen and transparent key hit areas
overlaid at the printed positions.
Tap the printed keys on the shell. A second on-screen keypad in the side panel
remains available for arrows, modifiers and the symbol/function layers.

- the printed `ESC`, `TAB`, number, QWERTY, ASDF and ZXCV keys on the shell
- `SYM` switches to the symbol layer, `FN` to function/navigation keys
- `SHIFT`, `CTRL` and `ALT` latch for the next key
- `SPACE`, `OK` and the side keypad's arrow keys

A computer keyboard works at the same time. Named keys (`Enter`, `Escape`,
arrows, `F1`–`F12`, `Home`, `End`, `PageUp`, `PageDown`, `Insert`, `Delete`)
are mapped directly. Letters and punctuation use the same key names and Shift
state as the physical TCA8418 keyboard, so text prompts behave normally.

On a phone, a normal click/tap sends the key; pointer events are only for the
pressed-key visual. The **last key** accepted from the browser is shown under
the keypad so you can see whether input reached the device.

On Home, **UP/DN** change category and **LT/RT** pick a card. In lists, UP/DN
move the selection. Dialogs accept both UP/DN and LEFT/RIGHT.

`Z`/`X`/`C`/`F` still act as arrows on menus, exactly like the device. Text
fields keep those letters and accept `Alt+Z/X/C/F` for cursor movement.

## How the mirror works

Two small hooks keep the page honest:

- `Display.present()` copies each frame and calls registered mirror callbacks.
  The web service keeps the latest frame and encodes it as PNG on demand,
  caching the result until the frame version changes.
- `InputManager.poll()` drains attached virtual sources alongside evdev, so web
  keys and physical keys reach the same screen stack.

The page polls `/api/status` every 150 ms and draws `/frame.png` into a
double-buffered `<canvas>` when the frame sequence changes. Cinder redraws
immediately on input or job output, every 0.5 s when idle, and at about 10 fps
while a browser is connected.

LAN addresses are cached for 20 seconds, so status polling does not run
`hostname -I` on every request. PNGs use fast compression and the canvas keeps
the previous frame visible while the next one loads.

If a native full-screen app takes over `/dev/fb0`, Cinder pauses drawing and
the mirrored frame stops updating until that app exits. This is the same
behaviour as the physical panel.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | Virtual Cardputer page (public shell) |
| POST | `/api/login` | `{"password": "..."}`; sets the session cookie |
| POST | `/api/logout` | Clears the current session |
| GET | `/frame.png` | Latest screen as PNG (session required) |
| GET | `/api/status` | Version, port, screen sequence, title, frame age, uptime |
| POST | `/api/key` | `{"key": "enter", "mods": ["shift"]}` |
| POST | `/api/panic` | `Ctrl+X` panic stop |
| GET | `/export/loot.zip` | Export the local loot tree as ZIP |
| GET | `/terminal` | Kali PTY terminal page (password protection required) |
| GET | `/api/terminal/state` | Terminal text/running state |
| POST | `/api/terminal/start` | Start/restart the shell |
| POST | `/api/terminal/input` | `{"data": "..."}` raw terminal input |
| POST | `/api/terminal/stop` | Stop the shell |

POST bodies are limited to 4 KiB. Unknown keys, unknown modifiers and
`Ctrl+Q` return HTTP 400. A missing or expired session returns HTTP 401; a
locked-out login address returns HTTP 429.

## Port conflicts

`8080` is not the Cinder port on a device that also has the DarkCard package.
That package installs a user service:

```text
darkcard-web.service  -> 0.0.0.0:8080
```

It serves the DarkCard launcher and may show RaspyJack in its app list. Cinder
uses **8081** by default to keep the two pages separate. The Settings address
screen shows a red warning when the requested port was busy and lists every
LAN URL.

If you intentionally want Cinder on 8080, stop the other service first:

```sh
systemctl --user stop darkcard-web.service
systemctl --user disable darkcard-web.service
```

Then set **Settings → Web UI port** to `8080`.

The page also shows the actual port and a `PORT 8080 BUSY` note when it fell
back. The screen overlay reports `waiting for the first Cinder frame` or
`mirror stalled` instead of leaving a silent black rectangle.

## Troubleshooting

**I see DARKCARD or RaspyJack instead of a Cardputer.** You opened port
`8080`, which is the separate DarkCard `darkcard-web.service`. Cinder defaults
to `8081`. Open the exact URL from **Settings → Web UI address**; the Cinder
page header says **CINDER // VIRTUAL CARDPUTER**.

**The page asks for a password.** Password protection is on. The default is
**`admin`**; change it under **Settings → Web UI password**, or turn
**Settings → Password protection** off for open access.

**Connection refused.** Confirm the service shows `on` in Settings and that the
phone is on the same network. Check the port with:

```sh
ss -ltnp | grep -E "8080|8081"
```

**The screen does not move.** The device may be showing a native full-screen
app, or Cinder was restarted and signed everyone out. Sign in again and reload
the page.

**The URL shows `127.0.0.1`.** The host has no non-loopback IPv4 address;
connect from the device itself or use a reachable interface address manually.

## Web parity, live events and PWA (0.80)

The web UI now mirrors the 0.80 device features:

- **Settings panel**: reads `GET /api/settings` and saves with
  `POST /api/settings` (auto-upload, retention days/storage cap, filming blur,
  hostname masking, reduced motion, clock and workspace profile). Keys are
  validated server-side and persisted to `settings.json`.
- **Live events**: `/api/events` streams `status` SSE payloads (status,
  nightrider upload files, recent activity) while a session is valid; the page
  refreshes status panels from it.
- **Installable PWA**: `/manifest.webmanifest` and `/sw.js` are public shell
  assets; the dashboard registers the service worker and links the manifest.
- **Config backup and diagnostics**: `GET /api/backup/export` downloads a
  secret-free config ZIP, `POST /api/backup/import` accepts an
  `application/octet-stream` backup ZIP (validated paths/size/manifest), and
  `GET /api/diagnostics/export` downloads a redacted diagnostics bundle. The
  Settings panel has buttons for all three.
- **Mission and jobs**: existing status/upload/activity panels refresh from
  the SSE stream; keys still go through the same screen stack.

## Tests

`tests/test_webui.py` covers key parsing and modifiers, PNG frame encoding and
caching, password hashing/defaults, login/logout and session-gated routes, key
injection into `InputManager`, the panic endpoint, login rate limiting,
unknown routes, the Settings password entry, the public sign-in shell,
LAN-address filtering, address caching, canvas shell, loot ZIP export, the
Kali terminal PTY and busy-port fallback. The live page is also checked with a
headless browser during release verification.
