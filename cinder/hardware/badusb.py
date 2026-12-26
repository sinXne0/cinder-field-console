"""BadUSB / DuckyScript over the CardputerZero USB-C device port.

The left-side USB switch must be in SLAVE mode and the target cable must be in
the right USB-C port.  CINDER then exposes a boot-keyboard HID gadget at
``/dev/hidg0`` and runs DuckyScript 1.0-style text files against it.

There is no CircuitPython here: CINDER is a CPython/Linux application.  Scripts
are plain text and are interpreted by this module.
"""

from __future__ import annotations

import datetime as dt
import os
import shutil
import subprocess
import time
from pathlib import Path

from ..config import Paths

HID_DEV = Path("/dev/hidg0")
GADGET_DIR = Path("/sys/kernel/config/usb_gadget/cinder_badusb")
USB_MUX = Path("/sys/class/leds/ext_usb_gpio_fun/brightness")
SCRIPT_SUFFIXES = (".duck", ".txt")
CATEGORY_NAMES = {"general": "General", "windows": "Windows", "linux": "Linux",
                  "macos": "macOS", "prank": "Prank"}
REPORT_DESC = bytes((
    0x05, 0x01, 0x09, 0x06, 0xA1, 0x01, 0x05, 0x07,
    0x19, 0xE0, 0x29, 0xE7, 0x15, 0x00, 0x25, 0x01,
    0x75, 0x01, 0x95, 0x08, 0x81, 0x02, 0x95, 0x01,
    0x75, 0x08, 0x81, 0x03, 0x95, 0x05, 0x75, 0x01,
    0x05, 0x08, 0x19, 0x01, 0x29, 0x05, 0x91, 0x02,
    0x95, 0x01, 0x75, 0x03, 0x91, 0x03, 0x95, 0x06,
    0x75, 0x08, 0x15, 0x00, 0x25, 0x65, 0x05, 0x07,
    0x19, 0x00, 0x29, 0x65, 0x81, 0x00, 0xC0,
))

MOD_BITS = {
    "CTRL": 0x01, "CONTROL": 0x01, "RCTRL": 0x10,
    "SHIFT": 0x02, "RSHIFT": 0x20,
    "ALT": 0x04, "RALT": 0x40,
    "GUI": 0x08, "WINDOWS": 0x08, "COMMAND": 0x08, "META": 0x08,
}

SPECIAL_KEYS = {
    "ENTER": 0x28, "RETURN": 0x28,
    "ESC": 0x29, "ESCAPE": 0x29,
    "BACKSPACE": 0x2A, "BKSP": 0x2A,
    "TAB": 0x2B, "SPACE": 0x2C,
    "CAPSLOCK": 0x39, "PRINTSCREEN": 0x46, "SCROLLLOCK": 0x47,
    "PAUSE": 0x48, "INSERT": 0x49, "HOME": 0x4A,
    "PAGEUP": 0x4B, "DELETE": 0x4C, "DEL": 0x4C,
    "END": 0x4D, "PAGEDOWN": 0x4E,
    "RIGHT": 0x4F, "RIGHTARROW": 0x4F,
    "LEFT": 0x50, "LEFTARROW": 0x50,
    "DOWN": 0x51, "DOWNARROW": 0x51,
    "UP": 0x52, "UPARROW": 0x52,
    "APP": 0x65, "MENU": 0x65,
}
for _i in range(1, 13):
    SPECIAL_KEYS[f"F{_i}"] = 0x39 + _i

ASCII_MAP: dict[str, tuple[int, int]] = {
    " ": (0x00, 0x2C), "\t": (0x00, 0x2B), "\n": (0x00, 0x28),
    "-": (0x00, 0x2D), "_": (0x02, 0x2D),
    "=": (0x00, 0x2E), "+": (0x02, 0x2E),
    "[": (0x00, 0x2F), "{": (0x02, 0x2F),
    "]": (0x00, 0x30), "}": (0x02, 0x30),
    "\\": (0x00, 0x31), "|": (0x02, 0x31),
    ";": (0x00, 0x33), ":": (0x02, 0x33),
    "'": (0x00, 0x34), '"': (0x02, 0x34),
    "`": (0x00, 0x35), "~": (0x02, 0x35),
    ",": (0x00, 0x36), "<": (0x02, 0x36),
    ".": (0x00, 0x37), ">": (0x02, 0x37),
    "/": (0x00, 0x38), "?": (0x02, 0x38),
}
for _idx, _ch in enumerate("abcdefghijklmnopqrstuvwxyz"):
    ASCII_MAP[_ch] = (0x00, 0x04 + _idx)
    ASCII_MAP[_ch.upper()] = (0x02, 0x04 + _idx)
