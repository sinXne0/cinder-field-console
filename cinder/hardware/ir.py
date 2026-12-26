"""Infrared receive / send.

The CardputerZero exposes two LIRC nodes: ``/dev/lirc0`` is the
``gpio-ir-tx`` transmitter and ``/dev/lirc1`` is the receiver.  The
transmitter accepts raw pulse/space timings directly, so CINDER can send a
universal-remote key without lircd or a per-remote lircd.conf.  The legacy
``irsend`` path is kept as a fallback when direct raw sending is unavailable.

The bundled database is generated from irdb and contains NEC/NECx, Sony SIRC,
RC5 and JVC television remotes.  Raw receive still uses ``mode2`` passively.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import struct
import time
from pathlib import Path

from .capability import run, tool

LIRC_CONF = Path("/etc/lirc/lircd.conf")
LIRC_CONF_D = Path("/etc/lirc/lircd.conf.d")
DB_PATH = Path(__file__).resolve().parent.parent / "data" / "ir_remotes.json"

# linux/lirc.h
LIRC_MODE_PULSE = 0x00000002
LIRC_GET_FEATURES = 0x80046900
LIRC_SET_SEND_MODE = 0x40046911
LIRC_SET_SEND_CARRIER = 0x40046913
LIRC_SET_SEND_DUTY_CYCLE = 0x40046915

NEC_LEADER = (9000, 4500)
NEC_BIT = (560, 560)
NEC_ONE = (560, 1690)
SONY_LEADER = (2400, 600)
SONY_BIT = 600
JVC_LEADER = (8400, 4200)
JVC_BIT = (525, 525)
JVC_ONE = (525, 1575)
RC5_HALF = 889


# ---------------------------------------------------------------------------
# database


_DB_CACHE: dict | None = None
_DB_MTIME: object = None
_USER_DB: Path | None = None


def configure(paths) -> None:
    """Point imports at the running installation's data directory.

    The library is kept outside the package so an OTA update never replaces
    operator-imported remotes.
    """
    global _USER_DB, _DB_CACHE, _DB_MTIME
    _USER_DB = Path(paths.data) / "ir-library.json"
    _DB_CACHE = None
    _DB_MTIME = None


def user_db_path() -> Path:
    if _USER_DB is not None:
        return _USER_DB
    root = os.environ.get("CINDER_DATA")
    if root:
        return Path(root) / "ir-library.json"
    if Path("/var/lib/cinder").is_dir():
        return Path("/var/lib/cinder/ir-library.json")
    return Path.home() / ".config" / "cinder" / "ir-library.json"


def load_database() -> dict:
    global _DB_CACHE, _DB_MTIME
    user_path = user_db_path()
    try:
        builtin_mtime = DB_PATH.stat().st_mtime
    except OSError:
        builtin_mtime = None
    try:
        user_mtime = user_path.stat().st_mtime
    except OSError:
        user_mtime = None
    stamp = (builtin_mtime, user_mtime)
    if _DB_CACHE is not None and stamp == _DB_MTIME:
        return _DB_CACHE
    try:
        data = json.loads(DB_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {"brands": {}}
    brands = data.get("brands") if isinstance(data, dict) else None
    if not isinstance(brands, dict):
        brands = {}
    merged = dict(brands)
    try:
        user = json.loads(user_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        user = {}
    extra = user.get("brands") if isinstance(user, dict) else None
    if isinstance(extra, dict):
        for name, entry in extra.items():
            if isinstance(entry, dict):
                merged[str(name)] = entry
    _DB_CACHE = {"source": data.get("source", ""), "brands": merged}
    _DB_MTIME = stamp
    return _DB_CACHE


def brands() -> list[str]:
    return sorted(load_database()["brands"], key=lambda name: name.lower())


def remote(brand: str) -> dict | None:
    table = load_database()["brands"]
    for name, entry in table.items():
        if name.lower() == brand.lower():
            return entry
    return None


def functions(brand: str) -> dict[str, object]:
    entry = remote(brand)
    if not entry:
        return {}
    value = entry.get("functions")
    return value if isinstance(value, dict) else {}


def pretty_key(key: str) -> str:
    names = {
        "power": "Power", "vol_up": "Vol +", "vol_down": "Vol -",
        "ch_up": "Ch +", "ch_down": "Ch -", "mute": "Mute",
        "input": "Input", "menu": "Menu", "up": "Up", "down": "Down",
        "left": "Left", "right": "Right", "ok": "OK", "back": "Back",
        "exit": "Exit", "guide": "Guide", "info": "Info", "home": "Home",
        "play": "Play", "pause": "Pause", "stop": "Stop",
        "rewind": "Rewind", "forward": "Forward",
    }
    return names.get(key, key.upper() if len(key) == 1 else key.title())


def remote_summary(brand: str) -> str:
    entry = remote(brand)
    if not entry:
        return "no remote"
    funcs = functions(brand)
    protocol = str(entry.get("protocol") or "")
    if not protocol:
        kinds = {str(value.get("protocol", ""))
                 for value in funcs.values() if isinstance(value, dict)}
        protocol = kinds.pop() if len(kinds) == 1 else (
            "mixed" if kinds else "?")
    if entry.get("device_id") is None:
        return f"{protocol} · {len(funcs)} signals"
    return (f"{protocol} {entry.get('device_id', '?')}/"
            f"{entry.get('subdevice', '-')} · {len(funcs)} keys")


# ---------------------------------------------------------------------------
# raw protocol encoders


def _bits(value: int, count: int) -> list[int]:
    return [(value >> index) & 1 for index in range(count)]


def encode_nec(device: int, subdevice: int, function: int,
               extended: bool = False) -> list[int]:
    device &= 0xFF
    function &= 0xFF
    if extended and subdevice is not None and subdevice >= 0:
        subdevice &= 0xFF
        payload = [device, subdevice, function, (~function) & 0xFF]
    else:
        payload = [device, (~device) & 0xFF, function, (~function) & 0xFF]
    frame = list(NEC_LEADER)
    for byte in payload:
        for bit in _bits(byte, 8):
            mark, space = NEC_ONE if bit else NEC_BIT
            frame += [mark, space]
    frame.append(560)
    return frame


def encode_sony(protocol: str, device: int, subdevice: int,
                function: int) -> list[int]:
    command = function & 0x7F
    device &= 0xFF
    frame = list(SONY_LEADER)
    bits = _bits(command, 7)
    if protocol == "Sony12":
        bits += _bits(device, 5)
    elif protocol == "Sony15":
        bits += _bits(device, 8)
    else:  # Sony20: 7 command + 5 device + 8 subdevice
        bits += _bits(device, 5)
        bits += _bits(max(0, subdevice) & 0xFF, 8)
    for bit in bits:
        frame += [SONY_BIT, 1200 if bit else SONY_BIT]
    frame.append(SONY_BIT)
    return frame


def _manchester(bits: list[int], half: int) -> list[int]:
    """Manchester-code RC5 bits the same way as the Linux kernel encoder.

    The leader pulse covers the first start bit; ``bits[1:]`` are the 13
    remaining bits.  A logical 1 is space+mark and a 0 is mark+space, with
    adjacent equal halves merged into 1778 us runs.
    """
    events: list[list[int]] = [[1, half]]
    for bit in bits[1:]:
        need = 0 if bit else 1
        if events[-1][0] == need:
            events[-1][1] += half
        else:
            events.append([need, half])
        events.append([1 - need, half])
    if events[-1][0] == 0:
        events.append([1, half])
    return [duration for _, duration in events]


def encode_rc5(device: int, function: int, toggle: int = 0) -> list[int]:
    device &= 0x1F
    function &= 0x3F
    bits = [1, 1, toggle & 1]
    bits += _bits(device, 5)[::-1]
    bits += _bits(function, 6)[::-1]
    return _manchester(bits, RC5_HALF)


def encode_jvc(device: int, function: int) -> list[int]:
    device &= 0xFF
    function &= 0xFF
    frame = list(JVC_LEADER)
    for byte in (device, function):
        for bit in _bits(byte, 8):
            mark, space = JVC_ONE if bit else JVC_BIT
            frame += [mark, space]
    frame.append(JVC_BIT[0])
    return frame


def _encode_fields(protocol: str, device: int, subdevice: int,
                   function: int) -> tuple[list[int], int, str]:
    if protocol in ("NEC", "NEC1", "NEC2"):
        return encode_nec(device, subdevice, function, False), 38000, protocol
    if protocol in ("NECx1", "NECx2", "NECext"):
        return encode_nec(device, subdevice, function, True), 38000, protocol
    if protocol in ("Sony12", "Sony15", "Sony20"):
        return (encode_sony(protocol, device, subdevice, function), 40000,
                protocol)
    if protocol == "RC5":
        return encode_rc5(device, function), 36000, protocol
    if protocol == "JVC":
        return encode_jvc(device, function), 38000, protocol
    raise ValueError(f"unsupported IR protocol: {protocol}")


def encode_signal(signal: dict) -> tuple[list[int], int, str]:
    """Encode one imported signal, either parsed fields or raw timings."""
    kind = str(signal.get("type", "parsed")).lower()
    if kind == "raw" or str(signal.get("protocol", "")).upper() == "RAW":
        raw = [int(value) for value in signal.get("raw") or []]
        if not raw or len(raw) % 2 == 0:
            raise ValueError("raw IR signal must have an odd edge count")
        if any(value <= 0 or value > 0x7FFFFFFF for value in raw):
            raise ValueError("invalid raw IR duration")
        carrier = int(signal.get("frequency") or 38000)
        return raw, carrier, "RAW"
    protocol = str(signal.get("protocol") or "")
    return _encode_fields(protocol, int(signal.get("device_id") or 0),
                          int(signal.get("subdevice") or -1),
                          int(signal.get("function") or 0))


def encode(entry: dict, key: str) -> tuple[list[int], int, str]:
    funcs = entry.get("functions") or {}
    if key not in funcs:
        raise KeyError(key)
    value = funcs[key]
    if isinstance(value, dict):
        return encode_signal(value)
    return _encode_fields(str(entry.get("protocol") or ""),
                          int(entry.get("device_id") or 0),
                          int(entry.get("subdevice") or -1), int(value))


def key_detail(brand: str, key: str) -> str:
    funcs = functions(brand)
    value = funcs.get(key)
    if isinstance(value, dict):
        if str(value.get("type", "")).lower() == "raw":
            return f"raw {len(value.get('raw') or [])} edges"
        return (f"{value.get('protocol', '?')} "
                f"0x{int(value.get('function') or 0):02X}")
    return f"code {value}"


# ---------------------------------------------------------------------------
# neutral .ir library import / export


def _hex_bytes(value: str) -> list[int]:
    out = []
    for token in str(value).replace(",", " ").split():
        try:
            out.append(int(token, 16))
        except ValueError:
            try:
                out.append(int(token, 0))
            except ValueError:
                return []
    return out


def _raw_data(value: str) -> list[int]:
    out = []
    for token in str(value).replace(",", " ").split():
        try:
            out.append(int(token))
        except ValueError:
            try:
                out.append(int(token, 0))
            except ValueError:
                return []
    return out


def _protocol_name(value: str) -> str:
    key = re.sub(r"[^a-z0-9]", "", str(value or "").lower())
    names = {
        "nec": "NEC", "nec1": "NEC", "nec2": "NEC",
        "necext": "NECx1", "necx": "NECx1", "necx1": "NECx1",
        "necx2": "NECx2",
        "sony": "Sony12", "sirc": "Sony12", "sirc12": "Sony12",
        "sony12": "Sony12", "sirc15": "Sony15", "sony15": "Sony15",
        "sirc20": "Sony20", "sony20": "Sony20",
        "rc5": "RC5", "jvc": "JVC",
    }
    return names.get(key, "")


def _bytes_text(values: list[int], count: int = 4) -> str:
    row = [int(value) & 0xFF for value in values[:count]]
    row += [0] * (count - len(row))
    return " ".join(f"{value:02X}" for value in row)


def normalize_signal(fields: dict) -> dict | None:
    """Turn one .ir signal block into a Cinder sendable signal."""
    kind = str(fields.get("type", "")).strip().lower()
    if kind == "raw":
        raw = _raw_data(fields.get("data", ""))
        if not raw or len(raw) % 2 == 0:
            return None
        if any(value <= 0 or value > 0x7FFFFFFF for value in raw):
            return None
        try:
            frequency = int(float(fields.get("frequency", 38000)))
            duty = float(fields.get("duty_cycle", 0.33))
        except (TypeError, ValueError):
            frequency, duty = 38000, 0.33
        return {"type": "raw", "protocol": "RAW", "frequency": frequency,
                "duty_cycle": duty, "raw": raw}
    if kind != "parsed":
        return None
    protocol = _protocol_name(fields.get("protocol", ""))
    if not protocol:
        return None
    address = _hex_bytes(fields.get("address", ""))
    command = _hex_bytes(fields.get("command", ""))
    if not address or not command:
        return None
    subdevice = -1
    if protocol in ("NECx1", "NECx2", "Sony20") and len(address) > 1:
        subdevice = address[1]
    return {
        "type": "parsed",
        "protocol": protocol,
        "device_id": address[0],
        "subdevice": subdevice,
        "function": command[0],
    }


def parse_ir_text(text: str) -> tuple[list[tuple[str, dict]], list[str]]:
    """Parse a neutral ``.ir`` library into (name, signal) pairs."""
    signals: list[tuple[str, dict]] = []
    skipped: list[str] = []
    block: dict = {}

    def finish() -> None:
        if not block:
            return
        name = str(block.get("name", "")).strip()
        signal = normalize_signal(block)
        if name and signal:
            signals.append((name, signal))
        elif name:
            skipped.append(name)
        block.clear()

    for raw in str(text).splitlines():
        line = raw.strip()
        if not line:
            finish()
            continue
        content = line[1:].strip() if line.startswith("#") else line
        if not content:
            finish()
            continue
        if ":" not in content:
            if ("data" in block and block.get("type", "").lower() == "raw"
                    and content.replace(" ", "").isdigit()):
                block["data"] = block.get("data", "") + " " + content
            continue
        key, value = content.split(":", 1)
        key, value = key.strip().lower(), value.strip()
        if key in ("filetype", "version"):
            continue
        if key == "name":
            finish()
        if key == "data" and "data" in block:
            block["data"] += " " + value
        else:
            block[key] = value
    finish()
    return signals, skipped


def _slug(value: str) -> str:
    text = re.sub(r"[^A-Za-z0-9 _.+()-]+", "", str(value or "")).strip()
    return (text or "imported")[:48]


def user_brands() -> list[str]:
    return sorted(_user_database()["brands"], key=lambda name: str(name).lower())


def _user_database() -> dict:
    path = user_db_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    brands = data.get("brands") if isinstance(data, dict) else None
    return {"source": "IR library imports",
            "brands": brands if isinstance(brands, dict) else {}}


def _save_user_database(data: dict) -> None:
    path = user_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)
    global _DB_CACHE, _DB_MTIME
    _DB_CACHE = None
    _DB_MTIME = None


def import_library(text: str, name: str = "") -> tuple[bool, str]:
    """Merge a ``.ir`` library into the operator's user database."""
    signals, skipped = parse_ir_text(text)
    if not signals:
        return False, "no supported signals in this .ir file"
    brand = _slug(name or "imported")
    database = _user_database()
    replaced = any(existing.lower() == brand.lower()
                   for existing in load_database()["brands"])
    protocols = {signal.get("protocol", "") for _key, signal in signals}
    database["brands"][brand] = {
        "source": "IR library (.ir)",
        "protocol": protocols.pop() if len(protocols) == 1 else "mixed",
        "functions": {key: signal for key, signal in signals},
    }
    _save_user_database(database)
    message = (f"{'replaced' if replaced else 'imported'} {brand}: "
               f"{len(signals)} signals")
    if skipped:
        message += f", {len(skipped)} unsupported"
    return True, message


