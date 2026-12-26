"""AP posture audit: WPA3, PMF, WPS and Wi-Fi 6/7 capability parsing.

Everything here works from passive or cached scan data.  No monitor adapter or
new radio traffic is required: the audit reads ``iw scan dump`` (or the last
active scan), parses the RSN/WPA/vendor IEs that ``iw`` already prints and
turns them into a graded security posture for each BSSID.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .. import privacy
from . import wifi
from .capability import run, tool

BSSID_RE = re.compile(r"^[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}$")

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
SEVERITY_WEIGHT = {"critical": 55, "high": 28, "medium": 14, "low": 6, "info": 0}
GRADE_ORDER = {"A": 0, "B": 1, "C": 2, "D": 3, "F": 4, "?": 5}


@dataclass
class Finding:
    severity: str
    text: str

    def as_dict(self) -> dict:
        return {"severity": self.severity, "text": self.text}


@dataclass
class ApPosture:
    bssid: str
    ssid: str = ""
    dbm: int = -100
    channel: str = ""
    freq: str = ""
    width_mhz: int = 0
    band: str = ""
    security: str = "open"
    wpa: bool = False
    wpa2: bool = False
    wpa3: bool = False
    sae: bool = False
    psk: bool = False
    ft_psk: bool = False
    enterprise: bool = False
    owe: bool = False
    transition: bool = False
    pmf: str = "off"
    group_cipher: str = ""
    pairwise: list[str] = field(default_factory=list)
    akms: list[str] = field(default_factory=list)
    wps: bool = False
    wps_locked: bool = False
    rrm: bool = False
    ft: bool = False
    bss_transition: bool = False
    he: bool = False
    eht: bool = False
    mlo: bool = False
    hidden: bool = False
    source: str = "iw"
    score: int = 0
    grade: str = "?"
    findings: list[Finding] = field(default_factory=list)

    def __post_init__(self) -> None:
        privacy.register_ssid(self.ssid)
        if re.fullmatch(r"[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}", self.bssid or ""):
            self.bssid = self.bssid.lower()
        self.hidden = not bool(self.ssid)
        if not self.band:
            self.band = band_for_freq(self.freq, self.channel)
        if not self.findings and self.score == 0 and self.grade == "?":
            self.evaluate()

    @property
    def signal(self) -> int:
        return max(0, min(100, round((self.dbm + 90) * 100 / 60)))

    @property
    def display(self) -> str:
        return f"{self.grade} {self.ssid or '<hidden>'}"

    @property
    def detail(self) -> str:
        bits = [f"{self.security}", f"ch{self.channel or '?'}"]
        if self.pmf == "required":
            bits.append("PMF req")
        elif self.pmf == "optional":
            bits.append("PMF cap")
        else:
            bits.append("no PMF")
        if self.wps:
            bits.append("WPS" if not self.wps_locked else "WPS locked")
        if self.eht or self.mlo:
            bits.append("MLO" if self.mlo else "Wi-Fi 7")
        elif self.he:
            bits.append("Wi-Fi 6")
        return " · ".join(bits)

    def evaluate(self) -> None:
        """Compute findings, score and letter grade from parsed IEs."""
        findings: list[Finding] = []
        critical = False

        if self.owe:
            findings.append(Finding("low", "Enhanced Open (OWE) - unauthenticated but encrypted"))
        elif not (self.wpa or self.wpa2 or self.wpa3 or self.enterprise):
            critical = True
            findings.append(Finding("critical", "Open network (no encryption)"))
        if "WEP" in self.security.upper():
            critical = True
            findings.append(Finding("critical", "Legacy WEP encryption"))
        if self.wpa or "TKIP" in self.pairwise or "TKIP" in self.group_cipher:
            findings.append(Finding("high", "Legacy WPA/TKIP cipher in use"))
        if self.wps:
            if self.wps_locked:
                findings.append(Finding("medium", "WPS is enabled but locked"))
            else:
                findings.append(Finding("high", "WPS enabled (PIN/button surface)"))
        if (self.security and self.security.lower() not in ("open", "wep")
                and "WEP" not in self.security.upper()):
            if self.pmf == "off":
                findings.append(Finding("medium", "No management frame protection (802.11w)"))
            elif self.pmf == "optional":
                findings.append(Finding("low", "PMF optional (downgrade possible)"))
        if self.transition:
            findings.append(Finding("medium", "WPA2/WPA3 transition mode (SAE-downgrade surface)"))
        if self.ft and self.pmf != "required":
            findings.append(Finding("medium", "802.11r fast roaming without PMF required"))
        if self.enterprise and self.pmf != "required":
            findings.append(Finding("low", "WPA-Enterprise without PMF required"))
        if not self.hidden and not (self.wpa3 or self.owe) and self.strength:
            findings.append(Finding("info", f"Legacy security profile ({self.security})"))
        if self.wpa3 and not self.sae:
            findings.append(Finding("info", "WPA3 capability without SAE AKM"))

        score = 100 - sum(SEVERITY_WEIGHT[item.severity] for item in findings)
        if critical:
            score = min(score, 25)
        score = max(0, min(100, score))
        self.score = score
        self.grade = grade_for(score)
        findings.sort(key=lambda item: (SEVERITY_ORDER.get(item.severity, 9),
                                        item.text))
        self.findings = findings

    @property
    def strength(self) -> bool:
        return bool(self.ssid or self.wpa2 or self.wpa3 or self.wpa or self.enterprise)

    def as_dict(self) -> dict:
        data = asdict(self)
        data["findings"] = [item.as_dict() for item in self.findings]
        data["signal"] = self.signal
        return data


def band_for_freq(freq: str, channel: str = "") -> str:
    try:
        mhz = int(float(freq))
    except (TypeError, ValueError):
        ch = str(channel or "").strip()
        try:
            number = int(ch)
        except ValueError:
            return ""
        mhz = 2412 if 1 <= number <= 14 else 5180
    if 2400 <= mhz <= 2500:
        return "2.4"
    if 4900 <= mhz < 5925:
        return "5"
    if 5925 <= mhz <= 7125:
        return "6"
    return ""


def grade_for(score: int) -> str:
    if score >= 90:
        return "A"
    if score >= 75:
        return "B"
    if score >= 60:
        return "C"
    if score >= 40:
        return "D"
    return "F"


def _cipher_label(value: str) -> str:
    text = value.strip().upper()
    for key in ("GCMP-256", "CCMP-256", "CCMP-128", "GCMP-128", "CCMP", "TKIP",
                "WEP-104", "WEP-40", "WEP", "BIP"):
        if text.startswith(key):
            return key
    return value.strip()


def _parse_cipher_list(text: str) -> list[str]:
    result = []
    for token in re.split(r"[\s,]+", text.strip()):
        if not token:
            continue
        label = _cipher_label(token)
        if label and label not in result:
            result.append(label)
    return result


def _find_rsn_block(block: str) -> str:
    match = re.search(r"(?ms)^\s*RSN:\s*(.*?)(?=^\s*(?:WPA:|WPS:|Vendor specific:|"
                      r"HT capabilities:|VHT capabilities:|HE |EHT |Extended capabilities:|"
                      r"BSS Load:|TIM:|Country:|ERP:|BSS |\Z))", block)
    return match.group(1) if match else ""


def _find_wpa_block(block: str) -> str:
    match = re.search(r"(?ms)^\s*WPA:\s*(.*?)(?=^\s*(?:RSN:|WPS:|Vendor specific:|"
                      r"HT capabilities:|VHT capabilities:|HE |EHT |Extended capabilities:|"
                      r"BSS Load:|TIM:|Country:|ERP:|BSS |\Z))", block)
    return match.group(1) if match else ""


def _rsn_caps(rsn_text: str, block: str) -> int:
    for pattern in (r"Capabilities:.*?\((0x[0-9a-fA-F]+)\)",
                    r"RSN[^\n]*Capabilities[^\n]*?(0x[0-9a-fA-F]+)"):
        match = re.search(pattern, rsn_text) or re.search(pattern, block)
        if match:
            try:
                return int(match.group(1), 16)
            except ValueError:
                pass
    return 0


def _parse_rsn(ap: ApPosture, rsn_text: str, block: str) -> None:
    if not rsn_text:
        return
    ap.wpa2 = True
    ap.security = "WPA2"
    group = re.search(r"Group cipher:\s*(.+)", rsn_text)
    if group:
        ap.group_cipher = _cipher_label(group.group(1))
    pairwise = re.search(r"Pairwise ciphers:\s*(.+)", rsn_text)
    if pairwise:
        ap.pairwise = _parse_cipher_list(pairwise.group(1))
    auth = re.search(r"Authentication suites:\s*(.+)", rsn_text)
    if auth:
        tokens = [token for token in re.split(r"[\s,]+", auth.group(1).strip())
                  if token and not token.startswith("(")]
        ap.akms = tokens
        upper = auth.group(1).upper()
        if "SAE" in upper:
            ap.wpa3 = True
            ap.sae = True
        if re.search(r"\bPSK\b", upper):
            ap.psk = True
        if re.search(r"FT\s*\+\s*PSK|FT/PSK|FTPK", upper) or "FT-PSK" in upper:
            ap.ft_psk = True
            ap.ft = True
        if "802.1X" in upper or "EAP" in upper or "SUITE-B" in upper:
            ap.enterprise = True
        if "OWE" in upper:
            ap.owe = True
        if "FT" in upper and not ap.ft:
            ap.ft = True
    if ap.wpa3 and ap.psk:
        ap.transition = True
        ap.security = "WPA2/3"
    elif ap.wpa3:
        ap.security = "WPA3/EAP" if ap.enterprise else "WPA3"
    elif ap.owe:
        ap.security = "OWE"
    elif ap.enterprise:
        ap.security = "WPA2-EAP"
    caps = _rsn_caps(rsn_text, block)
    upper = rsn_text.upper()
    # RSN Capabilities: bit 6 (0x0040) is MFPC, bit 7 (0x0080) is MFPR.
    # Prefer explicit iw text labels when they are present.
    if "MFP-REQUIRED" in upper or "MFP-CAPABLE" in upper:
        required = "MFP-REQUIRED" in upper
        capable = required or "MFP-CAPABLE" in upper
    else:
        required = bool(caps & 0x0080)
        capable = bool(caps & 0x0040) or required
    if required:
        ap.pmf = "required"
    elif capable or re.search(r"\bPMF\b", upper):
        ap.pmf = "optional"


def parse_iw_block(block: str) -> ApPosture | None:
    """Parse one ``iw scan`` BSS block into an ApPosture."""
    first, _, rest = block.partition("\n")
    match = re.match(r"([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})", first)
    if not match:
        return None
    bssid = match.group(1).lower()
    dbm = -100
    md = re.search(r"signal:\s*(-?\d+)(?:\.\d+)?\s*dBm", rest)
    if md:
        dbm = int(md.group(1))
    freq = ""
    mf = re.search(r"freq:\s*(\d+)", rest)
    if mf:
        freq = mf.group(1)
    channel = ""
    mc = re.search(r"DS Parameter set: channel (\d+)", rest)
    if mc:
        channel = mc.group(1)
    if not channel and freq:
        derived = wifi.freq_to_channel(freq)
        if derived is not None:
            channel = str(derived)
    ssid = ""
    ms = re.search(r"(?m)^\s*SSID: (.*)$", rest)
    if ms:
        ssid = ms.group(1).strip()
    width = 0
    mw = re.search(r"(?:STA )?channel width:\s*(\d+)\s*MHz", rest)
    if mw is None:
        mw = re.search(r"channel width:\s*\d+\s*\((\d+)\s*MHz\)", rest)
    if mw:
        width = int(mw.group(1))

    rsn_text = _find_rsn_block(rest)
    wpa_text = _find_wpa_block(rest)
    ap = ApPosture(
        bssid=bssid, ssid=ssid, dbm=dbm, channel=channel, freq=freq,
        width_mhz=width, source="iw",
    )
    if rsn_text:
        _parse_rsn(ap, rsn_text, rest)
    elif wpa_text:
        ap.security = "WPA"
    elif "WEP" in rest or re.search(r"capability:.*Privacy", rest):
        ap.security = "WEP"
    else:
        ap.security = "open"
    if wpa_text:
        ap.wpa = True
        group = re.search(r"Group cipher:\s*(.+)", wpa_text)
        if group and not ap.group_cipher:
            ap.group_cipher = _cipher_label(group.group(1))
        pairwise = re.search(r"Pairwise ciphers:\s*(.+)", wpa_text)
        if pairwise and not ap.pairwise:
            ap.pairwise = _parse_cipher_list(pairwise.group(1))
        if not rsn_text:
            ap.security = "WPA"

    if re.search(r"(?mi)^\s*WPS:|00:50:f2:04", rest):
        ap.wps = True
    if re.search(r"(?mi)WPS[^\n]*locked|AP setup locked[^\n]*1|Selected Registrar.*1", rest):
        ap.wps_locked = True
    if re.search(r"(?mi)^\s*RM Enabled Capabilities:|Radio Measurement", rest):
        ap.rrm = True
    if re.search(r"(?mi)^\s*Mobility Domain:|MDE", rest):
        ap.ft = True
    if re.search(r"(?mi)BSS-Transition|BSS Transition", rest):
        ap.bss_transition = True
    ext = re.search(r"(?ms)^\s*Extended capabilities:\s*(.*?)(?=^\s*\S|\Z)", rest)
    if ext:
        text = ext.group(1)
        if "BSS-Transition" in text or "BSS Transition" in text:
            ap.bss_transition = True
    if re.search(r"(?mi)^\s*HE (?:Capabilities|Operation)|802\.11ax", rest):
        ap.he = True
    if re.search(r"(?mi)^\s*EHT|802\.11be", rest):
        ap.eht = True
        if re.search(r"(?mi)multi-?link|MLO", rest):
            ap.mlo = True
    if re.search(r"(?mi)Multi-Link", rest):
        ap.eht = True
        ap.mlo = True
    ap.evaluate()
    return ap


def parse_iw_scan_posture(text: str) -> list[ApPosture]:
    rows: list[ApPosture] = []
    for block in re.split(r"(?m)^BSS ", text or "")[1:]:
        try:
            ap = parse_iw_block(block)
        except Exception:  # noqa: BLE001 - malformed scan block
            ap = None
        if ap is not None:
            rows.append(ap)
    rows.sort(key=lambda row: (-row.signal, row.ssid.lower(), row.bssid))
    return rows


def posture_from_network(net) -> ApPosture:
    """Best-effort posture for NetworkManager-style cached scan rows."""
    security = str(getattr(net, "security", "") or "open")
    upper = security.upper()
    sae = ("WPA3" in upper or "SAE" in upper or "WPA2/3" in upper
           or "WPA2/WPA3" in upper or "WPA2 WPA3" in upper)
    psk = ("WPA2" in upper or "WPA " in upper or upper == "WPA"
           or "WPA2/3" in upper)
    enterprise = "EAP" in upper or "802.1X" in upper
    owe = "OWE" in upper or "ENHANCED OPEN" in upper
    ap = ApPosture(
        bssid=str(getattr(net, "bssid", "") or "").lower(),
        ssid=str(getattr(net, "ssid", "") or ""),
        dbm=-95 + int(int(getattr(net, "signal", 0) or 0) * 0.6),
        channel=str(getattr(net, "channel", "") or ""),
        security=security or "open",
        wpa="WPA" in upper and "WPA2" not in upper and "WPA3" not in upper,
        wpa2=("WPA2" in upper) or (psk and not owe),
        wpa3=sae,
        sae=sae,
        psk=psk or sae,
        enterprise=enterprise,
        owe=owe,
        transition=bool(sae and ("WPA2" in upper or "WPA2/3" in upper
                                 or "WPA2/WPA3" in upper or "WPA2 WPA3" in upper)
                        and psk),
        pmf="off",
        source="cache",
    )
    if ap.transition:
        ap.security = "WPA2/3"
    elif sae:
        ap.security = "WPA3"
    elif enterprise:
        ap.security = "WPA2-EAP"
    elif owe:
        ap.security = "OWE"
    elif ap.wpa:
        ap.security = "WPA"
    elif "WEP" in upper:
        ap.security = "WEP"
    elif not (ap.wpa or ap.wpa2 or ap.wpa3 or enterprise or owe):
        ap.security = "open"
    ap.evaluate()
    return ap


def _iface(iface: str | None = None) -> str:
    if iface:
        return iface
    ifaces = wifi.interfaces()
    return ifaces[0] if ifaces else ""


def iw_scan_dump(iface: str | None = None) -> list[ApPosture]:
    """Read cached scan results from the driver (no new probe requests)."""
    target = _iface(iface)
    if not target or tool("iw") is None:
        return []
    rc, out, _err = run(["iw", "dev", target, "scan", "dump"], timeout=8)
    if rc != 0 or not out.strip():
        return []
    return parse_iw_scan_posture(out)


def active_scan(iface: str | None = None, timeout: float = 12.0
                ) -> tuple[list[ApPosture], str]:
    """Request a fresh scan.  Caller must confirm first (it sends probes)."""
    target = _iface(iface)
    if not target or tool("iw") is None:
        return [], "iw is not installed or no Wi-Fi interface found"
    rc, out, err = run(["iw", "dev", target, "scan"], timeout=timeout)
    rows = parse_iw_scan_posture(out) if rc == 0 else []
    if rows:
        return rows, ""
    fallback = wifi.scan_networks(target)
    if fallback:
        return [posture_from_network(net) for net in fallback], ""
    return [], (err or out).strip()[:160] or f"iw exited {rc}"


def cached_postures() -> list[ApPosture]:
    """Return the best available passive snapshot (iw dump, then cache)."""
    rows = iw_scan_dump()
    if rows:
        return rows
    return [posture_from_network(net) for net in wifi.cached_networks()]


def sim_postures() -> list[ApPosture]:
    rows = [
        ApPosture(
            bssid="02:11:22:33:44:55", ssid="FIELD-LAB", dbm=-44,
            channel="6", freq="2437", width_mhz=40, band="2.4",
            security="WPA3", wpa2=True, wpa3=True, sae=True, psk=True,
            pmf="required", group_cipher="CCMP", pairwise=["CCMP"],
            akms=["SAE", "PSK"], wps=False, rrm=True, ft=False,
            he=True, source="sim",
        ),
        ApPosture(
            bssid="02:aa:bb:cc:dd:ee", ssid="cinder-demo", dbm=-58,
            channel="11", freq="2462", width_mhz=20, band="2.4",
            security="WPA2/3", wpa2=True, wpa3=True, sae=True, psk=True,
            transition=True, pmf="optional", group_cipher="CCMP",
            pairwise=["CCMP"], akms=["PSK", "SAE"], wps=False, rrm=True,
            ft=True, he=True, source="sim",
        ),
        ApPosture(
            bssid="02:de:ad:be:ef:01", ssid="guest-open", dbm=-72,
            channel="1", freq="2412", width_mhz=20, band="2.4",
            security="open", pmf="off", source="sim",
        ),
        ApPosture(
            bssid="02:00:00:00:00:09", ssid="HomeNet", dbm=-81,
            channel="36", freq="5180", width_mhz=80, band="5",
            security="WPA2", wpa2=True, psk=True, pmf="off",
            group_cipher="TKIP", pairwise=["CCMP", "TKIP"],
            akms=["PSK"], wps=True, wps_locked=False, source="sim",
        ),
        ApPosture(
            bssid="02:00:00:00:00:10", ssid="office-mesh", dbm=-67,
            channel="149", freq="5745", width_mhz=80, band="5",
            security="WPA3", wpa2=True, wpa3=True, sae=True, psk=True,
            pmf="required", group_cipher="GCMP-256",
            pairwise=["GCMP-256"], akms=["SAE"], wps=False, rrm=True,
            ft=True, he=True, eht=True, mlo=True, source="sim",
        ),
    ]
    return rows


def summary(rows: list[ApPosture]) -> dict:
    counts = {grade: 0 for grade in ("A", "B", "C", "D", "F")}
    for row in rows:
        counts[row.grade] = counts.get(row.grade, 0) + 1
    return {
        "total": len(rows),
        "grades": counts,
        "open": sum(1 for row in rows if row.security.lower() == "open"),
        "wpa3": sum(1 for row in rows if row.wpa3),
        "pmf_required": sum(1 for row in rows if row.pmf == "required"),
        "pmf_off": sum(1 for row in rows if row.pmf == "off"),
        "wps": sum(1 for row in rows if row.wps and not row.wps_locked),
        "transition": sum(1 for row in rows if row.transition),
        "mlo": sum(1 for row in rows if row.mlo),
        "risky": sum(1 for row in rows if row.grade in ("D", "F")),
    }


def sort_rows(rows: list[ApPosture], worst_first: bool = True) -> list[ApPosture]:
    if worst_first:
        return sorted(rows, key=lambda row: (-GRADE_ORDER.get(row.grade, 9),
                                             -row.signal, row.ssid.lower()))
    return sorted(rows, key=lambda row: (-row.signal, row.ssid.lower()))


def export_dir(paths) -> Path:
    root = Path(paths.data) / "loot" / "posture"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return root


def save_audit(paths, rows: list[ApPosture]) -> Path:
    root = export_dir(paths)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = root / f"audit-{stamp}.json"
    suffix = 1
    while path.exists():
        suffix += 1
        path = root / f"audit-{stamp}-{suffix}.json"
    payload = {
        "time": dt.datetime.now().isoformat(timespec="seconds"),
        "summary": summary(rows),
        "aps": [row.as_dict() for row in rows],
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def report_lines(rows: list[ApPosture]) -> list[str]:
    stats = summary(rows)
    lines = [
        "# AP posture audit",
        f"access points : {stats['total']}",
        (f"grades        : A{stats['grades'].get('A', 0)} B{stats['grades'].get('B', 0)} "
         f"C{stats['grades'].get('C', 0)} D{stats['grades'].get('D', 0)} "
         f"F{stats['grades'].get('F', 0)}"),
        f"WPA3          : {stats['wpa3']}",
        f"PMF required  : {stats['pmf_required']}",
        f"WPS enabled   : {stats['wps']}",
        "",
    ]
    for row in sort_rows(rows):
        lines.append(f"[{row.grade}] {row.ssid or '<hidden>'}  {row.bssid}")
        lines.append(f"    {row.security}  ch{row.channel or '?'}  "
                     f"{row.band or '?'} GHz  {row.dbm} dBm  "
                     f"{row.width_mhz or '?'} MHz")
        lines.append(f"    PMF {row.pmf}  WPS {'yes' if row.wps else 'no'}  "
                     f"802.11k {'yes' if row.rrm else 'no'}  "
                     f"11r {'yes' if row.ft else 'no'}  "
                     f"11v {'yes' if row.bss_transition else 'no'}")
        if row.akms:
            lines.append("    AKM " + ", ".join(row.akms))
        if row.pairwise or row.group_cipher:
            cipher_bits = list(row.pairwise or [])
            if row.group_cipher:
                cipher_bits.append(f"group {row.group_cipher}")
            lines.append("    cipher " + ", ".join(cipher_bits))
        if row.eht or row.he or row.mlo:
            bits = []
            if row.he:
                bits.append("Wi-Fi 6")
            if row.eht:
                bits.append("Wi-Fi 7")
            if row.mlo:
                bits.append("MLO")
            lines.append("    PHY " + " + ".join(bits))
        for finding in row.findings:
            lines.append(f"    - [{finding.severity}] {finding.text}")
        lines.append("")
    return lines


def ap_lines(row: ApPosture) -> list[str]:
    return report_lines([row])[7:]


def audit_short_status(rows: list[ApPosture] | None = None) -> str:
    if rows is None:
        rows = cached_postures()
    if not rows:
        return "read cached scan"
    stats = summary(rows)
    return f"{stats['total']} APs · {stats['risky']} risky"
