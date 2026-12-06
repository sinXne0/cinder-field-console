#!/bin/sh
# Build, verify and publish a Cinder SD-card image and Raspberry Pi Imager
# manifest.
#
#   ./tools/publish-image.sh
#
# Requires: qemu-img, guestfish, xz, gh (authenticated).
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"
VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' cinder/version.py)
[ -n "$VERSION" ] || { echo "publish-image: no version" >&2; exit 1; }

OUT="$ROOT/build/cinder-cardputerzero-${VERSION}.img"
MANIFEST="$ROOT/build/release/os_list.json"
TAG="v${VERSION}"
R2_BUCKET="${R2_BUCKET:-cinder-downloads}"
R2_BASE="${R2_BASE:-https://dl.darkseclabs.com/cinder}"
BASE="cinder-cardputerzero-${VERSION}.img.zst"

echo "==> building Cinder $VERSION image"
OUT_IMAGE="$OUT" "$ROOT/tools/build-image.sh" --zst

echo "==> building Raspberry Pi Imager manifest"
"$ROOT/tools/make-imager-manifest.sh" \
    --image "$OUT" \
    --archive "$OUT.zst" \
    --version "$VERSION" \
    --url "$R2_BASE/$BASE" \
    --out "$MANIFEST"

echo "==> uploading image to Cloudflare R2 ($R2_BUCKET)"
npx --yes wrangler r2 object put "$R2_BUCKET/cinder/$BASE" \
    --file="$OUT.zst" --content-type application/zstd \
    --content-disposition attachment --remote -y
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

TMP=$(mktemp -d "${TMPDIR:-/tmp}/cinder-pages.XXXXXX")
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
mkdir -p "$TMP/imager"
cp "$MANIFEST" "$TMP/imager/os_list.json"
git -C "$TMP" add imager/os_list.json
if git -C "$TMP" diff --cached --quiet; then
    echo "==> imager manifest unchanged"
else
    git -C "$TMP" commit -m "imager $VERSION" >/dev/null
    git -C "$TMP" push origin HEAD:gh-pages
fi

echo "==> image   $R2_BASE/$BASE"
echo "==> release $TAG"
echo "==> imager  https://sinXne0.github.io/cinder-field-console/imager/os_list.json"
