#!/bin/sh
# Build the CINDER release feed and publish it to the gh-pages branch.
#
#   ./tools/publish-ota.sh
#
# The feed is:
#   version.json
#   cinder-<version>-source.tar.gz
#   cinder-<version>-source.tar.gz.sha256
#
# GitHub Pages serves it at:
#   https://<owner>.github.io/<repo>/
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"

VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' cinder/version.py)
[ -n "$VERSION" ] || { echo "publish-ota: no version in cinder/version.py" >&2; exit 1; }

if ! python3 "$ROOT/tools/check-release.py" --quiet; then
    echo "publish-ota: release metadata checks failed" >&2
    exit 1
fi
if ! python3 "$ROOT/tools/hub_catalog.py" --stale; then
    echo "publish-ota: rebuild and sign hub/catalog.json first" >&2
    exit 1
fi
if ! python3 "$ROOT/tools/hub_catalog.py" --verify-only; then
    echo "publish-ota: hub/catalog.json signature check failed" >&2
    exit 1
fi

CHANNEL=${CINDER_RELEASE_CHANNEL:-stable}
case "$CHANNEL" in
    beta) MANIFEST="version-beta.json"; OTHER_MANIFEST="version.json" ;;
    stable) MANIFEST="version.json"; OTHER_MANIFEST="version-beta.json" ;;
    *) echo "publish-ota: channel must be stable or beta" >&2; exit 1 ;;
esac
CINDER_RELEASE_CHANNEL="$CHANNEL" "$ROOT/tools/make-release.sh"
OUT="$ROOT/build/release"
TARBALL="cinder-${VERSION}-source.tar.gz"

TMP=$(mktemp -d "${TMPDIR:-/tmp}/cinder-ota.XXXXXX")
cleanup() {
    git -C "$ROOT" worktree remove --force "$TMP" 2>/dev/null || rm -rf "$TMP"
}
trap cleanup EXIT INT TERM

if git -C "$ROOT" fetch origin gh-pages 2>/dev/null; then
    git -C "$ROOT" worktree add --detach "$TMP" origin/gh-pages >/dev/null
else
    git -C "$ROOT" worktree add --detach "$TMP" HEAD >/dev/null
    git -C "$TMP" checkout --orphan gh-pages >/dev/null 2>&1
    git -C "$TMP" rm -rf . >/dev/null 2>&1 || true
fi

# Publish only this channel's manifest and prune obsolete source archives.
# The other channel's manifest, signature and referenced artifact stay live.
rm -f "$TMP/$MANIFEST" "$TMP/$MANIFEST.sig"
OTHER_ARTIFACT=""
if [ -f "$TMP/$OTHER_MANIFEST" ]; then
    OTHER_ARTIFACT=$(python3 - "$TMP/$OTHER_MANIFEST" <<'PY'
import json
import sys
from pathlib import Path
try:
    data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
except (OSError, ValueError):
    data = {}
print(str(data.get("artifact") or "") if isinstance(data, dict) else "")
PY
)
fi
for old in "$TMP"/cinder-*-source.tar.gz "$TMP"/cinder-*-source.tar.gz.sha256; do
    [ -e "$old" ] || continue
    base=$(basename "$old")
    if [ -n "$OTHER_ARTIFACT" ] && {
        [ "$base" = "$OTHER_ARTIFACT" ] || [ "$base" = "$OTHER_ARTIFACT.sha256" ];
    }; then
        continue
    fi
    rm -f "$old"
done

cp "$OUT/$MANIFEST" "$TMP/$MANIFEST"
cp "$OUT/$MANIFEST.sig" "$TMP/$MANIFEST.sig"
cp "$OUT/$TARBALL" "$TMP/$TARBALL"
cp "$OUT/$TARBALL.sha256" "$TMP/$TARBALL.sha256"
for hosted in darkseclabz.sh network-inventory.sh; do
    if [ -f "$ROOT/assets/badusb/$hosted" ]; then
        cp "$ROOT/assets/badusb/$hosted" "$TMP/$hosted"
    fi
done
if [ -f "$ROOT/assets/badusb/prank/darkseclabz.sh" ]; then
    cp "$ROOT/assets/badusb/prank/darkseclabz.sh" "$TMP/darkseclabz.sh"
fi
cat >"$TMP/README.md" <<EOF
# CINDER OTA feed

This branch is the release feed for CINDER.

- \`version.json\` — stable channel manifest and artifact SHA-256
- \`version.json.sig\` — detached signature for the stable manifest
- \`version-beta.json\` — beta channel manifest and artifact SHA-256
- \`version-beta.json.sig\` — detached signature for the beta manifest
- current \`$MANIFEST\` — just published: $CHANNEL version $VERSION
- \`$TARBALL\` — source archive for CINDER $VERSION
- \`$TARBALL.sha256\` — checksum

On the device:

**Settings → Update URL** = \`https://sinXne0.github.io/cinder-field-console\`

Then **System → Updates → Check for updates**.
EOF

git -C "$TMP" add -A
if git -C "$TMP" diff --cached --quiet; then
    echo "==> no OTA changes"
else
    git -C "$TMP" commit -m "OTA release $VERSION" >/dev/null
    git -C "$TMP" push origin HEAD:gh-pages
fi

echo "==> published OTA $VERSION ($CHANNEL)"
echo "    https://sinXne0.github.io/cinder-field-console/$MANIFEST"
