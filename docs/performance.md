# Performance and OS tuning

Cinder includes a safe, idempotent tuning script:

```sh
sudo /opt/cinder/packaging/tune.sh
```

It applies six changes. It does **not** change CPU governors or overclock
anything.

## 1. GPU memory

Sets `gpu_mem=64` in the boot config. The panel is 320×170 and Cinder does not
use 3D, so 64 MB is enough for the console and frees RAM on the 512 MB board.
A reboot is required. A restore copy is left as `config.txt.cinder-bak`.

If you use the camera or heavy video decode and see failures, raise it back to
128 MB.

## 2. Python bytecode

- Removes `PYTHONDONTWRITEBYTECODE=1` from the service.
- Runs `python3 -m compileall` over Cinder, payloads and tools.

This makes the next start faster and avoids recompiling every module on each
boot. The `.pyc` files are small.

## 3. Journal and Cinder log caps

Adds `/etc/systemd/journald.conf.d/cinder.conf`:

```ini
[Journal]
SystemMaxUse=64M
RuntimeMaxUse=16M
SystemKeepFree=256M
```

Runs `journalctl --vacuum-size=64M` and lowers Cinder log retention to 14 days.
This reduces SD-card writes and keeps the card from filling up.

## 4. noatime

Adds `noatime,commit=30` to the root filesystem in `/etc/fstab` and remounts it
immediately. Reduces metadata writes on the SD card.

## 5. Network boot wait

Disables `NetworkManager-wait-online.service`. Cinder does not need internet
before showing the dashboard; network comes up normally afterwards.

## 6. Unused services and timers

Disables, when present:

- `ModemManager` — no modem on this board
- `packagekit` — Cinder uses apt directly
- `cups` and `cups-browsed` — no printing stack
- `darkcard-web` — old 8080 service; Cinder's web UI is built in
- `apt-daily.timer` and `apt-daily-upgrade.timer` — run updates manually
- `e2scrub_all.timer` and `man-db.timer` — periodic SD-card work

It does **not** disable SSH, NetworkManager, wpa_supplicant, avahi, Bluetooth
or Cinder. Re-enable any unit with `systemctl enable --now <unit>`.

## Image and install integration

`packaging/install.sh` runs the tuning script. `tools/build-image.sh` applies
the same GPU/fstab/journald settings directly to the image and installs
`packaging/tune.sh` for later use.

## Measuring

After a reboot:

```sh
systemd-analyze
free -m
zramctl
journalctl --disk-usage
df -h /
vcgencmd get_mem gpu
vcgencmd measure_temp
vcgencmd get_throttled
```

The goal is more free RAM, less boot wait and fewer SD writes — not higher CPU
clock speeds.
