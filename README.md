# CINDER OTA feed

This branch is the release feed for CINDER.

- `version.json` — stable channel manifest and artifact SHA-256
- `version.json.sig` — detached signature for the stable manifest
- `version-beta.json` — beta channel manifest and artifact SHA-256
- `version-beta.json.sig` — detached signature for the beta manifest
- current `version.json` — just published: stable version 0.82.0
- `cinder-0.82.0-source.tar.gz` — source archive for CINDER 0.82.0
- `cinder-0.82.0-source.tar.gz.sha256` — checksum

On the device:

**Settings → Update URL** = `https://sinXne0.github.io/cinder-field-console`

Then **System → Updates → Check for updates**.
