"""One ref-counted Wi-Fi scanner shared by Live Scan and Spectrum.

Both screens used to start their own ``iw scan`` loop. That doubled radio time
and CPU. This module keeps one scanner per interface and only stops it when
the last screen releases it.
"""

from __future__ import annotations

import threading

from . import recon, wifi

_lock = threading.Lock()
_registry: dict[str, "SharedWifiScanner"] = {}


class SharedWifiScanner:
    def __init__(self, iface: str | None = None):
        self.scanner = wifi.WifiScanner(iface=iface)
        self.iface = self.scanner.iface
        self._owners: set[str] = set()
        self._lock = threading.Lock()

    def acquire(self, owner: str) -> None:
        with self._lock:
            if not self._owners:
                self.scanner.start()
            self._owners.add(owner)

    def release(self, owner: str) -> None:
        with self._lock:
            self._owners.discard(owner)
            if not self._owners:
                self.scanner.stop()

    def restart(self) -> None:
        with self._lock:
            self.scanner.stop()
            if self._owners:
                self.scanner.start()

    @property
    def running(self) -> bool:
        thread = getattr(self.scanner, "_thread", None)
        return bool(thread is not None and thread.is_alive())

    def snapshot(self):
        return self.scanner.snapshot()

    @property
    def cycles(self) -> int:
        return self.scanner.cycles

    @property
    def total_seen(self) -> int:
        return self.scanner.total_seen

    @property
    def last_error(self) -> str:
        return self.scanner.last_error

    def elapsed(self) -> float:
        return self.scanner.elapsed()


def shared(iface: str | None = None) -> SharedWifiScanner:
    target = iface or recon.managed_iface(prefer_default=True)
    key = target or ""
    with _lock:
        manager = _registry.get(key)
        if manager is None:
            manager = SharedWifiScanner(target or None)
            _registry[key] = manager
        return manager


def reset() -> None:
    """Stop and forget all shared scanners (tests/shutdown)."""
    global _registry
    with _lock:
        managers = list(_registry.values())
        _registry = {}
    for manager in managers:
        manager.scanner.stop()
