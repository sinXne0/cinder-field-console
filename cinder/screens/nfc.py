"""NFC GHOST: ST25R3916 card cockpit with reading, cloning and emulation."""

from __future__ import annotations

import math
from pathlib import Path

from .. import theme
from ..hardware import nfc
from ..ui.canvas import Canvas
from ..ui.widgets import draw_bottom_bar, draw_top_bar, progress
from .base import Screen, TextScreen

_HOT = (255, 96, 196)
_PINK = (255, 138, 214)
_VIOLET = (176, 124, 255)
_CYAN = (74, 220, 255)
_GOLD = (240, 196, 96)


def _blend(left, right, amount: float):
    amount = max(0.0, min(1.0, amount))
    return tuple(int(a + (b - a) * amount) for a, b in zip(left, right))


def _fit_words() -> list[str]:
    return [
        "# NFC GHOST",
        "ST25R3916 reader / writer / Type 2",
        "emulator for authorized testing.",
        "",
        "## Hardware",
        "Uses the ST25R3916 NFC front-end on",
        "Cap CC1101 (/dev/spidev0.2, GPIO22 CS,",
        "5 MHz). Seat the Cap CC1101 with the",
        "device powered OFF. If another cap is",
        "attached, scanning reports no ST25R3916.",
        "",
        "## Keys",
        "X  scan and read one NFC-A card",
        "S  save the current card profile",
        "C  clone Type 2 user memory to a tag",
        "T  write a Text or URI NDEF payload",
        "E  emulate the current Type 2 card",
        "L  load the next saved profile",
        "O  open the stock RFID app (MIFARE)",
        "?  this help",
        "",
        "## Reading",
        "Scan detects UID, ATQA and SAK. Type 2",
        "cards (NTAG / MIFARE Ultralight) are",
        "read page by page and their NDEF TLV",
        "records are decoded: Text, URI, MIME and",
        "WiFi WSC credentials when present.",
        "",
        "Non-Type-2 cards (for example MIFARE",
        "Classic) show their identity only. Use",
        "the stock RFID app (O) for MIFARE Classic",
        "sector dumps and key recovery.",
        "",
        "## Cloning",
        "Clone writes the saved profile's user",
        "memory pages (4 onward) to another",
        "NDEF-formatted Type 2 tag with enough",
        "capacity, then reads back the first block",
        "to verify. The target tag's UID is not",
        "changed; only a UID-writable magic tag",
        "can match a UID.",
        "",
        "## NDEF payload",
        "T accepts a URL (http://, https://,",
        "www.) as a URI record, or plain text as a",
        "Text record. The payload must fit the",
        "target tag's NDEF capacity.",
        "",
        "## Emulation",
        "E loads the current Type 2 profile into",
        "the ST25R3916 passive listener: UID, ATQA,",
        "SAK, READ / FAST_READ and GET_VERSION are",
        "answered from the saved memory. A phone or",
        "reader can read the emulated NDEF while",
        "the screen shows EMULATING.",
        "",
        "## Storage",
        "Profiles: loot/nfc/card-YYYYMMDD-HHMMSS.json",
        "Directory 0700, file 0600. Everything is",
        "local; nothing is uploaded.",
        "",
        "## Limits",
        "NFC-A only (no NFC-B/F/V). Type 2 user",
        "memory only: sector trailers, lock bits,",
        "PWD/PACK and configuration pages are not",
        "written. Emulation ignores password",
        "protected reads and does not implement",
        "Crypto1. Cloning overwrites the target's",
        "user memory; use blank tags you own.",
    ]


