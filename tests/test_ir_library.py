"""Neutral ``.ir`` library import, export and user-database tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from cinder.hardware import ir

SAMPLE = """\
Filetype: IR signals file
Version: 1
#
name: power
type: parsed
protocol: NEC
address: 04 00 00 00
command: 08 00 00 00
#
name: volume_up
type: parsed
protocol: NECext
address: 04 EE 00 00
command: 02 00 00 00
#
name: sony_power
type: parsed
protocol: Sony12
address: 01 00 00 00
command: 15 00 00 00
#
name: rc5_power
type: parsed
protocol: RC5
address: 00 00 00 00
command: 0C 00 00 00
#
name: jvc_power
type: parsed
protocol: JVC
address: 03 00 00 00
command: 08 00 00 00
#
name: raw_key
type: raw
frequency: 38000
duty_cycle: 0.330000
data: 9000 4500 560 560 560 1690 560
#
"""


@pytest.fixture(autouse=True)
def isolated_library(tmp_path, monkeypatch):
    """Keep every test away from the real /var/lib/cinder library."""

    class Paths:
        data = tmp_path

    ir.configure(Paths())
    monkeypatch.setattr(ir, "_DB_CACHE", None)
    monkeypatch.setattr(ir, "_DB_MTIME", None)
    yield tmp_path
    ir._USER_DB = None
    ir._DB_CACHE = None
    ir._DB_MTIME = None


def test_parse_ir_text_understands_parsed_protocols():
    signals, skipped = ir.parse_ir_text(SAMPLE)
    assert skipped == []
    table = dict(signals)
    assert set(table) == {
        "power", "volume_up", "sony_power", "rc5_power", "jvc_power",
        "raw_key"}

    assert table["power"] == {
        "type": "parsed", "protocol": "NEC", "device_id": 0x04,
        "subdevice": -1, "function": 0x08}
    assert table["volume_up"] == {
        "type": "parsed", "protocol": "NECx1", "device_id": 0x04,
        "subdevice": 0xEE, "function": 0x02}
    assert table["sony_power"]["protocol"] == "Sony12"
    assert table["sony_power"]["device_id"] == 1
    assert table["rc5_power"]["protocol"] == "RC5"
    assert table["rc5_power"]["function"] == 0x0C
    assert table["jvc_power"]["protocol"] == "JVC"
    assert table["raw_key"]["raw"] == [9000, 4500, 560, 560, 560, 1690, 560]
    assert table["raw_key"]["frequency"] == 38000


def test_raw_signal_encodes_to_the_original_edges():
    signal = ir.normalize_signal({
        "type": "raw", "frequency": "40000", "duty_cycle": "0.5",
        "data": "100 200 300",
    })
    frame, carrier, protocol = ir.encode_signal(signal)
    assert frame == [100, 200, 300]
    assert carrier == 40000
    assert protocol == "RAW"


def test_raw_signal_rejects_even_edge_count():
    assert ir.normalize_signal({"type": "raw", "data": "100 200"}) is None
    assert ir.normalize_signal({"type": "raw", "data": "100 0 300"}) is None


def test_unknown_protocols_are_reported_not_imported():
    text = "name: odd\ntype: parsed\nprotocol: FUTURE\n" \
           "address: 01 00 00 00\ncommand: 02 00 00 00\n"
    signals, skipped = ir.parse_ir_text(text)
    assert signals == []
    assert skipped == ["odd"]


def test_import_merges_into_the_user_database():
    ok, message = ir.import_library(SAMPLE, "TestRemote")
    assert ok is True
    assert "imported TestRemote: 6 signals" == message
    assert "TestRemote" in ir.brands()
    assert ir.user_brands() == ["TestRemote"]

    entry = ir.remote("TestRemote")
    assert entry is not None
    assert entry["source"] == "IR library (.ir)"
    assert ir.functions("TestRemote")["power"]["protocol"] == "NEC"

    # A user remote overrides a bundled remote of the same name.
    ok, message = ir.import_library(
        "name: power\ntype: parsed\nprotocol: JVC\naddress: 03 00 00 00\n"
        "command: 01 00 00 00\n", "Samsung")
    assert ok is True
    assert message.startswith("replaced Samsung")
    keys = ir.functions("Samsung")
    assert list(keys) == ["power"]
    assert keys["power"]["protocol"] == "JVC"


def test_export_round_trips_parsed_and_raw_signals():
    ok, _ = ir.import_library(SAMPLE, "TestRemote")
    assert ok is True

    text, brand = ir.export_library("TestRemote")
    assert brand == "TestRemote"
    assert text.startswith("Filetype: IR signals file")

    exported, skipped = ir.parse_ir_text(text)
    assert skipped == []
    before = dict(ir.parse_ir_text(SAMPLE)[0])
    after = dict(exported)
    assert set(after) == set(before)
    for key, signal in before.items():
        assert after[key] == signal

    frame, _carrier, _protocol = ir.encode_signal(after["raw_key"])
    assert frame == after["raw_key"]["raw"]


def test_export_preserves_sony20_subdevice():
    text = (
        "name: menu\ntype: parsed\nprotocol: Sony20\n"
        "address: 01 2A 00 00\ncommand: 03 00 00 00\n")
    ok, _ = ir.import_library(text, "SonyTest")
    assert ok is True
    exported, _ = ir.export_library("SonyTest")
    assert "protocol: Sony20" in exported
    assert "address: 01 2A" in exported
    signals, _ = ir.parse_ir_text(exported)
    assert signals[0][1]["device_id"] == 1
    assert signals[0][1]["subdevice"] == 0x2A


def test_bundled_remotes_export_with_neutral_naming(tmp_path):
    ok, message = ir.save_export(type("P", (), {"data": tmp_path})(), "Samsung")
    assert ok is True
    path = Path(message)
    assert path.suffix == ".ir"
    assert path.parent == tmp_path / "loot" / "ir"
    text = path.read_text(encoding="utf-8")
    assert "name: power" in text
    assert text.startswith("Filetype: IR signals file")


def test_import_file_uses_the_file_stem(tmp_path):
    source = tmp_path / "Living Room TV.ir"
    source.write_text(SAMPLE, encoding="utf-8")
    ok, message = ir.import_file(type("P", (), {"data": tmp_path})(), source)
    assert ok is True
    assert "Living Room TV" in message
    assert "Living Room TV" in ir.user_brands()


def test_guide_signal_detail_describes_raw_and_parsed():
    ok, _ = ir.import_library(SAMPLE, "TestRemote")
    assert ok is True
    assert ir.key_detail("TestRemote", "raw_key") == "raw 7 edges"
    assert ir.key_detail("TestRemote", "power").startswith("NEC 0x08")
