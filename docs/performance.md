# Performance and OS tuning

Cinder includes a safe, idempotent tuning script:

```sh
sudo /opt/cinder/packaging/tune.sh
```

It applies five OS changes. A sixth optimization (static dashboard background
and shared Wi-Fi scanner) is built into Cinder itself. It does **not** change CPU
governors or overclock anything.

## 1. GPU memory

Sets `gpu_mem=64` in the boot config. The panel is 320×170 and Cinder does not
use 3D, so 64 MB is enough for the console and frees RAM on the 512 MB board.
A reboot is required. A restore copy is left as `config.txt.cinder-bak`.

Raise it back to 128 MB if you use the camera or heavy video decode and see
failures.

## 2. Journal and Cinder log caps

Adds `/etc/systemd/journald.conf.d/cinder.conf`:

```ini
[Journal]
SystemMaxUse=64M
RuntimeMaxUse=16M
SystemKeepFree=256M
```

Runs `journalctl --vacuum-size=64M` and lowers Cinder log retention to 14 days.
This reduces SD-card writes and keeps the card from filling up.

## 3. noatime

Adds `noatime,commit=30` to the root filesystem in `/etc/fstab` and remounts it
immediately. Reduces metadata writes on the SD card.

## 4. Network wait and periodic timers

- Disables `NetworkManager-wait-online.service`; Cinder does not need internet
  before showing the dashboard.
- Disables `apt-daily.timer`, `apt-daily-upgrade.timer`,
  `e2scrub_all.timer` and `man-db.timer` to stop background SD-card work.
  Run package updates manually.

Nothing else is disabled: SSH, NetworkManager, wpa_supplicant, avahi and
Bluetooth stay enabled.

## 5. Python bytecode

- Removes `PYTHONDONTWRITEBYTECODE=1` from the service.
- Runs `python3 -m compileall` over Cinder, payloads and tools.

Faster next start, less repeated compilation.

## 6. Static dashboard background and shared Wi-Fi scanner

- The Home dashboard loads one cached 320×170 PNG
  (`assets/ui/home_background.png`) and pastes it as-is. There are no rain
  particles, ripples, scanline updates or background frame timers.
- The carousel only requests a redraw while it is moving. Cinder's normal clock
  refresh still updates the status bar, so the dashboard stays live without a
  5 fps animation loop. Home's idle redraw interval is **1 second**; the
  default for moving/status screens remains 0.5 seconds.
- Rebuild the artwork with `tools/make_home_background.py`. A missing image
  falls back to a simple code-drawn grid instead of leaving the screen blank.
- Live Scan and Spectrum share one ref-counted `iw scan` loop per interface,
  instead of starting separate scanners.

## Update housekeeping

An OTA extraction only replaces `/opt/cinder`. Cinder now also refreshes
`cinder.service`, `cinder-boot.service` and the journald drop-in, then runs
`systemctl daemon-reload`. For a manual extract:

```sh
sudo /opt/cinder/packaging/post-update.sh
```

The updater keeps the two newest downloads and one install backup, deleting
older copies automatically. The Updates screen also offers **Rollback last
update** using that backup.

## SD swap

The board uses zram for swap. A multi-gigabyte swap file on the SD card adds
wear and consumes space. If `/var/swap.raspyjack` exists and zram is active,
remove the file swap and its `/etc/fstab` entry:

```sh
sudo swapoff /var/swap.raspyjack
sudo rm /var/swap.raspyjack
sudo sed -i '/swap.raspyjack/d' /etc/fstab
sudo systemctl daemon-reload
swapon --show
```

## Image and install integration

`packaging/install.sh` runs the tuning script. `tools/build-image.sh` applies
the GPU/fstab/journald settings and timer/service symlinks directly, and
installs `packaging/tune.sh` and the shared-scanner code.

## Performance budgets (0.81)

These budgets keep the 320×170 UI responsive on the CardputerZero and are
checked by host tests in `tests/test_v080.py` where practical:

| Budget | Target | Notes |
|---|---|---|
| Home/screen draw | average < 100 ms on the host; hard test gate 250 ms | Pillow RGB image draw; 320×170 |
| Idle dashboard redraws | ≤ 1 Hz (only the clock/status) | Carousel animates only while moving |
| Active jobs list | bounded to 32 recent jobs | `App.start_job` prunes finished rows |
| Output scrollback | 2000 lines per job | bounded `Job.log` |
| Web frame mirror cache | one PNG per frame version | `FrameMirror` caches until the canvas changes |
| Web settings payload | ≤ 64 KiB JSON request body | shared `MAX_BODY` guard |
| Config backup ZIP | ≤ 32 MiB total / 2000 members | reject oversized/invalid archives before writing |
| Mission report loot hashing | first 500 loot files, streamed 64 KiB chunks | avoids loading files into RAM |
| Vault crypto | OpenSSL PBKDF2 200000 iterations | off the draw loop in a job |

Performance should be measured after a reboot with the commands below and the
process memory checked with `ps -o rss` while the dashboard idles.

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
