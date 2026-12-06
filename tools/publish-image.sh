#!/bin/sh
# Build, verify and publish a Cinder SD-card image and Raspberry Pi Imager
# manifest.
#
#   ./tools/publish-image.sh
#
# Requires: qemu-img, guestfish, zstd, curl, npx/wrangler and gh.
# The upload key is read from CINDER_UPLOAD_KEY or
# ~/.config/cinder/r2-upload-key.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"
VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' cinder/version.py)
[ -n "$VERSION" ] || { echo "publish-image: no version" >&2; exit 1; }

OUT="$ROOT/build/cinder-cardputerzero-${VERSION}.img"
MANIFEST="$ROOT/build/release/os_list.json"
TAG="v${VERSION}"
R2_BUCKET="${R2_BUCKET:-cinder-downloads}"
DOWNLOAD_BASE="${DOWNLOAD_BASE:-https://download.darkseclabs.com}"
UPLOAD_BASE="${UPLOAD_BASE:-https://download.darkseclabs.com}"
BASE="cinder-cardputerzero-${VERSION}.img.zst"
UPLOAD_KEY="${CINDER_UPLOAD_KEY:-}"
if [ -z "$UPLOAD_KEY" ] && [ -f "$HOME/.config/cinder/r2-upload-key" ]; then
    UPLOAD_KEY=$(cat "$HOME/.config/cinder/r2-upload-key")
fi
[ -n "$UPLOAD_KEY" ] || { echo "publish-image: no upload key" >&2; exit 1; }

echo "==> building Cinder $VERSION image"
OUT_IMAGE="$OUT" "$ROOT/tools/build-image.sh" --zst

echo "==> building Raspberry Pi Imager manifest"
"$ROOT/tools/make-imager-manifest.sh" \
    --image "$OUT" \
    --archive "$OUT.zst" \
    --version "$VERSION" \
    --url "$DOWNLOAD_BASE/$BASE" \
    --out "$MANIFEST"

echo "==> uploading image chunks to $UPLOAD_BASE"
CHUNKS=$(mktemp -d "${TMPDIR:-/tmp}/cinder-chunks.XXXXXX")
cleanup() {
    rm -rf "$CHUNKS"
    git -C "$ROOT" worktree remove --force "${PAGES:-/nonexistent}" 2>/dev/null || true
}
trap cleanup EXIT INT TERM
split -b 80M -d -a 4 "$OUT.zst" "$CHUNKS/part-"
export UPLOAD_KEY
ls "$CHUNKS"/part-* | xargs -P 4 -I{} bash -c '
    name=$(basename "{}")
    curl -fsS --retry 3 --max-time 180 -X PUT \
      -H "x-upload-key: $UPLOAD_KEY" --data-binary @"{}" \
      "$0/upload?key=chunks/$1/$name" >/dev/null
' "$UPLOAD_BASE" "$VERSION"

EXPECTED=$(stat -c '%s' "$OUT.zst")
ACTUAL=$(curl -fsSI --max-time 30 "$DOWNLOAD_BASE/$BASE" | awk -F': ' 'tolower($1)=="content-length"{gsub("\r",""); print $2}')
[ "$EXPECTED" = "$ACTUAL" ] || {
    echo "publish-image: download size mismatch ($ACTUAL != $EXPECTED)" >&2
    exit 1
}
echo "==> verified download size $EXPECTED"

npx --yes wrangler r2 object put "$R2_BUCKET/cinder/$BASE.sha256" \
    --file="$OUT.zst.sha256" --content-type text/plain \
    --content-disposition attachment --remote -y

if gh release view "$TAG" >/dev/null 2>&1; then
    echo "==> release $TAG exists; uploading manifest"
else
    echo "==> creating release $TAG"
    gh release create "$TAG" --title "Cinder $VERSION" \
        --notes "Cinder $VERSION image, manifest and source release."
fi
gh release upload "$TAG" "$OUT.zst.sha256" "$MANIFEST" --clobber

PAGES=$(mktemp -d "${TMPDIR:-/tmp}/cinder-pages.XXXXXX")
if git -C "$ROOT" fetch origin gh-pages 2>/dev/null; then
    git -C "$ROOT" worktree add --detach "$PAGES" origin/gh-pages >/dev/null
else
    git -C "$ROOT" worktree add --detach "$PAGES" HEAD >/dev/null
    git -C "$PAGES" checkout --orphan gh-pages >/dev/null 2>&1
    git -C "$PAGES" rm -rf . >/dev/null 2>&1 || true
fi
mkdir -p "$PAGES/imager"
cp "$MANIFEST" "$PAGES/imager/os_list.json"
git -C "$PAGES" add imager/os_list.json
if git -C "$PAGES" diff --cached --quiet; then
    echo "==> imager manifest unchanged"
else
    git -C "$PAGES" commit -m "imager $VERSION" >/dev/null
    git -C "$PAGES" push origin HEAD:gh-pages
fi

echo "==> image   $DOWNLOAD_BASE/$BASE"
echo "==> release $TAG"
echo "==> imager  https://sinXne0.github.io/cinder-field-console/imager/os_list.json"
