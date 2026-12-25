"""Wi-Fi inventory, link diagnostics and a continuous live scanner.

Cached paths read scan results the driver already has.  A live scan transmits
probe requests, so it is always gated behind an explicit confirmation.  The
continuous scanner parses the raw ``iw scan`` beacons (signal in dBm, channel,
security and vendor OUI) and loops until the operator stops it.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .. import privacy
from .capability import run, tool

_BASE_RUN = run


@dataclass
class WifiNetwork:
    ssid: str
    bssid: str
    signal: int
    channel: str
    security: str
    in_use: str = ""

    def __post_init__(self) -> None:
        privacy.register_ssid(self.ssid)
        if re.fullmatch(r"[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}", self.bssid or ""):
            self.bssid = self.bssid.lower()

    @property
    def display(self) -> str:
        bar = signal_bar(self.signal)
        return f"{bar} {self.ssid or '<hidden>'}"

    @property
    def detail(self) -> str:
        return f"{self.signal}%  ch{self.channel}  {self.security or 'open'}"


def signal_bar(signal: int) -> str:
    if signal >= 75:
        return "\u2588\u2588\u2588\u2588"
    if signal >= 50:
        return "\u2588\u2588\u2588\u2591"
    if signal >= 25:
        return "\u2588\u2588\u2591\u2591"
    return "\u2588\u2591\u2591\u2591"


#: The live scanner writes its last snapshot here so passive readers (target
#: pickers, the Wi-Fi inventory payload, external processes) see the same APs
#: without sending new probes.  NetworkManager's cache often stays empty when
#: ``iw scan`` owns the radio, which made live results appear "missing".
LIVE_CACHE_NAME = "wifi-live.json"
LIVE_CACHE_TTL = 300.0
LIVE_PERSIST_INTERVAL = 10.0

_live_cache_path: Path | None = None
_live_persist_lock = threading.Lock()
_live_persist_at = 0.0


def set_cache_dir(directory: str | Path | None) -> None:
    """Choose where the live scan snapshot is written (``None`` disables it)."""
    global _live_cache_path
    _live_cache_path = (Path(directory) / LIVE_CACHE_NAME) if directory else None


def _cache_path() -> Path | None:
    global _live_cache_path
    if _live_cache_path is None:
        env = os.environ.get("CINDER_CACHE_DIR")
        if env:
            _live_cache_path = Path(env) / LIVE_CACHE_NAME
    return _live_cache_path


def _persist_live(iface: str, networks, force: bool = False) -> None:
    """Write the current live scan result as a private, atomic JSON file."""
    global _live_persist_at
    path = _cache_path()
    if path is None:
        return
    now = time.monotonic()
    with _live_persist_lock:
        if not force and now - _live_persist_at < LIVE_PERSIST_INTERVAL:
            return
        _live_persist_at = now
    payload = {
        "updated": time.time(),
        "iface": iface or "",
        "networks": [
            {
                "ssid": net.ssid,
                "bssid": net.bssid,
                "signal": net.signal,
                "channel": net.channel,
                "security": net.security,
            }
            for net in networks
            if net.bssid
        ],
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(payload, separators=(",", ":")),
                       encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(path)
    except OSError:
        pass


def _live_snapshot() -> tuple[str, list[WifiNetwork]]:
    """Read a fresh live-scan snapshot, or return nothing when stale/missing."""
    path = _cache_path()
    if path is None:
        return "", []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", []
    if not isinstance(data, dict):
        return "", []
    try:
        age = time.time() - float(data.get("updated", 0))
    except (TypeError, ValueError):
        return "", []
    if age < 0 or age > LIVE_CACHE_TTL:
        return "", []
    rows: list[WifiNetwork] = []
    for item in data.get("networks", []):
        if not isinstance(item, dict):
            continue
        try:
            row = WifiNetwork(
                str(item.get("ssid", "")),
                str(item.get("bssid", "")),
                int(item.get("signal", 0)),
                str(item.get("channel", "")),
                str(item.get("security", "")),
            )
        except (TypeError, ValueError):
            continue
        if row.bssid:
            rows.append(row)
    return str(data.get("iface", "")), rows


def interfaces() -> list[str]:
    rc, out, _ = run(["iw", "dev"], timeout=2)
    result = []
    if rc == 0:
        for raw in out.splitlines():
            line = raw.strip()
            if line.startswith("Interface "):
                result.append(line.split()[1])
    return result


def _nmcli_split(line: str) -> list[str]:
    """Split nmcli terse output on unescaped colons."""
    fields: list[str] = []
    current: list[str] = []
    index = 0
    while index < len(line):
        char = line[index]
        if char == "\\" and index + 1 < len(line):
            nxt = line[index + 1]
            if nxt in (":", "\\"):
                current.append(nxt)
                index += 2
                continue
        if char == ":":
            fields.append("".join(current))
            current = []
        else:
            current.append(char)
        index += 1
    fields.append("".join(current))
    return fields


def _parse_nmcli_networks(text: str) -> list[WifiNetwork]:
    rows: list[WifiNetwork] = []
    for line in text.splitlines():
        parts = _nmcli_split(line)
        if len(parts) < 6:
            continue
        in_use = parts[0]
        # BSSID contains colons; rejoin from the right.
        signal = parts[-3]
        channel = parts[-2]
        security = parts[-1]
        middle = parts[1:-3]
        ssid = middle[0] if middle else ""
        bssid = ":".join(middle[1:]) if len(middle) > 1 else ""
        try:
            sig = int(signal)
        except ValueError:
            sig = 0
        rows.append(WifiNetwork(ssid, bssid, sig, channel, security, in_use))
    rows.sort(key=lambda n: n.signal, reverse=True)
    return rows


def _merge_networks(*groups: list[WifiNetwork]) -> list[WifiNetwork]:
    """Merge network lists by BSSID, keeping the strongest signal per AP."""
    merged: dict[str, WifiNetwork] = {}
    for group in groups:
        for net in group:
            key = (net.bssid or f"{net.ssid}|{net.channel}").lower()
            existing = merged.get(key)
            if existing is None:
                merged[key] = net
                continue
            strongest = net if net.signal > existing.signal else existing
            merged[key] = WifiNetwork(
                strongest.ssid or existing.ssid or net.ssid,
                existing.bssid or net.bssid,
                strongest.signal,
                strongest.channel or existing.channel or net.channel,
                strongest.security or existing.security or net.security,
                net.in_use or existing.in_use,
            )
    return sorted(merged.values(), key=lambda n: n.signal, reverse=True)


def _nmcli_cached(iface: str | None = None) -> list[WifiNetwork]:
    if tool("nmcli") is None:
        return []
    argv = ["nmcli", "-t", "-f", "IN-USE,SSID,BSSID,SIGNAL,CHAN,SECURITY", "dev", "wifi", "list",
            "--rescan", "no"]
    if iface:
        argv += ["ifname", iface]
    rc, out, _err = run(argv, timeout=8)
    if rc != 0:
        return []
    return _parse_nmcli_networks(out)


def cached_networks(iface: str | None = None) -> list[WifiNetwork]:
    """Cached APs from NetworkManager plus a fresh live-scan snapshot.

    NetworkManager's cache is often empty while ``iw scan`` owns the radio, so
    a live scan never reached passive readers such as target pickers or the
    Wi-Fi inventory payload.  Merging the persisted snapshot fixes that without
    sending a new probe.
    """
    rows = _nmcli_cached(iface)
    live_iface, live_rows = _live_snapshot()
    if live_rows and (not iface or not live_iface or live_iface == iface):
        rows = _merge_networks(rows, live_rows)
    return rows


def _run_stop(argv: list[str], timeout: float, stop=None) -> tuple[int, str, str]:
    """Run a command, killing it promptly when ``stop`` is set or it times out."""
    if stop is None or run is not _BASE_RUN:
        return run(argv, timeout=timeout)
    try:
        proc = subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, errors="replace",
            start_new_session=True)
    except FileNotFoundError:
        return 127, "", f"{argv[0]}: not found"
    except OSError as exc:
        return 126, "", str(exc)
    deadline = time.monotonic() + float(timeout)
    stopped = False
    timed_out = False
    try:
        while True:
            try:
                out, err = proc.communicate(timeout=0.15)
                return proc.returncode, out or "", err or ""
            except subprocess.TimeoutExpired:
                if stop.is_set():
                    stopped = True
                elif time.monotonic() > deadline:
                    timed_out = True
                if stopped or timed_out:
                    try:
                        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                    except OSError:
                        try:
                            proc.kill()
                        except OSError:
                            pass
                    out, err = proc.communicate()
                    code = 143 if stopped else 124
                    return code, out or "", err or f"{argv[0]}: interrupted"
    finally:
        if proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except OSError:
                pass
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass


def scan_networks(iface: str | None = None, stop=None) -> list[WifiNetwork]:
    """Ask NetworkManager for a fresh scan and return the visible APs.

    This is the managed-mode fallback for the internal brcmfmac radio, which
    cannot enter monitor mode.  It is an active scan (probe requests) and is
    only used after the operator confirms recon.
    """
    if tool("nmcli") is None:
        return []
    argv = ["nmcli", "-t", "-f", "IN-USE,SSID,BSSID,SIGNAL,CHAN,SECURITY",
            "dev", "wifi", "list", "--rescan", "yes"]
    if iface:
        argv += ["ifname", iface]
    rc, out, _err = _run_stop(argv, timeout=18, stop=stop)
    if rc != 0:
        return []
    return _parse_nmcli_networks(out)


def rescan(iface: str | None = None) -> tuple[bool, str]:
    if tool("nmcli") is None:
        return False, "nmcli missing"
    argv = ["nmcli", "dev", "wifi", "rescan"]
    if iface:
        argv += ["ifname", iface]
    rc, out, err = run(argv, timeout=12)
    if rc == 0:
        return True, "scan requested"
    return False, (err or out).strip() or f"exit {rc}"


def managed_iface() -> str:
    """Return the best NetworkManager-managed Wi-Fi interface, if any."""
    rc, out, _ = run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device", "status"],
                     timeout=4)
    if rc == 0:
        candidates: list[tuple[int, str]] = []
        for line in out.splitlines():
            parts = line.split(":", 2)
            if len(parts) != 3 or parts[1] != "wifi":
                continue
            device, _kind, state = parts
            if state == "unmanaged":
                continue
            rank = 0 if state == "connected" else 1 if state == "disconnected" else 2
            candidates.append((rank, device))
        if candidates:
            candidates.sort()
            return candidates[0][1]
    rows = interfaces()
    return rows[0] if rows else ""


def current_connection() -> str:
    """Return the active Wi-Fi SSID, or an empty string when not associated."""
    rc, out, _ = run(["nmcli", "-t", "-f", "ACTIVE,SSID", "device", "wifi", "list"],
                     timeout=5)
    if rc == 0:
        for line in out.splitlines():
            fields = _nmcli_split(line)
            if len(fields) >= 2 and fields[0] == "yes":
                return fields[1]
    return ""


def _clear_setup_ap() -> None:
    """Drop the first-boot Cinder-Setup AP so the radio can join a client AP."""
    rc, out, _ = run(["nmcli", "-t", "-f", "NAME", "connection", "show"],
                     timeout=5)
    if rc != 0:
        return
    names = {_nmcli_split(line)[0] for line in out.splitlines() if line}
    if "Cinder-Setup" not in names:
        return
    run(["nmcli", "connection", "down", "Cinder-Setup"], timeout=20)
    run(["nmcli", "connection", "delete", "Cinder-Setup"], timeout=20)


@dataclass
class SavedNetwork:
    """One NetworkManager Wi-Fi connection profile."""
    name: str
    ssid: str
    uuid: str = ""
    device: str = ""
    autoconnect: bool = True
    active: bool = False

    @property
    def detail(self) -> str:
        if self.active:
            return f"connected · {self.device or 'wifi'}"
        if self.autoconnect:
            return "saved · connects automatically"
        return "saved · manual connect"


def _all_saved_networks() -> list[SavedNetwork]:
    if tool("nmcli") is None:
        return []
    rc, out, _err = run(
        ["nmcli", "-t", "-f", "NAME,UUID,TYPE,DEVICE", "connection", "show"],
        timeout=6)
    if rc != 0:
        return []
    rows: list[SavedNetwork] = []
    for line in out.splitlines():
        parts = _nmcli_split(line)
        if len(parts) < 4:
            continue
        name, uuid, kind, device = parts[0], parts[1], parts[2], parts[3]
        if kind not in ("802-11-wireless", "wifi"):
            continue
        if not name or name == "Cinder-Setup":
            continue
        device = device.strip()
        if device in ("", "--"):
            device = ""
        rc_ssid, ssid_out, _ = run(
            ["nmcli", "-g", "802-11-wireless.ssid", "connection", "show", name],
            timeout=4)
        ssid = (ssid_out or "").strip().splitlines()
        ssid = ssid[0].strip() if ssid else ""
        if not ssid:
            ssid = name
        rc_auto, auto_out, _ = run(
            ["nmcli", "-g", "connection.autoconnect", "connection", "show", name],
            timeout=4)
        auto = ((auto_out or "").strip().lower() not in ("no", "false")
                if rc_auto == 0 else True)
        rows.append(SavedNetwork(
            name=name, ssid=ssid, uuid=uuid, device=device,
            autoconnect=auto, active=bool(device)))
    return rows


def _saved_rank(net: SavedNetwork, iface: str | None = None) -> tuple:
    compatible = 0 if (not net.device or not iface
                       or net.device == iface) else 1
    return (not net.active, compatible, not net.autoconnect, net.name.lower())


def saved_networks(iface: str | None = None) -> list[SavedNetwork]:
    """Known Wi-Fi profiles from NetworkManager, one per SSID, best first."""
    target = iface or managed_iface()
    best: dict[str, SavedNetwork] = {}
    for net in _all_saved_networks():
        key = net.ssid or net.name
        current = best.get(key)
        if current is None or _saved_rank(net, target) < _saved_rank(current, target):
            best[key] = net
    return sorted(best.values(), key=lambda net: _saved_rank(net, target))


def find_saved(query: str, iface: str | None = None) -> SavedNetwork | None:
    """Find a saved profile by SSID, connection name or UUID."""
    needle = str(query or "").strip().casefold()
    if not needle:
        return None
    target = iface or managed_iface()
    matches = []
    for net in _all_saved_networks():
        if needle in (net.name.casefold(), net.ssid.casefold(),
                      net.uuid.casefold()):
            matches.append(net)
    if not matches:
        return None
    return min(matches, key=lambda net: _saved_rank(net, target))


def _activate_saved(net: SavedNetwork, iface: str | None = None) -> tuple[bool, str]:
    if tool("nmcli") is None:
        return False, "nmcli is not installed"
    device = iface or managed_iface()
    if not device:
        return False, "no NetworkManager-managed Wi-Fi interface"
    # A profile tied to an old/missing interface (for example wlan1 from a
    # removed USB adapter) should not block the internal radio.
    if net.device and net.device != device and net.uuid:
        run(["nmcli", "connection", "modify", "uuid", net.uuid,
             "connection.interface-name", ""], timeout=10)
    ref = (["uuid", net.uuid] if net.uuid else ["id", net.name])
    argv = ["nmcli", "connection", "up", *ref]
    rc, out, err = run(argv, timeout=60)
    if rc != 0:
        detail = (err or out).strip().splitlines()
        return False, (detail[-1] if detail else f"nmcli exited {rc}")[:160]
    if net.uuid and not net.autoconnect:
        run(["nmcli", "connection", "modify", "uuid", net.uuid,
             "connection.autoconnect", "yes"], timeout=10)
    return True, f"connected to {net.ssid}"


def connect_saved(query: str, iface: str | None = None) -> tuple[bool, str]:
    """Reconnect a NetworkManager-saved Wi-Fi profile without asking for a password."""
    if tool("nmcli") is None:
        return False, "nmcli is not installed"
    net = find_saved(query, iface)
    if net is None:
        return False, "no saved Wi-Fi network matches that name"
    if current_connection() == net.ssid:
        return True, f"already connected to {net.ssid}"
    _clear_setup_ap()
    return _activate_saved(net, iface)


def try_reconnect_saved(iface: str | None = None,
                        active_scan: bool = False) -> tuple[bool, str]:
    """Reconnect to a previously used network when it is visible again."""
    current = current_connection()
    if current:
        return True, f"connected to {current}"
    if tool("nmcli") is None:
        return False, "nmcli is not installed"
    device = iface or managed_iface()
    if not device:
        return False, "no NetworkManager-managed Wi-Fi interface"
    rc, radio, _err = run(["nmcli", "radio", "wifi"], timeout=3)
    if rc == 0 and "disabled" in (radio or "").lower():
        return False, "Wi-Fi radio is disabled"
    saved = [net for net in saved_networks(device)
             if net.ssid and net.autoconnect]
    if not saved:
        return False, "no saved Wi-Fi networks"
    visible = {net.ssid for net in cached_networks(device) if net.ssid}
    if active_scan and not any(net.ssid in visible for net in saved):
        visible = {net.ssid for net in scan_networks(device) if net.ssid}
    for net in saved:
        if net.ssid not in visible:
            continue
        ok, message = _activate_saved(net, device)
        if ok:
            return True, message
    return False, "no saved Wi-Fi network in range"


def connect_network(ssid: str, password: str = "",
                    iface: str | None = None) -> tuple[bool, str]:
    """Join a Wi-Fi network with NetworkManager.

    This is the managed-mode provisioning path.  It works with the internal
    radio and with USB adapters that NetworkManager controls; it never puts the
    adapter into monitor mode.
    """
    if tool("nmcli") is None:
        return False, "nmcli is not installed"
    name = str(ssid or "").strip()
    if not name:
        return False, "SSID cannot be empty"
    if len(name) > 32:
        return False, "SSID must be 32 characters or fewer"
    device = iface or managed_iface()
    if not device:
        return False, "no NetworkManager-managed Wi-Fi interface"
    _clear_setup_ap()
    argv = ["nmcli", "device", "wifi", "connect", name, "ifname", device]
    if password:
        argv += ["password", str(password)]
    rc, out, err = run(argv, timeout=60)
    if rc == 0:
        saved = find_saved(name, device)
        if saved is not None and saved.uuid and not saved.autoconnect:
            run(["nmcli", "connection", "modify", "uuid", saved.uuid,
                 "connection.autoconnect", "yes"], timeout=10)
        return True, f"connected to {name}"
    detail = (err or out).strip().splitlines()
    return False, (detail[-1] if detail else f"nmcli exited {rc}")[:160]


def diagnostics(iface: str | None = None) -> list[str]:
    if tool("nmcli") is None:
        return ["!nmcli is not installed"]
    ifaces = interfaces()
    if not ifaces:
        return ["!no wireless interface reported by iw"]
    target = iface or ifaces[0]
    lines = [f"# interface {target}"]
    rc, out, _ = run(["iw", "dev", target, "link"], timeout=3)
    lines.append(out.strip() if rc == 0 and out.strip() else "not associated")
    rc, out, _ = run(["iw", "dev", target, "info"], timeout=3)
    if rc == 0:
        lines += ["", "# phy"] + out.splitlines()
    rc, out, _ = run(["nmcli", "-f", "GENERAL,IP4,IP6,WIFI-PROPERTIES", "dev", "show", target],
                     timeout=5)
    if rc == 0:
        lines += ["", "# network manager"] + out.splitlines()
    rc, out, _ = run(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,CHAN,SECURITY", "dev", "wifi",
                      "list", "--rescan", "no", "ifname", target], timeout=6)
    if rc == 0:
        lines += ["", "# cached scan"] + out.splitlines()[:12]
    return lines


def monitor_capable(iface: str | None = None) -> tuple[bool, str]:
    """Report whether monitor mode is advertised; never changes the radio."""
    if tool("iw") is None:
        return False, "iw missing"
    ifaces = interfaces()
    if not ifaces:
        return False, "no wireless interface"
    rc, out, _ = run(["iw", "list"], timeout=3)
    if rc == 0 and "monitor" in out:
        return True, "monitor mode advertised; not enabled by CINDER"
    return False, "monitor mode not advertised"


def sim_networks() -> list[WifiNetwork]:
    return [
        WifiNetwork("FIELD-LAB", "02:11:22:33:44:55", 82, "6", "WPA2", "*"),
        WifiNetwork("cinder-demo", "02:aa:bb:cc:dd:ee", 61, "11", "WPA2", ""),
        WifiNetwork("guest-open", "02:de:ad:be:ef:01", 38, "1", "open", ""),
        WifiNetwork("", "02:00:00:00:00:09", 22, "36", "WPA3", ""),
    ]


# ---------------------------------------------------------------------------
# Continuous live scan
# ---------------------------------------------------------------------------

@dataclass
class ScanEntry:
    bssid: str
    ssid: str = ""
    dbm: int = 0
    channel: str = ""
    freq: str = ""
    security: str = "open"
    vendor: str = ""
    clients: int = 0
    first_seen: float = 0.0
    last_seen: float = 0.0
    utilization: int = 0      # AP-reported BSS Load, 0..255
    width_mhz: int = 0        # primary/STA channel width

    def __post_init__(self) -> None:
        privacy.register_ssid(self.ssid)
        if re.fullmatch(r"[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}", self.bssid or ""):
            self.bssid = self.bssid.lower()

    @property
    def signal(self) -> int:
        return signal_from_dbm(self.dbm)

    @property
    def display(self) -> str:
        return f"{signal_bar(self.signal)} {self.ssid or '<hidden>'}"


def parse_phy_bands(text: str) -> set[str]:
    """Return the supported bands from ``iw phy <phy> info`` output."""
    bands: set[str] = set()
    for match in re.finditer(r"\b(\d{4,5})\s*MHz\b", text):
        mhz = int(match.group(1))
        if 2400 <= mhz <= 2500:
            bands.add("2.4")
        elif 4900 <= mhz <= 5925:
            bands.add("5")
    return bands


def bands_for(iface: str | None = None) -> set[str]:
    """Ask the driver which bands this interface's PHY supports."""
    target = iface or (interfaces()[0] if interfaces() else "")
    if not target or tool("iw") is None:
        return set()
    rc, out, _err = run(["iw", "dev", target, "info"], timeout=3)
    if rc != 0:
        return set()
    phy = re.search(r"wiphy\s+(\d+)", out)
    if phy is None:
        return set()
    rc, out, _err = run(["iw", "phy", f"phy{phy.group(1)}", "info"], timeout=5)
    if rc != 0:
        return set()
    return parse_phy_bands(out)


