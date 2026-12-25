"""RuView ESP32-C6 CSI/vitals receiver.

The C6 firmware streams UDP packets to the CardputerZero.  Two packet types are
understood:

* ``0xC5110002`` — 32-byte vitals: presence, breathing, heart rate, motion,
  person count, RSSI.
* ``0xC5110001`` — ADR-018 CSI frames.  The listener counts them and keeps the
  RSSI/channel metadata; the heavy CSI processing stays on the C6.

The listener is read-only local UDP.  It never sends to the C6.
"""

from __future__ import annotations

import math
import socket
import struct
import threading
import time
from collections import deque

MAGIC_CSI = 0xC5110001
MAGIC_VITALS = 0xC5110002
DEFAULT_PORT = 5005
VITALS = struct.Struct("<IBBHIbB2xffII")
CSI_HEADER = struct.Struct("<IBBHIIbbBB")


def parse_vitals(data: bytes) -> dict | None:
    if len(data) < VITALS.size:
        return None
    (magic, node, flags, breathing, heart, rssi, persons,
     motion_energy, presence_score, timestamp, _reserved) = VITALS.unpack_from(data)
    if magic != MAGIC_VITALS:
        return None
    return {
        "node": node,
        "presence": bool(flags & 0x01),
        "fall": bool(flags & 0x02),
        "motion": bool(flags & 0x04),
        "breathing_bpm": breathing / 100.0 if breathing else None,
        "heart_bpm": heart / 10000.0 if heart else None,
        "rssi": rssi,
        "persons": persons,
        "motion_energy": motion_energy,
        "presence_score": presence_score,
        "timestamp": timestamp,
    }


def feature_vector(amplitudes: list[float], bins: int = 64) -> list[float]:
    if not amplitudes:
        return []
    if len(amplitudes) > bins:
        step = len(amplitudes) / bins
        values = []
        for index in range(bins):
            start = int(index * step)
            end = max(start + 1, int((index + 1) * step))
            values.append(sum(amplitudes[start:end]) / (end - start))
    else:
        values = list(amplitudes) + [0.0] * (bins - len(amplitudes))
    norm = math.sqrt(sum(value * value for value in values))
    if norm:
        values = [value / norm for value in values]
    return values


def parse_csi(data: bytes) -> dict | None:
    if len(data) < CSI_HEADER.size:
        return None
    (magic, node, antennas, subcarriers, freq, seq, rssi, noise, ppdu,
     flags) = CSI_HEADER.unpack_from(data)
    if magic != MAGIC_CSI:
        return None
    amplitudes = []
    for index in range(CSI_HEADER.size, len(data) - 1, 2):
        i = struct.unpack_from("<b", data, index)[0]
        q = struct.unpack_from("<b", data, index + 1)[0]
        amplitudes.append(math.sqrt(i * i + q * q))
    return {
        "node": node,
        "antennas": antennas,
        "subcarriers": subcarriers,
        "freq_mhz": freq,
        "sequence": seq,
        "rssi": rssi,
        "noise": noise,
        "ppdu": ppdu,
        "flags": flags,
        "bytes": len(data),
        "amplitudes": amplitudes,
    }


class CsiListener:
    def __init__(self, port: int = DEFAULT_PORT, host: str = "0.0.0.0"):
        self.port = int(port)
        self.host = host
        self.running = False
        self.error = ""
        self.vitals: dict | None = None
        self.last_csi: dict | None = None
        self.last_vitals_at = 0.0
        self.last_csi_at = 0.0
        self.vitals_packets = 0
        self.csi_packets = 0
        self.last_feature: list[float] | None = None
        self.features: deque[tuple[float, list[float]]] = deque(maxlen=500)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._sock: socket.socket | None = None

    def start(self) -> None:
        if self.running or (self._thread is not None
                            and self._thread.is_alive()):
            return
        stop = threading.Event()
        self._stop = stop
        self.error = ""
        self._thread = threading.Thread(target=self._loop, args=(stop,),
                                        name="cinder-csi", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.5)
        if self._thread is thread and (thread is None or not thread.is_alive()):
            self._thread = None
        self.running = False

    @property
    def fresh(self) -> bool:
        return bool(self.last_vitals_at and time.monotonic() - self.last_vitals_at < 4.0)

    def snapshot(self) -> dict:
        vitals = dict(self.vitals or {})
        # RuView's scores are not guaranteed to be 0..1; map them smoothly.
        score = vitals.get("presence_score")
        motion = 0.0
        if vitals.get("presence") or vitals.get("motion"):
            value = float(score) if isinstance(score, (int, float)) else 0.0
            motion = min(100.0, 25.0 + 18.0 * math.log1p(max(0.0, value)))
        if vitals.get("motion"):
            motion = max(motion, 35.0)
        return {
            "running": self.running,
            "port": self.port,
            "error": self.error,
            "fresh": self.fresh,
            "vitals": vitals,
            "motion": round(motion, 1),
            "vitals_packets": self.vitals_packets,
            "csi_packets": self.csi_packets,
            "feature_count": len(self.features),
            "last_vitals": round(time.monotonic() - self.last_vitals_at, 1)
            if self.last_vitals_at else None,
            "last_csi": self.last_csi,
        }

    def _loop(self, stop: threading.Event) -> None:
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.host, self.port))
            sock.settimeout(0.5)
            self._sock = sock
            self.running = True
            while not stop.is_set():
                try:
                    data, _addr = sock.recvfrom(4096)
                except socket.timeout:
                    continue
                except OSError as exc:
                    if not stop.is_set():
                        self.error = str(exc)
                    break
                now = time.monotonic()
                if data[:4] == struct.pack("<I", MAGIC_VITALS):
                    parsed = parse_vitals(data)
                    if parsed:
                        self.vitals = parsed
                        self.vitals_packets += 1
                        self.last_vitals_at = now
                elif data[:4] == struct.pack("<I", MAGIC_CSI):
                    parsed = parse_csi(data)
                    if parsed:
                        self.last_csi = parsed
                        self.csi_packets += 1
                        self.last_csi_at = now
                        feature = feature_vector(parsed.get("amplitudes") or [])
                        if feature:
                            self.last_feature = feature
                            self.features.append((now, feature))
        except OSError as exc:
            self.error = str(exc)
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            self._sock = None
            self.running = False
