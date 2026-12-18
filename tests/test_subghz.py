"""Sub-GHz CC1101 register logic, OOK decode, storage and screens."""

from __future__ import annotations

import time

import pytest

from cinder.app import App
from cinder.hardware import subghz
from cinder.screens.home import MODULES, _make_screen
from cinder.screens.subghz import (SubGhzCaptureScreen, SubGhzCapturesScreen,
                                   SubGhzFrequencyScreen, SubGhzImportScreen,
                                   SubGhzListenScreen, SubGhzPackScreen,
                                   SubGhzScreen)


class FakeSpi:
    def __init__(self, partnum: int = 0x00, version: int = 0x14):
        self.regs = {subghz.PARTNUM: partnum, subghz.VERSION: version,
                     subghz.MARCSTATE: 0x01}

    def xfer2(self, data):
        command = data[0]
        if 0x30 <= command < 0x40:
            return [0]
        if command & 0x80:
            return [0, self.regs.get(command & 0x3F, 0)]
        if len(data) > 1:
            self.regs[data[0] & 0x3F] = data[1]
        return [0]

    def close(self):
        pass


class FakePower:
    def enable(self):
        pass

    def disable(self, keep_rails=True):
        pass


def _radio(version=0x14):
    return subghz.CC1101(spi=FakeSpi(0x00, version), power=FakePower())


def test_frequency_word_and_antenna_selection():
    assert subghz.frequency_word(433.0) == int((433.0 * 65536) / 26)
    assert subghz.antenna_selection(315) == (False, 0x6F)
    assert subghz.antenna_selection(433) == (True, 0x2F)
    assert subghz.antenna_selection(868) == (True, 0x6F)
    assert subghz.antenna_selection(915) == (True, 0x6F)


def test_cc1101_probe_and_ook_configuration():
    radio = _radio(0x14)
    radio.open()
    assert radio.partnum == 0
    assert radio.version == 0x14
    radio.configure(433, 10)
    spi = radio.spi
    word = subghz.frequency_word(433)
    assert spi.regs[subghz.FREQ2] == (word >> 16) & 0xFF
    assert spi.regs[subghz.FREQ1] == (word >> 8) & 0xFF
    assert spi.regs[subghz.FREQ0] == word & 0xFF
    assert spi.regs[subghz.MDMCFG2] == 0x30
    assert spi.regs[subghz.PKTCTRL0] == 0x32
    assert spi.regs[subghz.IOCFG0] == 0x0D


def test_probe_rejects_missing_chip():
    radio = _radio(0xFF)
    try:
        radio.open()
    except subghz.SubGhzError as exc:
        assert "did not answer" in str(exc)
    else:
        raise AssertionError("missing chip was accepted")


def test_session_probe_failure_is_not_ready(tmp_path):
    session = subghz.SubGhzSession(
        type("P", (), {"data": tmp_path})(), radio=_radio(0xFF))
    result = session.probe()
    assert result["ready"] is False
    assert session.ready is False
    assert "did not answer" in result["error"]


def _ev1527(code: int, bits: int = 24) -> list[tuple[int, float]]:
    unit = 300.0
    out = [(1, unit), (0, 9000.0)]  # sync
    for bit in f"{code:0{bits}b}":
        out.append((1, unit))
        out.append((0, 900.0 if bit == "1" else 300.0))
    return out


def test_decode_ev1527():
    code = 0xABCDEF
    protocol, bits, decoded = subghz.decode_pwm(_ev1527(code))
    assert protocol == "EV1527"
    assert bits == 24
    assert decoded == f"{code:06X}"


def test_decode_rejects_noise():
    protocol, bits, _code = subghz.decode_pwm(
        [(1, 100.0), (0, 100.0), (1, 100.0), (0, 100.0)])
    assert bits == 0


def test_capture_store_round_trip(tmp_path):
    capture = subghz.Capture(
        freq_mhz=433, durations_us=_ev1527(0x123456), rssi=-61,
        protocol="EV1527", bits=24, code="123456", label="garage")
    store = subghz.CaptureStore(type("P", (), {"data": tmp_path})())
    path = store.save(capture)
    assert path.is_file()
    assert (path.stat().st_mode & 0o777) == 0o600
    assert store.list() == [path]
    loaded = store.load(path)
    assert loaded.freq_mhz == 433
    assert loaded.code == "123456"
    assert loaded.label == "garage"
    assert len(loaded.durations_us) == len(capture.durations_us)
    store.delete(path)
    assert store.list() == []


