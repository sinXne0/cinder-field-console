#!/bin/bash
# Build a bootable CINDER SD-card image from a verified Kali + CardputerZero
# base image, without root on the build host.
#
#   ./tools/build-image.sh [--base PATH] [--out PATH] [--zst|--xz] [--keep-overlay]
#
# How it works:
#   1. qemu-img creates a qcow2 overlay backed by the read-only base image.
#   2. guestfish injects /opt/cinder, the systemd unit and runtime dirs using
#      file APIs only (it cannot execute arm64 binaries on the host).
#   3. The overlay is flattened to a raw .img and hashed.
#
# The result is structurally verified, but NOT hardware-tested.  See
# docs/testing.md before claiming it boots.
set -euo pipefail

SELF_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd -- "$SELF_DIR/.." && pwd)
BUILD="${BUILD_DIR:-$ROOT/build}"
BASE="${BASE_IMAGE:-$ROOT/../build/darkcard.img}"
OUT="${OUT_IMAGE:-$BUILD/cinder-cardputerzero.img}"
OVERLAY="$BUILD/cinder-overlay.qcow2"
SERVICE="$ROOT/packaging/cinder.service"
ZERODESK_UNIT="$ROOT/packaging/cinder-zerodesk-install.service"
CLEAN_UNIT="$ROOT/packaging/cinder-clean.service"
SETUP_UNIT="$ROOT/packaging/cinder-setup.service"
RASPY_GUARD_UNIT="$ROOT/packaging/cinder-raspyjack-guard.service"
RASPY_GUARD_PATH="$ROOT/packaging/cinder-raspyjack-guard.path"
BOOT_UNIT="$ROOT/packaging/cinder-boot.service"
RTW88_MODPROBE="$ROOT/packaging/modprobe.d/cinder-rtw88.conf"
RTW88_MODULES="$ROOT/packaging/modules-load.d/cinder-rtw88.conf"
JOURNALD_CONF="$ROOT/packaging/journald/cinder.conf"
NM_CONF="$ROOT/packaging/networkmanager/99-cinder-wifi.conf"
SUDOERS="$ROOT/packaging/sudoers/cinder-kali-nopasswd"
BOOT_CONFIG="$BUILD/config.txt"
FSTAB="$BUILD/fstab"
MAKE_XZ=0
MAKE_ZST=0
KEEP_OVERLAY=0

while [ $# -gt 0 ]; do
    case "$1" in
        --base) BASE="$2"; shift 2 ;;
        --out) OUT="$2"; shift 2 ;;
        --xz) MAKE_XZ=1; shift ;;
        --zst) MAKE_ZST=1; shift ;;
        --keep-overlay) KEEP_OVERLAY=1; shift ;;
        -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done

for tool in qemu-img guestfish tar sha256sum; do
    command -v "$tool" >/dev/null || { echo "missing: $tool" >&2; exit 1; }
done
[ -f "$BASE" ] || { echo "base image not found: $BASE" >&2; exit 1; }
[ -f "$SERVICE" ] || { echo "service unit not found: $SERVICE" >&2; exit 1; }
[ -f "$ZERODESK_UNIT" ] || { echo "service unit not found: $ZERODESK_UNIT" >&2; exit 1; }
[ -f "$CLEAN_UNIT" ] || { echo "service unit not found: $CLEAN_UNIT" >&2; exit 1; }
[ -f "$SETUP_UNIT" ] || { echo "service unit not found: $SETUP_UNIT" >&2; exit 1; }
[ -f "$RASPY_GUARD_UNIT" ] || { echo "service unit not found: $RASPY_GUARD_UNIT" >&2; exit 1; }
[ -f "$RASPY_GUARD_PATH" ] || { echo "path unit not found: $RASPY_GUARD_PATH" >&2; exit 1; }
[ -f "$BOOT_UNIT" ] || { echo "service unit not found: $BOOT_UNIT" >&2; exit 1; }
[ -f "$RTW88_MODPROBE" ] || { echo "Wi-Fi modprobe config not found: $RTW88_MODPROBE" >&2; exit 1; }
[ -f "$RTW88_MODULES" ] || { echo "Wi-Fi modules-load config not found: $RTW88_MODULES" >&2; exit 1; }
[ -f "$JOURNALD_CONF" ] || { echo "journald config not found: $JOURNALD_CONF" >&2; exit 1; }
[ -f "$NM_CONF" ] || { echo "NetworkManager config not found: $NM_CONF" >&2; exit 1; }
[ -f "$SUDOERS" ] || { echo "sudoers drop-in not found: $SUDOERS" >&2; exit 1; }

