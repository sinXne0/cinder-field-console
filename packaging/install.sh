#!/bin/sh
# Install CINDER on a running CardputerZero (or any compatible Debian/Kali host).
#
#   sudo ./packaging/install.sh
#
# This installs the application to /opt/cinder, disables the desktop display
# manager, and enables the cinder.service unit on tty1.  It does not touch the
# SD card, the kernel or the boot firmware.
set -eu

SELF_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(CDPATH= cd -- "$SELF_DIR/.." && pwd)
DEST=/opt/cinder

if [ "$(id -u)" -ne 0 ]; then
    echo "install.sh: run as root (sudo ./packaging/install.sh)" >&2
    exit 1
fi

echo "==> checking runtime"
if ! command -v python3 >/dev/null 2>&1; then
    echo "python3 is required" >&2
    exit 1
fi
if ! python3 -c 'import PIL' >/dev/null 2>&1; then
    echo "python3-pil is missing; install it first:" >&2
    echo "  apt-get install python3-pil python3-numpy" >&2
    exit 1
fi
PYVER=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')

echo "==> installing to $DEST"
install -d -m 0755 "$DEST"
for entry in cinder payloads vendor docs assets bin packaging tools hub pyproject.toml README.md CHANGELOG.md CONTRIBUTING.md LICENSE; do
    if [ -e "$ROOT/$entry" ]; then
        cp -a "$ROOT/$entry" "$DEST/"
    fi
done
find "$DEST" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
find "$DEST" -name '*.pyc' -delete 2>/dev/null || true
chmod 0755 "$DEST/bin/cinder" "$DEST/bin/cinder-health"

echo "==> creating runtime directories"
install -d -m 0755 /var/lib/cinder /var/lib/cinder/payloads /var/log/cinder /var/log/cinder/cache

# The stock CardputerZero App Store checks sudo with `sudo -v`.  Keep the
# device user passwordless for the App Store (and cap helpers).
if [ -f "$ROOT/packaging/sudoers/cinder-kali-nopasswd" ]; then
    echo "==> installing passwordless App Store sudo rule"
    install -d -m 0755 /etc/sudoers.d
    install -m 0440 "$ROOT/packaging/sudoers/cinder-kali-nopasswd" \
        /etc/sudoers.d/zz-cinder-kali-nopasswd
    if [ -f /etc/sudoers.d/kali-user ]; then
        chmod 0440 /etc/sudoers.d/kali-user 2>/dev/null || true
    fi
fi

# The USB monitor adapter belongs to Cinder; keep NetworkManager from
# scanning/associating/randomizing its MAC. The internal radio stays managed.
if [ -d /etc/NetworkManager/conf.d ]; then
    install -m 0644 "$ROOT/packaging/networkmanager/99-cinder-wifi.conf" \
        /etc/NetworkManager/conf.d/99-cinder-wifi.conf
    systemctl reload NetworkManager 2>/dev/null || true
fi

# The 88XXau DKMS driver is the working RTL8811AU/8821AU path on kernel
# 6.18.39: managed scan, channel change, 2.4/5 GHz and monitor RX. The
# in-kernel rtw88 module binds but is deaf in monitor mode and can wedge
# managed scans, so prefer 88XXau and fall back to rtw88 only if it is absent.
if command -v modinfo >/dev/null 2>&1; then
    install -d -m 0755 /etc/modprobe.d /etc/modules-load.d
    rm -f /etc/modprobe.d/rtw88-dkms-override.conf
    rm -f /etc/modules-load.d/rtw88xxau.conf
    if modinfo 88XXau >/dev/null 2>&1; then
        echo "==> selecting 88XXau Wi-Fi driver (monitor-capable)"
        install -m 0644 "$ROOT/packaging/modprobe.d/cinder-rtw88.conf" \
            /etc/modprobe.d/cinder-rtw88.conf
        install -m 0644 "$ROOT/packaging/modules-load.d/cinder-rtw88.conf" \
            /etc/modules-load.d/cinder-rtw88.conf
        modprobe -r rtw88_8821au rtw88_8821a rtw88_88xxa rtw88_usb \
            2>/dev/null || true
        modprobe -r 88XXau 2>/dev/null || true
        modprobe 88XXau 2>/dev/null || true
    elif modinfo rtw88_8821au >/dev/null 2>&1; then
        echo "==> selecting in-kernel rtw88_8821au Wi-Fi driver (fallback)"
        printf 'blacklist 88XXau\n' > /etc/modprobe.d/cinder-rtw88.conf
        printf 'rtw88_8821au\n' > /etc/modules-load.d/cinder-rtw88.conf
        modprobe -r 88XXau 2>/dev/null || true
        modprobe rtw88_8821au 2>/dev/null || true
    fi
