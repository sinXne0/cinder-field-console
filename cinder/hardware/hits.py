"""Turn dsniff/urlsnarf harvest text into deduplicated, searchable hits.

The MITM harvest feed is a wall of protocol lines.  This module pairs cleartext
``USER``/``PASS`` output, decodes HTTP Basic logins and parses urlsnarf's common
log lines so the console can show credentials and URLs with counts and hosts.
It never talks to the network and never invents a credential from ambiguous
text.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .mitm import loot_dir

MAX_CREDENTIALS = 500
MAX_URLS = 1000

PREFIX_RE = re.compile(r"^\[(?:dsniff|url|dns)\]\s?", re.IGNORECASE)
URL_RE = re.compile(
    r"^(?P<client>\d{1,3}(?:\.\d{1,3}){3})\s+-\s+-\s+\[[^\]]*\]\s+"
    r'"(?P<method>[A-Z]+)\s+(?P<url>\S+)',
)
CONN_RE = re.compile(
    r"(?P<src>\d{1,3}(?:\.\d{1,3}){3})(?:\.(?P<srcport>\d+))?\s*->\s*"
    r"(?P<dst>\d{1,3}(?:\.\d{1,3}){3})(?:\.(?P<dstport>\d+))?"
    r"(?:\s+\((?P<proto>[^)]+)\))?",
)
USER_RE = re.compile(r"^(?:USER|USERNAME|LOGIN)\s+(.+)$", re.IGNORECASE)
USER_COLON_RE = re.compile(r"^(?:USER|USERNAME|LOGIN)\s*[:=]\s*(.+)$", re.IGNORECASE)
PASS_RE = re.compile(r"^(?:PASS|PASSWORD|PWD)\s+(.+)$", re.IGNORECASE)
PASS_COLON_RE = re.compile(r"^(?:PASS|PASSWORD|PWD)\s*[:=]\s*(.+)$", re.IGNORECASE)
BASIC_RE = re.compile(r"Authorization:\s*Basic\s+([A-Za-z0-9+/=]{4,})", re.IGNORECASE)
USERINFO_RE = re.compile(r"(?P<scheme>[a-z][a-z0-9+.-]*)://"
                         r"(?P<user>[^/\s:@]+):(?P<password>[^/\s@]+)@",
                         re.IGNORECASE)

PORTS = {
    21: "ftp", 23: "telnet", 25: "smtp", 80: "http", 110: "pop3",
    143: "imap", 161: "snmp", 162: "snmp", 194: "irc", 389: "ldap",
    443: "https", 587: "smtp", 3128: "http", 6667: "irc", 6697: "irc",
    8000: "http", 8080: "http", 8443: "https",
}


def _clean(line: str) -> str:
    return PREFIX_RE.sub("", str(line).strip())


def protocol_for_port(port: int) -> str:
    return PORTS.get(int(port or 0), "")


@dataclass
class Credential:
    user: str
    password: str
    protocol: str = ""
    client: str = ""
    host: str = ""
    port: int = 0
    count: int = 1

    @property
    def endpoint(self) -> str:
        if not self.host:
            return ""
        port = f":{self.port}" if self.port else ""
        client = f"{self.client} -> " if self.client else ""
        return f"{client}{self.host}{port}"


@dataclass
class UrlHit:
    client: str
    method: str
    url: str
    host: str = ""
    status: str = ""
    agent: str = ""
    count: int = 1


@dataclass
class Hits:
    credentials: list[Credential] = field(default_factory=list)
    urls: list[UrlHit] = field(default_factory=list)
    hosts: Counter = field(default_factory=Counter)
    protocols: Counter = field(default_factory=Counter)
    truncated: bool = False

    def __bool__(self) -> bool:
        return bool(self.credentials or self.urls)


def _host_of(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def parse(lines, target: str = "") -> Hits:
    """Parse harvest lines in order, pairing USER with the next PASS."""
    hits = Hits()
    cred_index: dict = {}
    url_index: dict = {}
    pending_user = ""
    current = {"client": "", "host": "", "port": 0, "protocol": ""}

    def allowed(client: str) -> bool:
        return not target or (bool(client) and client == target)

    def add_credential(user: str, password: str, protocol: str = "",
                       client: str = "", host: str = "", port: int = 0) -> None:
        if not user or not password:
            return
        key = (user, password, protocol)
        row = cred_index.get(key)
        if row is None:
            if len(hits.credentials) >= MAX_CREDENTIALS:
                hits.truncated = True
                return
            row = Credential(user=user, password=password, protocol=protocol,
                             client=client, host=host, port=port)
            cred_index[key] = row
            hits.credentials.append(row)
        else:
            row.count += 1
        if host:
            hits.hosts[host] += 1
        if protocol:
            hits.protocols[protocol] += 1

    for raw in lines:
        line = _clean(raw)
        if not line:
            continue
        if line.startswith("[cred]"):
            try:
                data = json.loads(line[6:].strip())
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            try:
                port = int(float(data.get("port", 0) or 0))
            except (TypeError, ValueError, OverflowError):
                port = 0
            client = str(data.get("client", "") or "")
            if not allowed(client):
                continue
            add_credential(
                str(data.get("user", "")), str(data.get("password", "")),
                str(data.get("protocol", "")), client,
                str(data.get("host", "")), port)
            continue
        match = CONN_RE.search(line)
        if match and "->" in line:
            current = {
                "client": match.group("src") or "",
                "host": match.group("dst") or "",
                "port": int(match.group("dstport") or 0),
                "protocol": (match.group("proto") or "").lower(),
            }
            pending_user = ""
            if not current["protocol"]:
                current["protocol"] = protocol_for_port(current["port"])
            continue

        match = URL_RE.match(line)
        if match:
            url = match.group("url")
            client = match.group("client")
            if not allowed(client):
                continue
            host = _host_of(url)
            key = (client, match.group("method"), url)
            row = url_index.get(key)
            if row is None:
                if len(hits.urls) >= MAX_URLS:
                    hits.truncated = True
                else:
                    row = UrlHit(client=client, method=match.group("method"),
                                 url=url, host=host)
                    url_index[key] = row
                    hits.urls.append(row)
            else:
                row.count += 1
            if host:
                hits.hosts[host] += 1
            for info in USERINFO_RE.finditer(url):
                add_credential(info.group("user"), info.group("password"),
                               info.group("scheme").lower(), client, host)
            continue

        match = BASIC_RE.search(line)
        if match:
            try:
                decoded = base64.b64decode(match.group(1), validate=True)
                user, _, password = decoded.decode("utf-8").partition(":")
            except (binascii.Error, UnicodeDecodeError, ValueError):
                continue
            if user and password and allowed(current["client"]):
                add_credential(user, password, current["protocol"] or "http",
                               current["client"], current["host"],
                               current["port"])
            continue

        match = USER_RE.match(line) or USER_COLON_RE.match(line)
        if match:
            pending_user = match.group(1).strip()
            continue
        match = PASS_RE.match(line) or PASS_COLON_RE.match(line)
        if match:
            password = match.group(1).strip()
            if pending_user and password and allowed(current["client"]):
                add_credential(pending_user, password, current["protocol"],
                               current["client"], current["host"],
                               current["port"])
            pending_user = ""
            continue

    hits.credentials.sort(key=lambda row: (row.protocol, row.host, row.user))
    hits.urls.sort(key=lambda row: (row.host, row.url))
    return hits


def summary(hits: Hits) -> str:
    return (f"{len(hits.credentials)} credentials · "
            f"{len(hits.urls)} URLs · {len(hits.hosts)} hosts")


def as_dict(hits: Hits, target: str = "") -> dict:
    return {
        "target": target,
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "credentials": [
            {"user": row.user, "password": row.password,
             "protocol": row.protocol, "client": row.client,
             "host": row.host, "port": row.port, "count": row.count}
            for row in hits.credentials
        ],
        "urls": [
            {"client": row.client, "method": row.method, "url": row.url,
             "host": row.host, "count": row.count}
            for row in hits.urls
        ],
        "hosts": [{"name": name, "count": count}
                  for name, count in hits.hosts.most_common(200)],
        "protocols": [{"name": name, "count": count}
                      for name, count in hits.protocols.most_common(50)],
        "truncated": hits.truncated,
    }


def save(paths, hits: Hits, target: str = "") -> Path:
    """Write the triage result under the MITM loot folder as mode 0600."""
    root = loot_dir(paths)
    path = root / f"hits-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(as_dict(hits, target), indent=2) + "\n",
                    encoding="utf-8")
    os.chmod(path, 0o600)
    return path


def detail_lines(hits: Hits, kind: str, index: int) -> list[str]:
    """Full text for one credential or URL selected on the hits screen."""
    if kind == "cred" and 0 <= index < len(hits.credentials):
        row = hits.credentials[index]
        return [
            "# cleartext credential",
            f"user       {row.user}",
            f"password   {row.password}",
            f"protocol   {row.protocol or 'unknown'}",
            f"client     {row.client or '-'}",
            f"server     {row.host or '-'}",
            f"port       {row.port or '-'}",
            f"endpoint   {row.endpoint or '-'}",
            f"seen       {row.count}",
        ]
    if kind == "url" and 0 <= index < len(hits.urls):
        row = hits.urls[index]
        return [
            "# http request",
            f"client     {row.client or '-'}",
            f"method     {row.method}",
            f"url        {row.url}",
            f"host       {row.host or '-'}",
            f"seen       {row.count}",
        ]
    return ["# no hit selected"]