mkdir -p "$BUILD"
echo "==> base    $BASE"
echo "==> output  $OUT"

# ---- 1. overlay -----------------------------------------------------------
rm -f "$OVERLAY"
qemu-img create -q -f qcow2 -F raw -b "$BASE" "$OVERLAY"

# ---- 1b. host-side boot/filesystem tuning --------------------------------
echo "==> tuning boot config and fstab"
guestfish --ro -a "$OVERLAY" -m /dev/sda1:/ download /config.txt "$BOOT_CONFIG"
guestfish --ro -a "$OVERLAY" -m /dev/sda2:/ download /etc/fstab "$FSTAB"
python3 - "$BOOT_CONFIG" "$FSTAB" <<'PY'
import re
import sys
from pathlib import Path

boot = Path(sys.argv[1])
lines = boot.read_text(encoding="utf-8", errors="replace").splitlines()
for index, line in enumerate(lines):
    if re.match(r"^\s*gpu_mem\s*=", line):
        lines[index] = "gpu_mem=64"
        break
else:
    lines += ["", "# Cinder: 320x170 framebuffer; free RAM for the console", "gpu_mem=64"]
boot.write_text("\n".join(lines) + "\n", encoding="utf-8")

fstab = Path(sys.argv[2])
lines = fstab.read_text(encoding="utf-8", errors="replace").splitlines()
for index, line in enumerate(lines):
    fields = line.split()
    if len(fields) >= 4 and not line.lstrip().startswith("#") and fields[1] == "/":
        options = [item for item in fields[3].split(",") if item]
        if "noatime" not in options:
            options.append("noatime")
        if not any(item.startswith("commit=") for item in options):
            options.append("commit=30")
        fields[3] = ",".join(options)
        lines[index] = "\t".join(fields)
        break
fstab.write_text("\n".join(lines) + "\n", encoding="utf-8")
PY

# ---- 2. payload tree ------------------------------------------------------
TAR=$(mktemp "$BUILD/cinder-tree.XXXXXX.tar")
trap 'rm -f "$TAR"' EXIT
echo "==> packing application"
tar -C "$ROOT" \
    --exclude='__pycache__' --exclude='*.pyc' --exclude='.pytest_cache' \
    --owner=0 --group=0 \
    --transform='s,^,opt/cinder/,' \
    -cf "$TAR" cinder payloads docs assets bin packaging tools hub \
    pyproject.toml README.md CHANGELOG.md CONTRIBUTING.md LICENSE