class NfcGhostScreen(Screen):
    title = "NFC Ghost"
    breadcrumb = "Field / NFC"
    arrow_aliases = False
    refresh_interval = 0.1

    def __init__(self, app):
        super().__init__(app)
        self.session = getattr(app, "nfc_session", None)
        self.card: dict | None = None
        self.source = ""
        self.profiles: list[Path] = nfc.list_profiles(app.paths)
        self.profile_index = -1
        self._last = 0.0
        self._now = 0.0
        self._pending_ndef = b""
        self._pending_label = ""
        self._pending_text = ""
        self._saved_path = ""
        if (self.session is not None and self.session.card
                and getattr(self.session, "running", False)):
            self.card = dict(self.session.card)
            self.source = "live"
        elif self.profiles:
            loaded = nfc.load_profile(self.profiles[0])
            if loaded is not None:
                self.card = loaded
                self.source = "saved"
                self.profile_index = 0
                app.nfc_card = loaded

    # -- lifecycle -------------------------------------------------------
    def on_enter(self) -> None:
        self._last = 0.0
        self.session = getattr(self.app, "nfc_session", None)
        if (self.session is not None and self.session.card
                and getattr(self.session, "running", False)):
            self.card = dict(self.session.card)
            self.source = "live"

    def on_removed(self) -> None:
        session = getattr(self.app, "nfc_session", None)
        if session is not None and session.running:
            session.stop()

    def _make_session(self):
        return nfc.NfcSession(self.app.paths, log=self.app.log)

    # -- input -----------------------------------------------------------
    def hints(self):
        session = self.session
        if session is not None and session.running:
            return [("x", "Stop"), ("esc", "Abort")]
        return [("x", "Scan"), ("c", "Clone"), ("e", "Emu"), ("esc", "Back")]

    def on_key(self, event) -> bool:
        key = event.key
        session = self.session
        running = bool(session is not None and session.running)
        if key == "esc":
            if running:
                self.app.confirm(
                    "Abort NFC Ghost",
                    "An NFC operation is active. Stop it and leave?",
                    "Abort", self._abort_and_back, danger=True)
            else:
                self.app.back()
            return True
        if key == "x":
            if running:
                self.app.confirm(
                    "Stop NFC Ghost", "Stop the NFC operation now?", "Stop",
                    self._stop, danger=True)
            else:
                self.app.confirm(
                    "Start NFC scan",
                    "Energize the ST25R3916 NFC field and read one "
                    "NFC-A / Type 2 card?\n\nPresent a card and keep it "
                    "steady on the Cap CC1101 antenna.",
                    "Scan", self._start_scan, danger=True)
            return True
        if key == "c":
            if running:
                self.app.toast("stop the current operation first")
                return True
            if not self._has_type2_card():
                self.app.toast("load a Type 2 / NTAG card first")
                return True
            self.app.confirm(
                "Clone card content",
                f"Write the saved Type 2 user memory of {self.card['uid']} "
                "to another tag?\n\nPlace an NDEF-formatted Type 2 tag with "
                "enough capacity on the antenna. Pages 4+ are overwritten; "
                "the target UID is not changed.",
                "Clone", self._start_clone, danger=True)
            return True
        if key == "t":
            if running:
                self.app.toast("stop the current operation first")
                return True
            self.app.prompt(
                "NDEF payload", "URL (http://, https://, www.) or text",
                self._pending_text, self._set_payload, max_len=200)
            return True
        if key == "e":
            if running:
                if getattr(session, "mode", "") == "emulate":
                    self.app.confirm(
                        "Stop emulation", "Stop emulating this card?", "Stop",
                        self._stop, danger=True)
                else:
                    self.app.toast("stop the current operation first")
                    return True
                return True
            if not self._has_type2_card():
                self.app.toast("only Type 2 / NTAG cards can be emulated")
                return True
            self.app.confirm(
                "Start emulation",
                f"Emulate {self.card['uid']} as a passive NFC-A Type 2 card?\n\n"
                "The ST25R3916 RF field stays active until you press E or "
                "Esc. A phone or reader can read the saved NDEF while "
                "EMULATING is shown.",
                "Emulate", self._start_emulate, danger=False)
            return True
        if key == "s":
            self._save_card()
            return True
        if key == "l":
            self._load_next_profile()
            return True
        if key == "o":
            if running:
                self.app.toast("stop the current operation first")
                return True
            from ..hardware import apps
            apps.launch(self.app, "RFID")
            return True
        if key in ("?", "h", "help"):
            self.app.push(TextScreen(self.app, "NFC Ghost help",
                                     _fit_words(), "NFC Ghost / Help"))
            return True
        return False

    def _has_type2_card(self) -> bool:
        self._sync_card(self._status())
        return bool(self.card and self.card.get("kind") == "type2"
                    and self.card.get("memory"))

    def _save_card(self) -> None:
        self._sync_card(self._status())
        if not self.card:
            self.app.toast("no card to save")
            return
        path = nfc.save_profile(self.app.paths, self.card)
        if not path:
            self.app.toast("could not save profile")
            return
        self._saved_path = path
        self.profiles = nfc.list_profiles(self.app.paths)
        self.source = "saved"
        self.app.log.event("nfc", "profile_saved", file=Path(path).name)
        self.app.toast("saved " + Path(path).name)
        self.app.invalidate()

    def _load_next_profile(self) -> None:
        if self.session is not None and self.session.running:
            self.app.toast("stop the current operation first")
            return
        self.profiles = nfc.list_profiles(self.app.paths)
        if not self.profiles:
            self.app.toast("no saved cards")
            return
        self.profile_index = (self.profile_index + 1) % len(self.profiles)
        loaded = nfc.load_profile(self.profiles[self.profile_index])
        if loaded is None:
            self.app.toast("profile could not be read")
            return
        self.card = loaded
        self.source = "saved"
        self.app.nfc_card = loaded
        self.app.toast(f"saved card {self.profile_index + 1}/"
                       f"{len(self.profiles)}")
        self.app.invalidate()

    def _set_payload(self, text: str) -> None:
        value = str(text or "").strip()
        if not value:
            self.app.toast("payload is empty")
            return
        try:
            ndef, label = nfc.encode_ndef_payload(value)
        except nfc.NfcError as exc:
            self.app.toast(str(exc)[:60])
            return
        self._pending_text = value
        self._pending_ndef = ndef
        self._pending_label = label
        preview = value if len(value) <= 54 else value[:53] + "…"
        self.app.confirm(
            "Write NDEF payload",
            f"Write {len(ndef)}-byte {label} record to a Type 2 tag?\n\n"
            f"{preview}\n\nPlace an NDEF-formatted Type 2 tag on the antenna. "
            "Pages 4+ of the tag will be overwritten.",
            "Write", self._start_write, danger=True)

    def _start_scan(self) -> None:
        if self.session is not None and self.session.running:
            return
        session = self._make_session()
        self.app.nfc_session = session
        self.session = session
        self._saved_path = ""
        if not session.start_scan(timeout=8.0):
            self.app.toast("NFC session already running")
            return
        self.app.toast("scanning NFC field…")
        self.app.invalidate()

    def _start_clone(self) -> None:
        if not self._has_type2_card():
            self.app.toast("load a Type 2 / NTAG card first")
            return
        session = self._make_session()
        self.app.nfc_session = session
        self.session = session
        if not session.start_clone(self.card, timeout=12.0):
            self.app.toast("could not start clone")
            return
        self.app.toast("place target tag on antenna…")
        self.app.invalidate()

    def _start_write(self) -> None:
        if not self._pending_ndef:
            self.app.toast("set a payload first")
            return
        session = self._make_session()
        self.app.nfc_session = session
        self.session = session
        if not session.start_write_ndef(self._pending_ndef,
                                        self._pending_label, timeout=12.0):
            self.app.toast("could not start write")
            return
        self.app.toast("place NDEF-formatted tag on antenna…")
        self.app.invalidate()

    def _start_emulate(self) -> None:
        if not self._has_type2_card():
            self.app.toast("only Type 2 / NTAG cards can be emulated")
            return
        session = self._make_session()
        self.app.nfc_session = session
        self.session = session
        if not session.start_emulate(self.card):
            self.app.toast("could not start emulation")
            return
        self.app.toast("emulating card · tap a reader")
        self.app.invalidate()

    def _stop(self) -> None:
        if self.session is not None:
            self.session.stop()
        self.app.toast("stopping…")
        self.app.invalidate()

    def _abort_and_back(self) -> None:
        if self.session is not None:
            self.session.stop()
        self.app.back()

    # -- ticks / status --------------------------------------------------
    def on_tick(self, now: float) -> bool:
        if now - self._last < 0.1:
            return False
        self._last = now
        self._now = now
        return True

    def _status(self) -> dict:
        if self.session is not None:
            status = self.session.snapshot()
        else:
            status = nfc.idle_status()
        if status.get("card") and status.get("running"):
            status["source"] = "live"
        else:
            status["card"] = None
            status["source"] = self.source
        return status

    def _sync_card(self, status: dict) -> dict | None:
        card = status.get("card")
        if card and status.get("running"):
            self.card = dict(card)
            self.source = "live"
            self.app.nfc_card = self.card
        if not self.card:
            return None
        return self.card

    def _accent(self, status: dict) -> tuple:
        state = str(status.get("state") or "idle")
        running = bool(status.get("running"))
        mode = str(status.get("mode") or "")
        if running:
            if mode == "emulate":
                return nfc_theme_accent(self._now, _HOT, theme.ACID)
            return nfc_theme_accent(self._now, _HOT, _VIOLET)
        if state == "done":
            return theme.ACID
        if state == "empty":
            return theme.AMBER
        if state == "failed":
            return theme.RED
        if state == "cancelled":
            return theme.AMBER
        if self.card:
            return _HOT
        return theme.TEXT_FAINT

    def _state_style(self, status: dict) -> tuple[str, tuple]:
        state = str(status.get("state") or "idle")
        running = bool(status.get("running"))
        mode = str(status.get("mode") or "")
        stage = str(status.get("stage") or "")
        if running:
            if stage in ("stopping",):
                return "STOPPING", theme.AMBER
            if stage == "waiting" or stage == "waiting for tag":
                return "WAITING", _VIOLET
            if mode == "scan":
                blink = int(self._now * 5) % 2 == 0
                return ("SCANNING" if blink else "PROBING",
                        _HOT if blink else _VIOLET)
            if mode == "clone":
                return "CLONING", _HOT
            if mode == "write":
                return "WRITING", _GOLD
            if mode == "emulate":
                return "EMULATING", nfc_theme_accent(self._now, theme.ACID,
                                                     _HOT)
            return "ACTIVE", _HOT
        if state == "done":
            return {"scan": "CARD READ", "clone": "CLONE OK",
                    "write": "WRITE OK"}.get(mode, "DONE"), theme.ACID
        if state == "empty":
            return "NO TAG", theme.AMBER
        if state == "failed":
            return "FAULT", theme.RED
        if state == "cancelled":
            return "STOPPED", theme.AMBER
        if self.card:
            return ("SAVED" if self.source == "saved" else "CARD READY"), _HOT
        return "IDLE", theme.TEXT_FAINT

    # -- drawing helpers -------------------------------------------------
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
                    outline=(24, 16, 36), pad: int = 4) -> str:
        fitted = c.fit(str(text), max_w, size, bold, mono=mono)
        width = c.text_width(fitted, size, bold, mono)
        bottom = y + (height if height is not None else size + 1)
        c.rect((x - pad, y - 1, min(right, x + width + pad), bottom),
               fill=(8, 7, 17), outline=outline)
        c.text((x, y), fitted, size, colour, bold=bold, mono=mono)
        return fitted

    # -- panels ----------------------------------------------------------
    def _draw_header(self, c: Canvas, status: dict) -> None:
        label, colour = self._state_style(status)
        x0, x1 = theme.PAD, theme.WIDTH - theme.PAD
        y = 20
        c.text((x0 + 1, y + 1), "NFC GHOST", 11, (76, 24, 62), bold=True)
        c.text((x0, y), "NFC GHOST", 11, _HOT, bold=True)
        title_w = c.text_width("NFC GHOST", 11, True)
        c.text((x0 + title_w + 7, y + 2), "// CARD CLONER", 7,
               theme.TEXT_DIM, bold=True)
        self._pill(c, x1, y, label, colour)
        card = self.card
        state = str(status.get("state") or "idle")
        error = str(status.get("error") or "")
        if error and state == "failed":
            line = "FAULT · " + error
            line_colour = theme.RED
        elif card:
            cap = int(card.get("capacity") or 0)
            source = "LIVE" if self.source == "live" else "SAVED"
            line = (f"{source} · UID {card.get('uid', '?')} · "
                    f"{card.get('type', 'NFC-A')}"
                    + (f" · {cap}B" if cap else ""))
            line_colour = theme.TEXT_FAINT
        else:
            line = "CAP CC1101 · ST25R3916 NFC · press x to scan"
            line_colour = theme.TEXT_FAINT
        c.text((x0, 34), c.fit(line, x1 - x0, 7, mono=True), 7,
               line_colour, mono=True)
        c.line((x0, 43, x1, 43), fill=theme.LINE_SOFT)

    def _card_label(self, status: dict) -> tuple[str, tuple]:
        state = str(status.get("state") or "idle")
        running = bool(status.get("running"))
        mode = str(status.get("mode") or "")
        stage = str(status.get("stage") or "")
        if running:
            if stage == "stopping":
                return "STOPPING", theme.AMBER
            if stage in ("waiting", "waiting for tag"):
                return "WAITING FOR TAG", _VIOLET
            if mode == "scan":
                return "SCANNING FIELD", _HOT
            if mode == "clone":
                return "CLONING PAGES", _HOT
            if mode == "write":
                return "WRITING NDEF", _GOLD
            if mode == "emulate":
                return "EMULATING", nfc_theme_accent(self._now, theme.ACID,
                                                     _HOT)
            return "ACTIVE", _HOT
        if state == "done":
            return {"scan": "CARD READ", "clone": "CLONE OK",
                    "write": "WRITE OK"}.get(mode, "DONE"), theme.ACID
        if state == "empty":
            return "NO TAG FOUND", theme.AMBER
        if state == "failed":
            return "FAULT", theme.RED
        if state == "cancelled":
            return "STOPPED", theme.AMBER
        if self.card:
            return ("SAVED CARD" if self.source == "saved" else "CARD READY"), _HOT
        return "NO CARD", theme.TEXT_DIM

    def _draw_card_panel(self, c: Canvas, box, status: dict) -> None:
        x0, y0, x1, y1 = box
        c.draw.rounded_rectangle((x0, y0, x1, y1), radius=6,
                                 fill=(9, 7, 16), outline=theme.LINE_SOFT)
        accent = self._accent(status)
        self._corners(c, box, _blend((28, 20, 38), accent, 0.55))
        c.text((x0 + 7, y0 + 4), "NFC // HF", 6, theme.TEXT_FAINT, bold=True)
        c.text((x1 - 7, y0 + 4), "13.56 MHz", 6, accent, anchor="ra",
               mono=True)
        cx = (x0 + x1) // 2
        cy = y0 + 46
        running = bool(status.get("running"))
        mode = str(status.get("mode") or "")
        stage = str(status.get("stage") or "")
        card = self.card
        # Field rings behind the card.
        if running and mode == "emulate":
            for index in range(3):
                phase = (self._now * 1.5 + index / 3.0) % 1.0
                radius = int(29 + phase * 15)
                colour = _blend((9, 7, 16),
                                nfc_theme_accent(self._now, theme.ACID, _HOT),
                                1.0 - phase * 0.85)
                c.draw.ellipse((cx - radius, cy - radius, cx + radius,
                                cy + radius), outline=colour)
        elif running and mode in ("scan", "clone", "write") and stage not in (
                "waiting", "waiting for tag"):
            phase = (self._now * 1.1) % 1.0
            radius = int(29 + phase * 14)
            colour = _blend((9, 7, 16), accent, (1.0 - phase) * 0.7)
            c.draw.ellipse((cx - radius, cy - radius, cx + radius,
                            cy + radius), outline=colour)
        elif card:
            radius = 35 + int(2 * math.sin(self._now * 3.0))
            c.draw.ellipse((cx - radius, cy - radius, cx + radius,
                            cy + radius),
                           outline=_blend((9, 7, 16), _VIOLET, 0.35))
        if running and mode in ("clone", "write") and stage not in (
                "waiting", "waiting for tag"):
            fraction = float(status.get("progress") or 0.0)
            c.draw.arc((cx - 45, cy - 45, cx + 45, cy + 45), -90,
                       -90 + 359.9 * max(0.0, min(1.0, fraction)),
                       fill=accent, width=2)

        card_w, card_h = 84, 52
        left = cx - card_w // 2
        top = cy - card_h // 2
        right = left + card_w
        bottom = top + card_h
        emulating = running and mode == "emulate"
        cloning = running and mode in ("clone", "write")
        if card:
            outline = _blend(_HOT, _VIOLET, 0.4)
            if emulating:
                outline = nfc_theme_accent(self._now, theme.ACID, _HOT)
            elif cloning:
                outline = accent
            fill = (20, 12, 34)
            c.draw.rounded_rectangle((left, top, right, bottom), radius=7,
                                     fill=fill, outline=outline,
                                     width=2 if (emulating or cloning) else 1)
            c.line((right - 26, top + 2, right - 2, top + 24),
                   fill=(31, 18, 50))
            c.line((right - 36, top + 2, right - 2, top + 34),
                   fill=(26, 15, 42))
            # EMV-style chip.
            chip_x, chip_y, chip_w, chip_h = left + 12, top + 17, 16, 13
            chip_col = _GOLD
            if cloning and int(self._now * 6) % 2:
                chip_col = theme.ACID
            c.draw.rounded_rectangle((chip_x, chip_y, chip_x + chip_w,
                                      chip_y + chip_h), radius=2,
                                     fill=chip_col, outline=(96, 72, 30))
            for offset in (4, 8):
                c.line((chip_x + 1, chip_y + offset,
                        chip_x + chip_w - 1, chip_y + offset),
                       fill=(116, 86, 38))
            for offset in (5, 10):
                c.line((chip_x + offset, chip_y + 1,
                        chip_x + offset, chip_y + chip_h - 1),
                       fill=(116, 86, 38))
            # Contactless waves.
            wx = right - 15
            wy = top + 19
            wave_col = (outline if not emulating else
                        nfc_theme_accent(self._now, theme.ACID, _PINK))
            for radius in (4, 8, 12):
                c.draw.arc((wx - radius, wy - radius, wx + radius,
                            wy + radius), -50, 50, fill=wave_col, width=2)
            c.text((left + 10, top + 4), "CINDER // NFC", 5, theme.TEXT_FAINT,
                   mono=True)
            uid_short = str(card.get("uid") or "").replace(":", " ")
            c.text((left + 10, bottom - 12),
                   c.fit(uid_short, card_w - 20, 6, mono=True), 6,
                   _blend(theme.TEXT_DIM, _PINK, 0.35), mono=True)
            # Scan sweep line across the card.
            if running and mode == "scan" and stage not in (
                    "waiting", "waiting for tag"):
                sweep = left + 4 + int((self._now * 70) % (card_w - 8))
                c.line((sweep, top + 2, sweep, bottom - 2),
                       fill=_PINK, width=1)
        else:
            c.draw.rounded_rectangle((left, top, right, bottom), radius=7,
                                     fill=(12, 9, 20),
                                     outline=(50, 40, 68))
            c.draw.rectangle((left + 12, top + 17, left + 28, top + 30),
                             outline=(66, 54, 82))
            for radius in (4, 8, 12):
                c.draw.arc((right - 15 - radius, top + 19 - radius,
                            right - 15 + radius, top + 19 + radius),
                           -50, 50, fill=(66, 54, 82))
            c.text((cx, cy + 3), "NO CARD", 9, theme.TEXT_FAINT, bold=True,
                   anchor="mm")
        label, colour = self._card_label(status)
        c.text((cx, y1 - 12), c.fit(label, x1 - x0 - 10, 8, True), 8,
               colour, bold=True, anchor="ma")

    def _draw_dossier(self, c: Canvas, box, status: dict) -> None:
        x0, y0, x1, y1 = box
        w = x1 - x0
        state = str(status.get("state") or "idle")
        running = bool(status.get("running"))
        mode = str(status.get("mode") or "")
        stage = str(status.get("stage") or "")
        c.draw.rounded_rectangle((x0, y0, x1, y1), radius=6,
                                 fill=(8, 7, 17), outline=theme.LINE_SOFT)
        for gx in range(x0 + 14, x1 - 4, 18):
            c.line((gx, y0 + 2, gx, y1 - 2), fill=(12, 9, 22))
        for gy in (y0 + 16, y0 + 32):
            c.line((x0 + 2, gy, x1 - 2, gy), fill=(10, 8, 19))
        card = self.card
        error = str(status.get("error") or "")
        message = str(status.get("message") or "")
        label = "TAG DOSSIER"
        label_colour = theme.TEXT_FAINT
        chip = "NO CARD"
        chip_colour = theme.TEXT_FAINT
        main_text = "NO CARD"
        main_colour = theme.AMBER
        lines: list[tuple[str, tuple, bool]] = [
            ("press x to scan NFC-A field", theme.TEXT_DIM, False),
            ("s = save · l = load saved", theme.TEXT_FAINT, False),
        ]
        if state == "failed" and not card:
            main_text = "NFC FAULT"
            main_colour = theme.RED
            chip = "FAULT"
            chip_colour = theme.RED
            lines = [(error or "NFC backend failed", theme.TEXT_DIM, False),
                     ("seat Cap CC1101 · power off first", theme.TEXT_FAINT,
                      False)]
        elif card:
            main_text = str(card.get("uid") or "?")
            main_colour = (_blend(_HOT, _VIOLET, 0.15) if running
                           else _HOT)
            if running and mode == "emulate":
                main_colour = nfc_theme_accent(self._now, theme.ACID, _HOT)
            cap = int(card.get("capacity") or 0)
            pages = int(card.get("pages") or 0)
            records = card.get("records") or []
            if card.get("type2"):
                chip = f"TYPE 2 · {cap}B" if cap else "TYPE 2"
                chip_colour = _GOLD
            else:
                chip = "UID ONLY"
                chip_colour = theme.AMBER
            if running and stage in ("waiting", "waiting for tag"):
                lines = [
                    (f"waiting for target tag · {mode}",
                     theme.TEXT_DIM, False),
                    ("place a Type 2 tag on the antenna",
                     theme.TEXT_FAINT, False),
                ]
            elif running and mode == "emulate":
                stats = status.get("stats") or {}
                lines = [
                    (f"{card.get('type', 'NFC-A')} · {pages} pages",
                     theme.TEXT_DIM, False),
                    (f"listening · {int(stats.get('frames') or 0)} frames"
                     f" · {int(stats.get('reads') or 0)} reads",
                     theme.ACID, True),
                ]
            elif running and mode in ("clone", "write"):
                lines = [
                    (f"{card.get('type', 'NFC-A')} · {pages} pages",
                     theme.TEXT_DIM, False),
                    (f"{int(status.get('pages_written') or 0)}/"
                     f"{int(status.get('pages_total') or 0)} pages written",
                     _GOLD if mode == "write" else _HOT, True),
                ]
            elif state == "failed":
                lines = [(card.get("type", "NFC-A"), theme.TEXT_DIM, False),
                         (error or "operation failed", theme.RED, False)]
            elif state == "cancelled":
                lines = [(card.get("type", "NFC-A"), theme.TEXT_DIM, False),
                         (message or "operation stopped", theme.AMBER,
                          False)]
            elif state == "done" and message:
                lines = [(card.get("type", "NFC-A"), theme.TEXT_DIM, False),
                         (message, theme.ACID, False)]
            else:
                summary = str(card.get("summary") or "")
                if not summary and records:
                    summary = str(records[0].get("value") or "")
                if summary:
                    lines = [(card.get("type", "NFC-A"), theme.TEXT_DIM,
                              False),
                             (summary, _PINK, True)]
                elif card.get("type2"):
                    lines = [(card.get("type", "NFC-A"), theme.TEXT_DIM,
                              False),
                             ("no NDEF records · raw memory read",
                              theme.TEXT_FAINT, False)]
                else:
                    lines = [(card.get("type", "NFC-A"), theme.TEXT_DIM,
                              False),
                             ("stock RFID app (o) for MIFARE dumps",
                              theme.TEXT_FAINT, False)]
        elif running:
            if stage in ("waiting", "waiting for tag"):
                main_text, main_colour = "WAITING", _VIOLET
                chip, chip_colour = "TARGET TAG", _VIOLET
                lines = [
                    ("place a Type 2 tag on the antenna",
                     theme.TEXT_DIM, False),
                    (f"mode {mode} · timeout active", theme.TEXT_FAINT,
                     False),
                ]
            else:
                main_text, main_colour = "SCANNING…", _HOT
                chip, chip_colour = "NFC-A", _HOT
                lines = [
                    ("energizing 13.56 MHz field", theme.TEXT_DIM, False),
                    ("present a card and hold steady", theme.TEXT_FAINT,
                     False),
                ]
        elif state == "empty":
            main_text, main_colour = "NO TAG", theme.AMBER
            chip, chip_colour = "EMPTY", theme.AMBER
            lines = [("no NFC-A card detected", theme.TEXT_DIM, False),
                     ("place card closer · press x to retry",
                      theme.TEXT_FAINT, False)]
        elif state == "failed":
            main_text, main_colour = "NFC FAULT", theme.RED
            lines = [(error or "NFC backend failed", theme.TEXT_DIM, False),
                     ("check Cap CC1101 seating", theme.TEXT_FAINT, False)]

        lw = c.text_width(label, 7, True) + 10
        c.rect((x0 + 4, y0 + 2, min(x1 - 4, x0 + 4 + lw), y0 + 10),
               fill=(8, 7, 17), outline=(24, 16, 36))
        c.text((x0 + 8, y0 + 3), label, 7, label_colour, bold=True)
        cw = c.text_width(chip, 7, True) + 10
        c.rect((x1 - 4 - cw, y0 + 2, x1 - 4, y0 + 10),
               fill=(8, 7, 17), outline=(24, 16, 36))
        c.text((x1 - 8, y0 + 3), chip, 7, chip_colour, bold=True,
               anchor="ra")
        self._plate_text(
            c, x0 + 11, y0 + 12, main_text, 11, main_colour, w - 22, x1 - 5,
            bold=True, mono=True, height=15,
            outline=_blend((24, 16, 36), main_colour, 0.55))
        for index, (text, colour, mono) in enumerate(lines[:2]):
            y = y0 + 32 + index * 9
            self._plate_text(
                c, x0 + 11, y, text, 7, colour, w - 20, x1 - 6, mono=mono,
                height=8, outline=(20, 14, 32))

    def _hex_rows(self, card: dict | None, running_emu: bool):
        if not card:
            return []
        try:
            memory = bytes.fromhex(str(card.get("memory") or ""))
        except ValueError:
            return []
        if len(memory) <= 16:
            return []
        user = memory[16:]
        groups = max(1, (len(user) + 15) // 16)
        group = int(self._now / 1.4) % groups if not running_emu else (
            int(self._now / 0.35) % groups)
        if running_emu:
            group = max(0, (int(self._now * 4) + len(user)) % groups)
        base = group * 16
        rows = []
        for offset in (base, base + 8):
            chunk = user[offset:offset + 8]
            if len(chunk) < 8:
                chunk = chunk.ljust(8, b"\x00")
            page = 4 + offset // 4
            rows.append((page, chunk))
        return rows

    def _draw_memory(self, c: Canvas, box, status: dict) -> None:
        x0, y0, x1, y1 = box
        accent = self._accent(status)
        c.draw.rounded_rectangle((x0, y0, x1, y1), radius=6,
                                 fill=(8, 7, 17), outline=theme.LINE_SOFT)
        self._corners(c, box, _blend((28, 20, 38), accent, 0.5))
        running = bool(status.get("running"))
        mode = str(status.get("mode") or "")
        state = str(status.get("state") or "idle")
        card = self.card
        chip = "STANDBY"
        if running and mode in ("clone", "write"):
            chip = (f"{int(status.get('pages_written') or 0):02d}/"
                    f"{int(status.get('pages_total') or 0):02d}")
        elif running and mode == "emulate":
            chip = f"TX {int((status.get('stats') or {}).get('frames') or 0):03d}"
        elif card and card.get("pages"):
            chip = f"{int(card.get('pages') or 0):02d} PAGES"
        c.text((x0 + 7, y0 + 2), "MEMORY X-RAY", 7, theme.TEXT_FAINT,
               bold=True)
        c.text((x1 - 7, y0 + 2), chip, 7,
               accent if running or card else theme.TEXT_FAINT,
               anchor="ra", mono=True)
        progress_value = float(status.get("progress") or 0.0)
        if state == "done":
            progress_value = 1.0
        if running and mode == "emulate":
            progress_value = (self._now * 1.3) % 1.0
        progress(c, x0 + 6, y0 + 10, x1 - x0 - 12, progress_value, accent)
        rows = self._hex_rows(card, running and mode == "emulate")
        if rows:
            row_colour = (nfc_theme_accent(self._now, theme.ACID, _PINK)
                          if running and mode == "emulate" else _CYAN)
            for index, (page, chunk) in enumerate(rows):
                y = y0 + 18 + index * 9
                text = f"{page:02X}  " + " ".join(f"{b:02X}" for b in chunk)
                self._plate_text(
                    c, x0 + 11, y, text, 7, row_colour, x1 - x0 - 20, x1 - 6,
                    mono=True, height=8, outline=(20, 14, 32))
        else:
            logs = status.get("logs") or []
            placeholders = [
                (str(logs[-2]) if len(logs) >= 2 else "NO MEMORY DUMP",
                 theme.TEXT_DIM, True),
                (str(logs[-1]) if logs else "press x to scan a Type 2 card",
                 theme.TEXT_FAINT, False),
            ]
            for index, (text, colour, mono) in enumerate(placeholders):
                y = y0 + 18 + index * 9
                self._plate_text(
                    c, x0 + 11, y, text, 7, colour, x1 - x0 - 20, x1 - 6,
                    mono=mono, height=8, outline=(20, 14, 32))
        pages = int((card or {}).get("pages") or 0)
        records = len((card or {}).get("records") or [])
        mode_label = {"scan": "SCAN", "clone": "CLONE", "write": "WRITE",
                      "emulate": "EMU"}.get(mode if running else "", "")
        if not mode_label:
            mode_label = "READY" if card else "IDLE"
        c.text((x0 + 6, y0 + 36), "PAGES", 6, theme.TEXT_FAINT)
        c.text((x0 + 6, y0 + 41), f"{pages:02d}", 8, accent, bold=True,
               mono=True)
        c.text((x0 + 56, y0 + 36), "REC", 6, theme.TEXT_FAINT)
        c.text((x0 + 56, y0 + 41), f"{records:02d}", 8,
               _PINK if records else theme.TEXT_DIM, bold=True, mono=True)
        c.text((x0 + 100, y0 + 36), "MODE", 6, theme.TEXT_FAINT)
        c.text((x0 + 100, y0 + 41), mode_label, 8,
               accent if running else theme.TEXT_DIM, bold=True)
        pct = f"{progress_value * 100:.0f}%"
        c.text((x1 - 6, y0 + 36), "PROGRESS", 6, theme.TEXT_FAINT,
               anchor="ra")
        c.text((x1 - 6, y0 + 41), pct, 8, accent, anchor="ra", bold=True,
               mono=True)

    def draw(self, c: Canvas) -> None:
        draw_top_bar(c, self.app, self)
        c.rect((0, theme.TOP_H, theme.WIDTH, theme.CONTENT_BOTTOM),
               fill=(5, 6, 13))
        for y in range(theme.TOP_H + 2, theme.CONTENT_BOTTOM, 4):
            c.line((0, y, theme.WIDTH, y), fill=(9, 7, 17))
        status = self._status()
        self._sync_card(status)
        self._draw_header(c, status)
        left = (theme.PAD, 44, 133, theme.CONTENT_BOTTOM - 2)
        top_right = (138, 44, theme.WIDTH - theme.PAD,
                     theme.CONTENT_BOTTOM - 58)
        bottom_right = (138, theme.CONTENT_BOTTOM - 54,
                        theme.WIDTH - theme.PAD, theme.CONTENT_BOTTOM - 2)
        self._draw_card_panel(c, left, status)
        self._draw_dossier(c, top_right, status)
        self._draw_memory(c, bottom_right, status)
        accent = self._accent(status)
        running = bool(status.get("running"))
        state = str(status.get("state") or "idle")
        if running:
            pulse = 0.28 + 0.24 * abs(math.sin(self._now * 5.2))
            c.draw.rounded_rectangle((3, 20, theme.WIDTH - 4,
                                      theme.CONTENT_BOTTOM - 1),
                                     radius=7, width=1,
                                     outline=_blend((5, 6, 13), _HOT, pulse))
        elif state == "done":
            c.draw.rounded_rectangle((3, 20, theme.WIDTH - 4,
                                      theme.CONTENT_BOTTOM - 1),
                                     radius=7, width=2,
                                     outline=_blend((8, 18, 12), theme.ACID,
                                                    0.75))
        elif state in ("failed", "empty", "cancelled"):
            c.draw.rounded_rectangle((3, 20, theme.WIDTH - 4,
                                      theme.CONTENT_BOTTOM - 1),
                                     radius=7, width=1,
                                     outline=_blend((5, 6, 13), accent, 0.65))
        self.right_hint = "? help"
        draw_bottom_bar(c, self, self.right_hint)


def nfc_theme_accent(now: float, left, right):
    """Return an alternating accent colour (kept tiny for testability)."""
    return left if int(now * 5) % 2 == 0 else right