def freq_to_channel(freq) -> int | None:
    """Map a centre frequency in MHz to a Wi-Fi channel number."""
    try:
        mhz = int(float(freq))
    except (TypeError, ValueError):
        return None
    if mhz == 2484:
        return 14
    if 2412 <= mhz <= 2472:
        return (mhz - 2407) // 5
    if 5000 < mhz < 5925:
        return (mhz - 5000) // 5
    return None


@dataclass
class Survey:
    """One ``iw survey dump`` entry: real airtime and noise for a channel."""

    frequency: int
    noise: int = 0
    active_ms: int = 0
    busy_ms: int = 0
    receive_ms: int = 0
    transmit_ms: int = 0
    in_use: bool = False

    @property
    def channel(self) -> int | None:
        return freq_to_channel(self.frequency)

    @property
    def busy_pct(self) -> float:
        if self.active_ms <= 0:
            return 0.0
        return max(0.0, min(100.0, self.busy_ms * 100.0 / self.active_ms))


def parse_survey(text: str) -> list[Survey]:
    """Parse ``iw dev <iface> survey dump`` output."""
    rows: list[Survey] = []
    for block in re.split(r"(?m)^Survey data from ", text)[1:]:
        mf = re.search(r"frequency:\s*(\d+)\s*MHz", block)
        if mf is None:
            continue
        def number(block: str, pattern: str) -> int:
            match = re.search(pattern, block)
            return int(match.group(1)) if match else 0
        rows.append(Survey(
            frequency=int(mf.group(1)),
            noise=number(block, r"noise:\s*(-?\d+)\s*dBm"),
            active_ms=number(block, r"channel active time:\s*(\d+)\s*ms"),
            busy_ms=number(block, r"channel busy time:\s*(\d+)\s*ms"),
            receive_ms=number(block, r"channel receive time:\s*(\d+)\s*ms"),
            transmit_ms=number(block, r"channel transmit time:\s*(\d+)\s*ms"),
            in_use="[in use]" in block,
        ))
    return rows


