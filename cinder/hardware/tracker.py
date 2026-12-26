"""BLE tracker detector.

The CardputerZero's internal Bluetooth adapter is enough to spot common
tracker advertisements (Apple Find My accessories, Tile, Samsung SmartTag,
Chipolo) and to watch whether the same device keeps appearing nearby.

``btmgmt find`` gives addresses/RSSI but not the advertising payload, so the
scanner runs ``btmon -M`` in parallel and parses the LE Advertising Reports.
This is still local, passive analysis of advertisements that devices broadcast
in the clear; no pairing, connection or injection is performed.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import bluetooth, radio
from .capability import run, tool

APPLE = 0x004C
SAMSUNG = 0x0075

TRACKER_WORDS = ("airtag", "tile", "smarttag", "smart tag", "chipolo",
                 "tracker", "find my", "findmy", "item finder")
ADDR_RE = re.compile(r"^[0-9A-F]{2}(?::[0-9A-F]{2}){5}$")


def tracker_dir(paths) -> Path:
    return Path(paths.data) / "trackers"


def state_path(paths) -> Path:
    return tracker_dir(paths) / "state.json"


def sightings_path(paths) -> Path:
    return tracker_dir(paths) / "sightings.jsonl"


@dataclass
class TrackerDevice:
    address: str
    name: str = ""
    kind: str = "ble"
    company: str = ""
    company_id: int | None = None
    address_type: str = ""
    rssi: int | None = None
    data_hex: str = ""
    service_uuids: list[str] = field(default_factory=list)
    first_seen: float = 0.0
    last_seen: float = 0.0
    hits: int = 0
    rssi_history: list[int] = field(default_factory=list)
    known: bool = False

    @property
    def is_tracker(self) -> bool:
        return self.kind in ("findmy", "tile", "smarttag", "chipolo", "tracker")

    @property
    def following(self) -> bool:
        if self.known or not self.is_tracker or self.hits < 3:
            return False
        return (self.last_seen - self.first_seen >= 60
                and (self.rssi or -999) >= -85)

    @property
    def display(self) -> str:
        return self.name or self.company or self.address

    @property
    def detail(self) -> str:
        bits = [self.kind]
        if self.rssi is not None:
            bits.append(f"{self.rssi}dBm")
        if self.hits:
            bits.append(f"{self.hits}x")
        if self.known:
            bits.append("known")
        elif self.following:
            bits.append("FOLLOWING")
        return "  ".join(bits)

    @property
    def first_text(self) -> str:
        return time.strftime("%H:%M:%S", time.localtime(self.first_seen))

    @property
    def last_text(self) -> str:
        return time.strftime("%H:%M:%S", time.localtime(self.last_seen))


def _ad_structures(data: bytes) -> list[tuple[int, bytes]]:
    out: list[tuple[int, bytes]] = []
    index = 0
    while index < len(data):
        length = data[index]
        if length == 0 or index + 1 + length > len(data):
            break
        kind = data[index + 1]
        out.append((kind, data[index + 2:index + 1 + length]))
        index += 1 + length
    return out


def _classify(company: str, company_id: int | None, name: str,
              payload: bytes, uuids: list[str]) -> str:
    lower = (company + " " + name).lower()
    uuid_text = " ".join(uuid.lower().replace("0x", "") for uuid in uuids)
    if company_id == APPLE and payload:
        subtype = payload[0]
        if subtype == 0x12:
            return "findmy"
        if subtype == 0x10:
            return "apple-nearby"
        return "ble"
    if "tile" in lower:
        return "tile"
    if ("samsung" in lower and ("smarttag" in lower or "smart tag" in lower or
                                "fd5a" in uuid_text)) or (
            company_id == SAMSUNG and "fd5a" in uuid_text):
        return "smarttag"
    if "chipolo" in lower:
        return "chipolo"
    if any(word in lower for word in TRACKER_WORDS):
        return "tracker"
    return "ble"


def parse_records(text: str) -> list[TrackerDevice]:
    """Parse ``btmon -M`` LE Advertising Report blocks."""
    records: list[TrackerDevice] = []
    current: dict | None = None
    collecting = False
    for raw in text.splitlines():
        line = raw.rstrip()
        if "LE Advertising Report" in line:
            if current and current.get("address"):
                records.append(_record_from(current))
            current = {"data": b"", "uuids": []}
            collecting = False
            continue
        if current is None:
            continue
        if line.startswith("> HCI Event") or line.startswith("@ MGMT Event"):
            if current.get("address"):
                records.append(_record_from(current))
            current = None
            collecting = False
            continue
        stripped = line.strip()
        if stripped.startswith(("Address:", "LE Address:")):
            current["address"] = stripped.split(":", 1)[1].strip().split()[0].upper()
        elif stripped.startswith("Address type:"):
            current["address_type"] = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("Data length:"):
            try:
                current["data_len"] = int(stripped.split(":", 1)[1].strip())
            except ValueError:
                pass
        elif stripped.startswith(("Advertising Data[", "Data[")):
            collecting = True
        elif collecting:
            tokens = stripped.split()
            values = []
            for token in tokens:
                if re.fullmatch(r"[0-9a-fA-F]{2}", token):
                    values.append(int(token, 16))
                else:
                    break
            if values:
                current["data"] = current.get("data", b"") + bytes(values)
                continue
            collecting = False
        if stripped.startswith("Company:"):
            value = stripped.split(":", 1)[1].strip()
            match = re.match(r"^(.*?)\s+\((\d+)\)$", value)
            if match:
                current["company"] = match.group(1)
                current["company_id"] = int(match.group(2))
            else:
                current["company"] = value
        elif stripped.startswith(("Name (complete):", "Name (short):")):
            current["name"] = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("RSSI:"):
            match = re.search(r"(-?\d+)\s*dBm", stripped)
            if match:
                current["rssi"] = int(match.group(1))
        elif "Service UUIDs" in stripped:
            pass
    if current and current.get("address"):
        records.append(_record_from(current))
    return _dedupe(records)


def _record_from(raw: dict) -> TrackerDevice:
    data = raw.get("data", b"")
    company = raw.get("company", "")
    company_id = raw.get("company_id")
    name = raw.get("name", "")
    uuids: list[str] = []
    payload = b""
    for kind, value in _ad_structures(data):
        if kind in (0x08, 0x09):
            name = value.decode("utf-8", "replace").strip("\x00 ") or name
        elif kind in (0x02, 0x03):
            uuids += [f"0x{int.from_bytes(value[i:i + 2], 'little'):04x}"
                      for i in range(0, len(value) - 1, 2)]
        elif kind in (0x06, 0x07):
            text = value.hex()
            uuids.append("-".join(text[i:i + 8] for i in range(0, len(text), 8)))
        elif kind == 0xFF and len(value) >= 2:
            company_id = int.from_bytes(value[:2], "little")
            payload = value[2:]
    kind = _classify(company, company_id, name, payload, uuids)
    return TrackerDevice(
        address=raw.get("address", ""),
        name=name,
        kind=kind,
        company=company,
        company_id=company_id,
        address_type=raw.get("address_type", ""),
        rssi=raw.get("rssi"),
        data_hex=data.hex(),
        service_uuids=uuids,
    )


def _dedupe(records: list[TrackerDevice]) -> list[TrackerDevice]:
    merged: dict[str, TrackerDevice] = {}
    for row in records:
        if not ADDR_RE.match(row.address):
            continue
        current = merged.get(row.address)
        if current is None:
            merged[row.address] = row
            continue
        if row.rssi is not None and (current.rssi is None or row.rssi > current.rssi):
            current.rssi = row.rssi
        current.name = current.name or row.name
        current.company = current.company or row.company
        current.company_id = (current.company_id if current.company_id is not None
                              else row.company_id)
        current.data_hex = current.data_hex or row.data_hex
        if row.kind != "ble":
            current.kind = row.kind
        current.service_uuids = list(dict.fromkeys(
            current.service_uuids + row.service_uuids))
    return list(merged.values())


def available() -> tuple[bool, str]:
    missing = [name for name in ("btmon", "btmgmt") if tool(name) is None]
    if missing:
        return False, "missing " + ", ".join(missing)
    return True, "btmon + btmgmt"


@radio.bt_leased("tracker")
def scan(seconds: int = 8, job=None) -> list[TrackerDevice]:
    """Run one BLE scan and return tracker-classified advertisements."""
    seconds = max(3, min(30, int(seconds)))
    ok, why = available()
    if not ok:
        if job:
            job.log("!" + why)
        return []
    handle = tempfile.NamedTemporaryFile(prefix="cinder-btmon-", suffix=".txt",  # noqa: SIM115
                                        delete=False)
    path = Path(handle.name)
    handle.close()
    proc = None
    try:
        if job:
            job.log(f"$ btmon -M + btmgmt --timeout {seconds} find")
        with path.open("w", encoding="utf-8", errors="replace") as output:
            try:
                proc = subprocess.Popen(["btmon", "-M"], stdout=output,
                                        stderr=subprocess.STDOUT, text=True,
                                        start_new_session=True)
            except OSError as exc:
                if job:
                    job.log(f"!btmon: {exc}")
                return []
            time.sleep(0.5)
            run(["btmgmt", "stop-find"], timeout=5)
            time.sleep(0.2)
            for attempt in range(2):
                rc, out, err = run(["btmgmt", "--timeout", str(seconds), "find"],
                                   timeout=seconds + 8)
                if rc == 0:
                    break
                if job and (out or err).strip():
                    job.log("!" + (err or out).strip())
                time.sleep(0.8)
            time.sleep(0.4)
        text = path.read_text(encoding="utf-8", errors="replace")
        rows = parse_records(text)
        if job:
            job.log(f"+ {len(rows)} BLE advertisements parsed")
        return rows
    finally:
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                except OSError:
                    pass
        try:
            path.unlink()
        except OSError:
            pass


class TrackerMonitor:
    """Accumulate sightings across scans and flag devices that follow you."""

    def __init__(self, interval: int = 20, seconds: int = 8, paths=None):
        self.interval = max(10, min(120, int(interval)))
        self.seconds = max(3, min(30, int(seconds)))
        self.paths = paths
        self.devices: dict[str, TrackerDevice] = {}
        self.known: set[str] = set()
        self.alerts: list[str] = []
        self.last_scan = 0.0
        self.error = ""
        self.scanning = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._load_state()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def scan_once(self, job=None) -> list[TrackerDevice]:
        with self._lock:
            self.scanning = True
        try:
            rows = scan(self.seconds, job)
        except Exception as exc:
            self.error = str(exc)
            rows = []
        finally:
            self.scanning = False
        now = time.time()
        with self._lock:
            for row in rows:
                current = self.devices.get(row.address)
                if current is None:
                    row.first_seen = now
                    row.last_seen = now
                    row.hits = 1
                    row.rssi_history = [row.rssi] if row.rssi is not None else []
                    row.known = row.address in self.known
                    self.devices[row.address] = row
                    if row.is_tracker and not row.known:
                        self.alerts.append(f"new {row.kind}: {row.display}")
                    continue
                current.last_seen = now
                current.hits += 1
                if row.rssi is not None:
                    current.rssi = row.rssi
                    current.rssi_history.append(row.rssi)
                    current.rssi_history[:] = current.rssi_history[-60:]
                current.name = current.name or row.name
                current.company = current.company or row.company
                current.company_id = (current.company_id if current.company_id is not None
                                      else row.company_id)
                current.data_hex = current.data_hex or row.data_hex
                current.service_uuids = list(dict.fromkeys(
                    current.service_uuids + row.service_uuids))
                if row.kind != "ble":
                    current.kind = row.kind
            self.last_scan = now
            if rows:
                self.error = ""
            self._append_sightings(rows, now)
            self._save_state_locked()
        return rows

    def start(self, job=None) -> None:
        if self.running:
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, args=(self._stop,),
                                        name="cinder-trackers", daemon=True)
        self._thread.start()

    def _loop(self, stop: threading.Event) -> None:
        while not stop.wait(1.0):
            if time.time() - self.last_scan < self.interval:
                continue
            self.scan_once()
            if stop.is_set():
                break

    def stop(self) -> None:
        stop = self._stop
        stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=min(float(self.seconds) + 6.0, 36.0))
        if self._thread is thread and (thread is None or not thread.is_alive()):
            self._thread = None
        self._save_state()

    @staticmethod
    def _int_or_none(value):
        if value is None or isinstance(value, bool):
            return None
        try:
            return int(float(value))
        except (TypeError, ValueError, OverflowError):
            return None

    @staticmethod
    def _safe_float(value, default: float = 0.0) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return default
        return number if number >= 0 and number < 4102444800 else default

    def _load_state(self) -> None:
        if self.paths is None:
            return
        try:
            data = json.loads(state_path(self.paths).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        raw_devices = data.get("devices")
        if not isinstance(raw_devices, list):
            raw_devices = []
        for item in raw_devices:
            if not isinstance(item, dict):
                continue
            address = str(item.get("address", "")).upper()
            if not ADDR_RE.match(address):
                continue
            kind = str(item.get("kind") or "ble").lower()
            if kind not in ("ble", "findmy", "tile", "smarttag", "chipolo",
                            "tracker"):
                kind = "ble"
            uuids = item.get("service_uuids")
            uuids = ([str(v)[:64] for v in uuids if isinstance(v, str)][:32]
                     if isinstance(uuids, list) else [])
            history = item.get("rssi_history")
            history = ([value for value in (
                self._int_or_none(raw) for raw in history[:60])
                if value is not None] if isinstance(history, list) else [])
            hits = self._int_or_none(item.get("hits"))
            row = TrackerDevice(
                address=address,
                name=str(item.get("name") or "")[:160],
                kind=kind,
                company=str(item.get("company") or "")[:160],
                company_id=self._int_or_none(item.get("company_id")),
                address_type=str(item.get("address_type") or "")[:32],
                rssi=self._int_or_none(item.get("rssi")),
                data_hex=str(item.get("data_hex") or "")[:512],
                service_uuids=uuids,
                first_seen=self._safe_float(item.get("first_seen")),
                last_seen=self._safe_float(item.get("last_seen")),
                hits=max(0, hits if hits is not None else 0),
                rssi_history=history,
                known=bool(item.get("known", False)),
            )
            self.devices[row.address] = row
        known_raw = data.get("known")
        if not isinstance(known_raw, list):
            known_raw = []
        self.known = {value for value in (
            str(item).upper() for item in known_raw
            if isinstance(item, str)) if ADDR_RE.match(value)}
        for row in self.devices.values():
            row.known = row.address in self.known

    def _save_state_locked(self) -> None:
        if self.paths is None:
            return
        tmp: str | None = None
        try:
            target = state_path(self.paths)
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, tmp = tempfile.mkstemp(prefix=".tracker-state-", suffix=".tmp",
                                       dir=str(target.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps({
                    "known": sorted(self.known),
                    "devices": [asdict(row) for row in self.devices.values()],
                }, indent=2) + "\n")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, target)
            tmp = None
        except OSError:
            pass
        finally:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def _save_state(self) -> None:
        with self._lock:
            self._save_state_locked()

    def _append_sightings(self, rows: list[TrackerDevice], now: float) -> None:
        if self.paths is None or not rows:
            return
        try:
            target = sightings_path(self.paths)
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with target.open("a", encoding="utf-8") as fh:
                for row in rows:
                    if not row.is_tracker:
                        continue
                    fh.write(json.dumps({
                        "ts": now, "address": row.address, "kind": row.kind,
                        "company": row.company, "rssi": row.rssi,
                        "known": row.address in self.known,
                    }, separators=(",", ":")) + "\n")
        except OSError:
            pass

    def mark_known(self, address: str, known: bool = True) -> None:
        address = address.upper()
        if not ADDR_RE.match(address):
            return
        with self._lock:
            row = self.devices.get(address)
            if known:
                self.known.add(address)
                if row is not None:
                    row.known = True
            else:
                self.known.discard(address)
                if row is not None:
                    row.known = False
            self._save_state_locked()

    def take_alerts(self) -> list[str]:
        with self._lock:
            rows, self.alerts = self.alerts, []
            return rows

    def trackers(self) -> list[TrackerDevice]:
        with self._lock:
            rows = [row for row in self.devices.values() if row.is_tracker]
        return sorted(rows, key=lambda row: (
            not row.following, row.rssi is None, -(row.rssi or -999),
            row.address))

    def following(self) -> list[TrackerDevice]:
        return [row for row in self.trackers() if row.following]

    def status(self) -> dict:
        with self._lock:
            all_rows = list(self.devices.values())
        return {
            "running": self.running,
            "scanning": self.scanning,
            "devices": len(all_rows),
            "trackers": sum(1 for row in all_rows if row.is_tracker),
            "following": sum(1 for row in all_rows if row.following),
            "known": len(self.known),
            "last_scan": time.strftime("%H:%M:%S", time.localtime(self.last_scan))
            if self.last_scan else "-",
            "error": self.error,
            "available": available()[1],
            "history": str(state_path(self.paths)) if self.paths else "",
        }

    def lines(self) -> list[str]:
        status = self.status()
        out = ["# BLE tracker detector", ""]
        for key in ("running", "scanning", "devices", "trackers", "following",
                    "known", "last_scan", "available", "history", "error"):
            out.append(f"{key:<11} {status[key]}")
        out += ["", "# trackers"]
        rows = self.trackers()
        if not rows:
            out.append("none seen yet")
        for row in rows:
            out.append(f"{row.address}  {row.kind:<8} {row.rssi or 0:>4} dBm"
                       f"  {row.hits:>2}x  {row.display}")
        return out


def lines() -> list[str]:
    out = ["# BLE tracker support", ""]
    ok, why = available()
    out.append(f"tools       {'ready' if ok else 'unavailable'} ({why})")
    fields = bluetooth.adapter_fields()
    out.append(f"adapter     {fields.get('controller', '?')}")
    out.append(f"powered     {fields.get('powered', '?')}")
    out.append(f"discovering {fields.get('discovering', '?')}")
    out += ["", "Detection is based on public advertising data.",
            "No pairing, connection or injection is performed.",
            "Rotating addresses can make a tracker look new; the",
            "history is local to this CINDER session."]
    return out
