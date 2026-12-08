"""ZillaScan — multi-mode recon scanner for CINDER.

Uses the external ``zillascan`` CLI when it is installed.  On a field image
that does not ship the CLI, a built-in fallback drives the standard recon
tools (``dig``, ``whois``, ``nmap``, ``whatweb``, ``curl``, ``nuclei``) so the
payload still works instead of reporting a missing requirement.

By Hackazillarex
"""

from __future__ import annotations

import glob
import json
import os
import shutil
import time

import cinder_api as api

VALID_MODES = ("recon", "discovery", "redteam", "extinction")
DEFAULT_PORTS = "21,22,23,25,53,80,110,139,143,443,445,3306,3389,5432,8080,8443"
MAX_REPORT = 200_000


def _host(target: str) -> str:
    """Extract a hostname/IP from a URL, host:port, or CIDR target."""
    host = target.split("://", 1)[-1]
    host = host.split("/", 1)[0]
    if host.count(":") == 1:
        host = host.split(":", 1)[0]
    return host or target


def _url(target: str) -> str:
    return target if "://" in target else f"http://{_host(target)}"


def _fallback_commands(target: str, mode: str) -> list[tuple[str, list[str], float]]:
    host = _host(target)
    if mode == "discovery":
        if "/" in target:
            return [("host discovery", ["nmap", "-sn", "-T4", target], 120)]
        return [
            ("DNS", ["dig", "+short", host], 20),
            ("ports", ["nmap", "-Pn", "-T4", "-p", DEFAULT_PORTS, host], 180),
        ]
    if mode == "redteam":
        return [
            ("DNS", ["dig", "+short", host], 20),
            ("services", ["nmap", "-Pn", "-sV", "-T4", "--top-ports", "500", host], 240),
            ("web fingerprint", ["whatweb", "-a", "1", _url(target)], 60),
            ("http headers", ["curl", "-sS", "-I", "--max-time", "10", _url(target)], 20),
        ]
    if mode == "extinction":
        return [
            ("DNS", ["dig", "+short", host], 20),
            ("deep services", ["nmap", "-Pn", "-sV", "-T4", "--top-ports", "2000", host], 300),
            ("web fingerprint", ["whatweb", "-a", "3", _url(target)], 90),
            ("vulnerability templates",
             ["nuclei", "-u", _url(target), "-severity", "critical,high",
              "-silent", "-timeout", "8", "-retries", "1"], 240),
        ]
    return [
        ("DNS", ["dig", "+short", host], 20),
        ("whois", ["whois", host], 30),
        ("top ports", ["nmap", "-Pn", "-T4", "--top-ports", "100", host], 180),
    ]


def _fallback_scan(target: str, mode: str, started: float) -> tuple[bool, str]:
    report = [f"# ZillaScan fallback ({mode}) on {target}",
              "# external zillascan CLI not installed; using local recon tools",
              ""]
    ok = True
    for label, argv, budget in _fallback_commands(target, mode):
        elapsed = time.monotonic() - started
        remaining = max(5.0, 540.0 - elapsed)
        if shutil.which(argv[0]) is None:
            report.append(f"## {label}\n$ {' '.join(argv)}\n[skipped: {argv[0]} not found]\n")
            api.log(f"!{argv[0]} not found; skipped {label}")
            continue
        api.progress(min(90.0, 15.0 + elapsed), label)
        api.log(f"# {label}")
        result = api.run(argv, timeout=min(budget, remaining), target=target)
        text = (result.stdout or "") + (result.stderr or "")
        report.append(f"## {label}\n$ {' '.join(argv)}\n{text.strip()}\n")
        for line in text.splitlines()[:8]:
            if line.strip():
                api.log(line[:200])
        if not result.ok and result.code != 1:
            # nmap uses 1 for "no hosts responded", which is still a result.
            ok = False
    return ok, "\n".join(report)[-MAX_REPORT:]


def main() -> int:
    try:
        args = json.loads(os.environ.get("CINDER_ARGS", "{}"))
    except ValueError:
        args = {}

    target = str(args.get("target", "")).strip()
    mode = str(args.get("mode", "recon")).strip().lower()

    if not target:
        api.log("!target is required")
        return 2

    if mode not in VALID_MODES:
        api.log(f"!invalid mode: {mode} (use: {', '.join(VALID_MODES)})")
        return 2

    cli = shutil.which("zillascan")
    if api.dry_run():
        if cli:
            api.log(f"dry-run: would run zillascan --mode {mode} --yes {target}")
        else:
            api.log(f"dry-run: zillascan CLI absent; would run built-in {mode} recon on {target}")
        return 0

    try:
        api.require_active(target)
    except api.ActiveDenied as exc:
        api.log(f"!active denied: {exc}")
        return 3
    except api.ScopeError as exc:
        api.log(f"!scope blocked: {exc}")
        return 4

    api.log(f"# ZillaScan ({mode}) on {target}")
    api.progress(10, f"scanning {target}")
    started = time.monotonic()

    if cli:
        result = api.run(
            [cli, "--mode", mode, "--yes", target],
            timeout=550,
            target=target,
        )
        ok = result.ok
        text = result.stdout if result.ok else (result.stderr or result.stdout)
        if not result.ok:
            api.log(f"!zillascan exited {result.returncode}")
    else:
        api.log("# zillascan CLI not installed; using built-in recon fallback")
        ok, text = _fallback_scan(target, mode, started)

    if text:
        name = f"zillascan_{mode}_{_host(target).replace('/', '_')}.txt"
        api.write_text(name, text)
        api.log("+ saved results to data dir")

    # Copy any report files zillascan may have dropped in /tmp
    for path in glob.glob(f"/tmp/*{_host(target)}*"):
        name = os.path.basename(path)
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                api.write_text(name, fh.read())
            api.log(f"+ copied report: {name}")
        except Exception:
            pass

    api.progress(100, "done")
    return 0 if ok else 5


if __name__ == "__main__":
    raise SystemExit(main())
