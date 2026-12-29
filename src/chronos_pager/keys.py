"""The key file: one random 32-byte key per written page, in fixed slots that can be destroyed in place.

It lives beside the database and never inside it. SQLite may copy a row into its log, into free pages or
into a backup; a key in the database could therefore outlive its own deletion. Keep the key file out of
backups.

Keys come from the operating system. They are the one thing here that is not seeded.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from hashlib import sha256
from hmac import digest
from pathlib import Path
from typing import BinaryIO, Final

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_BYTES: Final = 32
NONCE_BYTES: Final = 12
_MAGIC: Final = b"chronos-vault-1\0"
_EMPTY: Final = bytes(KEY_BYTES)
_DESTROYED: Final = b"\xff" * KEY_BYTES


class VaultError(Exception):
    """The key file is missing, in use, or does not belong to the database."""


def new_key() -> bytes:
    return os.urandom(KEY_BYTES)


def subkey(key: bytes, purpose: str) -> bytes:
    """An independent key for one purpose."""
    return digest(key, purpose.encode(), sha256)


def encrypt(key: bytes, text: bytes, label: str) -> bytes:
    """AES-256-GCM with a random nonce. ``label`` is authenticated, so a blob cannot pose as another one."""
    nonce = os.urandom(NONCE_BYTES)
    return nonce + AESGCM(key).encrypt(nonce, text, label.encode())


def decrypt(key: bytes, blob: bytes, label: str) -> bytes:
    """Raises ``cryptography.exceptions.InvalidTag`` if the key, the label or the blob is wrong."""
    return AESGCM(key).decrypt(blob[:NONCE_BYTES], blob[NONCE_BYTES:], label.encode())


def _lock(file: BinaryIO) -> None:
    try:
        import fcntl
    except ImportError:  # pragma: no cover - no advisory locks on this platform
        return
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise VaultError("this memory is already open; share its store instead of opening it twice") from None


class Vault:
    """Slots of 32 bytes. Slot 0 holds the identity of the file; slot *n* holds the key of page *n*."""

    def __init__(self, path: Path | None, create: bool, durable: bool = True) -> None:
        self._durable = durable
        self._file: BinaryIO | None = None
        if path is None:
            self._slots = bytearray(_MAGIC + os.urandom(16))
            return
        if create:
            path.touch(mode=0o600)
        elif not path.exists():
            raise VaultError(f"key file {path} is missing; without it the memory cannot be read")
        self._file = path.open("r+b", buffering=0)
        try:
            _lock(self._file)
            self._slots = bytearray(self._file.read())
            if create and not self._slots:
                self._slots = bytearray(_MAGIC + os.urandom(16))
                self._file.write(self._slots)
                self._sync()
            if not self._slots.startswith(_MAGIC) or len(self._slots) < KEY_BYTES:
                raise VaultError(f"{path} is not a key file")
            if create and self.live_keys():
                raise VaultError(f"{path} holds the keys of another database")
        except BaseException:
            self._file.close()
            raise

    @property
    def identity(self) -> str:
        return self._slots[len(_MAGIC) : KEY_BYTES].hex()

    def _sync(self) -> None:
        if self._file is not None:
            os.fsync(self._file.fileno())

    def _write(self, page_id: int, value: bytes) -> None:
        at = page_id * KEY_BYTES
        if len(self._slots) < at:
            self._slots.extend(bytes(at - len(self._slots)))
        self._slots[at : at + KEY_BYTES] = value
        if self._file is not None:
            self._file.seek(at)
            self._file.write(value)

    def put(self, page_id: int, key: bytes) -> None:
        self._write(page_id, key)
        if self._durable:
            self._sync()

    def get(self, page_id: int) -> bytes | None:
        """The key of a page, or None if there is none (any more)."""
        at = page_id * KEY_BYTES
        value = bytes(self._slots[at : at + KEY_BYTES])
        return None if value in (b"", _EMPTY, _DESTROYED) else value

    def is_destroyed(self, page_id: int) -> bool:
        at = page_id * KEY_BYTES
        return self._slots[at : at + KEY_BYTES] == _DESTROYED

    def destroy(self, page_ids: Iterable[int]) -> None:
        """Overwrite keys in place and wait until that has reached the disk."""
        for page_id in page_ids:
            self._write(page_id, _DESTROYED)
        self._sync()

    def live_keys(self) -> list[bytes]:
        found = (self.get(i) for i in range(1, len(self._slots) // KEY_BYTES))
        return [key for key in found if key is not None]

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
