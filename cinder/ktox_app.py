"""KTOX native app: run KTOX's menu on the Cardputer screen.

This is the standalone KTOX app opened from **Apps**.  It starts KTOX's headless device loop with small GPIO/LCD shims,
mirrors its 128×128 menu into Cinder's 320×170 framebuffer, and sends the
Cardputer keys to KTOX's Unix input socket.

It is intentionally a menu/remote-control app.  Text-heavy prompts and full
payload output belong in KTOX's own WebUI or over SSH.  All active use must be
authorized; KTOX runs outside Cinder's radio arbiter.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw, ImageFont

from .hardware import ktox

FRAME_PATH = Path("/dev/shm/ktox_last.jpg")
INPUT_SOCK = Path("/dev/shm/ktox_input.sock")
LOG_PATH = Path("/tmp/ktox-app.log")
INSTALL_LOG = Path("/tmp/ktox-install.log")
WIDTH = 320
HEIGHT = 170

DIRECT_BUTTONS = {
    "up": "UP", "down": "DOWN", "left": "LEFT", "right": "RIGHT",
    "enter": "OK", "kpenter": "OK", "space": "OK",
    "esc": "KEY1", "tab": "KEY2",
    "backspace": "KEY3", "delete": "KEY3",
}
ALIAS_BUTTONS = {"z": "LEFT", "x": "DOWN", "c": "RIGHT", "f": "UP"}

_GPIO_SHIM = '''\
BCM = "BCM"
IN = "IN"
PUD_UP = "PUD_UP"
OUT = "OUT"


def setmode(*args, **kwargs):
    pass


def setwarnings(*args, **kwargs):
    pass


def setup(*args, **kwargs):
    pass


def output(*args, **kwargs):
    pass


def input(pin):
    return 1


def cleanup(*args, **kwargs):
    pass
'''

_LCD_SHIM = '''\
SCAN_DIR_DFT = 0


class LCD:
    width = 128
    height = 128

    def LCD_Init(self, *args, **kwargs):
        pass

    def LCD_ShowImage(self, image, x=0, y=0):
        pass

    def LCD_Clear(self, *args, **kwargs):
        pass
'''

_CONFIG_SHIM = '''\
def Driver_Delay_ms(value):
    pass
'''

_SITE_SHIM = '''\
"""Cache the headless GPIO/LCD shims before KTOX inserts its own paths."""
import sys

try:
    import RPi.GPIO as _gpio
    import LCD_1in44 as _lcd
    import LCD_Config as _config

    sys.modules["RPi.GPIO"] = _gpio
    sys.modules["LCD_1in44"] = _lcd
    sys.modules["LCD_Config"] = _config
except Exception:
    pass
'''

_INPUT_SHIM = '''\
"""Minimal rj_input bridge used by KTOX's headless device loop."""
import sys

sys.path.insert(0, {ktox_root!r})
sys.path.insert(0, {ktox_pi!r})

try:
    from ktox_input import (      # noqa: F401
        get_virtual_button,
        get_held_buttons,
        restart_listener,
    )
except Exception:
    def get_virtual_button():
        return None

    def get_held_buttons():
        return set()

    def restart_listener():
        pass
