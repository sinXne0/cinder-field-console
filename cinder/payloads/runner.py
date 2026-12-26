"""Sandboxed payload execution.

A payload runs as a separate process group with a hard wall-clock timeout,
bounded address space, no inherited UI input, and an environment that makes
the dry-run / active-confirmation decision explicit.
"""

from __future__ import annotations

import json
import os
import resource
import select
import shutil
import signal
import subprocess
import time
from pathlib import Path

from ..config import Paths, Settings
from .store import Payload, find_tool, tool_path


class PayloadRunner:
    def __init__(self, paths: Paths, settings: Settings):
        self.paths = paths
        self.settings = settings
        self.sdk_dir = Path(__file__).resolve().parent
        # Package parent (contains ``cinder/``), not the package itself: putting
        # ``cinder/`` on PYTHONPATH lets modules such as ``logging.py`` shadow
        # the standard library for payload children.
        self.app_root = self.sdk_dir.parent.parent

    def run(self, payload: Payload, job, dry_run: bool = False,
            allow_active: bool = False, args: dict | None = None,
            target: dict | None = None) -> int:
        if payload.error or payload.manifest_error:
            job.log("!" + (payload.error or payload.manifest_error))
            return 2
        ok, why = self._check_requires(payload)
        if not ok:
            job.log("!missing requirement: " + why)
            return 3
        raw_entry = str(payload.manifest.get("entry", "main.py"))
        try:
            root = payload.path.resolve()
            entry = (payload.path / raw_entry).resolve()
        except OSError as exc:
            job.log(f"!entry path invalid: {exc}")
            return 2
        if root not in entry.parents:
            job.log("!entry escapes the payload folder")
            return 2
        if not entry.is_file():
            job.log(f"!entry not found: {entry}")
            return 2
        data = self.paths.data / "payload-data" / payload.id
        data.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(data, 0o700)
        except OSError:
            pass
        # Start from a minimal environment so service secrets and unrelated
        # host variables never leak into payloads.
        env = {
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "LC_ALL": os.environ.get("LC_ALL", ""),
            "TERM": os.environ.get("TERM", "dumb"),
        }
        managed = payload.managed_scopes
        env.update({
            "CINDER_PAYLOAD_ID": payload.id,
            "CINDER_DRY_RUN": "1" if dry_run else "0",
            "CINDER_ALLOW_ACTIVE": "1" if (allow_active and not dry_run) else "0",
            "CINDER_HUB": "1" if payload.hub else "0",
            "CINDER_SCOPE_JSON": json.dumps({
                "enabled": self.settings.scope_enabled,
                "allow": self.settings.scope_allow,
            }),
            "CINDER_DATA_DIR": str(data),
            "CINDER_CACHE_DIR": str(self.paths.cache),
            "CINDER_ARGS": json.dumps(args or {}),
            "CINDER_TARGET": json.dumps(target or {}),
            "CINDER_LOG_FILE": str(self.paths.logs / "payload.log"),
            "PYTHONPATH": os.pathsep.join([str(self.app_root), str(self.sdk_dir)]),
            "PYTHONUNBUFFERED": "1",
            "HOME": str(data),
            "TMPDIR": str(self.paths.cache),
            "PATH": tool_path(),
        })
        if managed is None:
            env.pop("CINDER_SCOPES", None)
        else:
            env["CINDER_SCOPES"] = json.dumps(sorted(set(managed)))
        timeout = min(payload.timeout, max(5, self.settings.payload_timeout_default * 5))
        job.log(f"# {payload.name} v{payload.version} ({payload.risk})")
        if dry_run:
            job.log("# dry-run: active helpers are disabled")
        if payload.risk == "active" and not allow_active and not dry_run:
            job.log("!active payload was not confirmed")
            return 4
        argv = ["python3", "-u", str(entry)]
        # Apply resource limits with prlimit(1) where available.  preexec_fn
        # would run Python between fork and exec while the job thread (and the
        # rest of Cinder) is live; prlimit does the same work in C.
        limiter = self._prlimit_argv()
        preexec = None
        if limiter:
            argv = limiter + ["--"] + argv
        else:
            preexec = self._limits
        job.log("$ " + " ".join(argv))
        try:
            proc = subprocess.Popen(
                argv,
                cwd=str(payload.path),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                errors="replace",
                start_new_session=True,
                # Only reached when prlimit(1) is unavailable; prlimit is the
                # normal path and keeps all Python out of the fork window.
                preexec_fn=preexec,  # noqa: PLW1509
            )
        except OSError as exc:
            job.log(f"!{exc}")
            return 126
        deadline = time.monotonic() + timeout
        assert proc.stdout is not None
        fd = proc.stdout.fileno()
        buffer = ""
        try:
            while True:
                ready, _, _ = select.select([fd], [], [], 0.1)
                if ready:
                    chunk = os.read(fd, 65536)
                    if chunk:
                        buffer += chunk.decode("utf-8", errors="replace")
                        while "\n" in buffer:
                            line, buffer = buffer.split("\n", 1)
                            self._consume(job, line)
                        if len(buffer) > 1_000_000:
                            self._consume(job, buffer)
                            buffer = ""
                if job.cancel_event.is_set():
                    self._kill(proc)
                    job.log("!cancelled")
                    return 130
                if proc.poll() is not None:
                    break
                if time.monotonic() > deadline:
                    self._kill(proc)
                    job.log(f"!timed out after {timeout}s")
                    return 124
            if buffer:
                self._consume(job, buffer)
            code = proc.wait(timeout=2)
            job.log(f"# exit {code}")
            return code
        finally:
            try:
                if proc.poll() is None:
                    self._kill(proc)
            except Exception:
                pass
            try:
                proc.stdout.close()
            except OSError:
                pass

    def _consume(self, job, line: str) -> None:
        if line.startswith("@@PROGRESS "):
            parts = line.split(" ", 2)
            try:
                fraction = float(parts[1]) / 100.0
            except (IndexError, ValueError):
                fraction = 0.0
            job.progress(fraction, parts[2] if len(parts) > 2 else "")
            job.log(line)
        else:
            job.log(line)

    def _check_requires(self, payload: Payload) -> tuple[bool, str]:
        for name in payload.requires:
            if find_tool(name) is None:
                return False, name
        return True, ""

    def _prlimit_argv(self) -> list[str]:
        """Return a ``prlimit`` prefix that applies the payload limits."""
        tool = shutil.which("prlimit")
        if not tool:
            return []
        memory = max(64, self.settings.payload_memory_mb) * 1024 * 1024
        return [
            tool,
            f"--as={memory}",
            "--cpu=300",
            f"--fsize={64 * 1024 * 1024}",
            "--nofile=128",
            "--nproc=64",
        ]

    def _limits(self) -> None:
        try:
            limit = max(64, self.settings.payload_memory_mb) * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        except (ValueError, OSError):
            pass
        try:
            resource.setrlimit(resource.RLIMIT_CPU, (300, 300))
            resource.setrlimit(resource.RLIMIT_FSIZE, (64 * 1024 * 1024, 64 * 1024 * 1024))
            resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))
            resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))
        except (ValueError, OSError):
            pass

    def _kill(self, proc: subprocess.Popen) -> None:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except OSError:
            try:
                proc.terminate()
            except OSError:
                return
        try:
            proc.wait(timeout=1.5)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=2.0)
        except (OSError, subprocess.TimeoutExpired):
            pass
