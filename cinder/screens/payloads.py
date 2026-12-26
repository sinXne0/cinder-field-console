"""Payload browser, inspector, editor and run controller."""

from __future__ import annotations

import json

from ..hardware import badusb
from ..payloads.runner import PayloadRunner
from ..payloads.store import Payload, PayloadStore, find_tool
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .dialogs import EditorScreen, OutputScreen


GROUPS = [
    ("wireless", "Wireless", "wifi", {"wifi", "wireless", "bluetooth"}),
    ("recon", "Recon / OSINT", "net", {"recon", "osint"}),
    ("network", "Network", "net", {"network"}),
    ("iot", "IoT / Devices", "usb", {"iot"}),
    ("hardware", "Hardware", "gpio", {"gpio", "ir", "usb"}),
    ("system", "System / Diagnostics", "shield", {"system", "diagnostics"}),
    ("custom", "Custom", "code", {"custom", ""}),
    ("other", "Other", "code", set()),
]


def group_for(category: str) -> tuple[str, str, str]:
    category = (category or "").strip().lower()
    for key, title, icon, members in GROUPS:
        if key == "other" or category in members:
            return key, title, icon
    return "other", "Other", "code"


def payload_item(payload: Payload, sim: bool = False) -> MenuItem:
    missing = missing_requirements(payload, sim)
    status = "available"
    reason = ""
    detail = f"{payload.risk} v{payload.version}"
    if payload.manifest_error:
        status, reason = "error", "bad manifest"
    elif payload.error:
        status, reason = "error", payload.error
    elif missing:
        status, reason = "unavailable", "missing " + ",".join(missing)
    return MenuItem(
        payload.name, detail if not missing else reason,
        status=status, icon="code", data=payload,
        enabled=not payload.manifest_error and not payload.error,
        reason=reason,
    )


def missing_requirements(payload: Payload, sim: bool = False) -> list[str]:
    if sim:
        # The simulator has no target tools installed; requirement checks are
        # a target-image concern and would otherwise hide every demo payload.
        return []
    missing = []
    for name in payload.requires:
        if find_tool(name) is None:
            missing.append(name)
    return missing


class PayloadsScreen(ListScreen):
    title = "Python Payloads"
    breadcrumb = "Payloads"
    subtitle = "Grouped by workflow: wireless, recon, network, IoT and system."

    def __init__(self, app):
        super().__init__(app)
        self.store = PayloadStore(app.paths)
        self.payloads: list[Payload] = []

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        self.payloads = self.store.scan()
        scripts = badusb.script_files(self.app.paths)
        grouped: dict[str, list[Payload]] = {}
        for payload in self.payloads:
            key, _title, _icon = group_for(payload.category)
            grouped.setdefault(key, []).append(payload)
        items = [
            MenuItem("Payload Hub", "signed catalog · versions + scopes",
                     status="available", icon="net", data={"hub": True}),
            MenuItem("BadUSB / Ducky scripts", f"{len(scripts)} scripts",
                     status="available", icon="usb", data={"badusb": True}),
        ]
        for key, title, icon, _members in GROUPS:
            rows = grouped.get(key)
            if not rows:
                continue
            active = sum(1 for payload in rows if payload.risk == "active")
            detail = f"{len(rows)} payloads"
            if active:
                detail = f"{len(rows)} ({active} active)"
            items.append(MenuItem(title, detail, status="available", icon=icon,
                                  data={"group": key, "title": title, "payloads": rows}))
        self.set_items(items, keep=True)

    def hints(self):
        return [("up/down", "Move"), ("enter", "Open"), ("n", "New"), ("i", "Import"), ("r", "Reload")]

    def on_key(self, event) -> bool:
        if event.key == "n" and not event.ctrl:
            self.app.prompt("New payload", "Display name", "", self._create)
            return True
        if event.key == "i":
            self.app.prompt("Import payload", "Folder or .zip path", "", self._import)
            return True
        return super().on_key(event)

    def _create(self, name: str) -> None:
        payload, slug = self.store.create(name)
        if payload is None:
            self.app.toast(slug)
            return
        self.app.log.event("payload", "created", id=slug)
        self.app.toast(f"created {slug}")
        self.refresh()
        self.app.push(PayloadDetailScreen(self.app, self.store, payload, edit=True))

    def _import(self, path: str) -> None:
        ok, message = self.store.import_path(path)
        self.app.log.event("payload", "import", path=path, ok=ok, detail=message)
        self.app.toast(message)
        self.refresh()

    def on_activate(self, item: MenuItem) -> None:
        if isinstance(item.data, dict) and item.data.get("hub"):
            from .payload_hub import PayloadHubScreen
            self.app.push(PayloadHubScreen(self.app))
            return
        if isinstance(item.data, dict) and item.data.get("badusb"):
            from .badusb import BadUSBScreen
            self.app.push(BadUSBScreen(self.app))
            return
        if isinstance(item.data, dict) and item.data.get("group"):
            self.app.push(PayloadGroupScreen(
                self.app, self.store, item.data["title"], item.data["payloads"]))
            return
        self.app.push(PayloadDetailScreen(self.app, self.store, item.data))


