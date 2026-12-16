"""NetPoison: IPv6 RA/DHCPv6, WPAD rebinding lab and SMB relay chain.

Active layer-2 actions stay on the wired LAN interface and always go through
scope + explicit confirmation.  All files are written under
``/var/lib/cinder/loot/netpoison`` (or the LAN Ops loot directory for scans
started from there).
"""

from __future__ import annotations

from ..hardware import lanops, netpoison
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .loot import LootScreen
from .run import run_output

BREADCRUMB = "Network / NetPoison"
RELAY_BREADCRUMB = "Network / NetPoison / Relay"

SAFETY = [
    "# NetPoison safety",
    "Authorized lab networks only.",
    "",
    "# active senders",
    "Rogue IPv6 RA (scapy), DHCPv6 DNS",
    "(dnsmasq), WPAD / DNS rebinding",
    "(dnsmasq + PAC server), Responder",
    "poison and SMB relay all send",
    "packets. Each one needs scope and",
    "an explicit confirmation.",
    "",
    "# passive",
    "NTLM hash export only reads local",
    "loot and writes hashcat files.",
    "",
    "# cleanup",
    "DHCPv6 adds a temporary ::1/64",
    "address and removes it on stop.",
    "dnsmasq and the PAC server are",
    "stopped when the job ends/cancels.",
    "",
    "# output",
    "/var/lib/cinder/loot/netpoison",
    "keeps configs, logs and hash files.",
]


def hash_export_lines(result: dict) -> list[str]:
    lines = [
        "# NTLM hashes",
        f"found {result['count']} ({result['v2']} v2 / {result['v1']} v1)",
        "",
    ]
    entries = result.get("entries", [])
    if not entries:
        lines += [
            "No NTLMv1/NTLMv2 hashes in loot.",
            "Run Responder poison or analyze first.",
        ]
    for item in entries[:30]:
        domain = item.get("domain") or ""
        user = item.get("username") or "-"
        who = f"{domain}\\{user}" if domain else user
        lines.append(f"NTLMv{item['version']} {who}")
        lines.append(f"  {item['hash']}")
    if len(entries) > 30:
        lines.append(f"... {len(entries) - 30} more")
    lines += ["", "# hashcat"]
    outputs = result.get("outputs", {})
    if outputs:
        for mode, path in outputs.items():
            lines.append(f"-m {mode}  {path}")
    else:
        lines.append("no hashcat files written")
    return lines


def push_hash_export(app) -> None:
    result = netpoison.export_hashes(app.paths)
    app.push(TextScreen(app, "NTLM hashes", hash_export_lines(result),
                        BREADCRUMB))


