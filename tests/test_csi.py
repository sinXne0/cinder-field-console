"""RuView C6 packet parsing, UDP listener and room fingerprints."""

from __future__ import annotations

import socket
import time
from types import SimpleNamespace

from cinder.hardware import csi, rooms


def _vitals(magic=csi.MAGIC_VITALS, presence=True, motion=True,
            breathing=1420, heart=720000, rssi=-54, persons=1,
            score=0.72):
    return csi.VITALS.pack(magic, 3, (1 if presence else 0) | (4 if motion else 0),
                           breathing, heart, rssi, persons,
                           0.4, score, 1234, 0)


def test_parse_vitals_packet():
    parsed = csi.parse_vitals(_vitals())
    assert parsed is not None
    assert parsed["presence"] is True
    assert parsed["motion"] is True
    assert parsed["breathing_bpm"] == 14.2
    assert parsed["heart_bpm"] == 72.0
    assert parsed["rssi"] == -54
    assert parsed["persons"] == 1


def test_parse_csi_packet_header():
    header = csi.CSI_HEADER.pack(csi.MAGIC_CSI, 1, 1, 64, 2437, 99,
                                 -52, -95, 1, 0)
    parsed = csi.parse_csi(header + b"\x00" * 128)
    assert parsed is not None
    assert parsed["node"] == 1
    assert parsed["subcarriers"] == 64
    assert parsed["freq_mhz"] == 2437
    assert parsed["rssi"] == -52


def test_udp_listener_receives_vitals():
    listener = csi.CsiListener(port=15005, host="127.0.0.1")
    listener.start()
    try:
        time.sleep(0.15)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(_vitals(), ("127.0.0.1", 15005))
        for _ in range(30):
            snap = listener.snapshot()
            if snap["vitals_packets"]:
                break
            time.sleep(0.05)
        assert snap["vitals_packets"] == 1
        assert snap["fresh"] is True
        assert snap["motion"] >= 35
    finally:
        listener.stop()


def test_room_book_learn_and_match(tmp_path):
    paths = SimpleNamespace(data=tmp_path / "data")
    book = rooms.RoomBook(paths)
    first = [SimpleNamespace(ssid="Lab", bssid="aa:bb:cc:dd:ee:01", signal=70,
                             channel="6", security="WPA2"),
             SimpleNamespace(ssid="Hall", bssid="aa:bb:cc:dd:ee:02", signal=50,
                             channel="11", security="WPA2")]
    assert book.learn("Lab", first) == 2
    name, confidence, common = book.match(first)
    assert name == "Lab"
    assert confidence > 90
    assert common == 2
    second = [SimpleNamespace(ssid="Other", bssid="aa:bb:cc:dd:ee:09", signal=40,
                              channel="1", security="WPA2")]
    name, confidence, _ = book.match(second)
    assert name == ""
    assert confidence == 0


def test_room_book_reloads_from_disk(tmp_path):
    paths = SimpleNamespace(data=tmp_path / "data")
    rows = [SimpleNamespace(ssid="Office", bssid="aa:bb:cc:dd:ee:03", signal=66,
                            channel="6", security="WPA2")]
    rooms.RoomBook(paths).learn("Office", rows)
    book = rooms.RoomBook(paths)
    name, confidence, _ = book.match(rows)
    assert name == "Office"
    assert confidence > 90
