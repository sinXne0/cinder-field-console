"""Passive mDNS / DNS-SD discovery for Matter, Thread, HomeKit and Cast.

The scanner sends a small mDNS PTR query set (with the unicast-response bit)
to 224.0.0.251:5353, then parses PTR, SRV, TXT and A/AAAA records from the
replies.  Nothing is written to the LAN beyond that one query burst and an
explicit confirmation is required on the screen.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import socket
import struct
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .. import privacy

MDNS_ADDR = "224.0.0.251"
MDNS_PORT = 5353
MAX_RECORDS = 500

SERVICE_CATALOG: dict[str, tuple[str, str]] = {
    "_matter._tcp.local": ("Matter", "Matter operational"),
    "_matterc._udp.local": ("Matter", "Matter commissionable"),
    "_matterd._udp.local": ("Matter", "Matter commissionable (legacy)"),
    "_meshcop._udp.local": ("Thread", "Thread Border Router / MeshCoP"),
    "_hap._tcp.local": ("HomeKit", "HomeKit Accessory"),
    "_googlecast._tcp.local": ("Cast", "Google Cast"),
    "_airplay._tcp.local": ("Cast", "AirPlay"),
    "_raop._tcp.local": ("Cast", "AirPlay audio"),
    "_spotify-connect._tcp.local": ("Cast", "Spotify Connect"),
    "_printer._tcp.local": ("Other", "Printer"),
    "_ipp._tcp.local": ("Other", "IPP printer"),
    "_http._tcp.local": ("Other", "HTTP"),
    "_https._tcp.local": ("Other", "HTTPS"),
    "_ssh._tcp.local": ("Other", "SSH"),
    "_workstation._tcp.local": ("Other", "Workstation"),
    "_services._dns-sd._udp.local": ("Meta", "DNS-SD service enumeration"),
}

QUERY_SERVICES = (
    "_services._dns-sd._udp.local",
    "_matter._tcp.local",
    "_matterc._udp.local",
    "_matterd._udp.local",
    "_meshcop._udp.local",
    "_hap._tcp.local",
    "_googlecast._tcp.local",
    "_airplay._tcp.local",
    "_raop._tcp.local",
    "_spotify-connect._tcp.local",
    "_ipp._tcp.local",
    "_printer._tcp.local",
)

CATEGORY_ORDER = ("Matter", "Thread", "HomeKit", "Cast", "Other")


def _norm(value: str) -> str:
    return str(value or "").strip().rstrip(".").lower()


def encode_name(name: str) -> bytes:
    out = bytearray()
    for label in str(name or "").strip(".").split("."):
        if not label:
            continue
        raw = label.encode("utf-8", "replace")[:63]
        out.append(len(raw))
        out += raw
    out.append(0)
    return bytes(out)


def decode_name(data: bytes, offset: int) -> tuple[str, int]:
    labels: list[str] = []
    original = offset
    jumped = False
    steps = 0
    length = len(data)
    while offset < length:
        size = data[offset]
        if size == 0:
            offset += 1
            break
        if (size & 0xC0) == 0xC0:
            if offset + 1 >= length:
                raise ValueError("truncated DNS pointer")
            pointer = ((size & 0x3F) << 8) | data[offset + 1]
            if not jumped:
                original = offset + 2
            jumped = True
            offset = pointer
            steps += 1
            if steps > 32:
                raise ValueError("DNS compression loop")
            continue
        offset += 1
        label = data[offset:offset + size]
        if len(label) < size:
            raise ValueError("truncated DNS label")
        labels.append(label.decode("utf-8", "replace"))
        offset += size
        steps += 1
        if steps > 128:
            raise ValueError("DNS name too long")
    return ".".join(labels).rstrip("."), (original if jumped else offset)


def build_query(services=None, qclass: int = 0x8001) -> bytes:
    """Build an mDNS query (PTR questions, QU/unicast-response bit set)."""
    names = list(services or QUERY_SERVICES)
    header = struct.pack("!HHHHHH", 0, 0, len(names), 0, 0, 0)
    body = bytearray()
    for name in names:
        body += encode_name(name)
        body += struct.pack("!HH", 12, qclass)  # PTR, IN | QU
    return header + bytes(body)


def _parse_txt(raw: bytes) -> list[str]:
    out: list[str] = []
    offset = 0
    while offset < len(raw):
        size = raw[offset]
        offset += 1
        chunk = raw[offset:offset + size]
        if len(chunk) < size:
            break
        out.append(chunk.decode("utf-8", "replace"))
        offset += size
    return out


def parse_record(data: bytes, offset: int) -> tuple[dict, int]:
    name, offset = decode_name(data, offset)
    if offset + 10 > len(data):
        raise ValueError("truncated DNS record")
    rtype, rclass, ttl, rdlen = struct.unpack_from("!HHIH", data, offset)
    offset += 10
    end = offset + rdlen
    if end > len(data):
        raise ValueError("truncated DNS rdata")
    start = offset
    value = None
    if rtype == 1 and rdlen == 4:  # A
        value = socket.inet_ntoa(data[start:end])
    elif rtype == 28 and rdlen == 16:  # AAAA
        value = socket.inet_ntop(socket.AF_INET6, data[start:end])
    elif rtype == 12:  # PTR
        value = decode_name(data, start)[0]
    elif rtype == 33 and rdlen >= 6:  # SRV
        priority, weight, port = struct.unpack_from("!HHH", data, start)
        target = decode_name(data, start + 6)[0]
        value = {"priority": priority, "weight": weight, "port": port,
                 "target": target}
    elif rtype == 16:  # TXT
        value = _parse_txt(data[start:end])
    record = {
        "name": name,
        "type": rtype,
        "class": rclass & 0x7FFF,
        "ttl": ttl,
        "data": value,
    }
    return record, end


def parse_message(data: bytes) -> dict:
    """Parse an mDNS response into header counts and resource records."""
    if len(data) < 12:
        raise ValueError("short DNS message")
    ident, flags, qdcount, ancount, nscount, arcount = struct.unpack_from(
        "!HHHHHH", data, 0)
    offset = 12
    for _ in range(qdcount):
        _name, offset = decode_name(data, offset)
        offset += 4
        if offset > len(data):
            raise ValueError("truncated DNS question")
    records: list[dict] = []
    for _ in range(min(MAX_RECORDS, ancount + nscount + arcount)):
        try:
            record, offset = parse_record(data, offset)
        except ValueError:
            break
        records.append(record)
    return {
        "id": ident,
        "flags": flags,
        "answers": ancount,
        "authority": nscount,
        "additional": arcount,
        "records": records,
    }


@dataclass
class ServiceRecord:
    name: str
    service: str
    category: str = "Other"
    label: str = ""
    host: str = ""
    port: int = 0
    ipv4: list[str] = field(default_factory=list)
    ipv6: list[str] = field(default_factory=list)
    txt: dict[str, str] = field(default_factory=dict)
    raw_txt: list[str] = field(default_factory=list)
    priority: int = 0
    weight: int = 0

    def __post_init__(self) -> None:
        privacy.register_ssid(self.name)
        if not self.label:
            self.label = service_label(self.service)
        if not self.category:
            self.category = service_category(self.service)

    @property
    def address(self) -> str:
        if self.ipv4:
            return self.ipv4[0]
        if self.ipv6:
            return self.ipv6[0]
        return self.host

    @property
    def txt_brief(self) -> str:
        if not self.txt:
            return ""
        return " ".join(f"{key}={value}" for key, value in list(self.txt.items())[:3])

    @property
    def detail(self) -> str:
        address = self.address or "?"
        port = f":{self.port}" if self.port else ""
        bits = [self.label, f"{address}{port}"]
        if self.txt_brief:
            bits.append(self.txt_brief[:42])
        return " · ".join(bits)

    @property
    def display(self) -> str:
        return self.name or self.service or "service"

    def as_dict(self) -> dict:
        return asdict(self)


def service_catalog(service: str) -> tuple[str, str] | None:
    key = _norm(service)
    if key in SERVICE_CATALOG:
        return SERVICE_CATALOG[key]
    for known, value in SERVICE_CATALOG.items():
        if key.endswith(known) or known.endswith(key):
            return value
    return None


def service_category(service: str) -> str:
    row = service_catalog(service)
    return row[0] if row else "Other"


def service_label(service: str) -> str:
    row = service_catalog(service)
    if row:
        return row[1]
    key = _norm(service)
    if key.startswith("_"):
        parts = [part for part in key.split(".") if part and part != "local"]
        if parts:
            name = parts[0].strip("_")
            proto = parts[1].strip("_") if len(parts) > 1 else ""
            return (name.upper() + (f" over {proto.upper()}" if proto else ""))
    return service or "Service"


def _derive_service(instance: str, known_services: list[str]) -> str:
    key = _norm(instance)
    for service in known_services:
        if key.endswith("." + _norm(service)) or key == _norm(service):
            return service
    for service in SERVICE_CATALOG:
        if key.endswith("." + service):
            return service
    # Fall back to the last two labels (for example _foo._tcp.local).
    parts = key.split(".")
    if len(parts) >= 3 and parts[-2] in ("tcp", "udp") and parts[-1] == "local":
        return f"_{parts[-3]}._{parts[-2]}.local"
    return ""


def parse_txt_dict(values: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in values or []:
        if not isinstance(item, str):
            continue
        if "=" in item:
            key, value = item.split("=", 1)
            out[key.strip()] = value.strip()
        elif item:
            out[item.strip()] = ""
    return out


def build_services(records: list[dict]) -> list[ServiceRecord]:
    """Turn parsed DNS records into service instances with host and TXT."""
    services: dict[str, ServiceRecord] = {}
    hosts: dict[str, dict[str, list[str]]] = {}
    known_services = list(SERVICE_CATALOG)

    def ensure(instance: str, service: str = "") -> ServiceRecord:
        key = _norm(instance)
        row = services.get(key)
        if row is None:
            resolved = service or _derive_service(instance, known_services)
            row = ServiceRecord(
                name=instance,
                service=resolved,
                category=service_category(resolved) if resolved else "Other",
                label=service_label(resolved) if resolved else "Service",
            )
            services[key] = row
        elif service and not row.service:
            row.service = service
            row.category = service_category(service)
            row.label = service_label(service)
        return row

    for rec in records or []:
        rtype = rec.get("type")
        name = str(rec.get("name") or "")
        value = rec.get("data")
        if rtype == 12 and isinstance(value, str):
            if _norm(name) == "_services._dns-sd._udp.local":
                continue
            ensure(value, name)
        elif rtype == 33 and isinstance(value, dict):
            row = ensure(name)
            row.host = str(value.get("target") or "")
            row.port = int(value.get("port") or 0)
            row.priority = int(value.get("priority") or 0)
            row.weight = int(value.get("weight") or 0)
        elif rtype == 16 and isinstance(value, list):
            row = ensure(name)
            row.raw_txt = list(value)
            row.txt = parse_txt_dict(value)
        elif rtype in (1, 28) and isinstance(value, str):
            entry = hosts.setdefault(_norm(name), {"v4": [], "v6": []})
            bucket = "v4" if rtype == 1 else "v6"
            if value not in entry[bucket]:
                entry[bucket].append(value)

    for row in services.values():
        if _norm(row.service) == "_services._dns-sd._udp.local":
            continue
        address = hosts.get(_norm(row.host)) if row.host else None
        if address:
            row.ipv4 = list(address["v4"])
            row.ipv6 = list(address["v6"])

    # Materialise host-only entries (A/AAAA without PTR/SRV) as Other services.
    seen_hosts = {_norm(row.host) for row in services.values() if row.host}
    for host, address in hosts.items():
        if host in seen_hosts:
            continue
        row = ServiceRecord(name=host, service="", category="Other",
                            label="Host", host=host,
                            ipv4=list(address["v4"]), ipv6=list(address["v6"]))
        services[host] = row

    rows = [row for row in services.values()
            if _norm(row.service) != "_services._dns-sd._udp.local"]
    rows.sort(key=lambda row: (
        CATEGORY_ORDER.index(row.category) if row.category in CATEGORY_ORDER else 9,
        row.name.lower(), row.service.lower()))
    return rows


def discover(timeout: float = 3.0, services=None, log=None
             ) -> tuple[list[ServiceRecord], str]:
    """Send one mDNS query burst (confirmed by caller) and parse replies."""
    query = build_query(services)
    packets = 0
    records: list[dict] = []
    error = ""
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM,
                             socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except (AttributeError, OSError):
            pass
        sock.bind(("", 0))
        try:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                            struct.pack("4s4s", socket.inet_aton(MDNS_ADDR),
                                        socket.inet_aton("0.0.0.0")))
        except OSError:
            pass
        sock.settimeout(0.4)
        sock.sendto(query, (MDNS_ADDR, MDNS_PORT))
        if log is not None:
            log(f"# mDNS query: {len(services or QUERY_SERVICES)} services")
        deadline = time.monotonic() + max(1.0, min(15.0, timeout))
        quiet_until = time.monotonic() + 1.0
        while time.monotonic() < deadline and time.monotonic() < quiet_until:
            try:
                data, _addr = sock.recvfrom(9000)
            except socket.timeout:
                continue
            except OSError as exc:
                error = str(exc)
                break
            packets += 1
            try:
                message = parse_message(data)
            except ValueError:
                continue
            records.extend(message.get("records") or [])
            quiet_until = min(deadline, time.monotonic() + 0.6)
            if len(records) > MAX_RECORDS:
                records = records[:MAX_RECORDS]
                break
    except OSError as exc:
        error = str(exc)
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    rows = build_services(records)
    if log is not None:
        log(f"+ {packets} mDNS packet(s) · {len(rows)} service(s)")
    return rows, error


def sim_services() -> list[ServiceRecord]:
    return [
        ServiceRecord(
            name="Cinder Light 8C4F._matterc._udp.local",
            service="_matterc._udp.local", category="Matter",
            label="Matter commissionable", host="cinder-light.local",
            port=5540, ipv4=["192.168.1.50"],
            txt={"D": "3840", "VP": "0xFFF1+8001", "CM": "1",
                 "DT": "0x0101", "DN": "Cinder Light"},
        ),
        ServiceRecord(
            name="OpenThread BorderRouter._meshcop._udp.local",
            service="_meshcop._udp.local", category="Thread",
            label="Thread Border Router / MeshCoP", host="otbr.local",
            port=49191, ipv4=["192.168.1.2"],
            txt={"nn": "FieldNet", "xp": "a1b2c3d4e5f60718",
                 "tv": "1.4.0", "vo": "OpenThread"},
        ),
        ServiceRecord(
            name="Front Door._hap._tcp.local",
            service="_hap._tcp.local", category="HomeKit",
            label="HomeKit Accessory", host="frontdoor.local",
            port=51827, ipv4=["192.168.1.60"],
            txt={"md": "Cinder Lock", "pv": "1.1", "sf": "1", "ci": "6"},
        ),
        ServiceRecord(
            name="Living Room._googlecast._tcp.local",
            service="_googlecast._tcp.local", category="Cast",
            label="Google Cast", host="chromecast.local",
            port=8009, ipv4=["192.168.1.70"],
            txt={"md": "Chromecast", "fn": "Living Room", "id": "abc123"},
        ),
        ServiceRecord(
            name="Office Printer._ipp._tcp.local",
            service="_ipp._tcp.local", category="Other",
            label="IPP printer", host="printer.local",
            port=631, ipv4=["192.168.1.80"],
            txt={"ty": "Office Printer", "rp": "printers/default"},
        ),
    ]


def summary(rows: list[ServiceRecord]) -> dict:
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.category] = counts.get(row.category, 0) + 1
    return {
        "total": len(rows),
        "matter": counts.get("Matter", 0),
        "thread": counts.get("Thread", 0),
        "homekit": counts.get("HomeKit", 0),
        "cast": counts.get("Cast", 0),
        "other": counts.get("Other", 0),
        "counts": counts,
    }


def discover_dir(paths) -> Path:
    root = Path(paths.data) / "loot" / "iot"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return root


def save_discovery(paths, rows: list[ServiceRecord]) -> Path:
    root = discover_dir(paths)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = root / f"discovery-{stamp}.json"
    suffix = 1
    while path.exists():
        suffix += 1
        path = root / f"discovery-{stamp}-{suffix}.json"
    payload = {
        "time": dt.datetime.now().isoformat(timespec="seconds"),
        "summary": summary(rows),
        "services": [row.as_dict() for row in rows],
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def lines(rows: list[ServiceRecord]) -> list[str]:
    stats = summary(rows)
    out = [
        "# IoT / Matter / mDNS discovery",
        f"services : {stats['total']}",
        (f"matter   : {stats['matter']}  thread: {stats['thread']}  "
         f"homekit: {stats['homekit']}  cast: {stats['cast']}  "
         f"other: {stats['other']}"),
        "",
    ]
    for category in CATEGORY_ORDER:
        group = [row for row in rows if row.category == category]
        if not group:
            continue
        out.append(f"## {category}")
        for row in group:
            out.append(f"{row.name}")
            out.append(f"    service {row.service or '-'} · {row.label}")
            out.append(f"    host    {row.host or '-'}  "
                       f"ip {', '.join(row.ipv4 + row.ipv6) or '-'}  "
                       f"port {row.port or '-'}")
            if row.txt:
                out.append("    txt     " + " ".join(
                    f"{key}={value}" for key, value in row.txt.items()))
            out.append("")
    if not rows:
        out.append("No mDNS services captured. Some networks block multicast.")
    return out


def short_status(rows: list[ServiceRecord] | None = None) -> str:
    if rows is None:
        return "mDNS/Thread"
    stats = summary(rows)
    return f"{stats['total']} services"


def capability() -> tuple[str, str]:
    return "ready", "mDNS DNS-SD query + parser; no extra hardware"
