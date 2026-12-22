"""NFC GHOST: NDEF/Type 2 protocol, ST25R3916 emulation and session tests."""

from __future__ import annotations

import copy
import stat
import time
from types import SimpleNamespace

import pytest

from cinder import theme
from cinder.activity import summarize
from cinder.app import App
from cinder.hardware import nfc
from cinder.input.keys import KeyEvent
from cinder.screens.dialogs import DialogScreen
from cinder.screens.home import MODULES, HomeScreen, _make_screen
from cinder.screens.nfc import NfcGhostScreen


def _make_card(uid=b"\x11\x22\x33\x44", url="https://ghost.test/card",
               capacity=144):
    block0 = bytes([uid[0], uid[1], uid[2], uid[0] ^ uid[1] ^ uid[2],
                    uid[3], 0x44, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
                    0xE1, 0x10, capacity // 8, 0x00])
    ndef = nfc.encode_ndef_uri(url)
    tlv = nfc.build_type2_tlv(ndef)
    if len(tlv) > capacity:
        tlv = tlv[:capacity]
    user = tlv.ljust(capacity, b"\x00")
    memory = block0 + user
    parsed = nfc.parse_type2_memory(memory, capacity=capacity)
    card = {
        "schema": 1,
        "kind": "type2",
        "type2": True,
        "uid": nfc._hex_uid(uid),
        "uid_bytes": list(uid),
        "atqa": "4400",
        "sak": 0,
        "type": "NTAG213 (Type 2)",
        "formatted": True,
        "capacity": capacity,
        "pages": len(memory) // 4,
        "memory": memory.hex(),
        "ndef": parsed["ndef"].hex(),
        "records": parsed["records"],
        "summary": "",
        "error": "",
    }
    card["summary"] = nfc.card_summary(card)
    return card


def _paths(tmp_path):
    return SimpleNamespace(data=tmp_path / "data", cache=tmp_path / "cache")


# -- NDEF and Type 2 protocol ------------------------------------------------


def test_ndef_uri_text_and_roundtrip():
    uri = nfc.encode_ndef_uri("https://ghost.test/card?id=7")
    assert uri[0] == 0xD1
    assert uri[1] == 0x01  # type length
    assert uri[3] == ord("U")
    records = nfc.parse_ndef_message(uri)
    assert len(records) == 1
    assert records[0]["kind"] == "uri"
    assert records[0]["value"] == "https://ghost.test/card?id=7"

    text = nfc.encode_ndef_text("hello tag", language="en")
    records = nfc.parse_ndef_message(text)
    assert records[0]["kind"] == "text"
    assert records[0]["value"] == "hello tag"
    assert records[0]["language"] == "en"

    long_text = "x" * 300
    parsed = nfc.parse_ndef_message(nfc.encode_ndef_text(long_text))
    assert parsed[0]["value"] == long_text

    payload, label = nfc.encode_ndef_payload("www.example.test")
    assert label == "URI"
    assert nfc.parse_ndef_message(payload)[0]["value"] == "https://www.example.test"
    payload, label = nfc.encode_ndef_payload("plain text payload")
    assert label == "TEXT"
    assert nfc.parse_ndef_message(payload)[0]["value"] == "plain text payload"
    with pytest.raises(nfc.NfcError):
        nfc.encode_ndef_payload("   ")


def test_ndef_mime_wifi_wsc_and_unknown_record():
    ssid = b"LabWiFi"
    password = b"s3cret-pass"
    wsc = (b"\x10\x45" + len(ssid).to_bytes(2, "big") + ssid
           + b"\x10\x27" + len(password).to_bytes(2, "big") + password)
    record = nfc._encode_ndef_record(
        2, b"application/vnd.wfa.wsc", wsc)
    parsed = nfc.parse_ndef_message(record)
    assert parsed[0]["kind"] == "wifi"
    assert parsed[0]["wifi"]["ssid"] == "LabWiFi"
    assert parsed[0]["wifi"]["password"] == "s3cret-pass"
    assert "LabWiFi" in parsed[0]["value"]

    raw = nfc._encode_ndef_record(4, b"ext", b"\x01\x02\x03")
    parsed = nfc.parse_ndef_message(raw)
    assert parsed[0]["value"] == "010203"
    with pytest.raises(nfc.NfcError):
        nfc.parse_ndef_message(bytes([0xE1]))


def test_type2_tlv_and_memory_parsing():
    card = _make_card(url="https://ghost.test/x")
    memory = bytes.fromhex(card["memory"])
    parsed = nfc.parse_type2_memory(memory, capacity=144)
    assert parsed["formatted"] is True
    assert parsed["ndef"]
    assert parsed["records"][0]["value"] == "https://ghost.test/x"

    ndef = nfc.encode_ndef_uri("https://ghost.test/x")
    tlv = nfc.build_type2_tlv(ndef)
    assert tlv[0] == 0x03 and tlv[-1] == 0xFE
    assert nfc.parse_type2_tlv(b"\x00" * 16 + tlv) == ndef
    # Long TLV form
    long_ndef = nfc.encode_ndef_text("y" * 300)
    long_tlv = nfc.build_type2_tlv(long_ndef)
    assert long_tlv[:2] == b"\x03\xFF"
    assert int.from_bytes(long_tlv[2:4], "big") == len(long_ndef)
    assert nfc.parse_type2_tlv(b"\x00" * 16 + long_tlv) == long_ndef
    # Unformatted CC
    bad = nfc.parse_type2_memory(b"\x00" * 16, capacity=0)
    assert bad["formatted"] is False and bad["ndef"] == b""
    # Skip an unrelated TLV before NDEF
    stream = b"\x00" * 16 + b"\x01\x03abc\x03\x02\xAA\xBB\xFE"
    assert nfc.parse_type2_tlv(stream) == b"\xAA\xBB"


def test_emulation_responder_four_byte_card():
    card = _make_card(uid=b"\x11\x22\x33\x44")
    responder = nfc.EmulationResponder(card)
    atqa, crc = responder.handle(b"\x26")
    assert atqa == b"\x44\x00" and crc is False
    assert responder.handle(b"\x29") is None  # shifted short poll
    uid_resp, crc = responder.handle(b"\x93\x20")
    assert crc is False
    assert uid_resp == bytes([0x11, 0x22, 0x33, 0x44,
                              0x11 ^ 0x22 ^ 0x33 ^ 0x44])
    sak, crc = responder.handle(b"\x93\x70" + uid_resp)
    assert crc is True and sak == b"\x00"
    memory = bytes.fromhex(card["memory"])
    read, crc = responder.handle(b"\x30\x04")
    assert crc is True and read == memory[16:32]
    fast, crc = responder.handle(b"\x3A\x04\x05")
    assert crc is True and fast == memory[16:24]
    version, crc = responder.handle(b"\x60")
    assert crc is True and len(version) == 8 and version[6] == 0x0F
    write, crc = responder.handle(b"\xA2\x04\x01\x02\x03\x04")
    assert write == b"\x0A" and crc is True
    assert responder.handle(b"\x30\x04")[0][:4] == b"\x01\x02\x03\x04"
    assert responder.memory[16:20] == b"\x01\x02\x03\x04"
    assert responder.handle(b"\x50\x00") is None
    assert responder.selected is False
    assert responder.frames == 10
    assert responder.reads == 2
    assert responder.writes == 1
    assert responder.selects == 1


def test_emulation_responder_seven_byte_card_and_unknown_command():
    card = _make_card(uid=b"\x04\x11\x22\x33\x44\x55\x66",
                      url="https://ghost.test/seven")
    responder = nfc.EmulationResponder(card)
    assert responder.handle(b"\x26") == (b"\x44\x00", False)
    cl1, crc = responder.handle(b"\x93\x20")
    assert crc is False
    assert cl1[:4] == b"\x88\x04\x11\x22"
    sak1, crc = responder.handle(b"\x93\x70" + cl1)
    assert crc is True and sak1 == b"\x04"  # cascade bit set
    cl2, crc = responder.handle(b"\x95\x20")
    assert crc is False and cl2[:4] == b"\x33\x44\x55\x66"
    sak2, crc = responder.handle(b"\x95\x70" + cl2)
    assert crc is True and sak2 == b"\x00"
    assert responder.handle(b"\x30\x04")[0] == bytes.fromhex(
        card["memory"])[16:32]
    nak, crc = responder.handle(b"\x99\x99")
    assert crc is True and nak == b"\x00"
    with pytest.raises(nfc.NfcError):
        nfc.EmulationResponder({"uid_bytes": [1, 2], "atqa": "4400",
                                "sak": 0, "memory": ""})


# -- profiles ----------------------------------------------------------------


def test_profile_save_list_load_and_private_modes(tmp_path):
    paths = _paths(tmp_path)
    assert nfc.list_profiles(paths) == []
    card = _make_card(url="https://ghost.test/stored")
    saved = nfc.save_profile(paths, card)
    assert saved
    root = nfc.profile_dir(paths)
    assert root.is_dir()
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    path = root / saved.split("/")[-1]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert nfc.save_profile(paths, card)  # second profile same second
    profiles = nfc.list_profiles(paths)
    assert len(profiles) == 2
    loaded = nfc.load_profile(profiles[0])
    assert loaded is not None
    assert loaded["uid"] == card["uid"]
    assert loaded["type2"] is True
    assert loaded["kind"] == "type2"
    assert loaded["memory"] == card["memory"]
    assert loaded["records"][0]["value"] == "https://ghost.test/stored"
    assert nfc.load_profile(tmp_path / "missing.json") is None
    bad = root / "card-bad.json"
    bad.write_text("not json", encoding="utf-8")
    assert nfc.load_profile(bad) is None


def test_overlay_helper_short_circuits(tmp_path, monkeypatch):
    device = tmp_path / "spidev0.2"
    device.write_text("", encoding="utf-8")
    monkeypatch.setattr(nfc, "SPI_PATH", str(device))
    result = nfc.ensure_spi_overlay()
    assert result == {"loaded": True, "already": True, "error": ""}
    monkeypatch.setattr(nfc, "SPI_PATH", str(tmp_path / "missing-spi"))
    monkeypatch.setattr(nfc, "OVERLAY_PATH", str(tmp_path / "missing.dtbo"))
    result = nfc.ensure_spi_overlay()
    assert result["loaded"] is False
    assert "overlay missing" in result["error"]


# -- session with fake backend ----------------------------------------------


class FakeLog:
    def __init__(self):
        self.events: list[tuple[str, str, dict]] = []

    def event(self, kind: str, message: str, **fields) -> None:
        self.events.append((kind, message, fields))


class FakeBackend:
    def __init__(self, tags=None, frames=None, error=None):
        self.tags = [copy.deepcopy(tag) for tag in (tags or [])]
        self.frames = list(frames or [])
        self.error = error
        self.opened = False
        self.closed = False
        self.halted = False
        self.memory: dict[str, bytearray] = {}
        self.last_written = b""
        self.last_start_page = 0
        self.listener_card = None
        self.listener_started = False
        self.listener_stopped = False
        self.sent: list[tuple[bytes, bool]] = []

    def open(self):
        if self.error is not None:
            raise self.error
        self.opened = True
        return {"chip": "ST25R3916 (fake)", "transport": "fake-spi"}

    def close(self):
        self.closed = True

    def poll_tag(self, deep=True, halt=True):
        if not self.tags:
            return None
        tag = self.tags.pop(0)
        uid = tag["uid"]
        self.memory.setdefault(uid, bytearray.fromhex(tag.get("memory") or ""))
        tag["memory"] = bytes(self.memory[uid]).hex()
        return tag

    def halt_tag(self):
        self.halted = True

    def write_type2(self, data, start_page=4, on_progress=None,
                    stop_event=None):
        payload = bytes(data)
        if len(payload) % 4:
            payload += b"\x00" * (4 - len(payload) % 4)
        pages = len(payload) // 4
        self.last_written = payload
        self.last_start_page = start_page
        uid = next(iter(self.memory))
        memory = self.memory[uid]
        for index in range(pages):
            if stop_event is not None and stop_event.is_set():
                raise nfc.NfcCancelled("cancelled")
            page = start_page + index
            offset = page * 4
            if offset + 4 > len(memory):
                memory.extend(b"\x00" * (offset + 4 - len(memory)))
            memory[offset:offset + 4] = payload[index * 4:(index + 1) * 4]
            if on_progress:
                on_progress(index + 1, pages)
        return pages

    def read_type2_block(self, page):
        uid = next(iter(self.memory))
        memory = self.memory[uid]
        return bytes(memory[page * 4:page * 4 + 16])

    def start_listener(self, card):
        self.listener_card = copy.deepcopy(card)
        self.listener_started = True

    def poll_listener(self, timeout_ms=20.0):
        if self.frames:
            return self.frames.pop(0)
        time.sleep(0.002)
        return None

    def send_listener(self, tx, with_crc=True):
        self.sent.append((bytes(tx), bool(with_crc)))
        return True

    def stop_listener(self):
        self.listener_stopped = True


def _factory(backend):
    return lambda: backend


def _wait_idle(session, timeout=4.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        snap = session.snapshot()
        if not snap["running"]:
            return snap
        time.sleep(0.01)
    raise AssertionError("NFC session did not finish")


def _wait_for(predicate, timeout=4.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition did not become true")


def test_scan_success_empty_failure_and_cancel(tmp_path):
    paths = _paths(tmp_path)
    card = _make_card()
    log = FakeLog()
    backend = FakeBackend(tags=[card])
    session = nfc.NfcSession(paths, backend_factory=_factory(backend), log=log)
    assert session.start_scan(timeout=1.0)
    snap = _wait_idle(session)
    assert snap["state"] == "done"
    assert snap["mode"] == "scan"
    assert snap["card"]["uid"] == card["uid"]
    assert snap["pages_total"] == card["pages"]
    assert snap["progress"] == 1.0
    assert backend.opened and backend.closed
    assert any(kind == "nfc" and msg == "scanned" and fields.get("ok") is True
               for kind, msg, fields in log.events)

    empty_backend = FakeBackend(tags=[])
    empty = nfc.NfcSession(paths, backend_factory=_factory(empty_backend))
    assert empty.start_scan(timeout=0.5)
    snap = _wait_idle(empty)
    assert snap["state"] == "empty"
    assert snap["card"] is None

    failed_backend = FakeBackend(error=nfc.NfcError(
        "ST25R3916 not detected (IC=0x00); seat the Cap CC1101"))
    failed = nfc.NfcSession(paths, backend_factory=_factory(failed_backend))
    assert failed.start_scan(timeout=0.5)
    snap = _wait_idle(failed)
    assert snap["state"] == "failed"
    assert "ST25R3916" in snap["error"]
    assert failed_backend.closed

    slow_backend = FakeBackend(tags=[])
    cancelled = nfc.NfcSession(paths, backend_factory=_factory(slow_backend))
    assert cancelled.start_scan(timeout=5.0)
    time.sleep(0.08)
    assert not cancelled.start_scan(timeout=1.0)
    cancelled.stop()
    snap = _wait_idle(cancelled)
    assert snap["state"] == "cancelled"
    assert slow_backend.closed


def test_clone_writes_pages_verifies_and_rejects_bad_targets(tmp_path):
    paths = _paths(tmp_path)
    card = _make_card(uid=b"\x11\x22\x33\x44",
                      url="https://ghost.test/cloned")
    target = _make_card(uid=b"\xAA\xBB\xCC\xDD", url="https://other.test/x")
    log = FakeLog()
    backend = FakeBackend(tags=[target])
    session = nfc.NfcSession(paths, backend_factory=_factory(backend), log=log)
    assert session.start_clone(card, timeout=1.0)
    snap = _wait_idle(session)
    assert snap["state"] == "done"
    assert snap["mode"] == "clone"
    assert snap["progress"] == 1.0
    assert snap["pages_written"] == snap["pages_total"] == 36
    assert backend.last_start_page == 4
    assert backend.last_written == bytes.fromhex(card["memory"])[16:]
    cloned = bytes(backend.memory[target["uid"]])
    assert cloned[16:] == bytes.fromhex(card["memory"])[16:]
    assert cloned[16:20] != bytes.fromhex(target["memory"])[16:20]
    assert backend.halted and backend.closed
    assert "AA:BB:CC:DD" in snap["message"]
    assert any(kind == "nfc" and msg == "cloned" and fields.get("ok") is True
               and fields.get("pages") == 36
               for kind, msg, fields in log.events)

    small = _make_card(uid=b"\x01\x02\x03\x04", capacity=48)
    small["capacity"] = 48
    backend = FakeBackend(tags=[small])
    failed = nfc.NfcSession(paths, backend_factory=_factory(backend))
    assert failed.start_clone(card, timeout=1.0)
    snap = _wait_idle(failed)
    assert snap["state"] == "failed"
    assert "too small" in snap["error"]

    classic = _make_card()
    classic.update({"kind": "nfc-a", "type2": False, "sak": 0x08,
                    "type": "MIFARE Classic 1K-compatible"})
    backend = FakeBackend(tags=[classic])
    failed = nfc.NfcSession(paths, backend_factory=_factory(backend))
    assert failed.start_clone(_make_card(), timeout=1.0)
    snap = _wait_idle(failed)
    assert snap["state"] == "failed"
    assert "not a Type 2" in snap["error"]

    # A profile without Type 2 memory cannot be cloned.
    bad_session = nfc.NfcSession(paths, backend_factory=_factory(FakeBackend()))
    assert not bad_session.start_clone({"kind": "nfc-a", "uid": "x"})


def test_write_ndef_success_and_payload_too_large(tmp_path):
    paths = _paths(tmp_path)
    target = _make_card(uid=b"\x01\x02\x03\x04", url="https://old.test/x")
    backend = FakeBackend(tags=[copy.deepcopy(target)])
    log = FakeLog()
    session = nfc.NfcSession(paths, backend_factory=_factory(backend), log=log)
    ndef = nfc.encode_ndef_uri("https://ghost.test/new")
    assert session.start_write_ndef(ndef, "URI", timeout=1.0)
    snap = _wait_idle(session)
    assert snap["state"] == "done"
    assert snap["mode"] == "write"
    assert snap["progress"] == 1.0
    memory = bytes(backend.memory[target["uid"]])
    parsed = nfc.parse_type2_memory(memory, capacity=144)
    assert parsed["records"][0]["value"] == "https://ghost.test/new"
    assert any(kind == "nfc" and msg == "written"
               and fields.get("ok") is True and fields.get("label") == "URI"
               for kind, msg, fields in log.events)

    backend = FakeBackend(tags=[copy.deepcopy(target)])
    too_big = nfc.NfcSession(paths, backend_factory=_factory(backend))
    big_ndef = nfc.encode_ndef_text("z" * 400)
    assert too_big.start_write_ndef(big_ndef, "TEXT", timeout=1.0)
    snap = _wait_idle(too_big)
    assert snap["state"] == "failed"
    assert "too large" in snap["error"]


def test_emulation_session_answers_listener_frames(tmp_path):
    paths = _paths(tmp_path)
    card = _make_card(uid=b"\x11\x22\x33\x44")
    memory = bytes.fromhex(card["memory"])
    frames = [
        b"\x26",
        b"\x93\x20",
        b"\x93\x70" + bytes(card["uid_bytes"]),
        b"\x30\x04",
        b"\x50\x00",
    ]
    backend = FakeBackend(frames=frames)
    log = FakeLog()
    session = nfc.NfcSession(paths, backend_factory=_factory(backend), log=log)
    assert session.start_emulate(card)
    _wait_for(lambda: len(backend.sent) >= 4)
    snap = session.snapshot()
    assert snap["running"] is True
    assert snap["mode"] == "emulate"
    assert snap["stage"] == "emulating"
    assert snap["stats"]["reads"] >= 1
    session.stop()
    snap = _wait_idle(session)
    assert snap["state"] == "cancelled"
    assert backend.listener_started and backend.listener_stopped
    assert backend.closed
    assert backend.listener_card["uid"] == card["uid"]
    assert backend.sent[0] == (b"\x44\x00", False)
    assert backend.sent[1][1] is False and len(backend.sent[1][0]) == 5
    assert backend.sent[2] == (b"\x00", True)
    assert backend.sent[3] == (memory[16:32], True)
    assert any(kind == "nfc" and msg == "emulating"
               and fields.get("ok") is True
               for kind, msg, fields in log.events)


def test_clone_timeout_when_no_target_tag(tmp_path):
    paths = _paths(tmp_path)
    backend = FakeBackend(tags=[])
    session = nfc.NfcSession(paths, backend_factory=_factory(backend))
    assert session.start_clone(_make_card(), timeout=0.5)
    snap = _wait_idle(session)
    assert snap["state"] == "failed"
    assert "no target tag" in snap["error"]
    assert backend.closed


# -- activity summaries ------------------------------------------------------


def test_activity_summaries_for_nfc():
    assert summarize("nfc", "scanned",
                     {"uid": "11:22:33:44", "card_type": "NTAG213",
                      "ok": True})[:2] == (
        "NFC scan", "11:22:33:44 · NTAG213")
    assert summarize("nfc", "scanned", {"ok": False, "error": "no card"})[
        3] == "error"
    cloned = summarize("nfc", "cloned", {"uid": "11:22:33:44",
                                         "pages": 36, "ok": True})
    assert cloned[0] == "NFC clone" and "36 pages" in cloned[1]
    assert cloned[3] == "success"
    written = summarize("nfc", "written", {"uid": "AA:BB", "label": "URI",
                                           "pages": 3, "ok": True})
    assert written[0] == "NFC NDEF write"
    assert "URI" in written[1] and "3 pages" in written[1]
    emulating = summarize("nfc", "emulating", {"uid": "11:22:33:44",
                                               "ok": True})
    assert emulating[0] == "NFC emulation" and emulating[3] == "info"
    saved = summarize("nfc", "profile_saved", {"file": "card-1.json"})
    assert saved[0] == "NFC profile" and saved[1] == "card-1.json"
    assert saved[3] == "success"


# -- screen ------------------------------------------------------------------


class SnapshotSession:
    def __init__(self, snap: dict):
        self._snap = dict(snap)
        self.running = bool(snap.get("running"))
        self.card = self._snap.get("card")
        self.mode = self._snap.get("mode", "")
        self.stopped = False

    def snapshot(self):
        return copy.deepcopy(self._snap)

    def stop(self):
        self.stopped = True
        self.running = False


def _snap(**overrides):
    base = nfc.idle_status()
    base.update({"state": "running", "running": True, "mode": "scan",
                 "stage": "scanning", "message": "", "error": "",
                 "card": None, "progress": 0.0, "pages_written": 0,
                 "pages_total": 0, "stats": {"frames": 0, "reads": 0,
                                             "writes": 0, "selects": 0},
                 "logs": []})
    base.update(overrides)
    return base


def test_home_registration_and_idle_screen(tmp_path):
    assert any(row[0] == "nfc" and row[4] == "field" for row in MODULES)
    app = App(sim=True, data_dir=tmp_path / "app")
    try:
        app.replace_root(HomeScreen(app))
        home = app.screen
        assert home._module_status("nfc", "fallback") == "card cloner"
        screen = _make_screen(app, "nfc")
        assert isinstance(screen, NfcGhostScreen)
        app.push(screen)
        app.draw()
        assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
        screen.on_key(KeyEvent("?"))
        assert type(app.screen).__name__ == "TextScreen"
        app.pop()
        fake = SnapshotSession(_snap(mode="emulate"))
        app.nfc_session = fake
        assert home._module_status("nfc", "fallback") == "emulate"
        app.nfc_session = None
        app.nfc_card = _make_card()
        assert home._module_status("nfc", "fallback") == "card ready"
        app.pop()
    finally:
        app.shutdown()


def test_screen_draws_every_state(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "app")
    try:
        app.replace_root(HomeScreen(app))
        screen = _make_screen(app, "nfc")
        app.push(screen)
        card = _make_card(uid=b"\x04\x11\x22\x33\x44\x55\x66",
                          url="https://ghost.test/very/long/path/for/fitting")
        card["records"] = [
            {"kind": "uri", "value": "https://ghost.test/very/long/path/for/fitting",
             "type": "text/uri-list", "tnf": 1, "payload_len": 40, "id": ""},
            {"kind": "text", "value": "second record", "type": "text/plain",
             "tnf": 1, "payload_len": 15, "id": ""},
        ]
        card["summary"] = card["records"][0]["value"]
        states = [
            _snap(state="idle", running=False, mode="", stage="ready"),
            _snap(state="idle", running=False, mode="", stage="ready",
                  card=card),
            _snap(mode="scan", stage="scanning"),
            _snap(mode="clone", stage="waiting for tag", card=card),
            _snap(mode="clone", stage="cloning", card=card, progress=0.5,
                  pages_written=18, pages_total=36),
            _snap(mode="write", stage="writing", card=card, progress=0.75,
                  pages_written=9, pages_total=12),
            _snap(mode="emulate", stage="emulating", card=card,
                  stats={"frames": 12, "reads": 4, "writes": 0,
                         "selects": 1}),
            _snap(state="done", running=False, mode="scan", stage="done",
                  card=card, progress=1.0, message=f"{card['uid']} · {card['type']}"),
            _snap(state="empty", running=False, mode="scan", stage="no tag",
                  message="no NFC-A card found"),
            _snap(state="failed", running=False, mode="scan", stage="fault",
                  error="ST25R3916 not detected (IC=0x00); seat the Cap CC1101"),
            _snap(state="failed", running=False, mode="clone", stage="fault",
                  card=card, error="target too small (48B; need 144B)"),
            _snap(state="cancelled", running=False, mode="emulate",
                  stage="stopped", card=card, message="emulation stopped"),
            _snap(state="done", running=False, mode="write", stage="done",
                  card=card, progress=1.0,
                  message="wrote 32B NDEF → 01:02:03:04"),
            _snap(state="done", running=False, mode="clone", stage="done",
                  card=card, progress=1.0,
                  message="cloned 36 pages → AA:BB:CC:DD"),
        ]
        now = 10.0
        for snap in states:
            fake = SnapshotSession(snap)
            screen.session = fake
            app.nfc_session = fake
            screen._last = 0.0
            assert screen.on_tick(now)
            now += 0.15
            screen.on_tick(now)
            now += 0.15
            app.draw()
            assert app.canvas.image.size == (theme.WIDTH, theme.HEIGHT)
        screen.session = None
        app.nfc_session = None
        app.nfc_card = None
    finally:
        app.shutdown()


class UiSession:
    def __init__(self):
        self.calls: list[tuple] = []
        self.running = False
        self.card = None
        self.mode = ""
        self.stopped = False
        self._snap = nfc.idle_status()

    def start_scan(self, timeout=8.0):
        self.calls.append(("scan", timeout))
        self.running = True
        self.mode = "scan"
        self._snap = _snap(mode="scan", stage="scanning")
        return True

    def start_clone(self, card, timeout=12.0):
        self.calls.append(("clone", card["uid"], timeout))
        self.running = True
        self.mode = "clone"
        self._snap = _snap(mode="clone", stage="waiting for tag", card=card)
        return True

    def start_write_ndef(self, ndef, label="", timeout=12.0):
        self.calls.append(("write", bytes(ndef), label, timeout))
        self.running = True
        self.mode = "write"
        self._snap = _snap(mode="write", stage="waiting for tag")
        return True

    def start_emulate(self, card):
        self.calls.append(("emulate", card["uid"]))
        self.running = True
        self.mode = "emulate"
        self._snap = _snap(mode="emulate", stage="emulating", card=card)
        return True

    def snapshot(self):
        snap = copy.deepcopy(self._snap)
        snap["running"] = self.running
        return snap

    def stop(self):
        self.stopped = True
        self.running = False
        self._snap = _snap(state="cancelled", running=False,
                           mode=self.mode, stage="stopped",
                           message="operation stopped")


def test_screen_keys_confirmations_save_profile_and_controls(tmp_path):
    app = App(sim=True, data_dir=tmp_path / "app")
    try:
        app.replace_root(HomeScreen(app))
        screen = _make_screen(app, "nfc")
        app.push(screen)
        fake = UiSession()

        # Scan flow: confirmation first, then dialog stop.
        assert screen.on_key(KeyEvent("x")) is True
        dialog = app.screen
        assert isinstance(dialog, DialogScreen)
        assert dialog.title == "Start NFC scan"
        dialog.on_key(KeyEvent("esc"))
        assert app.screen is screen

        screen._make_session = lambda: fake
        screen.on_key(KeyEvent("x"))
        dialog = app.screen
        assert isinstance(dialog, DialogScreen)
        dialog.on_key(KeyEvent("right"))
        dialog.on_key(KeyEvent("enter"))
        assert fake.calls and fake.calls[0][0] == "scan"
        assert app.nfc_session is fake and screen.session is fake
        assert screen.hints()[0] == ("x", "Stop")
        screen.on_key(KeyEvent("x"))
        dialog = app.screen
        assert dialog.title == "Stop NFC Ghost"
        dialog.on_key(KeyEvent("right"))
        dialog.on_key(KeyEvent("enter"))
        assert fake.stopped is True
        assert app.screen is screen

        # Card loaded: clone, emulate, NDEF write, save, load cycle.
        card = _make_card(uid=b"\x11\x22\x33\x44",
                          url="https://ghost.test/screen")
        screen.session = None
        app.nfc_session = None
        screen.card = copy.deepcopy(card)
        screen.source = "live"
        app.nfc_card = card
        fake.running = False
        fake.stopped = False

        screen.on_key(KeyEvent("c"))
        dialog = app.screen
        assert dialog.title == "Clone card content"
        dialog.on_key(KeyEvent("right"))
        dialog.on_key(KeyEvent("enter"))
        assert any(call[0] == "clone" and call[1] == card["uid"]
                   for call in fake.calls)
        fake.running = False
        app.nfc_session = None

        screen.on_key(KeyEvent("e"))
        dialog = app.screen
        assert dialog.title == "Start emulation"
        dialog.on_key(KeyEvent("right"))
        dialog.on_key(KeyEvent("enter"))
        assert ("emulate", card["uid"]) in fake.calls
        fake.running = False
        app.nfc_session = None

        screen.on_key(KeyEvent("t"))
        prompt = app.screen
        assert prompt.__class__.__name__ == "PromptScreen"
        prompt.on_key(KeyEvent("esc"))
        assert app.screen is screen
        screen._set_payload("https://ghost.test/ndef")
        dialog = app.screen
        assert dialog.title == "Write NDEF payload"
        dialog.on_key(KeyEvent("right"))
        dialog.on_key(KeyEvent("enter"))
        writes = [call for call in fake.calls if call[0] == "write"]
        assert writes and writes[0][2] == "URI"
        assert nfc.parse_ndef_message(writes[0][1])[0]["value"] == (
            "https://ghost.test/ndef")
        fake.running = False
        app.nfc_session = None

        screen.on_key(KeyEvent("s"))
        profiles = nfc.list_profiles(app.paths)
        assert len(profiles) == 1
        assert stat.S_IMODE(profiles[0].stat().st_mode) == 0o600
        assert str(profiles[0]) in screen._saved_path
        assert any(item.title == "NFC profile"
                   for item in app.activity.recent(10))
        screen.on_key(KeyEvent("l"))
        assert screen.card["uid"] == card["uid"]
        assert screen.source == "saved"
        assert screen.profile_index == 0

        # Esc while running asks before leaving; on_removed stops safely.
        screen.session = fake
        app.nfc_session = fake
        fake.running = True
        screen.on_key(KeyEvent("esc"))
        dialog = app.screen
        assert dialog.title == "Abort NFC Ghost"
        dialog.on_key(KeyEvent("esc"))
        assert app.screen is screen
        screen.on_removed()
        assert fake.stopped is True
        fake.running = False
        screen.session = None
        app.nfc_session = None
        screen.card = None
        app.pop()
    finally:
        app.shutdown()


def test_panic_stop_cancels_nfc_session(tmp_path, monkeypatch):
    from cinder.hardware import bluekey, mitm, plug, radio

    monkeypatch.setattr(radio, "cleanup", lambda log=None: None)
    monkeypatch.setattr(mitm, "running", lambda: False)
    monkeypatch.setattr(plug, "stop_from_panic", lambda paths: None)
    monkeypatch.setattr(bluekey, "stop_from_panic", lambda: None)
    app = App(sim=True, data_dir=tmp_path / "app")
    try:
        fake = SnapshotSession(_snap(mode="emulate"))
        app.nfc_session = fake
        app.panic_stop()
        assert fake.stopped is True
        assert app.nfc_session is None
    finally:
        app.shutdown()
