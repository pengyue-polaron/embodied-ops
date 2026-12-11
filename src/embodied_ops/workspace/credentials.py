"""Pure-stdlib scrypt credential storage for password-protected workspaces."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from pathlib import Path

from embodied_ops.artifacts import atomic_write_json, write_json_once

AUTH_DIRECTORY = "auth"
PASSWORD_FILE = f"{AUTH_DIRECTORY}/password.json"
SECONDARY_PASSWORD_FILE = f"{AUTH_DIRECTORY}/secondary-password.json"
INITIAL_PASSWORD_FILE = "initial-password"
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 256


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)


def _password_record(password: str) -> dict[str, str]:
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ValueError(f"Use {MIN_PASSWORD_LENGTH} to {MAX_PASSWORD_LENGTH} characters.")
    salt = secrets.token_bytes(16)
    return {"salt": salt.hex(), "digest": _hash(password, salt).hex()}


def _matches_password(path: Path, password: str) -> bool:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        salt = bytes.fromhex(record["salt"])
        expected = bytes.fromhex(record["digest"])
        return hmac.compare_digest(_hash(password, salt), expected)
    except (OSError, ValueError, TypeError, KeyError):
        return False


def _matching_password_file(directory: Path, password: str) -> Path | None:
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        return None
    for filename in (PASSWORD_FILE, SECONDARY_PASSWORD_FILE):
        path = directory / filename
        if _matches_password(path, password):
            return path
    return None


def set_password(directory: Path, password: str) -> None:
    atomic_write_json(directory / PASSWORD_FILE, _password_record(password))


def verify_password(directory: Path, password: str) -> bool:
    return _matching_password_file(directory, password) is not None


def change_password(directory: Path, current: str, replacement: str) -> bool:
    path = _matching_password_file(directory, current)
    if path is None:
        return False
    atomic_write_json(path, _password_record(replacement))
    return True


def add_secondary_password(directory: Path, password: str) -> None:
    if not (directory / PASSWORD_FILE).is_file():
        raise ValueError("Set up the primary workspace password first.")
    if verify_password(directory, password):
        raise ValueError("Use a different password for the second login.")
    write_json_once(directory / SECONDARY_PASSWORD_FILE, _password_record(password))


def provision_credentials(directory: Path) -> None:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)
    (directory / AUTH_DIRECTORY).mkdir(mode=0o700, exist_ok=True)
    record = directory / PASSWORD_FILE
    if not record.is_file():
        initial = directory / INITIAL_PASSWORD_FILE
        if not initial.is_file():
            with os.fdopen(
                os.open(initial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
            ) as handle:
                handle.write(secrets.token_urlsafe(24) + "\n")
        set_password(directory, initial.read_text(encoding="utf-8").strip())


__all__ = [
    "AUTH_DIRECTORY",
    "INITIAL_PASSWORD_FILE",
    "MAX_PASSWORD_LENGTH",
    "MIN_PASSWORD_LENGTH",
    "PASSWORD_FILE",
    "SECONDARY_PASSWORD_FILE",
    "add_secondary_password",
    "change_password",
    "provision_credentials",
    "set_password",
    "verify_password",
]