def survey_dump(iface: str | None = None) -> list[Survey]:
    """Read channel busy/noise counters.  This is passive."""
    if tool("iw") is None:
        return []
    target = iface or (interfaces()[0] if interfaces() else "")
    if not target:
        return []
    rc, out, _err = run(["iw", "dev", target, "survey", "dump"], timeout=6)
    if rc != 0:
        return []
    return parse_survey(out)


def signal_from_dbm(dbm: int) -> int:
    """Map RSSI to a 0-100 quality figure (-90 dBm -> 0, -30 dBm -> 100)."""
    return max(0, min(100, int(round((dbm + 90) * 100 / 60))))


_OUI: dict[str, str] | None = None


def _oui_db() -> dict[str, str]:
    global _OUI
    if _OUI is not None:
        return _OUI
    db: dict[str, str] = {}
    for path in ("/usr/share/ieee-data/oui.txt", "/var/lib/ieee-data/oui.txt",
                 "/usr/share/nmap/nmap-mac-prefixes"):
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    m = re.match(r"^\s*([0-9A-Fa-f]{2}-[0-9A-Fa-f]{2}-[0-9A-Fa-f]{2})\s+\(hex\)", line)
                    if not m:
                        continue
                    name = line.split(")", 1)[-1].strip()
                    key = m.group(1).upper()
                    if name and key not in db:
                        db[key] = name.split(",")[0].strip()[:28]
        except OSError:
            continue
        if db:
            break
    _OUI = db
    return db


