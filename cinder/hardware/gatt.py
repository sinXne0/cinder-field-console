"""BLE GATT Lab: connect, enumerate, read, write and subscribe.

Uses the Bumble controller stack bundled with Cinder (the same HCI transport
BlueKey uses).  While a GATT session is active Cinder stops ``bluetoothd`` and
restores it on disconnect, panic stop or exit.  All sessions are read/write
GATT operations only; pairing/bonding and link-layer attacks are out of scope.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import struct
import tempfile
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

from . import radio
from .bluekey import _run
from .capability import tool

VENDOR_WHEEL = "bumble-*.whl"

KNOWN_SERVICES = {
    "1800": "Generic Access",
    "1801": "Generic Attribute",
    "180a": "Device Information",
    "180d": "Heart Rate",
    "180f": "Battery Service",
    "1810": "Blood Pressure",
    "1812": "HID",
    "181a": "Environmental Sensing",
    "181c": "User Data",
    "181f": "Scan Parameters",
    "1826": "Fitness Machine",
    "6e400001": "Nordic UART Service",
    "12345678": "Custom / Vendor",
}

KNOWN_CHARACTERISTICS = {
    "2a00": "Device Name",
    "2a01": "Appearance",
    "2a05": "Service Changed",
    "2a19": "Battery Level",
    "2a29": "Manufacturer Name",
    "2a24": "Model Number",
    "2a26": "Firmware Revision",
    "2a37": "Heart Rate Measurement",
    "2a38": "Body Sensor Location",
    "2a39": "Heart Rate Control Point",
    "2a6e": "Temperature",
    "2a6f": "Humidity",
    "2a6d": "Pressure",
    "6e400002": "NUS RX",
    "6e400003": "NUS TX",
    "6e400004": "NUS Control",
}

PROPERTY_NAMES = {
    0x01: "broadcast",
    0x02: "read",
    0x04: "write-no-resp",
    0x08: "write",
    0x10: "notify",
    0x20: "indicate",
    0x40: "signed-write",
    0x80: "extended",
}

_BUMBLE: SimpleNamespace | None = None
_IMPORT_ERROR = ""

_STANDARD_SUFFIX = "-0000-1000-8000-00805f9b34fb"


class GattError(RuntimeError):
    pass


def _load_bumble() -> SimpleNamespace:
    global _BUMBLE, _IMPORT_ERROR
    if _BUMBLE is not None:
        return _BUMBLE
    if _IMPORT_ERROR:
        raise GattError(_IMPORT_ERROR)
    try:
        try:
            from bumble.core import UUID
            from bumble.device import Device, DeviceConfiguration, Peer
            from bumble.hci import Address, AddressType
            from bumble.transport import open_transport
        except ImportError:
            root = Path(__file__).resolve().parents[2]
            wheel = next((root / "assets" / "vendor").glob(VENDOR_WHEEL), None)
            if wheel is None:
                raise
            sys.path.insert(0, str(wheel))
            from bumble.core import UUID
            from bumble.device import Device, DeviceConfiguration, Peer
            from bumble.hci import Address, AddressType
            from bumble.transport import open_transport
    except Exception as exc:
        _IMPORT_ERROR = f"Bluetooth GATT stack unavailable: {exc}"
        raise GattError(_IMPORT_ERROR) from exc
    _BUMBLE = SimpleNamespace(
        UUID=UUID, Device=Device, DeviceConfiguration=DeviceConfiguration,
        Peer=Peer, Address=Address, AddressType=AddressType,
        open_transport=open_transport,
    )
    return _BUMBLE


def capability() -> tuple[str, str]:
    if os.geteuid() != 0:
        return "unavailable", "BLE GATT needs root (run CINDER as the service)"
    if not Path("/sys/class/bluetooth").is_dir():
        return "unavailable", "no Bluetooth adapter"
    try:
        controllers = list(Path("/sys/class/bluetooth").iterdir())
    except OSError:
        controllers = []
    if not controllers:
        return "unavailable", "no Bluetooth controller"
    if tool("systemctl") is None:
        return "unavailable", "systemctl is missing"
    try:
        _load_bumble()
    except GattError as exc:
        return "unavailable", str(exc)
    return "ready", "BLE central GATT client; bluetoothd pauses while connected"


def short_status() -> str:
    status, _detail = capability()
    return "ready" if status == "ready" else "unavailable"


def uuid_text(value) -> str:
    if value is None:
        return ""
    if hasattr(value, "to_hex_str"):
        try:
            text = value.to_hex_str()
        except Exception:  # noqa: BLE001 - fall back to str()
            text = str(value)
    else:
        text = str(value)
    text = text.strip().lower()
    if text.startswith("uuid-16:"):
        text = text.split(":", 1)[1].strip()
    if " (" in text:
        text = text.split(" (", 1)[0].strip()
    text = text.replace("-", "")
    if len(text) == 4:
        return text
    if len(text) == 8:
        return text
    return text or "?"


def short_uuid(text: str) -> str:
    value = uuid_text(text)
    if len(value) == 32 and value.endswith(_STANDARD_SUFFIX.replace("-", "")):
        return value[:8].lstrip("0") or "0"
    return value


def service_name(uuid: str) -> str:
    key = short_uuid(uuid)
    return KNOWN_SERVICES.get(key) or KNOWN_SERVICES.get(uuid_text(uuid), "") or "Unknown Service"


def characteristic_name(uuid: str) -> str:
    key = short_uuid(uuid)
    return (KNOWN_CHARACTERISTICS.get(key)
            or KNOWN_CHARACTERISTICS.get(uuid_text(uuid), "")
            or "Characteristic")


def property_list(value) -> list[str]:
    try:
        mask = int(value or 0)
    except (TypeError, ValueError):
        if isinstance(value, (list, tuple)):
            return [str(item) for item in value]
        return []
    names = [name for bit, name in PROPERTY_NAMES.items() if mask & bit]
    return names


def hex_bytes(value) -> str:
    if isinstance(value, str):
        text = value.replace(":", " ").replace(",", " ").strip()
        if text.lower().startswith("0x"):
            text = text[2:]
        parts = text.split()
        if len(parts) == 1 and len(parts[0]) > 2:
            return " ".join(parts[0][i:i + 2] for i in range(0, len(parts[0]), 2))
        return " ".join(parts)
    return " ".join(f"{byte:02x}" for byte in bytes(value or b""))


def parse_hex(text: str) -> bytes:
    cleaned = "".join(ch for ch in str(text) if ch not in " :,-_")
    if cleaned.lower().startswith("0x"):
        cleaned = cleaned[2:]
    if not cleaned:
        return b""
    if len(cleaned) % 2:
        cleaned = "0" + cleaned
    try:
        return bytes.fromhex(cleaned)
    except ValueError as exc:
        raise GattError("hex input must contain pairs of hex digits") from exc


def printable(value: bytes) -> str:
    if not value:
        return ""
    text = "".join(chr(byte) if 32 <= byte < 127 else "." for byte in value)
    return text[:48]


@dataclass
class GattDescriptor:
    uuid: str
    handle: int = 0

    def as_dict(self) -> dict:
        return {"uuid": self.uuid, "handle": self.handle}


@dataclass
class GattCharacteristic:
    service_uuid: str
    uuid: str
    handle: int = 0
    properties: list[str] = field(default_factory=list)
    descriptors: list[GattDescriptor] = field(default_factory=list)
    value: bytes = b""
    notifications: int = 0
    subscribed: bool = False
    updated_at: float = 0.0

    def __post_init__(self) -> None:
        self.service_uuid = uuid_text(self.service_uuid)
        self.uuid = uuid_text(self.uuid)
        self.properties = property_list(self.properties)

    @property
    def service_name(self) -> str:
        return service_name(self.service_uuid)

    @property
    def name(self) -> str:
        return characteristic_name(self.uuid)

    @property
    def can_read(self) -> bool:
        return "read" in self.properties

    @property
    def can_write(self) -> bool:
        return any(prop in self.properties for prop in ("write", "write-no-resp"))

    @property
    def can_notify(self) -> bool:
        return any(prop in self.properties for prop in ("notify", "indicate"))

    @property
    def value_hex(self) -> str:
        return hex_bytes(self.value)

    @property
    def value_text(self) -> str:
        return printable(self.value)

    @property
    def detail(self) -> str:
        bits = [self.properties[0] if self.properties else "no-prop"]
        if self.value:
            bits.append(self.value_hex[:10])
        return f"{self.uuid} · {' '.join(self.properties) or '—'}"

    def as_dict(self) -> dict:
        return {
            "service_uuid": self.service_uuid,
            "service_name": self.service_name,
            "uuid": self.uuid,
            "name": self.name,
            "handle": self.handle,
            "properties": list(self.properties),
            "descriptors": [item.as_dict() for item in self.descriptors],
            "value_hex": self.value_hex,
            "value_text": self.value_text,
            "notifications": self.notifications,
            "subscribed": self.subscribed,
        }


@dataclass
class GattService:
    uuid: str
    handle: int = 0
    characteristics: list[GattCharacteristic] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.uuid = uuid_text(self.uuid)

    @property
    def name(self) -> str:
        return service_name(self.uuid)

    def as_dict(self) -> dict:
        return {
            "uuid": self.uuid,
            "name": self.name,
            "handle": self.handle,
            "characteristics": [char.as_dict() for char in self.characteristics],
        }


def build_services(raw_services) -> list[GattService]:
    """Build GATT models from an enumerate result (Bumble or fake)."""
    services: list[GattService] = []
    for raw in raw_services:
        svc_uuid = raw["uuid"]
        chars = []
        for raw_char in raw.get("characteristics", []):
            descriptors = [
                GattDescriptor(uuid_text(item["uuid"]), int(item.get("handle", 0)))
                if isinstance(item, dict) else GattDescriptor(uuid_text(item), 0)
                for item in raw_char.get("descriptors", [])
            ]
            chars.append(GattCharacteristic(
                service_uuid=svc_uuid,
                uuid=raw_char["uuid"],
                handle=int(raw_char.get("handle", 0)),
                properties=raw_char.get("properties", []),
                descriptors=descriptors,
                value=bytes(raw_char.get("value", b"")),
            ))
        services.append(GattService(
            uuid=svc_uuid, handle=int(raw.get("handle", 0)),
            characteristics=chars,
        ))
    return services


def flatten_characteristics(services: list[GattService]) -> list[GattCharacteristic]:
    return [char for service in services for char in service.characteristics]


def profile_dir(paths) -> Path:
    root = Path(paths.data) / "loot" / "gatt"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return root


def profiles(paths) -> list[Path]:
    root = profile_dir(paths)
    rows = []
    for path in root.glob("gatt-*.json"):
        try:
            rows.append((path.stat().st_mtime, path))
        except OSError:
            continue
    rows.sort(key=lambda row: row[0], reverse=True)
    return [row[1] for row in rows]


def save_profile(paths, address: str, name: str, services: list[GattService],
                 notifications: list[dict] | None = None) -> Path:
    root = profile_dir(paths)
    safe = address.replace(":", "").replace("/", "")[:24] or "device"
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = root / f"gatt-{safe}-{stamp}.json"
    suffix = 1
    while path.exists():
        suffix += 1
        path = root / f"gatt-{safe}-{stamp}-{suffix}.json"
    payload = {
        "address": address,
        "name": name,
        "time": dt.datetime.now().isoformat(timespec="seconds"),
        "services": [service.as_dict() for service in services],
        "notifications": list(notifications or [])[-100:],
    }
    fd, temp_name = tempfile.mkstemp(prefix=".gatt-", suffix=".tmp",
                                     dir=str(root))
    tmp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2) + "\n")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path


def load_profile(path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def sim_devices() -> list:
    from .bluetooth import BTDevice

    return [
        BTDevice("C4:7C:8D:12:34:56", "Cinder Sensor Tag", "LE Public",
                 -48, "0x0004", "0x06"),
        BTDevice("E2:9A:10:77:88:99", "NUS UART Bridge", "LE Random",
                 -66, "0x0000", "0x00"),
    ]


def sim_services(address: str = "C4:7C:8D:12:34:56") -> list[GattService]:
    if address.upper().startswith("E2:9A"):
        return build_services([
            {"uuid": "6e400001", "handle": 1, "characteristics": [
                {"uuid": "6e400003", "handle": 3,
                 "properties": ["notify"], "value": b"ready\r\n"},
                {"uuid": "6e400002", "handle": 5,
                 "properties": ["write", "write-no-resp"]},
            ]},
        ])
    return build_services([
        {"uuid": "1800", "handle": 1, "characteristics": [
            {"uuid": "2a00", "handle": 3, "properties": ["read", "write"],
             "value": b"Cinder Sensor Tag"},
            {"uuid": "2a01", "handle": 5, "properties": ["read"],
             "value": b"\x00\x00"},
        ]},
        {"uuid": "180f", "handle": 10, "characteristics": [
            {"uuid": "2a19", "handle": 12, "properties": ["read", "notify"],
             "descriptors": [{"uuid": "2902", "handle": 13}],
             "value": bytes([87])},
        ]},
        {"uuid": "181a", "handle": 20, "characteristics": [
            {"uuid": "2a6e", "handle": 22, "properties": ["read", "notify"],
             "descriptors": [{"uuid": "2902", "handle": 23}],
             "value": struct.pack("<h", 2150)},
            {"uuid": "2a6f", "handle": 25, "properties": ["read"],
             "value": struct.pack("<H", 4520)},
        ]},
        {"uuid": "6e400001", "handle": 30, "characteristics": [
            {"uuid": "6e400003", "handle": 32, "properties": ["notify"],
             "value": b"tag online"},
            {"uuid": "6e400002", "handle": 34,
             "properties": ["write", "write-no-resp"]},
        ]},
    ])


class GattSession:
    """One live BLE central GATT connection through Bumble (HCI)."""

    def __init__(self, address: str, address_type: str = "", name: str = "",
                 timeout: float = 18.0):
        self.address = str(address or "").strip().upper()
        self.address_type = str(address_type or "")
        self.name = str(name or "")
        self.timeout = timeout
        self.state = "idle"
        self.error = ""
        self.services: list[GattService] = []
        self.notifications: list[dict] = []
        self.started_at = 0.0
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self._stop_requested = False
        self._peer = None
        self._device = None
        self._bt_stopped = False
        self._proxies: list = []

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> GattSession:
        if self.running:
            return self
        if not self.address:
            raise GattError("device address is required")
        self.state = "connecting"
        self.error = ""
        self._ready.clear()
        self._stop_requested = False
        self._thread = threading.Thread(target=self._thread_main,
                                        name="cinder-gatt", daemon=True)
        self._thread.start()
        if not self._ready.wait(self.timeout):
            self.stop()
            raise GattError(self.error or "GATT connection timed out")
        if self.state == "error":
            message = self.error or "GATT connection failed"
            self.stop()
            raise GattError(message)
        return self

    def _address(self, api):
        kind = self.address_type.lower()
        if kind == "public" or ("public" in kind and "random" not in kind):
            address_type = api.AddressType.PUBLIC_DEVICE
        else:
            address_type = api.AddressType.RANDOM_DEVICE
        return api.Address(self.address, address_type)

    def _thread_main(self) -> None:
        try:
            asyncio.run(self._main())
        except Exception as exc:  # noqa: BLE001 - thread error boundary
            self.state = "error"
            self.error = str(exc)
        finally:
            if self._bt_stopped:
                _run(["systemctl", "start", "bluetooth"], timeout=20)
                self._bt_stopped = False
            if self.state != "error":
                self.state = "disconnected"
            self._peer = None
            self._device = None
            self._proxies = []
            self._ready.set()

    async def _main(self) -> None:
        api = _load_bumble()
        self._loop = asyncio.get_running_loop()
        self._bt_stopped = False
        _run(["systemctl", "stop", "bluetooth"], timeout=20)
        self._bt_stopped = True
        transport = await api.open_transport("hci-socket:0")
        async with transport as (source, sink):
            config = api.DeviceConfiguration()
            config.name = "CINDER GATT"
            config.classic_enabled = False
            config.le_enabled = True
            device = api.Device.from_config_with_hci(config, source, sink)
            self._device = device
            await device.power_on()
            peer_addr = self._address(api)
            async with device.connect_as_gatt(peer_addr) as peer:
                self._peer = peer
                await peer.discover_all()
                self._build_from_peer(peer)
                self.started_at = time.time()
                self.state = "connected"
                self._ready.set()
                while not self._stop_requested:
                    await asyncio.sleep(0.2)

    def _build_from_peer(self, peer) -> None:
        services: list[GattService] = []
        proxies: list = []
        for svc in peer.services:
            chars: list[GattCharacteristic] = []
            for char in svc.characteristics:
                descriptors = [
                    GattDescriptor(uuid_text(item.type),
                                   int(getattr(item, "handle", 0)))
                    for item in getattr(char, "descriptors", [])
                ]
                model = GattCharacteristic(
                    service_uuid=uuid_text(svc.uuid),
                    uuid=uuid_text(char.uuid),
                    handle=int(getattr(char, "handle", 0)),
                    properties=property_list(char.properties),
                    descriptors=descriptors,
                )
                chars.append(model)
                proxies.append(char)
            services.append(GattService(
                uuid=uuid_text(svc.uuid), handle=int(getattr(svc, "handle", 0)),
                characteristics=chars,
            ))
        with self._lock:
            self.services = services
            self._proxies = proxies

    def _proxy(self, index: int):
        with self._lock:
            if index < 0 or index >= len(self._proxies):
                raise GattError(f"characteristic index {index} out of range")
            return self._proxies[index]

    def _model(self, index: int) -> GattCharacteristic:
        with self._lock:
            flat = flatten_characteristics(self.services)
            if index < 0 or index >= len(flat):
                raise GattError(f"characteristic index {index} out of range")
            return flat[index]

    def _run_on_loop(self, coro, timeout: float = 15.0):
        if self._loop is None or self.state != "connected":
            raise GattError("GATT session is not connected")
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return future.result(timeout=timeout)
        except Exception as exc:
            raise GattError(str(exc)) from exc

    def read_char(self, index: int) -> bytes:
        proxy = self._proxy(index)
        peer = self._peer
        if peer is None:
            raise GattError("GATT session is not connected")
        value = self._run_on_loop(peer.read_value(proxy))
        value = bytes(value or b"")
        model = self._model(index)
        with self._lock:
            model.value = value
            model.updated_at = time.time()
        return value

    def write_char(self, index: int, data: bytes, with_response: bool = True) -> None:
        proxy = self._proxy(index)
        peer = self._peer
        if peer is None:
            raise GattError("GATT session is not connected")
        self._run_on_loop(peer.write_value(proxy, bytes(data),
                                           with_response=with_response))
        model = self._model(index)
        with self._lock:
            model.value = bytes(data)
            model.updated_at = time.time()

    def subscribe_char(self, index: int) -> None:
        proxy = self._proxy(index)
        peer = self._peer
        if peer is None:
            raise GattError("GATT session is not connected")
        model = self._model(index)

        def on_value(value: bytes) -> None:
            data = bytes(value or b"")
            with self._lock:
                model.value = data
                model.notifications += 1
                model.updated_at = time.time()
                self.notifications.append({
                    "char": model.uuid,
                    "hex": hex_bytes(data),
                    "time": time.strftime("%H:%M:%S"),
                })
                if len(self.notifications) > 200:
                    del self.notifications[:-200]

        self._run_on_loop(peer.subscribe(proxy, on_value))
        with self._lock:
            model.subscribed = True

    def unsubscribe_char(self, index: int) -> None:
        proxy = self._proxy(index)
        peer = self._peer
        if peer is None:
            raise GattError("GATT session is not connected")
        self._run_on_loop(peer.unsubscribe(proxy))
        model = self._model(index)
        with self._lock:
            model.subscribed = False

    def stop(self) -> None:
        self._stop_requested = True
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=8)
        if thread is not None and thread.is_alive():
            self.state = "error"
        if self._bt_stopped:
            _run(["systemctl", "start", "bluetooth"], timeout=20)
            self._bt_stopped = False
        self._thread = None
        self._loop = None
        self._peer = None
        self._device = None
        if self.state != "error":
            self.state = "idle"

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "state": self.state,
                "error": self.error,
                "address": self.address,
                "name": self.name,
                "services": [service.as_dict() for service in self.services],
                "notifications": list(self.notifications[-60:]),
                "notification_count": len(self.notifications),
                "running": self.running,
            }


class SimGattSession:
    """In-memory GATT session used by the simulator and host tests."""

    def __init__(self, address: str = "C4:7C:8D:12:34:56",
                 address_type: str = "LE Public",
                 name: str = "Cinder Sensor Tag"):
        self.address = address
        self.address_type = address_type
        self.name = name
        self.state = "connected"
        self.error = ""
        self.services = sim_services(address)
        self.notifications: list[dict] = []
        self.started_at = time.time()
        self._lock = threading.RLock()

    @property
    def running(self) -> bool:
        return self.state == "connected"

    def _model(self, index: int) -> GattCharacteristic:
        flat = flatten_characteristics(self.services)
        if index < 0 or index >= len(flat):
            raise GattError(f"characteristic index {index} out of range")
        return flat[index]

    def read_char(self, index: int) -> bytes:
        model = self._model(index)
        if "read" not in model.properties and "notify" not in model.properties:
            raise GattError("characteristic is not readable")
        current = bytes(model.value)
        if model.uuid == "2a19":
            level = current[0] if current else 87
            model.value = bytes([max(1, level - 1)])
        return current

    def write_char(self, index: int, data: bytes, with_response: bool = True) -> None:
        model = self._model(index)
        if not model.can_write:
            raise GattError("characteristic is not writable")
        model.value = bytes(data)
        model.updated_at = time.time()

    def subscribe_char(self, index: int) -> None:
        model = self._model(index)
        if not model.can_notify:
            raise GattError("characteristic does not support notify/indicate")
        model.subscribed = True
        value = model.value or b"\x01"
        model.notifications += 1
        model.updated_at = time.time()
        self.notifications.append({"char": model.uuid, "hex": hex_bytes(value),
                                   "time": time.strftime("%H:%M:%S")})

    def unsubscribe_char(self, index: int) -> None:
        model = self._model(index)
        model.subscribed = False

    def stop(self) -> None:
        self.state = "idle"

    def snapshot(self) -> dict:
        return {
            "state": self.state, "error": self.error, "address": self.address,
            "name": self.name,
            "services": [service.as_dict() for service in self.services],
            "notifications": list(self.notifications[-60:]),
            "notification_count": len(self.notifications),
            "running": self.running,
        }


def connect(address: str, address_type: str = "", name: str = "",
            sim: bool = False) -> GattSession | SimGattSession:
    hold = radio.acquire_bt("gatt")
    if not hold.ok:
        raise GattError(f"Bluetooth busy with {hold.holder}")
    try:
        if sim:
            return SimGattSession(address, address_type, name)
        session = GattSession(address, address_type, name)
        session.start()
        return session
    except Exception:
        radio.release_bt("gatt")
        raise
    # A live session releases the BT lease when the UI calls disconnect().


def disconnect(session) -> None:
    if session is not None:
        try:
            session.stop()
        finally:
            radio.release_bt("gatt")


def lines(profile: dict | None = None, services: list[GattService] | None = None,
          notifications: list[dict] | None = None) -> list[str]:
    out: list[str] = []
    if profile:
        out += [
            "# saved GATT profile",
            f"device   {profile.get('name') or '<unnamed>'}",
            f"address  {profile.get('address') or '?'}",
            f"time     {profile.get('time') or '?'}",
            "",
        ]
        services = build_services(profile.get("services") or [])
        notifications = profile.get("notifications") or []
    out.append("# GATT services")
    for service in services or []:
        out.append(f"[{service.name}]  {service.uuid}")
        for char in service.characteristics:
            props = " ".join(char.properties) or "—"
            out.append(f"  {char.uuid}  {char.name}  ({props})")
            if char.value:
                out.append(f"      value {char.value_hex}  {char.value_text!r}")
    if notifications:
        out += ["", "# notifications"]
        for row in notifications[-40:]:
            out.append(f"{row.get('time', '--:--:--')}  {row.get('char', '?')}  "
                       f"{row.get('hex', '')}")
    return out
