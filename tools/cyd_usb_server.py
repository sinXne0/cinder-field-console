#!/usr/bin/env python3
"""Stream Cinder's framebuffer to a CYD over the CH340 USB serial link.

Run on the Cardputer as root.  It waits for the CYD's CH340 (/dev/ttyUSB0 or
the by-id link), then writes the same CYD1 frames used by the Wi-Fi server.

This is the fallback path when the CYD is plugged into the Cardputer's USB-C
host port and no Wi-Fi is available.
"""

from __future__ import annotations

import glob
import os
import struct
import time
from pathlib import Path

import serial
from serial.tools import list_ports

MAGIC = b"CYD1"
HEADER = struct.Struct("<4sHHHI")
WIDTH = 320
HEIGHT = 170
BPP = 16
STRIDE = WIDTH * 2
BAUD = 921600

BY_ID = "/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0"
GPS_MARKERS = (b"$GP", b"$GN", b"$GL", b"$GA", b"$BD", b"\xb5\x62")


def looks_like_gps(port: str) -> bool:
    """Read-only probe so a CH340 GPS is never mistaken for the CYD display."""
    for baud in (9600, 38400, 4800, 115200):
        try:
            ser = serial.Serial(port, baud, timeout=0.4)
            try:
                data = ser.read(256)
            finally:
                ser.close()
        except (serial.SerialException, OSError):
            continue
        if any(marker in data for marker in GPS_MARKERS):
            return True
    return False


def _candidates() -> list[str]:
    found: list[str] = []
    if Path(BY_ID).exists():
        found.append(BY_ID)
    for info in list_ports.comports():
        if info.vid == 0x1A86 and info.pid == 0x7523:
            found.append(info.device)
    for pattern in ("/dev/ttyUSB*", "/dev/ttyACM*"):
        found.extend(sorted(glob.glob(pattern)))
    return list(dict.fromkeys(found))


def find_port() -> str | None:
    for port in _candidates():
        if looks_like_gps(port):
            print(f"cyd-usb: skipping GPS/NMEA on {port}", flush=True)
            continue
        return port
    return None


def read_fb(fd: int) -> bytes:
    data = os.pread(fd, STRIDE * HEIGHT, 0)
    if len(data) != STRIDE * HEIGHT:
        raise OSError(f"short framebuffer read: {len(data)}")
    return data


def stream(port: str) -> None:
    print(f"cyd-usb: opening {port} at {BAUD}", flush=True)
    ser = serial.Serial(port, BAUD, timeout=1, write_timeout=3)
    try:
        ser.reset_input_buffer()
        fd = os.open("/dev/fb0", os.O_RDONLY)
        last = b""
        last_sent = 0.0
        try:
            print("cyd-usb: streaming", flush=True)
            while True:
                frame = read_fb(fd)
                now = time.monotonic()
                if frame != last:
                    ser.write(HEADER.pack(MAGIC, WIDTH, HEIGHT, BPP, len(frame)))
                    ser.write(frame)
                    ser.flush()
                    last = frame
                    last_sent = now
                elif now - last_sent >= 1.0:
                    ser.write(HEADER.pack(MAGIC, WIDTH, HEIGHT, BPP, 0))
                    ser.flush()
                    last_sent = now
                time.sleep(0.20)
        finally:
            os.close(fd)
    finally:
        ser.close()


def main() -> int:
    while True:
        port = find_port()
        if not port:
            time.sleep(2)
            continue
        try:
            stream(port)
        except (serial.SerialException, OSError, TimeoutError) as exc:
            print(f"cyd-usb: {exc}; retrying", flush=True)
            time.sleep(2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
