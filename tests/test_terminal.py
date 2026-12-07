"""Kali terminal input mapping and output buffering."""

from __future__ import annotations

from cinder.app import App
from cinder.input.keys import KeyEvent
from cinder.screens.terminal import TerminalScreen


def test_terminal_key_encoding(tmp_path, monkeypatch):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = TerminalScreen(app)
        writes = []
        monkeypatch.setattr(screen, "_write", writes.append)
        screen.on_key(KeyEvent("a", "a"))
        screen.on_key(KeyEvent("enter"))
        screen.on_key(KeyEvent("backspace"))
        screen.on_key(KeyEvent("c", "c", ctrl=True))
        screen.on_key(KeyEvent("up"))
        assert writes == [b"a", b"\r", b"\x7f", b"\x03", b"\x1b[A"]
    finally:
        app.shutdown()


def test_terminal_types_arrow_letters(tmp_path, monkeypatch):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = TerminalScreen(app)
        writes = []
        monkeypatch.setattr(screen, "_write", writes.append)
        for letter in "zxcf":
            event = screen.normalize_key(KeyEvent(letter, letter))
            assert event.key == letter and event.ch == letter
            screen.on_key(event)
        assert writes == [b"z", b"x", b"c", b"f"]
        # Real arrow events still reach the shell.
        screen.on_key(screen.normalize_key(KeyEvent("left")))
        assert writes[-1] == b"\x1b[D"
    finally:
        app.shutdown()


def test_terminal_caps_a_runaway_line(tmp_path):
    from cinder.screens import terminal

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = TerminalScreen(app)
        screen._feed(b"x" * (terminal.MAX_LINE * 3))
        assert len(screen.current) == terminal.MAX_LINE
        # The tail is kept, and a newline still flushes a bounded line.
        assert screen.current.endswith("x")
        screen._feed(b"\n")
        assert len(screen.lines[-1]) == terminal.MAX_LINE
    finally:
        app.shutdown()


def test_terminal_ansi_and_line_buffering(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = TerminalScreen(app)
        screen._feed(b"\x1b[31mhello\x1b[0m\nworld")
        assert screen.lines[-1] == "hello"
        assert screen.current == "world"
        screen._feed(b"!\n")
        assert screen.lines[-1] == "world!"
        screen._feed(b"\x1b[2Jfresh")
        assert screen.lines == []
        assert screen.current == "fresh"
    finally:
        app.shutdown()


def test_terminal_handles_crlf_and_lone_carriage_return(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = TerminalScreen(app)
        screen._feed(b"progress 10%\rprogress 90%\r\n")
        assert screen.lines[-1] == "progress 90%"
        assert screen.current == ""
        screen._feed(b"caf\xc3")
        screen._feed(b"\xa9\n")
        assert screen.lines[-1] == "caf\xe9"
    finally:
        app.shutdown()


def test_terminal_scrollback_keys(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        screen = TerminalScreen(app)
        screen.lines = [f"line {i}" for i in range(40)]
        assert screen.on_key(KeyEvent("up", ctrl=True))
        assert screen.scroll == 3
        screen.on_key(KeyEvent("up", ctrl=True))
        assert screen.scroll == 6
        screen.on_key(KeyEvent("down", ctrl=True))
        assert screen.scroll == 3
        # A normal key returns the view to the live bottom.
        screen.on_key(KeyEvent("a", "a"))
        assert screen.scroll == 0
    finally:
        app.shutdown()
