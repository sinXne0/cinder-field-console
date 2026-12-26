"""Payload Hub: signed catalog, versioned installs and scope review."""

from __future__ import annotations

import shutil
from pathlib import Path

from ..config import save_settings
from ..payloads import hub
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen


STATE_TEXT = {
    "new": "available",
    "update": "update available",
    "older": "older than installed",
    "installed": "installed",
}
ACTION_TEXT = {
    "new": "Install",
    "update": "Update",
    "older": "Install older version",
    "installed": "Reinstall",
}


def scope_text(entry: dict) -> str:
    scopes = [str(value) for value in entry.get("scopes") or []]
    return ", ".join(scopes) if scopes else "none"


class PayloadHubScreen(ListScreen):
    title = "Payload Hub"
    breadcrumb = "Payloads / Hub"
    subtitle = "Signed GitHub catalog; SHA-256 and OpenSSL checked before install."
    empty_text = "No hub payloads."

    def __init__(self, app):
        super().__init__(app)
        self.entries: list[dict] = []
        self.catalog: dict | None = None
        self.loaded = False

    def on_enter(self) -> None:
        if not self.loaded and not self.loading:
            self._load()

    def _load(self) -> None:
        if self.loading:
            return

        def work(job):
            return hub.load_catalog(self.app.paths, self.app.settings, job)

        self.start("Hub catalog", work, on_done=self._on_catalog, timeout=90)

    def _on_catalog(self, catalog) -> None:
        self.catalog = catalog
        self.entries = list(catalog.get("payloads", [])) if catalog else []
        self.loaded = bool(catalog)
        self._build()

    def refresh(self) -> None:
        self._load()

    def _build(self) -> None:
        metas = hub.installed(self.app.paths)
        rows = sorted(self.entries, key=lambda entry: str(entry.get("name", "")).lower())
        items = []
        for entry in rows:
            state = hub.state_for(entry, metas)
            meta = metas.get(str(entry.get("id", ""))) or {}
            if state == "update" and meta.get("version"):
                version_text = (f"v{meta['version']} → "
                                f"v{entry.get('version', '?')}")
            else:
                version_text = f"v{entry.get('version', '?')}"
            detail = (f"{version_text} · {STATE_TEXT[state]} · "
                      f"{entry.get('risk', '?')} · {scope_text(entry)}")
            items.append(MenuItem(str(entry.get("name", entry.get("id", "?"))),
                                  detail, status="available", icon="code",
                                  data=entry, meta={"active": True}))
        try:
            from ..hardware import subghz_packs
            pack_url = subghz_packs.catalog_url(self.app.settings)
        except Exception:
            pack_url = ""
        items.append(MenuItem(
            "Sub-GHz packs",
            pack_url or "set your own catalog URL",
            status="available" if pack_url else "unverified",
            icon="wifi", data={"subghz_packs": True}))
        items.append(MenuItem(
            "Installed sub-GHz signals", "browse, search, replay",
            status="available", icon="wifi", data={"subghz_signals": True}))
        if self.catalog:
            items.append(MenuItem("Catalog digest",
                                  str(self.catalog.get("_sha256", ""))[:32],
                                  status="available", icon="shield",
                                  data={"digest": True}))
        items.append(MenuItem("Refresh catalog", "fetch + verify again",
                              status="available", icon="net",
                              data={"refresh": True}))
        items.append(MenuItem("Hub URL",
                              hub.catalog_url(self.app.settings),
                              status="available", icon="settings",
                              data={"url": True}))
        items.append(MenuItem("How signing works", "trust, hashes, scopes",
                              status="available", icon="help",
                              data={"help": True}))
        items.append(MenuItem("Submit a payload", "open a PR on GitHub",
                              status="available", icon="code",
                              data={"submit": True}))
        items.append(MenuItem("Diagnose Hub", "network, key, signature",
                              status="available", icon="net",
                              data={"diagnose": True}))
        self.set_items(items, keep=True)
        if not self.loaded and not self.loading:
            self.subtitle = "Catalog not loaded. Press r to retry."
        elif self.catalog and self.catalog.get("_offline"):
            self.subtitle = (f"{len(self.entries)} payloads · bundled offline "
                             "catalog · installs need Wi-Fi.")
        else:
            self.subtitle = (f"{len(self.entries)} payloads · signature "
                             "verified before the list was shown.")

    def on_activate(self, item: MenuItem) -> None:
        data = item.data
        if isinstance(data, dict) and data.get("subghz_packs"):
            from .subghz import SubGhzPacksScreen
            self.app.push(SubGhzPacksScreen(self.app))
        elif isinstance(data, dict) and data.get("subghz_signals"):
            from .subghz import SubGhzCapturesScreen
            self.app.push(SubGhzCapturesScreen(self.app))
        elif isinstance(data, dict) and data.get("refresh"):
            self._load()
        elif isinstance(data, dict) and data.get("url"):
            self.app.prompt("Hub catalog URL", "Signed catalog.json URL",
                            hub.catalog_url(self.app.settings), self._set_url,
                            max_len=240)
        elif isinstance(data, dict) and data.get("digest"):
            catalog = self.catalog or {}
            self.app.push(TextScreen(self.app, "Hub catalog digest", [
                "# signed catalog",
                f"sha256     {catalog.get('_sha256', '?')}",
                f"source     {catalog.get('_url', '?')}",
                f"payloads   {len(self.entries)}",
                "",
                "Verified with the bundled CINDER Hub",
                f"public key: {hub.public_key_path()}",
                "The signature covers the whole catalog,",
                "including every version, scope and file hash.",
            ], "Payloads / Hub / Digest"))
        elif isinstance(data, dict) and data.get("help"):
            self.app.push(TextScreen(self.app, "Hub signing", _SIGNING_TEXT,
                                     "Payloads / Hub / Signing"))
        elif isinstance(data, dict) and data.get("submit"):
            self.app.push(TextScreen(self.app, "Submit a payload",
                                     _CONTRIBUTE_TEXT,
                                     "Payloads / Hub / Contribute"))
        elif isinstance(data, dict) and data.get("diagnose"):
            self._diagnose()
        elif isinstance(data, dict):
            self.app.push(HubEntryScreen(self.app, data, self.catalog or {}))

    def _set_url(self, text: str) -> None:
        value = text.strip()
        if value and not value.startswith(("https://", "http://")):
            self.app.toast("use an http(s) catalog URL")
            return
        self.app.settings.payload_hub_url = value
        save_settings(self.app.paths, self.app.settings)
        self.loaded = False
        self.entries = []
        self._build()
        self.app.toast("Hub URL saved")

    def _diagnose(self) -> None:
        def work(job):
            url = hub.catalog_url(self.app.settings)
            lines = [
                "# Payload Hub diagnostics",
                f"catalog  {url}",
                f"key      {hub.public_key_path()}",
                f"openssl  {shutil.which('openssl') or 'missing'}",
                f"ca-cert  {'present' if Path('/etc/ssl/certs/ca-certificates.crt').is_file() else 'missing'}",
                "",
            ]
            try:
                catalog = hub.load_catalog(self.app.paths, self.app.settings, job)
            except Exception as exc:
                lines += [
                    f"FAILED   {type(exc).__name__}",
                    str(exc),
                    "",
                    "Payload Hub needs working Wi-Fi/DNS,",
                    "a correct system clock, openssl and CA",
                    "certificates. Connect Wi-Fi first, then",
                    "retry. The catalog is fetched from",
                    "raw.githubusercontent.com.",
                ]
            else:
                lines += [
                    "catalog  signature verified",
                    f"payloads {len(catalog.get('payloads') or [])}",
                    f"sha256   {catalog.get('_sha256', '?')}",
                    "",
                    "If this passes but installs fail, check",
                    "that raw.githubusercontent.com and the",
                    "payload file URLs are reachable.",
                ]
            return lines

        self.start("Hub diagnostics", work, on_done=self._show_diagnosis,
                   timeout=45)

    def _show_diagnosis(self, lines) -> None:
        self.app.push(TextScreen(self.app, "Hub diagnostics",
                                 list(lines or []), "Payloads / Hub / Diagnose"))


