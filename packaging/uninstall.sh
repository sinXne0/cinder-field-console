#!/bin/sh
# Remove CINDER from a running system.  Keeps user data unless --purge.
set -eu
PURGE=0
[ "${1:-}" = "--purge" ] && PURGE=1

if [ "$(id -u)" -ne 0 ]; then
    echo "uninstall.sh: run as root" >&2
    exit 1
fi

for unit in \
    cinder.service cinder-setup.service cinder-boot.service \
    cinder-clean.service cinder-raspyjack-guard.service \
    cinder-raspyjack-guard.path cinder-zerodesk-install.service \
    kali-desktop.service
do
    systemctl disable --now "$unit" 2>/dev/null || true
    rm -f "/etc/systemd/system/$unit"
done
rm -f /etc/systemd/system/multi-user.target.wants/cinder.service \
      /etc/systemd/system/multi-user.target.wants/cinder-setup.service \
      /etc/systemd/system/multi-user.target.wants/cinder-boot.service \
      /etc/systemd/system/multi-user.target.wants/cinder-clean.service \
      /etc/systemd/system/multi-user.target.wants/cinder-zerodesk-install.service \
      /etc/systemd/system/paths.target.wants/cinder-raspyjack-guard.path \
      /etc/systemd/system/multi-user.target.wants/kali-desktop.service
# Remove CINDER-installed system configuration and the passwordless sudo rule.
rm -f /etc/sudoers.d/zz-cinder-kali-nopasswd \
      /etc/NetworkManager/conf.d/99-cinder-wifi.conf \
      /etc/modprobe.d/cinder-rtw88.conf \
      /etc/modules-load.d/cinder-rtw88.conf \
      /etc/systemd/journald.conf.d/cinder.conf \
      /etc/cinder-image
systemctl daemon-reload
systemctl restart systemd-journald 2>/dev/null || true
systemctl reload NetworkManager 2>/dev/null || true
rm -rf /opt/cinder

if [ "$PURGE" -eq 1 ]; then
    echo "purging /var/lib/cinder and /var/log/cinder"
    rm -rf /var/lib/cinder /var/log/cinder
else
    echo "kept /var/lib/cinder and /var/log/cinder (use --purge to remove)"
fi

# Restore launchers/units CINDER masked or disabled.
for unit in lightdm.service gdm3.service sddm.service xdm.service \
    display-manager.service czctl.service flipctl.service \
    cz-ui-ensure.service getty@tty1.service APPLaunch.service; do
    systemctl unmask "$unit" 2>/dev/null || true
done
if [ -L /etc/systemd/user/APPLaunch.service ]; then
    rm -f /etc/systemd/user/APPLaunch.service
fi
rm -f /etc/apt/apt.conf.d/99-cinder-lock

echo "CINDER removed. Re-enable your display manager if needed:"
echo "  systemctl unmask lightdm display-manager"
echo "  systemctl enable --now lightdm"
