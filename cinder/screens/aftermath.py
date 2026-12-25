"""AFTERMATH: authenticated web surface cockpit with live node map."""

from __future__ import annotations

import json
import math
from pathlib import Path

from .. import theme
from ..hardware import aftermath, onslaught
from ..ui.canvas import Canvas
from ..ui.widgets import draw_bottom_bar, draw_top_bar, progress
from .base import Screen, TextScreen

_CYAN = (74, 220, 255)
_BLUE = (92, 156, 255)
_VIOLET = (176, 124, 255)
_EMBER = (255, 124, 58)
_HIGH_RISK = ("admin area", "delete action", "password", "password form",
              "shell", "secret", "execution", "database", "configuration")


def _blend(left, right, amount: float):
    amount = max(0.0, min(1.0, amount))
    return tuple(int(a + (b - a) * amount) for a, b in zip(left, right))


def _risk_colour(flags) -> tuple:
    text = " ".join(str(flag).lower() for flag in (flags or []))
    if any(token in text for token in _HIGH_RISK):
        return theme.RED
    return theme.AMBER


def _fit_words() -> list[str]:
    return [
        "# AFTERMATH",
        "Authenticated web surface mapper for",
        "authorized testing.",
        "",
        "## How it works",
        "AFTERMATH logs in once using the target's",
        "HTML login form, keeps the session cookie",
        "in memory, then follows same-host links with",
        "read-only GET requests.",
        "",
        "Every page is recorded with its status, title,",
        "forms, links and risk hints. Forms are listed",
        "but never submitted. Logout links, static",
        "assets and external hosts are skipped.",
        "",
        "## API surface",
        "Script bundles are fetched once for",
        "quoted endpoint paths (GET only).",
        "OpenAPI/Swagger documents and GET",
        "GraphQL introspection are parsed too.",
        "Press A to open the API surface view.",
        "",
        "## Setup",
        "T  target login URL",
        "U  username",
        "P  password (kept in memory only)",
        "L  load the latest ONSLAUGHT breach",
        "M  page cap (1-200, default 80)",
        "",
        "The password is never written to the sitemap",
        "or session log. Setup saves only target,",
        "username and page cap in cache/aftermath.json",
        "with mode 0600.",
        "",
        "## Launch",
        "X  start mapping, or ask to stop while running",
        "Cinder checks scope and asks for one explicit",
        "Map confirmation before the login request.",
        "",
        "The sitemap is saved to:",
        "loot/aftermath/sitemap-YYYYMMDD-HHMMSS.json",
        "Directory mode 0700, file mode 0600.",
        "",
        "## Dashboard",
        "The left panel is a live node map: root target",
        "at the centre, discovered pages on rings, risky",
        "nodes pulsing amber/red. The right panels show",
        "the current page stream and the risk ledger.",
        "",
        "## Limits",
        "JavaScript-rendered pages, single-page apps and",
        "pages behind additional prompts may not expose",
        "links as HTML. Redirects leaving the target host",
        "are not followed. Only the first 200 pages can",
        "be mapped; depth is capped at 4. Forms and",
        "destructive actions are never executed.",
    ]