def import_file(paths, path, name: str = "") -> tuple[bool, str]:
    try:
        source = Path(path).expanduser()
        if source.stat().st_size > 8 * 1024 * 1024:
            return False, "IR library is too large"
        text = source.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return False, str(exc)
    label = name or Path(path).stem
    return import_library(text, label)


def export_library(brand: str) -> tuple[str, str]:
    """Render one remote (including imports) as a neutral ``.ir`` library."""
    entry = remote(brand)
    if not entry:
        return "", f"unknown remote: {brand}"
    funcs = functions(brand)
    if not funcs:
        return "", f"{brand} has no signals"
    lines = ["Filetype: IR signals file", "Version: 1", "#"]
    for key in sorted(funcs):
        value = funcs[key]
        lines.append(f"name: {key}")
        if isinstance(value, dict):
            if str(value.get("type", "")).lower() == "raw":
                raw = " ".join(str(int(v)) for v in value.get("raw") or [])
                lines += [
                    "type: raw",
                    f"frequency: {int(value.get('frequency') or 38000)}",
                    f"duty_cycle: {float(value.get('duty_cycle') or 0.33):.6f}",
                    f"data: {raw}",
                ]
            else:
                protocol = str(value.get("protocol") or "NEC")
                label = "NECext" if protocol in ("NECx1", "NECx2") else protocol
                device = int(value.get("device_id") or 0)
                subdevice = int(value.get("subdevice") or -1)
                address = [device]
                if label in ("NECext", "Sony20"):
                    address.append(subdevice if subdevice >= 0 else 0)
                lines += [
                    "type: parsed",
                    f"protocol: {label}",
                    f"address: {_bytes_text(address, 2 if len(address) > 1 else 4)}",
                    f"command: {_bytes_text([int(value.get('function') or 0)])}",
                ]
        else:
            protocol = str(entry.get("protocol") or "NEC")
            lines += [
                "type: parsed",
                f"protocol: {protocol}",
                f"address: {_bytes_text([int(entry.get('device_id') or 0)], 4)}",
                f"command: {_bytes_text([int(value)])}",
            ]
        lines.append("#")
    return "\n".join(lines) + "\n", brand


