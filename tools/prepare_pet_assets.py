#!/usr/bin/env python3
"""Prepare the Cinder Pet asset pack for the 320x170 console.

Usage:
    python3 tools/prepare_pet_assets.py /path/to/Pwnagachi_Cinder_Asset_Pack

The source pack keeps 320px art and source atlases. The console only needs
small, alpha-preserving copies plus the runtime JSON. This script writes
``assets/pet`` and never modifies the source pack.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "pet"
MOOD_SIZE = 160
ACTION_SIZE = 160
COSMETIC_SIZE = 160
TRAINING_SIZE = 80


def resize(src: Path, dst: Path, size: int) -> None:
    image = Image.open(src).convert("RGBA")
    image = image.resize((size, size), Image.Resampling.LANCZOS)
    dst.parent.mkdir(parents=True, exist_ok=True)
    image.save(dst, "PNG", optimize=True)


def copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    source = Path(argv[1]).expanduser().resolve()
    if not (source / "runtime" / "manifest.json").is_file():
        print(f"not a Cinder Pet pack: {source}", file=sys.stderr)
        return 2

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)

    manifest = json.loads((source / "runtime" / "manifest.json").read_text())
    moods = manifest.get("moods") or []
    count = 0
    for mood in moods:
        for index in range(4):
            src = source / "assets" / "frames" / f"{mood}_{index:02d}.png"
            dst = OUT / "moods" / f"{mood}_{index:02d}.png"
            resize(src, dst, MOOD_SIZE)
            count += 1

    action_names = sorted((source / "assets" / "animations").iterdir())
    for action_dir in action_names:
        if not action_dir.is_dir():
            continue
        for index in range(4):
            src = action_dir / f"{action_dir.name}_{index:02d}.png"
            if not src.is_file():
                continue
            dst = OUT / "actions" / action_dir.name / f"{action_dir.name}_{index:02d}.png"
            resize(src, dst, ACTION_SIZE)
            count += 1

    for cosmetic_dir in sorted((source / "assets" / "cosmetics").iterdir()):
        if not cosmetic_dir.is_dir():
            continue
        for index in range(4):
            src = cosmetic_dir / f"{cosmetic_dir.name}_{index:02d}.png"
            if not src.is_file():
                continue
            dst = OUT / "cosmetics" / f"{cosmetic_dir.name}_{index:02d}.png"
            resize(src, dst, COSMETIC_SIZE)
            count += 1

    for skin_dir in sorted((source / "assets" / "training" / "skins").iterdir()):
        if not skin_dir.is_dir():
            continue
        for action in ("idle", "hit", "spar", "reboot"):
            for index in range(4):
                src = skin_dir / f"{action}_{index:02d}.png"
                if not src.is_file():
                    continue
                dst = OUT / "training" / skin_dir.name / f"{action}_{index:02d}.png"
                resize(src, dst, TRAINING_SIZE)
                count += 1

    for kind, root in (("icons", source / "assets" / "optimized" / "32" / "ui" / "icons"),
                       ("food", source / "assets" / "optimized" / "32" / "ui" / "food")):
        for src in sorted(root.glob("*.png")):
            copy_file(src, OUT / kind / src.name)
            count += 1

    for src in sorted((source / "assets" / "audio").glob("*.wav")):
        copy_file(src, OUT / "audio" / src.name)
        count += 1

    data_dir = OUT / "data"
    data_dir.mkdir()
    for src in sorted((source / "runtime").glob("*.json")):
        copy_file(src, data_dir / src.name)
    copy_file(source / "README.md", OUT / "UPSTREAM-README.md")
    (OUT / "NOTICE.md").write_text(
        "# Cinder Pet assets\n\n"
        "Original companion art and behavior reference supplied for Cinder by "
        "the project owner in `Pwnagachi_Cinder_Asset_Pack`.\n\n"
        "This directory keeps only the optimized 320x170 console copies: "
        "160px mood/action/cosmetic frames, 80px practice-drone frames, 32px "
        "icons and food images, optional WAV effects and the runtime JSON.\n\n"
        "The source atlases, 320px frames, preview lab and browser demo stay "
        "in the original pack and are not needed by the device.\n",
        encoding="utf-8")

    total = sum(path.stat().st_size for path in OUT.rglob("*") if path.is_file())
    print(f"prepared {count} images/audio files in {OUT}")
    print(f"size {total / (1024 * 1024):.1f} MiB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
