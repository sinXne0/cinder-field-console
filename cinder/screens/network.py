"""Network utilities with scope checks on every transmitting action."""

from __future__ import annotations

import urllib.parse

from ..hardware import net
from ..hardware.capability import run
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_argv, run_output


class NetworkScreen(ListScreen):
    title = "Network"
    breadcrumb = "Network"
    subtitle = "DNS is local. Ping, TCP, HTTP and traceroute are active and scoped."

    def on_enter(self) -> None:
        cap = self.app.caps["net"]
        items = [
            MenuItem("Ping host", "ACTIVE", status="available", icon="net"),
            MenuItem("DNS lookup", "local resolver", status="available", icon="net"),
            MenuItem("TCP port check", "ACTIVE", status="available", icon="shield"),
            MenuItem("HTTP HEAD", "ACTIVE", status="available", icon="net"),
            MenuItem("Traceroute", "ACTIVE", status="available", icon="net"),
            MenuItem("Scope check", "no traffic", status="available", icon="shield"),
            MenuItem("Interfaces", "ip addr", status="available", icon="usb"),
            MenuItem("Safety notes", "policy", status="available", icon="help"),
        ]
        if not cap.ok:
            for item in items:
                if item.label == "Interfaces" or item.label == "Safety notes" or item.label == "Scope check":
                    continue
                item.enabled = False
                item.reason = cap.detail or "network tools unavailable"
        self.set_items(items, keep=False)

    def refresh(self) -> None:
        self.on_enter()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Ping host":
            self.app.prompt("Ping", "Hostname or IP", "", self._ping)
        elif item.label == "DNS lookup":
            self.app.prompt("DNS lookup", "Hostname", "", self._dns)
        elif item.label == "TCP port check":
            self.app.prompt("TCP check", "host or host:port", "1.1.1.1:443", self._tcp)
        elif item.label == "HTTP HEAD":
            self.app.prompt("HTTP HEAD", "URL or hostname", "https://example.com", self._http)
        elif item.label == "Traceroute":
            self.app.prompt("Traceroute", "Hostname or IP", "", self._trace)
        elif item.label == "Scope check":
            self.app.prompt("Scope check", "Hostname or IP", "", self._scope)
        elif item.label == "Interfaces":
            run_output(self.app, "Interfaces",
                       lambda job: _lines(job, run(["ip", "addr"], timeout=3)[1].splitlines()),
                       "Network")
        elif item.label == "Safety notes":
            self.app.push(TextScreen(self.app, "Safety notes", SAFETY, "Network / Safety"))

    @staticmethod
    def _safe_target(text: str) -> str:
        value = str(text or "").strip()
        if (not value or value.startswith("-")
                or any(ch.isspace() or ord(ch) < 32 for ch in value)):
            return ""
        return value

    def _ping(self, target: str) -> None:
        target = self._safe_target(target)
        if not target:
            self.app.toast("Enter a hostname or IP (not an option)")
            return
        self.app.require_active(target, f"Send ICMP echo requests to {target}.",
                                lambda: run_argv(self.app, f"Ping {target}",
                                                 ["ping", "-c", "4", "-W", "2", "--", target],
                                                 "Network / Ping", timeout=20))

    def _dns(self, target: str) -> None:
        target = target.strip()
        if not target:
            return
        run_output(self.app, f"DNS {target}",
                   lambda job: _lines(job, net.resolve(target)), "Network / DNS")

    def _tcp(self, text: str) -> None:
        parsed = net.parse_target_port(text)
        if parsed is None:
            self.app.toast("Use host or host:port")
            return
        host, port = parsed
        self.app.require_active(
            host, f"Open a TCP connection to {host}:{port}.",
            lambda: run_output(self.app, f"TCP {host}:{port}", lambda job: _tcp_job(job, host, port),
                               "Network / TCP"),
        )

    def _http(self, text: str) -> None:
        text = text.strip()
        if not text or text.startswith("-"):
            self.app.toast("Use http(s)://host")
            return
        url = text if "://" in text else "https://" + text
        try:
            parsed = urllib.parse.urlparse(url)
            port = parsed.port
        except ValueError:
            self.app.toast("Invalid URL")
            return
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            self.app.toast("Use http:// or https:// with a hostname")
            return
        if port is not None and not 0 < port <= 65535:
            self.app.toast("Invalid port")
            return
        host = parsed.hostname
        self.app.require_active(host, f"Send an HTTP HEAD request to {url}.",
                                lambda: run_argv(self.app, "HTTP HEAD",
                                                 ["curl", "-sS", "-I", "--max-time", "12",
                                                  "--", url],
                                                 "Network / HTTP", timeout=18))

    def _trace(self, target: str) -> None:
        target = self._safe_target(target)
        if not target:
            self.app.toast("Enter a hostname or IP (not an option)")
            return
        self.app.require_active(target, f"Trace the route to {target}.",
                                lambda: run_argv(self.app, f"Traceroute {target}",
                                                 ["traceroute", "-w", "2", "-q", "1",
                                                  "-m", "12", "--", target],
                                                 "Network / Trace", timeout=60))

    def _scope(self, target: str) -> None:
        decision = self.app.scope.check(target.strip())
        self.app.push(TextScreen(self.app, "Scope check", [
            f"target   {target.strip() or '-'}",
            f"allowed  {decision.allowed}",
            f"reason   {decision.reason}",
            "",
            "# allowlist",
        ] + [f"  {entry}" for entry in self.app.settings.scope_allow], "Network / Scope"))


def _lines(job, lines):
    for line in lines:
        job.log(line)
    job.progress(1.0, "done")
    return 0


def _tcp_job(job, host, port):
    ok, text = net.tcp_check(host, port)
    job.log(("+ " if ok else "!") + text)
    job.progress(1.0, "done")
    return 0 if ok else 1


SAFETY = [
    "# default posture",
    "Every action in CINDER is passive",
    "unless its label says ACTIVE.",
    "",
    "# active actions",
    "Ping, TCP checks, HTTP HEAD and",
    "traceroute transmit packets. They",
    "require an explicit confirmation and",
    "the target must be inside the scope",
    "allowlist in Settings.",
    "",
    "# what is not here",
    "No spoofing, flooding, deauth,",
    "packet injection, credential capture",
    "or exfiltration helpers.",
    "",
    "# logs",
    "Each action and scope decision is",
    "written to the local session log.",
]
