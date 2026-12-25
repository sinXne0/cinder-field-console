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
CHANNEL=${CINDER_RELEASE_CHANNEL:-stable}
case "$CHANNEL" in
    beta) MANIFEST="version-beta.json" ;;
    stable) MANIFEST="version.json" ;;
    *) echo "make-release: channel must be stable or beta" >&2; exit 1 ;;
esac

echo "==> version  $VERSION ($CHANNEL)"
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

# Release notes come from the matching CHANGELOG section so the Updates
# screen can show what changed before applying an update.
NOTES=$(python3 - "$VERSION" <<'PY'
import json
import re
import sys
from pathlib import Path

version = sys.argv[1]
try:
    text = Path("CHANGELOG.md").read_text(encoding="utf-8")
except OSError:
    text = ""
match = re.search(rf"^##\s+{re.escape(version)}[^\n]*\n(.*?)(?=^##\s|\Z)",
                  text, re.S | re.M)
lines = []
if match:
    for line in match.group(1).splitlines():
        if line.startswith("### "):
            lines.append(line[4:].strip())
        else:
            lines.append(line.rstrip())
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    lines = lines[:40]
notes = "\n".join(lines)[:2800].strip() or f"CINDER {version}"
print(json.dumps(notes))
PY
)

cat > "$OUT/$MANIFEST" <<EOF
{
  "product": "cinder",
  "version": "$VERSION",
  "build_date": "$BUILD_DATE",
  "channel": "$CHANNEL",
  "artifact": "$TARBALL",
  "sha256": "$SHA256",
  "notes": $NOTES
}
EOF

printf '%s  %s\n' "$SHA256" "$TARBALL" > "$OUT/$TARBALL.sha256"
openssl dgst -sha256 -sign "$KEY" -out "$OUT/$MANIFEST.sig" "$OUT/$MANIFEST"

echo "==> wrote    $OUT/$MANIFEST"
echo "==> sha256   $SHA256"
echo
echo "Host $OUT/$MANIFEST and $OUT/$TARBALL over HTTPS, then set"
echo "Settings -> Update URL to the directory URL that serves $MANIFEST."