'''


def write_shims(directory: Path, ktox_root: Path) -> Path:
    """Create the fake GPIO/LCD and rj_input modules in ``directory``."""
    directory = Path(directory)
    rpi = directory / "RPi"
    rpi.mkdir(parents=True, exist_ok=True)
    (rpi / "__init__.py").write_text("", encoding="utf-8")
    (rpi / "GPIO.py").write_text(_GPIO_SHIM, encoding="utf-8")
    (directory / "LCD_1in44.py").write_text(_LCD_SHIM, encoding="utf-8")
    (directory / "LCD_Config.py").write_text(_CONFIG_SHIM, encoding="utf-8")
    (directory / "sitecustomize.py").write_text(_SITE_SHIM, encoding="utf-8")
    (directory / "rj_input.py").write_text(
        _INPUT_SHIM.format(ktox_root=str(ktox_root),
                           ktox_pi=str(Path(ktox_root) / "ktox_pi")),
        encoding="utf-8",
    )
    return directory


def map_key(event) -> str:
    """Map a Cinder KeyEvent to a KTOX remote button, or ``""``."""
    if event is None:
        return ""
    if event.ctrl and event.key == "q":
        return ""
    if event.ctrl or event.alt:
        return ""
    if event.key in DIRECT_BUTTONS:
        return DIRECT_BUTTONS[event.key]
    if not event.shift:
        return ALIAS_BUTTONS.get(event.key, "")
    return ""


def send_button(button: str, path: Path | str = INPUT_SOCK) -> bool:
    """Send a press/release pair to KTOX's Unix datagram input bridge."""
    if not button:
        return False
    target = str(path)
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            for state in ("press", "release"):
                payload = json.dumps({
                    "type": "input", "button": button, "state": state,
                }).encode("utf-8")
                sock.sendto(payload, target)
        return True
    except OSError:
        return False


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def build_canvas(frame: Image.Image | None, install: ktox.Install | None,
                 status: str, fps: float = 0.0,
                 error: str = "") -> Image.Image:
    """Compose the 320×170 app frame around KTOX's 128×128 menu."""
    canvas = Image.new("RGB", (WIDTH, HEIGHT), (7, 10, 11))
    draw = ImageDraw.Draw(canvas)
    small = _font(10)
    tiny = _font(9)
    draw.rectangle((0, 0, WIDTH, 14), fill=(18, 4, 4))
    draw.text((5, 2), "KTOX", font=small, fill=(255, 92, 70))
    draw.text((52, 3), status[:38], font=tiny, fill=(174, 184, 176))
    draw.text((WIDTH - 52, 3), f"{fps:4.1f} fps", font=tiny,
              fill=(112, 124, 118))
    draw.rectangle((0, 14, WIDTH, 15), fill=(96, 20, 16))

    if frame is not None:
        try:
            scaled = frame.convert("RGB").resize((140, 140), Image.NEAREST)
            canvas.paste(scaled, (6, 18))
            draw.rectangle((5, 17, 147, 159), outline=(66, 20, 18))
        except Exception:
            frame = None
    if frame is None:
        draw.rectangle((6, 18, 146, 158), fill=(12, 8, 8),
                       outline=(66, 20, 18))
        draw.text((18, 78), "waiting for KTOX", font=small,
                  fill=(160, 90, 80))
        draw.text((18, 92), "menu frames...", font=tiny, fill=(100, 70, 66))

    x = 154
    lines = [
        ("KTOX remote", (255, 120, 96)),
        (f"frame  {'live' if frame is not None else 'none'}", (140, 156, 148)),
        (f"input  {'ready' if INPUT_SOCK.exists() else 'waiting'}",
         (140, 156, 148)),
        ("", (0, 0, 0)),
        ("UP/DN  move", (196, 205, 198)),
        ("LT/RT  move", (196, 205, 198)),
        ("OK     select", (196, 205, 198)),
        ("ESC    back", (196, 205, 198)),
        ("TAB    home", (196, 205, 198)),
        ("BS     stop", (196, 205, 198)),
        ("Ctrl+Q/EscEsc close", (255, 120, 96)),
    ]
    y = 20
    for text, colour in lines:
        if text:
            draw.text((x, y), text[:24], font=tiny, fill=colour)
        y += 12
    if install is not None:
        draw.text((x, 152), str(install.root)[:24], font=tiny,
                  fill=(70, 82, 78))
    if error:
        draw.text((6, 160), error[:52], font=tiny, fill=(230, 90, 76))
    return canvas


class InstallJob:
    """Small Job-compatible sink for the in-app KTOX installer."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.cancel_event = threading.Event()
        self.progress_value = 0.0
        self.progress_text = ""
        self.done = False
        self.error = ""
        self.result = None

    def log(self, line) -> None:
        text = str(line).replace("\r", "").replace("\n", " ")
        self.lines.append(text)
        if len(self.lines) > 600:
            del self.lines[:len(self.lines) - 600]
        try:
            with INSTALL_LOG.open("a", encoding="utf-8") as fh:
                fh.write(text + "\n")
        except OSError:
            pass

    def progress(self, fraction, text: str = "") -> None:
        self.progress_value = max(0.0, min(1.0, float(fraction)))
        if text:
            self.progress_text = str(text)[:60]

    def cancel(self) -> None:
        self.cancel_event.set()
        self.log("!cancel requested")


def _install_worker(job: InstallJob) -> None:
    try:
        job.result = ktox.install(job)
    except Exception as exc:
        job.error = f"{type(exc).__name__}: {exc}"
        job.log("!" + job.error)
        job.result = False
    finally:
        job.done = True


def build_install_canvas(job: InstallJob | None, error: str = "") -> Image.Image:
    """Fullscreen install/offer panel."""
    canvas = Image.new("RGB", (WIDTH, HEIGHT), (7, 10, 11))
    draw = ImageDraw.Draw(canvas)
    small = _font(11)
    tiny = _font(9)
    draw.rectangle((0, 0, WIDTH, 16), fill=(18, 4, 4))
    draw.text((6, 3), "KTOX", font=small, fill=(255, 92, 70))
    draw.text((58, 4), "installer", font=tiny, fill=(174, 184, 176))
    y = 24
    if job is None:
        draw.text((10, y), "KTOX is not installed.", font=small,
                  fill=(235, 225, 216))
        y += 20
        for line in (
            "Press any key to download and",
            "install github.com/wickednull/KTOX_Pi.",
            "It clones the suite, installs",
            "packages and adds the KTOX app.",
            "",
            "Needs network access and root.",
            "It can take several minutes.",
        ):
            draw.text((10, y), line[:50], font=tiny, fill=(150, 164, 156))
            y += 12
        if error:
            draw.text((10, HEIGHT - 26), error[:52], font=tiny,
                      fill=(235, 90, 76))
        draw.text((10, HEIGHT - 12), "PRESS ANY KEY to install   Esc exit",
                  font=tiny, fill=(255, 120, 96))
        return canvas

    draw.text((10, y), "Installing KTOX...", font=small,
              fill=(235, 225, 216))
    y += 18
    bar = (10, y, WIDTH - 10, y + 8)
    draw.rectangle(bar, outline=(70, 30, 26), fill=(12, 8, 8))
    fill_w = int((bar[2] - bar[0] - 2) * max(0.0, min(1.0, job.progress_value)))
    if fill_w > 0:
        draw.rectangle((bar[0] + 1, bar[1] + 1, bar[0] + fill_w, bar[3] - 1),
                       fill=(210, 70, 54))
    y += 14
    label = job.progress_text or (
        "complete" if job.done and job.result else
        "failed" if job.done else "working..."
    )
    draw.text((10, y), label[:44], font=tiny, fill=(160, 174, 164))
    y += 14
    for line in job.lines[-7:]:
        draw.text((10, y), line[:54], font=tiny, fill=(120, 134, 126))
        y += 11
    if error or (job.done and not job.result):
        draw.text((10, HEIGHT - 26), (error or job.error or "install failed")[:52],
                  font=tiny, fill=(235, 90, 76))
    footer = "Esc cancel" if not job.done else (
        "starting KTOX..." if job.result else "Any key retry   Esc exit")
    draw.text((10, HEIGHT - 12), footer, font=tiny, fill=(255, 120, 96))
    return canvas


def _force_exit_later(proc, seconds: float = 8.0) -> threading.Event:
    """Last-resort watchdog: never leave Cinder paused forever."""
    done = threading.Event()

    def _watch():
        if done.wait(seconds):
            return
        try:
            if proc is not None and proc.poll() is None:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except OSError:
                    proc.kill()
        except OSError:
            pass
        _app_log("watchdog forced exit")
        os._exit(0)

    threading.Thread(target=_watch, name="ktox-watchdog", daemon=True).start()
    return done


def _app_log(line: str) -> None:
    try:
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(time.strftime("%H:%M:%S") + " app: " + line + "\n")
    except OSError:
        pass


def _stop_process(proc) -> None:
    if proc is None:
        return
    try:
        pgid = os.getpgid(proc.pid)
    except OSError:
        pgid = None
    try:
        if pgid is not None:
            os.killpg(pgid, signal.SIGTERM)
        else:
            proc.terminate()
    except OSError:
        pass
    try:
        proc.wait(timeout=3)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        if pgid is not None:
            os.killpg(pgid, signal.SIGKILL)
        else:
            proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _start_ktox(install: ktox.Install, shim_dir: Path,
                frame_path: Path) -> tuple[subprocess.Popen, object]:
    script = install.root / "ktox_device_root.py"
    if not script.is_file():
        script = install.root / "ktox_device.py"
    env = os.environ.copy()
    paths = [str(shim_dir), str(install.root),
             str(install.root / "ktox_pi")]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env.update({
        "RJ_FRAME_MIRROR": "1",
        "RJ_FRAME_PATH": str(frame_path),
        "RJ_FRAME_FPS": "10",
        "RJ_INPUT_SOCK": str(INPUT_SOCK),
        "RJ_WS_HOST": "127.0.0.1",
        "RJ_WS_PORT": "8765",
        "PYTHONUNBUFFERED": "1",
    })
    for stale in (frame_path, INPUT_SOCK):
        try:
            stale.unlink()
        except OSError:
            pass
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    log = LOG_PATH.open("ab")
    proc = subprocess.Popen(
        [sys.executable, str(script)], cwd=str(install.root), env=env,
        stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    return proc, log


def _log_tail(limit: int = 1200) -> str:
    try:
        text = LOG_PATH.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[-limit:].strip()


def _snapshot(install: ktox.Install | None, output: Path,
              frame_path: Path) -> int:
    frame = None
    try:
        with Image.open(frame_path) as image:
            frame = image.convert("RGB")
    except Exception:
        pass
    canvas = build_canvas(frame, install, "snapshot", 0.0)
    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output)
    print(output)
    return 0


def _run(install: ktox.Install | None, no_start: bool, frame_path: Path,
         input_sock: Path) -> int:
    global INPUT_SOCK
    INPUT_SOCK = input_sock
    try:
        from .input.evdev_source import EvdevKeyboard
        from .ui.canvas import Display
    except Exception as exc:  # pragma: no cover - hardware path
        print(f"ktox-app: cannot load framebuffer/keyboard: {exc}",
              file=sys.stderr)
        return 1
    try:
        display = Display(sim=False)
    except Exception as exc:
        print(f"ktox-app: cannot open framebuffer: {exc}", file=sys.stderr)
        return 1
    keyboard = EvdevKeyboard()
    if not keyboard.available:
        print("ktox-app: Cardputer keyboard not found", file=sys.stderr)
        try:
            display.close()
        except Exception:
            pass
        return 1

    state = "run" if (install is not None or no_start) else "offer"
    job: InstallJob | None = None
    worker: threading.Thread | None = None
    proc = None
    log = None
    started = False
    status = "starting KTOX"
    error = ""
    shim_dir = Path(tempfile.mkdtemp(prefix="ktox-app-"))
    last_mtime = 0
    last_render = 0.0
    last_frame_time = 0.0
    last_esc = 0.0
    exit_at = 0.0
    fps = 0.0
    stop = False
    try:
        while not stop:
            for event in keyboard.poll(0.05):
                if event.ctrl and event.key in ("q", "c"):
                    _app_log(f"exit requested (ctrl+{event.key})")
                    stop = True
                    break
                if state == "offer":
                    if event.key == "esc":
                        stop = True
                    elif event.key:
                        job = InstallJob()
                        try:
                            INSTALL_LOG.unlink()
                        except OSError:
                            pass
                        worker = threading.Thread(
                            target=_install_worker, args=(job,), daemon=True)
                        worker.start()
                        state = "install"
                        error = ""
                elif state == "install":
                    if event.key == "esc" and job is not None:
                        job.cancel()
                elif state == "run":
                    if event.key == "esc":
                        now = time.monotonic()
                        if now - last_esc <= 0.8:
                            _app_log("exit requested (double esc)")
                            stop = True
                            break
                        last_esc = now
                        send_button("KEY1", input_sock)
                    else:
                        last_esc = 0.0
                        button = map_key(event)
                        if button:
                            send_button(button, input_sock)

            if state == "install" and job is not None and job.done:
                if job.result:
                    install = ktox.discover()
                    if install is not None:
                        state = "run"
                        started = False
                        status = "starting KTOX"
                        error = ""
                        exit_at = 0.0
                    else:
                        state = "offer"
                        error = "install finished but KTOX was not found"
                else:
                    state = "offer"
                    error = job.error or (
                        job.lines[-1] if job.lines else "install failed")
                job = None
                worker = None

            now = time.monotonic()
            if state == "offer":
                if now - last_render > 0.2:
                    canvas = build_install_canvas(None, error)
                    try:
                        display.present(SimpleNamespace(image=canvas))
                    except Exception as exc:
                        error = f"display: {exc}"[:60]
                    last_render = now
                continue
            if state == "install" and job is not None:
                if now - last_render > 0.2:
                    canvas = build_install_canvas(job, error)
                    try:
                        display.present(SimpleNamespace(image=canvas))
                    except Exception as exc:
                        error = f"display: {exc}"[:60]
                    last_render = now
                continue

            if not started and not no_start:
                if install is None:
                    state = "offer"
                    error = "KTOX is not installed"
                    continue
                write_shims(shim_dir, install.root)
                proc, log = _start_ktox(install, shim_dir, frame_path)
                started = True
            if proc is not None and proc.poll() is not None:
                status = f"KTOX exited {proc.returncode}"
                error = _log_tail(120).splitlines()[-1] if _log_tail() else ""
                if exit_at == 0.0:
                    exit_at = time.monotonic() + 2.0
                    _app_log(f"KTOX process exited {proc.returncode}")
                if time.monotonic() >= exit_at:
                    _app_log("auto-exit after KTOX exit")
                    stop = True
            frame = None
            try:
                stat = frame_path.stat()
                if stat.st_mtime_ns != last_mtime:
                    last_mtime = stat.st_mtime_ns
                    with Image.open(frame_path) as image:
                        frame = image.convert("RGB")
                    now = time.monotonic()
                    if last_frame_time:
                        fps = min(30.0, 1.0 / max(0.001, now - last_frame_time))
                    last_frame_time = now
                    if status.startswith("starting"):
                        status = "running"
            except (OSError, ValueError):
                frame = None
            now = time.monotonic()
            if frame is not None or now - last_render > 0.5:
                canvas = build_canvas(frame, install, status, fps, error)
                try:
                    display.present(SimpleNamespace(image=canvas))
                except Exception as exc:
                    error = f"display: {exc}"[:60]
                last_render = now
        if stop:
            try:
                closing = Image.new("RGB", (WIDTH, HEIGHT), (7, 10, 11))
                cdraw = ImageDraw.Draw(closing)
                cdraw.text((WIDTH // 2, HEIGHT // 2), "Closing KTOX...",
                           font=_font(14), fill=(255, 120, 96), anchor="mm")
                display.present(SimpleNamespace(image=closing))
            except Exception:
                pass
    finally:
        watchdog = _force_exit_later(proc, 8.0) if stop else None
        try:
            if job is not None and not job.done:
                job.cancel()
            _app_log("cleanup")
            _stop_process(proc)
            if log is not None:
                try:
                    log.close()
                except OSError:
                    pass
            try:
                keyboard.close()
            except Exception:
                pass
            try:
                display.close()
            except Exception:
                pass
            shutil.rmtree(shim_dir, ignore_errors=True)
        finally:
            if watchdog is not None:
                watchdog.set()
    return 0


def _reexec_sudo() -> None:
    sudo = shutil.which("sudo")
    if not sudo:
        raise SystemExit("ktox-app: root is required and sudo is not installed")
    pythonpath = os.environ.get("PYTHONPATH", "")
    argv = [sudo, "-n"]
    if pythonpath:
        argv.append("PYTHONPATH=" + pythonpath)
    argv.extend([sys.executable, "-m", "cinder.ktox_app"])
    argv.extend(sys.argv[1:])
    os.execvp(sudo, argv)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=None,
                        help="render one app frame to a PNG and exit")
    parser.add_argument("--frame", type=Path, default=FRAME_PATH,
                        help="KTOX frame path")
    parser.add_argument("--input-sock", type=Path, default=INPUT_SOCK,
                        help="KTOX input socket")
    parser.add_argument("--no-start", action="store_true",
                        help="use an already-running KTOX device loop")
    parser.add_argument("--no-sudo", action="store_true",
                        help="do not re-exec through sudo")
    args = parser.parse_args(argv)
    install = ktox.discover()
    if install is not None and not install.token_file.is_file():
        # A bare git checkout is not a completed KTOX install; offer to install.
        install = None
    if args.snapshot is not None:
        return _snapshot(install, args.snapshot, args.frame)
    if os.geteuid() != 0 and not args.no_sudo:
        _reexec_sudo()
        return 1
    return _run(install, args.no_start, args.frame, args.input_sock)


if __name__ == "__main__":
    raise SystemExit(main())
