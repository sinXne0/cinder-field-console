"""Health and storage centre tests."""

from __future__ import annotations

from types import SimpleNamespace

from cinder.app import App
from cinder.hardware import health
from cinder.screens.health import HealthScreen


def _paths(tmp_path):
    return SimpleNamespace(data=tmp_path, logs=tmp_path / "logs",
                           cache=tmp_path / "cache")


def test_directory_bytes_skips_symlinks(tmp_path):
    (tmp_path / "a.txt").write_text("1234", encoding="utf-8")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "b.txt").write_text("123456", encoding="utf-8")
    try:
        (tmp_path / "link").symlink_to(sub)
    except OSError:
        pass
    size, files, complete = health.directory_bytes(tmp_path)
    assert size == 10
    assert files == 2
    assert complete


def test_storage_report_categories(tmp_path):
    paths = _paths(tmp_path)
    (tmp_path / "loot").mkdir()
    (tmp_path / "loot" / "a.pcap").write_bytes(b"x" * 33)
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "session.log").write_text("log", encoding="utf-8")
    report = health.storage_report(paths)
    names = {row["name"]: row for row in report}
    assert names["Loot"]["bytes"] == 33
    assert names["Loot"]["files"] == 1
    assert names["Logs"]["bytes"] == 3
    assert names["OTA backups"]["path"] == "/opt/cinder-backup-*"


def test_snapshot_and_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(health.system, "memory", lambda: (400, 200))
    monkeypatch.setattr(health.system, "temperature_c", lambda: 48.0)
    monkeypatch.setattr(health.system, "uptime", lambda: "1h 02m")
    monkeypatch.setattr(health, "battery_status", lambda: {
        "capacity": 77, "status": "Discharging", "voltage": 3_900_000,
        "runtime_hours": 2.5, "text": "battery: 77% Discharging",
    })
    monkeypatch.setattr(health, "throttled_status", lambda: "OK")
    monkeypatch.setattr(health, "service_status", lambda: {"Cinder": "active"})
    monkeypatch.setattr(health, "disk_usage", lambda: {
        "total": 10 ** 10, "used": 4 * 10 ** 9, "free": 6 * 10 ** 9,
        "percent": 40,
    })
    data = health.snapshot(_paths(tmp_path))
    assert data["temp_state"] == "OK"
    assert data["disk_state"] == "OK"
    assert data["battery"]["capacity"] == 77
    lines = health.snapshot_lines(data)
    assert any("temperature" in line for line in lines)
    assert any("runtime" in line for line in lines)


def test_health_screen_builds_and_draws(tmp_path):
    app = App(sim=True, data_dir=tmp_path)
    try:
        screen = HealthScreen(app)
        screen._loaded(({
            "temp_c": 48.0, "temp_state": "OK",
            "memory_total": 400, "memory_available": 200,
            "load": (0.1, 0.2, 0.3), "uptime": "1h",
            "disk": {"total": 1000, "used": 400, "free": 600, "percent": 40},
            "disk_state": "OK", "battery": {"capacity": 77,
                                             "status": "Discharging"},
            "throttled": "OK", "services": {"Cinder": "active"},
        }, [{"name": "Loot", "path": str(tmp_path), "bytes": 12,
             "files": 1, "complete": True}]))
        app.push(screen)
        app.draw()
        assert app.canvas.image.size == (320, 170)
        assert any("Storage breakdown" in item.label
                   for item in screen.menu.items)
    finally:
        app.shutdown()


def test_prune_helpers_delegate(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(health.update, "download_dir", lambda paths: tmp_path)
    monkeypatch.setattr(health.update, "cleanup_downloads",
                        lambda path, keep=1: calls.append((path, keep)) or [])
    ok, message = health.prune_ota(_paths(tmp_path))
    assert ok and calls == [(tmp_path, 1)]
    monkeypatch.setattr(health.update, "prune_backups",
                        lambda root, keep=1: calls.append((root, keep)) or [])
    ok, message = health.prune_backups()
    assert ok and "0 update backup" in message