class NetPoisonScreen(ListScreen):
    title = "NetPoison"
    breadcrumb = BREADCRUMB
    subtitle = "IPv6 RA/DHCPv6, WPAD lab, NTLM export and SMB relay."

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        st = lanops.status()
        tools = netpoison.available()
        link = bool(st["name"]) and bool(st["carrier"])
        link_reason = "" if link else "connect the Ethernet cable"
        scapy = bool(tools.get("scapy"))
        dnsmasq = bool(tools.get("dnsmasq"))
        responder = bool(tools.get("responder"))
        ra_detail = ("fd00:c1::/64 · 60s · M/O flags" if link and scapy
                     else link_reason or "scapy missing")
        dhcpv6_detail = ("fd00:c1::/64 · ::100-::1ff" if link and dnsmasq
                         else link_reason or "dnsmasq missing")
        wpad_detail = ("wpad + rebind.test · PAC :80"
                       if link and dnsmasq
                       else link_reason or "dnsmasq missing")
        relay_detail = (
            f"candidates · Responder · "
            f"{'ntlmrelayx' if netpoison.relay_tool() else 'relay missing'}"
        )
        items = [
            MenuItem("Status", st["detail"],
                     status="available" if link else "degraded",
                     icon="shield", data={"status": True}),
            MenuItem("Rogue IPv6 RA", ra_detail,
                     status="available" if link and scapy else "unavailable",
                     enabled=link and scapy,
                     reason=link_reason or ("" if scapy else "scapy missing"),
                     icon="net", data={"ra": True}, meta={"active": True}),
            MenuItem("DHCPv6 DNS", dhcpv6_detail,
                     status="available" if link and dnsmasq else "unavailable",
                     enabled=link and dnsmasq,
                     reason=link_reason or ("" if dnsmasq else "dnsmasq missing"),
                     icon="net", data={"dhcpv6": True}, meta={"active": True}),
            MenuItem("WPAD / DNS rebind", wpad_detail,
                     status="available" if link and dnsmasq else "unavailable",
                     enabled=link and dnsmasq,
                     reason=link_reason or ("" if dnsmasq else "dnsmasq missing"),
                     icon="net", data={"wpad": True}, meta={"active": True}),
            MenuItem("SMB relay chain", relay_detail,
                     status="available", icon="shield",
                     data={"relay": True}),
            MenuItem("Responder poison", "LLMNR/NBT-NS/mDNS · NTLMv2 capture",
                     status="available" if link and responder else "unavailable",
                     enabled=link and responder,
                     reason=link_reason or ("" if responder
                                            else "responder missing"),
                     icon="shield", data={"responder": True},
                     meta={"active": True}),
            MenuItem("Export NTLM hashes", "loot -> hashcat 5600/5500",
                     status="available", icon="logs",
                     data={"export": True}),
            MenuItem("Loot", "NetPoison output + captures",
                     status="available", icon="logs", data={"loot": True}),
            MenuItem("Safety notes", "scope + confirmation", status="available",
                     icon="help", data={"safety": True}),
        ]
        self.subtitle = (f"{st['detail']} · IPv6 RA, WPAD lab and SMB relay"
                         if link else "No Ethernet interface")
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        data = item.data if isinstance(item.data, dict) else {}
        st = lanops.status()
        if data.get("status"):
            self.app.push(TextScreen(self.app, "NetPoison status",
                                     netpoison.status_lines(self.app.paths),
                                     BREADCRUMB))
            return
        if data.get("loot"):
            self.app.push(LootScreen(self.app))
            return
        if data.get("safety"):
            self.app.push(TextScreen(self.app, "NetPoison safety", SAFETY,
                                     BREADCRUMB))
            return
        if data.get("export"):
            push_hash_export(self.app)
            return
        if data.get("relay"):
            self.app.push(NetPoisonRelayScreen(self.app))
            return
        if data.get("ra"):
            self._prompt_ra(st)
            return
        if data.get("dhcpv6"):
            self._prompt_dhcpv6(st)
            return
        if data.get("wpad"):
            self._prompt_wpad(st)
            return
        if data.get("responder"):
            self._responder(st)

    # -- rogue IPv6 RA ---------------------------------------------------
    def _prompt_ra(self, st: dict) -> None:
        self.app.prompt("Rogue IPv6 RA", "Duration seconds (5-600)", "60",
                        lambda text: self._start_ra(text.strip(), st))

    def _start_ra(self, text: str, st: dict) -> None:
        try:
            seconds = max(5, min(600, int(text)))
        except ValueError:
            self.app.toast("seconds must be a number")
            return
        target = st["cidr"] or st["network"]
        name = st["name"]
        self.app.require_active(
            target,
            f"Send rogue IPv6 router advertisements on {name} for {seconds}s "
            "(prefix fd00:c1::/64, link-local DNS, M/O flags).",
            lambda: run_output(
                self.app, "IPv6 RA",
                lambda job: netpoison.send_ra(job, name, duration=seconds),
                BREADCRUMB, timeout=seconds + 5),
            confirm_key="RA")

    # -- DHCPv6 DNS ------------------------------------------------------
    def _prompt_dhcpv6(self, st: dict) -> None:
        self.app.prompt("DHCPv6 DNS", "Duration seconds (5-600)", "120",
                        lambda text: self._start_dhcpv6(text.strip(), st))

    def _start_dhcpv6(self, text: str, st: dict) -> None:
        try:
            seconds = max(5, min(600, int(text)))
        except ValueError:
            self.app.toast("seconds must be a number")
            return
        target = st["cidr"] or st["network"]
        name = st["name"]
        self.app.require_active(
            target,
            f"Run a rogue DHCPv6 DNS server on {name} for {seconds}s: "
            "prefix fd00:c1::/64, addresses ::100-::1ff, DNS set to the "
            "server address with RDNSS/RA enabled.",
            lambda: run_output(
                self.app, "DHCPv6 DNS",
                lambda job: netpoison.run_dhcpv6(
                    job, self.app.paths, name, duration=seconds),
                BREADCRUMB, timeout=seconds + 8),
            confirm_key="DHCPV6")

    # -- WPAD / DNS rebinding lab ----------------------------------------
    def _prompt_wpad(self, st: dict) -> None:
        initial = st["ipv4"] or "192.168.1.10"
        self.app.prompt("WPAD / DNS rebind", "Advertised IPv4 address",
                        initial, lambda text: self._start_wpad(text.strip(), st))

    def _start_wpad(self, ip: str, st: dict) -> None:
        try:
            plan = netpoison.wpad_plan(st["name"], ip)
        except ValueError as exc:
            self.app.toast(str(exc))
            return
        target = st["cidr"] or st["network"]
        name = st["name"]
        self.app.require_active(
            target,
            f"Run the DNS/WPAD rebinding lab on {name} for 120s: dnsmasq "
            f"answers wpad and {plan['domain']} with {plan['ip']} (local TTL 1) "
            "and serves a PAC file on :80 pointing at a lab proxy.",
            lambda: run_output(
                self.app, "WPAD lab",
                lambda job: netpoison.run_wpad(
                    job, self.app.paths, name, plan["ip"],
                    domain=plan["domain"], duration=120),
                BREADCRUMB, timeout=128),
            confirm_key="WPAD")

    # -- Responder -------------------------------------------------------
    def _responder(self, st: dict) -> None:
        target = st["cidr"] or st["network"]
        self.app.require_active(
            target,
            f"Run Responder on {st['name']}: poison LLMNR/NBT-NS/mDNS and "
            f"capture NTLM hashes on {target or 'the local segment'}.",
            lambda: run_output(
                self.app, "Responder",
                lambda job: lanops.responder(job, st["name"], self.app.paths),
                BREADCRUMB, timeout=305),
            confirm_key="POISON")


