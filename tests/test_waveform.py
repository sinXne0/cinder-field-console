"""RF/IR waveform bench tests."""

from __future__ import annotations

from types import SimpleNamespace

from cinder.hardware import ir, subghz, waveform


def _pwm_durations(code: int = 0x123456, bits: int = 24):
    durations = [(1, 350.0), (0, 10000.0)]
    for bit in f"{code:0{bits}b}":
        durations.append((1, 350.0))
        durations.append((0, 1050.0 if bit == "1" else 350.0))
    durations.append((1, 350.0))
    return durations


def test_waveform_analysis_detects_pwm_and_repeats():
    durations = _pwm_durations()
    analysis = waveform.analyze(durations)
    assert analysis["protocol"] == "EV1527"
    assert analysis["bits"] == 24
    assert analysis["code"] == "123456"
    repeated = waveform.replay_profile(durations, jitter_pct=5, repeats=3,
                                       gap_ms=20, seed=1)
    assert len(repeated) > len(durations)
    analysis_repeat = waveform.analyze(repeated)
    assert analysis_repeat["frames"] >= 2
    assert analysis_repeat["repeats"] >= 2


def test_pwm_candidates_build_variants():
    capture = subghz.Capture(freq_mhz=433.92, durations_us=_pwm_durations(),
                             protocol="EV1527", bits=24, code="123456")
    candidates = waveform.pwm_candidates(capture, 0x123456, 4)
    assert len(candidates) == 4
    assert candidates[0].code == "123456"
    assert candidates[1].code == "123457"
    assert candidates[0].label.startswith("sweep 0x")
    protocol, bits, code = subghz.decode_pwm(candidates[0].durations_us)
    assert (protocol, bits, code) == ("EV1527", 24, "123456")


def test_ir_mode2_parse_and_send_timings():
    text = "space 100\npulse 500\nspace 600\npulse 500\nspace 10000\n"
    durations = ir.parse_mode2(text)
    assert durations == [(0, 100.0), (1, 500.0), (0, 600.0),
                         (1, 500.0), (0, 10000.0)]
    raw = ir.raw_for_send(durations)
    assert raw == [500, 600, 500]
    assert len(raw) % 2 == 1


def test_ir_capture_store_and_capture_raw(tmp_path, monkeypatch):
    paths = SimpleNamespace(data=tmp_path)
    monkeypatch.setattr(ir, "can_receive", lambda: (True, "ready"))
    monkeypatch.setattr(ir, "receivers", lambda: ["/dev/lirc1"])
    monkeypatch.setattr(ir, "run", lambda argv, timeout=0: (
        124, "space 100\npulse 500\nspace 600\npulse 500\nspace 9000\n", ""))
    ok, message, path = ir.capture_raw(paths, seconds=1)
    assert ok and path is not None and path.is_file()
    rows = ir.list_captures(paths)
    assert len(rows) == 1
    assert rows[0]["carrier"] == 38000
    assert ir.delete_capture(path)
    assert ir.list_captures(paths) == []


def test_waveform_screens_construct_and_draw(tmp_path):
    from cinder import theme
    from cinder.app import App
    from cinder.input.keys import KeyEvent
    from cinder.screens.home import HomeScreen
    from cinder.screens.waveform import (
        WaveformComparePickerScreen,
        WaveformCompareScreen,
        WaveformScreen,
        WaveformSweepScreen,
    )

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        durations = _pwm_durations()
        capture = subghz.Capture(
            freq_mhz=433.92, durations_us=durations, protocol="EV1527",
            bits=24, code="123456")
        screen = WaveformScreen(
            app, durations, title="Test capture", capture=capture,
            send_callback=lambda profile, job: None,
            compare_callback=lambda: None, sweep_callback=lambda: None)
        app.push(screen)
        app.draw()
        assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
        assert screen.on_key(KeyEvent("j", "j"))
        assert screen.jitter == 5
        assert screen.on_key(KeyEvent("r", "r"))
        assert screen.repeats == 2
        assert screen.on_key(KeyEvent("z", "z"))
        assert screen.zoom == 1
        app.draw()
        app.pop()

        compare = WaveformCompareScreen(app, "first", durations,
                                        "second", durations)
        app.push(compare)
        app.draw()
        assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
        app.pop()

        sweep = WaveformSweepScreen(app, capture, count=4)
        app.push(sweep)
        sweep.on_enter()
        assert len(sweep.candidates) == 4
        assert sweep.on_key(KeyEvent("j", "j"))
        assert sweep.jitter == 5
        assert sweep.on_key(KeyEvent("n", "n"))
        assert sweep.repeats == 2
        app.draw()
        app.pop()

        picked = []
        picker = WaveformComparePickerScreen(
            app, [("a", durations), ("b", durations)],
            lambda data: picked.append(data))
        app.push(picker)
        app.draw()
        picker.menu.index = 1
        picker.on_activate(picker.menu.selected)
        assert picked and picked[0][0] == "b"
        app.pop()
    finally:
        app.shutdown()


def test_ir_captures_screen_and_subghz_screen_entries(tmp_path):
    from types import SimpleNamespace

    from cinder.app import App
    from cinder.screens.home import HomeScreen
    from cinder.screens.ir import IRCapturesScreen, IRScreen
    from cinder.screens.subghz import SubGhzCapturesScreen, SubGhzScreen

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        paths = SimpleNamespace(data=tmp_path / "data")
        saved = ir.save_capture(paths, _pwm_durations(), carrier=38000,
                                label="test remote")
        assert saved.is_file()
        ir_screen = IRScreen(app)
        app.push(ir_screen)
        ir_screen.on_enter()
        assert any(item.label == "Raw capture + waveform"
                   for item in ir_screen.all_items)
        app.pop()

        captures = IRCapturesScreen(app)
        app.push(captures)
        captures.on_enter()
        labels = [item.label for item in captures.all_items]
        assert "Capture now" in labels
        assert "test remote" in labels
        app.draw()
        captures._open(ir.list_captures(paths)[0])
        assert type(app.screen).__name__ == "WaveformScreen"
        app.draw()
        app.pop()
        app.pop()

        subghz_screen = SubGhzScreen(app)
        subghz_captures = SubGhzCapturesScreen(app)
        app.push(subghz_screen)
        app.push(subghz_captures)
        subghz_captures.on_enter()
        app.draw()
        app.pop()
        app.pop()
    finally:
        app.shutdown()
