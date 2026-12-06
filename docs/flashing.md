# Flashing the SD card

> **Current image:** 0.35.0 adds the Raspberry Pi Imager path and first-boot
> Wi-Fi portal. The 0.1.1 application was booted from an updated card on a
> physical CardputerZero (CM0 Rev 1.0) and reached the dashboard. The 0.33.6
> application adds the virtual Cardputer web UI (live screen mirror plus a
> browser keypad), the Wi-Fi Ops suite (PineAP pool, cracking, WPS, EAP,
> PCAP/channels, dashboard and Kismet), a managed Recon fallback for the
> built-in Wi-Fi chip, Pager-style JSON/PNG themes with a live theme picker,
> the category carousel home screen and the Wi-Fi Evil Portal, plus RF Ops
> (BLE trackers, GPS RF survey and the Wi-Fi Attack Lab),
> LoRa/APRS and the universal IR remote, the ARASAKA animated boot
> screen and preview, WiGLE wardriving (GPS, CSV, local keys UI and upload),
> USB-aware
> Recon detection with a direct monitor-VIF fallback and failure reasons, the
> framebuffer ownership guard,
> native full-screen app launching for Planes Overhead, the fixed
> RaspyJack launcher guard, framebuffer fix, Store lock handling, package
> repair for interrupted installs, Apps and Store
> modules and fixes Store cache permissions, keeps
> the ZeroDesk sign-in QR, removes DarkCard-era launcher/tools and banners on
> first boot, bundles ZeroDesk 0.4.3 and installs it, and adds the Pager-style
> Recon viz
> (graph, device rows, split details),
> SHARD and FTKRACK for monitor-capable
> USB adapters, MIRRORCAST,
> token-gated PWRLVL9000, grouped Payloads, and ported GITGREP, PHONEPHREAK and
> IoTJACK Recon
> tools; it keeps the home-screen Terminal module with a Kali login shell,
> scrollback and Kali tool PATH, a persistent Settings scope-enforcement toggle,
> and Bluetooth active BLE/Classic recon with RSSI/vendor details, defensive posture,
> paired/connected/trusted inventory and a local new-device baseline; it also
> keeps short offline Linux/macOS network inventory, the DarkSecLabz terminal
> takeover, Prank DuckyScript category, category-aware uploads, an expanded safe
> DuckyScript set, device-local webhook settings and manual transcript sharing,
> loot transcripts, target-aware Wi-Fi payloads, SCALPEL loot storage and the
> corrected Sym keycaps; it is checked structurally, not booted separately.
> SCALPEL capture also needs a monitor-capable USB adapter; the internal radio is
> managed/AP/IBSS only.
> Verify with `sha256sum -c` before writing, and keep a known-good card as
> backup.

## Easy install (Raspberry Pi Imager)

Use Raspberry Pi Imager on Windows, macOS or Linux:

1. **App Options → Content Repository → Use custom URL**
2. Enter `https://sinXne0.github.io/cinder-field-console/imager/os_list.json`
3. Choose **Cinder Field Console** and the **CardputerZero** device
4. Select the microSD card and write
5. Put the card in the Cardputer and power on

On first boot, Cinder offers a Wi-Fi setup AP:

- Join **`Cinder-Setup`** / **`cinder-setup`**
- Open **`http://192.168.4.1`**
- Enter the real Wi-Fi SSID, password and device name

Cinder then joins that network and the setup AP turns off. The setup service
runs only until the device is provisioned (or for 15 minutes), and the normal
Cinder OTA feed is unchanged.

The image is hosted on Cloudflare R2 at:

```text
https://dl.darkseclabs.com/cinder/cinder-cardputerzero-<version>.img.zst
```

with a `.sha256` file. The Imager manifest is on GitHub Pages; GitHub still
hosts the source and OTA feed.

## 1. Build or obtain the image

```sh
./tools/build-image.sh --xz
```

Outputs:

