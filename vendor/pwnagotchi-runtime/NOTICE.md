# Cinder Pwnagotchi runtime bundle

This directory contains the runtime pieces Cinder stages to
`/var/lib/cinder/pwnagotchi-runtime` so the maintained Pwnagotchi runtime works
without installing a broken distribution bettercap.

## bettercap

- Version: 2.42.0
- Upstream: https://github.com/bettercap/bettercap
- Commit: 745cf35 (`releasing version 2.42.0`)
- Build: `GOOS=linux GOARCH=arm64 CGO_ENABLED=1` with the arm64 libpcap/libusb
  headers, stripped (`-s -w`)
- Why bundled: Kali's bettercap 2.41.5 crashes with
  `fatal error: concurrent map iteration and map write` while Pwnagotchi polls
  `/api/session`. 2.42.0 snapshots the AP under its lock and does not crash.
- License: see the upstream bettercap project.

`bettercap-arm64.gz` is the gzip-compressed arm64 binary. Cinder extracts it on
first ARM if it is not already present.

## Python helpers

These are staged only when the host Python is missing them:

- `toml` 0.10.2 (MIT)
- `file_read_backwards` 3.2.0 (MIT)
- `prctl.py` / `_prctl.cpython-314-aarch64-linux-gnu.so` from python-prctl
  1.8.1 (GPL-2.0)
- `pyshim/Crypto`: a tiny alias package so upstream
  `from Crypto...` imports use Debian's `Cryptodome` package. It contains no
  cryptography implementation of its own.

The maintained Pwnagotchi source and its GPL-3.0 license live in
`../pwnagotchi-src`.
