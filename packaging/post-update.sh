#!/bin/sh
# Refresh system files after an OTA extraction into /opt/cinder.
#
#   sudo /opt/cinder/packaging/post-update.sh
#
# OTA extraction only replaces /opt/cinder.  The service unit and journald
# drop-in live outside that tree, so they must be copied again and systemd
# reloaded.  This script is safe to run repeatedly.
set -eu

ROOT=${1:-/opt/cinder}

if [ "$(id -u)" -ne 0 ]; then
    echo "post-update.sh: run as root" >&2
    exit 1
fi

for pair in \
    "packaging/cinder.service:/etc/systemd/system/cinder.service" \
    "packaging/cinder-boot.service:/etc/systemd/system/cinder-boot.service" \
    "packaging/cinder-setup.service:/etc/systemd/system/cinder-setup.service" \
    "packaging/kali-desktop.service:/etc/systemd/system/kali-desktop.service" \
    "packaging/journald/cinder.conf:/etc/systemd/journald.conf.d/cinder.conf" \
    "packaging/networkmanager/99-cinder-wifi.conf:/etc/NetworkManager/conf.d/99-cinder-wifi.conf"
do
    src=${pair%%:*}
    dst=${pair#*:}
    if [ -f "$ROOT/$src" ]; then
        install -d -m 0755 "$(dirname "$dst")"
        install -m 0644 "$ROOT/$src" "$dst"
        echo "    refreshed $dst"
    fi
done

# Only install the 88XXau preference where that module actually exists;
# otherwise keep the current in-kernel rtw88 configuration.
if command -v modinfo >/dev/null 2>&1 && modinfo 88XXau >/dev/null 2>&1; then
    for pair in \
        "packaging/modprobe.d/cinder-rtw88.conf:/etc/modprobe.d/cinder-rtw88.conf" \
        "packaging/modules-load.d/cinder-rtw88.conf:/etc/modules-load.d/cinder-rtw88.conf"
    do
        src=${pair%%:*}
        dst=${pair#*:}
        if [ -f "$ROOT/$src" ]; then
            install -d -m 0755 "$(dirname "$dst")"
            install -m 0644 "$ROOT/$src" "$dst"
            echo "    refreshed $dst"
        fi
    done
fi

# The stock App Store validates sudo with `sudo -v`; keep it passwordless.
if [ -f "$ROOT/packaging/sudoers/cinder-kali-nopasswd" ]; then
    install -d -m 0755 /etc/sudoers.d
    install -m 0440 "$ROOT/packaging/sudoers/cinder-kali-nopasswd" \
        /etc/sudoers.d/zz-cinder-kali-nopasswd
    if [ -f /etc/sudoers.d/kali-user ]; then
        chmod 0440 /etc/sudoers.d/kali-user 2>/dev/null || true
    fi
    echo "    refreshed /etc/sudoers.d/zz-cinder-kali-nopasswd"
fi

# ZeroDesk's Linux Desktop window needs the real Kali XFCE Wayland session.
# The helper is idempotent and a no-op when ZeroDesk is absent.
if [ -x "$ROOT/packaging/kali-desktop.sh" ]; then
    "$ROOT/packaging/kali-desktop.sh" || \
        echo "post-update: Kali desktop setup skipped or failed" >&2
fi

systemctl daemon-reload
systemctl enable cinder-setup.service 2>/dev/null || true
systemctl reload NetworkManager 2>/dev/null || true
echo "==> post-update complete"