| File | Purpose |
|---|---|
| `build/cinder-cardputerzero.img` | raw SD-card image |
| `build/cinder-cardputerzero.img.sha256` | checksum |
| `build/cinder-cardputerzero.img.zst` | compressed copy (with `--zst`, recommended) |
| `build/cinder-cardputerzero.img.zst.sha256` | archive checksum |
| `build/cinder-cardputerzero.img.xz` | compressed copy (with `--xz`) |
| `build/cinder-cardputerzero.img.xz.sha256` | archive checksum |
| `build/cinder-0.33.6-source.tar.gz` | source, docs, assets and tests |
| `build/cinder-0.33.6-source.tar.gz.sha256` | source checksum |

The build needs `qemu-img`, `guestfish`, `tar` and `sha256sum`. It does not
need root. The base image defaults to `../build/darkcard.img`; override with
`--base`.

What the script changes inside the image:

- adds `/opt/cinder`, built-in payloads and the DejaVu Mono fonts;
- installs `/etc/systemd/system/cinder.service`;
- creates `/var/lib/cinder` and `/var/log/cinder`;
- removes `/etc/systemd/system/display-manager.service`;
- removes `getty@tty1` from the wants directory;
- enables `cinder.service` in `multi-user.target.wants`.

It does not touch the boot partition, firmware, kernel, partition table or
PARTUUID.

## Publishing an image and Imager manifest

Maintainers can build, hash, upload and publish both the GitHub Release image
and the Raspberry Pi Imager manifest with:

```sh
./tools/publish-image.sh
```

It writes `build/cinder-cardputerzero-<version>.img.zst`, uploads it to the
Cloudflare R2 bucket, creates the GitHub Release metadata and publishes the
manifest to:

```text
https://sinXne0.github.io/cinder-field-console/imager/os_list.json
```

To build the manifest only:

```sh
./tools/make-imager-manifest.sh \
  --image build/cinder-cardputerzero-<version>.img \
  --version <version> \
  --out build/release/os_list.json
```

## 2. Verify the checksum

```sh
cd build
sha256sum -c cinder-cardputerzero.img.sha256
# if you downloaded the .zst:
sha256sum -c cinder-cardputerzero.img.zst.sha256
zstd -d cinder-cardputerzero.img.zst
```

Do not flash a file that fails the checksum.

## 3. Write the card

Power the device off, remove the microSD card, and use a card reader.

### Raspberry Pi Imager

Choose **Use custom image** and select the `.img` or `.img.zst`. Select the SD
card. Write, then eject.

### dd (Linux/macOS)

```sh
lsblk
sudo dd if=cinder-cardputerzero.img of=/dev/sdX bs=4M conv=fsync status=progress
sync
```

`/dev/sdX` must be the whole card, not a partition such as `/dev/sdX1`. The
included helper asks for confirmation:

```sh
sudo ./tools/flash-sd.sh build/cinder-cardputerzero.img /dev/sdX
```

### balenaEtcher

Select the image and the card, then Flash. Etcher verifies by default.

## 4. First boot

1. Insert the card.
2. Connect power to **USB-C2** (the documented power/charge port).
3. Power on and wait. The first boot can take longer while services settle.
4. CINDER should draw on the panel. If the panel stays black but the device is
   alive, see [troubleshooting.md](troubleshooting.md).

Expected on a healthy boot:

- `cinder.service` active on tty1;
- no LightDM/XFCE session fighting for the framebuffer;
- logs under `/var/log/cinder`;
- the dashboard status bar shows battery, RF state, TX count and clock.

## 5. Capacity and card choice

Use a good-quality card of 8 GB or larger. The base image is a fixed-size
~15.9 GB image (about 19 GB raw). On first boot the graft's
`cz-firstboot-resize.service` grows the second partition and the ext4
filesystem to fill the card, then creates `/var/lib/cz-graft/.resized`.
The tested 29.1 GB card ended up with a 28.9 GB root filesystem.

Check the result after the first boot:

```sh
df -h /
systemctl status cz-firstboot-resize.service
```

If you need to grow it manually:

```sh
sudo parted /dev/sdX resizepart 2 100%
sudo e2fsck -f /dev/sdX2
sudo resize2fs /dev/sdX2
```

This is optional and increases first-boot risk; back up first.

## 6. Back up before you experiment

Copy off at least:

```
/var/lib/cinder      settings, user payloads, captures
/var/log/cinder      session logs
```

See [recovery.md](recovery.md) for the recovery workflow.
