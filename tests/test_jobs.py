"""Background command streaming: watchdog, timeout, cancel and size cap."""

from __future__ import annotations

import sys
import time

from cinder.jobs import Job, stream_command


class Collector(Job):
    def __init__(self):
        super().__init__("test", lambda job: None)


def test_stream_command_returns_output():
    job = Collector()
    code = stream_command(
        job, [sys.executable, "-c", "print('hello from cinder')"], timeout=10)
    assert code == 0
    assert any("hello from cinder" in line for line in job.lines)


def test_silent_command_times_out_without_a_stdout_line():
    job = Collector()
    started = time.monotonic()
    code = stream_command(
        job, [sys.executable, "-c", "import time; time.sleep(30)"],
        timeout=0.7)
    assert code == 124
    assert time.monotonic() - started < 8
    assert any("timed out" in line for line in job.lines)


def test_silent_command_sees_cancel_before_output():
    job = Collector()
    job.cancel()
    started = time.monotonic()
    code = stream_command(
        job, [sys.executable, "-c", "import time; time.sleep(30)"],
        timeout=20)
    assert code == 130
    assert time.monotonic() - started < 8
    assert any("terminated" in line for line in job.lines)


def test_stream_command_bounds_a_huge_stdout_line():
    job = Collector()
    code = stream_command(
        job, [sys.executable, "-c", "print('x' * 200_000)"], timeout=10)
    assert code == 0
    assert job.lines
    assert all(len(line) <= 65536 for line in job.lines)


def test_output_file_size_cap_stops_a_silent_command(tmp_path):
    job = Collector()
    path = tmp_path / "capture.bin"
    script = (
        "import sys, time\n"
        "with open(sys.argv[1], 'wb') as handle:\n"
        "    handle.write(b'x' * 2_000_000)\n"
        "    handle.flush()\n"
        "time.sleep(30)\n"
    )
    started = time.monotonic()
    code = stream_command(
        job, [sys.executable, "-c", script, str(path)], timeout=20,
        size_path=str(path), size_limit=1_000_000)
    assert code == 0
    assert time.monotonic() - started < 8
    assert any("size cap" in line for line in job.lines)
    assert path.stat().st_size >= 1_000_000
