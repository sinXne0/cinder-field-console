"""Monitor-mode RSSI capture for an external Wi-Fi adapter.

The internal radio stays associated, so the radar normally has to scan for
other APs and waits seconds between readings.  A second, monitor-capable
adapter (for example an Alfa/RTL8812AU) can sit on the target channel and
report the RSSI of every frame from the target BSSID, roughly 10-50 times per
second.  That is much fresher than a scan dump, and it never disrupts the
internal connection.

A directional antenna on that adapter turns the peak reading into a real
bearing: rotate the antenna and walk/point toward the maximum.  A single
adapter still cannot measure distance or triangulate on its own.

Detection is conservative: only a non-connected interface whose phy advertises
monitor mode is used.  The adapter is restored to managed mode when the hunt
stops.
"""

from __future__ import annotations

import re
import socket
import struct
import threading
import time
from collections import deque

from . import wifi
from .capability import run

#: radiotap field index -> (size, alignment)
_RADIOTAP_FIELDS = {
    0: (8, 8),    # TSFT
    1: (1, 1),    # flags
    2: (1, 1),    # rate
    3: (4, 2),    # channel
    4: (2, 2),    # FHSS
    5: (1, 1),    # dBm antenna signal
    6: (1, 1),    # dBm antenna noise
    7: (2, 2),    # lock quality
    8: (2, 2),    # TX attenuation
    9: (2, 2),    # dB TX attenuation
    10: (1, 1),   # dBm TX power
    11: (1, 1),   # antenna
    12: (1, 1),   # dB antenna signal
    13: (1, 1),   # dB antenna noise
    14: (2, 2),   # RX flags
    15: (2, 2),   # TX flags
    16: (1, 1),   # RTS retries
    17: (1, 1),   # data retries
    18: (8, 4),   # XChannel
    19: (3, 1),   # MCS
    20: (8, 4),   # AMPDU status
    21: (12, 2),  # VHT
    22: (12, 8),  # timestamp
    23: (12, 2),  # HE
    24: (12, 2),  # HE-MU
    25: (1, 1),   # zero-length PSDU
    26: (4, 2),   # L-SIG
}

_ETH_P_ALL = 0x0003


class MonitorError(RuntimeError):
    pass


def channel_number(value) -> int | None:
    """Extract a channel number from ``'8'`` or ``'8 (2447 MHz)'``."""
    match = re.search(r"\d+", str(value or ""))
    return int(match.group()) if match else None


def radiotap_length(data: bytes) -> int:
    if len(data) < 8 or data[0] != 0:
        return 0
    length = struct.unpack_from("<H", data, 2)[0]
    if length < 8 or length > len(data):
        return 0
    return length


def radiotap_signal(data: bytes) -> tuple[int | None, int | None]:
    """Return ``(dBm_signal, antenna)`` from a radiotap header, if present."""
    if len(data) < 8 or data[0] != 0:
        return None, None
    length = struct.unpack_from("<H", data, 2)[0]
    if length < 8 or length > len(data):
        return None, None
    position = 4
    present = 0
    words = 0
    while position + 4 <= length and words < 8:
        word = struct.unpack_from("<I", data, position)[0]
        if words == 0:
            present = word
        position += 4
        words += 1
        if not (word & (1 << 31)):
            break
    signal: int | None = None
    antenna: int | None = None
    bit = 0
    while bit < 32:
        if not (present & (1 << bit)):
            bit += 1
            continue
        size, align = _RADIOTAP_FIELDS.get(bit, (0, 0))
        if not size:
            break
        position = (position + align - 1) & ~(align - 1)
        if position + size > length:
            break
        if bit == 5:
            signal = struct.unpack_from("<b", data, position)[0]
        elif bit == 12 and signal is None:
            signal = struct.unpack_from("<b", data, position)[0]
        elif bit == 11:
            antenna = data[position]
        position += size
        bit += 1
    return signal, antenna


def frame_transmitter(data: bytes) -> str:
    """Return the 802.11 transmitter address (addr2), lowercase."""
    offset = radiotap_length(data)
    if not offset or len(data) < offset + 16:
        return ""
    return ":".join(f"{byte:02x}" for byte in data[offset + 10:offset + 16])


def packet_rssi(data: bytes, bssid: str) -> int | None:
    """RSSI for a frame sent by ``bssid``, or ``None`` for other frames."""
    if not bssid:
        return None
    if frame_transmitter(data) != bssid.lower():
        return None
    signal, _antenna = radiotap_signal(data)
    if signal is None or signal >= 0 or signal < -110:
        return None
    return signal


def _phy_name(info: str) -> str:
    match = re.search(r"wiphy\s+(\d+)", info)
    return f"phy{match.group(1)}" if match else ""


