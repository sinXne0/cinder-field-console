"""Evil Portal screens: templates, options, capture loot and the run flow."""

from __future__ import annotations

import ipaddress

from ..hardware import attacklab, evilportal, radio
from .. import privacy
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_output


class EvilPortalScreen(ListScreen):
    title = "Evil Portal"
    breadcrumb = "Wi-Fi / Evil Portal"
    subtitle = "Captive portal + credential capture. Authorized testing only."

    def __init__(self, app, seed: dict | None = None):
        super().__init__(app)
        self.options = evilportal.normalise_options(app.paths, evilportal.load_options(app.paths))
        privacy.register_ssid(self.options.ap_name)
        if seed:
            if seed.get("ap_name"):
                self.options.ap_name = evilportal.clean_ssid(str(seed["ap_name"]))
            if seed.get("channel"):
                try:
                    self.options.channel = max(1, min(14, int(seed["channel"])))
                except (TypeError, ValueError):
                    pass
            if seed.get("target_ssid") is not None:
                self.options.target_ssid = str(seed.get("target_ssid") or "")
            if seed.get("target_bssid") is not None:
                self.options.target_bssid = str(seed.get("target_bssid") or "")
            if seed.get("deauth") is not None:
                self.options.deauth = bool(seed["deauth"])
            evilportal.save_options(app.paths, self.options)
        self._build()

    def on_enter(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def _build(self) -> None:
        templates = evilportal.discover_templates(self.app.paths)
        current = evilportal.template_from_path(self.app.paths, self.options.template)
        if current is None and templates:
            current = templates[0]
            self.options.template = str(current.path)
            if not self.options.ap_name:
                self.options.ap_name = current.ap_name or evilportal.DEFAULT_AP_NAME
                privacy.register_ssid(self.options.ap_name)
        status, detail = evilportal.readiness(sim=self.app.radio_sim)
        start_ok = status != "unavailable" and current is not None
        start_detail = (f"{current.name} · {self.options.duration}s"
                        if current else "template missing")
        if status == "degraded":
            start_detail = detail
        target = "off"
        if self.options.deauth and self.options.target_bssid:
            target = self.options.target_ssid or self.options.target_bssid
            target = f"{target} · deauth"
        verify = "off"
        if self.options.verify:
            verify = "on · " + (self.options.verify_iface or "auto")
        items = [
            MenuItem("Start portal", start_detail,
                     status=status if start_ok else "unavailable",
                     enabled=start_ok, reason=detail, icon="net",
                     meta={"active": True}),
            MenuItem("Template", current.name if current else "missing",
                     status="available" if current else "error", icon="code"),
            MenuItem("SSID", self.options.ap_name, status="available", icon="wifi"),
            MenuItem("Channel", f"ch{self.options.channel}", status="available",
                     icon="settings"),
            MenuItem("Gateway", self.options.gateway, status="available",
                     icon="net"),
            MenuItem("Duration", f"{self.options.duration}s", status="available",
                     icon="clock"),
            MenuItem("Interface", self.options.iface or "auto",
                     status="available", icon="usb"),
            MenuItem("Evil-twin target", target, status="available", icon="ir",
                     meta={"active": True}),
            MenuItem("Verify password", verify, status="available", icon="shield"),
            MenuItem("Password mode",
                     evilportal.password_mode_label(self.options.password_mode),
                     status="available", icon="settings"),
            MenuItem("Captured credentials",
                     f"{evilportal.credential_count(self.app.paths)} rows",
                     status="available", icon="logs"),
            MenuItem("Rogue AP options", "NAT / MAC filters", status="available",
                     icon="settings"),
            MenuItem("Custom template", "enter an HTML path", status="available",
                     icon="code"),
            MenuItem("Loot folder", str(evilportal.loot_root(self.app.paths)),
                     status="available", icon="logs"),
            MenuItem("Safety / legal", "authorized use", status="available",
                     icon="help"),
        ]
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Start portal":
            self._start()
        elif item.label == "Template":
            self.app.push(PortalTemplatesScreen(self.app, self.options, self._changed))
        elif item.label == "SSID":
            self.app.prompt("Evil Portal", "SSID", self.options.ap_name,
                            self._set_ssid, max_len=32)
        elif item.label == "Channel":
            self.app.prompt("Evil Portal", "Channel 1-14",
                            str(self.options.channel), self._set_channel)
        elif item.label == "Gateway":
            self.app.prompt("Evil Portal", "Gateway IPv4", self.options.gateway,
                            self._set_gateway, max_len=15)
        elif item.label == "Duration":
            self.app.prompt("Evil Portal", "Duration seconds 15-3600",
                            str(self.options.duration), self._set_duration)
        elif item.label == "Interface":
            self.app.push(PortalInterfacesScreen(self.app, self.options, self._changed))
        elif item.label == "Evil-twin target":
            self.app.push(PortalTargetsScreen(self.app, self.options, self._changed))
        elif item.label == "Verify password":
            self._toggle_verify()
        elif item.label == "Password mode":
            self._cycle_password_mode()
        elif item.label == "Captured credentials":
            self.app.push(PortalCredentialsScreen(self.app))
        elif item.label == "Rogue AP options":
            from .wifiops import RogueAPOptionsScreen
            self.app.push(RogueAPOptionsScreen(self.app))
        elif item.label == "Custom template":
            self.app.prompt("Evil Portal", "HTML file path", "",
                            self._set_custom_template, max_len=240)
        elif item.label == "Loot folder":
            self.app.push(TextScreen(self.app, "Evil Portal loot",
                                     self._loot_lines(), "Wi-Fi / Evil Portal / Loot"))
        elif item.label == "Safety / legal":
            self.app.push(TextScreen(self.app, "Evil Portal / Safety",
                                     _safety_lines(), "Wi-Fi / Evil Portal / Safety"))

    # -- option editing -------------------------------------------------
    def _changed(self) -> None:
        evilportal.save_options(self.app.paths, self.options)
        self._build()
        self.app.invalidate()

    def _set_ssid(self, text: str) -> None:
        value = evilportal.clean_ssid(text, "")
        if not value:
            self.app.toast("SSID cannot be empty")
            return
        self.options.ap_name = value
        self._changed()

    def _set_channel(self, text: str) -> None:
        try:
            value = int(text)
        except ValueError:
            self.app.toast("channel must be a number")
            return
        if not 1 <= value <= 14:
            self.app.toast("channel must be 1-14")
            return
        self.options.channel = value
        self._changed()

    def _set_gateway(self, text: str) -> None:
        value = text.strip()
        try:
            ipaddress.IPv4Address(value)
        except ValueError:
            self.app.toast("enter an IPv4 address")
            return
        if value not in evilportal.GATEWAYS:
            self.app.toast("use " + ", ".join(evilportal.GATEWAYS))
            return
        self.options.gateway = value
        self._changed()

    def _set_duration(self, text: str) -> None:
        try:
            value = int(text)
        except ValueError:
            self.app.toast("duration must be a number")
            return
        if not evilportal.MIN_DURATION <= value <= evilportal.MAX_DURATION:
            self.app.toast(f"duration must be {evilportal.MIN_DURATION}-"
                           f"{evilportal.MAX_DURATION}s")
            return
        self.options.duration = value
        self._changed()

    def _set_custom_template(self, text: str) -> None:
        template = evilportal.template_from_path(self.app.paths, text)
        if template is None:
            self.app.toast("cannot read that HTML file")
            return
        self.options.template = str(template.path)
        self.options.ap_name = template.ap_name or evilportal.DEFAULT_AP_NAME
        self._changed()

    def _toggle_verify(self) -> None:
        if self.options.verify:
            self.options.verify = False
            self.options.verify_iface = ""
            self._changed()
            return
        ap_iface = self.options.iface or radio.ap_iface()
        verify_iface = evilportal.spare_sta_iface(ap_iface)
        if not verify_iface:
            self.app.toast("needs a spare managed Wi-Fi interface")
            return
        self.options.verify = True
        self.options.verify_iface = verify_iface
        self._changed()

    def _cycle_password_mode(self) -> None:
        modes = list(evilportal.PASSWORD_MODES)
        try:
            index = modes.index(self.options.password_mode)
        except ValueError:
            index = 0
        self.options.password_mode = modes[(index + 1) % len(modes)]
        self._changed()

    def _loot_lines(self) -> list[str]:
        root = evilportal.loot_root(self.app.paths)
        lines = ["# Evil Portal loot", str(root), ""]
        try:
            files = sorted(path for path in root.rglob("*") if path.is_file())
        except OSError:
            files = []
        if not files:
            lines.append("empty")
        for path in files[-60:]:
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            lines.append(f"{path.name}  {size} bytes")
        lines += ["", "# credentials are plain CSV",
                  "Open Captured credentials or copy the",
                  "files off the device after the test."]
        return lines

    # -- run ------------------------------------------------------------
    def _start(self) -> None:
        status, detail = evilportal.readiness(sim=self.app.radio_sim)
        if status == "unavailable":
            self.app.toast(detail or "portal unavailable")
            return
        errors = evilportal.validate_options(self.app.paths, self.options)
        if errors:
            self.app.toast(errors[0])
            return
        target = (self.options.target_bssid
                  if (self.options.deauth or self.options.verify
                      or self.options.target_bssid) else "")
        purpose = (
            f"Start open AP {self.options.ap_name!r} on ch{self.options.channel} "
            f"for {self.options.duration}s and capture submitted form fields. "
            "Only use this with written permission. Loot stays local."
        )
        if self.options.deauth or self.options.target_bssid:
            purpose += f" Target BSSID {self.options.target_bssid}."
        if self.options.verify:
            if not evilportal.BSSID_RE.match(self.options.target_bssid or ""):
                self.app.toast("select a target BSSID before verifying")
                return
            purpose += " Verify captured passwords on a spare interface."
        for row in evilportal.ap_interfaces():
            if row.get("name") == self.options.iface and row.get("default"):
                purpose += " This adapter carries the default route; management may drop."
                break
        self.app.require_active(target, purpose, self._run, confirm_key="PORTAL",
                                confirm_label="Start")

    def _run(self) -> None:
        timeout = self.options.duration + 150
        if self.options.extend_on_activity:
            timeout += self.options.extended_duration
        run_output(self.app, "Evil Portal",
                   lambda job: evilportal.run(self.app.paths, self.options, job),
                   "Wi-Fi / Evil Portal", timeout=timeout)


class PortalTemplatesScreen(ListScreen):
    title = "Portal templates"
    breadcrumb = "Wi-Fi / Evil Portal / Templates"
    subtitle = "Pick a built-in page or point at your own HTML file."

    def __init__(self, app, options: evilportal.PortalOptions, on_pick):
        super().__init__(app)
        self.options = options
        self.on_pick = on_pick
        self._build()

    def _build(self) -> None:
        items = []
        for template in evilportal.discover_templates(self.app.paths):
            items.append(MenuItem(
                template.name, template.detail, status="available",
                icon="code", data=template,
            ))
        items.append(MenuItem("Custom HTML path", "type an absolute or data path",
                              status="available", icon="code", data=None))
        self.set_items(items, keep=False)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.data is None:
            self.app.prompt("Portal template", "HTML file path", "",
                            self._pick_path, max_len=240)
            return
        self._pick(item.data)

    def _pick_path(self, text: str) -> None:
        template = evilportal.template_from_path(self.app.paths, text)
        if template is None:
            self.app.toast("cannot read that HTML file")
            return
        self._pick(template)

    def _pick(self, template: evilportal.PortalTemplate) -> None:
        self.options.template = str(template.path)
        self.options.ap_name = template.ap_name or evilportal.DEFAULT_AP_NAME
        evilportal.save_options(self.app.paths, self.options)
        self.on_pick()
        self.app.back()


class PortalInterfacesScreen(ListScreen):
    title = "Portal interface"
    breadcrumb = "Wi-Fi / Evil Portal / Interface"
    subtitle = "Auto prefers a spare USB AP adapter."

    def __init__(self, app, options: evilportal.PortalOptions, on_pick):
        super().__init__(app)
        self.options = options
        self.on_pick = on_pick
        self._build()

    def _build(self) -> None:
        items = [MenuItem("Auto", "spare AP-capable adapter first",
                          status="available", icon="wifi", data="")]
        for row in evilportal.ap_interfaces():
            flags = []
            if row.get("usb"):
                flags.append("usb")
            if row.get("default"):
                flags.append("default")
            if row.get("monitor"):
                flags.append("monitor")
            detail = f"{row.get('type') or '?'} {row.get('driver') or ''}".strip()
            if flags:
                detail += " · " + ", ".join(flags)
            items.append(MenuItem(row.get("name") or "?", detail,
                                  status="available", icon="usb",
                                  data=row.get("name") or ""))
        self.set_items(items, keep=False)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        self.options.iface = str(item.data or "")
        if self.options.iface and self.options.verify:
            spare = evilportal.spare_sta_iface(self.options.iface)
            self.options.verify_iface = spare
            if not spare:
                self.options.verify = False
        evilportal.save_options(self.app.paths, self.options)
        self.on_pick()
        self.app.back()


class PortalTargetsScreen(ListScreen):
    title = "Evil-twin target"
    breadcrumb = "Wi-Fi / Evil Portal / Target"
    subtitle = "Selecting a real AP copies its SSID/channel and enables deauth."
    empty_text = "No cached WPA targets. Run Live scan first, or set the SSID manually."

    def __init__(self, app, options: evilportal.PortalOptions, on_pick):
        super().__init__(app)
        self.options = options
        self.on_pick = on_pick
        self._build()

    def _build(self) -> None:
        rows = (attacklab.sim_targets() if self.app.radio_sim else
                attacklab.targets(getattr(self.app, "recon_scanner", None)))
        items = [MenuItem("Off", "no deauth or SSID mirroring",
                          status="available", icon="ir", data=None)]
        for row in rows:
            detail = f"{row.detail}  {row.bssid}"
            items.append(MenuItem(row.display, detail, status="available",
                                  icon="wifi", data=row))
        self.set_items(items, keep=False)

    def refresh(self) -> None:
        self._build()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.data is None:
            self.options.deauth = False
            self.options.target_ssid = ""
            self.options.target_bssid = ""
        else:
            target = item.data
            self.options.deauth = True
            self.options.target_ssid = target.ssid or ""
            self.options.target_bssid = target.bssid or ""
            if target.ssid:
                self.options.ap_name = target.ssid
            if str(target.channel).isdigit():
                self.options.channel = max(1, min(14, int(target.channel)))
        evilportal.save_options(self.app.paths, self.options)
        self.on_pick()
        self.app.back()


class PortalCredentialsScreen(TextScreen):
    def __init__(self, app):
        super().__init__(app, "Captured credentials", [],
                         "Wi-Fi / Evil Portal / Credentials")
        self.reload()

    def reload(self) -> None:
        self.lines = evilportal.credential_lines(self.app.paths)
        self.top = max(0, len(self.lines) - self.visible())

    def hints(self):
        return [("up/down", "Scroll"), ("r", "Refresh"), ("esc", "Back")]

    def on_key(self, event) -> bool:
        if event.key == "r":
            self.reload()
            self.app.invalidate()
            return True
        return super().on_key(event)


def _safety_lines() -> list[str]:
    return [
        "# Evil Portal / authorized testing only",
        "",
        "This tool starts an open access point, serves a",
        "captive portal and records whatever a visitor",
        "submits. It can also deauth a real BSSID and",
        "check captured WPA passwords.",
        "",
        "Rules enforced by CINDER:",
        "  - explicit confirmation; type PORTAL to start",
        "  - scope check when a deauth target is selected",
        "  - credentials stay under /var/lib/cinder/loot",
        "  - remote admin pages need a random token",
        "  - the AP is stopped and the adapter restored",
        "  - Ctrl+X panic stop also tears the portal down",
        "",
        "Deauth needs a second, monitor-capable adapter.",
        "Password verification needs a spare managed",
        "interface; without one the portal only captures.",
        "",
        "Never run this against people or networks without",
        "written permission. Capturing credentials is",
        "illegal in many places when used without consent.",
    ]