def vendor_for(bssid: str) -> str:
    oui = bssid.replace(":", "-")[:8].upper()
    return _oui_db().get(oui, "")


def security_from_block(block: str) -> str:
    """Best-effort WPA/WPA2/WPA3/open from an ``iw scan`` BSS block."""
    has_rsn = "RSN:" in block
    has_wpa = bool(re.search(r"(?m)^\s*WPA:", block))
    sae = "SAE" in block
    eap = "802.1X" in block or "802.1x" in block
    if has_rsn and sae and "PSK" in block:
        return "WPA2/3"
    if has_rsn and sae:
        return "WPA3"
    if has_rsn and eap:
        return "WPA2-EAP"
    if has_rsn:
        return "WPA2"
    if has_wpa:
        return "WPA"
    if "WEP" in block:
        return "WEP"
    return "open"


def parse_iw_scan(text: str) -> list[ScanEntry]:
    """Turn ``iw dev <iface> scan`` output into ScanEntry records."""
    entries: list[ScanEntry] = []
    for block in re.split(r"(?m)^BSS ", text)[1:]:
        first, _, rest = block.partition("\n")
        m = re.match(r"([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})", first)
        if not m:
            continue
        bssid = m.group(1).lower()
        dbm = 0
        md = re.search(r"signal:\s*(-?\d+)\.\d+ dBm", rest)
        if md:
            dbm = int(md.group(1))
        channel = freq = ""
        mc = re.search(r"DS Parameter set: channel (\d+)", rest)
        if mc:
            channel = mc.group(1)
        mf = re.search(r"freq:\s*(\d+)", rest)
        if mf:
            freq = mf.group(1)
        if not channel and freq:
            derived = freq_to_channel(freq)
            if derived is not None:
                channel = str(derived)
        ssid = ""
        ms = re.search(r"(?m)^\s*SSID: (.*)", rest)
        if ms:
            ssid = ms.group(1).strip()
        clients = 0
        mst = re.search(r"station count:\s*(\d+)", rest)
        if mst:
            clients = int(mst.group(1))
        utilization = 0
        mu = re.search(r"channel utilization:\s*(\d+)/255", rest)
        if mu:
            utilization = int(mu.group(1))
        width = 0
        mw = re.search(r"(?:STA )?channel width:\s*(\d+)\s*MHz", rest)
        if mw is None:
            mw = re.search(r"channel width:\s*\d+\s*\((\d+)\s*MHz\)", rest)
        if mw:
            width = int(mw.group(1))
        entries.append(ScanEntry(
            bssid=bssid,
            ssid=ssid,
            dbm=dbm,
            channel=channel,
            freq=freq,
            security=security_from_block(first + "\n" + rest),
            vendor=vendor_for(bssid),
            clients=clients,
            utilization=utilization,
            width_mhz=width,
        ))
    return entries


