"""Passive Wi-Fi reconnaissance: access points, clients and probe requests.

The Pager Recon engine listens in monitor mode, hops channels, and maps
beacons, probe requests, association frames and data frames into AP/client
tables.  This module builds the same view with a monitor-capable USB adapter.
The internal CardputerZero radio cannot monitor, so it also supports a cached
AP-only snapshot from NetworkManager.
"""

from __future__ import annotations

import json
import os
import re
import socket
import struct
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from .. import privacy
from . import radio, wifi
from .capability import run, tool

# ---------------------------------------------------------------------------
# channel plans


def clients_for_bssid(snapshot: dict | None, bssid: str) -> list:
    """Return client rows associated with one AP from a Recon snapshot."""
    if not snapshot:
        return []
    target = (bssid or "").lower()
    if not target:
        return []
    return [row for row in snapshot.get("clients") or []
            if str(getattr(row, "bssid", "")).lower() == target]


def channels_for(bands: set[str]) -> list[int]:
    out: list[int] = []
    if "2.4" in bands:
        out += list(range(1, 14))
    if "5" in bands:
        out += [36, 40, 44, 48, 149, 153, 157, 161, 165]
    if "5dfs" in bands:
        out += [52, 56, 60, 64, 100, 104, 108, 112, 116, 120, 124, 128,
                132, 136, 140, 144]
    return sorted(set(out))


