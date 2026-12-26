"""Optional encrypted loot vault.

Files are encrypted with AES-256-CBC + PBKDF2 via the OpenSSL CLI and wrapped
in an authenticated envelope (encrypt-then-MAC with HMAC-SHA256 and a separate
PBKDF2-derived key).  A wrong passphrase or tampered ciphertext is rejected
before any plaintext is written or any encrypted entry is removed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import subprocess
from pathlib import Path

from .capability import tool

MAGIC = b"CINDERV1"
HMAC_SALT_LEN = 16
TAG_LEN = 32
PBKDF2_ITERATIONS = 200_000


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


def _openssl_encrypt(data: bytes, passphrase: str, timeout: float = 120.0) -> bytes:
    if tool("openssl") is None:
        raise VaultError("openssl is not installed")
    read_fd, write_fd = os.pipe()
    try:
        os.write(write_fd, passphrase.encode("utf-8") + b"\n")
    finally:
        os.close(write_fd)
    try:
        proc = subprocess.run(
            ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter",
             str(PBKDF2_ITERATIONS), "-md", "sha256", "-salt",
             "-pass", f"fd:{read_fd}"],
            input=bytes(data), capture_output=True, timeout=timeout,
            pass_fds=(read_fd,), check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VaultError(str(exc)) from exc
    finally:
        try:
            os.close(read_fd)
        except OSError:
            pass
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise VaultError(detail[-1] if detail else "encryption failed")
    return proc.stdout


def _openssl_decrypt(data: bytes, passphrase: str,
                     timeout: float = 120.0) -> bytes:
    if tool("openssl") is None:
        raise VaultError("openssl is not installed")
    read_fd, write_fd = os.pipe()
    try:
        os.write(write_fd, passphrase.encode("utf-8") + b"\n")
    finally:
        os.close(write_fd)
    try:
        proc = subprocess.run(
            ["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter",
             str(PBKDF2_ITERATIONS), "-md", "sha256",
             "-pass", f"fd:{read_fd}"],
            input=bytes(data), capture_output=True, timeout=timeout,
            pass_fds=(read_fd,), check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VaultError(str(exc)) from exc
    finally:
        try:
            os.close(read_fd)
        except OSError:
            pass
    if proc.returncode != 0:
        text = proc.stderr.decode("utf-8", "replace").strip()
        if "bad decrypt" in text.lower() or "bad password" in text.lower():
            raise VaultError("wrong passphrase or corrupt file")
        detail = text.splitlines()
        raise VaultError(detail[-1] if detail else "decryption failed")
    return proc.stdout


def _mac_key(passphrase: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt,
                               PBKDF2_ITERATIONS, dklen=32)


def encrypt_bytes(data: bytes, passphrase: str) -> bytes:
    if not passphrase:
        raise VaultError("passphrase required")
    ciphertext = _openssl_encrypt(bytes(data), passphrase)
    salt = secrets.token_bytes(HMAC_SALT_LEN)
    key = _mac_key(passphrase, salt)
    tag = hmac.new(key, MAGIC + salt + ciphertext, hashlib.sha256).digest()
    return MAGIC + salt + tag + ciphertext


def decrypt_bytes(data: bytes, passphrase: str,
                  allow_legacy: bool = False) -> bytes:
    if not passphrase:
        raise VaultError("passphrase required")
    raw = bytes(data)
    if raw.startswith(MAGIC):
        body = raw[len(MAGIC):]
        if len(body) < HMAC_SALT_LEN + TAG_LEN + 16:
            raise VaultError("corrupt vault file")
        salt = body[:HMAC_SALT_LEN]
        tag = body[HMAC_SALT_LEN:HMAC_SALT_LEN + TAG_LEN]
        ciphertext = body[HMAC_SALT_LEN + TAG_LEN:]
        expected = hmac.new(_mac_key(passphrase, salt),
                            MAGIC + salt + ciphertext, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected):
            raise VaultError("wrong passphrase or corrupt file")
        return _openssl_decrypt(ciphertext, passphrase)
    # Legacy 0.80.0 vault files used bare OpenSSL AES-CBC output.  They are
    # accepted only when the authenticated metadata explicitly marks the entry
    # as a legacy one; otherwise stripping the envelope prefix would bypass
    # the HMAC check.
    if allow_legacy and raw.startswith(b"Salted__"):
        return _openssl_decrypt(raw, passphrase)
    raise VaultError("wrong passphrase or corrupt file")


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
        if not isinstance(data, dict):
            continue
        blob = root / f"{meta.stem}.vault"
        try:
            if blob.is_symlink() or not blob.is_file():
                continue
            size = blob.stat().st_size
        except OSError:
            continue
        rows.append({"id": meta.stem,
                     "name": str(data.get("name") or meta.stem),
                     "rel": str(data.get("rel") or ""), "size": size})
    return rows


def _write_private(target: Path, data: bytes) -> None:
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(data)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(target)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def lock_loot_file(paths, rel: str, passphrase: str) -> tuple[Path | None, str]:
    from . import loot
    base = loot.root(paths)
    path = (base / rel).resolve()
    try:
        if base.resolve() not in path.parents or path.is_symlink() or not path.is_file():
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
    try:
        _write_private(target, blob)
        _write_private(meta, (json.dumps(
            {"name": path.name, "rel": rel, "locked": True,
             "authenticated": True}, indent=2) + "\n").encode("utf-8"))
    except OSError as exc:
        for item in (target, meta):
            try:
                item.unlink(missing_ok=True)
            except OSError:
                pass
        return None, f"could not write vault entry: {exc}"
    try:
        path.unlink()
    except OSError as exc:
        # Roll back the new vault entry so the loot file is not duplicated.
        for item in (target, meta):
            try:
                item.unlink(missing_ok=True)
            except OSError:
                pass
        return None, f"could not remove original loot file: {exc}"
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
        if not isinstance(data, dict):
            return None, "invalid vault metadata"
        rel = str(data.get("rel") or "")
        base = loot.root(paths)
        target = (base / rel).resolve()
        if base.resolve() not in target.parents or not rel:
            return None, "unsafe restore path"
        legacy = not bool(data.get("authenticated", False))
    except (OSError, ValueError):
        return None, "invalid vault metadata"
    try:
        plain = decrypt_bytes(blob.read_bytes(), passphrase,
                              allow_legacy=legacy)
    except (VaultError, OSError) as exc:
        return None, str(exc)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_private(target, plain)
    except OSError as exc:
        return None, f"could not restore file: {exc}"
    for item in (blob, meta):
        try:
            item.unlink()
        except OSError:
            pass
    return target, f"unlocked {rel}"
