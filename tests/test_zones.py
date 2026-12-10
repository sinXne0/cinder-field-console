"""CSI zone fingerprint learning and classification."""

from __future__ import annotations

from types import SimpleNamespace

from cinder.hardware import csi, zones


def test_feature_vector_is_normalized():
    vector = csi.feature_vector([1, 2, 3, 4])
    assert len(vector) == 64
    assert round(sum(value * value for value in vector), 6) == 1.0


def test_parse_csi_extracts_amplitudes():
    header = csi.CSI_HEADER.pack(csi.MAGIC_CSI, 1, 1, 64, 2437, 99,
                                 -52, -95, 1, 0)
    payload = bytes([10, 0, 0, 10] * 32)
    parsed = csi.parse_csi(header + payload)
    assert parsed is not None
    assert len(parsed["amplitudes"]) == 64
    assert parsed["amplitudes"][0] == 10


def test_zone_classifier_picks_best_profile():
    book = zones.ZoneMap()
    book.profiles = {
        "left-near": [1.0, 0.0] + [0.0] * 62,
        "right-far": [0.0, 1.0] + [0.0] * 62,
    }
    listener = SimpleNamespace(last_feature=[0.99, 0.01] + [0.0] * 62)
    result = book.classify(listener)
    assert result["zone"] == "left-near"
    assert result["confidence"] > 50


def test_zone_persistence(tmp_path):
    paths = SimpleNamespace(data=tmp_path / "data")
    book = zones.ZoneMap(paths)
    book.profiles["center-mid"] = [1.0] + [0.0] * 63
    book.stamps["center-mid"] = 123
    book._save()
    loaded = zones.ZoneMap(paths)
    assert "center-mid" in loaded.profiles
    assert loaded.trained() == ["center-mid"]
