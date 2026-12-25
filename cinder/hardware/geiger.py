"""Geiger-counter proximity clicks for the Wi-Fi signal hunter.

A single ``aplay`` process plays raw PCM from stdin.  A worker thread writes a
short click plus silence at an interval that shortens as the tracked signal gets
stronger, so the clicks speed up as you walk toward the transmitter.  This uses
only local audio (no network) and degrades to silence if ``aplay`` or the sound
device is missing.
"""

from __future__ import annotations

import math
import os
import random
import shutil
import struct
import subprocess
import threading
import time

RATE = 22050
CLICK_SECONDS = 0.022
#: Strongest/weakest signal the click cadence is mapped across.
WEAK_DBM = -95.0
STRONG_DBM = -35.0
SLOW_INTERVAL = 1.05
FAST_INTERVAL = 0.09


class GeigerError(RuntimeError):
    pass


def interval_for(rssi: float | None) -> float:
    """Seconds between clicks for an RSSI; stronger signal => faster clicks."""
    if rssi is None:
        return SLOW_INTERVAL
    level = max(WEAK_DBM, min(STRONG_DBM, float(rssi)))
    fraction = (level - WEAK_DBM) / (STRONG_DBM - WEAK_DBM)
    return round(SLOW_INTERVAL - fraction * (SLOW_INTERVAL - FAST_INTERVAL), 3)


def clicks_per_minute(rssi: float | None) -> int:
    return int(round(60.0 / interval_for(rssi)))


def _click_pcm() -> bytes:
    """Build one short, dry tick with a fast decay."""
    rng = random.Random(0xC1D3)
    count = max(1, int(RATE * CLICK_SECONDS))
    out = bytearray()
    for index in range(count):
        t = index / RATE
        envelope = math.exp(-t * 95.0)
        noise = rng.random() * 2.0 - 1.0
        tone = math.sin(2.0 * math.pi * 1900.0 * t)
        sample = int(32767 * 0.45 * envelope * (0.65 * tone + 0.35 * noise))
        out += struct.pack("<h", max(-32767, min(32767, sample)))
    return bytes(out)


class Geiger:
    """Background click player with a live, RSSI-driven cadence."""

    def __init__(self, device: str | None = None):
        self.device = device or os.environ.get("CINDER_AUDIO_DEVICE", "default")
        self.rssi: float | None = None
        self.error = ""
        self._click = _click_pcm()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def available(self) -> bool:
        return shutil.which("aplay") is not None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def update(self, rssi: float | None) -> None:
        self.rssi = rssi

    def start(self) -> None:
        if self.running:
            return
        if not self.available:
            raise GeigerError("aplay is not installed")
        self.error = ""
        stop = threading.Event()
        self._stop = stop
        self._thread = threading.Thread(target=self._run, args=(stop,),
                                        name="cinder-geiger", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.5)
        if self._thread is thread and (thread is None or not thread.is_alive()):
            self._thread = None

    def _run(self, stop: threading.Event) -> None:
        argv = ["aplay", "-q", "-t", "raw", "-f", "S16_LE", "-r", str(RATE),
                "-c", "1", "-"]
        if self.device and self.device != "default":
            argv[1:1] = ["-D", self.device]
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.PIPE,
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, bufsize=0)
        except OSError as exc:
            self.error = str(exc)
            return
        stdin = proc.stdin
        if stdin is None:
            proc.kill()
            self.error = "audio pipe unavailable"
            return
        click_pairs = len(self._click) // 2
        next_at = time.monotonic()
        try:
            while not stop.is_set():
                interval = interval_for(self.rssi)
                silence = max(0, int(RATE * interval) - click_pairs)
                block = self._click + b"\x00\x00" * silence
                stdin.write(block)
                stdin.flush()
                next_at += max(interval, CLICK_SECONDS)
                delay = next_at - time.monotonic()
                if delay > 0:
                    stop.wait(delay)
                else:
                    # Fell behind; drop the backlog instead of racing ahead.
                    next_at = time.monotonic()
                if proc.poll() is not None:
                    self.error = "audio player exited"
                    break
        except (BrokenPipeError, OSError) as exc:
            if not stop.is_set():
                self.error = str(exc)
        finally:
            try:
                stdin.close()
            except OSError:
                pass
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                except OSError:
                    pass
