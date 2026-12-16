"""RF/IR pulse-train analysis and replay profiles.

Shared by the Sub-GHz and IR waveform screens.  Operates on alternating
(level, duration_us) tuples where level 1 is mark/pulse and 0 is space.
"""

from __future__ import annotations

import dataclasses
import random
import statistics

from . import subghz


def _split_frames(durations: list[tuple[int, float]]) -> list[list[tuple[int, float]]]:
    if not durations:
        return []
    marks = [dur for level, dur in durations if level == 1]
    unit = statistics.median(marks) if marks else 0.0
    threshold = max(12000.0, unit * 12.0)
    frames: list[list[tuple[int, float]]] = []
    current: list[tuple[int, float]] = []
    for level, duration in durations:
        if current and level == 0 and duration > threshold:
            frames.append(current)
            current = [(level, duration)]
        else:
            current.append((level, duration))
    if current:
        frames.append(current)
    return frames


def _frame_distance(first: list[tuple[int, float]],
                    second: list[tuple[int, float]], unit: float) -> float:
    if len(first) != len(second):
        return 1e9
    tolerance = max(120.0, unit * 0.22)
    total = 0.0
    for (l1, d1), (l2, d2) in zip(first, second):
        if l1 != l2:
            return 1e9
        total += abs(d1 - d2)
        if abs(d1 - d2) > tolerance * 3:
            return 1e9
    return total / max(1, len(first))


def analyze(durations: list[tuple[int, float]], carrier: int | None = None) -> dict:
    marks = [float(d) for level, d in durations if level == 1]
    spaces = [float(d) for level, d in durations if level == 0]
    unit = statistics.median(marks) if marks else 0.0
    frames = _split_frames(durations)
    first = frames[0] if frames else durations
    protocol, bits, code = subghz.decode_pwm(first)
    if not protocol and carrier:
        first_mark = first[0][1] if first and first[0][0] == 1 else 0
        first_space = first[1][1] if len(first) > 1 else 0
        if 8000 <= first_mark <= 11000 and 3500 <= first_space <= 5500:
            protocol = "NEC-like"
        elif 2200 <= first_mark <= 2800 and 400 <= first_space <= 800:
            protocol = "Sony-like"
        elif 7500 <= first_mark <= 9500 and 3500 <= first_space <= 5000:
            protocol = "JVC-like"
    # Cluster repeated frames by timing similarity.
    clusters: list[list[list[tuple[int, float]]]] = []
    for frame in frames:
        placed = False
        for cluster in clusters:
            if _frame_distance(cluster[0], frame, unit) < 120.0:
                cluster.append(frame)
                placed = True
                break
        if not placed:
            clusters.append([frame])
    repeats = max((len(cluster) for cluster in clusters), default=0)
    total_us = sum(float(d) for _level, d in durations)
    return {
        "edges": len(durations),
        "duration_us": total_us,
        "duration_ms": total_us / 1000.0,
        "frames": len(frames),
        "unique_frames": len(clusters),
        "repeats": repeats,
        "frame_lengths_ms": [sum(d for _l, d in f) / 1000.0 for f in frames[:6]],
        "frame_edges": [len(f) for f in frames[:6]],
        "marks": len(marks),
        "spaces": len(spaces),
        "mark_min": min(marks) if marks else 0.0,
        "mark_avg": statistics.fmean(marks) if marks else 0.0,
        "mark_max": max(marks) if marks else 0.0,
        "space_min": min(spaces) if spaces else 0.0,
        "space_avg": statistics.fmean(spaces) if spaces else 0.0,
        "space_max": max(spaces) if spaces else 0.0,
        "unit_us": unit,
        "duty_pct": (100.0 * sum(marks) / total_us) if total_us else 0.0,
        "sync_us": max(spaces) if spaces else 0.0,
        "protocol": protocol or "pulse train",
        "bits": bits,
        "code": code,
    }


def replay_profile(durations: list[tuple[int, float]], jitter_pct: float = 0.0,
                   repeats: int = 1, gap_ms: float = 20.0,
                   seed: int | None = None) -> list[tuple[int, float]]:
    repeats = max(1, min(20, int(repeats)))
    jitter = max(0.0, min(0.45, float(jitter_pct) / 100.0))
    rng = random.Random(seed if seed is not None else 0xC1DE2)
    frame: list[tuple[int, float]] = []
    for level, duration in durations:
        value = max(1.0, float(duration))
        if jitter:
            value *= rng.uniform(1.0 - jitter, 1.0 + jitter)
        frame.append((int(level), round(value, 1)))
    if repeats == 1:
        return frame
    gap = max(1000.0, float(gap_ms) * 1000.0)
    out: list[tuple[int, float]] = []
    for index in range(repeats):
        out.extend(frame)
        if index < repeats - 1:
            if out and out[-1][0] == 0:
                out[-1] = (0, round(out[-1][1] + gap, 1))
            else:
                out.append((0, gap))
    return out


def _pwm_template(capture):
    """Return (prefix, mark_us, short_space_us, long_space_us, suffix, bits)."""
    durations = capture.durations_us
    protocol, bits, _code = subghz.decode_pwm(durations)
    if bits <= 0 or bits > 64:
        return None
    marks = [d for level, d in durations if level == 1 and 50 <= d <= 2000]
    if not marks:
        return None
    unit = statistics.median(marks)
    start = None
    for index, (level, duration) in enumerate(durations):
        if level == 0 and duration > max(3000.0, unit * 8):
            start = index + 1
            break
    if start is None:
        start = 0
    prefix = list(durations[:start])
    pairs: list[tuple[tuple[int, float], tuple[int, float]]] = []
    index = start
    while index + 1 < len(durations) and len(pairs) < bits:
        first_, second_ = durations[index], durations[index + 1]
        if first_[0] == 1 and second_[0] == 0 and 0.4 * unit <= first_[1] <= 2.2 * unit:
            pairs.append((first_, second_))
            index += 2
        else:
            index += 1
    if len(pairs) != bits:
        return None
    mark = statistics.median([p[0][1] for p in pairs])
    spaces = [p[1][1] for p in pairs]
    short = min(spaces)
    long = max(spaces)
    if long <= short * 1.25:
        return None
    suffix = list(durations[index:])
    return prefix, mark, short, long, suffix, bits


def pwm_candidates(capture, start_code: int, count: int,
                   jitter_pct: float = 0.0, repeats: int = 1,
                   gap_ms: float = 20.0) -> list:
    """Build fixed-code PWM variants from a captured frame."""
    template = _pwm_template(capture)
    if template is None:
        return []
    prefix, mark, short, long, suffix, bits = template
    count = max(1, min(256, int(count)))
    start_code &= (1 << bits) - 1
    results = []
    for offset in range(count):
        code = (start_code + offset) & ((1 << bits) - 1)
        bits_text = f"{code:0{bits}b}"
        durations = list(prefix)
        for bit in bits_text:
            durations.append((1, mark))
            durations.append((0, long if bit == "1" else short))
        durations.extend(suffix)
        frame = replay_profile(durations, jitter_pct=jitter_pct,
                               repeats=repeats, gap_ms=gap_ms,
                               seed=code ^ 0xA5A5)
        label = f"sweep 0x{code:0{(bits + 3) // 4}X}"
        results.append(dataclasses.replace(
            capture, durations_us=frame, code=f"{code:0{(bits + 3) // 4}X}",
            label=label, source="waveform-sweep"))
    return results


def split_frames(durations: list[tuple[int, float]]) -> list[list[tuple[int, float]]]:
    return _split_frames(durations)
