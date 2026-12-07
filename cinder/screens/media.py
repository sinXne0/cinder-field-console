"""Camera and audio.

Camera capture is unavailable unless the image actually ships a working
capture CLI.  Audio uses the standard ALSA tools and writes only to the local
CINDER data directory.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from ..hardware import audio, camera
from ..ui.widgets import MenuItem
from .base import ListScreen, TextScreen
from .run import run_output


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _capture_dir(app) -> Path:
    path = app.paths.data / "captures"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _stamp(ext: str) -> str:
    return dt.datetime.now().strftime("%Y%m%d-%H%M%S") + ext


class MediaScreen(ListScreen):
    title = "Camera / Audio"
    breadcrumb = "Media"
    subtitle = "Local capture and playback. Camera needs a verified CLI."

    def on_enter(self) -> None:
        cam = self.app.caps["camera"]
        aud = self.app.caps["audio"]
        items = [
            MenuItem("Camera status", cam.status, status=cam.status, icon="media"),
            MenuItem("Capture photo", "requires rpicam-still" if not cam.ok else "local file",
                     status="available" if cam.ok else "unavailable",
                     enabled=cam.ok, reason=cam.detail, icon="media"),
            MenuItem("Audio devices", aud.status if not aud.ok else "aplay / arecord",
                     status=aud.status, icon="media"),
            MenuItem("Play test tone", "1.2 s, 440 Hz", status="available" if aud.ok else "unavailable",
                     enabled=aud.ok, reason=aud.detail, icon="ir"),
            MenuItem("Record 5 s", "microphone, local", status="available" if aud.ok else "unavailable",
                     enabled=aud.ok, reason=aud.detail, icon="media"),
            MenuItem("View captures", "local files", status="available", icon="logs"),
            MenuItem("Capability", "honest report", status="unverified", icon="settings"),
        ]
        self.set_items(items, keep=True)

    def refresh(self) -> None:
        self.on_enter()
        self.app.invalidate()

    def on_activate(self, item: MenuItem) -> None:
        if item.label == "Camera status":
            run_output(self.app, "Camera status",
                       lambda job: _lines(job, camera.lines()), "Media / Camera", timeout=8)
        elif item.label == "Capture photo":
            self.app.require_active("", "Capture a still image with the local camera.",
                                    self._capture_photo)
        elif item.label == "Audio devices":
            run_output(self.app, "Audio devices",
                       lambda job: _lines(job, audio.lines()), "Media / Audio", timeout=8)
        elif item.label == "Play test tone":
            self._test_tone()
        elif item.label == "Record 5 s":
            self.app.require_active("", "Record 5 seconds from the built-in microphone.",
                                    self._record)
        elif item.label == "View captures":
            self.app.push(CapturesScreen(self.app, _capture_dir(self.app)))
        elif item.label == "Capability":
            self.app.push(TextScreen(self.app, "Media capability", [
                self.app.caps["camera"].as_text(),
                self.app.caps["audio"].as_text(),
                "",
                "# honesty",
                "Neither the IMX219 capture path nor the",
                "ES8389 codec has been exercised on physical",
                "CardputerZero hardware by this build.",
            ], "Media / Capability"))

    def _capture_photo(self) -> None:
        target = _capture_dir(self.app) / _stamp(".jpg")

        def work(job):
            code = camera.capture(target, job=job)
            job.progress(1.0, "done")
            if code == 0:
                job.log(f"+ {target}")
            return code

        run_output(self.app, "Camera capture", work, "Media / Camera", timeout=20)

    def _test_tone(self) -> None:
        target = self.app.paths.cache / "test-tone.wav"
        try:
            audio.make_test_tone(target)
        except OSError as exc:
            self.app.toast(f"tone failed: {exc}")
            return

        def work(job):
            job.log(f"# generated {target}")
            code = audio.play(target, job)
            job.progress(1.0, "done")
            return code

        run_output(self.app, "Play test tone", work, "Media / Audio", timeout=15)

    def _record(self) -> None:
        target = _capture_dir(self.app) / _stamp(".wav")

        def work(job):
            code = audio.record(target, 5, job)
            job.progress(1.0, "done")
            if code == 0:
                job.log(f"+ {target}")
            return code

        run_output(self.app, "Record audio", work, "Media / Record", timeout=18)


class CapturesScreen(ListScreen):
    title = "Captures"
    breadcrumb = "Media / Captures"
    empty_text = "No captures yet."
    key_hints = (("up/down", "Move"), ("enter", "Details"), ("d", "Delete"),
                 ("r", "Refresh"))

    def __init__(self, app, directory: Path):
        super().__init__(app)
        self.directory = directory

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        items = []
        try:
            files = sorted(self.directory.iterdir(), key=_mtime, reverse=True)
        except OSError:
            files = []
        for path in files:
            if not path.is_file():
                continue
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            detail = f"{size // 1024} KiB"
            items.append(MenuItem(path.name, detail, status="available", icon="media", data=path))
        self.set_items(items, keep=True)

    def on_key(self, event) -> bool:
        if event.key == "d" and not event.ctrl:
            item = self.menu.selected
            if item is not None and item.data is not None:
                self._delete(item.data)
            return True
        return super().on_key(event)

    def on_activate(self, item: MenuItem) -> None:
        path: Path = item.data
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        self.app.push(TextScreen(self.app, path.name, [
            "# capture",
            f"file   {path}",
            f"size   {size} bytes",
            "",
            "# note",
            "Images and audio are stored locally only.",
            "Use d in the capture list to delete one.",
        ], "Media / Capture"))

    def _delete(self, path: Path) -> None:
        def do() -> None:
            try:
                path.unlink()
                self.app.toast("deleted")
            except OSError as exc:
                self.app.toast(str(exc))
            self.refresh()

        self.app.confirm("Delete capture", f"Delete {path.name}?", "Delete", do, danger=True)


def _lines(job, lines) -> int:
    for line in lines:
        job.log(line)
    job.progress(1.0, "done")
    return 0
