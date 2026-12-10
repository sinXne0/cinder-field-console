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

if ! python3 "$ROOT/tools/hub_catalog.py" --stale; then
    echo "publish-ota: rebuild and sign hub/catalog.json first" >&2
    exit 1
fi

"$ROOT/tools/make-release.sh"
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

find "$TMP" -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} +

cp "$OUT/version.json" "$TMP/version.json"
cp "$OUT/version.json.sig" "$TMP/version.json.sig"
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

- \`version.json\` — current version, artifact name and SHA-256
- \`version.json.sig\` — detached signature made by the CINDER Hub key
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

echo "==> published OTA $VERSION"
echo "    https://sinXne0.github.io/cinder-field-console/version.json"

# Post the release to Discord from the publishing machine.  The GitHub
# workflow only fires on master pushes, so a feed-only update (a new version
# published to gh-pages) would otherwise be silent.  Best-effort: a missing
# webhook or offline network must never fail the publish.
if [ -f "$ROOT/tools/notify_release.py" ]; then
    python3 "$ROOT/tools/notify_release.py" \
        || echo "publish-ota: Discord notification skipped" >&2
fi
