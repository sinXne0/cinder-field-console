#!/usr/bin/env python3
"""Stream Cinder's 320x170 RGB565 framebuffer to a CYD display over TCP.

Run on the Cardputer as root (reading /dev/fb0 needs it):

    sudo python3 cyd_mirror_server.py --bind 0.0.0.0 --port 8099

The CYD firmware connects, reads one 14-byte header, then one frame:

    magic  b"CYD1"
    width  uint16 little-endian
    height uint16 little-endian
    bpp    uint16 little-endian
    length uint32 little-endian

Frame bytes are little-endian RGB565, 320x170, 640-byte stride.
"""

from __future__ import annotations

import argparse
import os
import socket
import struct
import threading
import time
from pathlib import Path

MAGIC = b"CYD1"
HEADER = struct.Struct("<4sHHHI")
WIDTH = 320
HEIGHT = 170
BPP = 16
STRIDE = WIDTH * 2

_stop = threading.Event()


def read_fb(fd: int, length: int) -> bytes:
    data = os.pread(fd, length, 0)
    if len(data) != length:
        raise OSError(f"short framebuffer read: {len(data)} of {length}")
    return data


def serve_client(conn: socket.socket, addr, fb_path: str, fps: float) -> None:
    print(f"cyd: connected {addr[0]}:{addr[1]}", flush=True)
    delay = 1.0 / max(0.5, fps)
    fd = -1
    last = b""
    last_sent = 0.0
    try:
        fd = os.open(fb_path, os.O_RDONLY)
        conn.settimeout(30.0)
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        while not _stop.is_set():
            frame = read_fb(fd, STRIDE * HEIGHT)
            now = time.monotonic()
            if frame != last:
                header = HEADER.pack(MAGIC, WIDTH, HEIGHT, BPP, len(frame))
                conn.sendall(header)
                conn.sendall(frame)
                last = frame
                last_sent = now
            elif now - last_sent >= 1.0:
                # Zero-length frame: keep the CYD connection alive while the
                # screen is static.  The client skips the draw.
                conn.sendall(HEADER.pack(MAGIC, WIDTH, HEIGHT, BPP, 0))
                last_sent = now
            time.sleep(delay)
    except (BrokenPipeError, ConnectionResetError, TimeoutError):
        pass
    except OSError as exc:
        print(f"cyd: {addr[0]} stopped: {exc}", flush=True)
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            conn.close()
        except OSError:
            pass
        print(f"cyd: disconnected {addr[0]}:{addr[1]}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1",
                        help="bind address (use 0.0.0.0 only on a trusted LAN)")
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--max-clients", type=int, default=2)
    parser.add_argument("--fb", default="/dev/fb0")
    parser.add_argument("--fps", type=float, default=5.0)
    args = parser.parse_args()

    if not Path(args.fb).exists():
        parser.error(f"framebuffer not found: {args.fb}")

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((args.bind, args.port))
    sock.listen(4)
    sock.settimeout(1.0)
    print(f"cyd: streaming {args.fb} on {args.bind}:{args.port} at {args.fps:g} fps",
          flush=True)

    threads: list[threading.Thread] = []
    try:
        while not _stop.is_set():
            try:
                conn, addr = sock.accept()
            except socket.timeout:
                continue
            if len(threads) >= max(1, args.max_clients):
                try:
                    conn.close()
                except OSError:
                    pass
                continue
            thread = threading.Thread(
                target=serve_client, args=(conn, addr, args.fb, args.fps),
                daemon=True,
            )
            thread.start()
            threads = [t for t in threads if t.is_alive()]
            threads.append(thread)
    except KeyboardInterrupt:
        pass
    finally:
        _stop.set()
        sock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