def save_export(paths, brand: str) -> tuple[bool, str]:
    text, message = export_library(brand)
    if not text:
        return False, message
    root = Path(paths.data) / "loot" / "ir"
    root.mkdir(parents=True, exist_ok=True)
    path = root / (_slug(brand) + ".ir")
    try:
        path.write_text(text, encoding="utf-8")
        path.chmod(0o600)
    except OSError as exc:
        return False, str(exc)
    return True, str(path)


# ---------------------------------------------------------------------------
# direct gpio-ir-tx send


def devices() -> list[str]:
    return sorted(str(p) for p in Path("/dev").glob("lirc*"))


def _transmitter() -> str | None:
    for dev in devices():
        real = Path(os.path.realpath(Path("/sys/class/lirc") / Path(dev).name))
        text = str(real).lower()
        if "transmitter" in text or "ir-tx" in text:
            return dev
    return "/dev/lirc0" if Path("/dev/lirc0").exists() else None


def receivers() -> list[str]:
    """Return only RX-capable LIRC nodes.

    ``lirc0`` is the GPIO IR transmitter, so ``mode2`` on it fails with
    EINVAL.  The receiver is normally ``lirc1``.
    """
    found: list[str] = []
    for dev in devices():
        real = Path(os.path.realpath(Path("/sys/class/lirc") / Path(dev).name))
        text = str(real).lower()
        if "transmitter" in text or "ir-tx" in text:
            continue
        if "receiver" in text or (real.parent / "protocols").exists():
            found.append(dev)
    return found


