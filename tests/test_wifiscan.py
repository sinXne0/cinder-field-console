"""Shared Wi-Fi scanner reference counting."""

from __future__ import annotations

import threading

from cinder.hardware import wifiscan


def test_shared_managers_are_shared_per_interface():
    wifiscan.reset()
    try:
        one = wifiscan.shared("wlan0")
        two = wifiscan.shared("wlan0")
        other = wifiscan.shared("wlan9")
        assert one is two
        assert one is not other
    finally:
        wifiscan.reset()


def test_shared_scanner_refcounts_owners():
    state = {"start": 0, "stop": 0}

    class FakeScanner:
        iface = "wlan0"
        cycles = 0
        total_seen = 0
        last_error = ""
        _thread = None

        def start(self):
            state["start"] += 1

        def stop(self):
            state["stop"] += 1

        def elapsed(self):
            return 1.0

        def snapshot(self):
            return 0, 0, []

    manager = object.__new__(wifiscan.SharedWifiScanner)
    manager.scanner = FakeScanner()
    manager.iface = "wlan0"
    manager._owners = set()
    manager._lock = threading.Lock()

    manager.acquire("spectrum")
    manager.acquire("wifi-live")
    assert state == {"start": 1, "stop": 0}
    manager.release("spectrum")
    assert state == {"start": 1, "stop": 0}
    manager.release("wifi-live")
    assert state == {"start": 1, "stop": 1}
