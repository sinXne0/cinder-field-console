"""System loot browser: listing, safe preview and guarded deletion."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

from cinder.hardware import loot


def make_paths(tmp_path: Path):
    return SimpleNamespace(data=tmp_path)


def test_files_and_summary_are_scoped_to_loot(tmp_path):
    base = tmp_path / "loot"
    (base / "handshakes").mkdir(parents=True)
    (base / "handshakes" / "a.22000").write_text("hash", encoding="utf-8")
    (base / "notes.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("secret", encoding="utf-8")
    paths = make_paths(tmp_path)

    rows = loot.files(paths)
    assert {row.rel for row in rows} == {"handshakes/a.22000", "notes.txt"}
    info = loot.summary(paths)
    assert info["files"] == 2
    assert info["bytes"] == 9
    assert info["root"] == base


def test_preview_text_and_binary(tmp_path):
    base = tmp_path / "loot"
    base.mkdir()
    text = base / "capture.txt"
    text.write_text("line one\nline two\n", encoding="utf-8")
    binary = base / "capture.pcap"
    binary.write_bytes(b"\x00\x01\x02hello\x00")
    paths = make_paths(tmp_path)

    lines, is_binary = loot.preview(text, paths)
    assert not is_binary
    assert lines == ["line one", "line two"]
    lines, is_binary = loot.preview(binary, paths)
    assert is_binary
    assert "binary file" in lines[0]
    assert any("00000000" in line for line in lines)


def test_preview_refuses_paths_outside_loot(tmp_path):
    base = tmp_path / "loot"
    base.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("nope", encoding="utf-8")
    lines, is_binary = loot.preview(outside, make_paths(tmp_path))
    assert is_binary
    assert "outside" in lines[0].lower()


def test_delete_only_inside_loot(tmp_path):
    base = tmp_path / "loot"
    base.mkdir()
    inside = base / "remove.txt"
    inside.write_text("x", encoding="utf-8")
    outside = tmp_path / "keep.txt"
    outside.write_text("x", encoding="utf-8")
    paths = make_paths(tmp_path)

    assert loot.delete(outside, paths)[0] is False
    assert outside.exists()
    assert loot.delete(base, paths)[0] is False
    assert base.exists()
    assert loot.delete(inside, paths)[0] is True
    assert not inside.exists()


def test_delete_refuses_symlink(tmp_path):
    base = tmp_path / "loot"
    base.mkdir()
    target = tmp_path / "target.txt"
    target.write_text("x", encoding="utf-8")
    link = base / "link.txt"
    try:
        os.symlink(target, link)
    except OSError:
        return
    assert loot.delete(link, make_paths(tmp_path))[0] is False
    assert target.exists()


def test_clear_all_keeps_root_and_blocks_active_capture(tmp_path):
    base = tmp_path / "loot"
    (base / "handshakes").mkdir(parents=True)
    (base / "handshakes" / "a.22000").write_text("x", encoding="utf-8")
    (base / "notes.txt").write_text("x", encoding="utf-8")
    paths = make_paths(tmp_path)

    class Running:
        running = True

    app = SimpleNamespace(pwnagotchi=Running())
    assert loot.active_capture(app) == "Pwnagotchi"
    ok, message = loot.clear(paths)
    assert ok, message
    assert base.is_dir()
    assert list(base.iterdir()) == []


def test_clear_all_removes_symlink_without_following(tmp_path):
    base = tmp_path / "loot"
    base.mkdir()
    target = tmp_path / "keep.txt"
    target.write_text("keep", encoding="utf-8")
    link = base / "link.txt"
    try:
        os.symlink(target, link)
    except OSError:
        return
    ok, message = loot.clear(make_paths(tmp_path))
    assert ok, message
    assert target.exists()
    assert not link.exists()


def test_loot_screen_constructs_and_previews(tmp_path):
    from cinder.app import App
    from cinder.screens.loot import LootScreen

    (tmp_path / "loot").mkdir()
    (tmp_path / "loot" / "notes.txt").write_text("hello", encoding="utf-8")
    app = App(sim=True, data_dir=tmp_path)
    try:
        screen = LootScreen(app)
        app.push(screen)
        app.draw()
        assert app.canvas.image.size == (320, 170)
        assert screen.all_items[0].label == "notes.txt"
        screen.on_activate(screen.all_items[0])
        app.draw()
        app.pop()
    finally:
        app.shutdown()


def test_system_screen_lists_loot(tmp_path):
    from cinder.app import App
    from cinder.screens.system_screen import SystemScreen

    (tmp_path / "loot").mkdir()
    (tmp_path / "loot" / "notes.txt").write_text("hello", encoding="utf-8")
    app = App(sim=True, data_dir=tmp_path)
    try:
        screen = SystemScreen(app)
        screen.on_enter()
        labels = [item.label for item in screen.all_items]
        assert "Loot" in labels
    finally:
        app.shutdown()