def _ioctl_u32(fd: int, request: int, value: int) -> None:
    fcntl.ioctl(fd, request, struct.pack("I", value))


def raw_send_supported() -> tuple[bool, str]:
    dev = _transmitter()
    if dev is None:
        return False, "no IR transmitter"
    try:
        fd = os.open(dev, os.O_RDWR)
    except OSError as exc:
        return False, f"{dev}: {exc.strerror or exc}"
    try:
        features = bytearray(4)
        fcntl.ioctl(fd, LIRC_GET_FEATURES, features, True)
        mask = struct.unpack("I", features)[0]
        if not (mask & LIRC_MODE_PULSE):
            return False, "transmitter has no pulse mode"
    except OSError as exc:
        return False, f"{dev}: {exc.strerror or exc}"
    finally:
        os.close(fd)
    return True, f"raw pulse via {dev}"


def send_raw(durations: list[int], carrier: int = 38000) -> None:
    """Send alternating mark/space microseconds, ending on a mark."""
    if not durations or len(durations) % 2 == 0:
        raise ValueError("raw IR frame must contain an odd number of durations")
    if any(value <= 0 or value > 0x7FFFFFFF for value in durations):
        raise ValueError("invalid raw IR duration")
    dev = _transmitter()
    if dev is None:
        raise OSError("no IR transmitter")
    fd = os.open(dev, os.O_RDWR)
    try:
        _ioctl_u32(fd, LIRC_SET_SEND_MODE, LIRC_MODE_PULSE)
        _ioctl_u32(fd, LIRC_SET_SEND_CARRIER, int(carrier))
        try:
            _ioctl_u32(fd, LIRC_SET_SEND_DUTY_CYCLE, 50)
        except OSError:
            pass
        data = struct.pack("%dI" % len(durations), *durations)
        written = os.write(fd, data)
        if written != len(data):
            raise OSError(f"short IR write ({written}/{len(data)})")
    finally:
        os.close(fd)