fi

echo "==> installing systemd units"
for unit in \
    cinder.service cinder-boot.service cinder-clean.service \
    cinder-setup.service cinder-raspyjack-guard.service \
    cinder-raspyjack-guard.path cinder-zerodesk-install.service
do
    if [ -f "$ROOT/packaging/$unit" ]; then
        install -m 0644 "$ROOT/packaging/$unit" "/etc/systemd/system/$unit"
    fi
done

# A desktop compositor would fight CINDER for the framebuffer.  Mask the units
# as well as disabling them so a package update cannot re-enable a desktop and
# silently steal tty1.
if [ -L /etc/systemd/system/display-manager.service ] || \
   [ -e /etc/systemd/system/display-manager.service ]; then
    echo "==> masking desktop display manager"
    systemctl mask --now display-manager.service 2>/dev/null || true
fi
for dm in lightdm gdm3 sddm xdm; do
    systemctl mask --now "$dm.service" 2>/dev/null || true
done
# Kali Cyberdeck Edition's czctl shell owns the same 320x170 LCD.  Mask it and
# its boot self-heal unit so Cinder can use the panel.
for unit in czctl.service flipctl.service cz-ui-ensure.service; do
    if systemctl cat "$unit" >/dev/null 2>&1; then
        systemctl mask --now "$unit" 2>/dev/null || true
    fi
done
rm -f /home/kali/.config/systemd/user/default.target.wants/APPLaunch.service \
      /etc/systemd/user/default.target.wants/APPLaunch.service
# tty1 belongs to CINDER now.
systemctl mask --now getty@tty1.service 2>/dev/null || true

systemctl daemon-reload
systemctl enable cinder.service
for unit in cinder-setup.service cinder-clean.service \
    cinder-raspyjack-guard.path cinder-zerodesk-install.service
do
    if [ -f "/etc/systemd/system/$unit" ]; then
        systemctl enable "$unit" 2>/dev/null || true
    fi
done
# mDNS lets target hosts use cinder.local instead of a hardcoded IP.
systemctl enable --now avahi-daemon 2>/dev/null || true

if [ "${CINDER_SKIP_TUNE:-0}" != "1" ] && [ -x "$ROOT/packaging/tune.sh" ]; then
    echo "==> applying OS tuning"
    "$ROOT/packaging/tune.sh"
fi

# ZeroDesk's Linux Desktop window needs the real Kali XFCE Wayland session.
# This is a no-op when ZeroDesk is not installed.
if [ -x "$ROOT/packaging/kali-desktop.sh" ]; then
    "$ROOT/packaging/kali-desktop.sh" || \
        echo "install.sh: Kali desktop setup skipped or failed" >&2
fi

cat <<EOF
==> installed CINDER $(python3 -c 'import sys; sys.path.insert(0,"'"$DEST"'"); from cinder.version import __version__; print(__version__)')

Python        $PYVER
Application   $DEST
Data          /var/lib/cinder
Logs          /var/log/cinder
Service       cinder.service (tty1)

Start now:     systemctl start cinder
View logs:     journalctl -u cinder -f
Stop:          systemctl stop cinder
Disable:       systemctl disable --now cinder
EOF
