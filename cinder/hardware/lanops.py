"""Ethernet LAN operations.

Everything here is for an authorized LAN.  The module keeps the active work on
the wired interface, uses the same scope/confirmation policy as the Wi-Fi
tools, and writes output under ``/var/lib/cinder/loot/lanops``.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from ..jobs import stream_command
from .capability import run, tool

TOOLS = ("arp-scan", "nmap", "enum4linux", "responder", "tcpdump", "nxc")
CAPTURE_LIMIT_BYTES = 256 * 1024 * 1024
_VIRTUAL = ("lo", "docker", "br-", "veth", "virbr", "tailscale", "tun", "tap",
            "zt", "wg")


def _read(path: str, default: str = "") -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return default


def _ip_json(*args: str) -> list[dict]:
    rc, out, _ = run(["ip", "-j", *args], timeout=5)
    if rc != 0 or not out.strip():
        return []
    try:
        data = json.loads(out)
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def _wireless(name: str) -> bool:
    return (Path(f"/sys/class/net/{name}/wireless").exists()
            or name.startswith(("wlan", "wlp", "wlx")))


def _virtual(name: str) -> bool:
    return name in _VIRTUAL or name.startswith(_VIRTUAL)


def ethernet_ifaces() -> list[str]:
    """Wired interfaces, in preference order (carrier + IPv4 first)."""
    rows = []
    for row in _ip_json("link"):
        name = str(row.get("ifname", ""))
        if not name or row.get("link_type") != "ether":
            continue
        if _wireless(name) or _virtual(name):
            continue
        if not (Path(f"/sys/class/net/{name}/device").exists()
                or name.startswith("eth")):
            continue
        carrier = _read(f"/sys/class/net/{name}/carrier", "0") == "1"
        has_ip = any(info.get("family") == "inet"
                     for info in _addr_rows(name))
        rows.append((not carrier, not has_ip, not name.startswith("eth"), name))
    return [row[-1] for row in sorted(rows)]


def _addr_rows(name: str) -> list[dict]:
    for row in _ip_json("addr", "show", "dev", name):
        if row.get("ifname") == name:
            return list(row.get("addr_info") or [])
    return []


def _default_route() -> dict:
    rows = _ip_json("route", "show", "default")
    return rows[0] if rows else {}


def status(name: str | None = None) -> dict:
    names = ethernet_ifaces()
    if name is None:
        name = names[0] if names else ""
    route = _default_route()
    if not name:
        return {
            "name": "", "carrier": False, "operstate": "missing",
            "mac": "", "ipv4": "", "prefix": 0, "cidr": "",
            "network": "", "gateway": "", "default": False,
            "driver": "", "speed": "", "detail": "no Ethernet interface",
        }
    addr = next((row for row in _addr_rows(name)
                 if row.get("family") == "inet"), {})
    ipv4 = str(addr.get("local", ""))
    prefix = int(addr.get("prefixlen", 0) or 0)
    cidr = f"{ipv4}/{prefix}" if ipv4 else ""
    network = ""
    if ipv4:
        try:
            network = str(ipaddress.ip_interface(cidr).network)
        except ValueError:
            network = ""
    carrier = _read(f"/sys/class/net/{name}/carrier", "0") == "1"
    operstate = _read(f"/sys/class/net/{name}/operstate", "unknown")
    mac = _read(f"/sys/class/net/{name}/address")
    speed = _read(f"/sys/class/net/{name}/speed")
    driver = ""
    try:
        driver = Path(os.path.realpath(
            f"/sys/class/net/{name}/device/driver")).name
    except OSError:
        pass
    detail = f"{name} {ipv4}/{prefix}" if ipv4 else f"{name} no IPv4"
    if not carrier:
        detail = f"{name} no carrier"
    return {
        "name": name,
        "carrier": carrier,
        "operstate": operstate,
        "mac": mac,
        "ipv4": ipv4,
        "prefix": prefix,
        "cidr": cidr,
        "network": network,
        "gateway": str(route.get("gateway", "")) if route.get("dev") == name else "",
        "default": route.get("dev") == name,
        "driver": driver,
        "speed": speed,
        "detail": detail,
    }


def short_status() -> str:
    st = status()
    if not st["name"]:
        return "no ethernet"
    if not st["carrier"]:
        return "no carrier"
    return st["detail"]


def available() -> dict[str, bool]:
    return {name: tool(name) is not None for name in TOOLS}


def loot_dir(paths) -> Path:
    root = Path(paths.data) / "loot" / "lanops"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return root


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _save(job, paths, stem: str) -> Path:
    target = loot_dir(paths) / f"{stem}-{_stamp()}.txt"
    try:
        target.write_text("\n".join(str(line) for line in job.lines) + "\n",
                          encoding="utf-8")
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    except OSError:
        pass
    return target


def discover_argv(iface: str) -> list[str]:
    return ["arp-scan", "--interface", iface, "--retry=2",
            "--timeout=500", "--localnet"]


def port_scan_argv(target: str, iface: str) -> list[str]:
    return ["nmap", "-sS", "-Pn", "-e", iface, "-T4", "--top-ports", "200",
            "--open", target]


def smb_enum_argv(target: str) -> list[str]:
    return ["enum4linux", "-a", target]


def responder_argv(iface: str, analyze: bool = False) -> list[str]:
    argv = ["responder", "-I", iface, "-v"]
    if analyze:
        argv.append("-A")
    else:
        argv.append("-w")
    return argv


def capture_argv(iface: str, path: Path) -> list[str]:
    return ["tcpdump", "-i", iface, "-nn", "-s0", "-w", str(path)]


def _split_list(text: str) -> list[str]:
    return [item.strip() for item in str(text or "").replace(",", " ").split()
            if item.strip()]


def cred_test_argv(proto: str, target: str, users: list[str],
                   passwords: list[str], domain: str = "") -> list[str]:
    argv = ["nxc", proto, target, "-u", *users, "-p", *passwords,
            "--continue-on-success", "--no-progress"]
    if domain:
        argv += ["-d", domain]
    elif proto == "smb":
        argv.append("--local-auth")
    return argv


def remote_exec_argv(proto: str, target: str, users: list[str],
                     passwords: list[str], command: str,
                     domain: str = "", powershell: bool = False) -> list[str]:
    argv = ["nxc", proto, target, "-u", *users, "-p", *passwords,
            "-X" if powershell else "-x", command, "--no-progress"]
    if domain:
        argv += ["-d", domain]
    elif proto == "smb":
        argv.append("--local-auth")
    return argv


def upload_exec_argv(proto: str, target: str, users: list[str],
                     passwords: list[str], local: str, remote: str,
                     command: str, share: str = "C$",
                     domain: str = "") -> list[str]:
    argv = ["nxc", proto, target, "-u", *users, "-p", *passwords,
            "--put-file", local, remote, "-x", command, "--no-progress"]
    if proto == "smb":
        argv += ["--share", share]
    if domain:
        argv += ["-d", domain]
    elif proto == "smb":
        argv.append("--local-auth")
    return argv


def relay_list_argv(target: str, output: Path) -> list[str]:
    return ["nxc", "smb", target, "--gen-relay-list", str(output),
            "--no-progress"]


def _shown(argv: list[str], secrets: list[str]) -> str:
    hidden = {str(item) for item in secrets if item}
    return " ".join("***" if arg in hidden else arg for arg in argv)


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), 15)
    except OSError:
        try:
            proc.terminate()
        except OSError:
            return
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), 9)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass


def _run_redacted(job, argv: list[str], timeout: float, secrets: list[str],
                  paths, stem: str) -> int:
    """Run a command, redacting passwords from the live log and saved output."""
    job.log("$ " + _shown(argv, secrets))
    env = os.environ.copy()
    env["NO_COLOR"] = "1"
    env["TERM"] = "dumb"
    try:
        proc = subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, text=True, bufsize=1,
            errors="replace", env=env, start_new_session=True)
    except OSError as exc:
        job.log(f"!{argv[0]}: {exc}")
        return 127
    deadline = time.monotonic() + timeout
    watch_stop = threading.Event()
    timed_out = {"value": False}

    def watch() -> None:
        while not watch_stop.wait(0.2):
            if proc.poll() is not None:
                return
            if job.cancel_event.is_set():
                _kill_group(proc)
                return
            if time.monotonic() > deadline:
                timed_out["value"] = True
                _kill_group(proc)
                return

    watcher = threading.Thread(target=watch, daemon=True,
                               name="cinder-lanops-watch")
    watcher.start()
    try:
        assert proc.stdout is not None
        while True:
            line = proc.stdout.readline()
            if line:
                text = re.sub(r"\x1b\[[0-9;]*m", "", line.rstrip())
                for secret in secrets:
                    if secret:
                        text = text.replace(secret, "***")
                job.log(text)
            if job.cancel_event.is_set():
                _kill_group(proc)
                job.log("!cancelled")
                break
            if timed_out["value"]:
                job.log(f"!timed out after {int(timeout)}s")
                break
            if proc.poll() is not None:
                break
            if not line:
                time.sleep(0.02)
    finally:
        watch_stop.set()
        watcher.join(timeout=1.0)
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            _kill_group(proc)
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except OSError:
            pass
    job.log(f"+ saved {_save(job, paths, stem)}")
    return proc.returncode if proc.returncode is not None else 1


def cred_test(job, proto: str, target: str, user: str, password: str,
              domain: str, paths, timeout: float = 180) -> int:
    users = _split_list(user)
    passwords = _split_list(password)
    if tool("nxc") is None:
        job.log("!nxc (NetExec) is not installed")
        return 127
    if not users or not passwords:
        job.log("!username and password are required")
        return 2
    argv = cred_test_argv(proto, target, users, passwords, domain)
    return _run_redacted(job, argv, timeout, passwords, paths,
                         f"cred-{proto}")


def remote_exec(job, proto: str, target: str, user: str, password: str,
                command: str, domain: str, powershell: bool, paths,
                timeout: float = 180) -> int:
    users = _split_list(user)
    passwords = _split_list(password)
    if tool("nxc") is None:
        job.log("!nxc (NetExec) is not installed")
        return 127
    if not users or not passwords or not command.strip():
        job.log("!username, password and command are required")
        return 2
    argv = remote_exec_argv(proto, target, users, passwords, command,
                            domain, powershell)
    return _run_redacted(job, argv, timeout, passwords, paths,
                         f"exec-{proto}")


def upload_exec(job, proto: str, target: str, user: str, password: str,
                local: str, remote: str, command: str, share: str,
                domain: str, paths, timeout: float = 300) -> int:
    users = _split_list(user)
    passwords = _split_list(password)
    if tool("nxc") is None:
        job.log("!nxc (NetExec) is not installed")
        return 127
    if not users or not passwords or not local or not remote or not command.strip():
        job.log("!username, password, local file, remote path and command are required")
        return 2
    if not Path(local).is_file():
        job.log(f"!local payload not found: {local}")
        return 2
    argv = upload_exec_argv(proto, target, users, passwords, local, remote,
                            command, share, domain)
    return _run_redacted(job, argv, timeout, passwords, paths,
                         f"deliver-{proto}")


def relay_candidates(job, target: str, paths, timeout: float = 120) -> int:
    if tool("nxc") is None:
        job.log("!nxc (NetExec) is not installed")
        return 127
    output = loot_dir(paths) / f"relay-candidates-{_stamp()}.txt"
    code = stream_command(job, relay_list_argv(target, output), timeout=timeout)
    job.log(f"+ relay list {output}")
    job.log(f"+ saved {_save(job, paths, 'relay-log')}")
    return code


def discover(job, iface: str, paths, timeout: float = 90) -> int:
    if tool("arp-scan") is None:
        job.log("!arp-scan is not installed")
        return 127
    code = stream_command(job, discover_argv(iface), timeout=timeout)
    job.log(f"+ saved {_save(job, paths, 'discovery')}")
    return code


def port_scan(job, target: str, iface: str, paths, timeout: float = 180) -> int:
    if tool("nmap") is None:
        job.log("!nmap is not installed")
        return 127
    code = stream_command(job, port_scan_argv(target, iface), timeout=timeout)
    job.log(f"+ saved {_save(job, paths, 'ports')}")
    return code


def smb_enum(job, target: str, paths, timeout: float = 240) -> int:
    if tool("enum4linux") is None:
        job.log("!enum4linux is not installed")
        return 127
    code = stream_command(job, smb_enum_argv(target), timeout=timeout)
    job.log(f"+ saved {_save(job, paths, 'smb')}")
    return code


def responder(job, iface: str, paths, timeout: float = 300,
              analyze: bool = False) -> int:
    if tool("responder") is None:
        job.log("!responder is not installed")
        return 127
    cwd = loot_dir(paths)
    job.log(f"# responder logs and hashes: {cwd}")
    code = stream_command(job, responder_argv(iface, analyze),
                          timeout=timeout, cwd=str(cwd))
    job.log(f"+ saved {_save(job, paths, 'responder-analyze' if analyze else 'responder')}")
    return code


def packet_capture(job, iface: str, paths, seconds: int = 60) -> int:
    if tool("tcpdump") is None:
        job.log("!tcpdump is not installed")
        return 127
    seconds = max(5, min(600, int(seconds)))
    path = loot_dir(paths) / f"capture-{_stamp()}.pcap"
    job.log(f"+ writing {path} (cap "
            f"{CAPTURE_LIMIT_BYTES // (1024 * 1024)} MB)")
    code = stream_command(job, capture_argv(iface, path), timeout=seconds + 3,
                          size_path=str(path), size_limit=CAPTURE_LIMIT_BYTES)
    job.log(f"+ capture stopped ({code}); file kept even if tcpdump was interrupted")
    return code


def status_lines() -> list[str]:
    st = status()
    rows = [
        "# Ethernet",
        f"interface  {st['name'] or '-'}",
        f"carrier    {'up' if st['carrier'] else 'down'}",
        f"state      {st['operstate']}",
        f"mac        {st['mac'] or '-'}",
        f"ipv4       {st['cidr'] or '-'}",
        f"gateway    {st['gateway'] or '-'}",
        f"driver     {st['driver'] or '-'}",
        f"speed      {st['speed'] + ' Mb/s' if st['speed'] else '-'}",
        "",
        "# tools",
    ]
    for name, ok in available().items():
        rows.append(f"{name:<12} {'yes' if ok else 'missing'}")
    return rows
