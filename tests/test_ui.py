"""Screen construction and 320x170 rendering smoke tests."""

from __future__ import annotations

import os
import struct

import pytest
from PIL import Image

from cinder import theme
from cinder.app import App
from cinder.screens.home import MODULES, HomeScreen, _make_screen
from cinder.ui.canvas import Canvas, _to_rgb565
from cinder.ui.fonts import FontBook


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    data = tmp_path_factory.mktemp("cinder-data")
    instance = App(sim=True, data_dir=data)
    yield instance
    instance.shutdown()


def test_home_renders(app):
    app.replace_root(HomeScreen(app))
    app.draw()
    assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
    assert app.display.last is not None


@pytest.mark.parametrize("key", [m[0] for m in MODULES if m[0] != "help"])
def test_every_module_constructs_and_draws(app, key):
    app.replace_root(HomeScreen(app))
    screen = _make_screen(app, key)
    assert screen is not None, key
    app.push(screen)
    app.draw()
    assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
    app.pop()
    app.draw()


def test_recovery_screen_draws(app):
    from cinder.screens.recovery import RecoveryScreen
    app.replace_root(HomeScreen(app))
    app.push(RecoveryScreen(app))
    app.draw()
    assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
    app.pop()


def test_help_draws(app):
    from cinder.screens.base import HelpScreen
    app.replace_root(HomeScreen(app))
    app.push(HelpScreen(app))
    app.draw()
    app.pop()


def test_updates_screen_draws(app):
    from cinder.screens.system_screen import UpdatesScreen
    app.replace_root(HomeScreen(app))
    app.push(UpdatesScreen(app))
    app.draw()
    assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
    app.pop()


def test_capability_screen_lists_every_probe(app):
    from cinder.screens.system_screen import CapabilityScreen
    app.replace_root(HomeScreen(app))
    screen = CapabilityScreen(app)
    app.push(screen)
    app.draw()
    assert len(screen.all_items) == len(app.caps)
    assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
    app.pop()


def test_type_scale_and_home_carousel_fit_the_panel():
    assert theme.BODY_FONT >= 11
    assert theme.TITLE_FONT >= 16
    assert theme.SMALL_FONT >= 9
    assert theme.ROW_H >= 19
    # One large centre card and a segmented position strip below it.
    from cinder.screens.home import (CAROUSEL_CY, CATEGORY_ORDER, CENTER_H,
                                     INDICATOR_Y)
    top = CAROUSEL_CY - CENTER_H // 2
    bottom = CAROUSEL_CY + CENTER_H // 2
    assert top > theme.CONTENT_TOP
    assert bottom < INDICATOR_Y
    assert INDICATOR_Y + 6 <= theme.CONTENT_BOTTOM
    assert len(CATEGORY_ORDER) == 4
    assert all(row[4] in CATEGORY_ORDER for row in MODULES)
    assert {row[4] for row in MODULES} == set(CATEGORY_ORDER)


def test_proportional_and_mono_faces_measure_differently(app):
    wide = app.canvas.text_width("mmmmmmmmmm", theme.BODY_FONT)
    mono = app.canvas.text_width("mmmmmmmmmm", theme.BODY_FONT, mono=True)
    assert wide != mono
    fitted = app.canvas.fit("a very long menu label that must shorten", 90, theme.BODY_FONT)
    assert app.canvas.text_width(fitted, theme.BODY_FONT) <= 90


def test_live_scan_screen_renders_sim(app):
    from cinder.screens.wifi import WifiLiveScanScreen
    app.replace_root(HomeScreen(app))
    screen = WifiLiveScanScreen(app)
    app.push(screen)
    app.draw()
    assert screen.scanner is None  # simulator: no background thread
    assert len(screen._entries) == 4
    assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
    app.pop()


