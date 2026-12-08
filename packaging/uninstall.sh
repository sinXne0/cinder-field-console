#!/bin/sh
# Remove CINDER from a running system.  Keeps user data unless --purge.
set -eu
PURGE=0
[ "${1:-}" = "--purge" ] && PURGE=1

if [ "$(id -u)" -ne 0 ]; then
    echo "uninstall.sh: run as root" >&2
    exit 1
fi

systemctl disable --now cinder-setup.service 2>/dev/null || true
systemctl disable --now cinder.service 2>/dev/null || true
rm -f /etc/systemd/system/cinder-setup.service
rm -f /etc/systemd/system/cinder.service
# The headless Kali desktop exists for ZeroDesk's Linux Desktop window.
systemctl disable --now kali-desktop.service 2>/dev/null || true
rm -f /etc/systemd/system/kali-desktop.service
systemctl daemon-reload
rm -rf /opt/cinder

if [ "$PURGE" -eq 1 ]; then
    echo "purging /var/lib/cinder and /var/log/cinder"
    rm -rf /var/lib/cinder /var/log/cinder
else
    echo "kept /var/lib/cinder and /var/log/cinder (use --purge to remove)"
fi

for dm in lightdm gdm3 sddm xdm display-manager; do
    systemctl unmask "$dm.service" 2>/dev/null || true
done
systemctl unmask getty@tty1.service 2>/dev/null || true

echo "CINDER removed. Re-enable your display manager if needed:"
echo "  systemctl unmask lightdm display-manager"
echo "  systemctl enable --now lightdm"
