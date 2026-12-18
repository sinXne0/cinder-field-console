"""LoRa / APRS screens for the Cap LoRa-1262."""

from __future__ import annotations

from ..hardware import apps, aprs, lora
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_output


def _session(app) -> lora.LoraSession:
    session = getattr(app, "lora_session", None)
    if session is None:
        session = lora.LoraSession(app.paths)
        app.lora_session = session
    return session


class LoraScreen(ListScreen):
    title = "LoRa / APRS"
    breadcrumb = "LoRa"
    subtitle = "SX1262 868-923 MHz text, APRS position beacons and GPS."

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._probe_reason = ""
        self._build()
        self.app.invalidate()

    def on_tick(self, now: float) -> bool:
        if super().on_tick(now):
            return True
        if int(now * 2) != int(getattr(self, "_last_tick", 0) * 2):
            self._last_tick = now
            self._build()
            return True
        return False

    def _build(self) -> None:
        session = _session(self.app)
        status = session.status()
        running = status["running"]
        items = []
        if running:
            items.append(MenuItem(
                "Radio", f"{status['frequency']} · {status['callsign']}",
                status="available", icon="net", meta={"active": True}))
            items.append(MenuItem(
                "Traffic", f"RX {status['rx']} · TX {status['tx']} · "
                f"{status['messages']} msgs", status="available", icon="logs"))
            items.append(MenuItem(
                "Last signal", f"RSSI {status['rssi']:.0f} dBm · "
                f"SNR {status['snr']:.1f} dB", status="available", icon="net"))
            items.append(MenuItem("Send message", "broadcast CINDER text",
                                  status="available", icon="ir",
                                  meta={"active": True}))
            items.append(MenuItem("Send direct", "callsign destination",
                                  status="available", icon="ir",
                                  meta={"active": True}))
            items.append(MenuItem("Inbox", f"{status['messages']} messages",
                                  status="available", icon="logs"))
            items.append(MenuItem("APRS beacon now", "GPS position",
                                  status="available", icon="net",
                                  meta={"active": True}))
            items.append(MenuItem(
                "Auto beacon", "on" if status["beacon"] else "off",
                status="available" if status["beacon"] else "unverified",
                icon="power", meta={"active": True}))
            items.append(MenuItem("Stop radio", "close SX1262",
                                  status="available", icon="power"))
        else:
            reason = status["error"] or getattr(self, "_probe_reason", "")
            if not reason:
                probe = session.radio.probe()
                reason = probe["reason"]
                self._probe_reason = reason
            detail = reason or "receive-only"
            if "0x43" in detail or "antenna" in detail.lower():
                detail = "cap missing"
            items.append(MenuItem(
                "Start radio", detail,
                status="available" if not reason or "ok" in reason else "degraded",
                icon="power"))
            items.append(MenuItem(
                "Hardware check", "SPI, GPIO, antenna",
                status="available", icon="shield"))
            items.append(MenuItem(
                "Inbox", f"{status['messages']} saved messages",
                status="available", icon="logs"))
            items.append(MenuItem(
                "How LoRa works", "regions + APRS", status="available",
                icon="help"))
        items += [
            MenuItem("Region", _region_text(session.settings),
                     status="available", icon="net"),
            MenuItem("Callsign / SSID", session.settings.source,
                     status="available", icon="settings"),
            MenuItem("Frequency", f"{session.settings.frequency / 1000:.3f} MHz",
                     status="available", icon="settings"),
            MenuItem("Diagnostics", "radio + settings",
                     status="available", icon="shield"),
            MenuItem("Official LoRa app", "stock Cap LoRa-1262 chat",
                     status="available", icon="power"),
        ]
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        session = _session(self.app)
        status = session.status()
        if item.label == "Official LoRa app":
            apps.launch(self.app, "LoRa")
            return
        if item.label == "Start radio":
            ok, message = session.start()
            if not ok:
                self.app.toast(message[:70])
            else:
                self.app.toast("LoRa receive started")
            self._build()
        elif item.label == "Stop radio":
            session.stop()
            self.app.toast("LoRa stopped")
            self._build()
        elif item.label == "Hardware check":
            self.app.push(TextScreen(self.app, "LoRa hardware",
                                     _hardware_lines(session), "LoRa / Hardware"))
        elif item.label == "Send message":
            self.app.prompt("LoRa send", "Message", "",
                            lambda text: self._ask_send(session, text))
        elif item.label == "Send direct":
            self.app.prompt("LoRa send", "Destination callsign", "",
                            lambda to: self._ask_direct(session, to))
        elif item.label == "Inbox":
            self.app.push(LoraInboxScreen(self.app, session))
        elif item.label == "APRS beacon now":
            if not status["running"]:
                self.app.toast("start the radio first")
                return
            self.app.require_active(
                "", "Transmit an APRS position beacon over LoRa with the "
                    "Cap LoRa-1262. This sends your GPS position on the "
                    "selected regional frequency.",
                lambda: self._beacon(session))
        elif item.label == "Auto beacon":
            if status["beacon"]:
                session.stop_beacon()
                self.app.toast("auto beacon stopped")
                self._build()
            else:
                self.app.prompt("APRS beacon", "Interval minutes",
                                str(session.settings.beacon_minutes),
                                lambda text: self._start_beacon(session, text))
        elif item.label == "Region":
            self.app.push(LoraRegionScreen(self.app, session))
        elif item.label == "Callsign / SSID":
            self.app.prompt("LoRa callsign", "Callsign or callsign-SSID",
                            session.settings.source,
                            lambda text: self._callsign(session, text))
        elif item.label == "Frequency":
            self.app.prompt("LoRa frequency", "kHz",
                            str(session.settings.frequency),
                            lambda text: self._frequency(session, text))
        elif item.label == "Diagnostics":
            self.app.push(TextScreen(self.app, "LoRa diagnostics",
                                     session.lines(), "LoRa / Diagnostics"))
        elif item.label == "How LoRa works":
            self.app.push(TextScreen(self.app, "LoRa / APRS", _help_lines(),
                                     "LoRa / Help"))

    def _ask_send(self, session, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        self.app.require_active(
            "", f"Transmit a LoRa text message ({len(text)} chars) from "
                f"{session.settings.source}.",
            lambda: self._send_text(session, text, None))

    def _ask_direct(self, session, to: str) -> None:
        to = (to or "").strip().upper()
        if not to:
            return
        self.app.prompt("LoRa direct", f"Message to {to}", "",
                        lambda text: self._ask_direct_text(session, to, text))

    def _ask_direct_text(self, session, to: str, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        self.app.require_active(
            "", f"Transmit a LoRa text message to {to} from "
                f"{session.settings.source}.",
            lambda: self._send_text(session, text, to))

    def _send_text(self, session, text: str, to: str | None) -> None:
        def work(job):
            job.log(f"$ TX {session.settings.frequency / 1000:.3f} MHz "
                    f"{session.settings.source}"
                    + (f" > {to}" if to else ""))
            try:
                airtime = session.send_text(text, to)
            except Exception as exc:
                job.log(f"!{exc}")
                job.progress(1.0, "failed")
                return 1
            job.log(f"+ sent in {airtime:.2f}s")
            job.progress(1.0, "done")
            return 0

        run_output(self.app, "LoRa send", work, "LoRa / Send", timeout=20)

    def _beacon(self, session) -> None:
        def work(job):
            try:
                airtime = session.send_aprs()
            except Exception as exc:
                job.log(f"!{exc}")
                job.progress(1.0, "failed")
                return 1
            job.log(f"+ APRS beacon sent in {airtime:.2f}s")
            job.progress(1.0, "done")
            return 0

        run_output(self.app, "APRS beacon", work, "LoRa / APRS", timeout=20)

    def _start_beacon(self, session, text: str) -> None:
        try:
            minutes = max(1, min(120, int(text.strip() or "10")))
        except ValueError:
            self.app.toast("minutes must be a number")
            return
        self.app.require_active(
            "", f"Start automatic APRS beacons every {minutes} minutes. "
                "Each beacon transmits the current GPS position over LoRa.",
            lambda: self._do_start_beacon(session, minutes))

    def _do_start_beacon(self, session, minutes: int) -> None:
        if not session.running:
            ok, message = session.start()
            if not ok:
                self.app.toast(message[:70])
                return
        session.start_beacon(minutes)
        self.app.toast(f"APRS beacon every {minutes} min")
        self._build()

    def _callsign(self, session, text: str) -> None:
        value = (text or "").strip().upper()
        try:
            call, ssid = aprs._callsign(value)
        except aprs.AprsError as exc:
            self.app.toast(str(exc))
            return
        session.settings.callsign = call
        session.settings.ssid = ssid
        lora.save_settings(self.app.paths, session.settings)
        self.app.toast(f"callsign {session.settings.source}")
        self._build()

    def _frequency(self, session, text: str) -> None:
        try:
            khz = int(float(text.strip()) * (1000 if "." in text else 1))
        except ValueError:
            self.app.toast("frequency must be kHz")
            return
        profile = session.settings.profile
        if not profile.contains(khz):
            self.app.toast(f"{khz} kHz outside {profile.code} ({profile.mhz} MHz)")
            return
        session.settings.frequency_khz = khz
        lora.save_settings(self.app.paths, session.settings)
        if session.running:
            session.stop()
            ok, message = session.start()
            if not ok:
                self.app.toast(message[:70])
        self.app.toast(f"{khz / 1000:.3f} MHz")
        self._build()


class LoraRegionScreen(ListScreen):
    title = "LoRa region"
    breadcrumb = "LoRa / Region"
    subtitle = "Only profiles that fit the cap's 868-923 MHz front end."

    def __init__(self, app, session: lora.LoraSession):
        super().__init__(app)
        self.session = session
        self._build()

    def _build(self) -> None:
        items = []
        current = self.session.settings.region
        for region in lora.REGIONS:
            items.append(MenuItem(
                region.code,
                f"{region.mhz} MHz · {region.power_dbm} dBm"
                + (f" · {region.duty_permille / 10:.1f}% duty"
                   if region.duty_permille < 1000 else ""),
                status="available" if region.code == current else "unverified",
                icon="net", data=region.code))
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        code = item.data
        self.session.settings.region = code
        self.session.settings.frequency_khz = 0
        lora.save_settings(self.app.paths, self.session.settings)
        if self.session.running:
            self.session.stop()
            ok, message = self.session.start()
            if not ok:
                self.app.toast(message[:70])
                return
        self.app.toast(f"region {code}")
        self.app.back()


class LoraInboxScreen(ListScreen):
    title = "LoRa inbox"
    breadcrumb = "LoRa / Inbox"
    subtitle = "Received CINDER text, APRS positions and raw packets."

    def __init__(self, app, session: lora.LoraSession):
        super().__init__(app)
        self.session = session
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_tick(self, now: float) -> bool:
        if super().on_tick(now):
            return True
        if int(now) != int(getattr(self, "_last", 0)):
            self._last = now
            self._build()
            return True
        return False

    def _build(self) -> None:
        messages = list(reversed(self.session.messages[-80:]))
        items = []
        for message in messages:
            detail = message.text.replace("\n", " ")[:42]
            label = f"{message.when} {message.source}"
            if message.kind == "aprs" and message.lat is not None:
                detail = f"{message.lat:.4f},{message.lon:.4f} {detail}"
            items.append(MenuItem(
                label, detail,
                status="available" if message.kind != "sent" else "verified",
                icon="ir" if message.kind in ("text", "sent") else "net",
                data=message))
        if not items:
            items = [MenuItem("No messages", "receive or send one",
                              status="unverified", icon="logs", enabled=False)]
        items.append(MenuItem("Clear inbox", f"{len(messages)} messages",
                              status="available", icon="power"))
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Clear inbox":
            self.session.messages.clear()
            self._build()
            return
        message = item.data
        if message is None:
            return
        lines = [
            f"# {message.kind} from {message.source}",
            f"time     {message.when}",
            f"rssi     {message.rssi:.1f} dBm",
            f"snr      {message.snr:.1f} dB",
        ]
        if message.lat is not None:
            lines.append(f"position {message.lat:.6f}, {message.lon:.6f}")
        lines += ["", message.text]
        self.app.push(TextScreen(self.app, "Message", lines, "LoRa / Message"))


def _region_text(settings: lora.LoraSettings) -> str:
    profile = settings.profile
    return f"{profile.code} · {settings.frequency / 1000:.3f} MHz"


def _hardware_lines(session: lora.LoraSession) -> list[str]:
    probe = session.radio.probe()
    lines = ["# Cap LoRa-1262 hardware", ""]
    lines.append(f"SPI        {'ok' if probe['spi'] else 'missing'} "
                 f"({probe['spi_path']})")
    lines.append(f"GPIO       {'ok' if probe['gpio'] else 'missing'}")
    lines.append(f"python     {'ok' if probe.get('python') else 'missing'}")
    lines.append(f"antenna    {'ok' if probe['antenna'] else 'missing'} "
                 "(I2C 0x43)")
    lines.append(f"EXT 5V     {'ok' if probe['power'] else 'missing'}")
    lines.append(f"ready      {probe['ready']}")
    lines.append(f"reason     {probe['reason']}")
    lines += ["", "# notes",
              "The antenna switch must answer at I2C 0x43.",
              "If it is missing, reseat the cap and check EXT 5V.",
              "The radio uses /dev/spidev0.1 and GPIO 22/23/26."]
    return lines


def _help_lines() -> list[str]:
    return [
        "# LoRa / APRS",
        "The Cap LoRa-1262 is an SX1262 that",
        "tunes 868-923 MHz.  CINDER only offers",
        "regional profiles inside that range.",
        "",
        "Text messages use a small CINDER frame:",
        "  CINDER|<source>|<text>",
        "or",
        "  CINDER|<source>><destination>|<text>",
        "",
        "APRS beacons are AX.25 UI frames with",
        "an uncompressed position report and the",
        "current GPS fix from gpsd or the phone",
        "GPS page in Recon -> Wardrive.",
        "",
        "Starting the radio is receive-only.  Every",
        "transmit requires an explicit confirmation.",
        "",
        "APRS over LoRa is not the same as FM APRS",
        "on 144.390 MHz; both ends must use LoRa.",
        "",
        "Defaults: SF12, BW125, CR4/5, sync 0x34,",
        "20-symbol preamble, +22 dBm maximum.",
    ]