def test_start_screen_wifi_boots_into_wifi(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.settings.start_screen = "wifi"
        app.push_initial()
        assert type(app.screen).__name__ == "WifiScreen"
        app.pop()
        assert type(app.screen).__name__ == "HomeScreen"
    finally:
        app.shutdown()


def test_start_screen_defaults_to_home(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.push_initial()
        assert type(app.screen).__name__ == "HomeScreen"
    finally:
        app.shutdown()


def test_home_navigation_changes_selection(app):
    screen = HomeScreen(app)
    app.replace_root(screen)
    assert screen.category == 0
    assert screen.local_index == 0
    assert screen.index == screen.current_deck()[0]
    from cinder.input.keys import KeyEvent
    assert screen.on_key(KeyEvent("right"))
    assert screen.local_index == 1
    assert screen.index == screen.current_deck()[1]
    # Down changes category and resets to that category's first card.
    assert screen.on_key(KeyEvent("down"))
    assert screen.category == 1
    assert screen.local_index == 0
    assert screen.index == screen.current_deck()[0]
    # Up returns to the first category.
    assert screen.on_key(KeyEvent("up"))
    assert screen.category == 0
    # Left wraps inside the current category and animates.
    screen.on_key(KeyEvent("left"))
    last = len(screen.current_deck()) - 1
    assert screen.local_index == last
    for _ in range(40):
        screen.on_tick(0.0)
    assert abs(screen.visual_index - float(last)) < 0.05
    # Direct selection is used by the screenshot renderer.
    screen.select_key("payloads")
    assert screen.category_key == "tools"
    assert MODULES[screen.index][0] == "payloads"


# -- performance regressions -------------------------------------------------
# These guard the fast paths added in 0.38.7: memoised measurements, binary
# search in fit/wrap, native RGB565 packing and background system polling.

def test_measure_and_advance_are_cached():
    class FakeFont:
        def __init__(self):
            self.boxes = 0
            self.lengths = 0
            self.masks = 0

        def getbbox(self, text):
            self.boxes += 1
            return (0, 0, 7 * len(text), 11)

        def getlength(self, text):
            self.lengths += 1
            return 9

        def getmask2(self, text, mode, **kwargs):
            self.masks += 1
            return object(), (0, 0)

    book = FontBook()
    fake = FakeFont()
    book.get = lambda *args, **kwargs: fake  # type: ignore[method-assign]
    assert book.measure("hello", 13) == (35, 11)
    assert book.measure("hello", 13) == (35, 11)
    assert fake.boxes == 1
    assert book.advance(13) == 9
    assert book.advance(13) == 9
    assert fake.lengths == 1
    assert book.mask("hello", 13, anchor="lm") == book.mask("hello", 13, anchor="lm")
    assert fake.masks == 1


def test_canvas_text_matches_pil_rendering(app):
    from PIL import ImageDraw

    text = "Hello 123"
    for anchor in (None, "la", "lm", "mm", "ma", "rm", "ra", "rb"):
        for mono in (False, True):
            for bold in (False, True):
                for xy in ((100, 80), (100.5, 80.25)):
                    expected = Image.new("RGB", (theme.WIDTH, theme.HEIGHT), theme.BG)
                    ImageDraw.Draw(expected).text(
                        xy, text, font=app.fonts.get(theme.BODY_FONT, bold, mono),
                        fill=(200, 220, 240), anchor=anchor)
                    canvas = Canvas(app.fonts)
                    canvas.reset()
                    canvas.text(xy, text, theme.BODY_FONT, (200, 220, 240),
                                bold=bold, anchor=anchor, mono=mono)
                    assert canvas.image.tobytes() == expected.tobytes()


def _reference_fit(canvas, text, width, size, bold, ellipsis="\u2026"):
    if canvas.text_width(text, size, bold) <= width:
        return text
    while text and canvas.text_width(text + ellipsis, size, bold) > width:
        text = text[:-1]
    return text + ellipsis


def _reference_wrap(canvas, text, width, size, bold):
    out = []
    for paragraph in str(text).split("\n"):
        line = ""
        for chunk in paragraph.split(" "):
            word = chunk
            trial = word if not line else line + " " + word
            if canvas.text_width(trial, size, bold) <= width:
                line = trial
            else:
                if line:
                    out.append(line)
                while canvas.text_width(word, size, bold) > width and len(word) > 1:
                    cut = len(word)
                    while cut > 1 and canvas.text_width(word[:cut], size, bold) > width:
                        cut -= 1
                    out.append(word[:cut])
                    word = word[cut:]
                line = word
        out.append(line)
    return out


def test_fit_and_wrap_match_linear_reference(app):
    samples = [
        "A very long menu label that must be shortened",
        "Wi-Fi Monitor",
        "CINDER FIELD CONSOLE",
        "packet capture and traffic analysis",
        "short",
        "",
    ]
    wrap_samples = samples + ["one\nhard-wrapped-paragraph-that-needs-splitting"]
    for text in samples:
        for width in (20, 45, 90, 180, 400):
            for bold in (False, True):
                assert (app.canvas.fit(text, width, theme.BODY_FONT, bold)
                        == _reference_fit(app.canvas, text, width, theme.BODY_FONT, bold))
    for text in wrap_samples:
        for width in (20, 45, 90, 180, 400):
            for bold in (False, True):
                assert (app.canvas.wrap(text, width, theme.BODY_FONT, bold)
                        == _reference_wrap(app.canvas, text, width, theme.BODY_FONT, bold))


def test_rgb565_packing_matches_reference():
    pixels = [
        (0, 0, 0), (255, 255, 255), (255, 0, 0), (0, 255, 0),
        (0, 0, 255), (18, 52, 86), (200, 100, 50), (1, 2, 3),
    ]
    image = Image.new("RGB", (len(pixels), 1))
    image.putdata(pixels)
    expected = b"".join(
        struct.pack("<H", ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3))
        for r, g, b in pixels
    )
    assert _to_rgb565(image) == expected


def test_fb_owner_poll_publishes_change(app, monkeypatch):
    monkeypatch.setattr(app, "_external_fb_pid", lambda: 4242)
    app.external_fb_pid = None
    app.dirty = False
    try:
        app._poll_fb_owner()
        assert app.external_fb_pid == 4242
        assert app.dirty is True
    finally:
        app.external_fb_pid = None
        app.dirty = True


def test_fb_owner_poll_skips_cinder_launched_app(app, monkeypatch):
    monkeypatch.setattr(app, "_external_fb_pid", lambda: 4242)
    app.external_fb_pid = None
    app.suspended_app = object()
    try:
        app._poll_fb_owner()
        assert app.external_fb_pid is None
    finally:
        app.suspended_app = None


def test_simulator_does_not_start_system_poller(app):
    app.start_poller()
    assert app._poller is None


def test_fb_owner_scan_resolves_panel_once(app, monkeypatch):
    """The /proc scan must not realpath /dev/fb0 for every fd it examines."""
    real_listdir = os.listdir
    real_readlink = os.readlink
    real_realpath = os.path.realpath
    realpath_calls: list[str] = []
    fd_map = {
        "/proc/101/fd": ["0", "1", "2", "3"],
        "/proc/102/fd": ["5", "6", "7"],
    }
    link_map = {
        "/proc/101/fd/0": "socket:[1]",
        "/proc/101/fd/1": "pipe:[2]",
        "/proc/101/fd/2": "/dev/null",
        "/proc/101/fd/3": "/var/log/cinder/session.log",
        "/proc/102/fd/5": "/dev/tty1",
        "/proc/102/fd/6": "/dev/fb0",
    }

    def listdir(path):
        if path == "/proc":
            return ["101", "102", "notapid"]
        if path in fd_map:
            return fd_map[path]
        return real_listdir(path)

    def readlink(path):
        if path in link_map:
            return link_map[path]
        return real_readlink(path)

    def realpath(path):
        realpath_calls.append(path)
        return real_realpath(path)

    monkeypatch.setattr("cinder.app.os.listdir", listdir)
    monkeypatch.setattr("cinder.app.os.readlink", readlink)
    monkeypatch.setattr("cinder.app.os.path.realpath", realpath)
    monkeypatch.setattr(app, "_fb_fd_writes", lambda pid, fd: True)

    assert app._external_fb_pid() == 102
    assert realpath_calls.count("/dev/fb0") == 1


def test_settings_holds_system_menu(app):
    from cinder.screens.settings import SettingsScreen
    from cinder.screens.system_screen import SystemScreen

    app.replace_root(HomeScreen(app))
    screen = SettingsScreen(app)
    app.push(screen)
    item = next(row for row in screen.all_items if row.label == "System")
    screen.on_activate(item)
    assert isinstance(app.screen, SystemScreen)
    assert "Settings / System" in app.screen.breadcrumb


def test_home_has_no_separate_system_tile():
    assert not any(row[0] == "system" for row in MODULES)
