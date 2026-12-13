#!/bin/sh
# Build the CINDER over-the-air release feed: a source tarball, its SHA-256
# and a version.json manifest.  Host the two files anywhere over HTTPS and set
# Settings -> Update URL to that directory URL.
#
#   ./tools/make-release.sh
#
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"

VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' cinder/version.py)
if [ -z "$VERSION" ]; then
    echo "make-release: could not read version from cinder/version.py" >&2
    exit 1
fi
BUILD_DATE=$(sed -n 's/^BUILD_DATE = "\(.*\)"/\1/p' cinder/version.py)
[ -n "$BUILD_DATE" ] || BUILD_DATE=$(date +%F)

OUT="$ROOT/build/release"
mkdir -p "$OUT"
TARBALL="cinder-${VERSION}-source.tar.gz"

echo "==> version  $VERSION"
echo "==> packing  $TARBALL"

tar -czf "$OUT/$TARBALL" \
    --exclude='__pycache__' \
    --exclude='*.pyc' \
    --exclude='tests' \
    --exclude='build' \
    --exclude='.git' \
    --exclude='.pytest_cache' \
    --exclude='.ruff_cache' \
    --exclude='screenshots' \
    cinder payloads vendor docs assets bin packaging tools hub \
    pyproject.toml README.md CHANGELOG.md CONTRIBUTING.md LICENSE

SHA256=$(sha256sum "$OUT/$TARBALL" | cut -d' ' -f1)
KEY=${CINDER_HUB_KEY:-$HOME/.config/cinder/hub-signing-key.pem}
if [ ! -f "$KEY" ]; then
    echo "make-release: signing key not found: $KEY" >&2
    exit 1
fi

cat > "$OUT/version.json" <<EOF
{
  "product": "cinder",
  "version": "$VERSION",
  "build_date": "$BUILD_DATE",
  "channel": "stable",
  "artifact": "$TARBALL",
  "sha256": "$SHA256",
  "notes": "CINDER $VERSION"
}
EOF

printf '%s  %s\n' "$SHA256" "$TARBALL" > "$OUT/$TARBALL.sha256"
openssl dgst -sha256 -sign "$KEY" -out "$OUT/version.json.sig" "$OUT/version.json"

echo "==> wrote    $OUT/version.json"
echo "==> sha256   $SHA256"
echo
echo "Host $OUT/version.json and $OUT/$TARBALL over HTTPS, then set"
echo "Settings -> Update URL to the directory URL that serves version.json."
