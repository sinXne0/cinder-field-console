# Contributing to CINDER

Thanks for helping improve CINDER. Bug reports, documentation fixes and payloads
are all welcome. Please keep changes focused and explain the field scenario they
solve.

## Contribute a Payload Hub payload

Anyone can propose a payload for the signed **Payload Hub** by opening a pull
request against this repository. The Hub is a catalog of folders under
`payloads/`; CINDER verifies a detached signature around the whole catalog
before installing anything.

You do **not** need the Hub signing key. Maintainers review the code and sign
the catalog after merge.

### 1. Fork and branch

Fork `sinXne0/cinder-field-console`, then create a branch for one payload.

### 2. Add the payload folder

Create `payloads/<id>/` with a `manifest.json` and your entry script:

```
payloads/my-check/
├── manifest.json
└── main.py
```

The `id` must be lowercase letters, digits and hyphens, and should match the
folder name. A minimal manifest:

```json
{
  "id": "my-check",
  "name": "My check",
  "version": "1.0.0",
  "author": "your-handle",
  "description": "What this payload does and when to use it.",
  "category": "network",
  "targets": ["wifi"],
  "risk": "passive",
  "timeout": 60,
  "entry": "main.py",
  "requires": [],
  "scopes": ["net"]
}
```

- `risk` must be `passive` or `active`. Anything that transmits, changes state
  or touches a target needs `active` and an explicit confirmation in the UI.
- Declare `scopes` explicitly. Valid scopes are `radio`, `net` and `fs`; they
  are the SDK ceiling granted by the signed catalog. See
  [docs/payload-hub.md](docs/payload-hub.md) and
  [docs/payload-api.md](docs/payload-api.md).
- Do not commit secrets, private keys, real customer data, captured credentials
  or generated catalog signatures.

### 3. Validate locally

Run the manifest check on just your folder (or on `payloads/` to check
everything):

```sh
python3 tools/hub_catalog.py --check payloads/my-check
```

If you changed runtime code as well, run the test suite:

```sh
python3 -m pytest -q
python3 -m ruff check --select F,E9 cinder tests tools
```

### 4. Open the pull request

Describe what the payload does, its risk, the scopes it needs and how you tested
it. Use the pull request template. CI runs the same manifest validation on every
PR that touches `payloads/`.

### 5. Review and signing

- CI validates manifests only. It never has the private signing key.
- A maintainer reviews the payload for safety, scope and quality.
- After merge, a maintainer rebuilds and signs the catalog locally with
  `./tools/hub_catalog.py`, then commits `hub/catalog.json` and
  `hub/catalog.json.sig`.
- A payload is installable from the Hub only after that signed catalog is
  published.

Do not edit `hub/catalog.json` or `hub/catalog.json.sig` in a payload PR. Do not
ask for or share the private key; it is never committed or placed in CI.

## Other changes

- Keep the existing behavior intact unless the change is specifically about it.
- Match the surrounding code style and add tests for new behavior.
- Run the test suite and lint before opening the PR.
- For security issues, do not open a public issue with exploit details.

## Licensing

Application code is MIT licensed. By contributing you agree that your changes
can be distributed under the same license. Payloads ported from another project
must keep their upstream credit and license terms; note them in the PR and in
the payload description.
