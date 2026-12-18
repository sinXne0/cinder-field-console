"""LoRa region/settings/session and screen tests."""

from __future__ import annotations

from types import SimpleNamespace

from cinder.hardware import lora


class FakeRadio:
    def __init__(self):
        self.sent = []
        self.configured = True
        self.profile = None

    def probe(self):
        return {"spi": True, "gpio": True, "python": True, "antenna": True,
                "power": True, "ready": True, "reason": "hardware probe ok"}

    def configure(self, settings):
        self.profile = settings.profile

    def send(self, payload, timeout=15.0):
        self.sent.append(payload)
        return 0.25

    def open(self):
        pass

    def close(self):
        self.configured = False


class FakeGps:
    def fix(self):
        return SimpleNamespace(lat=40.1, lon=-75.2, altitude=12.0, accuracy=4.0)


def test_regions_fit_cap_range():
    assert lora.REGIONS
    for region in lora.REGIONS:
        assert region.usable_lower >= 868000
        assert region.usable_upper <= 923000
        assert region.fits, region.code
        assert region.contains(region.center_khz)


def test_settings_round_trip(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    settings = lora.LoraSettings(region="EU_868", callsign="K1ABC",
                                 ssid=7, beacon_minutes=15)
    target = lora.save_settings(paths, settings)
    assert target.exists()
    assert (target.stat().st_mode & 0o777) == 0o600
    loaded = lora.load_settings(paths)
    assert loaded.region == "EU_868"
    assert loaded.source == "K1ABC-7"
    assert loaded.beacon_minutes == 15
    assert loaded.frequency == lora.region_for("EU_868").center_khz


def test_frequency_validation():
    settings = lora.LoraSettings(region="US")
    settings.frequency_khz = 912500
    assert settings.frequency == 912500
    settings.frequency_khz = 440000
    assert settings.frequency == lora.region_for("US").center_khz
    assert settings.tx_power == 22


def test_session_text_and_aprs(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    session = lora.LoraSession(paths)
    session.radio = FakeRadio()
    session.gps = FakeGps()
    session.settings.callsign = "N0CALL"
    session.settings.ssid = 3
    airtime = session.send_text("hello field")
    assert airtime == 0.25
    assert session.radio.sent[0].startswith(b"CINDER|N0CALL-3|hello field")
    assert session.messages[-1].kind == "sent"
    session.send_aprs()
    assert session.radio.sent[-1][:6] == b"\x82\xa0\xa4\xa6@@"
    assert "40.10000" in session.last_beacon
    status = session.status()
    assert status["tx"] == 2
    assert status["messages"] == 1
    assert "LoRa / APRS" in session.lines()[0]


def test_session_decodes_cinder_and_aprs(tmp_path):
    paths = SimpleNamespace(data=tmp_path)
    session = lora.LoraSession(paths)
    message = session._decode(b"CINDER|K1ABC-7|radio check", -80, 6.5)
    assert message.kind == "text"
    assert message.source == "K1ABC-7"
    assert message.text == "radio check"
    info = b"!4006.00N/07512.00W>CINDER"
    frame = __import__("cinder.hardware.aprs", fromlist=["aprs"]).encode_frame(
        "K1ABC-7", info, path=["WIDE1-1"])
    aprs_message = session._decode(frame, -90, 3.0)
    assert aprs_message.kind == "aprs"
    assert aprs_message.source == "K1ABC-7"
    assert aprs_message.lat is not None


def test_lora_screens_construct(tmp_path):
    from cinder.app import App
    from cinder.screens.home import HomeScreen
    from cinder.screens.lora import LoraInboxScreen, LoraScreen

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        screen = LoraScreen(app)
        app.push(screen)
        app.draw()
        assert any(item.label == "Start radio" for item in screen.all_items)
        inbox = LoraInboxScreen(app, __import__(
            "cinder.hardware.lora", fromlist=["lora"]).LoraSession(app.paths))
        app.push(inbox)
        app.draw()
        app.pop()
    finally:
        app.shutdown()


def test_sx1262_read_framing():
    radio = lora.Sx1262()
    radio._xfer = lambda payload: [0x00, 0x00, 0x12, 0x34]
    assert radio.get_irq() == 0x1234
    radio._xfer = lambda payload: [0x00, 0x00, 0x00, 0x00, 0xAB, 0xCD]
    assert radio.read_register(0x0740, 2) == b"\xab\xcd"
    radio._xfer = lambda payload: [0x00, 0x00, 0x00, 0x11, 0x22]
    assert radio.read_buffer(4, 2) == b"\x11\x22"


def test_sx1262_frequency_and_bandwidth():
    radio = lora.Sx1262()
    khz = 915000
    expected = int(khz * 1000 * (1 << 25) / 32_000_000)
    assert radio._frequency_word(khz) == [
        (expected >> 24) & 0xFF, (expected >> 16) & 0xFF,
        (expected >> 8) & 0xFF, expected & 0xFF]
    assert radio._bandwidth_code(62.5) == 0x03
    assert radio._bandwidth_code(125) == 0x04
    assert radio._bandwidth_code(250) == 0x05
    assert radio._bandwidth_code(500) == 0x06


def test_sx1262_configure_sequence():
    radio = lora.Sx1262()
    sent = []

    def fake_xfer(payload):
        sent.append(list(payload))
        return [0] * len(payload)

    radio._xfer = fake_xfer
    settings = lora.LoraSettings(region="US", callsign="N0CALL")
    radio.configure(settings)
    commands = {payload[0] for payload in sent if payload}
    for command in (0x80, 0x96, 0x97, 0x89, 0x8A, 0x93, 0x8F, 0x9D, 0x86,
                    0x98, 0x95, 0x8E, 0x8B, 0x8C, 0x08, 0x02, 0x82):
        assert command in commands, hex(command)
    frequency = radio._frequency_word(settings.frequency)
    assert any(payload[:2] == [0x86, frequency[0]] and
               payload[1:5] == frequency for payload in sent)
    assert radio.configured
    assert radio.profile is not None and radio.profile.code == "US"


def test_sx1262_probe_powers_cap_before_antenna_check(monkeypatch):
    calls = []
    monkeypatch.setattr(
        lora.cappower, "enable_cap_power",
        lambda: calls.append("power") or True)
    monkeypatch.setattr(lora.cappower, "cap_power_enabled", lambda: True)
    monkeypatch.setattr(
        lora.cappower, "cap_power_status", lambda: {"available": True})
    radio = lora.Sx1262()

    def present(self):
        calls.append("antenna")
        return True

    monkeypatch.setattr(radio.antenna, "present", present.__get__(radio.antenna))
    result = radio.probe()
    assert calls == ["power", "antenna"]
    assert result["antenna"] is True
    assert result["power"] is True and result["power_available"] is True


def test_sx1262_configure_clears_device_errors_first():
    radio = lora.Sx1262()
    sent = []

    def fake_xfer(payload):
        sent.append(list(payload))
        return [0] * len(payload)

    radio._xfer = fake_xfer
    radio.configure(lora.LoraSettings(region="US", callsign="N0CALL"))
    clear = next(i for i, p in enumerate(sent) if p and p[0] == 0x07)
    tcxo = next(i for i, p in enumerate(sent) if p and p[0] == 0x97)
    assert clear < tcxo
    assert any(p[0] == 0x97 and p[1:] == [0x06, 0x00, 0x02, 0x80]
               for p in sent)