class HubEntryScreen(ListScreen):
    title = "Hub payload"
    breadcrumb = "Payloads / Hub / Detail"
    key_hints = (("up/down", "Move"), ("enter", "Select"), ("esc", "Back"))

    def __init__(self, app, entry: dict, catalog: dict):
        super().__init__(app)
        self.entry = entry
        self.catalog = catalog
        self.title = str(entry.get("name", entry.get("id", "Hub payload")))
        self.subtitle = (f"v{entry.get('version', '?')} · "
                         f"{entry.get('risk', '?')} · {scope_text(entry)}")
        self._build()

    def _build(self) -> None:
        entry = self.entry
        metas = hub.installed(self.app.paths)
        state = hub.state_for(entry, metas)
        action = ACTION_TEXT[state]
        meta = metas.get(str(entry.get("id", ""))) or {}
        installed_note = (f"installed v{meta.get('version', '?')} · "
                          f"offered v{entry.get('version', '?')} · "
                          f"{STATE_TEXT[state]}")
        preflight = hub.preflight(self.app.paths, entry)
        if preflight["requirements"]:
            missing = preflight["missing"]
            req_detail = (("missing: " + ", ".join(missing)) if missing
                          else "all requirements satisfied")
            req_status = "degraded" if missing else "verified"
        else:
            req_detail = "none declared"
            req_status = "available"
        items = [
            MenuItem(action, installed_note, status="available", icon="power",
                     meta={"active": entry.get("risk") == "active"}),
            MenuItem("Requirements", req_detail, status=req_status,
                     icon="shield"),
            MenuItem("Scopes", scope_text(entry), status="available",
                     icon="shield"),
            MenuItem("Changelog",
                     f"{len(hub.changelog_lines(entry))} line(s)"
                     if any(hub.changelog_lines(entry)) else "not provided",
                     status="available", icon="logs"),
            MenuItem("Files", f"{len(entry.get('files') or [])} signed files",
                     status="available", icon="logs"),
            MenuItem("Signature", "catalog verified with OpenSSL",
                     status="available", icon="shield"),
            MenuItem("Details", str(entry.get("description", "")),
                     status="available", icon="help"),
        ]
        if meta:
            items.append(MenuItem("Uninstall",
                                  f"remove installed v{meta.get('version', '?')}",
                                  status="available", icon="delete",
                                  meta={"active": True}))
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label in ACTION_TEXT.values():
            self._install()
        elif item.label == "Requirements":
            preflight = hub.preflight(self.app.paths, self.entry)
            lines = [f"# {self.entry.get('id', '?')} requirements", ""]
            if not preflight["requirements"]:
                lines.append("No extra tools or payloads declared.")
            for row in preflight["requirements"]:
                mark = "+" if row["ok"] else "!"
                lines.append(f"{mark} {row['kind']}: {row['name']} — "
                             f"{row['detail']}")
            lines += ["", "Missing requirements block installation",
                      "until the tool or payload is installed."]
            self.app.push(TextScreen(self.app, "Hub requirements", lines,
                                     "Payloads / Hub / Requirements"))
        elif item.label == "Changelog":
            lines = [(f"# {self.entry.get('name', '?')} "
                      f"v{self.entry.get('version', '?')} changelog"), ""]
            notes = hub.changelog_lines(self.entry)
            lines += notes if any(notes) else [
                "No changelog supplied for this version.",
                ("The signed catalog covers version and file hashes."),
            ]
            self.app.push(TextScreen(self.app, "Hub changelog", lines,
                                     "Payloads / Hub / Changelog"))
        elif item.label == "Uninstall":
            self._uninstall()
        elif item.label == "Scopes":
            self.app.push(TextScreen(self.app, "Hub scopes", [
                f"# {self.entry.get('id', '?')}",
                f"granted    {scope_text(self.entry)}",
                "",
                "radio  Wi-Fi and Bluetooth helpers",
                "net    HTTP, TCP and TLS helpers",
                "fs     confined payload data files",
                "",
                "A Hub payload that calls a helper outside",
                "its grant receives a ScopeError. Local",
                "payloads without scopes stay unrestricted.",
            ], "Payloads / Hub / Scopes"))
        elif item.label == "Files":
            lines = [f"# {self.entry.get('id', '?')} files", ""]
            for row in self.entry.get("files") or []:
                lines.append(f"{row.get('path', '?')}")
                lines.append(f"  {int(row.get('size') or 0)} bytes  "
                             f"{str(row.get('sha256', ''))[:16]}")
            lines += ["", "Every file is checked against the",
                      "signed SHA-256 before it is written."]
            self.app.push(TextScreen(self.app, "Hub files", lines,
                                     "Payloads / Hub / Files"))
        elif item.label == "Signature":
            self.app.push(TextScreen(self.app, "Hub signature", [
                "# verification",
                "catalog    signature valid",
                f"sha256     {self.catalog.get('_sha256', '?')}",
                f"source     {self.catalog.get('_url', '?')}",
                f"key        {hub.public_key_path()}",
                "",
                "openssl dgst -sha256 -verify",
                "  cinder/data/hub-signing.pem",
                "  -signature catalog.json.sig",
                "  catalog.json",
                "",
                "A tampered catalog or file is refused",
                "before anything is installed.",
            ], "Payloads / Hub / Signature"))
        elif item.label == "Details":
            entry = self.entry
            self.app.push(TextScreen(self.app, "Hub details", [
                f"# {entry.get('name', '?')}",
                f"id         {entry.get('id', '?')}",
                f"version    {entry.get('version', '?')}",
                f"risk       {entry.get('risk', '?')}",
                f"category   {entry.get('category', '-')}",
                f"scopes     {scope_text(entry)}",
                f"targets    {', '.join(entry.get('targets') or []) or '-'}",
                f"requires   {', '.join(entry.get('requires') or []) or '-'}",
                "",
                str(entry.get("description", "")),
            ], "Payloads / Hub / Details"))

    def _install(self) -> None:
        entry = self.entry
        state = hub.state_for(entry, hub.installed(self.app.paths))
        action = ACTION_TEXT[state]
        preflight = hub.preflight(self.app.paths, entry)
        if not preflight["ok"]:
            lines = ["This payload declares requirements that are not met:"]
            for row in preflight["requirements"]:
                if not row["ok"]:
                    lines.append(f"- {row['kind']} {row['name']}")
            lines += ["", "Install the missing tool or payload first."]
            self.app.confirm("Missing requirements", "\n".join(lines),
                             "Close", lambda: None, danger=True)
            return
        changelog = [line for line in hub.changelog_lines(entry) if line.strip()]
        notes = ("\n".join(changelog[:4]) + "\n\n") if changelog else ""
        body = (
            f"{action} {entry.get('name')} v{entry.get('version')} "
            f"from the signed Payload Hub?\n\n"
            f"Risk: {entry.get('risk')}\n"
            f"Scopes: {scope_text(entry)}\n"
            f"Files: {len(entry.get('files') or [])}\n"
            f"Requirements: {'satisfied' if preflight['requirements'] else 'none'}\n\n"
            + notes +
            "The catalog signature and every file SHA-256 are checked first. "
            "An existing install is replaced only after all checks pass."
        )
        self.app.confirm(f"{action} hub payload", body, action,
                         lambda: self._start_install(entry),
                         danger=entry.get("risk") == "active")

    def _uninstall(self) -> None:
        entry = self.entry
        meta = hub.installed(self.app.paths).get(str(entry.get("id", "")))
        if not meta:
            self.app.toast("not installed")
            return

        def do() -> None:
            def work(job):
                ok, message = hub.uninstall(self.app.paths,
                                            str(entry.get("id", "")))
                job.log(("+ " if ok else "! ") + message)
                job.progress(1.0, "done" if ok else "failed")
                return ok, message

            def done(result):
                ok, message = result if isinstance(result, tuple) else (
                    bool(result), str(result))
                self.app.log.event("payload", "hub-uninstall",
                                   id=entry.get("id"),
                                   version=entry.get("version"), ok=ok,
                                   detail=message)
                self.app.toast(str(message)[:64])
                self._build()
                self.app.invalidate()

            self.start(f"Uninstall {entry.get('id')}", work,
                       on_done=done, timeout=30)

        self.app.confirm(
            "Uninstall hub payload",
            f"Remove {entry.get('name')} (v{meta.get('version', '?')}) and "
            "revoke its scope grant?\n\nPayload data under the Cinder data "
            "directory is kept. You can reinstall it from the Hub later.",
            "Uninstall", do, danger=True)

    def _start_install(self, entry: dict) -> None:
        digest = str(self.catalog.get("_sha256", ""))

        def work(job):
            ok, message = hub.install(self.app.paths, entry, digest, job=job,
                                      catalog=self.catalog)
            return ok, message

        self.start(f"Install {entry.get('id')}", work,
                   on_done=self._installed, timeout=240)

    def _installed(self, result) -> None:
        ok, message = result if isinstance(result, tuple) else (False, "failed")
        self.app.log.event("payload", "hub-install", id=self.entry.get("id"),
                           version=self.entry.get("version"), ok=ok,
                           scopes=self.entry.get("scopes"),
                           detail=message)
        self.app.toast(message)
        if ok:
            self._build()
        self.app.invalidate()