class FakeSession:
    def __init__(self):
        self.ready = True
        self.error = ""
        self.freq_mhz = 433
        self.latest = None
        self.replayed = []
        self.listening = False
        self.starts = 0

    def probe(self):
        return {"ready": True, "error": "", "version": 0x14,
                "freq_mhz": self.freq_mhz}

    def snapshot(self):
        captured = self.latest is not None
        return {"ready": True, "status": "detected" if captured else "idle",
                "error": "", "freq_mhz": self.freq_mhz, "power_dbm": 10,
                "version": 0x14,
                "latest": "433MHz · 24bit · ABCDEF" if captured else "",
                "bursts": 1 if captured else 0,
                "latest_edges": 50 if captured else 0,
                "latest_length": 96400.0 if captured else 0.0,
                "latest_protocol": "EV1527" if captured else "",
                "latest_bits": 24 if captured else 0,
                "latest_code": "ABCDEF" if captured else "",
                "latest_rssi": -60 if captured else None,
                "latest_pulses": ([[1, 350.0], [0, 700.0]] * 20
                                  if captured else []),
                "elapsed": 2.0, "duration": 8.0, "indefinite": False,
                "progress": 0.25, "rssi": -60, "edges": 50}

    def start_listen(self, duration=8.0):
        self.listening = True
        self.starts += 1

    def stop(self):
        self.listening = False

    def set_frequency(self, freq):
        self.freq_mhz = freq

    def save_latest(self, label=""):
        raise subghz.SubGhzError("no signal captured yet")

    def replay(self, capture):
        self.replayed.append(capture)


def test_subghz_screens_construct(tmp_path):
    assert any(row[0] == "subghz" for row in MODULES)
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.subghz = FakeSession()
        screen = SubGhzScreen(app)
        assert isinstance(_make_screen(app, "subghz"), SubGhzScreen)
        app.push(screen)
        app.draw()
        labels = [item.label for item in screen.all_items]
        assert "Listen / capture" in labels
        assert "Captures / replay" in labels
        assert "Import files" in labels
        assert "Frequency" in labels
        app.push(SubGhzListenScreen(app))
        app.draw()
        app.push(SubGhzFrequencyScreen(app))
        app.draw()
        app.push(SubGhzCapturesScreen(app))
        app.draw()
    finally:
        app.shutdown()


