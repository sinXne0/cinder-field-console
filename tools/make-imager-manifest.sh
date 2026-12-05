#!/bin/sh
# Build a Raspberry Pi Imager custom-repository manifest for a Cinder image.
#
#   ./tools/make-imager-manifest.sh \
#       --image build/cinder-cardputerzero-0.34.2.img \
#       --version 0.34.2 \
#       --out build/release/os_list.json
#
# The image URL defaults to the GitHub Release asset for the version.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
IMAGE=""
XZ=""
VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/cinder/version.py")
OUT="$ROOT/build/release/os_list.json"
URL=""
ICON="https://raw.githubusercontent.com/sinXne0/cinder-field-console/master/assets/cp0-dark.png"

while [ $# -gt 0 ]; do
    case "$1" in
        --image) IMAGE="$2"; shift 2 ;;
        --xz) XZ="$2"; shift 2 ;;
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
if [ -z "$XZ" ]; then
    XZ="$IMAGE.xz"
fi
[ -f "$XZ" ] || { echo "make-imager-manifest: compressed image not found: $XZ" >&2; exit 1; }
if [ -z "$URL" ]; then
    URL="https://github.com/sinXne0/cinder-field-console/releases/download/v${VERSION}/$(basename "$XZ")"
fi

python3 - "$IMAGE" "$XZ" "$URL" "$ROOT/packaging/rpi-imager/os_list.json.in" "$OUT" "$VERSION" "$ICON" <<'PY'
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

image, xz, url, template, out, version, icon = sys.argv[1:]
image = Path(image)
xz = Path(xz)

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
        .replace("@DOWNLOAD_SIZE@", str(xz.stat().st_size))
        .replace("@DOWNLOAD_SHA256@", digest(xz))
        .replace("@RELEASE_DATE@", date.today().isoformat()))
data = json.loads(text)
Path(out).parent.mkdir(parents=True, exist_ok=True)
Path(out).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
print(f"wrote {out}")
print(f"version {version}")
print(f"image   {image}")
print(f"url     {url}")
PY