class WifiScanner:
    """Run ``iw scan`` in a loop until stopped, accumulating by BSSID."""

    def __init__(self, iface: str | None = None, dwell: float = 0.5,
                 scan_timeout: float = 6.0):
        self.iface = iface or (interfaces()[0] if interfaces() else "wlan0")
        self.dwell = dwell
        self.scan_timeout = scan_timeout
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._networks: dict[str, ScanEntry] = {}
        self.cycles = 0
        self.revision = 0
        self.total_seen = 0
        self.started_at = 0.0
        self.last_error = ""
        self._fallback_at = 0.0

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop = threading.Event()
        self.started_at = time.monotonic()
        self._thread = threading.Thread(target=self._loop,
                                        args=(self._stop,), daemon=True,
                                        name="cinder-wifiscan")
        self._thread.start()

    def stop(self) -> None:
        stop = self._stop
        stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=4.0)
            if not thread.is_alive():
                self._thread = None
        if stop is self._stop and (thread is None or not thread.is_alive()):
            self._thread = None
        self._persist(force=True)

    @property
    def running(self) -> bool:
        return (self._thread is not None and self._thread.is_alive())

    def elapsed(self) -> float:
        return time.monotonic() - self.started_at if self.started_at else 0.0

    def snapshot(self) -> tuple[int, int, list[ScanEntry]]:
        with self._lock:
            nets = sorted(self._networks.values(), key=lambda n: n.signal, reverse=True)
            return self.revision, self.cycles, list(nets)

    def _persist(self, force: bool = False) -> None:
        """Share the live result with passive readers through the cache file."""
        with self._lock:
            nets = [
                WifiNetwork(n.ssid, n.bssid, n.signal, n.channel, n.security)
                for n in self._networks.values()
            ]
        _persist_live(self.iface, nets, force=force)

    def _loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            if tool("iw") is None:
                self.last_error = "iw missing"
                stop.wait(1.0)
                continue
            rc, out, err = _run_stop(["iw", "dev", self.iface, "scan"],
                                     timeout=self.scan_timeout, stop=stop)
            if stop.is_set():
                break
            now = time.monotonic()
            entries = parse_iw_scan(out) if rc == 0 else []
            if (rc != 0 or not entries) and now - self._fallback_at >= 10.0:
                # brcmfmac often returns EBUSY for iw scan on a managed,
                # connected interface. NetworkManager can still list APs.
                self._fallback_at = now
                try:
                    fallback = scan_networks(self.iface, stop=stop)
                except TypeError:
                    fallback = scan_networks(self.iface)
                if stop.is_set():
                    break
                entries = [
                    ScanEntry(
                        bssid=net.bssid,
                        ssid=net.ssid,
                        dbm=-95 + int(net.signal * 0.6),
                        channel=net.channel,
                        security=net.security,
                    )
                    for net in fallback
                ]
                if entries:
                    self.last_error = ""
            if stop.is_set():
                break
            if rc == 0 or entries:
                with self._lock:
                    for e in entries:
                        existing = self._networks.get(e.bssid)
                        if existing is None:
                            e.first_seen = now
                            e.last_seen = now
                            self._networks[e.bssid] = e
                            self.total_seen += 1
                        else:
                            existing.dbm = e.dbm
                            existing.ssid = e.ssid or existing.ssid
                            existing.channel = e.channel or existing.channel
                            existing.freq = e.freq or existing.freq
                            existing.security = e.security
                            existing.vendor = e.vendor or existing.vendor
                            existing.clients = e.clients
                            existing.utilization = e.utilization or existing.utilization
                            existing.width_mhz = e.width_mhz or existing.width_mhz
                            existing.last_seen = now
                    # Drop networks that have been gone for a while.
                    stale = [k for k, v in self._networks.items() if now - v.last_seen > 20.0]
                    for k in stale:
                        del self._networks[k]
                    self.cycles += 1
                    self.revision += 1
                self._persist()
                self.last_error = ""
            else:
                self.last_error = (err or out).strip()[:160] or f"exit {rc}"
            stop.wait(self.dwell)


def sim_scan_entries() -> list[ScanEntry]:
    now = time.monotonic()
    return [
        ScanEntry("02:11:22:33:44:55", "FIELD-LAB", -44, "6", "2437", "WPA2",
                  "M5Stack", 3, now, now, utilization=64, width_mhz=40),
        ScanEntry("02:aa:bb:cc:dd:ee", "cinder-demo", -58, "11", "2462", "WPA2/3",
                  "Raspberry Pi", 1, now, now, utilization=18, width_mhz=20),
        ScanEntry("02:de:ad:be:ef:01", "guest-open", -72, "1", "2412", "open",
                  "TP-Link", 0, now, now, utilization=8, width_mhz=20),
        ScanEntry("02:00:00:00:00:09", "", -81, "36", "5180", "WPA3", "", 0,
                  now, now, utilization=12, width_mhz=80),
    ]
