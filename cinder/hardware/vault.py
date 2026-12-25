"""Optional encrypted loot vault using OpenSSL AES-256-CBC + PBKDF2."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

from .capability import tool


class VaultError(RuntimeError):
    pass


def available() -> bool:
    return tool("openssl") is not None


def vault_dir(paths) -> Path:
    root = Path(paths.data) / "vault"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return root


def _run_openssl(args: list[str], data: bytes, timeout: float = 60.0) -> bytes:
    if tool("openssl") is None:
        raise VaultError("openssl is not installed")
    try:
        proc = subprocess.run(
            ["openssl", *args], input=data, capture_output=True,
            timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VaultError(str(exc)) from exc
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise VaultError(detail[-1] if detail else "openssl failed")
    return proc.stdout


def encrypt_bytes(data: bytes, passphrase: str) -> bytes:
    if not passphrase:
        raise VaultError("passphrase required")
    return _run_openssl(
        ["enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-md",
         "sha256", "-salt", "-pass", "stdin"],
        bytes(data), timeout=120) if False else _encrypt(data, passphrase)


def _encrypt(data: bytes, passphrase: str) -> bytes:
    # Passphrase goes through stdin; input data comes from a pipe too, so use
    # env passphrase to keep the data stream clean.
    env = os.environ.copy()
    env["CINDER_VAULT_PASS"] = passphrase
    if tool("openssl") is None:
        raise VaultError("openssl is not installed")
    try:
        proc = subprocess.run(
            ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000",
             "-md", "sha256", "-salt", "-pass", "env:CINDER_VAULT_PASS"],
            input=data, capture_output=True, timeout=120, env=env, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VaultError(str(exc)) from exc
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise VaultError(detail[-1] if detail else "encryption failed")
    return proc.stdout


def decrypt_bytes(data: bytes, passphrase: str) -> bytes:
    if not passphrase:
        raise VaultError("passphrase required")
    env = os.environ.copy()
    env["CINDER_VAULT_PASS"] = passphrase
    if tool("openssl") is None:
        raise VaultError("openssl is not installed")
    try:
        proc = subprocess.run(
            ["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter",
             "200000", "-md", "sha256", "-pass", "env:CINDER_VAULT_PASS"],
            input=data, capture_output=True, timeout=120, env=env, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VaultError(str(exc)) from exc
    if proc.returncode != 0:
        text = proc.stderr.decode("utf-8", "replace").strip()
        if "bad decrypt" in text.lower() or "bad password" in text.lower():
            raise VaultError("wrong passphrase or corrupt file")
        detail = text.splitlines()
        raise VaultError(detail[-1] if detail else "decryption failed")
    return proc.stdout


def _vault_id(rel: str) -> str:
    return hashlib.sha256(rel.encode("utf-8")).hexdigest()[:24]


def entries(paths) -> list[dict]:
    root = vault_dir(paths)
    rows = []
    for meta in sorted(root.glob("*.json")):
        if meta.name.endswith(".meta.json"):
            continue
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        blob = root / f"{meta.stem}.vault"
        if blob.is_file():
            rows.append({"id": meta.stem, "name": str(data.get("name") or meta.stem),
                         "rel": str(data.get("rel") or ""),
                         "size": blob.stat().st_size})
    return rows


def lock_loot_file(paths, rel: str, passphrase: str) -> tuple[Path | None, str]:
    from . import loot
    base = loot.root(paths)
    path = (base / rel).resolve()
    try:
        if base.resolve() not in path.parents or not path.is_file():
            return None, "select a file inside loot"
    except OSError:
        return None, "invalid loot path"
    if not passphrase:
        return None, "passphrase required"
    try:
        blob = encrypt_bytes(path.read_bytes(), passphrase)
    except (VaultError, OSError) as exc:
        return None, str(exc)
    root = vault_dir(paths)
    vid = _vault_id(rel)
    target = root / f"{vid}.vault"
    meta = root / f"{vid}.json"
    target.write_bytes(blob)
    meta.write_text(json.dumps({"name": path.name, "rel": rel,
                                "locked": True}, indent=2) + "\n",
                    encoding="utf-8")
    for item in (target, meta):
        try:
            os.chmod(item, 0o600)
        except OSError:
            pass
    try:
        path.unlink()
    except OSError as exc:
        return None, f"encrypted but could not remove original: {exc}"
    return target, f"locked {rel} into vault"


def unlock_entry(paths, entry_id: str, passphrase: str
                 ) -> tuple[Path | None, str]:
    from . import loot
    root = vault_dir(paths)
    meta = root / f"{entry_id}.json"
    blob = root / f"{entry_id}.vault"
    if not meta.is_file() or not blob.is_file():
        return None, "vault entry missing"
    try:
        data = json.loads(meta.read_text(encoding="utf-8"))
        rel = str(data.get("rel") or "")
        base = loot.root(paths)
        target = (base / rel).resolve()
        if base.resolve() not in target.parents:
            return None, "unsafe restore path"
    except (OSError, ValueError):
        return None, "invalid vault metadata"
    try:
        plain = decrypt_bytes(blob.read_bytes(), passphrase)
    except (VaultError, OSError) as exc:
        return None, str(exc)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(plain)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    for item in (blob, meta):
        try:
            item.unlink()
        except OSError:
            pass
    return target, f"unlocked {rel}"