def freq_to_channel(freq: int) -> str:
    if not freq:
        return ""
    if 2412 <= freq <= 2472:
        return str((freq - 2407) // 5)
    if freq == 2484:
        return "14"
    if 5000 <= freq < 5925:
        return str((freq - 5000) // 5)
    if 5950 <= freq <= 7125:
        return str((freq - 5950) // 5)
    return ""


# ---------------------------------------------------------------------------
# 802.11 parsing


def _mac(raw: bytes) -> str:
    return ":".join(f"{b:02x}" for b in raw)


def _u16(buf: bytes, offset: int) -> int:
    return struct.unpack_from("<H", buf, offset)[0]


def parse_radiotap(buf: bytes) -> tuple[int, int | None, int | None]:
    """Return (header length, frequency MHz, signal dBm)."""
    if len(buf) < 8 or buf[0] != 0:
        return 0, None, None
    length = _u16(buf, 2)
    if length < 8 or length > len(buf):
        return 0, None, None
    present = struct.unpack_from("<I", buf, 4)[0]
    flags = present
    offset = 8
    while present & 0x80000000:
        if offset + 4 > length:
            break
        present = struct.unpack_from("<I", buf, offset)[0]
        offset += 4
    fields = (
        (1 << 0, 8, 8, "tsft"),
        (1 << 1, 1, 1, "flags"),
        (1 << 2, 1, 1, "rate"),
        (1 << 3, 4, 2, "channel"),
        (1 << 4, 2, 2, "fhss"),
        (1 << 5, 1, 1, "dbm"),
        (1 << 6, 1, 1, "noise"),
        (1 << 7, 2, 2, "lock"),
        (1 << 8, 2, 2, "txatt"),
        (1 << 9, 2, 2, "dbtxatt"),
        (1 << 10, 1, 1, "dbtxpower"),
        (1 << 11, 1, 1, "antenna"),
        (1 << 12, 1, 1, "dbsignal"),
        (1 << 13, 1, 1, "dbnoise"),
    )
    frequency: int | None = None
    dbm: int | None = None
    for bit, size, align, name in fields:
        if not flags & bit:
            continue
        offset = (offset + align - 1) // align * align
        if offset + size > length:
            break
        if name == "channel":
            frequency = _u16(buf, offset)
        elif name == "dbm":
            dbm = struct.unpack_from("<b", buf, offset)[0]
        offset += size
    return length, frequency, dbm


def parse_ies(data: bytes) -> dict[int, list[bytes]]:
    out: dict[int, list[bytes]] = {}
    offset = 0
    while offset + 2 <= len(data):
        tag = data[offset]
        length = data[offset + 1]
        value = data[offset + 2:offset + 2 + length]
        if len(value) < length:
            break
        out.setdefault(tag, []).append(value)
        offset += 2 + length
        if tag == 0 and length == 0:
            continue
    return out


def _first(ies: dict[int, list[bytes]], tag: int) -> bytes:
    values = ies.get(tag) or []
    return values[0] if values else b""


def _text(value: bytes) -> str:
    return value.decode("utf-8", "replace").strip("\x00")


def security_from_ies(ies: dict[int, list[bytes]], privacy: bool) -> str:
    rsn = _first(ies, 48)
    if rsn:
        if b"\x00\x0f\xac\x08" in rsn:
            return "WPA3"
        if b"\x00\x0f\xac\x02" in rsn:
            return "WPA2"
        return "WPA2/ENT"
    for vendor in ies.get(221) or []:
        if vendor.startswith(b"\x00\x50\xf2\x01"):
            return "WPA"
    if privacy:
        return "WEP"
    return "open"


def _client_random(mac: str) -> bool:
    try:
        first = int(mac.split(":", 1)[0], 16)
    except (ValueError, IndexError):
        return False
    return bool(first & 0x02)


def parse_frame(buf: bytes) -> dict | None:
    """Parse one radiotap + 802.11 frame into a compact event dict."""
    rt_len, frequency, dbm = parse_radiotap(buf)
    frame = buf[rt_len:] if rt_len else buf
    if len(frame) < 24:
        return None
    fc = _u16(frame, 0)
    ftype = (fc >> 2) & 3
    subtype = (fc >> 4) & 0xF
    to_ds = bool(fc & 0x0100)
    from_ds = bool(fc & 0x0200)
    addr1 = _mac(frame[4:10])
    addr2 = _mac(frame[10:16])
    addr3 = _mac(frame[16:22])
    event: dict = {
        "type": ftype, "subtype": subtype, "frequency": frequency,
        "dbm": dbm, "ts": time.time(),
    }

    if ftype == 0:  # management
        if subtype in (8, 5):  # beacon / probe response
            if len(frame) < 36:
                return None
            cap = _u16(frame, 34)
            ies = parse_ies(frame[36:])
            ssid = _text(_first(ies, 0))
            channel = ""
            ds = _first(ies, 3)
            if ds:
                channel = str(ds[0])
            elif frequency:
                channel = freq_to_channel(frequency)
            event.update({
                "kind": "beacon" if subtype == 8 else "probe_resp",
                "bssid": addr3, "client": None, "ssid": ssid,
                "channel": channel,
                "security": security_from_ies(ies, bool(cap & 0x10)),
                "capability": cap,
            })
            return event
        if subtype == 4:  # probe request
            ies = parse_ies(frame[24:])
            event.update({
                "kind": "probe_req", "bssid": None, "client": addr2,
                "ssid": _text(_first(ies, 0)),
                "channel": str(_first(ies, 3)[0]) if _first(ies, 3) else freq_to_channel(frequency or 0),
                "security": "",
            })
            return event
        if subtype == 0:  # association request
            ies = parse_ies(frame[28:])
            event.update({
                "kind": "assoc_req", "bssid": addr1, "client": addr2,
                "ssid": _text(_first(ies, 0)),
                "channel": freq_to_channel(frequency or 0), "security": "",
            })
            return event
        if subtype == 2:  # reassociation request
            ies = parse_ies(frame[34:])
            event.update({
                "kind": "reassoc_req", "bssid": addr1, "client": addr2,
                "ssid": _text(_first(ies, 0)),
                "channel": freq_to_channel(frequency or 0), "security": "",
            })
            return event
        if subtype in (1, 3):  # association / reassociation response
            event.update({
                "kind": "assoc_resp", "bssid": addr2, "client": addr1,
                "ssid": "", "channel": freq_to_channel(frequency or 0),
                "security": "",
            })
            return event
        return None

    if ftype == 2:  # data
        if to_ds and not from_ds:
            bssid, client = addr1, addr2
        elif from_ds and not to_ds:
            bssid, client = addr2, addr1
        elif not to_ds and not from_ds:
            bssid, client = addr3, addr2
        else:
            bssid, client = None, None
        event.update({
            "kind": "data", "bssid": bssid, "client": client,
            "ssid": "", "channel": freq_to_channel(frequency or 0),
            "security": "",
        })
        return event

    return None


# ---------------------------------------------------------------------------
# records


@dataclass
class AP:
    bssid: str
    ssid: str = ""
    channel: str = ""
    frequency: int | None = None
    dbm: int | None = None
    security: str = "open"
    packets: int = 0
    beacons: int = 0
    first_seen: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    clients: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        privacy.register_ssid(self.ssid)

    @property
    def vendor(self) -> str:
        return wifi.vendor_for(self.bssid)

    @property
    def signal(self) -> int:
        return wifi.signal_from_dbm(self.dbm) if self.dbm is not None else 0

    @property
    def display(self) -> str:
        return f"{wifi.signal_bar(self.signal)} {self.ssid or '<hidden>'}"

    @property
    def detail(self) -> str:
        return (f"{self.dbm if self.dbm is not None else '?'}dBm  ch{self.channel or '?'}  "
                f"{self.security}  {len(self.clients)}c")


@dataclass
class Client:
    mac: str
    dbm: int | None = None
    channel: str = ""
    packets: int = 0
    probes: int = 0
    first_seen: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    bssid: str = ""
    ssid: str = ""
    probed_ssids: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        privacy.register_ssid(self.ssid)
        for value in self.probed_ssids:
            privacy.register_ssid(value)

    @property
    def vendor(self) -> str:
        return wifi.vendor_for(self.mac)

    @property
    def random(self) -> bool:
        return _client_random(self.mac)

    @property
    def signal(self) -> int:
        return wifi.signal_from_dbm(self.dbm) if self.dbm is not None else 0

    @property
    def display(self) -> str:
        return f"{wifi.signal_bar(self.signal)} {self.mac}"

    @property
    def detail(self) -> str:
        label = self.ssid or self.bssid or "unassociated"
        return f"{self.dbm if self.dbm is not None else '?'}dBm  {label}  {self.packets}p"


@dataclass
class ProbedSSID:
    ssid: str
    clients: set[str] = field(default_factory=set)
    count: int = 0
    last_seen: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        privacy.register_ssid(self.ssid)

    @property
    def display(self) -> str:
        return self.ssid or "<broadcast>"

    @property
    def detail(self) -> str:
        return f"{self.count} probes  {len(self.clients)} clients"


# ---------------------------------------------------------------------------
# monitor interface


def _monitor_from_iw() -> str:
    """Find an interface whose ``iw`` type is monitor."""
    rc, out, _ = run(["iw", "dev"], timeout=5)
    if rc != 0:
        return ""
    current = ""
    for line in out.splitlines():
        match = re.match(r"\s*Interface\s+(\S+)", line)
        if match:
            current = match.group(1)
        elif current and re.search(r"\btype\s+monitor\b", line):
            return current
    return ""


def _monitor_from_sysfs() -> str:
    try:
        names = sorted(p.name for p in Path("/sys/class/net").iterdir())
    except OSError:
        return ""
    for name in names:
        try:
            kind = int((Path("/sys/class/net") / name / "type").read_text().strip())
        except (OSError, ValueError):
            continue
        if kind == 803:
            return name
    return ""


def _find_monitor() -> str:
    return _monitor_from_iw() or _monitor_from_sysfs()


def _usb_candidates() -> list[str]:
    """USB-backed or monitor-capable wireless interfaces, any naming scheme."""
    try:
        rows = radio.interface_rows()
    except Exception:
        return []
    out = []
    for row in rows:
        name = row.get("name") or ""
        if not name or row.get("type") == "monitor":
            continue
        if row.get("default"):
            # Never switch the management/default-route link into monitor.
            continue
        # A USB path is the strongest signal, but some adapters expose their
        # monitor capability without a conventional "usb" sysfs path.  Include
        # either, and let ensure_monitor try airmon-ng / direct VIF creation.
        if row.get("usb") or row.get("monitor"):
            out.append(name)
    return out


def monitor_status() -> tuple[bool, str]:
    found = _find_monitor()
    if found:
        return True, f"monitor interface {found}"
    try:
        rows = radio.interface_rows()
    except Exception:
        rows = []
    candidates = [row for row in rows if row.get("usb") or row.get("monitor")]
    if candidates:
        detail = ", ".join(
            f"{row.get('name')}"
            f" ({row.get('driver') or '?'}"
            f"{', monitor-capable' if row.get('monitor') else ', no monitor mode'})"
            for row in candidates
        )
        return False, (f"adapter present but monitor off: {detail}; "
                       "Start recon or Prepare monitor enables it")
    internal = ", ".join(wifi.interfaces()) or "none"
    return False, (f"no monitor adapter detected (interfaces: {internal}); "
                   "recon will use the internal managed scan")


def _create_monitor(base: str) -> str:
    """Create a monitor VIF without relying on airmon-ng."""
    for name in (base + "mon", "mon0", "mon1"):
        rc, _, _ = run(["iw", "dev", base, "interface", "add", name,
                        "type", "monitor"], timeout=8)
        if rc != 0:
            continue
        run(["ip", "link", "set", name, "up"], timeout=5)
        if _find_monitor() == name:
            return name
    return ""



def _usb_device_name(iface: str) -> str:
    """Return the USB device path name (for example ``1-1.2``) for an iface."""
    try:
        resolved = Path(f"/sys/class/net/{iface}/device").resolve()
    except OSError:
        return ""
    candidate = resolved.parent.name
    return candidate if re.match(r"^\d+-\d+(?:\.\d+)*$", candidate) else ""


def reset_usb_device(iface: str) -> bool:
    """Rebind one USB Wi-Fi device without a physical replug."""
    name = _usb_device_name(iface)
    if not name:
        return False
    run(["nmcli", "dev", "set", iface, "managed", "no"], timeout=8)
    run(["ip", "link", "set", iface, "down"], timeout=5)
    for action, delay in (("unbind", 2.0), ("bind", 4.0)):
        try:
            Path(f"/sys/bus/usb/drivers/usb/{action}").write_text(name)
        except OSError:
            return False
        time.sleep(delay)
    run(["nmcli", "dev", "set", iface, "managed", "yes"], timeout=8)
    return Path(f"/sys/class/net/{iface}").exists()


DRIVER_READY = Path("/run/cinder-wifi-driver-ready")
_driver_lock = threading.Lock()


def reload_driver(iface: str, module: str) -> bool:
    """Unbind the USB adapter, reload its module, then bind it again."""
    usb = _usb_device_name(iface)
    run(["nmcli", "dev", "set", iface, "managed", "no"], timeout=8)
    run(["ip", "link", "set", iface, "down"], timeout=5)
    if usb:
        try:
            Path("/sys/bus/usb/drivers/usb/unbind").write_text(usb)
        except OSError:
            usb = ""
        else:
            time.sleep(2.0)
    rc, _, _ = run(["modprobe", "-r", module], timeout=20)
    rc2, _, _ = run(["modprobe", module], timeout=20)
    if usb:
        try:
            Path("/sys/bus/usb/drivers/usb/bind").write_text(usb)
        except OSError:
            pass
        else:
            time.sleep(8.0)
    return rc == 0 and rc2 == 0


def _usb_monitor_iface() -> str:
    try:
        for row in radio.interface_rows():
            if row.get("usb") and row.get("monitor"):
                return row["name"]
    except Exception:  # noqa: BLE001 - caller falls back to the old name
        pass
    return ""


def _warm_scan(iface: str) -> int:
    """Bring an interface up and run one managed scan with retries."""
    run(["nmcli", "dev", "set", iface, "managed", "no"], timeout=8)
    run(["ip", "link", "set", iface, "up"], timeout=5)
    rc = 1
    for _attempt in range(3):
        rc, _, _ = run(["iw", "dev", iface, "scan"], timeout=15)
        if rc == 0:
            break
        time.sleep(1.0)
    return rc


def ensure_driver_ready() -> bool:
    """Wake the monitor adapter once per boot.

    The RTL8811AU can enumerate but be deaf after boot: managed scans return
    nothing and monitor mode receives no frames.  A USB rebind plus one
    managed scan restores both; a module reload is a second-line fallback.
    The marker keeps this to one attempt per boot.
    """
    if DRIVER_READY.exists():
        return True
    with _driver_lock:
        if DRIVER_READY.exists():
            return True
        if _find_monitor():
            return True
        iface = _usb_monitor_iface()
        if not iface:
            return False
        module = ""
        try:
            for row in radio.interface_rows():
                if row.get("name") == iface:
                    module = str(row.get("driver") or "")
                    break
        except Exception:  # noqa: BLE001 - reload fallback is optional
            pass
        if module == "rtl88XXau":
            module = "88XXau"
        try:
            reset_usb_device(iface)
        except Exception:  # noqa: BLE001 - try the module reload instead
            pass
        iface = _usb_monitor_iface() or iface
        rc = _warm_scan(iface)
        if rc != 0 and module:
            if reload_driver(iface, module):
                iface = _usb_monitor_iface() or iface
                rc = _warm_scan(iface)
        if rc != 0:
            return False
        try:
            DRIVER_READY.write_text("ok\n", encoding="utf-8")
        except OSError:
            pass
        return True


def _enter_monitor(base: str) -> str:
    """Switch a USB adapter to monitor without disturbing other interfaces."""
    run(["nmcli", "dev", "set", base, "managed", "no"], timeout=8)
    run(["ip", "link", "set", base, "down"], timeout=5)
    run(["iw", "dev", base, "set", "monitor", "control"], timeout=8)
    run(["ip", "link", "set", base, "up"], timeout=5)
    if _find_monitor() == base:
        return base
    run(["ip", "link", "set", base, "down"], timeout=5)
    run(["iw", "dev", base, "set", "type", "monitor"], timeout=8)
    run(["ip", "link", "set", base, "up"], timeout=5)
    return base if _find_monitor() == base else ""

def ensure_monitor() -> tuple[str, str, str]:
    """Return (monitor interface, created_from, error)."""
    found = _find_monitor()
    if found:
        run(["ip", "link", "set", found, "up"], timeout=5)
        return found, "", ""
    for base in _usb_candidates():
        found = _enter_monitor(base)
        if found:
            return found, base, ""
        try:
            proc = run(["airmon-ng", "start", base], timeout=30)
        except Exception:  # noqa: BLE001 - still try the direct VIF below
            proc = (1, "", "")
        found = _find_monitor()
        if found:
            run(["ip", "link", "set", found, "up"], timeout=5)
            return found, base, ""
        found = _create_monitor(base)
        if found:
            return found, base, ""
        if proc[0] != 0:
            return "", "", ((proc[2] or proc[1]).strip()
                            or f"airmon-ng exited {proc[0]}")
    return "", "", ("no USB monitor adapter found. Reseat the monitor-capable USB adapter; "
                    "the internal brcmfmac interface cannot monitor")


def managed_iface(prefer_default: bool = False) -> str:
    """Pick a managed interface for AP-only recon.

    By default, prefer a spare USB / monitor-capable adapter over the
    default-route internal radio because the adapter normally has the better
    antenna.  ``prefer_default=True`` is for tools such as Spectrum where the
    connected default interface is the one known to return scan results.
    """
    try:
        rows = radio.interface_rows()
    except Exception:
        rows = []
    managed = [row for row in rows if row.get("type") == "managed"]
    if not managed:
        default = radio.default_iface()
        if default:
            return default
        ifaces = wifi.interfaces()
        return ifaces[0] if ifaces else ""
    if prefer_default:
        default = radio.default_iface()
        for row in managed:
            if row.get("name") == default:
                return default
    preferred = [row for row in managed if row.get("usb") and not row.get("default")]
    if not preferred:
        preferred = [row for row in managed if row.get("usb")]
    if not preferred:
        preferred = [row for row in managed if row.get("monitor") and not row.get("default")]
    if not preferred:
        preferred = [row for row in managed if not row.get("default")]
    if not preferred:
        preferred = managed
    preferred.sort(key=lambda row: (not row.get("usb"), row.get("name")))
    return preferred[0]["name"]


def _pump_pcap(pipe, job) -> None:
    try:
        for line in pipe:
            text = line.rstrip()
            if text:
                job.log(text)
    except (OSError, ValueError):
        pass


def _dbm_from_percent(percent: int) -> int:
    """Approximate dBm from NetworkManager's 0-100 signal figure."""
    value = max(0, min(100, int(percent or 0)))
    return int(round(-90 + value * 0.6))


def restore_monitor_to_managed() -> bool:
    """Best-effort return any monitor interface to managed mode.

    Used when monitor capture was unusable and Recon wants to scan with the
    same adapter instead of falling back to the internal radio.
    """
    mon = _find_monitor()
    if not mon:
        return True
    run(["airmon-ng", "stop", mon], timeout=25)
    if Path(f"/sys/class/net/{mon}").exists():
        run(["ip", "link", "set", mon, "down"], timeout=5)
        run(["iw", "dev", mon, "set", "type", "managed"], timeout=8)
        run(["ip", "link", "set", mon, "up"], timeout=5)
    return not bool(_find_monitor())


# ---------------------------------------------------------------------------
# scanner


class ReconScanner:
    def __init__(self, iface: str, created_from: str = "",
                 bands: set[str] | None = None, dwell: float = 0.35):
        self.iface = iface
        self.created_from = created_from
        self.bands = bands or {"2.4", "5"}
        self.dwell = max(0.05, min(2.0, float(dwell)))
        self.channels = channels_for(self.bands)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._capture: threading.Thread | None = None
        self._hopper: threading.Thread | None = None
        self._stats: threading.Thread | None = None
        self._sock = None
        self._aps: dict[str, AP] = {}
        self._clients: dict[str, Client] = {}
        self._probes: dict[str, ProbedSSID] = {}
        self._buckets: dict[int, int] = {}
        self._probe_buckets: dict[int, int] = {}
        self._history: deque[dict] = deque(maxlen=120)
        self.channel_packets: dict[str, int] = {}
        self.pcap_proc = None
        self.pcap_path = ""
        self.total_packets = 0
        self.total_probes = 0
        self.total_frames = 0
        self.raw_frames = 0
        self.parse_failures = 0
        self.dropped = 0
        self.errors: list[str] = []
        self.started_at = 0.0
        self.mode = "monitor"
        self.revision = 0

    # -- lifecycle ------------------------------------------------------
    def start(self) -> None:
        if self._capture is not None and self._capture.is_alive():
            raise RuntimeError("previous recon capture is still stopping")
        held = radio.acquire("recon")
        if not held.ok:
            raise RuntimeError(f"radio busy with {held.holder}")
        try:
            self._start_locked()
        except Exception:
            radio.release("recon")
            raise

    def _start_locked(self) -> None:
        rc, info, err = run(["iw", "dev", self.iface, "info"], timeout=4)
        if rc == 0 and "type monitor" not in info:
            raise RuntimeError(f"{self.iface} is not in monitor mode")
        if rc != 0:
            with self._lock:
                message = (err or info).strip() or f"iw exited {rc}"
                self.errors = (self.errors + [message])[-4:]
        run(["ip", "link", "set", self.iface, "up"], timeout=5)
        if self.channels:
            channel = str(self.channels[0])
            rc, out, err = run(["iw", "dev", self.iface, "set", "channel",
                                channel], timeout=4)
            if rc != 0:
                with self._lock:
                    message = ((err or out).strip()
                               or f"cannot set monitor channel {channel}")
                    self.errors = (self.errors + [message])[-4:]
        try:
            sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW,
                                 socket.htons(0x0003))
            sock.bind((self.iface, 0))
            sock.settimeout(0.25)
        except OSError as exc:
            raise RuntimeError(f"cannot open {self.iface}: {exc}") from exc
        self._sock = sock
        stop = threading.Event()
        self._stop = stop
        self.started_at = time.time()
        self._capture = threading.Thread(target=self._capture_loop,
                                         args=(stop,),
                                         name="cinder-recon-capture", daemon=True)
        self._hopper = threading.Thread(target=self._hop_loop,
                                        args=(stop,),
                                        name="cinder-recon-hop", daemon=True)
        self._stats = threading.Thread(target=self._stats_loop,
                                       args=(stop,),
                                       name="cinder-recon-stats", daemon=True)
        self._capture.start()
        self._hopper.start()
        self._stats.start()

    def start_pcap(self, paths, job) -> Path | None:
        """Record the monitor interface to a PCAP for Wireshark."""
        if tool("tcpdump") is None:
            job.log("!tcpdump is not installed")
            return None
        if self.mode != "monitor":
            job.log("!PCAP recording needs monitor mode")
            return None
        root = Path(paths.data) / "loot" / "pcap"
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = root / (time.strftime("%Y%m%d-%H%M%S") + ".pcap")
        argv = ["tcpdump", "-i", self.iface, "-w", str(target), "-U", "-n"]
        job.log("$ " + " ".join(argv))
        try:
            proc = subprocess.Popen(
                argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, text=True, bufsize=1, errors="replace",
                start_new_session=True,
            )
        except OSError as exc:
            job.log(f"!tcpdump: {exc}")
            return None
        self.pcap_proc = proc
        self.pcap_path = str(target)
        if proc.stdout is not None:
            threading.Thread(target=_pump_pcap, args=(proc.stdout, job),
                             daemon=True).start()
        job.log(f"+ PCAP {target}")
        return target

    def stop_pcap(self, job=None) -> None:
        proc = self.pcap_proc
        self.pcap_proc = None
        if proc is None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=4)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
            except OSError:
                pass
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except OSError:
            pass
        if job is not None and self.pcap_path:
            job.log(f"+ stopped PCAP {self.pcap_path}")

    def stop(self) -> None:
        self._stop.set()
        self.stop_pcap()
        for index, name in enumerate(("_capture", "_hopper", "_stats")):
            thread = getattr(self, name)
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=6.0 if index == 0 else 4.0)
            if thread is None or not thread.is_alive():
                setattr(self, name, None)
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        alive = [getattr(self, name) for name in ("_capture", "_hopper", "_stats")
                 if getattr(self, name) is not None
                 and getattr(self, name).is_alive()]
        if alive:
            # Keep the radio lease held until the worker actually exits so a
            # stale monitor/nmcli process cannot race a new action.
            with self._lock:
                self.errors = (self.errors + [
                    "capture worker is still stopping"])[-4:]
            return
        if self.created_from:
            try:
                run(["airmon-ng", "stop", self.iface], timeout=25)
                if self.iface == self.created_from:
                    # airmon-ng may enter monitor mode by changing the same
                    # interface type instead of creating a VIF.  Explicitly
                    # put it back, otherwise NetworkManager/scanning stays dead.
                    run(["ip", "link", "set", self.iface, "down"], timeout=5)
                    run(["iw", "dev", self.iface, "set", "type", "managed"], timeout=8)
                elif Path(f"/sys/class/net/{self.iface}").exists():
                    run(["iw", "dev", self.iface, "del"], timeout=8)
                run(["ip", "link", "set", self.created_from, "up"], timeout=8)
                run(["nmcli", "dev", "set", self.created_from, "managed", "yes"],
                    timeout=8)
            except Exception:  # noqa: BLE001 - best effort restore
                pass
            self.created_from = ""
        radio.release("recon")

    @property
    def running(self) -> bool:
        return self._capture is not None and self._capture.is_alive()

    # -- loops ----------------------------------------------------------
    def _capture_loop(self, stop: threading.Event) -> None:
        sock = self._sock
        if sock is None:
            return
        while not stop.is_set():
            try:
                data = sock.recv(65535)
            except socket.timeout:
                continue
            except OSError as exc:
                if stop.is_set():
                    break
                with self._lock:
                    message = str(exc)
                    if message and message not in self.errors:
                        self.errors = (self.errors + [message])[-4:]
                stop.wait(0.5)
                continue
            if stop.is_set():
                break
            with self._lock:
                self.raw_frames += 1
            event = parse_frame(data)
            if not event:
                with self._lock:
                    self.parse_failures += 1
                continue
            self._ingest(event)

    def _hop_loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            for channel in self.channels:
                if stop.is_set():
                    break
                rc, out, err = run(["iw", "dev", self.iface, "set", "channel",
                                    str(channel)], timeout=3)
                if rc != 0:
                    message = (err or out).strip()
                    with self._lock:
                        if message and message not in self.errors:
                            self.errors = (self.errors + [message])[-4:]
                if stop.wait(self.dwell):
                    break

    def _stats_loop(self, stop: threading.Event) -> None:
        while not stop.wait(1.0):
            now = int(time.time())
            with self._lock:
                pps = sum(count for bucket, count in self._buckets.items()
                          if bucket >= now - 4)
                probe_pps = sum(count for bucket, count in self._probe_buckets.items()
                                if bucket >= now - 4)
                try:
                    cpu = os.getloadavg()[0]
                except OSError:
                    cpu = 0.0
                self._history.append({
                    "ts": now,
                    "pps": pps,
                    "probe_pps": probe_pps,
                    "aps": len(self._aps),
                    "clients": len(self._clients),
                    "packets": self.total_packets,
                    "probes": self.total_probes,
                    "cpu": round(cpu, 2),
                })
                self.revision += 1

    # -- ingest ---------------------------------------------------------
    def _ingest(self, event: dict) -> None:
        now = event.get("ts") or time.time()
        bucket = int(now)
        with self._lock:
            self.total_frames += 1
            self.total_packets += 1
            self._buckets[bucket] = self._buckets.get(bucket, 0) + 1
            cutoff = bucket - 10
            for key in [k for k in self._buckets if k < cutoff]:
                del self._buckets[key]

            bssid = (event.get("bssid") or "").lower()
            client = (event.get("client") or "").lower()
            ssid = event.get("ssid") or ""
            dbm = event.get("dbm")
            channel = event.get("channel") or ""
            if not channel:
                channel = freq_to_channel(event.get("frequency") or 0)
            if channel:
                self.channel_packets[channel] = self.channel_packets.get(channel, 0) + 1

            if bssid and bssid != "ff:ff:ff:ff:ff:ff":
                ap = self._aps.get(bssid)
                if ap is None:
                    ap = AP(bssid=bssid, first_seen=now)
                    self._aps[bssid] = ap
                ap.last_seen = now
                ap.packets += 1
                if event.get("kind") in ("beacon", "probe_resp"):
                    ap.beacons += 1
                if ssid:
                    ap.ssid = ssid
                if channel:
                    ap.channel = channel
                if event.get("frequency"):
                    ap.frequency = event["frequency"]
                if dbm is not None:
                    ap.dbm = dbm
                if event.get("security"):
                    ap.security = event["security"]
                if client:
                    ap.clients.add(client)

            if client and client != "ff:ff:ff:ff:ff:ff":
                row = self._clients.get(client)
                if row is None:
                    row = Client(mac=client, first_seen=now)
                    self._clients[client] = row
                row.last_seen = now
                row.packets += 1
                if dbm is not None:
                    row.dbm = dbm
                if channel:
                    row.channel = channel
                if bssid:
                    row.bssid = bssid
                    ap = self._aps.get(bssid)
                    if ap is not None and ap.ssid:
                        row.ssid = ap.ssid
                if event.get("kind") == "probe_req" and ssid:
                    row.probes += 1
                    row.probed_ssids.add(ssid)
                    self.total_probes += 1
                    self._probe_buckets[bucket] = self._probe_buckets.get(bucket, 0) + 1
                    for key in [k for k in self._probe_buckets if k < cutoff]:
                        del self._probe_buckets[key]
                    probe = self._probes.get(ssid)
                    if probe is None:
                        probe = ProbedSSID(ssid=ssid)
                        self._probes[ssid] = probe
                    probe.count += 1
                    probe.last_seen = now
                    probe.clients.add(client)

            # Hidden AP decloaking: association requests carry the real SSID.
            if ssid and bssid and event.get("kind") in ("assoc_req", "reassoc_req"):
                ap = self._aps.get(bssid)
                if ap is not None and not ap.ssid:
                    ap.ssid = ssid

    # -- snapshot -------------------------------------------------------
    def load_cached(self, networks: list[wifi.WifiNetwork]) -> None:
        with self._lock:
            self.mode = "cached"
            self.started_at = time.time()
            for net in networks:
                bssid = (net.bssid or "").lower()
                if not bssid:
                    continue
                self._aps[bssid] = AP(
                    bssid=bssid, ssid=net.ssid, channel=net.channel,
                    dbm=None, security=net.security, packets=0, beacons=0,
                    first_seen=time.time(), last_seen=time.time(),
                )
            self.revision += 1

    def snapshot(self) -> dict:
        now = int(time.time())
        with self._lock:
            aps = [AP(
                bssid=ap.bssid, ssid=ap.ssid, channel=ap.channel,
                frequency=ap.frequency, dbm=ap.dbm, security=ap.security,
                packets=ap.packets, beacons=ap.beacons, first_seen=ap.first_seen,
                last_seen=ap.last_seen, clients=set(ap.clients),
            ) for ap in self._aps.values()]
            clients = [Client(
                mac=row.mac, dbm=row.dbm, channel=row.channel,
                packets=row.packets, probes=row.probes, first_seen=row.first_seen,
                last_seen=row.last_seen, bssid=row.bssid, ssid=row.ssid,
                probed_ssids=set(row.probed_ssids),
            ) for row in self._clients.values()]
            probes = [ProbedSSID(
                ssid=item.ssid, clients=set(item.clients), count=item.count,
                last_seen=item.last_seen,
            ) for item in self._probes.values()]
            pps = sum(count for bucket, count in self._buckets.items()
                      if bucket >= now - 4)
            probe_pps = sum(count for bucket, count in self._probe_buckets.items()
                            if bucket >= now - 4)
            history = list(self._history)
            errors = list(self.errors)
            revision = self.revision
            mode = self.mode
            channel_stats = []
            for channel, packets in sorted(self.channel_packets.items(),
                                           key=lambda item: -item[1])[:32]:
                ap_count = sum(1 for ap in self._aps.values()
                               if ap.channel == channel)
                channel_stats.append({"channel": channel, "packets": packets,
                                      "aps": ap_count})
            pcap = self.pcap_path
            elapsed = max(0.0, time.time() - self.started_at) if self.started_at else 0.0
            avg_pps = (int(sum(item.get("pps", 0) for item in history) / len(history))
                       if history else 0)
            try:
                cpu = os.getloadavg()[0]
            except OSError:
                cpu = 0.0
        aps.sort(key=lambda row: (-row.signal, (row.ssid or "~").lower(), row.bssid))
        clients.sort(key=lambda row: (-row.signal, row.mac))
        probes.sort(key=lambda row: (-row.count, row.ssid.lower()))
        return {
            "mode": mode, "iface": self.iface, "running": self.running,
            "aps": aps, "clients": clients, "ssids": probes,
            "pps": pps, "avg_pps": avg_pps, "probe_pps": probe_pps,
            "packets": self.total_packets, "probes": self.total_probes,
            "frames": self.total_frames, "raw_frames": self.raw_frames,
            "parse_failures": self.parse_failures,
            "scan_count": getattr(self, "scan_count", 0),
            "last_scan_aps": getattr(self, "last_scan_aps", 0),
            "channel_stats": channel_stats, "pcap": pcap,
            "errors": errors, "history": history, "revision": revision,
            "cpu": round(cpu, 2), "elapsed": elapsed,
        }

    def export(self, path: Path) -> Path:
        snap = self.snapshot()
        data = {
            "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "mode": snap["mode"],
            "iface": snap["iface"],
            "elapsed": round(snap["elapsed"], 1),
            "packets": snap["packets"],
            "raw_frames": snap.get("raw_frames", 0),
            "parse_failures": snap.get("parse_failures", 0),
            "pcap": snap.get("pcap", ""),
            "channel_stats": snap.get("channel_stats", []),
            "access_points": [
                {
                    "bssid": ap.bssid, "ssid": ap.ssid, "channel": ap.channel,
                    "frequency": ap.frequency, "dbm": ap.dbm,
                    "signal": ap.signal, "security": ap.security,
                    "vendor": ap.vendor, "packets": ap.packets,
                    "beacons": ap.beacons, "clients": sorted(ap.clients),
                    "first_seen": ap.first_seen, "last_seen": ap.last_seen,
                } for ap in snap["aps"]
            ],
            "clients": [
                {
                    "mac": row.mac, "dbm": row.dbm, "signal": row.signal,
                    "channel": row.channel, "bssid": row.bssid, "ssid": row.ssid,
                    "vendor": row.vendor, "randomized": row.random,
                    "packets": row.packets, "probes": row.probes,
                    "probed_ssids": sorted(row.probed_ssids),
                    "first_seen": row.first_seen, "last_seen": row.last_seen,
                } for row in snap["clients"]
            ],
            "probed_ssids": [
                {"ssid": item.ssid, "count": item.count,
                 "clients": sorted(item.clients)}
                for item in snap["ssids"]
            ],
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return path


class ManagedReconScanner(ReconScanner):
    """AP-only recon on a managed interface (the internal Wi-Fi chip).

    The internal brcmfmac radio cannot monitor, but it can scan in managed
    mode.  This scanner polls ``iw scan`` (or NetworkManager as a fallback) and
    feeds the resulting BSS records into the same AP table as the monitor
    scanner.  Clients and probe requests require monitor mode.
    """

    def __init__(self, iface: str, bands: set[str] | None = None,
                 interval: float = 5.0):
        super().__init__(iface, created_from="", bands=bands)
        self.mode = "managed"
        self.scan_interval = max(3.0, min(30.0, float(interval)))
        self.scan_count = 0
        self.last_scan_aps = 0
        self._reset_tried = False

    def _prepare_iface(self) -> None:
        """Take the spare USB adapter away from NM and bring it up.

        NetworkManager leaves an unassociated USB interface administratively
        down, so a bare ``iw scan`` fails.  Managed recon owns this adapter;
        the internal default-route radio is left untouched.
        """
        if self.iface != radio.default_iface():
            run(["nmcli", "dev", "set", self.iface, "managed", "no"], timeout=8)
        run(["ip", "link", "set", self.iface, "up"], timeout=5)

    def _start_locked(self) -> None:
        if self._capture is not None and self._capture.is_alive():
            raise RuntimeError("previous recon capture is still stopping")
        self._prepare_iface()
        stop = threading.Event()
        self._stop = stop
        self.started_at = time.time()
        self._capture = threading.Thread(target=self._scan_loop,
                                         args=(stop,),
                                         name="cinder-recon-managed", daemon=True)
        self._hopper = None
        self._stats = threading.Thread(target=self._stats_loop,
                                       args=(stop,),
                                       name="cinder-recon-stats", daemon=True)
        self._capture.start()
        self._stats.start()

    def _scan_loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.scan_once(stop=stop)
            except Exception as exc:  # noqa: BLE001 - keep the scanner alive
                with self._lock:
                    self.errors = (self.errors + [str(exc)])[-4:]
                    self.revision += 1
            if stop.wait(self.scan_interval):
                break

    def _iw_scan(self, stop=None) -> tuple[list[wifi.ScanEntry], str]:
        """One ``iw scan`` with a short retry for a transient busy error."""
        message = ""
        for attempt in range(2):
            try:
                if stop is not None:
                    rc, out, err = wifi._run_stop(
                        ["iw", "dev", self.iface, "scan"], timeout=15,
                        stop=stop)
                else:
                    rc, out, err = run(["iw", "dev", self.iface, "scan"],
                                       timeout=15)
            except Exception as exc:  # noqa: BLE001 - fallback handles it
                return [], str(exc)
            if stop is not None and stop.is_set():
                return [], "cancelled"
            if rc == 0:
                return wifi.parse_iw_scan(out), ""
            message = (err or out).strip()
            if attempt == 0 and "busy" in message.lower():
                if stop is not None:
                    if stop.wait(0.5):
                        return [], "cancelled"
                else:
                    time.sleep(0.5)
                continue
            break
        return [], message

    def scan_once(self, stop=None) -> int:
        """Run one managed scan and ingest the APs it returns.

        ``iw scan`` normally gives the best list.  When it returns only a few
        APs (or fails), also ask NetworkManager and merge by BSSID so cached
        results can fill gaps.  The RTL8811AU can enumerate but come up deaf
        after boot; one USB rebind restores RX without touching the internal
        radio.
        """
        self._prepare_iface()
        if stop is not None and stop.is_set():
            return 0
        entries, error = self._iw_scan(stop=stop)
        if stop is not None and stop.is_set():
            return 0
        deaf = not error or "timed out" in error.lower()
        if not entries and deaf and not self._reset_tried:
            self._reset_tried = True
            try:
                reset = reset_usb_device(self.iface)
            except Exception:  # noqa: BLE001 - keep the scanner alive
                reset = False
            if reset:
                if not Path(f"/sys/class/net/{self.iface}").exists():
                    for row in radio.interface_rows():
                        if row.get("usb") and row.get("monitor"):
                            self.iface = row["name"]
                            break
                self._prepare_iface()
                if stop is not None:
                    if stop.wait(1.0):
                        return 0
                else:
                    time.sleep(1.0)
                entries, error = self._iw_scan(stop=stop)

        if len(entries) < 8:
            if stop is None:
                rows = wifi.scan_networks(self.iface)
            else:
                rows = wifi.scan_networks(self.iface, stop=stop)
            seen = {entry.bssid.lower() for entry in entries}
            added = 0
            for row in rows:
                bssid = (row.bssid or "").lower()
                if not bssid or bssid in seen:
                    continue
                seen.add(bssid)
                entries.append(wifi.ScanEntry(
                    bssid=bssid, ssid=row.ssid,
                    dbm=_dbm_from_percent(row.signal),
                    channel=row.channel, security=row.security,
                    vendor=wifi.vendor_for(bssid),
                ))
                added += 1
            if added:
                error = ""

        now = time.time()
        for entry in entries:
            frequency = int(entry.freq) if str(entry.freq).isdigit() else None
            self._ingest({
                "kind": "beacon",
                "bssid": entry.bssid,
                "client": None,
                "ssid": entry.ssid,
                "channel": entry.channel,
                "frequency": frequency,
                "dbm": entry.dbm,
                "security": entry.security,
                "ts": now,
            })
        with self._lock:
            self.scan_count += 1
            self.last_scan_aps = len(entries)
            if error:
                self.errors = (self.errors + [error])[-4:]
            self.revision += 1
        return len(entries)


def sim_scanner() -> ReconScanner:
    """A scanner populated with representative Pager-style recon data."""
    scanner = ReconScanner("wlan1mon")
    now = time.time()
    networks = [
        ("02:11:22:33:44:55", "FIELD-LAB", "6", 2437, -42, "WPA2", 3),
        ("02:aa:bb:cc:dd:ee", "cinder-demo", "11", 2462, -61, "WPA2", 1),
        ("02:de:ad:be:ef:01", "guest-open", "1", 2412, -74, "open", 0),
        ("02:00:00:00:00:09", "", "36", 5180, -80, "WPA3", 2),
    ]
    with scanner._lock:
        scanner.mode = "sim"
        scanner.started_at = now - 48
        for bssid, ssid, channel, frequency, dbm, security, count in networks:
            ap = AP(bssid=bssid, ssid=ssid, channel=channel, frequency=frequency,
                    dbm=dbm, security=security, packets=count * 17 + 4,
                    beacons=count * 5, first_seen=now - 40, last_seen=now)
            scanner._aps[bssid] = ap
            for i in range(count):
                mac = f"02:00:00:00:{bssid[-5:-3]}:{i:02x}"
                row = Client(mac=mac, dbm=dbm - 10 - i, channel=channel,
                             packets=12 + i, probes=1 + i, bssid=bssid,
                             ssid=ssid, first_seen=now - 30, last_seen=now)
                scanner._clients[mac] = row
                ap.clients.add(mac)
        for ssid, count in (("HomeNet", 4), ("CoffeeShop", 2), ("FIELD-LAB", 3)):
            item = ProbedSSID(ssid=ssid, count=count,
                              clients={f"02:11:22:33:44:{i:02x}" for i in range(count)})
            scanner._probes[ssid] = item
        scanner.total_packets = 1018000
        scanner.total_frames = 1018000
        scanner.raw_frames = 1018000
        scanner.total_probes = 812
        for offset in range(5):
            scanner._buckets[int(now) - offset] = 24 + offset * 7
            scanner._probe_buckets[int(now) - offset] = 2 + offset
        for i in range(45):
            scanner._history.append({
                "ts": int(now) - 44 + i,
                "pps": 20 + (i * 17) % 190,
                "probe_pps": (i * 3) % 14,
                "aps": min(4, 1 + i // 10),
                "clients": min(len(scanner._clients), 2 + i // 4),
                "packets": i * 12000,
                "probes": i * 18,
                "cpu": 0.18 + (i % 7) * 0.02,
            })
        scanner.revision = 1
    return scanner