class AftermathScreen(Screen):
    title = "Aftermath"
    breadcrumb = "Net / Aftermath"
    arrow_aliases = False
    refresh_interval = 0.1

    def __init__(self, app, target: str = "", username: str = "",
                 password: str = ""):
        super().__init__(app)
        self.config = aftermath.load_config(app.paths)
        self._password = str(password or "")
        explicit = bool(target or username or password)
        if target:
            self.config["target"] = str(target).strip()
        if username:
            self.config["username"] = str(username).strip()
        if not explicit or not self._password:
            breach = aftermath.latest_breach(app.paths)
            if breach is not None:
                same_target = (not self.config.get("target")
                               or self.config.get("target") == breach["target"])
                if not self.config.get("target"):
                    self.config["target"] = breach["target"]
                if not self.config.get("username"):
                    self.config["username"] = breach["username"]
                if not self._password and same_target:
                    self._password = breach["password"]
        self.session = getattr(app, "aftermath_session", None)
        self._last = 0.0
        self._now = 0.0
        self._last_pages = -1

    # -- config ----------------------------------------------------------
    def _save(self) -> None:
        aftermath.save_config(self.app.paths, self.config)
        session = getattr(self.app, "aftermath_session", None)
        if session is not None and not session.running:
            self.app.aftermath_session = None
            self.session = None
            self._last_pages = -1

    def on_enter(self) -> None:
        self._last = 0.0
        self.session = getattr(self.app, "aftermath_session", None)

    def on_removed(self) -> None:
        session = getattr(self.app, "aftermath_session", None)
        if session is not None and session.running:
            session.stop()

    # -- input -----------------------------------------------------------
    def hints(self):
        session = self.session
        if session is not None and session.running:
            return [("x", "Stop"), ("a", "API"), ("esc", "Abort")]
        return [("x", "Map"), ("t", "Target"), ("p", "Pass"), ("a", "API"),
                ("esc", "Back")]

    def on_key(self, event) -> bool:
        key = event.key
        session = self.session
        running = bool(session is not None and session.running)
        if key == "esc":
            if running:
                self.app.confirm(
                    "Abort aftermath",
                    "A mapping session is running. Stop it and leave?",
                    "Abort", self._abort_and_back, danger=True)
            else:
                self.app.back()
            return True
        if key in ("x", "enter", "space", "kpenter"):
            if running:
                self.app.confirm(
                    "Stop aftermath", "Stop the mapping session now?", "Stop",
                    self._stop, danger=True)
            else:
                self._launch()
            return True
        if key == "t":
            self.app.prompt(
                "Aftermath target", "Login URL (http/https)",
                self.config.get("target", ""), self._set_target, max_len=500)
            return True
        if key == "u":
            self.app.prompt(
                "Aftermath user", "Account username",
                self.config.get("username", ""), self._set_username,
                max_len=120)
            return True
        if key == "p":
            self.app.prompt(
                "Aftermath password", "Password (memory only)", "",
                self._set_password, secret=True, max_len=200)
            return True
        if key == "l":
            self._load_latest()
            return True
        if key == "m":
            self.app.prompt(
                "Page cap", "Maximum pages (1-200)",
                str(self.config.get("max_pages", aftermath.MAX_PAGES)),
                self._set_max_pages, max_len=4)
            return True
        if key == "a":
            self._show_api()
            return True
        if key in ("?", "h", "help"):
            self.app.push(TextScreen(self.app, "Aftermath help",
                                     _fit_words(), "Aftermath / Help"))
            return True
        return False

    def _api_payload(self, status: dict) -> dict:
        api = {
            "endpoints": list(status.get("api_endpoints") or []),
            "openapi": list(status.get("openapi") or []),
            "graphql": list(status.get("graphql") or []),
            "js_files": list(status.get("js_files") or []),
        }
        if any(api.values()):
            return api
        candidates = []
        result = str(status.get("result_path") or "")
        if result:
            candidates.append(result)
        try:
            folder = aftermath.result_dir(self.app.paths)
            candidates += [str(path) for path in sorted(
                folder.glob("sitemap-*.json"),
                key=lambda path: (path.stat().st_mtime, path.name),
                reverse=True)[:3]]
        except OSError:
            pass
        for candidate in candidates:
            try:
                data = json.loads(Path(candidate).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            raw = data.get("api") if isinstance(data, dict) else None
            if not isinstance(raw, dict):
                continue
            return {
                "endpoints": list(raw.get("endpoints") or []),
                "openapi": list(raw.get("openapi") or []),
                "graphql": list(raw.get("graphql") or []),
                "js_files": list(raw.get("js_files") or []),
            }
        return api

    def _show_api(self) -> None:
        status = self._status()
        api = self._api_payload(status)
        endpoints = api["endpoints"]
        docs = api["openapi"]
        graphql = api["graphql"]
        scripts = api["js_files"]
        lines = [
            "# API surface",
            f"endpoints : {len(endpoints)}",
            f"openapi   : {len(docs)}",
            f"graphql   : {len(graphql)}",
            f"js bundles: {len(scripts)}",
            "",
        ]
        if endpoints:
            lines.append("# endpoints")
            for row in endpoints[:120]:
                kind = row.get("kind") or "endpoint"
                path = row.get("path") or ""
                lines.append(f"[{kind:<9}] {path}")
            if len(endpoints) > 120:
                lines.append(f"... {len(endpoints) - 120} more")
            lines.append("")
        if docs:
            lines.append("# openapi / swagger")
            for doc in docs:
                label = doc.get("title") or "document"
                version = doc.get("version") or "?"
                lines.append(f"{label} ({version})")
                lines.append(f"  {doc.get('url') or '?'}")
                for row in (doc.get("paths") or [])[:40]:
                    methods = "/".join(row.get("methods") or []) or "ANY"
                    lines.append(f"  {methods:<18} {row.get('path')}")
                lines.append("")
        if graphql:
            lines.append("# graphql")
            for server in graphql:
                lines.append(str(server.get("url") or "?"))
                query_type = server.get("query_type") or "Query"
                mutation_type = server.get("mutation_type") or "Mutation"
                queries = server.get("queries") or []
                mutations = server.get("mutations") or []
                lines.append(f"  {query_type}: "
                             + (", ".join(queries[:12]) or "(no fields)"))
                if mutations:
                    lines.append(f"  {mutation_type}: "
                                 + ", ".join(mutations[:12]))
                if server.get("errors"):
                    lines.append("  errors: "
                                 + "; ".join(server["errors"][:2]))
                if server.get("type_count"):
                    lines.append(f"  schema types: {server['type_count']}")
                lines.append("")
        if scripts:
            lines.append("# js bundles")
            lines += [f"  {url}" for url in scripts[:20]]
            lines.append("")
        if not (endpoints or docs or graphql):
            lines += [
                "No API data captured yet.",
                "",
                "Run X to map the target. AFTERMATH records:",
                "- quoted endpoint paths from JS bundles",
                "- OpenAPI/Swagger path tables",
                "- GraphQL endpoints (GET introspection probe)",
                "- API-like form actions",
                "",
                "All discovery is read-only GET; forms are",
                "never submitted and the password is not",
                "written to the sitemap or logs.",
            ]
        self.app.push(TextScreen(self.app, "API surface", lines,
                                 "Aftermath / API Surface"))

    def _set_target(self, text: str) -> None:
        value = text.strip()
        if value:
            try:
                value = onslaught.normalize_target(value)
            except onslaught.OnslaughtError as exc:
                self.app.toast(str(exc)[:60])
                return
        if value != self.config.get("target", ""):
            self._password = ""
        self.config["target"] = value
        self._save()
        self.app.toast("target set" if value else "target cleared")
        self.app.invalidate()

    def _set_username(self, text: str) -> None:
        value = text.strip()
        if not value:
            self.app.toast("enter a username")
            return
        self.config["username"] = value
        self._save()
        self.app.toast("username set")
        self.app.invalidate()

    def _set_password(self, text: str) -> None:
        self._password = str(text or "")
        self.app.toast("password set" if self._password else "password cleared")
        self.app.invalidate()

    def _set_max_pages(self, text: str) -> None:
        try:
            value = int(str(text).strip())
        except ValueError:
            self.app.toast("enter a number 1-200")
            return
        value = max(1, min(aftermath.HARD_MAX_PAGES, value))
        self.config["max_pages"] = value
        self._save()
        self.app.toast(f"page cap {value}")
        self.app.invalidate()

    def _load_latest(self) -> None:
        breach = aftermath.latest_breach(self.app.paths)
        if breach is None:
            self.app.toast("no onslaught breach found")
            return
        self.config["target"] = breach["target"]
        self.config["username"] = breach["username"]
        self._password = breach["password"]
        self._save()
        self.app.toast("loaded latest breach")
        self.app.invalidate()

    def _launch(self) -> None:
        try:
            target = onslaught.normalize_target(self.config.get("target", ""))
        except onslaught.OnslaughtError as exc:
            self.app.toast(str(exc)[:60])
            return
        username = str(self.config.get("username") or "").strip()
        if not username:
            self.app.toast("set a username with u")
            return
        if not self._password:
            self.app.toast("set a password with p or load a breach")
            return
        host = onslaught.target_host(target)
        pages = int(self.config.get("max_pages", aftermath.MAX_PAGES))
        body = (
            f"Map the authenticated area of {target} as {username}?\n\n"
            "AFTERMATH logs in once with this credential, then follows "
            f"same-host links with read-only GET requests (cap {pages} pages, "
            f"depth {aftermath.MAX_DEPTH}).\n\n"
            "Forms and links are recorded but never submitted; logout links, "
            "static assets and external hosts are skipped. The sitemap is "
            "saved locally under loot/aftermath.\n\n"
            "Only run this against systems you are authorized to test.")
        self.app.require_active(host, body, self._start, confirm_label="Map")

    def _start(self) -> None:
        session = aftermath.AftermathSession(
            self.app.paths,
            target=self.config.get("target", ""),
            username=self.config.get("username", ""),
            password=self._password,
            max_pages=int(self.config.get("max_pages", aftermath.MAX_PAGES)),
            log=self.app.log)
        ok, message = session.start()
        if not ok:
            self.app.toast(str(message)[:64])
            return
        self.app.aftermath_session = session
        self.session = session
        self._last_pages = -1
        self.app.toast(message[:64])
        self.app.invalidate()

    def _stop(self) -> None:
        if self.session is not None:
            self.session.stop()
        self.app.toast("aborting map…")
        self.app.invalidate()

    def _abort_and_back(self) -> None:
        if self.session is not None:
            self.session.stop()
        self.app.back()

    # -- animation -------------------------------------------------------
    def on_tick(self, now: float) -> bool:
        if now - self._last < 0.1:
            return False
        self._last = now
        self._now = now
        status = (self.session.snapshot() if self.session is not None
                  else aftermath.idle_status())
        pages = int(status.get("pages") or 0)
        if pages != self._last_pages:
            self._last_pages = pages
        return True

    # -- status helpers --------------------------------------------------
    def _status(self) -> dict:
        if self.session is not None:
            status = self.session.snapshot()
        else:
            status = aftermath.idle_status()
            target = self.config.get("target", "")
            if target:
                status.update({
                    "target": target,
                    "target_host": onslaught.target_host(target),
                    "username": self.config.get("username", ""),
                    "max_pages": int(self.config.get("max_pages",
                                                      aftermath.MAX_PAGES)),
                })
        status["password_set"] = bool(self._password)
        return status

    def _state_style(self, status: dict) -> tuple[str, tuple]:
        state = str(status.get("state") or "idle")
        running = bool(status.get("running"))
        stage = str(status.get("stage") or "")
        risky = int(status.get("risky") or 0)
        if running:
            if stage == "aborting":
                return "ABORTING", theme.AMBER
            if stage == "authenticating":
                return "AUTH", _VIOLET
            blink = int(self._now * 5) % 2 == 0
            return ("MAPPING" if blink else "CRAWLING",
                    _CYAN if blink else _VIOLET)
        if state == "done":
            if risky:
                return "PIVOT READY", theme.ACID
            return "MAPPED", _CYAN
        if state == "failed":
            return "FAULT", theme.RED
        if state == "cancelled":
            return "ABORTED", theme.AMBER
        if (status.get("target") and status.get("username")
                and status.get("password_set")):
            return "ARMED", theme.ACCENT
        return "IDLE", theme.TEXT_FAINT

    def _accent(self, status: dict) -> tuple:
        state = str(status.get("state") or "idle")
        running = bool(status.get("running"))
        stage = str(status.get("stage") or "")
        if running:
            if stage == "aborting":
                return theme.AMBER
            if stage != "mapping":
                return _VIOLET
            return _CYAN if int(self._now * 5) % 2 == 0 else _VIOLET
        if state == "done":
            return theme.ACID if int(status.get("risky") or 0) else _CYAN
        if state == "failed":
            return theme.RED
        if state == "cancelled":
            return theme.AMBER
        if status.get("target"):
            return theme.ACCENT
        return theme.TEXT_FAINT

    def _pill(self, c: Canvas, right: int, y: int, text: str, fill) -> int:
        width = c.text_width(text, 8, True) + 14
        x = right - width
        c.draw.rounded_rectangle((x, y, right, y + 13), radius=6, fill=fill)
        c.text((x + width // 2, y + 7), text, 8, theme.BLACK, bold=True,
               anchor="mm")
        return x

    @staticmethod
    def _corners(c: Canvas, box, colour, arm: int = 6) -> None:
        x0, y0, x1, y1 = box
        for px, py, sx, sy in ((x0 + 1, y0 + 1, 1, 1),
                               (x1 - 1, y0 + 1, -1, 1),
                               (x0 + 1, y1 - 1, 1, -1),
                               (x1 - 1, y1 - 1, -1, -1)):
            c.line((px, py, px + sx * arm, py), fill=colour, width=1)
            c.line((px, py, px, py + sy * arm), fill=colour, width=1)

    def _plate_text(self, c: Canvas, x: int, y: int, text: str, size: int,
                    colour, max_w: int, right: int, *, bold: bool = False,
                    mono: bool = False, height: int | None = None,
                    outline=(18, 24, 40), pad: int = 4) -> str:
        fitted = c.fit(str(text), max_w, size, bold, mono=mono)
        width = c.text_width(fitted, size, bold, mono)
        bottom = y + (height if height is not None else size + 1)
        c.rect((x - pad, y - 1, min(right, x + width + pad), bottom),
               fill=(8, 10, 18), outline=outline)
        c.text((x, y), fitted, size, colour, bold=bold, mono=mono)
        return fitted

    # -- panels ----------------------------------------------------------
    def _draw_header(self, c: Canvas, status: dict) -> None:
        label, colour = self._state_style(status)
        x0, x1 = theme.PAD, theme.WIDTH - theme.PAD
        y = 20
        c.text((x0 + 1, y + 1), "AFTERMATH", 11, (46, 26, 82), bold=True)
        c.text((x0, y), "AFTERMATH", 11, _VIOLET, bold=True)
        title_w = c.text_width("AFTERMATH", 11, True)
        c.text((x0 + title_w + 7, y + 2), "// AUTH SURFACE", 7,
               theme.TEXT_DIM, bold=True)
        self._pill(c, x1, y, label, colour)
        target = str(status.get("target") or "")
        host = onslaught.target_host(target) if target else ""
        username = str(status.get("username") or "") or "-"
        if len(username) > 18:
            username = username[:17] + "…"
        pages = int(status.get("max_pages") or aftermath.MAX_PAGES)
        secret = "PW set" if status.get("password_set") else "PW missing"
        line = f"TARGET {host or 'not set'} · USER {username} · CAP {pages} · {secret}"
        missing = not host or not status.get("password_set")
        c.text((x0, 34), c.fit(line, x1 - x0, 7, mono=True), 7,
               theme.AMBER if missing else theme.TEXT_FAINT, mono=True)
        c.line((x0, 43, x1, 43), fill=theme.LINE_SOFT)

    def _layout_nodes(self, nodes, cx: int, cy: int):
        positions = []
        slots: dict[int, int] = {}
        for index, node in enumerate(nodes[:36]):
            depth = int(node.get("depth") or 1)
            if index == 0:
                positions.append((cx, cy))
                continue
            slot = slots.get(depth, 0)
            slots[depth] = slot + 1
            if depth <= 1:
                angle = math.radians(-90.0 + slot * 60.0)
                radius = 19.0
            else:
                angle = math.radians(
                    -90.0 + (slot * 137.5 + depth * 31.0) % 360.0)
                radius = 34.0 if depth == 2 else 37.0
            positions.append((int(round(cx + math.cos(angle) * radius)),
                              int(round(cy + math.sin(angle) * radius))))
        return positions

    def _map_label(self, status: dict) -> tuple[str, tuple]:
        state = str(status.get("state") or "idle")
        running = bool(status.get("running"))
        stage = str(status.get("stage") or "")
        if running:
            if stage == "aborting":
                return "ABORTING", theme.AMBER
            if stage == "authenticating":
                return "AUTHENTICATING", _VIOLET
            return "MAPPING SURFACE", _CYAN
        if state == "done":
            if int(status.get("risky") or 0):
                return "PIVOT READY", theme.ACID
            return "SURFACE MAPPED", _CYAN
        if state == "failed":
            return "MAP FAULT", theme.RED
        if state == "cancelled":
            return "ABORTED", theme.AMBER
        if status.get("target"):
            return "READY", theme.ACCENT
        return "UNARMED", theme.TEXT_DIM

    def _draw_map(self, c: Canvas, box, status: dict) -> None:
        x0, y0, x1, y1 = box
        c.draw.rounded_rectangle((x0, y0, x1, y1), radius=6,
                                 fill=(7, 10, 17), outline=theme.LINE_SOFT)
        accent = self._accent(status)
        self._corners(c, box, _blend((22, 28, 40), accent, 0.55))
        c.text((x0 + 7, y0 + 4), "WEB MAP", 6, theme.TEXT_FAINT, bold=True)
        pages = int(status.get("pages") or 0)
        max_pages = int(status.get("max_pages") or aftermath.MAX_PAGES)
        c.text((x1 - 7, y0 + 4), f"{pages}/{max_pages}", 6, accent,
               anchor="ra", mono=True)
        cx = (x0 + x1) // 2
        cy = y0 + 49
        for radius in (19, 34):
            c.draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius),
                           outline=(17, 25, 38))
        c.line((cx - 44, cy, cx + 44, cy), fill=(12, 19, 30))
        c.line((cx, cy - 38, cx, cy + 38), fill=(12, 19, 30))
        nodes = status.get("nodes") or []
        running = bool(status.get("running"))
        if running or nodes:
            beam = math.radians((self._now * (150 if running else 30)) % 360.0)
            c.line((cx, cy, cx + math.cos(beam) * 37, cy + math.sin(beam) * 37),
                   fill=_blend((7, 10, 17), accent, 0.35))
            c.draw.arc((cx - 37, cy - 37, cx + 37, cy + 37),
                       math.degrees(beam), math.degrees(beam) + 46,
                       fill=_blend((10, 14, 24), accent, 0.34), width=2)
        shown = nodes[:36]
        positions = self._layout_nodes(shown, cx, cy)
        current_index = len(shown) - 1 if shown else -1
        for index, node in enumerate(shown):
            if index == 0:
                continue
            parent = int(node.get("parent") or -1)
            if parent < 0 or parent >= len(positions):
                parent = 0
            px, py = positions[parent]
            nx, ny = positions[index]
            risky = bool(node.get("risky"))
            edge_col = (_risk_colour(node.get("flags"))
                        if risky else _VIOLET)
            amount = 0.68 if index == current_index and running else 0.32
            c.line((px, py, nx, ny), fill=_blend((7, 10, 17), edge_col, amount),
                   width=1)
        # Root core.
        pulse = 0.5 + 0.5 * math.sin(self._now * 4.0)
        c.draw.ellipse((cx - 6, cy - 6, cx + 6, cy + 6),
                       outline=_blend((7, 10, 17), theme.ACCENT,
                                      0.5 + 0.4 * pulse))
        c.draw.ellipse((cx - 3, cy - 3, cx + 3, cy + 3),
                       fill=accent if (running or nodes)
                       else _blend((7, 10, 17), accent, 0.5))
        for index, node in enumerate(shown):
            nx, ny = positions[index]
            if index == 0:
                continue
            risky = bool(node.get("risky"))
            status_code = int(node.get("status") or 0)
            colour = (_risk_colour(node.get("flags")) if risky else _CYAN)
            if status_code == 0 or status_code >= 400:
                colour = theme.RED
            if risky:
                halo = 4 + 2 * math.sin(self._now * 6 + index)
                c.draw.ellipse((nx - halo, ny - halo, nx + halo, ny + halo),
                               outline=_blend((7, 10, 17), colour, 0.55))
            if index == current_index and running:
                ring = 4 + 2 * abs(math.sin(self._now * 5))
                c.draw.ellipse((nx - ring, ny - ring, nx + ring, ny + ring),
                               outline=accent)
            radius = 3 if (risky or index == current_index) else 2
            c.draw.ellipse((nx - radius, ny - radius, nx + radius, ny + radius),
                           fill=colour)
        if running and shown:
            lx, ly = positions[current_index]
            phase = (self._now * 1.4) % 1.0
            rr = 3 + int(phase * 11)
            c.draw.ellipse((lx - rr, ly - rr, lx + rr, ly + rr),
                           outline=_blend((7, 10, 17), accent, 1.0 - phase))
        if len(nodes) > len(shown):
            c.text((x0 + 7, y0 + 14), f"+{len(nodes) - len(shown)}", 6,
                   theme.TEXT_FAINT, mono=True)
        label, colour = self._map_label(status)
        c.text((cx, y1 - 12), c.fit(label, x1 - x0 - 10, 8, True), 8,
               colour, bold=True, anchor="ma")

    def _draw_stream(self, c: Canvas, box, status: dict) -> None:
        x0, y0, x1, y1 = box
        w = x1 - x0
        state = str(status.get("state") or "idle")
        running = bool(status.get("running"))
        stage = str(status.get("stage") or "")
        c.draw.rounded_rectangle((x0, y0, x1, y1), radius=6,
                                 fill=(8, 10, 18), outline=theme.LINE_SOFT)
        # Faint vertical circuit grid behind the plates.
        for gx in range(x0 + 14, x1 - 4, 18):
            c.line((gx, y0 + 2, gx, y1 - 2), fill=(11, 16, 27))
        for gy in (y0 + 16, y0 + 32):
            c.line((x0 + 2, gy, x1 - 2, gy), fill=(10, 15, 25))
        pages = int(status.get("pages") or 0)
        risky = int(status.get("risky") or 0)
        current_path = str(status.get("current_path") or "")
        current_title = str(status.get("current_title") or "")
        current_status = int(status.get("current_status") or 0)
        current_size = int(status.get("current_size") or 0)
        flags = list(status.get("current_flags") or [])
        logs = status.get("logs") or []
        target = str(status.get("target") or "")

        label_colour = theme.TEXT_FAINT
        label = "PAGE STREAM"
        main_path = "NO TARGET"
        main_colour = theme.AMBER
        lines: list[tuple[str, tuple, bool]] = []
        if running and stage == "authenticating":
            label, label_colour = "AUTHENTICATING", _VIOLET
            main_path, main_colour = "AUTHENTICATING…", _VIOLET
            lines = [("discovering form + submitting credential",
                      theme.TEXT_DIM, False),
                     ("session stays in local memory", theme.TEXT_FAINT,
                      False)]
        elif running and not current_path:
            label, label_colour = "PAGE STREAM", _CYAN
            main_path, main_colour = "OPENING DASHBOARD…", _CYAN
            lines = [("crawl ready · same host only", theme.TEXT_DIM, False),
                     ("forms logged · never submitted", theme.TEXT_FAINT,
                      False)]
        elif running:
            label = "PAGE STREAM"
            label_colour = _CYAN if int(self._now * 5) % 2 == 0 else _VIOLET
            main_path = current_path
            main_colour = theme.AMBER if flags else _CYAN
            lines = [(current_title or "(untitled)", theme.TEXT_DIM, False),
                     ("! " + " · ".join(flags) if flags
                      else (str(logs[-1]) if logs else "follow links…"),
                      _risk_colour(flags) if flags else theme.TEXT_FAINT,
                      not flags)]
        elif state == "failed":
            label, label_colour = "MAP FAULT", theme.RED
            main_path, main_colour = "TARGET FAULT", theme.RED
            lines = [(str(status.get("error") or "mapping failed"),
                      theme.TEXT_DIM, False),
                     ("check target + password · p to edit",
                      theme.TEXT_FAINT, False)]
        elif state == "cancelled":
            label, label_colour = "MAP ABORTED", theme.AMBER
            main_path, main_colour = "MAPPING ABORTED", theme.AMBER
            result = str(status.get("result_path") or "")
            lines = [(f"stopped after {pages} pages", theme.TEXT_DIM, False),
                     ("partial sitemap saved" if result
                      else "press x to map again", theme.TEXT_FAINT, False)]
        elif state == "done":
            label = "SURFACE"
            label_colour = theme.ACID if risky else _CYAN
            main_path = current_path or "/"
            main_colour = theme.AMBER if flags else _CYAN
            result = str(status.get("result_path") or "")
            tail = result.split("/loot/")[-1] if "/loot/" in result else result
            lines = [(current_title or "(untitled)", theme.TEXT_DIM, False),
                     (f"loot/{tail}" if tail else
                      "no result file written", theme.TEXT_FAINT, True)]
        elif target:
            label, label_colour = "READY TO MAP", theme.ACCENT
            main_path = aftermath._display_path(target)
            main_colour = theme.ACCENT
            lines = [(f"cap {int(status.get('max_pages') or aftermath.MAX_PAGES)}"
                      f" pages · depth {aftermath.MAX_DEPTH}", theme.TEXT_DIM,
                      False),
                     ("password set · press x" if status.get("password_set")
                      else "password required · press p",
                      theme.TEXT_FAINT if status.get("password_set")
                      else theme.AMBER, False)]
        else:
            label, label_colour = "NO CREDENTIALS", theme.AMBER
            main_path, main_colour = "NO TARGET", theme.AMBER
            lines = [("press t target · p password", theme.TEXT_DIM, False),
                     ("or press l for latest breach", theme.TEXT_FAINT,
                      False)]

        lw = c.text_width(label, 7, True) + 10
        c.rect((x0 + 4, y0 + 2, min(x1 - 4, x0 + 4 + lw), y0 + 10),
               fill=(8, 10, 18), outline=(18, 24, 40))
        c.text((x0 + 8, y0 + 3), label, 7, label_colour, bold=True)
        if current_status and (running or state in ("done", "cancelled")):
            code_text = f"HTTP {current_status} · {current_size}B"
            cw = c.text_width(code_text, 7, False, True) + 10
            c.rect((x1 - 4 - cw, y0 + 2, x1 - 4, y0 + 10),
                   fill=(8, 10, 18), outline=(18, 24, 40))
            c.text((x1 - 8, y0 + 3), code_text, 7,
                   theme.RED if current_status >= 400 else theme.TEXT_DIM,
                   anchor="ra", mono=True)
        self._plate_text(
            c, x0 + 11, y0 + 12, main_path, 11, main_colour, w - 22, x1 - 5,
            bold=True, mono=True, height=15,
            outline=_blend((20, 24, 44), main_colour, 0.55))
        for index, (text, colour, mono) in enumerate(lines[:2]):
            y = y0 + 32 + index * 9
            self._plate_text(
                c, x0 + 11, y, text, 7, colour, w - 20, x1 - 6, mono=mono,
                height=8, outline=(17, 22, 36))

    def _draw_surface(self, c: Canvas, box, status: dict) -> None:
        x0, y0, x1, y1 = box
        accent = self._accent(status)
        c.draw.rounded_rectangle((x0, y0, x1, y1), radius=6,
                                 fill=(8, 10, 18), outline=theme.LINE_SOFT)
        self._corners(c, box, _blend((22, 28, 40), accent, 0.5))
        rate = float(status.get("rate") or 0.0)
        c.text((x0 + 7, y0 + 2), "SURFACE MAP", 7, theme.TEXT_FAINT,
               bold=True)
        c.text((x1 - 7, y0 + 2), f"RATE {rate:.1f}/s", 7,
               accent if status.get("running") or status.get("state") == "done"
               else theme.TEXT_FAINT, anchor="ra", mono=True)
        pages = int(status.get("pages") or 0)
        max_pages = int(status.get("max_pages") or aftermath.MAX_PAGES)
        forms = int(status.get("forms") or 0)
        risky = int(status.get("risky") or 0)
        progress_value = float(status.get("progress") or 0.0)
        progress(c, x0 + 6, y0 + 10, x1 - x0 - 12, progress_value, accent)
        nodes = status.get("nodes") or []
        running = bool(status.get("running"))
        state = str(status.get("state") or "idle")
        logs = status.get("logs") or []
        ledger: list[tuple[str, tuple, bool]] = []
        for node in reversed(nodes):
            if node.get("risky"):
                flags = node.get("flags") or ["risk"]
                ledger.append((f"! {node.get('path') or '/'} · {flags[0]}",
                               _risk_colour(flags), True))
                if len(ledger) >= 2:
                    break
        if not ledger:
            target = str(status.get("target") or "")
            if running:
                ledger = [(str(logs[-1]) if logs else "mapping same-host links…",
                           theme.TEXT_FAINT, True),
                          ("forms are recorded · never submitted",
                           theme.TEXT_FAINT, False)]
            elif state == "done":
                ledger = [("no risky nodes found", theme.TEXT_DIM, False),
                          (f"{forms} forms · {int(status.get('links') or 0)} "
                           "links queued", theme.TEXT_FAINT, False)]
            elif state in ("failed", "cancelled"):
                ledger = [("no complete surface captured", theme.TEXT_FAINT,
                           False),
                          ("partial pages are kept in memory", theme.TEXT_FAINT,
                           False)]
            elif target:
                ledger = [("press x · scope + confirm required",
                           theme.TEXT_FAINT, False),
                          ("read-only GET crawl · forms logged only",
                           theme.TEXT_FAINT, False)]
            else:
                ledger = [("authorized testing only", theme.TEXT_FAINT, False),
                          ("no forms are ever submitted", theme.TEXT_FAINT,
                           False)]
        for index in range(2):
            y = y0 + 18 + index * 9
            if index < len(ledger):
                text, colour, mono = ledger[index]
                self._plate_text(
                    c, x0 + 11, y, text, 7, colour, x1 - x0 - 20, x1 - 6,
                    mono=mono, height=8, outline=(17, 22, 36))
        label_value = f"{pages:02d}/{max_pages:03d}"
        c.text((x0 + 6, y0 + 36), "PAGES", 6, theme.TEXT_FAINT)
        c.text((x0 + 6, y0 + 41), label_value, 8, accent, bold=True, mono=True)
        c.text((x0 + 66, y0 + 36), "FORMS", 6, theme.TEXT_FAINT)
        c.text((x0 + 66, y0 + 41), f"{forms:02d}", 8,
               theme.AMBER if forms else theme.TEXT_DIM, bold=True, mono=True)
        c.text((x0 + 108, y0 + 36), "RISKY", 6, theme.TEXT_FAINT)
        c.text((x0 + 108, y0 + 41), f"{risky:02d}", 8,
               theme.RED if risky else theme.TEXT_DIM, bold=True, mono=True)
        pct = f"{progress_value * 100:.0f}%"
        c.text((x1 - 6, y0 + 36), "PROGRESS", 6, theme.TEXT_FAINT,
               anchor="ra")
        c.text((x1 - 6, y0 + 41), pct, 8, accent, anchor="ra", bold=True,
               mono=True)

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        c.rect((0, theme.TOP_H, theme.WIDTH, theme.CONTENT_BOTTOM),
               fill=(5, 8, 14))
        for y in range(theme.TOP_H + 2, theme.CONTENT_BOTTOM, 4):
            c.line((0, y, theme.WIDTH, y), fill=(8, 11, 19))
        status = self._status()
        self._draw_header(c, status)
        left = (theme.PAD, 44, 143, theme.CONTENT_BOTTOM - 2)
        top_right = (146, 44, theme.WIDTH - theme.PAD,
                     theme.CONTENT_BOTTOM - 58)
        bottom_right = (146, theme.CONTENT_BOTTOM - 54,
                        theme.WIDTH - theme.PAD, theme.CONTENT_BOTTOM - 2)
        self._draw_map(c, left, status)
        self._draw_stream(c, top_right, status)
        self._draw_surface(c, bottom_right, status)
        accent = self._accent(status)
        running = bool(status.get("running"))
        state = str(status.get("state") or "idle")
        if running:
            pulse = 0.28 + 0.24 * abs(math.sin(self._now * 5.2))
            c.draw.rounded_rectangle((3, 20, theme.WIDTH - 4,
                                      theme.CONTENT_BOTTOM - 1),
                                     radius=7, width=1,
                                     outline=_blend((5, 8, 14), _VIOLET,
                                                    pulse))
        elif state == "done" and int(status.get("risky") or 0):
            pulse = 0.55 + 0.45 * abs(math.sin(self._now * 4.2))
            c.draw.rounded_rectangle((3, 20, theme.WIDTH - 4,
                                      theme.CONTENT_BOTTOM - 1),
                                     radius=7, width=2,
                                     outline=_blend((10, 20, 18), theme.ACID,
                                                    pulse))
        elif state == "done":
            c.draw.rounded_rectangle((3, 20, theme.WIDTH - 4,
                                      theme.CONTENT_BOTTOM - 1),
                                     radius=7, width=1,
                                     outline=_blend((5, 8, 14), accent, 0.7))
        elif state in ("failed", "cancelled"):
            c.draw.rounded_rectangle((3, 20, theme.WIDTH - 4,
                                      theme.CONTENT_BOTTOM - 1),
                                     radius=7, width=1,
                                     outline=_blend((5, 8, 14), accent, 0.65))
        self.right_hint = "? help"
        draw_bottom_bar(c, self, self.right_hint)
