# Sub-GHz packs (your own store)

Cinder can install signal packs from **your** catalog. Cinder does not host or
bundle a pack corpus: you publish the JSON and ZIP on GitHub Pages, raw GitHub
or any HTTPS host, and users point Cinder at that URL.

The default catalog is:

```text
https://raw.githubusercontent.com/sinXne0/cinder-sub-gig/main/packs.json
```

It currently contains **11,252 unique Flipper `.sub` files** (UberGuidoZ/Flipper
Sub-GHz, GPL-3.0) in a ~9.7 MiB ZIP. Leave **Settings → Sub-GHz pack URL** empty
to use it; enter `default` to reset to it.

## Build a pack

Package a folder of Flipper/HackRF files and generate the catalog entry:

```sh
python3 tools/make-subghz-pack.py ~/Flipper/Sub-GHz \
    -o flipper-subghz.zip \
    --name "Flipper Sub-GHz" \
    --version 2026.12 \
    --catalog packs.json
```

The tool zips every `.sub`, `.raw`, `.iq`, `.bin` and `.complex` file
recursively, then prints:

```json
{
  "name": "Flipper Sub-GHz",
  "version": "2026.12",
  "url": "flipper-subghz.zip",
  "sha256": "<64 hex>",
  "size": 123456,
  "count": 2500
}
```

Upload the ZIP and `packs.json` to your host. A minimal catalog is:

```json
{
  "packs": [
    {
      "name": "My pack",
      "version": "1.0",
      "url": "my-pack.zip",
      "sha256": "<64 hex>",
      "size": 123456,
      "count": 42
    }
  ]
}
```

`url` may be relative to the catalog URL. `sha256` is required; Cinder refuses
a pack whose bytes do not match.

## Install from Cinder

1. **Payloads → Hub → Sub-GHz packs** (or Field → Sub-GHz → Pack store)
2. **Catalog URL** → paste your HTTPS `packs.json` URL
3. Select the pack → **Install**

Cinder downloads the ZIP, verifies the SHA-256, extracts it with path/size
checks, imports `.sub`/HackRF files recursively and skips duplicates by timing
fingerprint. Installed captures appear under **Sub-GHz → Captures**.

## Limits

- ZIP packs only.
- Maximum catalog size: 1 MiB. Maximum pack: 256 MiB compressed; extraction is
  capped and rejects absolute paths and `..`.
- FSK and key-only `.sub` files are indexed but not replayable by the OOK path.
- Only install packs you trust and are authorized to use. Signal packs may
  contain access-control captures; follow local radio regulations.

The pack store is deliberately user-hosted. Cinder ships no pack URLs and no
captured signals.
