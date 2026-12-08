## What does this change?

<!-- One or two sentences. Link any related issue. -->

## Type

- [ ] Payload Hub payload (`payloads/<id>/`)
- [ ] Bug fix
- [ ] Feature
- [ ] Documentation / tests / tooling

## Payload checklist (if adding a payload)

- [ ] Folder is `payloads/<id>/` and the manifest `id` matches it
- [ ] `manifest.json` includes `id`, `name`, `version`, `description`, `risk`
- [ ] `risk` is `passive` or `active`; active behavior is clearly described
- [ ] Declared `scopes` are the minimum needed (`radio`, `net`, `fs`)
- [ ] Ran `python3 tools/hub_catalog.py --check payloads/<id>`
- [ ] No secrets, captured credentials, private keys or catalog signatures
- [ ] Upstream credit and license noted for ported code

## Testing

<!-- Commands run and device/simulator evidence. -->

```sh
python3 -m pytest -q
python3 -m ruff check --select F,E9 cinder tests tools
```

## Notes for maintainers

- [ ] Reviewed payload safety, scope and quality
- [ ] Rebuilt and signed `hub/catalog.json` after merge (not in this PR)