def supports_monitor(iface: str) -> bool:
    rc, info, _ = run(["iw", "dev", iface, "info"], timeout=3)
    if rc != 0:
        return False
    if re.search(r"type\s+monitor", info):
        return True
    phy = _phy_name(info)
    if not phy:
        return False
    rc, phyinfo, _ = run(["iw", "phy", phy, "info"], timeout=4)
    return rc == 0 and bool(re.search(r"\*\s+monitor\b", phyinfo))


def _is_associated(iface: str) -> bool:
    rc, out, _ = run(["iw", "dev", iface, "link"], timeout=3)
    return rc == 0 and "Connected to" in out


def find_monitor_iface(connected: str = "") -> str:
    """Pick a non-connected, monitor-capable interface, or return ``""``."""
    for iface in wifi.interfaces():
        if not iface or iface == connected or iface == "lo":
            continue
        if iface.startswith("p2p") or "@" in iface:
            continue
        if _is_associated(iface):
            continue
        if supports_monitor(iface):
            return iface
    return ""


def _nm_state(iface: str) -> str:
    rc, out, _ = run(["nmcli", "-t", "-f", "DEVICE,STATE", "device", "status"],
                     timeout=4)
    if rc != 0:
        return ""
    for line in out.splitlines():
        parts = line.split(":", 1)
        if len(parts) == 2 and parts[0] == iface:
            return parts[1].strip()
    return ""


def set_monitor_mode(iface: str, channel: int | None) -> tuple[bool, str]:
    managed = _nm_state(iface)
    was_managed = bool(managed and managed != "unmanaged")
    if was_managed:
        run(["nmcli", "device", "set", iface, "managed", "no"], timeout=6)
    run(["ip", "link", "set", iface, "down"], timeout=5)
    rc, out, err = run(["iw", "dev", iface, "set", "type", "monitor"], timeout=6)
    if rc != 0:
        run(["ip", "link", "set", iface, "up"], timeout=5)
        if was_managed:
            run(["nmcli", "device", "set", iface, "managed", "yes"], timeout=6)
        return False, (err or out).strip() or "monitor mode not supported"
    run(["ip", "link", "set", iface, "up"], timeout=5)
    if channel is not None:
        rc, out, err = run(["iw", "dev", iface, "set", "channel", str(channel)],
                           timeout=6)
        if rc != 0:
            rc, out, err = run(["iw", "dev", iface, "set", "channel",
                                str(channel), "HT20"], timeout=6)
        if rc != 0:
            restore_managed(iface, was_managed)
            return False, (err or out).strip() or f"cannot tune channel {channel}"
    return True, "monitor mode active"


def restore_managed(iface: str, was_managed: bool) -> None:
    run(["ip", "link", "set", iface, "down"], timeout=5)
    run(["iw", "dev", iface, "set", "type", "managed"], timeout=6)
    run(["ip", "link", "set", iface, "up"], timeout=5)
    if was_managed:
        run(["nmcli", "device", "set", iface, "managed", "yes"], timeout=6)


class MonitorSource:
    """Capture per-frame RSSI from the target BSSID on a monitor interface."""

    def __init__(self, iface: str, bssid: str, channel: int | None):
        self.iface = iface
        self.bssid = bssid.lower()
        self.channel = channel
        self.rssi: int | None = None
        self.at = 0.0
        self.packets = 0
        self.error = ""
        self._stamps: deque[float] = deque(maxlen=256)
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._was_managed = bool(_nm_state(iface) not in ("", "unmanaged"))

    @property
    def fresh(self) -> bool:
        return self.rssi is not None and time.monotonic() - self.at < 2.0

    @property
    def pps(self) -> float:
        if not self._stamps:
            return 0.0
        now = time.monotonic()
        recent = [stamp for stamp in self._stamps if now - stamp <= 2.0]
        return round(len(recent) / 2.0, 1)

    def start(self) -> bool:
        ok, message = set_monitor_mode(self.iface, self.channel)
        if not ok:
            self.error = message
            return False
        try:
            sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW,
                                 socket.htons(_ETH_P_ALL))
            sock.bind((self.iface, 0))
            sock.settimeout(0.4)
        except OSError as exc:
            self.error = str(exc)
            restore_managed(self.iface, self._was_managed)
            return False
        self._sock = sock
        stop = threading.Event()
        self._stop = stop
        self._thread = threading.Thread(target=self._loop, args=(stop,),
                                        name="cinder-monitor", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.5)
        if self._thread is thread and (thread is None or not thread.is_alive()):
            self._thread = None
        restore_managed(self.iface, self._was_managed)

    def _loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            sock = self._sock
            if sock is None:
                break
            try:
                data, _addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError as exc:
                if not stop.is_set():
                    self.error = str(exc)
                break
            rssi = packet_rssi(data, self.bssid)
            if rssi is None:
                continue
            now = time.monotonic()
            self.rssi = rssi
            self.at = now
            self.packets += 1
            self._stamps.append(now)
