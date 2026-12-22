"""ONSLAUGHT: login-storm cockpit with animated vault and attack pulse."""

from __future__ import annotations

import math

from .. import theme
from ..hardware import onslaught
from ..ui.canvas import Canvas
from ..ui.widgets import draw_bottom_bar, draw_top_bar, progress
from .base import Screen, TextScreen

#: Hot accent palette layered over the active Cinder palette.
_EMBER = (255, 124, 58)
_BLOOD = (255, 82, 72)

_RAIN_GLYPHS = "01#%&$@/?<>[]{}=+*ABCDEF0123456789"


def _blend(left, right, amount: float):
    amount = max(0.0, min(1.0, amount))
    return tuple(int(a + (b - a) * amount) for a, b in zip(left, right))


def _unit(*parts) -> float:
    value = 0x9E3779B9
    for part in parts:
        value ^= (int(part) + 0x9E3779B9 + ((value << 6) & 0xFFFFFFFF)
                  + (value >> 2)) & 0xFFFFFFFF
        value = (value * 0x85EBCA6B) & 0xFFFFFFFF
        value ^= value >> 13
    return (value & 0xFFFFFF) / float(0xFFFFFF)


def _fit_words(paths) -> list[str]:
    return [
        "# ONSLAUGHT",
        "Scoped HTTP form login storm for",
        "authorized testing only.",
        "",
        "## Configure",
        "T  target URL (http/https)",
        "U  usernames (comma separated)",
        "P  password list path; blank uses",
        "   the small built-in list",
        "K  optional success keyword",
        "",
        "## Launch",
        "X  start or stop the storm",
        "Cinder verifies scope and asks for",
        "one explicit confirm click before",
        "sending a single login request.",
        "",
        "## Detection",
        "With no success keyword, the engine",
        "sends one bogus baseline login and",
        "flags a changed path or strongly",
        "different response body. Set K if",
        "the target has a known success",
        "string such as 'Welcome' or",
        "'Dashboard'.",
        "",
        "## Aftermath",
        "After a breach, press A to open",
        "AFTERMATH and map the logged-in",
        "web surface for that credential.",
        "",
        "## Limits",
        "One request at a time with a delay",
        "between attempts. The storm aborts",
        "on HTTP 429 rate limiting or three",
        "unreachable tries. Accounts can",
        "lock; use only on systems you are",
        "authorized to test.",
        "",
        "Credentials that work are stored",
        "in loot/onslaught with mode 0600.",
        "",
        "The vault animation is live: each",
        "attempt advances the dial, pulse",
        "and candidate stream.",
    ]


