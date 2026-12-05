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
    "packaging/journald/cinder.conf:/etc/systemd/journald.conf.d/cinder.conf"
do
    src=${pair%%:*}
    dst=${pair#*:}
    if [ -f "$ROOT/$src" ]; then
        install -d -m 0755 "$(dirname "$dst")"
        install -m 0644 "$ROOT/$src" "$dst"
        echo "    refreshed $dst"
    fi
done

systemctl daemon-reload
echo "==> post-update complete"
