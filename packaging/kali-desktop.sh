#!/bin/sh
# Install or refresh the headless Kali XFCE Wayland session used by ZeroDesk.
#
#   sudo ./packaging/kali-desktop.sh [--force]
#
# ZeroDesk's Linux Desktop window streams a Wayland desktop through wayvnc.
# This session is headless, so it never competes with CINDER for tty1 or
# /dev/fb0.  The script is idempotent and safe to run after every update.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
FORCE=0
[ "${1:-}" = "--force" ] && FORCE=1

if [ "$(id -u)" -ne 0 ]; then
    echo "kali-desktop.sh: run as root" >&2
    exit 1
fi

# Only install the desktop when ZeroDesk is present.  CINDER itself remains a
# framebuffer console and does not need XFCE on devices without ZeroDesk.
if [ "$FORCE" -ne 1 ] && ! command -v zerodesk-cp0 >/dev/null 2>&1; then
    echo "==> ZeroDesk not installed; skipping Kali desktop"
    exit 0
fi

if ! id -u kali >/dev/null 2>&1; then
    echo "==> kali user not found; skipping Kali desktop"
    exit 0
fi

missing=""
for pkg in labwc wayvnc xwayland wlr-randr grim; do
    if ! dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null | grep -q "install ok installed"; then
        missing="$missing $pkg"
    fi
done

if [ -n "$missing" ]; then
    echo "==> installing Kali desktop packages:$missing"
    if ! DEBIAN_FRONTEND=noninteractive apt-get install -y $missing; then
        echo "kali-desktop.sh: package install failed; CINDER stays online" >&2
        exit 1
    fi
fi

echo "==> installing kali-desktop.service"
install -d -m 0755 /etc/systemd/system
install -m 0644 "$ROOT/packaging/kali-desktop.service" \
    /etc/systemd/system/kali-desktop.service

systemctl daemon-reload

# Pwnagotchi needs the memory that XFCE/ZeroDesk would consume.  A Cinder
# restart can happen while the Pwnagotchi runtime is still armed; do not start
# the desktop underneath it.
if pgrep -f '[p]wnagotchi.cli' >/dev/null 2>&1; then
    echo "==> Pwnagotchi runtime is active; not starting Kali desktop"
    exit 0
fi

# Keep the user manager (and /run/user/1000) alive without a login session.
loginctl enable-linger kali >/dev/null 2>&1 || true

systemctl enable kali-desktop.service >/dev/null 2>&1 || true
if systemctl is-active --quiet kali-desktop.service; then
    echo "==> Kali desktop already running"
else
    if systemctl start kali-desktop.service; then
        echo "==> Kali desktop started"
    else
        echo "kali-desktop.sh: Kali desktop did not start; check journalctl -u kali-desktop" >&2
        exit 1
    fi
fi

echo "==> Kali desktop ready for ZeroDesk"