def can_send() -> tuple[bool, str]:
    ok, why = raw_send_supported()
    if ok:
        return True, why
    if tool("irsend") is None:
        return False, why
    if not devices():
        return False, "no /dev/lirc* device"
    if not LIRC_CONF.exists() and not any(LIRC_CONF_D.glob("*.conf")):
        return False, "no lircd remote database"
    if not remotes():
        return False, "lircd has no loaded remotes"
    return True, "lircd remotes"


def remote_send(brand: str, key: str, job=None) -> int:
    entry = remote(brand)
    if entry is None:
        if job:
            job.log(f"!unknown IR remote: {brand}")
        return 1
    try:
        frame, carrier, protocol = encode(entry, key)
    except (KeyError, ValueError) as exc:
        if job:
            job.log(f"!IR encode failed: {exc}")
        return 1
    if job:
        job.log(f"$ {brand} / {key}  {protocol}  {carrier} Hz  "
                f"{len(frame)} edges")
    try:
        send_raw(frame, carrier)
    except (OSError, ValueError) as exc:
        if job:
            job.log(f"!IR send failed: {exc}")
        return 1
    if job:
        job.log("+ sent")
    return 0


# ---------------------------------------------------------------------------
# legacy lircd helpers


def remotes() -> list[str]:
    if tool("irsend") is None:
        return []
    rc, out, _ = run(["irsend", "LIST", "", ""], timeout=3)
    if rc != 0:
        return []
    rows = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "0000000000000000":
            continue
        if len(parts) >= 2:
            rows.append(parts[1])
    return sorted(set(rows))