# ---- 3. inject ------------------------------------------------------------
echo "==> injecting into overlay"
guestfish --rw -a "$OVERLAY" <<EOF
run
mount /dev/sda2 /
mkdir-p /opt/cinder
tar-in $TAR /
upload $SERVICE /etc/systemd/system/cinder.service
upload $SETUP_UNIT /etc/systemd/system/cinder-setup.service
upload $ZERODESK_UNIT /etc/systemd/system/cinder-zerodesk-install.service
upload $CLEAN_UNIT /etc/systemd/system/cinder-clean.service
upload $RASPY_GUARD_UNIT /etc/systemd/system/cinder-raspyjack-guard.service
upload $RASPY_GUARD_PATH /etc/systemd/system/cinder-raspyjack-guard.path
upload $BOOT_UNIT /etc/systemd/system/cinder-boot.service
mkdir-p /etc/modprobe.d
mkdir-p /etc/modules-load.d
rm-f /etc/modprobe.d/rtw88-dkms-override.conf
rm-f /etc/modules-load.d/rtw88xxau.conf
upload $RTW88_MODPROBE /etc/modprobe.d/cinder-rtw88.conf
upload $RTW88_MODULES /etc/modules-load.d/cinder-rtw88.conf
mkdir-p /etc/systemd/journald.conf.d
upload $JOURNALD_CONF /etc/systemd/journald.conf.d/cinder.conf
mkdir-p /etc/NetworkManager/conf.d
upload $NM_CONF /etc/NetworkManager/conf.d/99-cinder-wifi.conf
mkdir-p /etc/sudoers.d
upload $SUDOERS /etc/sudoers.d/zz-cinder-kali-nopasswd
chmod 0440 /etc/sudoers.d/zz-cinder-kali-nopasswd
mkdir-p /boot/firmware
mount /dev/sda1 /boot/firmware
upload $BOOT_CONFIG /boot/firmware/config.txt
upload $FSTAB /etc/fstab
rm-f /etc/systemd/system/network-online.target.wants/NetworkManager-wait-online.service
rm-f /etc/systemd/system/multi-user.target.wants/NetworkManager-wait-online.service
rm-f /etc/systemd/system/timers.target.wants/apt-daily.timer
rm-f /etc/systemd/system/timers.target.wants/apt-daily-upgrade.timer
rm-f /etc/systemd/system/timers.target.wants/e2scrub_all.timer
rm-f /etc/systemd/system/timers.target.wants/man-db.timer
mkdir-p /var/lib/cinder/payloads
mkdir-p /var/log/cinder
chmod 0755 /opt/cinder/bin/cinder
chmod 0755 /opt/cinder/bin/boot-splash
chmod 0755 /opt/cinder/bin/panic-stop
chmod 0755 /opt/cinder/bin/cinder-health
chmod 0755 /var/lib/cinder
chmod 0755 /var/log/cinder
rm-f /etc/systemd/system/display-manager.service
rm-f /etc/systemd/system/getty.target.wants/getty@tty1.service
mkdir-p /etc/systemd/system/multi-user.target.wants
mkdir-p /etc/systemd/system/sockets.target.wants
mkdir-p /etc/systemd/system/paths.target.wants
ln-sf /etc/systemd/system/cinder.service /etc/systemd/system/multi-user.target.wants/cinder.service
ln-sf /etc/systemd/system/cinder-setup.service /etc/systemd/system/multi-user.target.wants/cinder-setup.service
ln-sf /etc/systemd/system/cinder-zerodesk-install.service /etc/systemd/system/multi-user.target.wants/cinder-zerodesk-install.service
ln-sf /etc/systemd/system/cinder-clean.service /etc/systemd/system/multi-user.target.wants/cinder-clean.service
ln-sf /etc/systemd/system/cinder-raspyjack-guard.path /etc/systemd/system/paths.target.wants/cinder-raspyjack-guard.path
ln-sf /etc/systemd/system/cinder-boot.service /etc/systemd/system/multi-user.target.wants/cinder-boot.service
ln-sf /lib/systemd/system/avahi-daemon.service /etc/systemd/system/multi-user.target.wants/avahi-daemon.service
ln-sf /lib/systemd/system/avahi-daemon.socket /etc/systemd/system/sockets.target.wants/avahi-daemon.socket
write /etc/cinder-image "CINDER field console image\ninstalled from $ROOT\n"
sync
umount-all
EOF

# ---- 4. flatten -----------------------------------------------------------
echo "==> flattening to raw (this can take a few minutes)"
rm -f "$OUT"
qemu-img convert -p -O raw "$OVERLAY" "$OUT"