class OnslaughtScreen(Screen):
    title = "Onslaught"
    breadcrumb = "Net / Onslaught"
    arrow_aliases = False
    refresh_interval = 0.1

    def __init__(self, app):
        super().__init__(app)
        self.config = onslaught.load_config(app.paths)
        self.session = getattr(app, "onslaught_session", None)
        self._last = 0.0
        self._now = 0.0
        self._wave = [0.42] * 56
        self._spike = 0.0
        self._last_attempts = -1
        self._planned_total = 0
        self._planned_users = 0
        self._planned_passwords = 0
        self._reload_plan()

    # -- config ----------------------------------------------------------
    def _reload_plan(self) -> None:
        self._planned_users, self._planned_passwords, self._planned_total = (
            onslaught.plan_counts(
                self.app.paths, self.config.get("usernames"),
                self.config.get("password_list")))

    def _save(self) -> None:
        onslaught.save_config(self.app.paths, self.config)
        self._reload_plan()
        # Editing the target/list clears a finished result so the cockpit
        # shows the newly armed plan, not the previous run's outcome.
        session = getattr(self.app, "onslaught_session", None)
        if session is not None and not session.running:
            self.app.onslaught_session = None
            self.session = None
            self._last_attempts = -1

    def on_enter(self) -> None:
        self._last = 0.0
        self.session = getattr(self.app, "onslaught_session", None)

    def on_removed(self) -> None:
        session = getattr(self.app, "onslaught_session", None)
        if session is not None and session.running:
            session.stop()

    # -- input -----------------------------------------------------------
    def hints(self):
        status = self._status()
        if status.get("found") and not status.get("running"):
            return [("a", "Aftermath"), ("x", "Replay"), ("t", "Target"),
                    ("esc", "Back")]
        return [("x", "Breach"), ("t", "Target"), ("p", "Wordlist"),
                ("esc", "Back")]

    def on_key(self, event) -> bool:
        key = event.key
        session = self.session
        running = bool(session is not None and session.running)
        if key == "esc":
            if running:
                self.app.confirm(
                    "Abort onslaught",
                    "A login storm is running. Stop it and leave?",
                    "Abort", self._abort_and_back, danger=True)
            else:
                self.app.back()
            return True
        if key in ("x", "enter", "space", "kpenter"):
            if running:
                self.app.confirm(
                    "Stop onslaught", "Stop the login storm now?", "Stop",
                    self._stop, danger=True)
            else:
                self._launch()
            return True
        if key == "t":
            current = self.config.get("target", "")
            self.app.prompt("Onslaught target", "Login URL (http/https)", current,
                            self._set_target, max_len=500)
            return True
        if key == "u":
            current = ", ".join(self.config.get("usernames") or [])
            self.app.prompt("Onslaught users", "Usernames, comma separated",
                            current, self._set_users, max_len=240)
            return True
        if key == "p":
            current = self.config.get("password_list", "")
            self.app.prompt("Password list", "Path or blank for built-in",
                            current, self._set_password_list, max_len=400)
            return True
        if key == "k":
            current = self.config.get("success_keyword", "")
            self.app.prompt("Success marker", "Keyword or blank for auto-detect",
                            current, self._set_keyword, max_len=120)
            return True
        if key in ("?", "h", "help"):
            self.app.push(TextScreen(self.app, "Onslaught help",
                                     _fit_words(self.app.paths),
                                     "Onslaught / Help"))
            return True
        if key == "a":
            status = self._status()
            if running or not status.get("found"):
                self.app.toast("breach a target first")
                return True
            from .aftermath import AftermathScreen
            target = str(status.get("target") or
                         self.config.get("target") or "")
            username = str(status.get("found_user") or "")
            password = str(status.get("found_pass") or "")
            self.app.push(AftermathScreen(
                self.app, target=target, username=username, password=password))
            return True
        return False

    def _set_target(self, text: str) -> None:
        value = text.strip()
        if value:
            try:
                value = onslaught.normalize_target(value)
            except onslaught.OnslaughtError as exc:
                self.app.toast(str(exc)[:60])
                return
        self.config["target"] = value
        self._save()
        self.app.toast("target set" if value else "target cleared")
        self.app.invalidate()

    def _set_users(self, text: str) -> None:
        users = onslaught.normalize_usernames(text)
        if not users:
            self.app.toast("enter at least one username")
            return
        self.config["usernames"] = users
        self._save()
        self.app.toast(f"{len(users)} username(s)")
        self.app.invalidate()

    def _set_password_list(self, text: str) -> None:
        value = text.strip()
        try:
            passwords = onslaught.load_passwords(value, self.app.paths)
        except onslaught.OnslaughtError as exc:
            self.app.toast(str(exc)[:60])
            return
        self.config["password_list"] = value
        self._save()
        self.app.toast(f"{len(passwords)} password candidate(s)")
        self.app.invalidate()

    def _set_keyword(self, text: str) -> None:
        self.config["success_keyword"] = text.strip()
        self._save()
        self.app.toast("success marker set" if text.strip() else "auto-detect")
        self.app.invalidate()

    def _launch(self) -> None:
        try:
            target = onslaught.normalize_target(self.config.get("target", ""))
        except onslaught.OnslaughtError as exc:
            self.app.toast(str(exc)[:60])
            return
        users = onslaught.normalize_usernames(self.config.get("usernames"))
        if not users:
            self.app.toast("enter at least one username")
            return
        try:
            passwords = onslaught.load_passwords(
                self.config.get("password_list", ""), self.app.paths)
        except onslaught.OnslaughtError as exc:
            self.app.toast(str(exc)[:60])
            return
        total = min(onslaught.MAX_ATTEMPTS, len(users) * len(passwords))
        host = onslaught.target_host(target)
        keyword = self.config.get("success_keyword", "").strip()
        detect = (f"success marker {keyword!r}" if keyword
                  else "auto-detect against a baseline login")
        body = (
            f"Launch ONSLAUGHT against {target}?\n\n"
            f"Usernames: {', '.join(users[:6])}\n"
            f"Passwords: {len(passwords)} candidates "
            f"({onslaught.password_source_label(self.config.get('password_list', ''))})\n"
            f"Attempt cap: {total} · {onslaught.DEFAULT_DELAY:g}s delay · "
            f"{detect}\n\n"
            "This sends repeated HTTP login attempts. Wrong credentials can "
            "lock accounts or trigger rate limiting. Only run it against "
            "systems you are authorized to test.")
        self.app.require_active(host, body, self._start, confirm_label="Breach")

    def _start(self) -> None:
        target = self.config.get("target", "")
        session = onslaught.OnslaughtSession(
            self.app.paths,
            target=target,
            usernames=self.config.get("usernames"),
            password_list=self.config.get("password_list", ""),
            success_keyword=self.config.get("success_keyword", ""),
            log=self.app.log)
        ok, message = session.start()
        if not ok:
            self.app.toast(str(message)[:64])
            return
        self.app.onslaught_session = session
        self.session = session
        self._last_attempts = -1
        self._spike = 1.0
        self.app.toast(message[:64])
        self.app.invalidate()

    def _stop(self) -> None:
        if self.session is not None:
            self.session.stop()
        self.app.toast("aborting storm…")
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
                  else onslaught.idle_status())
        attempts = int(status.get("attempts") or 0)
        running = bool(status.get("running"))
        success = bool(status.get("found"))
        if attempts != self._last_attempts:
            if attempts > 0:
                self._spike = 1.0
            self._last_attempts = attempts
        if running:
            base = 0.42 + 0.09 * math.sin(now * 7.1) + 0.05 * math.sin(now * 17.3)
        elif success:
            base = 0.62 + 0.12 * math.sin(now * 5.0)
        else:
            base = 0.38 + 0.06 * math.sin(now * 2.7) + 0.03 * math.sin(now * 6.1)
        self._spike *= 0.58
        if self._spike < 0.015:
            self._spike = 0.0
        value = max(0.05, min(0.98, base + self._spike
                              * (0.45 + 0.3 * math.sin(now * 29))))
        self._wave = self._wave[1:] + [value]
        return True

    # -- drawing helpers -------------------------------------------------
    def _pill(self, c: Canvas, right: int, y: int, text: str, fill,
              ink=None) -> int:
        ink = theme.BLACK if ink is None else ink
        width = c.text_width(text, 8, True) + 14
        x = right - width
        c.draw.rounded_rectangle((x, y, right, y + 13), radius=6, fill=fill)
        c.text((x + width // 2, y + 7), text, 8, ink, bold=True, anchor="mm")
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

    def _state_style(self, status: dict) -> tuple[str, tuple, bool]:
        state = str(status.get("state") or "idle")
        running = bool(status.get("running"))
        stage = str(status.get("stage") or "")
        if state == "breached" or status.get("found"):
            return "BREACHED", theme.ACID, True
        if running:
            if stage == "aborting":
                return "ABORTING", theme.AMBER, False
            blink = int(self._now * 6) % 2 == 0
            return ("BREACHING" if blink else "STORMING",
                    _BLOOD if blink else _EMBER, False)
        if state == "exhausted":
            return "LOCKED OUT", theme.RED, False
        if state == "failed":
            return "FAULT", theme.RED, False
        if state == "cancelled":
            return "ABORTED", theme.TEXT_DIM, False
        if status.get("target"):
            return "ARMED", theme.ACCENT, False
        return "IDLE", theme.TEXT_FAINT, False

    def _status(self) -> dict:
        if self.session is not None:
            return self.session.snapshot()
        status = onslaught.idle_status()
        target = self.config.get("target", "")
        if target:
            status.update({
                "target": target,
                "target_host": onslaught.target_host(target),
                "total": self._planned_total,
                "username_field": list(self.config.get("usernames") or []),
                "password_label": onslaught.password_source_label(
                    self.config.get("password_list", "")),
                "success_keyword": self.config.get("success_keyword", ""),
            })
        return status

    def _draw_header(self, c: Canvas, status: dict) -> None:
        label, colour, _success = self._state_style(status)
        x0, x1 = theme.PAD, theme.WIDTH - theme.PAD
        y = 20
        c.text((x0 + 1, y + 1), "ONSLAUGHT", 11, (72, 24, 22), bold=True)
        c.text((x0, y), "ONSLAUGHT", 11, _BLOOD, bold=True)
        title_w = c.text_width("ONSLAUGHT", 11, True)
        c.text((x0 + title_w + 7, y + 2), "// LOGIN STORM", 7,
               theme.TEXT_DIM, bold=True)
        self._pill(c, x1, y, label, colour)
        target = str(status.get("target") or self.config.get("target") or "")
        host = onslaught.target_host(target) if target else ""
        users = ", ".join(status.get("username_field") or
                          self.config.get("usernames") or [])
        if len(users) > 20:
            users = users[:19] + "…"
        source = onslaught.password_source_label(
            self.config.get("password_list", ""))
        keyword = (str(status.get("success_keyword") or
                       self.config.get("success_keyword") or "") or "auto")
        line = (f"TARGET {host or 'not set'} · U {users or '-'} · "
                f"P {source} · K {keyword}")
        c.text((x0, 34), c.fit(line, x1 - x0, 7, mono=True), 7,
               _EMBER if not host else theme.TEXT_FAINT, mono=True)
        c.line((x0, 43, x1, 43), fill=theme.LINE_SOFT)

    def _draw_matrix_rain(self, c: Canvas, box, status: dict) -> None:
        x0, y0, x1, y1 = box
        success = bool(status.get("found"))
        running = bool(status.get("running"))
        strength = 0.70 if success else 0.58 if running else 0.34
        height = max(1, y1 - y0)
        for col in range(16):
            x = x0 + 5 + col * 12
            if x > x1 - 6:
                break
            speed = 0.10 + 0.18 * _unit(col, 7)
            phase = _unit(col, 19)
            head = ((self._now * speed + phase) % 1.0) * (height + 26) - 13
            trail = 4 if success else 3
            for offset in range(trail):
                y = int(y0 + head - offset * 9)
                if y < y0 + 2 or y > y1 - 8:
                    continue
                glyph = _RAIN_GLYPHS[int(_unit(
                    col, offset,
                    int(self._now * 7 + phase * 20)) * len(_RAIN_GLYPHS))]
                fade = (1.0 - offset / float(trail + 1)) * strength
                base = _EMBER if col % 5 == 0 else theme.ACCENT
                if success:
                    base = theme.ACID
                colour = _blend((8, 10, 14), base, fade)
                c.text((x, y), glyph, 7, colour, mono=True)

    def _draw_lock(self, c: Canvas, box, status: dict) -> None:
        x0, y0, x1, y1 = box
        c.draw.rounded_rectangle((x0, y0, x1, y1), radius=6,
                                 fill=(9, 11, 15), outline=theme.LINE_SOFT)
        cx = (x0 + x1) // 2
        cy = y0 + 47
        radius = 38
        breached = bool(status.get("found"))
        running = bool(status.get("running"))
        state = str(status.get("state") or "idle")
        if breached:
            ring_colour = theme.ACID
            hot = theme.ACID
        elif running:
            ring_colour = _BLOOD if int(self._now * 5) % 2 else _EMBER
            hot = _EMBER
        elif state in ("failed", "exhausted"):
            ring_colour = theme.RED
            hot = theme.RED
        else:
            ring_colour = _blend(theme.ACCENT_DIM, theme.ACCENT, 0.35)
            hot = theme.ACCENT
        progress_value = float(status.get("progress") or 0.0)
        speed = 1.6 if running else 0.5 if breached else 0.3
        angle = (self._now * speed * 60.0) % 360.0

        self._corners(c, box, _blend((22, 28, 32), ring_colour, 0.55))
        c.text((x0 + 7, y0 + 4), "VAULT", 6, theme.TEXT_FAINT, bold=True)
        c.text((x1 - 7, y0 + 4), f"{progress_value * 100:3.0f}%", 6,
               ring_colour, anchor="ra", mono=True)

        # Outer dome and faint panel grid.
        c.draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius),
                       fill=(6, 8, 11), outline=theme.LINE_SOFT)
        for dx in range(-radius + 6, radius - 4, 12):
            span = int(math.sqrt(max(0, radius * radius - dx * dx)) - 3)
            if span > 0:
                c.line((cx + dx, cy - span, cx + dx, cy + span),
                       fill=(12, 16, 20), width=1)
        for ring in (radius - 8, radius - 18, radius - 28):
            c.draw.ellipse((cx - ring, cy - ring, cx + ring, cy + ring),
                           outline=(24, 32, 35))

        # Progress arc, then a brighter rotating scanner arc.
        if progress_value > 0.004:
            extent = min(359.9, 360.0 * progress_value)
            c.draw.arc((cx - radius, cy - radius, cx + radius, cy + radius),
                       -90, -90 + extent, fill=ring_colour, width=2)
        scan_angle = (self._now * (140.0 if running else 45.0)) % 360.0
        c.draw.arc((cx - 33, cy - 33, cx + 33, cy + 33), scan_angle,
                   scan_angle + (70 if running else 38), fill=hot, width=2)

        # Rotating dial ticks.
        for index in range(24):
            theta = math.radians(angle + index * 15.0)
            long = index % 6 == 0
            inner = radius - (9 if long else 6)
            colour = (hot if long and (breached or index % 12 == 0)
                      else _blend((18, 26, 29), ring_colour,
                                  0.55 if long else 0.25))
            c.line((cx + math.cos(theta) * inner, cy + math.sin(theta) * inner,
                    cx + math.cos(theta) * (radius - 1.5),
                    cy + math.sin(theta) * (radius - 1.5)),
                   fill=colour, width=2 if long else 1)

        # Inner counter-rotating segments.
        inner_angle = (-angle * 1.7) % 360.0
        for index in range(12):
            a0 = inner_angle + index * 30.0
            c.draw.arc((cx - 25, cy - 25, cx + 25, cy + 25), a0, a0 + 17,
                       fill=_blend((20, 29, 32), ring_colour,
                                   0.55 if index % 3 == 0 else 0.25), width=2)

        # Sweep needle pointing around the dial.
        needle = math.radians(angle * 0.35 - 90)
        c.line((cx + math.cos(needle) * 12, cy + math.sin(needle) * 12,
                cx + math.cos(needle) * (radius - 4),
                cy + math.sin(needle) * (radius - 4)),
               fill=hot, width=1)

        # Expanding pulse rings while a storm is active.
        if running and not breached:
            phase = (self._now * 0.9) % 1.0
            extra = 8 + int(phase * (radius - 14))
            colour = _blend((9, 11, 15), hot, (1.0 - phase) * 0.38)
            c.draw.ellipse((cx - extra, cy - extra, cx + extra, cy + extra),
                           outline=colour)

        # Padlock glyph; the shackle lifts when breached.
        body = (cx - 12, cy - 4, cx + 12, cy + 14)
        c.draw.rounded_rectangle(body, radius=3, fill=(12, 16, 20),
                                 outline=hot, width=2)
        if breached:
            c.line((cx - 7, cy - 4, cx - 7, cy - 17), fill=hot, width=2)
            c.draw.arc((cx - 7, cy - 25, cx + 8, cy - 9), 180, 335,
                       fill=hot, width=2)
        else:
            c.draw.arc((cx - 7, cy - 21, cx + 7, cy - 5), 180, 360,
                       fill=hot, width=2)
            c.line((cx - 7, cy - 13, cx - 7, cy - 4), fill=hot, width=2)
            c.line((cx + 7, cy - 13, cx + 7, cy - 4), fill=hot, width=2)
        c.draw.ellipse((cx - 2, cy + 1, cx + 2, cy + 5), fill=hot)
        c.line((cx, cy + 4, cx, cy + 10), fill=hot, width=2)

        if breached:
            for index in range(3):
                phase = (self._now * 1.3 + index / 3.0) % 1.0
                extra = 3 + int(phase * (radius - 6))
                colour = _blend((9, 11, 15), theme.ACID, 1.0 - phase)
                c.draw.ellipse((cx - extra, cy - extra, cx + extra, cy + extra),
                               outline=colour)

        label = {"breached": "VAULT OPEN", "exhausted": "VAULT SEALED",
                 "failed": "VAULT FAULT", "cancelled": "ABORTED"}.get(state, "")
        if running:
            label = "BREACHING"
        if not label:
            label = "ARMED" if status.get("target") else "UNARMED"
        if breached:
            label_colour = theme.ACID
        elif running:
            label_colour = _BLOOD if int(self._now * 6) % 2 else _EMBER
        elif state in ("exhausted", "failed"):
            label_colour = theme.RED
        elif state == "cancelled":
            label_colour = theme.AMBER
        elif status.get("target"):
            label_colour = theme.ACCENT
        else:
            label_colour = theme.TEXT_DIM
        c.text((cx, y1 - 13), c.fit(label, x1 - x0 - 10, 8, True), 8,
               label_colour, bold=True, anchor="ma")

    def _draw_candidates(self, c: Canvas, box, status: dict) -> None:
        x0, y0, x1, y1 = box
        w = x1 - x0
        found = bool(status.get("found"))
        running = bool(status.get("running"))
        state = str(status.get("state") or "idle")
        attempts = int(status.get("attempts") or 0)
        total = int(status.get("total") or 0) or self._planned_total
        border = theme.ACID if found else theme.LINE_SOFT
        c.draw.rounded_rectangle((x0, y0, x1, y1), radius=6,
                                 fill=(8, 10, 14), outline=border,
                                 width=2 if found else 1)
        self._draw_matrix_rain(c, (x0 + 2, y0 + 2, x1 - 2, y1 - 2), status)

        # -- header label + HTTP chip (each on a small dark backing) -----
        if found:
            label, label_colour = "ACCESS GRANTED", theme.ACID
        elif running:
            label = "CANDIDATE STREAM"
            label_colour = _BLOOD if int(self._now * 5) % 2 else _EMBER
        elif state in ("exhausted", "failed", "cancelled"):
            label, label_colour = "STORM ENDED", theme.RED
        else:
            label, label_colour = "CANDIDATE STREAM", theme.TEXT_FAINT
        lw = c.text_width(label, 7, True) + 10
        c.rect((x0 + 4, y0 + 2, min(x1 - 4, x0 + 4 + lw), y0 + 10),
               fill=(8, 10, 14), outline=(18, 24, 28))
        c.text((x0 + 8, y0 + 3), label, 7, label_colour, bold=True)
        code = int(status.get("status_code") or 0)
        size = int(status.get("response_size") or 0)
        if code:
            code_text = f"HTTP {code} · {size}B"
            cw = c.text_width(code_text, 7, False, True) + 10
            c.rect((x1 - 4 - cw, y0 + 2, x1 - 4, y0 + 10),
                   fill=(8, 10, 14), outline=(18, 24, 28))
            c.text((x1 - 8, y0 + 3), code_text, 7,
                   theme.ACID if found else theme.TEXT_DIM,
                   anchor="ra", mono=True)

        # -- main state line, split-coloured while storming --------------
        segments: list[tuple[str, tuple]] | None = None
        main_text = ""
        main_size = 11
        main_bold = True
        main_mono = False
        main_colour = theme.ACCENT
        main_outline = _blend((20, 28, 32), theme.ACCENT, 0.45)
        lines: list[tuple[str, tuple, bool]] = []

        if found:
            segments = [
                (str(status.get("found_user") or ""), theme.ACID),
                (" : ", theme.TEXT_DIM),
                (str(status.get("found_pass") or ""), theme.ACID),
            ]
            main_outline = _blend((14, 22, 18), theme.ACID, 0.75)
            path = str(status.get("result_path") or "")
            tail = path.split("/loot/")[-1] if "/loot/" in path else path
            lines = [
                ("vault open · credentials saved locally", theme.TEXT_DIM, False),
                (f"loot/{tail} · chmod 600" if tail
                 else "loot/onslaught · chmod 600", theme.TEXT_FAINT, True),
            ]
        elif running:
            user = str(status.get("current_user") or "")
            secret = str(status.get("current_pass") or "")
            if user:
                segments = [(user, theme.ACCENT), (" : ", theme.TEXT_FAINT),
                            (secret, theme.ACID)]
                main_outline = _blend((24, 16, 12), _EMBER, 0.6)
            else:
                stage = str(status.get("stage") or "")
                main_text = ("SCOUTING FORM…" if stage == "scouting"
                             else "PROBING LOGIN…")
                main_colour = _EMBER
                main_outline = _blend((22, 14, 12), _EMBER, 0.5)
            note = str(status.get("last_note") or "")
            if attempts:
                line1 = f"try {attempts}/{total} · {note or 'waiting for response'}"
            elif note:
                line1 = f"probing · {note}"
            else:
                line1 = "scouting login form…"
            last_user = str(status.get("last_user") or "")
            last_pass = str(status.get("last_pass") or "")
            logs = status.get("logs") or []
            if last_user:
                line2 = f"last {last_user}:{last_pass}"
            elif logs:
                line2 = str(logs[-1])
            else:
                line2 = "opening session…"
            lines = [(line1, theme.TEXT_DIM, True),
                     (line2, theme.TEXT_FAINT, True)]
        elif state == "failed":
            main_text = "TARGET FAULT"
            main_colour = theme.RED
            main_outline = _blend((26, 14, 14), theme.RED, 0.7)
            lines = [
                (str(status.get("error") or "storm failed"), theme.TEXT_DIM, False),
                ("check URL, form and network · t to edit", theme.TEXT_FAINT, False),
            ]
        elif state == "exhausted":
            main_text = "NO CREDENTIALS FOUND"
            main_colour = theme.RED
            main_outline = _blend((26, 14, 14), theme.RED, 0.6)
            lines = [
                (f"list exhausted after {attempts} tries", theme.TEXT_DIM, False),
                ("try another list · p to change", theme.TEXT_FAINT, False),
            ]
        elif state == "cancelled":
            main_text = "STORM ABORTED"
            main_colour = theme.AMBER
            main_outline = _blend((24, 20, 12), theme.AMBER, 0.6)
            lines = [
                (f"stopped after {attempts} tries", theme.TEXT_DIM, False),
                ("press x to launch again", theme.TEXT_FAINT, False),
            ]
        elif status.get("target"):
            main_text = "READY TO BREACH"
            main_colour = theme.ACCENT
            lines = [
                (f"{self._planned_users}u × {self._planned_passwords}p "
                 f"= {self._planned_total} tries", theme.TEXT_DIM, True),
                ("press x · scope + confirm required", theme.TEXT_FAINT, False),
            ]
        else:
            main_text = "NO TARGET"
            main_colour = theme.AMBER
            main_outline = _blend((24, 20, 12), theme.AMBER, 0.55)
            lines = [
                ("press t to enter the login URL", theme.TEXT_DIM, False),
                ("authorized testing only", theme.TEXT_FAINT, False),
            ]

        # -- credential plate --------------------------------------------
        plate_box = (x0 + 5, y0 + 11, x1 - 5, y0 + 28)
        if segments is not None:
            full = "".join(text for text, _ in segments)
            seg_size = 12
            if c.text_width(full, seg_size, True, True) > w - 22:
                seg_size = 11
            if c.text_width(full, seg_size, True, True) > w - 22:
                full = c.fit(full, w - 22, 11, True, mono=True)
                segments = [(full, main_colour)]
                seg_size = 11
            tw = c.text_width(
                "".join(text for text, _ in segments), seg_size, True, True)
            plate_r = min(x1 - 5, x0 + 5 + tw + 12)
            c.draw.rounded_rectangle(
                (plate_box[0], plate_box[1], plate_r, plate_box[3]),
                radius=3, fill=(8, 10, 14), outline=main_outline)
            px = x0 + 11
            for text, colour in segments:
                c.text((px, y0 + 12), text, seg_size, colour, bold=True,
                       mono=True)
                px += c.text_width(text, seg_size, True, True)
        else:
            fitted = c.fit(main_text, w - 22, main_size, main_bold,
                           mono=main_mono)
            tw = c.text_width(fitted, main_size, main_bold, main_mono)
            plate_r = min(x1 - 5, x0 + 5 + tw + 12)
            c.draw.rounded_rectangle(
                (plate_box[0], plate_box[1], plate_r, plate_box[3]),
                radius=3, fill=(8, 10, 14), outline=main_outline)
            c.text((x0 + 11, y0 + 12), fitted, main_size, main_colour,
                   bold=main_bold, mono=main_mono)

        # -- detail lines ------------------------------------------------
        for index, (text, colour, mono) in enumerate(lines[:2]):
            y = y0 + 32 + index * 10
            fitted = c.fit(text, w - 16, 7, mono=mono)
            tw = c.text_width(fitted, 7, False, mono)
            c.rect((x0 + 7, y - 1, min(x1 - 7, x0 + 7 + tw + 8), y + 7),
                   fill=(8, 10, 14), outline=(17, 22, 26))
            c.text((x0 + 11, y), fitted, 7, colour, mono=mono)

    def _draw_pulse(self, c: Canvas, box, status: dict) -> None:
        x0, y0, x1, y1 = box
        c.draw.rounded_rectangle((x0, y0, x1, y1), radius=6,
                                 fill=(8, 10, 14), outline=theme.LINE_SOFT)
        found = bool(status.get("found"))
        running = bool(status.get("running"))
        state = str(status.get("state") or "idle")
        if found:
            accent = theme.ACID
        elif running:
            accent = _BLOOD if int(self._now * 5) % 2 else _EMBER
        elif state in ("failed", "exhausted"):
            accent = theme.RED
        elif state == "cancelled":
            accent = theme.AMBER
        else:
            accent = _blend(theme.ACCENT_DIM, theme.ACCENT, 0.6)
        self._corners(c, box, _blend((22, 28, 32), accent, 0.5))
        rate = float(status.get("rate") or 0.0)
        c.text((x0 + 7, y0 + 2), "ATTACK PULSE", 7, theme.TEXT_FAINT,
               bold=True)
        c.text((x1 - 7, y0 + 2), f"RATE {rate:.1f}/s", 7,
               accent if running or found else theme.TEXT_FAINT,
               anchor="ra", mono=True)

        # Waveform strip.
        wx0, wy0, wx1, wy1 = x0 + 5, y0 + 10, x1 - 5, y0 + 24
        c.rect((wx0, wy0, wx1, wy1), fill=(6, 8, 11), outline=(20, 26, 30))
        for row in (wy0 + 5, wy0 + 10):
            c.line((wx0 + 2, row, wx1 - 2, row), fill=(18, 24, 27))
        for col in range(wx0 + 24, wx1, 32):
            c.line((col, wy0 + 1, col, wy1 - 1), fill=(15, 20, 23))
        points = []
        count = len(self._wave)
        width = max(1, wx1 - wx0)
        for index, value in enumerate(self._wave):
            x = wx0 + int(index * width / max(1, count - 1))
            y = wy1 - int(max(0.0, min(1.0, value)) * (wy1 - wy0 - 2)) - 1
            points.append((x, y))
        if len(points) > 1:
            polygon = points + [(wx1, wy1), (wx0, wy1)]
            c.draw.polygon(polygon, fill=_blend((8, 10, 14), accent, 0.18))
            c.draw.line(points, fill=accent, width=1)
            hx, hy = points[-1]
            c.draw.ellipse((hx - 2, hy - 2, hx + 2, hy + 2),
                           fill=theme.TEXT if running or found else accent)

        # Progress bar and telemetry.
        attempts = int(status.get("attempts") or 0)
        total = int(status.get("total") or 0) or self._planned_total
        code = int(status.get("status_code") or 0)
        progress_value = float(status.get("progress") or 0.0)
        if total and not running and not status.get("found"):
            progress_value = attempts / total if total else 0.0
        progress(c, x0 + 6, y0 + 26, x1 - x0 - 12, progress_value, accent)

        label_value = f"{attempts:03d}/{total:03d}" if total else f"{attempts:03d}"
        c.text((x0 + 6, y0 + 34), "ATTEMPTS", 6, theme.TEXT_FAINT)
        c.text((x0 + 6, y0 + 39), label_value, 9,
               _EMBER if running else accent, bold=True, mono=True)
        c.text((x0 + 70, y0 + 34), "HTTP", 6, theme.TEXT_FAINT)
        c.text((x0 + 70, y0 + 39), str(code) if code else "---", 9,
               accent if code else theme.TEXT_FAINT, mono=True)
        stage_raw = str(status.get("stage") or "")
        if running:
            stage = {"scouting": "SCOUTING", "probing": "PROBING",
                     "aborting": "ABORTING"}.get(stage_raw, "STORMING")
        elif found:
            stage = "BREACHED"
        elif state == "exhausted":
            stage = "LOCKED OUT"
        elif state == "failed":
            stage = "FAULT"
        elif state == "cancelled":
            stage = "ABORTED"
        elif status.get("target"):
            stage = "ARMED"
        else:
            stage = "IDLE"
        c.text((x0 + 104, y0 + 34), "STAGE", 6, theme.TEXT_FAINT)
        c.text((x0 + 104, y0 + 39), c.fit(stage, 58, 8, True), 8,
               accent, bold=True)
        pct = f"{progress_value * 100:.0f}%"
        c.text((x1 - 6, y0 + 34), "PROGRESS", 6, theme.TEXT_FAINT, anchor="ra")
        c.text((x1 - 6, y0 + 39), pct, 9, accent, anchor="ra", bold=True,
               mono=True)

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        c.rect((0, theme.TOP_H, theme.WIDTH, theme.CONTENT_BOTTOM),
               fill=(6, 8, 12))
        for y in range(theme.TOP_H + 2, theme.CONTENT_BOTTOM, 4):
            c.line((0, y, theme.WIDTH, y), fill=(8, 10, 14))
        status = self._status()
        self._draw_header(c, status)
        left = (theme.PAD, 44, 111, theme.CONTENT_BOTTOM - 2)
        top_right = (116, 44, theme.WIDTH - theme.PAD,
                     theme.CONTENT_BOTTOM - 58)
        bottom_right = (116, theme.CONTENT_BOTTOM - 54,
                        theme.WIDTH - theme.PAD, theme.CONTENT_BOTTOM - 2)
        self._draw_lock(c, left, status)
        self._draw_candidates(c, top_right, status)
        self._draw_pulse(c, bottom_right, status)
        running = bool(status.get("running"))
        if status.get("found"):
            pulse = 0.55 + 0.45 * abs(math.sin(self._now * 4.2))
            colour = _blend((14, 24, 18), theme.ACID, pulse)
            c.draw.rounded_rectangle((3, 20, theme.WIDTH - 4,
                                      theme.CONTENT_BOTTOM - 1),
                                     radius=7, outline=colour, width=2)
        elif running:
            pulse = 0.22 + 0.20 * abs(math.sin(self._now * 5.2))
            colour = _blend((6, 8, 12), _BLOOD, pulse)
            c.draw.rounded_rectangle((3, 20, theme.WIDTH - 4,
                                      theme.CONTENT_BOTTOM - 1),
                                     radius=7, outline=colour, width=1)
        self.right_hint = "? help"
        draw_bottom_bar(c, self, self.right_hint)