def can_receive() -> tuple[bool, str]:
    if tool("mode2") is None:
        return False, "mode2 missing"
    if not devices():
        return False, "no /dev/lirc* device"
    if not receivers():
        return False, "no IR receiver node"
    return True, "ready"


def receive(seconds: int = 8, job=None) -> int:
    from ..jobs import stream_command
    if not can_receive()[0]:
        if job:
            job.log("!receiver unavailable: " + can_receive()[1])
        return 1
    dev = receivers()[0]
    # The stock lirc_options.conf selects the devinput driver, which expects an
    # input event node and fails on a raw /dev/lirc* node.  "default" is the
    # lirc_dev driver and reads raw pulse/space data from the receiver.
    return stream_command(
        job,
        ["timeout", str(seconds), "mode2", "-H", "default", "-d", dev],
        timeout=seconds + 3,
    )


def send(remote_name: str, key: str, job=None) -> int:
    from ..jobs import stream_command
    ok, why = can_send()
    if not ok:
        if job:
            job.log("!sender unavailable: " + why)
        return 1
    if raw_send_supported()[0] and remote(remote_name) is not None:
        return remote_send(remote_name, key, job)
    return stream_command(job, ["irsend", "SEND_ONCE", remote_name, key],
                          timeout=6)


# ---------------------------------------------------------------------------
# raw waveform capture / replay


def captures_dir(paths) -> Path:
    root = Path(paths.data) / "loot" / "ir" / "captures"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root


def parse_mode2(text: str) -> list[tuple[int, float]]:
    durations: list[tuple[int, float]] = []
    for line in str(text or "").splitlines():
        parts = line.strip().split()
        if len(parts) < 2 or parts[0] not in ("pulse", "space"):
            continue
        try:
            value = float(parts[1])
        except ValueError:
            continue
        if value <= 0:
            continue
        level = 1 if parts[0] == "pulse" else 0
        if durations and durations[-1][0] == level:
            durations[-1] = (level, durations[-1][1] + value)
        else:
            durations.append((level, value))
    return durations