for _idx, _ch in enumerate("1234567890"):
    ASCII_MAP[_ch] = (0x00, 0x1E + _idx)
for _idx, _ch in enumerate("!@#$%^&*()"):
    ASCII_MAP[_ch] = (0x02, 0x1E + _idx)


def script_dir(paths: Paths) -> Path:
    return paths.data / "badusb" / "scripts"


def builtin_script_dir(paths: Paths) -> Path:
    return paths.app / "assets" / "badusb"


def script_entries(paths: Paths) -> list[tuple[Path, bool, str]]:
    """Return (path, builtin, category); user scripts override examples."""
    rows: list[tuple[Path, bool, str]] = []
    seen: set[tuple[str, str]] = set()
    for directory, builtin in ((script_dir(paths), False),
                               (builtin_script_dir(paths), True)):
        if not directory.is_dir():
            continue
        try:
            candidates = sorted(directory.rglob("*"))
        except OSError:
            continue
        for path in candidates:
            try:
                if (not path.is_file()
                        or path.suffix.lower() not in SCRIPT_SUFFIXES):
                    continue
                rel = path.relative_to(directory)
            except (OSError, ValueError):
                continue
            category = rel.parts[0] if len(rel.parts) > 1 else "general"
            key = (category, path.name)
            if key in seen:
                continue
            seen.add(key)
            rows.append((path, builtin, category))
    return rows


def script_files(paths: Paths) -> list[tuple[Path, bool]]:
    """Backwards-compatible flat list of (path, builtin)."""
    return [(path, builtin) for path, builtin, _category in script_entries(paths)]


def script_categories(paths: Paths) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for _path, _builtin, category in script_entries(paths):
        counts[category] = counts.get(category, 0) + 1
    preferred = [name for name in ("windows", "linux", "macos", "prank", "general")
                 if name in counts]
    rest = sorted(name for name in counts if name not in preferred)
    return [(name, counts[name]) for name in preferred + rest]


def scripts_in_category(paths: Paths, category: str) -> list[tuple[Path, bool]]:
    return [(path, builtin) for path, builtin, cat in script_entries(paths)
            if cat == category]


def category_label(category: str) -> str:
    return CATEGORY_NAMES.get(category, category.replace("-", " ").title())


def user_script_dir(paths: Paths) -> Path:
    path = script_dir(paths)
    path.mkdir(parents=True, exist_ok=True)
    return path


def copy_examples(paths: Paths) -> int:
    target = user_script_dir(paths)
    builtin = builtin_script_dir(paths)
    copied = 0
    if not builtin.is_dir():
        return 0
    try:
        candidates = list(builtin.rglob("*"))
    except OSError:
        return 0
    for path in candidates:
        try:
            if (not path.is_file()
                    or path.suffix.lower() not in SCRIPT_SUFFIXES):
                continue
            dest = target / path.relative_to(builtin)
        except (OSError, ValueError):
            continue
        if dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
        copied += 1
    return copied


def usb_mode() -> str:
    """EXT-HAT USB mux indicator; not the physical HOST/DEVICE switch."""
    try:
        value = USB_MUX.read_text(encoding="ascii").strip()
    except OSError:
        return "unknown"
    return "ext-enabled" if value == "1" else "ext-off" if value == "0" else "unknown"


def udc_state() -> str:
    try:
        udc = sorted(Path("/sys/class/udc").iterdir())[0]
        return (udc / "state").read_text(encoding="ascii").strip()
    except (OSError, IndexError):
        return "no-udc"


def gadget_active() -> bool:
    return HID_DEV.exists()


def _write(path: Path, value: str) -> None:
    path.write_text(value, encoding="ascii")