def test_replay_requires_confirm_click(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        session = FakeSession()
        app.subghz = session
        capture = subghz.Capture(freq_mhz=433, durations_us=_ev1527(0x123456),
                                 bits=24, code="123456")
        store = subghz.CaptureStore(app.paths)
        path = store.save(capture)
        screen = SubGhzCaptureScreen(app, subghz.CaptureRef("file", path), capture)
        app.push(screen)
        screen._confirm_replay()
        dialog = app.screen
        assert dialog.__class__.__name__ == "DialogScreen"
        dialog.choice = 1
        from cinder.input.keys import KeyEvent
        dialog.on_key(KeyEvent("enter"))
        deadline = time.monotonic() + 2.0
        while not session.replayed and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(session.replayed) == 1
    finally:
        app.shutdown()


_SUB_RAW = """Filetype: Flipper SubGhz RAW File
Version: 1
Frequency: 433920000
Preset: FuriHalSubGhzPresetOok650Async
Protocol: RAW
RAW_Data: 300 -9000 300 -300 300 -900 300 -300 300 -900 300 -900
"""

_SUB_KEY = """Filetype: Flipper SubGhz Key File
Version: 1
Frequency: 315000000
Preset: FuriHalSubGhzPresetOok650Async
Protocol: Princeton
Bit: 24
Key: 00 00 00 00 00 12 34 56
TE: 403
"""


def test_parse_flipper_raw_and_key():
    raw = subghz.parse_flipper_sub(_SUB_RAW)
    assert raw.freq_mhz == 433.92
    assert raw.replayable
    assert raw.durations_us[0] == (1, 300.0)
    assert raw.durations_us[1] == (0, 9000.0)
    assert raw.source == "flipper"

    key = subghz.parse_flipper_sub(_SUB_KEY)
    assert key.freq_mhz == 315.0
    assert key.key_only
    assert not key.replayable
    assert key.bits == 24
    assert key.code.endswith("123456")


def test_export_flipper_round_trip(tmp_path):
    capture = subghz.Capture(freq_mhz=433.92,
                             durations_us=_ev1527(0x0ABCDE))
    text = subghz.export_flipper_sub(capture)
    assert "Frequency: 433920000" in text
    assert "RAW_Data:" in text
    parsed = subghz.parse_flipper_sub(text)
    assert parsed.fingerprint == capture.fingerprint


def test_import_directory_deduplicates(tmp_path):
    root = tmp_path / "import"
    root.mkdir()
    (root / "a.sub").write_text(_SUB_RAW)
    (root / "b.sub").write_text(_SUB_RAW)
    store = subghz.CaptureStore(type("P", (), {"data": tmp_path / "data"})())
    result = store.import_directory(root)
    assert result["seen"] == 2
    assert result["imported"] == 1
    assert result["duplicate"] == 1
    assert len(store.list()) == 1


def test_hackrf_iq_import():
    np = pytest.importorskip("numpy")
    rate = 2_000_000
    pieces = []
    for level, duration in _ev1527(0x123456):
        count = max(1, int(round(duration * rate / 1_000_000)))
        if level:
            t = np.arange(count, dtype=np.float32)
            i = (70 * np.sin(t * 0.1)).astype(np.int8)
            q = (70 * np.cos(t * 0.1)).astype(np.int8)
        else:
            i = np.zeros(count, dtype=np.int8)
            q = np.zeros(count, dtype=np.int8)
        pieces.append(np.empty(count * 2, dtype=np.int8))
        pieces[-1][0::2] = i
        pieces[-1][1::2] = q
    data = np.concatenate(pieces).tobytes()
    capture = subghz.parse_hackrf_iq(data, rate, freq_mhz=433.92)
    assert capture.replayable
    assert capture.freq_mhz == 433.92
    assert capture.edges >= 20
    assert capture.source == "hackrf"


def test_import_from_path(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.subghz = FakeSession()
        repo = tmp_path / "repo"
        nested = repo / "Sub-GHz" / "Princeton"
        nested.mkdir(parents=True)
        (nested / "signal.sub").write_text(_SUB_RAW)
        screen = SubGhzImportScreen(app)
        app.push(screen)
        screen._import_path(str(repo))
        store = subghz.CaptureStore(app.paths)
        assert len(store.list()) == 1
        screen._import_path(str(repo))
        assert len(store.list()) == 1
    finally:
        app.shutdown()


def test_replay_from_capture_list_and_pack(tmp_path):
    from cinder.input.keys import KeyEvent

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        session = FakeSession()
        app.subghz = session
        store = subghz.CaptureStore(app.paths)
        first = subghz.Capture(freq_mhz=433,
                               durations_us=_ev1527(0x123456),
                               bits=24, code="123456", label="garage")
        store.save(first)
        screen = SubGhzCapturesScreen(app)
        app.push(screen)
        screen.refresh()
        item = next(row for row in screen.all_items
                    if isinstance(row.data, tuple))
        screen._confirm_replay(item.data)
        dialog = app.screen
        dialog.choice = 1
        dialog.on_key(KeyEvent("enter"))
        deadline = time.monotonic() + 2.0
        while not session.replayed and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(session.replayed) == 1

        second = subghz.Capture(freq_mhz=315,
                                durations_us=_ev1527(0x654321),
                                bits=24, code="654321", label="gate")
        pack_path, imported, duplicate = store.save_bundle([second], "Test pack")
        assert imported == 1 and duplicate == 0
        pack = SubGhzPackScreen(app, pack_path)
        app.push(pack)
        pack.refresh()
        assert any(isinstance(row.data, tuple) for row in pack.all_items)
        pack.search = "gate"
        pack.refresh()
        assert any("gate" in row.label for row in pack.all_items)
    finally:
        app.shutdown()


def test_session_snapshot_exposes_live_burst_fields(tmp_path):
    session = subghz.SubGhzSession(tmp_path, radio=_radio(), sim=True)
    session._ready = True
    session.status = "detected"
    session._started_at = time.monotonic() - 2.0
    session._duration = 8.0
    session.rssi = -64
    session.latest = subghz.Capture(
        freq_mhz=433.92, durations_us=_ev1527(0x123456), rssi=-61,
        bits=24, code="123456", protocol="EV1527")

    snap = session.snapshot()
    assert snap["latest_protocol"] == "EV1527"
    assert snap["latest_bits"] == 24
    assert snap["latest_code"] == "123456"
    assert snap["latest_rssi"] == -61
    assert snap["latest_edges"] == len(_ev1527(0x123456))
    assert snap["latest_length"] > 0
    assert 0 < len(snap["latest_pulses"]) <= 400
    assert snap["latest_pulses"][0][0] in (0, 1)
    assert snap["duration"] == 8.0
    assert snap["indefinite"] is False
    assert snap["armed"] is False
    session.bursts = 4
    assert session.snapshot()["bursts"] == 4
    assert 0.2 < snap["progress"] < 0.4
    import json
    json.dumps(snap)  # the web UI ships this snapshot as JSON


def test_session_snapshot_is_indefinite_by_default(tmp_path):
    session = subghz.SubGhzSession(tmp_path, radio=_radio(), sim=True)
    session._ready = True
    session._duration = 0.0
    session._started_at = time.monotonic() - 3.0
    session.status = "listening"
    session.latest = subghz.Capture(
        freq_mhz=433.92, durations_us=_ev1527(0x123456), bits=24,
        code="123456", protocol="EV1527")
    snap = session.snapshot()
    assert snap["indefinite"] is True
    assert snap["progress"] == 0.0
    assert snap["duration"] == 0.0
    assert snap["elapsed"] >= 3.0


def test_listen_screen_draws_all_states(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        session = FakeSession()
        app.subghz = session
        screen = SubGhzListenScreen(app)
        app.push(screen)
        app.draw()

        session.latest = object()
        session.snapshot = lambda: {
            "ready": True, "status": "detected", "error": "",
            "freq_mhz": 868.35, "power_dbm": 22, "version": 0x14,
            "latest": "868.35MHz · 24bit", "latest_edges": 120,
            "latest_length": 48000.0, "latest_protocol": "Princeton",
            "latest_bits": 24, "latest_code": "0xABCDEF",
            "latest_rssi": -72,
            "latest_pulses": [[1, 350.0], [0, 700.0]] * 30,
            "elapsed": 1.0, "duration": 0.0, "indefinite": True,
            "progress": 0.0, "rssi": -72, "edges": 120,
        }
        app.draw()

        session.snapshot = lambda: {
            "ready": True, "status": "listening", "error": "",
            "freq_mhz": 315.0, "power_dbm": 10, "version": 0x14,
            "latest": "", "latest_edges": 0, "latest_length": 0.0,
            "latest_protocol": "", "latest_bits": 0, "latest_code": "",
            "latest_rssi": None, "latest_pulses": [],
            "elapsed": 1.0, "duration": 0.0, "indefinite": True,
            "progress": 0.0, "rssi": -90, "edges": 0,
        }
        app.draw()
    finally:
        app.shutdown()


def test_listen_screen_save_and_restart_keys(tmp_path):
    from cinder.input.keys import KeyEvent

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        session = FakeSession()
        app.subghz = session
        screen = SubGhzListenScreen(app)
        app.push(screen)
        assert session.starts == 1
        # Returning from a child screen must not clear the capture.
        screen.on_enter()
        assert session.starts == 1
        assert screen.on_key(KeyEvent("r")) is True
        assert session.starts == 2
        # Save with no burst reports the session error instead of raising.
        assert screen.on_key(KeyEvent("s")) is True
    finally:
        app.shutdown()


def test_start_listen_zero_runs_until_stopped(tmp_path):
    session = subghz.SubGhzSession(tmp_path, radio=_radio(), sim=True)
    session._ready = True
    try:
        session.start_listen(0)
        assert session._duration == 0.0
        snap = session.snapshot()
        assert snap["indefinite"] is True
        assert snap["progress"] == 0.0
    finally:
        session.stop()


def test_start_listen_positive_duration_is_bounded(tmp_path):
    session = subghz.SubGhzSession(tmp_path, radio=_radio(), sim=True)
    session._ready = True
    try:
        session.start_listen(8)
        assert session._duration == 8.0
        assert session.snapshot()["indefinite"] is False
    finally:
        session.stop()


def test_stable_burst_rejects_noise_and_requires_repeats():
    short = subghz.Capture(freq_mhz=433, bits=7, code="1",
                           protocol="PWM7",
                           durations_us=[(1, 300.0), (0, 600.0)] * 8)
    assert not subghz._stable_burst(short, [subghz._burst_signature(short)] * 5)

    decoded = subghz.Capture(freq_mhz=433, bits=24, code="123456",
                             protocol="EV1527",
                             durations_us=_ev1527(0x123456))
    assert not subghz._stable_burst(decoded, [])
    assert subghz._stable_burst(decoded, [subghz._burst_signature(decoded)])
    # A single strong press is accepted immediately.
    assert subghz._stable_burst(decoded, [], strong=True)

    raw = subghz.Capture(freq_mhz=433, durations_us=_ev1527(0x0F0F0F))
    raw_sig = subghz._burst_signature(raw)
    assert not subghz._stable_burst(raw, [raw_sig])
    assert subghz._stable_burst(raw, [raw_sig, raw_sig])
    assert subghz._stable_burst(raw, [], strong=True)

    # Sub-millisecond timing jitter still matches the same remote frame.
    jittered = subghz.Capture(freq_mhz=433, durations_us=[
        (level, duration + 10.0) for level, duration in raw.durations_us])
    assert subghz._stable_burst(jittered, [raw_sig, raw_sig])


def test_weak_ambient_lock_can_be_replaced():
    from types import SimpleNamespace

    ambient = subghz.Capture(freq_mhz=433, bits=13, code="1037",
                             protocol="PWM13",
                             durations_us=_ev1527(0x1037))
    fob = subghz.Capture(freq_mhz=433, bits=24, code="ABCDEF",
                         protocol="EV1527",
                         durations_us=_ev1527(0xABCDEF))
    ambient_sig = subghz._burst_signature(ambient)
    fob_sig = subghz._burst_signature(fob)
    ambient.rssi = -89
    fob.rssi = -60
    session = SimpleNamespace(armed=True, strong=False, latest=None,
                              held_signature=None, detected_at=0.0)
    assert subghz._should_lock(session, ambient_sig, False, True, 10.0)
    session.armed = False
    session.latest = ambient
    session.held_signature = ambient_sig
    session.detected_at = 10.0
    # The same ambient frame does not redraw the held result.
    assert not subghz._should_lock(session, ambient_sig, False, True, 11.0)
    # A clearly stronger fob press takes over after the settle.
    assert not subghz._should_lock(session, fob_sig, True, True, 10.2, -60)
    assert subghz._should_lock(session, fob_sig, True, True, 10.5, -60)
    # A weak but different signal replaces a very weak background lock later.
    assert not subghz._should_lock(session, fob_sig, False, True, 10.5, -90)
    assert subghz._should_lock(session, fob_sig, False, True, 11.3, -90)
    # A strong result stays locked until the operator asks again.
    session.strong = True
    session.latest = fob
    assert not subghz._should_lock(session, ambient_sig, True, True, 20.0, -70)


def test_rearm_ignores_the_weak_signal_it_cleared():
    from types import SimpleNamespace

    ambient = subghz.Capture(freq_mhz=433, bits=13, code="1037",
                             protocol="PWM13", rssi=-89,
                             durations_us=_ev1527(0x1037))
    fob = subghz.Capture(freq_mhz=433, bits=24, code="ABCDEF",
                         protocol="EV1527", rssi=-75,
                         durations_us=_ev1527(0xABCDEF))
    ambient_sig = subghz._burst_signature(ambient)
    fob_sig = subghz._burst_signature(fob)
    session = SimpleNamespace(armed=True, strong=False, latest=None,
                              held_signature=ambient_sig,
                              detected_at=0.0,
                              ignore_signature=ambient_sig,
                              ignore_until=15.0)
    assert not subghz._should_lock(session, ambient_sig, False, True, 10.0, -89)
    assert subghz._should_lock(session, fob_sig, False, True, 10.0, -75)
    # The ignore window expires.
    assert subghz._should_lock(session, ambient_sig, False, True, 16.0, -89)


def test_frequency_presets_include_433_92(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        session = FakeSession()
        app.subghz = session
        screen = SubGhzFrequencyScreen(app)
        labels = [item.label for item in screen.all_items]
        assert "433.92 MHz" in labels
        item = next(row for row in screen.all_items
                    if row.label == "433.92 MHz")
        screen.on_activate(item)
        assert session.freq_mhz == 433.92
    finally:
        app.shutdown()


def test_probe_powers_cap_before_lora_antenna_check(tmp_path, monkeypatch):
    from cinder.hardware import lora

    calls = []
    monkeypatch.setattr(
        subghz.cappower, "enable_cap_power",
        lambda: calls.append("power") or True)

    def present(self):
        calls.append("antenna")
        return True

    monkeypatch.setattr(lora.Pi4ioAntenna, "present", present)
    session = subghz.SubGhzSession(
        type("P", (), {"data": tmp_path})(), radio=_radio())
    result = session.probe()
    assert calls == ["power", "antenna"]
    assert result["ready"] is False
    assert "LoRa" in result["error"]