def raw_for_send(durations) -> list[int]:
    events: list[tuple[int, float]] = []
    for level, duration in durations or []:
        level = 1 if int(level) else 0
        value = float(duration)
        if value <= 0:
            continue
        if events and events[-1][0] == level:
            events[-1] = (level, events[-1][1] + value)
        else:
            events.append((level, value))
    while events and events[0][0] == 0:
        events.pop(0)
    while events and events[-1][0] == 0:
        events.pop()
    return [max(1, int(round(value))) for _level, value in events]


def save_capture(paths, durations, carrier: int = 38000,
                 label: str = "", source: str = "lirc") -> Path:
    durations = [(int(level), float(duration)) for level, duration in durations
                 if float(duration) > 0]
    if not durations:
        raise ValueError("no IR timings captured")
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    target = captures_dir(paths) / f"ir-{stamp}.json"
    counter = 2
    while target.exists():
        target = captures_dir(paths) / f"ir-{stamp}-{counter}.json"
        counter += 1
    payload = {
        "name": label or target.stem,
        "label": label,
        "source": source,
        "carrier": int(carrier),
        "created": time.time(),
        "durations_us": [[level, round(duration, 2)]
                         for level, duration in durations],
    }
    target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return target


def load_capture(path) -> dict:
    path = Path(path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("IR capture is not a JSON object")
    durations = [(int(row[0]), float(row[1]))
                 for row in raw.get("durations_us", [])
                 if isinstance(row, (list, tuple)) and len(row) == 2]
    return {
        "path": path,
        "name": str(raw.get("name") or path.stem),
        "label": str(raw.get("label") or ""),
        "source": str(raw.get("source") or "lirc"),
        "carrier": int(raw.get("carrier") or 38000),
        "created": float(raw.get("created") or 0.0),
        "durations_us": durations,
    }


def list_captures(paths) -> list[dict]:
    rows = []
    try:
        files = sorted(captures_dir(paths).glob("ir-*.json"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    for path in files:
        try:
            rows.append(load_capture(path))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return rows


def delete_capture(path) -> bool:
    try:
        Path(path).unlink()
        return True
    except OSError:
        return False


def capture_raw(paths, seconds: int = 6, carrier: int = 38000,
                label: str = "", job=None) -> tuple[bool, str, Path | None]:
    ok, why = can_receive()
    if not ok:
        return False, why, None
    dev = receivers()[0]
    seconds = max(1, min(30, int(seconds)))
    argv = ["timeout", str(seconds), "mode2", "-H", "default", "-d", dev]
    if job:
        job.log("$ " + " ".join(argv))
    rc, out, err = run(argv, timeout=seconds + 4)
    durations = parse_mode2(out)
    if not durations:
        detail = (err or out or "no IR pulses captured").strip()
        return False, detail[:120], None
    try:
        path = save_capture(paths, durations, carrier=carrier, label=label)
    except (OSError, ValueError) as exc:
        return False, str(exc), None
    return True, f"captured {len(durations)} edges", path


def send_capture(capture: dict, durations=None, carrier: int | None = None,
                 job=None) -> int:
    timings = durations if durations is not None else capture.get("durations_us")
    raw = raw_for_send(timings)
    if not raw:
        raise ValueError("no sendable IR timings")
    carrier = int(carrier or capture.get("carrier") or 38000)
    if job:
        job.log(f"$ ir raw {len(raw)} edges @ {carrier} Hz")
    send_raw(raw, carrier)
    return len(raw)


def lines() -> list[str]:
    out = ["# infrared"]
    devs = devices()
    out.append("devices      " + (", ".join(devs) if devs else "none"))
    rx = receivers()
    out.append("receivers    " + (", ".join(rx) if rx else "none"))
    raw_ok, raw_why = raw_send_supported()
    out.append(f"raw send     {'ready' if raw_ok else 'unavailable'} ({raw_why})")
    recv_ok, recv_why = can_receive()
    out.append(f"receive      {'ready' if recv_ok else 'unavailable'} ({recv_why})")
    send_ok, send_why = can_send()
    out.append(f"send         {'ready' if send_ok else 'unavailable'} ({send_why})")
    out.append(f"lircd.conf   {'present' if LIRC_CONF.exists() else 'missing'}")
    database = load_database()
    out.append(f"remote db    {len(database['brands'])} brands")
    out.append(f"imports      {len(user_brands())} remotes")
    out.append("")
    out.append("# universal remotes")
    for name in brands()[:60]:
        out.append(f"{name:<22} {remote_summary(name)}")
    return out
