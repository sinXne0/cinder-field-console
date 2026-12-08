"""Privacy masking: addresses, MACs and learned access-point names."""

from __future__ import annotations

import pytest

from cinder import privacy
from cinder.ui.canvas import Canvas
from cinder.ui.fonts import FontBook


@pytest.fixture(autouse=True)
def clean_privacy():
    privacy.reset()
    yield
    privacy.reset()


def masked(value: str) -> str:
    return privacy.MASK * len(value)


def test_disabled_passthrough():
    text = "192.168.1.244 aa:bb:cc:dd:ee:ff"
    assert privacy.redact(text) == text
    assert privacy.enabled() is False


def test_ipv4_masked():
    privacy.set_enabled(True)
    address = "192.168.1.244"
    assert privacy.redact(f"target {address} up") == f"target {masked(address)} up"


def test_ipv4_out_of_range_left_alone():
    privacy.set_enabled(True)
    assert privacy.redact("firmware 999.1.2.3") == "firmware 999.1.2.3"


def test_ipv6_masked():
    privacy.set_enabled(True)
    address = "fe80::1"
    assert privacy.redact(f"gw {address}") == f"gw {masked(address)}"


def test_mac_masked():
    privacy.set_enabled(True)
    address = "AA:BB:CC:DD:EE:FF"
    assert privacy.redact(f"bssid {address}") == f"bssid {masked(address)}"


def test_ssid_masked_with_boundaries():
    privacy.set_enabled(True)
    privacy.register_ssid("FIELD-LAB")
    assert privacy.redact("ap FIELD-LAB here") == f"ap {masked('FIELD-LAB')} here"
    assert privacy.redact("FIELD-LABX") == "FIELD-LABX"


def test_short_and_hidden_ssids_ignored():
    privacy.set_enabled(True)
    privacy.register_ssid("ab")
    privacy.register_ssid("<hidden>")
    assert privacy.redact("ab <hidden>") == "ab <hidden>"


def test_register_networks_from_dicts_and_objects():
    privacy.set_enabled(True)

    class Row:
        ssid = "cinder-demo"
        probed_ssids = {"probe-net"}

    privacy.register_networks([{"ssid": "dict-net"}, Row()])
    assert privacy.redact("cinder-demo dict-net probe-net") == " ".join(
        masked(value) for value in ("cinder-demo", "dict-net", "probe-net"))


def test_reset_clears_toggle_and_registry():
    privacy.set_enabled(True)
    privacy.register_ssid("FIELD-LAB")
    privacy.reset()
    assert privacy.enabled() is False
    assert privacy.redact("FIELD-LAB 10.0.0.1") == "FIELD-LAB 10.0.0.1"


def test_registry_is_bounded():
    for index in range(privacy.MAX_SSIDS + 20):
        privacy.register_ssid(f"net-{index:03d}")
    assert len(privacy._SSIDS) == privacy.MAX_SSIDS


def test_canvas_text_and_measure_use_masking():
    privacy.set_enabled(True)
    canvas = Canvas(FontBook())
    canvas.text((0, 0), "10.0.0.1")
    assert canvas.text_width(privacy.MASK * 8) == canvas.text_width("10.0.0.1")


def test_settings_toggle_applies_and_persists(tmp_path):
    from cinder.app import App
    from cinder.screens.settings import SettingsScreen

    app = App(sim=True, data_dir=tmp_path)
    try:
        screen = SettingsScreen(app)
        screen.on_enter()
        item = next(row for row in screen.all_items
                    if row.label == "Privacy blur")
        screen.on_activate(item)
        assert app.settings.privacy_blur is True
        assert privacy.enabled() is True
        screen.on_activate(next(row for row in screen.all_items
                                if row.label == "Privacy blur"))
        assert app.settings.privacy_blur is False
        assert privacy.enabled() is False
    finally:
        app.shutdown()

