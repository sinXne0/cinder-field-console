"""Passive capture intelligence from a MITM pcap with ``tshark``.

The ARP poison console can write a pcap but reading it on a 320x170 screen is
not practical.  This module turns one capture into a small JSON summary of the
things that help the next step: DNS names, TLS SNI, HTTP hosts/requests,
JA3/JA3S fingerprints and the clients that produced them.  Nothing is
decrypted and no traffic is generated; tshark only reads a file under loot.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .capability import tool
from .mitm import loot_dir

FIELDS = (
    "frame.time_epoch",
    "ip.src",
    "ip.dst",
    "tcp.srcport",
    "tcp.dstport",
    "udp.dstport",
    "dns.qry.name",
    "tls.handshake.extensions_server_name",
    "http.request.method",
    "http.request.full_uri",
    "http.request.uri",
    "http.host",
    "http.user_agent",
    "tls.handshake.ja3",
    "tls.handshake.ja3s",
)

MAX_NAMES = 500
MAX_URLS = 1000
MAX_HASHES = 500
MAX_CLIENTS = 500


class CaptureIntelError(Exception):
    """A user-facing reason intelligence could not be extracted."""


def available() -> bool:
    return tool("tshark") is not None


def captures(paths) -> list[Path]:
    """Pcap files under the MITM loot folder, newest first."""
    root = loot_dir(paths)
    rows: list[Path] = []
    try:
        for path in root.glob("*.pcap"):
            try:
                if path.is_file() and not path.is_symlink():
                    rows.append(path)
            except OSError:
                continue
    except OSError:
        return []

    def mtime(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    rows.sort(key=mtime, reverse=True)
    return rows


def _scoped(path, paths) -> Path:
    base = loot_dir(paths).resolve()
    candidate = Path(path)
    try:
        resolved = candidate.resolve()
    except OSError as exc:
        raise CaptureIntelError(f"cannot resolve the capture: {exc}") from exc
    if resolved != base and base not in resolved.parents:
        raise CaptureIntelError("capture is outside the MITM loot folder")
    if not resolved.is_file():
        raise CaptureIntelError("capture file no longer exists")
    return resolved


def tshark_argv(path) -> list[str]:
    argv = ["tshark", "-r", str(path), "-n", "-T", "fields",
            "-E", "separator=/t", "-E", "occurrence=f"]
    for name in FIELDS:
        argv += ["-e", name]
    return argv


@dataclass
class Intel:
    """Aggregated fields from one tshark pass."""

    packets: int = 0
    dns: Counter = field(default_factory=Counter)
    sni: Counter = field(default_factory=Counter)
    hosts: Counter = field(default_factory=Counter)
    ja3: dict = field(default_factory=dict)
    ja3s: dict = field(default_factory=dict)
    urls: dict = field(default_factory=dict)
    clients: dict = field(default_factory=dict)
    overflow: bool = False

    def _client(self, src: str) -> dict:
        row = self.clients.get(src)
        if row is None:
            if len(self.clients) >= MAX_CLIENTS:
                self.overflow = True
                row = {"packets": 0, "dns": set(), "sni": set(), "hosts": set()}
            else:
                row = self.clients.setdefault(
                    src, {"packets": 0, "dns": set(), "sni": set(),
                          "hosts": set()})
        row["packets"] += 1
        return row

    def _fingerprint(self, store: dict, value: str, src: str) -> None:
        row = store.get(value)
        if row is None:
            if len(store) >= MAX_HASHES:
                self.overflow = True
                return
            row = store[value] = {"hash": value, "count": 0, "clients": set()}
        row["count"] += 1
        if src and len(row["clients"]) < 50:
            row["clients"].add(src)

    def add_line(self, line: str) -> bool:
        text = line.rstrip("\r\n")
        if not text:
            return False
        parts = text.split("\t")
        if not parts[0].strip():
            return False
        if len(parts) < len(FIELDS):
            parts += [""] * (len(FIELDS) - len(parts))
        row = dict(zip(FIELDS, parts))
        self.packets += 1

        src = row["ip.src"].strip()
        client = self._client(src) if src else None

        name = row["dns.qry.name"].strip()
        if name:
            self.dns[name] += 1
            if client is not None:
                client["dns"].add(name)

        sni = row["tls.handshake.extensions_server_name"].strip()
        if sni:
            self.sni[sni] += 1
            if client is not None:
                client["sni"].add(sni)

        ja3 = row["tls.handshake.ja3"].strip()
        if ja3:
            self._fingerprint(self.ja3, ja3, src)
        ja3s = row["tls.handshake.ja3s"].strip()
        if ja3s:
            self._fingerprint(self.ja3s, ja3s, src)

        method = row["http.request.method"].strip()
        host = row["http.host"].strip()
        uri = row["http.request.uri"].strip()
        full = row["http.request.full_uri"].strip()
        if host:
            self.hosts[host] += 1
            if client is not None:
                client["hosts"].add(host)
        if method:
            url = full or (f"http://{host}{uri}" if host and uri else uri)
            if url:
                key = (src, method, url)
                entry = self.urls.get(key)
                if entry is None:
                    if len(self.urls) >= MAX_URLS:
                        self.overflow = True
                    else:
                        self.urls[key] = {
                            "client": src,
                            "method": method,
                            "url": url,
                            "host": host,
                            "agent": row["http.user_agent"].strip(),
                            "count": 1,
                        }
                else:
                    entry["count"] += 1
        return True

    # -- output ---------------------------------------------------------
    @staticmethod
    def _top(counter: Counter) -> list[dict]:
        return [{"name": name, "count": count}
                for name, count in counter.most_common(MAX_NAMES)]

    def as_dict(self, source: Path) -> dict:
        ja3 = sorted(self.ja3.values(), key=lambda row: row["count"],
                     reverse=True)
        ja3s = sorted(self.ja3s.values(), key=lambda row: row["count"],
                      reverse=True)
        for rows in (ja3, ja3s):
            for row in rows:
                row["clients"] = sorted(row["clients"])
        urls = sorted(self.urls.values(), key=lambda row: row["count"],
                      reverse=True)
        clients = []
        for ip, row in sorted(self.clients.items(),
                              key=lambda item: item[1]["packets"],
                              reverse=True):
            clients.append({
                "ip": ip,
                "packets": row["packets"],
                "dns": sorted(row["dns"])[:20],
                "sni": sorted(row["sni"])[:20],
                "hosts": sorted(row["hosts"])[:20],
            })
        return {
            "source": str(source),
            "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
            "packets": self.packets,
            "dns": self._top(self.dns),
            "tls": {
                "sni": self._top(self.sni),
                "ja3": ja3,
                "ja3s": ja3s,
            },
            "http": {
                "hosts": self._top(self.hosts),
                "requests": urls,
            },
            "clients": clients,
            "overflow": self.overflow,
        }


def parse_text(text: str) -> Intel:
    """Parse already-collected tshark field output (useful for tests)."""
    intel = Intel()
    for line in str(text or "").splitlines():
        intel.add_line(line)
    return intel


def format_lines(intel: dict, limit: int = 12) -> list[str]:
    """Human-readable summary for the job log and the intel screen."""
    dns = list(intel.get("dns") or [])
    tls = intel.get("tls") or {}
    sni = list(tls.get("sni") or [])
    ja3 = list(tls.get("ja3") or [])
    ja3s = list(tls.get("ja3s") or [])
    http = intel.get("http") or {}
    hosts = list(http.get("hosts") or [])
    requests = list(http.get("requests") or [])
    clients = list(intel.get("clients") or [])
    rows = [
        "# capture intel",
        f"source   {intel.get('source', '')}",
        f"packets  {intel.get('packets', 0)}",
        f"clients  {len(clients)}",
        f"dns      {len(dns)} names",
        f"sni      {len(sni)} names",
        f"http     {len(hosts)} hosts · {len(requests)} requests",
        f"ja3      {len(ja3)} fingerprints · {len(ja3s)} ja3s",
    ]
    if intel.get("file"):
        rows.append(f"intel    {intel['file']}")
    sections = [
        ("dns queries", dns, "name"),
        ("tls server names", sni, "name"),
        ("http hosts", hosts, "name"),
    ]
    for title, entries, key in sections:
        if not entries:
            continue
        rows += ["", f"# {title}"]
        for entry in entries[:limit]:
            rows.append(f"{entry.get(key, '')}  ({entry.get('count', 0)})")
        if len(entries) > limit:
            rows.append(f"... {len(entries) - limit} more")
    if ja3:
        rows += ["", "# ja3"]
        for entry in ja3[:limit]:
            rows.append(f"{entry.get('hash', '')}  ({entry.get('count', 0)})")
        if len(ja3) > limit:
            rows.append(f"... {len(ja3) - limit} more")
    if requests:
        rows += ["", "# http requests"]
        for entry in requests[:limit]:
            rows.append(f"{entry.get('method', '')} {entry.get('url', '')}"
                        f"  ({entry.get('count', 0)})")
        if len(requests) > limit:
            rows.append(f"... {len(requests) - limit} more")
    if clients:
        rows += ["", "# clients"]
        for entry in clients[:limit]:
            rows.append(f"{entry.get('ip', '')}  "
                        f"{entry.get('packets', 0)} packets")
        if len(clients) > limit:
            rows.append(f"... {len(clients) - limit} more")
    if intel.get("overflow"):
        rows += ["", "!some values were capped; the JSON has the full top list"]
    return rows


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _kill(proc: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except OSError:
        try:
            proc.terminate()
        except OSError:
            return
    try:
        proc.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass


def analyze(job, pcap, paths, timeout: float = 120.0) -> dict | None:
    """Run tshark over one loot pcap, write ``intel-<stamp>.json`` and return it."""
    if not available():
        raise CaptureIntelError("tshark is missing (install tshark)")
    path = _scoped(pcap, paths)
    argv = tshark_argv(path)
    job.log("$ " + " ".join(argv))
    intel = Intel()
    try:
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
            bufsize=1,
            errors="replace",
            start_new_session=True,
        )
    except OSError as exc:
        raise CaptureIntelError(f"cannot start tshark: {exc}") from exc

    errors: list[str] = []

    def drain() -> None:
        try:
            assert proc.stderr is not None
            for raw in proc.stderr:
                line = raw.rstrip()
                if line:
                    errors.append(line)
                    if len(errors) > 40:
                        del errors[0]
        except (OSError, ValueError):
            return

    reader = threading.Thread(target=drain, daemon=True,
                              name="cinder-tshark-stderr")
    reader.start()
    deadline = time.monotonic() + timeout
    code = None
    watch_stop = threading.Event()
    timed_out = {"value": False}

    def _done() -> bool:
        poll = getattr(proc, "poll", None)
        if callable(poll):
            return poll() is not None
        return getattr(proc, "returncode", None) is not None

    def watch() -> None:
        while not watch_stop.wait(0.2):
            if _done():
                return
            if job.cancel_event.is_set():
                _kill(proc)
                return
            if time.monotonic() > deadline:
                timed_out["value"] = True
                _kill(proc)
                return

    watcher = threading.Thread(target=watch, daemon=True,
                               name="cinder-tshark-watch")
    watcher.start()
    try:
        assert proc.stdout is not None
        for raw in proc.stdout:
            if job.cancel_event.is_set():
                _kill(proc)
                job.log("!cancelled")
                return None
            if timed_out["value"] or time.monotonic() > deadline:
                _kill(proc)
                raise CaptureIntelError(
                    f"tshark timed out after {int(timeout)}s")
            if intel.add_line(raw) and intel.packets % 500 == 0:
                job.log(f"# parsed {intel.packets} packets")
                job.progress(0.5, f"{intel.packets} packets")
        code = proc.wait(timeout=5)
        if timed_out["value"]:
            raise CaptureIntelError(
                f"tshark timed out after {int(timeout)}s")
        if job.cancel_event.is_set():
            job.log("!cancelled")
            return None
    finally:
        watch_stop.set()
        watcher.join(timeout=1)
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except OSError:
            pass
        reader.join(timeout=1)
        if not _done():
            _kill(proc)

    if code not in (0, None):
        detail = errors[-1] if errors else f"exit {code}"
        if not intel.packets:
            raise CaptureIntelError(f"tshark failed: {detail}")
        job.log(f"!tshark exited {code}; parsed partial capture")

    result = intel.as_dict(path)
    out = loot_dir(paths) / f"intel-{_stamp()}.json"
    try:
        out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        os.chmod(out, 0o600)
    except OSError as exc:
        raise CaptureIntelError(f"cannot write {out}: {exc}") from exc
    result["file"] = str(out)
    for line in format_lines(result):
        job.log(line)
    job.log(f"+ wrote {out}")
    return result