class PayloadGroupScreen(ListScreen):
    """One payload category, keeping the top level short."""

    key_hints = (("up/down", "Move"), ("enter", "Open"), ("esc", "Back"))

    def __init__(self, app, store: PayloadStore, title: str, rows: list[Payload]):
        super().__init__(app)
        self.store = store
        self.title = title
        self.breadcrumb = f"Payloads / {title}"
        self.subtitle = f"{len(rows)} payloads in this group."
        self.rows = rows
        self.set_items([payload_item(p, app.sim) for p in rows], keep=False)

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        names = {p.id for p in self.rows}
        current = {p.id: p for p in self.store.scan() if p.id in names}
        rows = [current.get(p.id, p) for p in self.rows]
        self.rows = [p for p in rows if p.id in current]
        self.subtitle = f"{len(self.rows)} payloads in this group."
        self.set_items([payload_item(p, self.app.sim) for p in self.rows],
                       keep=True)
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        self.app.push(PayloadDetailScreen(self.app, self.store, item.data))


class PayloadDetailScreen(ListScreen):
    breadcrumb = "Payloads / Detail"
    key_hints = (("up/down", "Move"), ("enter", "Run"), ("esc", "Back"))

    def __init__(self, app, store: PayloadStore, payload: Payload, edit: bool = False,
                 target: dict | None = None):
        super().__init__(app)
        self.store = store
        self.payload = payload
        self.target = target or {}
        self.title = payload.name
        if self.target:
            label = self.target.get("ssid") or self.target.get("bssid") or "target"
            self.subtitle = f"{payload.description[:52]} / {label}"[:78]
        else:
            self.subtitle = payload.description[:78]
        if edit:
            self._after_enter = True
        else:
            self._after_enter = False
        self._build()

    def on_enter(self) -> None:
        if self._after_enter:
            self._after_enter = False
            self._edit_source()

    def _build(self) -> None:
        p = self.payload
        missing = missing_requirements(p, self.app.sim)
        builtin = p.builtin
        run_enabled = p.valid and not missing
        run_reason = ""
        if p.manifest_error:
            run_reason = p.manifest_error
        elif p.error:
            run_reason = p.error
        elif missing:
            run_reason = "missing " + ",".join(missing)
        entry_ok = p.entry_file() is not None
        items = [
            MenuItem("Run", "confirmed" if p.risk == "active" else "passive",
                     status="available" if run_enabled else "unavailable",
                     enabled=run_enabled, reason=run_reason, icon="power"),
            MenuItem("Dry run", "no active helpers",
                     status="available" if run_enabled else "unavailable",
                     enabled=run_enabled, reason=run_reason, icon="shield"),
            MenuItem("Inspect", "manifest + source",
                     status="available" if entry_ok else "unavailable",
                     enabled=entry_ok, reason="entry path is invalid", icon="logs"),
            MenuItem("Edit source", "main.py" if not builtin else "built-in",
                     status="available" if not builtin and entry_ok else "unavailable",
                     enabled=not builtin and entry_ok,
                     reason=("built-in payloads are read-only" if builtin
                             else "entry path is invalid"), icon="code"),
            MenuItem("Edit manifest", "manifest.json" if not builtin else "built-in",
                     status="available" if not builtin else "unavailable",
                     enabled=not builtin, reason="built-in payloads are read-only", icon="settings"),
            MenuItem("Delete", "local payload" if not builtin else "built-in",
                     status="available" if not builtin else "unavailable",
                     enabled=not builtin, reason="built-in payloads cannot be deleted", icon="delete"),
        ]
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Run":
            self._start_run(dry_run=False)
        elif item.label == "Dry run":
            self._start_run(dry_run=True)
        elif item.label == "Inspect":
            self._inspect()
        elif item.label == "Edit source":
            self._edit_source()
        elif item.label == "Edit manifest":
            self._edit_manifest()
        elif item.label == "Delete":
            self._delete()

    # ------------------------------------------------------------------
    def _start_run(self, dry_run: bool) -> None:
        p = self.payload
        args = self._arg_defaults()
        if p.args:
            self._prompt_arg(0, {}, lambda values: self._launch(dry_run, values))
        else:
            self._launch(dry_run, args)

    def _arg_defs(self) -> list[dict]:
        return [arg for arg in (self.payload.args or [])
                if isinstance(arg, dict)
                and isinstance(arg.get("name"), str)
                and arg.get("name").strip()]

    def _arg_defaults(self) -> dict:
        out = {}
        for arg in self._arg_defs():
            out[str(arg["name"])] = str(arg.get("default", "") or "")
        return out

    @staticmethod
    def _secret_arg(name: str, label: str) -> bool:
        text = f"{name} {label}".lower()
        return any(token in text for token in (
            "pass", "secret", "token", "key", "cred", "auth"))

    def _prompt_arg(self, index: int, values: dict, done) -> None:
        args = self._arg_defs()
        if index >= len(args):
            done(values)
            return
        arg = args[index] if isinstance(args[index], dict) else {}
        name = str(arg.get("name", f"arg{index}"))
        label = str(arg.get("label", name))
        secret = self._secret_arg(name, label)
        self.app.prompt(
            f"Argument {index + 1}/{len(args)}", label,
            "" if secret else str(arg.get("default", "") or ""),
            lambda text: self._prompt_arg(
                index + 1, {**values, name: text}, done),
            secret=secret,
            max_len=256)

    @staticmethod
    def _target_from_value(name: str, value: str) -> str:
        from urllib.parse import urlparse
        value = str(value or "").strip()
        if not value:
            return ""
        if name in ("url", "query") or "://" in value:
            if "://" in value:
                host = urlparse(value).hostname or ""
            elif name == "url":
                host = urlparse("//" + value).hostname or ""
            else:
                host = ""
            return host
        if value.count(":") == 1:
            head, tail = value.rsplit(":", 1)
            if tail.isdigit() and head:
                return head.strip("[]")
        return value.strip("[]")

    def _scope_target(self, values: dict) -> str:
        names: list[str] = []
        explicit = getattr(self.payload.manifest, "get", lambda *_: None)(
            "target_arg")
        if isinstance(explicit, str) and explicit.strip():
            names.append(explicit.strip())
        names += ["host", "target", "address", "url", "bssid", "client",
                  "ip", "listener_ip", "query", "cidr"]
        for name in names:
            if name not in values:
                continue
            target = self._target_from_value(name, str(values.get(name) or ""))
            if target:
                # A bare CIDR prefix such as "24" is not a target by itself.
                if name == "cidr" and target.isdigit():
                    continue
                return target
        for key in ("bssid", "ip", "host", "address"):
            value = str(self.target.get(key) or "").strip()
            if value:
                return value
        return ""

    def _launch(self, dry_run: bool, values: dict) -> None:
        payload = self.payload
        if payload.risk == "active" and not dry_run:
            target = self._scope_target(values)
            purpose = f"Run active payload '{payload.name}'."
            if target:
                purpose += f" It may contact {target}."
            if self.target:
                label = (self.target.get("ssid") or self.target.get("bssid")
                         or "selected target")
                purpose += f" Target context: {label}."
            if not target:
                reason = ("active payload has no target argument or selected "
                          "target that the scope check can verify")
                self.app.log.event("scope", "check", target="-",
                                   allowed=False, reason=reason)
                self.app.confirm(
                    "Blocked by scope",
                    f"{purpose}\n\n{reason}.\n\nRun it from a scanned "
                    "target or supply host/target/bssid/url before running.",
                    "Close", lambda: None, danger=True)
                return
            self.app.require_active(target, purpose,
                                    lambda: self._execute(dry_run, values))
            return
        self._execute(dry_run, values)

    def _execute(self, dry_run: bool, values: dict) -> None:
        runner = PayloadRunner(self.app.paths, self.app.settings)
        payload = self.payload

        def work(job):
            self.app.log.event("payload", "run", id=payload.id, dry_run=dry_run,
                               active=payload.risk == "active",
                               args=sorted(str(key) for key in values),
                               target=self.target.get("bssid")
                               if self.target else None)
            code = runner.run(payload, job, dry_run=dry_run,
                              allow_active=(payload.risk == "active" and not dry_run),
                              args=values, target=self.target)
            self.app.log.event("payload", "exit", id=payload.id, code=code)
            return code

        screen = OutputScreen(self.app, f"Run: {payload.name}", "Payloads / Run")
        self.app.push(screen)
        screen.running = True
        screen.job = self.app.start_job(payload.id, work, timeout=payload.timeout + 10)
        if payload.risk == "active" and not dry_run:
            self.app.toast("active payload running")

    def _inspect(self) -> None:
        p = self.payload
        lines = ["# manifest", json.dumps(p.manifest, indent=2)]
        lines += ["", "# source"]
        entry = p.entry_file()
        if entry is None:
            lines.append("!entry path escapes the payload folder")
        else:
            try:
                source = entry.read_text(encoding="utf-8")
                lines += source.splitlines()
            except OSError as exc:
                lines.append("!" + str(exc))
        lines += ["", "# requirements"] + (p.requires or ["none"])
        lines += ["", f"path {p.path}"]
        self.app.push(TextScreen(self.app, f"Inspect: {p.name}", lines, "Payloads / Inspect"))

    def _edit_source(self) -> None:
        p = self.payload
        entry = p.entry_file()
        if entry is None:
            self.app.toast("entry path is invalid")
            return
        try:
            text = entry.read_text(encoding="utf-8")
        except OSError as exc:
            self.app.toast(str(exc))
            return

        def save(value: str) -> bool:
            if self.store.save_source(p, value):
                self.app.log.event("payload", "edit-source", id=p.id)
                return True
            self.app.toast("Could not save source")
            return False

        self.app.push(EditorScreen(self.app, f"Edit {p.id}/main.py", text, save,
                                   "Payloads / Edit", note="Ctrl+S saves"))

    def _edit_manifest(self) -> None:
        p = self.payload
        text = json.dumps(p.manifest, indent=2)

        def save(value: str) -> bool:
            try:
                data = json.loads(value)
            except ValueError as exc:
                self.app.toast(f"JSON error: {exc}")
                return False
            ok, message = self.store.save_manifest(p, data)
            self.app.toast(message)
            if ok:
                self.app.log.event("payload", "edit-manifest", id=p.id)
                refreshed = self.store.scan()
                for candidate in refreshed:
                    if candidate.id == p.id:
                        self.payload = candidate
                        break
                self._build()
                return True
            return False

        self.app.push(EditorScreen(self.app, f"Edit {p.id}/manifest.json", text, save,
                                   "Payloads / Manifest", note="Ctrl+S saves"))

    def _delete(self) -> None:
        p = self.payload
        self.app.confirm("Delete payload", f"Delete {p.name} and its files?", "Delete",
                         lambda: self._do_delete(p), danger=True, confirm_key=p.id)

    def _do_delete(self, p: Payload) -> None:
        ok, message = self.store.delete(p)
        self.app.log.event("payload", "delete", id=p.id, ok=ok, detail=message)
        self.app.toast(message)
        if ok:
            self.app.back()
