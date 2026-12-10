"""Learned CSI zones for one-device people location.

A single C6 cannot measure X/Y, but it can learn the CSI fingerprint of a
person standing in a few marked zones.  The operator records each zone once;
matching a live CSI vector gives a coarse zone blip, not a fake coordinate.

This is supervised fingerprinting.  It is sensitive to the room, AP, person
and antenna orientation; retrain when those change.
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path

from ..config import Paths

ZONES = (
    ("left-near", "Left near", -2.0, 1.5),
    ("center-near", "Center near", 0.0, 1.5),
    ("right-near", "Right near", 2.0, 1.5),
    ("left-mid", "Left mid", -2.0, 3.5),
    ("center-mid", "Center mid", 0.0, 3.5),
    ("right-mid", "Right mid", 2.0, 3.5),
    ("left-far", "Left far", -2.0, 5.5),
    ("center-far", "Center far", 0.0, 5.5),
    ("right-far", "Right far", 2.0, 5.5),
)
ZONE_BY_ID = {row[0]: row for row in ZONES}


def cosine(first: list[float], second: list[float]) -> float:
    dot = sum(a * b for a, b in zip(first, second))
    na = math.sqrt(sum(a * a for a in first))
    nb = math.sqrt(sum(b * b for b in second))
    if not na or not nb:
        return 0.0
    return max(0.0, min(1.0, dot / (na * nb)))


class ZoneMap:
    def __init__(self, paths: Paths | None = None):
        self.paths = paths
        self.profiles: dict[str, list[float]] = {}
        self.stamps: dict[str, float] = {}
        self._load()

    def _path(self) -> Path | None:
        if self.paths is None:
            return None
        return self.paths.data / "peopleradar" / "zones.json"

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
            stamps = data.get("stamps") if isinstance(data.get("stamps"), dict) else {}
            for zone, values in profiles.items():
                if zone not in ZONE_BY_ID or not isinstance(values, list):
                    continue
                self.profiles[zone] = [float(value) for value in values]
                self.stamps[zone] = float(stamps.get(zone, 0))
        except (OSError, ValueError, TypeError):
            pass

    def _save(self) -> None:
        path = self._path()
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({
                "profiles": self.profiles,
                "stamps": self.stamps,
            }, indent=2) + "\n", encoding="utf-8")
            path.chmod(0o600)
        except OSError:
            pass

    def trained(self) -> list[str]:
        return [zone for zone, _label, _x, _y in ZONES if zone in self.profiles]

    def learn(self, zone: str, listener, seconds: int = 6, job=None) -> int:
        if zone not in ZONE_BY_ID:
            raise ValueError("unknown zone")
        start = time.time()
        end = start + max(2, min(30, int(seconds)))
        vectors: list[list[float]] = []
        seen: set[float] = set()
        if job:
            job.log(f"# learning {ZONE_BY_ID[zone][1]} for {seconds}s")
        while time.time() < end:
            if job and job.cancel_event.is_set():
                raise RuntimeError("cancelled")
            rows = list(getattr(listener, "features", []))
            for stamp, vector in rows:
                if stamp >= start and stamp not in seen:
                    seen.add(stamp)
                    vectors.append(vector)
            time.sleep(0.12)
        if not vectors:
            raise RuntimeError("no CSI vectors; is the C6 sending CSI?")
        size = min(len(row) for row in vectors)
        count = max(1, len(vectors))
        mean = [sum(row[index] for row in vectors) / count
                for index in range(size)]
        norm = math.sqrt(sum(value * value for value in mean))
        if norm:
            mean = [value / norm for value in mean]
        self.profiles[zone] = mean
        self.stamps[zone] = time.time()
        self._save()
        if job:
            job.log(f"+ learned {ZONE_BY_ID[zone][1]} from {len(vectors)} frames")
        return len(vectors)

    def classify(self, listener) -> dict:
        vector = getattr(listener, "last_feature", None)
        if not vector or not self.profiles:
            return {"zone": "", "name": "", "confidence": 0.0,
                    "x": 0.0, "y": 0.0, "trained": len(self.profiles)}
        scores = []
        for zone, profile in list(self.profiles.items()):
            size = min(len(vector), len(profile))
            if size < 8:
                continue
            scores.append((cosine(vector[:size], profile[:size]), zone))
        if not scores:
            return {"zone": "", "name": "", "confidence": 0.0,
                    "x": 0.0, "y": 0.0, "trained": len(self.profiles)}
        scores.sort(reverse=True)
        best, zone = scores[0]
        second = scores[1][0] if len(scores) > 1 else 0.0
        margin = max(0.0, best - second)
        confidence = max(0.0, min(100.0, best * 85.0 + margin * 150.0))
        if confidence < 35.0:
            return {"zone": "", "name": "", "confidence": round(confidence, 1),
                    "x": 0.0, "y": 0.0, "trained": len(self.profiles)}
        # Interpolate between learned zone centroids.  This is a learned CSI
        # estimate, not a synthetic coordinate: nearby zone fingerprints pull
        # the blip toward their measured positions.
        weights = []
        for score, zone_id in scores:
            _id, _name, zx, zy = ZONE_BY_ID[zone_id]
            weight = max(0.0, score - 0.25) ** 3
            if weight:
                weights.append((weight, zx, zy))
        total = sum(row[0] for row in weights)
        if total:
            x = sum(weight * zx for weight, zx, _zy in weights) / total
            y = sum(weight * zy for weight, _zx, zy in weights) / total
        else:
            _id, _name, x, y = ZONE_BY_ID[zone]
        return {"zone": zone, "name": ZONE_BY_ID[zone][1],
                "confidence": round(confidence, 1), "x": round(x, 2),
                "y": round(y, 2), "trained": len(self.profiles)}
