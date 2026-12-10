"""Room fingerprints from Cinder's Wi-Fi scan cache.

A room profile is a map of BSSID -> normalized RSSI.  Matching compares the
current AP vector with saved profiles.  This labels *where the sensor is*, not
where a person is; the People Radar uses it as a room/zone context.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from ..config import Paths
from . import wifi


def _vector(rows) -> dict[str, float]:
    values: dict[str, float] = {}
    for row in rows:
        bssid = str(getattr(row, "bssid", "") or "").upper()
        if not bssid:
            continue
        try:
            signal = int(getattr(row, "signal", 0))
        except (TypeError, ValueError):
            continue
        dbm = -90.0 + max(0, min(100, signal)) * 0.6
        value = max(0.03, min(1.0, (dbm + 95.0) / 65.0))
        if bssid not in values or value > values[bssid]:
            values[bssid] = value
    return values


def _similarity(first: dict[str, float], second: dict[str, float]) -> tuple[float, int]:
    common = set(first) & set(second)
    if not common:
        return 0.0, 0
    dot = sum(first[key] * second[key] for key in common)
    norm_a = math.sqrt(sum(value * value for value in first.values()))
    norm_b = math.sqrt(sum(value * value for value in second.values()))
    if not norm_a or not norm_b:
        return 0.0, len(common)
    cosine = dot / (norm_a * norm_b)
    coverage = len(common) / max(1, min(len(first), len(second)))
    score = cosine * (0.55 + 0.45 * coverage)
    return max(0.0, min(1.0, score)), len(common)


class RoomBook:
    def __init__(self, paths: Paths | None = None):
        self.paths = paths
        self.profiles: dict[str, dict[str, float]] = {}
        self._load()

    def _path(self) -> Path | None:
        if self.paths is None:
            return None
        return self.paths.data / "peopleradar" / "rooms.json"

    def _load(self) -> None:
        path = self._path()
        if path is None:
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            profiles = data.get("profiles")
            if not isinstance(profiles, dict):
                return
            for name, values in profiles.items():
                if not isinstance(values, dict):
                    continue
                row = {}
                for key, value in values.items():
                    try:
                        row[str(key).upper()] = float(value)
                    except (TypeError, ValueError):
                        continue
                if row:
                    self.profiles[str(name)] = row
        except (OSError, ValueError, TypeError):
            pass

    def _save(self) -> None:
        path = self._path()
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"profiles": self.profiles}, indent=2) + "\n",
                            encoding="utf-8")
            path.chmod(0o600)
        except OSError:
            pass

    def aps(self) -> list:
        try:
            return list(wifi.cached_networks())
        except Exception:
            return []

    def learn(self, name: str, rows=None) -> int:
        label = str(name or "").strip()
        if not label:
            return 0
        vector = _vector(rows if rows is not None else self.aps())
        if not vector:
            return 0
        self.profiles[label] = vector
        self._save()
        return len(vector)

    def match(self, rows=None) -> tuple[str, float, int]:
        vector = _vector(rows if rows is not None else self.aps())
        if not vector or not self.profiles:
            return "", 0.0, len(vector)
        best_name = ""
        best_score = 0.0
        best_common = 0
        for name, profile in list(self.profiles.items()):
            score, common = _similarity(vector, profile)
            if score > best_score:
                best_name, best_score, best_common = name, score, common
        return best_name, round(best_score * 100.0, 1), best_common

    def snapshot(self, rows=None) -> dict:
        rows = rows if rows is not None else self.aps()
        name, confidence, common = self.match(rows)
        return {
            "name": name,
            "confidence": confidence,
            "common_aps": common,
            "aps": [{
                "ssid": getattr(row, "ssid", "") or "<hidden>",
                "bssid": getattr(row, "bssid", ""),
                "signal": getattr(row, "signal", 0),
                "channel": getattr(row, "channel", ""),
                "security": getattr(row, "security", ""),
            } for row in rows],
            "profiles": sorted(self.profiles),
        }