class NetPoisonRelayScreen(ListScreen):
    title = "SMB relay chain"
    breadcrumb = RELAY_BREADCRUMB
    subtitle = "Candidates, Responder capture, NTLM export and ntlmrelayx."

    def __init__(self, app):
        super().__init__(app)
        self.socks = True

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        st = lanops.status()
        tools = netpoison.available()
        link = bool(st["name"]) and bool(st["carrier"])
        link_reason = "" if link else "connect the Ethernet cable"
        relay_path, hosts = netpoison.latest_relay_candidates(self.app.paths)
        relay_bin = netpoison.relay_tool()
        nxc = bool(tools.get("nxc"))
        responder = bool(tools.get("responder"))
        if not relay_bin:
            relay_reason = "impacket ntlmrelayx missing"
        elif relay_path is None:
            relay_reason = "run relay candidates first"
        else:
            relay_reason = ""
        relay_ok = link and bool(relay_bin) and relay_path is not None and bool(hosts)
        if not link:
            relay_reason = link_reason
        relay_detail = (f"{len(hosts)} targets · {relay_path.name}"
                        if relay_path is not None and hosts
                        else relay_reason or "no relay targets")
        mode = "SOCKS proxy (-socks)" if self.socks else "direct relay"
        items = [
            MenuItem("Chain overview", "status, tools, hashes and steps",
                     status="available", icon="shield",
                     data={"overview": True}),
            MenuItem("Find relay candidates", "nxc SMB signing check",
                     status="available" if link and nxc else "unavailable",
                     enabled=link and nxc,
                     reason=link_reason or ("" if nxc else "nxc missing"),
                     icon="net", data={"candidates": True},
                     meta={"active": True}),
            MenuItem("Responder poison", "LLMNR/NBT-NS/mDNS · NTLMv2 capture",
                     status="available" if link and responder else "unavailable",
                     enabled=link and responder,
                     reason=link_reason or ("" if responder
                                            else "responder missing"),
                     icon="shield", data={"responder": True},
                     meta={"active": True}),
            MenuItem("Export NTLM hashes", "loot -> hashcat 5600/5500",
                     status="available", icon="logs",
                     data={"export": True}),
            MenuItem("Relay mode", mode, status="available", icon="settings",
                     data={"mode": True}),
            MenuItem("Start SMB relay", relay_detail,
                     status="available" if relay_ok else "unavailable",
                     enabled=relay_ok, reason=relay_reason, icon="power",
                     data={"relay": True}, meta={"active": True}),
            MenuItem("Relay targets",
                     f"{len(hosts)} hosts · {relay_path.name}"
                     if relay_path is not None and hosts else "none yet",
                     status="available" if hosts else "unavailable",
                     enabled=bool(hosts), reason="" if hosts else "no candidates",
                     icon="logs", data={"targets": True}),
            MenuItem("Loot", "NetPoison output + captures",
                     status="available", icon="logs", data={"loot": True}),
        ]
        self.subtitle = (f"{st['detail']} · {len(hosts)} relay candidates"
                         if link else "No Ethernet interface")
        self.set_items(items, keep=True)

    def on_activate(self, item: MenuItem) -> None:
        data = item.data if isinstance(item.data, dict) else {}
        st = lanops.status()
        if data.get("overview"):
            self.app.push(TextScreen(
                self.app, "SMB relay chain", netpoison.chain_lines(self.app.paths),
                RELAY_BREADCRUMB))
            return
        if data.get("loot"):
            self.app.push(LootScreen(self.app))
            return
        if data.get("export"):
            push_hash_export(self.app)
            return
        if data.get("mode"):
            self.socks = not self.socks
            self.refresh()
            self.app.toast("relay mode: " + ("SOCKS proxy" if self.socks
                                             else "direct"))
            return
        if data.get("targets"):
            relay_path, hosts = netpoison.latest_relay_candidates(self.app.paths)
            lines = [f"# {relay_path}" if relay_path else "# no relay list"]
            lines += ["", *hosts]
            self.app.push(TextScreen(self.app, "Relay targets", lines,
                                     RELAY_BREADCRUMB))
            return
        if data.get("candidates"):
            self._prompt_candidates(st)
            return
        if data.get("responder"):
            self._responder(st)
            return
        if data.get("relay"):
            self._start_relay(st)

    def _prompt_candidates(self, st: dict) -> None:
        default = st["network"] or st["cidr"]
        self.app.prompt("Relay candidates", "Target host or CIDR", default,
                        lambda text: self._start_candidates(text.strip(), st))

    def _start_candidates(self, target: str, st: dict) -> None:
        if not target:
            self.app.toast("target required")
            return
        self.app.require_active(
            target,
            f"Check SMB signing on {target} and write a relay-candidate list.",
            lambda: run_output(
                self.app, "Relay candidates",
                lambda job: lanops.relay_candidates(job, target, self.app.paths),
                RELAY_BREADCRUMB, timeout=125))

    def _responder(self, st: dict) -> None:
        target = st["cidr"] or st["network"]
        self.app.require_active(
            target,
            f"Run Responder on {st['name']}: poison LLMNR/NBT-NS/mDNS and "
            f"capture NTLM hashes on {target or 'the local segment'}.",
            lambda: run_output(
                self.app, "Responder",
                lambda job: lanops.responder(job, st["name"], self.app.paths),
                RELAY_BREADCRUMB, timeout=305),
            confirm_key="POISON")

    def _start_relay(self, st: dict) -> None:
        relay_path, hosts = netpoison.latest_relay_candidates(self.app.paths)
        if relay_path is None or not hosts:
            self.app.toast("run relay candidates first")
            return
        target = st["cidr"] or st["network"] or hosts[0]
        mode = "SOCKS proxy" if self.socks else "direct"
        self.app.require_active(
            target,
            f"Start impacket ntlmrelayx ({mode}) against {len(hosts)} "
            f"candidate target(s) from {relay_path.name}. Incoming SMB "
            "authentication will be relayed to those hosts.",
            lambda: run_output(
                self.app, "SMB relay",
                lambda job: netpoison.run_relay(
                    job, self.app.paths, relay_path, socks=self.socks),
                RELAY_BREADCRUMB, timeout=305),
            confirm_key="RELAY")