_SIGNING_TEXT = [
    "# why trust the hub",
    "The Hub is a catalog hosted on GitHub.",
    "CINDER does not trust GitHub alone: it",
    "requires a detached OpenSSL signature from",
    "the CINDER Hub key for the whole catalog.",
    "",
    "The Hub needs working Wi-Fi/DNS and a",
    "correct system clock. Use 'Diagnose Hub'",
    "if the catalog does not load.",
    "",
    "# install sequence",
    "1. fetch catalog.json and its .sig",
    "2. verify RSA/SHA-256 signature",
    "3. read the signed version + scopes +",
    "   SHA-256 of every file",
    "4. download each file to staging",
    "5. compare size and SHA-256",
    "6. validate the manifest and scopes",
    "7. atomically replace the install",
    "",
    "# scopes",
    "radio  Wi-Fi and Bluetooth helpers",
    "net    HTTP, TCP and TLS helpers",
    "fs     confined payload data files",
    "",
    "Scope grants come from the signed",
    "catalog, not from the payload manifest,",
    "so a payload cannot widen its own access.",
]

_CONTRIBUTE_TEXT = [
    "# add to the hub",
    "Anyone can propose a payload.",
    "",
    "1. fork sinXne0/",
    "   cinder-field-console on GitHub",
    "2. add payloads/<id>/ with a",
    "   manifest.json and entry script",
    "3. run",
    "   python3 tools/hub_catalog.py",
    "   --check payloads/<id>",
    "4. open a pull request",
    "",
    "CI validates every manifest. A",
    "maintainer reviews the code, then",
    "rebuilds and signs catalog.json",
    "with the offline Hub key.",
    "",
    "Read CONTRIBUTING.md for the",
    "manifest fields, scopes and the",
    "review checklist. Do not include",
    "a catalog signature in your PR.",
]
