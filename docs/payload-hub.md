# Payload Hub

The Payload Hub is an optional, signed catalog of payloads hosted on GitHub.
It lets an operator install or update payloads from the console without
copying folders over SSH, while keeping trust rooted in a key that ships with
CINDER rather than in the hosting provider.

Open **Payloads → Payload Hub**. The catalog is fetched, verified and parsed
before the list is drawn. Each row shows the offered version, install state,
risk and the scopes the payload is granted.

## What is verified

Installing a Hub payload runs the same checks every time:

1. `catalog.json` and `catalog.json.sig` are downloaded.
2. The detached RSA/SHA-256 signature is checked against the bundled public
   key with `openssl dgst -sha256 -verify`.
3. The signed catalog is parsed: schema, entry ids, versions, risks, scopes,
   file paths, sizes and SHA-256 digests.
4. Every file is downloaded and checked for the exact signed size and SHA-256.
5. The payload `manifest.json` must agree with the signed entry (id, version,
   risk and declared scopes).
6. The install is staged and then atomically moved into
   `/var/lib/cinder/payloads/<id>`. An existing install is only replaced after
   every check passes.

A tampered catalog, a missing signature, a truncated file or a manifest that
disagrees with the catalog is refused before anything is written. On a failed
upgrade the previous install is left in place.

The screen exposes **Catalog digest**, **Files**, **Signature** and **Scopes**
detail views so an operator can inspect exactly what was signed and what will
be installed.

## Trust model

- The **private signing key is never committed** and never ships on the
  device. It lives outside the repository at
  `~/.config/cinder/hub-signing-key.pem` (mode `0600`).
- The **public key** is bundled at `cinder/data/hub-signing.pem` and is what
  every device trusts. Rotating the key means shipping a new CINDER build.
- GitHub hosts the bytes but is **not** trusted on its own. The signature
  covers the whole catalog — every version, scope and file hash — so a
  compromised repository or CDN cannot silently change what runs.
- Because the grant lives in the signed catalog and a local `hub-meta.json`,
  a payload cannot widen its own scopes by editing its manifest after install.

## Scopes

Hub payloads receive only the SDK scopes the signed catalog grants. The runner
passes them in `CINDER_SCOPES`; `cinder_api` refuses helpers outside the grant
with a `ScopeError`. Built-in and operator-local payloads that declare no
scopes stay unrestricted, so existing payloads keep working.

| Scope | Grants |
|---|---|
| `radio` | `wifi_networks()`, `bluetooth_devices()` and other radio reads |
| `net` | `http_get()`, `tcp_connect()`, `tls_expiry()` and network helpers |
| `fs` | confined `read_text()` / `write_text()` payload data files |

Scope grants are additive: a payload with `scopes: ["radio", "fs"]` can read
radio state and its own data directory, but not open arbitrary sockets.
Network helpers still also require the normal scope allow-list and explicit
active confirmation; a Hub scope is an additional ceiling, not a bypass.

## Catalog URL

The default catalog is:

```
https://raw.githubusercontent.com/sinXne0/cinder-field-console/master/hub/catalog.json
```

Change it with **Payload Hub → Hub URL** or the `payload_hub_url` setting in
`/var/lib/cinder/settings.json`. Only `http(s)` URLs are accepted. An empty
value falls back to the built-in default.

## Contributing a payload

The Hub is open to pull requests. Anyone can add a payload under
`payloads/<id>/` and open a PR against
[`sinXne0/cinder-field-console`](https://github.com/sinXne0/cinder-field-console);
the signing key stays with the maintainers.

1. Add `payloads/<id>/manifest.json` and the entry script. Declare `risk` and
   the minimum `scopes` (`radio`, `net`, `fs`).
2. Validate it locally:
   `python3 tools/hub_catalog.py --check payloads/<id>`.
3. Open the pull request. CI validates every manifest and never receives the
   private key.
4. A maintainer reviews the code for safety and scope, merges it, then rebuilds
   and signs `hub/catalog.json` locally.
5. The payload appears in the Hub after the signed catalog is published.

Full instructions, the manifest fields and the review checklist are in
[CONTRIBUTING.md](../CONTRIBUTING.md). Payload PRs should not modify
`hub/catalog.json` or `hub/catalog.json.sig`.

## Building and signing the catalog

`tools/hub_catalog.py` builds the catalog from `payloads/`, signs it and
verifies the result:

```sh
# Build + sign + verify (default)
./tools/hub_catalog.py

# Validate payload manifests only (no key needed; used by PR CI)
./tools/hub_catalog.py --check
./tools/hub_catalog.py --check payloads/<id>

# Fail if the committed catalog does not match payloads/
./tools/hub_catalog.py --stale

# Verify the committed catalog only
./tools/hub_catalog.py --verify-only

# Use a different key or output path
./tools/hub_catalog.py --key ~/.config/cinder/hub-signing-key.pem \
                       --output hub/catalog.json
```

`tools/publish-ota.sh` runs `--stale` before building a release, so a payload
added without rebuilding the catalog blocks publishing rather than shipping an
inconsistent Hub.

The committed artifacts are `hub/catalog.json` and `hub/catalog.json.sig`.
The builder records, for every payload, its manifest fields, declared or
inferred scopes, and the size and SHA-256 of each file, with URLs rooted at the
`--base-url` (default: the repository `master` raw URL).

Inferring scopes when a manifest does not declare them:

- categories `wireless`, `wifi`, `bluetooth`, or calls to the radio helpers →
  `radio`
- categories `network`, `recon`, `osint`, `iot`, or HTTP/TCP/TLS helpers →
  `net`
- `read_text()` / `write_text()` → `fs`

Prefer declaring `scopes` explicitly in the payload manifest; inference is a
convenience for payloads that predate the Hub.

## Key management

Generate a key pair once (the private half stays off-repo):

```sh
mkdir -p ~/.config/cinder
openssl genrsa -out ~/.config/cinder/hub-signing-key.pem 3072
chmod 600 ~/.config/cinder/hub-signing-key.pem
openssl rsa -in ~/.config/cinder/hub-signing-key.pem \
            -pubout -out cinder/data/hub-signing.pem
```

Commit only the public key. Never commit, log or paste the private key.

## Hub 2.0: preflight, changelog and uninstall (0.80)

The Hub list shows the installed version next to the offered version (for
example `v1.0.0 → v1.2.0 · update available`) and preserves the existing states
(new/update/older/installed). Each payload detail screen now includes:

- **Requirements** — `requires` entries from the signed catalog are checked
  before install. Bare names are treated as system tools (`tool` lookup) or
  payload IDs when already installed; `tool:name` and `payload:id` prefixes
  are also accepted. Missing requirements block installation with a clear
  dialog instead of failing partway through a download.
- **Changelog** — optional `changelog` / `release_notes` from the signed
  catalog entry, with a clear fallback when the publisher supplied none.
- **Install review** — the confirmation shows risk, scopes, file count,
  requirement status and the first lines of the changelog before anything is
  fetched.
- **Uninstall** — removes a Hub-installed payload directory and revokes its
  stored scope grant in `hub-grants.json`; local (non-Hub) payloads cannot be
  removed through this action.

`hub.uninstall()` rejects unsafe IDs/paths and refuses directories without a
`hub-meta.json` marker; uninstall leaves payload data untouched.

## Safety

Hub installs are still payload installs: the normal risk labels, dry-run and
active confirmation apply when a payload runs. Installing a payload only
places verified files on disk; it does not run them. Use the Hub only on a
device you administer.