def _run(argv: list[str]) -> tuple[int, str]:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=12,
                              errors="replace", check=False)
        return proc.returncode, (proc.stdout + proc.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 126, str(exc)


def teardown_gadget(job=None) -> None:
    if GADGET_DIR.exists():
        try:
            _write(GADGET_DIR / "UDC", "")
        except OSError:
            pass
        for root, dirs, files in os.walk(GADGET_DIR, topdown=False,
                                         followlinks=False):
            root_path = Path(root)
            for name in files:
                try:
                    (root_path / name).unlink()
                except OSError:
                    pass
            for name in dirs:
                child = root_path / name
                try:
                    if child.is_symlink():
                        child.unlink()
                    else:
                        child.rmdir()
                except OSError:
                    pass
        try:
            GADGET_DIR.rmdir()
        except OSError:
            pass
    if job:
        job.log("+ HID gadget disabled")


def ensure_gadget(job) -> None:
    """Create a boot-keyboard HID gadget and bind the UDC."""
    if HID_DEV.exists():
        job.log("+ HID gadget already active")
        return
    if os.geteuid() != 0:
        raise RuntimeError("BadUSB requires root (run CINDER as the service)")
    job.log(f"# UDC state: {udc_state()}")
    rc, text = _run(["modprobe", "libcomposite"])
    if rc != 0:
        raise RuntimeError(f"libcomposite: {text}")
    rc, text = _run(["modprobe", "usb_f_hid"])
    if rc != 0:
        raise RuntimeError(f"usb_f_hid: {text}")
    teardown_gadget()
    GADGET_DIR.mkdir(parents=True, exist_ok=True)
    for directory in (GADGET_DIR / "strings" / "0x409",
                      GADGET_DIR / "configs" / "c.1" / "strings" / "0x409",
                      GADGET_DIR / "functions" / "hid.usb0"):
        directory.mkdir(parents=True, exist_ok=True)
    _write(GADGET_DIR / "idVendor", "0x1d6b")
    _write(GADGET_DIR / "idProduct", "0x0104")
    _write(GADGET_DIR / "bcdDevice", "0x0100")
    _write(GADGET_DIR / "bcdUSB", "0x0200")
    _write(GADGET_DIR / "strings" / "0x409" / "serialnumber", "CINDER-BADUSB")
    _write(GADGET_DIR / "strings" / "0x409" / "manufacturer", "CINDER")
    _write(GADGET_DIR / "strings" / "0x409" / "product", "CINDER HID Keyboard")
    _write(GADGET_DIR / "configs" / "c.1" / "strings" / "0x409" / "configuration",
           "CINDER HID")
    _write(GADGET_DIR / "configs" / "c.1" / "MaxPower", "250")
    func = GADGET_DIR / "functions" / "hid.usb0"
    _write(func / "protocol", "1")
    _write(func / "subclass", "1")
    _write(func / "report_length", "8")
    (func / "report_desc").write_bytes(REPORT_DESC)
    link = GADGET_DIR / "configs" / "c.1" / "hid.usb0"
    if not link.exists():
        os.symlink(func, link)
    try:
        udc = sorted(Path("/sys/class/udc").iterdir())[0].name
    except (OSError, IndexError):
        raise RuntimeError(
            "no USB device controller; is the switch in SLAVE mode?") from None
    try:
        _write(GADGET_DIR / "UDC", udc)
    except OSError as exc:
        teardown_gadget()
        raise RuntimeError(
            "could not bind USB device controller; move the left switch "
            "up/top (DEVICE/SLAVE), use the right USB-C port and a data cable"
        ) from exc
    for _ in range(50):
        if HID_DEV.exists():
            try:
                HID_DEV.chmod(0o666)
            except OSError:
                pass
            job.log(f"+ HID keyboard at {HID_DEV} (UDC {udc})")
            return
        time.sleep(0.1)
    teardown_gadget()
    raise RuntimeError(
        "HID device did not appear; move the left switch up/top "
        "(DEVICE/SLAVE) and use a data cable in the right USB-C port"
    )


class HidWriter:
    def __init__(self, dry_run: bool = False):
        self.fd: int | None = None
        if not dry_run:
            self.fd = os.open(str(HID_DEV), os.O_RDWR)

    def close(self) -> None:
        if self.fd is not None:
            try:
                os.write(self.fd, b"\x00" * 8)
            except OSError:
                pass
            os.close(self.fd)
            self.fd = None

    def tap(self, mod: int, keycode: int, hold_s: float = 0.005) -> None:
        if self.fd is None:
            return
        os.write(self.fd, bytes((mod, 0, keycode, 0, 0, 0, 0, 0)))
        time.sleep(hold_s)
        os.write(self.fd, b"\x00" * 8)
        time.sleep(0.003)

    def type_string(self, text: str, char_delay_ms: int = 0) -> None:
        for ch in text:
            pair = ASCII_MAP.get(ch)
            if pair is None:
                continue
            self.tap(pair[0], pair[1])
            if char_delay_ms > 0:
                time.sleep(char_delay_ms / 1000.0)


def parse_combo(tokens: list[str]) -> tuple[int, int] | None:
    mod = 0
    key = 0
    for token in tokens:
        up = token.upper()
        if up in MOD_BITS:
            mod |= MOD_BITS[up]
        elif up in SPECIAL_KEYS:
            key = SPECIAL_KEYS[up]
        elif len(token) == 1 and token.lower() in ASCII_MAP:
            key = ASCII_MAP[token.lower()][1]
        else:
            return None
    return (mod, key)


def _sleep(job, seconds: float) -> None:
    end = time.monotonic() + max(0.0, seconds)
    while time.monotonic() < end and not job.cancel_event.is_set():
        time.sleep(min(0.05, end - time.monotonic()))


class _TeeJob:
    """Mirror a job's log into the loot transcript."""

    def __init__(self, job, handle):
        self.job = job
        self.handle = handle
        self.cancel_event = job.cancel_event

    def log(self, line) -> None:
        self.job.log(line)
        try:
            self.handle.write(str(line) + "\n")
            self.handle.flush()
        except (OSError, ValueError):
            pass

    def progress(self, *args, **kwargs) -> None:
        self.job.progress(*args, **kwargs)


def run_script(path: Path, paths: Paths, job, dry_run: bool = False) -> int:
    """Execute a DuckyScript file and save its transcript under loot/ducky."""
    loot = paths.data / "loot" / "ducky"
    loot.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    transcript = loot / f"{stamp}-{path.stem}.log"
    suffix = 1
    while transcript.exists():
        suffix += 1
        transcript = loot / f"{stamp}-{path.stem}-{suffix}.log"
    handle = open(transcript, "w", encoding="utf-8")  # noqa: SIM115 - closed in finally
    try:
        os.chmod(transcript, 0o600)
    except OSError:
        pass
    job = _TeeJob(job, handle)
    job.log(f"# BadUSB {path.name}")
    job.log(f"# transcript {transcript}")
    job.log("# CircuitPython is not used; this is the CINDER DuckyScript interpreter.")
    result = 2
    hid = None
    try:
        if not dry_run:
            ensure_gadget(job)
            hid = HidWriter()
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        default_delay_ms = 0
        previous: str | None = None

        def execute(raw: str, lineno: int) -> None:
            nonlocal default_delay_ms
            stripped = raw.strip()
            if not stripped or stripped.upper() == "REM" or stripped.upper().startswith(("REM ", "REM\t")):
                return
            if stripped.startswith("#"):
                return
            parts = stripped.split(" ", 1)
            command = parts[0].upper()
            rest = parts[1] if len(parts) > 1 else ""
            if command in ("DEFAULT_DELAY", "DEFAULTDELAY"):
                default_delay_ms = max(0, int(rest.strip() or "0"))
                job.log(f"  L{lineno:02d}: DEFAULT_DELAY {default_delay_ms}ms")
            elif command == "DELAY":
                delay = max(0, int(rest.strip() or "0"))
                job.log(f"  L{lineno:02d}: DELAY {delay}ms")
                if not dry_run:
                    _sleep(job, delay / 1000.0)
            elif command in ("STRING", "STRINGLN"):
                preview = rest if len(rest) <= 36 else rest[:33] + "..."
                job.log(f"  L{lineno:02d}: {command} {preview!r}")
                if hid is not None:
                    hid.type_string(rest)
                    if command == "STRINGLN":
                        hid.tap(0, SPECIAL_KEYS["ENTER"])
            else:
                tokens = stripped.split()
                combo = parse_combo(tokens)
                if combo is None:
                    job.log(f"!L{lineno:02d}: unknown command {stripped!r}")
                else:
                    job.log(f"  L{lineno:02d}: KEY {'+'.join(tokens)}")
                    if hid is not None:
                        hid.tap(combo[0], combo[1])
            if default_delay_ms and not dry_run:
                _sleep(job, default_delay_ms / 1000.0)

        for index, line in enumerate(lines, start=1):
            if job.cancel_event.is_set():
                job.log("!cancelled")
                result = 130
                return result
            stripped = line.strip()
            if stripped.upper().startswith("REPEAT ") and previous is not None:
                try:
                    count = max(1, min(10000, int(stripped.split()[1])))
                except (IndexError, ValueError):
                    count = 1
                for _ in range(count):
                    if job.cancel_event.is_set():
                        job.log("!cancelled")
                        result = 130
                        return result
                    execute(previous, index)
            else:
                execute(line, index)
                if stripped and not stripped.upper().startswith(
                        ("REM", "DELAY", "DEFAULT", "#", "REPEAT")):
                    previous = line
        job.progress(1.0, "payload finished")
        job.log("+ DuckyScript finished")
        result = 0
        return result
    except Exception as exc:
        job.log(f"!BadUSB: {exc}")
        result = 2
        return result
    finally:
        if hid is not None:
            hid.close()
        job.log(f"# result {result}")
        handle.close()
