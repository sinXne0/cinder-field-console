#!/bin/sh
# Build a Raspberry Pi Imager custom-repository manifest for a Cinder image.
#
#   ./tools/make-imager-manifest.sh \
#       --image build/cinder-cardputerzero-0.35.0.img \
#       --archive build/cinder-cardputerzero-0.35.0.img.zst \
#       --version 0.35.0 \
#       --out build/release/os_list.json
#
# Raspberry Pi Imager accepts .img, .zip, .gz, .xz and .zst.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
IMAGE=""
ARCHIVE=""
VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/cinder/version.py")
OUT="$ROOT/build/release/os_list.json"
URL=""
ICON="https://raw.githubusercontent.com/sinXne0/cinder-field-console/master/assets/cp0-dark.png"

while [ $# -gt 0 ]; do
    case "$1" in
        --image) IMAGE="$2"; shift 2 ;;
        --archive) ARCHIVE="$2"; shift 2 ;;
        --xz) ARCHIVE="$2"; shift 2 ;;  # compatibility with older callers
        --version) VERSION="$2"; shift 2 ;;
        --out) OUT="$2"; shift 2 ;;
        --url) URL="$2"; shift 2 ;;
        --icon) ICON="$2"; shift 2 ;;
        -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done

[ -n "$IMAGE" ] || { echo "make-imager-manifest: --image is required" >&2; exit 1; }
[ -f "$IMAGE" ] || { echo "make-imager-manifest: image not found: $IMAGE" >&2; exit 1; }
if [ -z "$ARCHIVE" ]; then
    if [ -f "$IMAGE.zst" ]; then
        ARCHIVE="$IMAGE.zst"
    else
        ARCHIVE="$IMAGE.xz"
    fi
fi
[ -f "$ARCHIVE" ] || { echo "make-imager-manifest: compressed image not found: $ARCHIVE" >&2; exit 1; }
if [ -z "$URL" ]; then
    URL="https://github.com/sinXne0/cinder-field-console/releases/download/v${VERSION}/$(basename "$ARCHIVE")"
fi

python3 - "$IMAGE" "$ARCHIVE" "$URL" "$ROOT/packaging/rpi-imager/os_list.json.in" "$OUT" "$VERSION" "$ICON" <<'PY'
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

image, archive, url, template, out, version, icon = sys.argv[1:]
image = Path(image)
archive = Path(archive)

def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

text = Path(template).read_text(encoding="utf-8")
text = (text
        .replace("@ICON@", icon)
        .replace("@IMAGE_URL@", url)
        .replace("@EXTRACT_SIZE@", str(image.stat().st_size))
        .replace("@EXTRACT_SHA256@", digest(image))
        .replace("@DOWNLOAD_SIZE@", str(archive.stat().st_size))
        .replace("@DOWNLOAD_SHA256@", digest(archive))
        .replace("@RELEASE_DATE@", date.today().isoformat()))
data = json.loads(text)
Path(out).parent.mkdir(parents=True, exist_ok=True)
Path(out).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
print(f"wrote {out}")
print(f"version {version}")
print(f"image   {image}")
print(f"archive {archive}")
print(f"url     {url}")
PY