# ---- 5. verify structural layout -----------------------------------------
echo "==> verifying filesystem layout"
guestfish --ro -a "$OUT" <<'EOF' >/dev/null
run
mount /dev/sda2 /
stat /opt/cinder/cinder/__main__.py
stat /opt/cinder/payloads/payload-selftest/manifest.json
stat /opt/cinder/assets/fonts/DejaVuSansMono.ttf
stat /opt/cinder/assets/portals/en/google.html
stat /opt/cinder/assets/portals/README.md
stat /opt/cinder/assets/portals/bruce/en/google.html
stat /opt/cinder/assets/portals/bruce/NOTICE.md
stat /opt/cinder/assets/portals/bruce/LICENSE
stat /opt/cinder/assets/themes/cinder-default/theme.json
stat /opt/cinder/assets/themes/pager-amber/theme.json
stat /opt/cinder/assets/cp0-dark.png
stat /opt/cinder/cinder/hardware/pineap.py
stat /opt/cinder/cinder/hardware/cracking.py
stat /opt/cinder/cinder/hardware/wifiops.py
stat /opt/cinder/docs/wifiops.md
stat /opt/cinder/cinder/ui/static_bg.py
stat /opt/cinder/assets/ui/home_background.png
stat /opt/cinder/cinder/webui.py
stat /opt/cinder/docs/webui.md
stat /opt/cinder/cinder/hardware/ktox.py
stat /opt/cinder/cinder/screens/ktox.py
stat /opt/cinder/cinder/ktox_app.py
stat /opt/cinder/payloads/remote-shell/main.py
stat /opt/cinder/payloads/remote-shell/manifest.json
stat /opt/cinder/docs/remote-shell.md
stat /opt/cinder/tools/notify_release.py
stat /opt/cinder/tools/notify_github.py
stat /opt/cinder/cinder/hardware/wifiscan.py
stat /opt/cinder/cinder/hardware/spectrum.py
stat /opt/cinder/cinder/screens/spectrum.py
stat /opt/cinder/docs/spectrum.md
stat /opt/cinder/cinder/hardware/loot.py
stat /opt/cinder/cinder/screens/loot.py
stat /opt/cinder/docs/loot.md
stat /opt/cinder/cinder/hardware/gpio_analyzer.py
stat /opt/cinder/cinder/screens/gpio_analyzer.py
stat /opt/cinder/cinder/webterm.py
stat /opt/cinder/docs/ktox.md
stat /etc/systemd/system/cinder.service
stat /etc/systemd/system/cinder-setup.service
stat /etc/systemd/system/cinder-zerodesk-install.service
stat /etc/systemd/system/cinder-clean.service
stat /etc/systemd/system/cinder-raspyjack-guard.service
stat /etc/systemd/system/cinder-boot.service
stat /etc/modprobe.d/cinder-rtw88.conf
stat /etc/modules-load.d/cinder-rtw88.conf
stat /etc/systemd/journald.conf.d/cinder.conf
stat /etc/NetworkManager/conf.d/99-cinder-wifi.conf
stat /opt/cinder/packaging/tune.sh
stat /opt/cinder/bin/boot-splash
stat /opt/cinder/bin/panic-stop
stat /opt/cinder/bin/cinder-health
stat /etc/systemd/system/cinder-raspyjack-guard.path
stat /opt/cinder/assets/zerodesk/zerodesk-cp0_0.4.3-1+full_arm64.deb
stat /var/lib/cinder
stat /var/log/cinder
EOF

SIZE=$(stat -c '%s' "$OUT")
SUM=$(sha256sum "$OUT" | cut -d' ' -f1)
printf '%s  %s\n' "$SUM" "$(basename "$OUT")" > "$OUT.sha256"
echo "==> image   $OUT"
echo "==> size    $((SIZE / 1024 / 1024)) MiB"
echo "==> sha256  $SUM"

if [ "$MAKE_ZST" -eq 1 ]; then
    echo "==> compressing (zstd)"
    zstd -T0 -12 --long=27 -f "$OUT" -o "$OUT.zst"
    [ -s "$OUT.zst" ] || { echo "compression produced an empty archive" >&2; exit 1; }
    sha256sum "$OUT.zst" > "$OUT.zst.sha256"
    echo "==> archive $OUT.zst"
elif [ "$MAKE_XZ" -eq 1 ]; then
    echo "==> compressing (xz)"
    xz -T0 -6 -c "$OUT" > "$OUT.xz.part"
    mv "$OUT.xz.part" "$OUT.xz"
    [ -s "$OUT.xz" ] || { echo "compression produced an empty archive" >&2; exit 1; }
    sha256sum "$OUT.xz" > "$OUT.xz.sha256"
    echo "==> archive $OUT.xz"
fi

if [ "$KEEP_OVERLAY" -eq 0 ]; then
    rm -f "$OVERLAY"
fi

cat <<EOF

Next:
  1. This image is structurally verified only. It has NOT been booted on
     CardputerZero hardware. Write it to a card and report the result.
  2. Flash with Raspberry Pi Imager or:
       sudo dd if=$(basename "$OUT") of=/dev/sdX bs=4M conv=fsync status=progress
  3. See docs/flashing.md and docs/recovery.md.
EOF
