# Cinder BlueKey

**Cinder BlueKey** turns the CardputerZero into a Bluetooth Classic HID
keyboard.  A paired laptop, phone or tablet sees an ordinary keyboard, and
Cinder types DuckyScript over the HID interrupt channel.  It is the wireless
counterpart to the USB **BadUSB / Ducky** runner.

## Requirements

- Cinder runs as root (the `cinder.service` unit does).
- A working Bluetooth controller is visible under `/sys/class/bluetooth`.
- The vendored Bumble wheel in `assets/vendor/` (bundled with Cinder OS and the
  OTA) or a system `bumble` package.
- `systemctl` and BlueZ.  BlueKey stops `bluetoothd` while active and restarts
  it on stop or panic.

## Pair a host

1. Open **Tools → Cinder BlueKey**.
2. Choose **Start BlueKey** and type `BLUEKEY` to confirm.
3. On the host, open Bluetooth settings and pair **CINDER BlueKey**.
4. The screen changes to **connected** and shows the host address.

The host must confirm the pairing.  BlueKey does not bypass pairing, inject
silently or keep a host connected after the session is stopped.

## Inject a script

- **Run DuckyScript** lists the same `.duck` and `.txt` files used by BadUSB.
- **Command runner** opens a shell on the host and types a command:
  - Windows: `Win+R`, then PowerShell.
  - macOS: Spotlight, Terminal, then the command.
  - Linux: `Ctrl+Alt+T`, then the command.
  - Generic: type directly into the focused surface.
- **Test typing** sends a short harmless string.
- Supported commands: `REM`, `DELAY`, `DEFAULT_DELAY`, `STRING`, `STRINGLN`,
  key combinations (`CTRL ALT t`, `GUI r`, function keys, arrows) and
  `REPEAT`.
- Transcripts are written to `/var/lib/cinder/loot/bluekey/`.

The active host is a normal Bluetooth keyboard.  Anything it can type into is
reachable, so use this only on systems you own or have written authorization to
test.  The command runner does not open a remote shell; it only types into the
host's existing input focus.

## Status and cleanup

- **Stop BlueKey** disconnects advertising, restores `bluetoothd` and returns
  the adapter to Cinder's Bluetooth module.
- **Ctrl+X** / **System → Stop all radio** also stops BlueKey.
- If the adapter was left busy, stop BlueKey and retry; `bluetoothctl show`
  should report the controller again.

## Troubleshooting

| Symptom | Check |
|---|---|
| `Bluetooth HID stack unavailable` | The Bumble wheel is missing from `assets/vendor/`, or a Python dependency is absent. Re-apply the OTA or install `python3-dbus`/`cryptography`/`pyee`. |
| `no Bluetooth controller` | `bluetoothctl list`; the adapter may be rfkill-blocked. |
| Host never sees the keyboard | Stop and start BlueKey; make sure the host is in pairing mode and the adapter is discoverable. |
| Pairing succeeds but no keys | Wait for **connected**; the HID interrupt channel can take a second after pairing. |
| Bluetooth recon stops working | Expected while BlueKey is active. Stop BlueKey to restore `bluetoothd`. |
