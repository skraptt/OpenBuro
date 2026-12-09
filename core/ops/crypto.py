"""Streaming encryption for backups: AES-256-GCM in chunks, key from a passphrase.

Format (version 1):
    header  = b"OBKP" + 0x01 + salt (16 bytes) + nonce prefix (4 bytes)
    chunk*  = flag (1 byte: 0 more, 1 last) + length (4 bytes, big-endian) + ciphertext
The key is scrypt(passphrase, salt). Each chunk's nonce is the prefix plus its 8-byte
index; its authenticated data is the header, the index and the flag. So reordered,
altered, truncated or extended files are refused, and the passphrase is checked by
the first chunk.
"""

import os
import struct
from collections.abc import Iterator
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"OBKP\x01"
HEADER_SIZE = len(MAGIC) + 16 + 4
CHUNK = 1024 * 1024
MIN_PASSPHRASE = 16


class BackupCryptoError(Exception):
    """Wrong passphrase, or the file is damaged or was changed."""


def _key(passphrase: str, salt: bytes) -> bytes:
    if len(passphrase) < MIN_PASSPHRASE:
        raise BackupCryptoError(f"the backup passphrase needs at least {MIN_PASSPHRASE} characters")
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(passphrase.encode())


def _aad(header: bytes, index: int, last: bool) -> bytes:
    return header + struct.pack(">Q?", index, last)


class EncryptingWriter:
    """A write-only file object: whatever is written lands encrypted in ``out``."""

    def __init__(self, out: BinaryIO, passphrase: str) -> None:
        salt, prefix = os.urandom(16), os.urandom(4)
        self._header = MAGIC + salt + prefix
        self._aes = AESGCM(_key(passphrase, salt))
        self._prefix = prefix
        self._out = out
        self._buffer = bytearray()
        self._index = 0
        self._closed = False
        out.write(self._header)

    def _emit(self, data: bytes, last: bool) -> None:
        nonce = self._prefix + struct.pack(">Q", self._index)
        sealed = self._aes.encrypt(nonce, data, _aad(self._header, self._index, last))
        self._out.write(struct.pack(">?I", last, len(sealed)) + sealed)
        self._index += 1

    def write(self, data: bytes) -> int:
        self._buffer += data
        # Keep at least one full chunk back: only close() knows which one is last.
        while len(self._buffer) > CHUNK:
            self._emit(bytes(self._buffer[:CHUNK]), last=False)
            del self._buffer[:CHUNK]
        return len(data)

    def close(self) -> None:
        if not self._closed:
            self._emit(bytes(self._buffer), last=True)
            self._buffer.clear()
            self._closed = True

    def __enter__(self) -> "EncryptingWriter":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def decrypt_chunks(source: BinaryIO, passphrase: str) -> Iterator[bytes]:
    """Yield the plaintext of an encrypted backup, chunk by chunk; raise on any damage."""
    header = source.read(HEADER_SIZE)
    if len(header) != HEADER_SIZE or not header.startswith(MAGIC):
        raise BackupCryptoError("not an OpenBüro backup (or an unknown format version)")
    salt, prefix = header[len(MAGIC) : len(MAGIC) + 16], header[len(MAGIC) + 16 :]
    aes = AESGCM(_key(passphrase, salt))
    index = 0
    while True:
        head = source.read(5)
        if len(head) != 5:
            raise BackupCryptoError("the backup is truncated")
        last, size = struct.unpack(">?I", head)
        sealed = source.read(size)
        if len(sealed) != size:
            raise BackupCryptoError("the backup is truncated")
        nonce = prefix + struct.pack(">Q", index)
        try:
            yield aes.decrypt(nonce, sealed, _aad(header, index, last))
        except InvalidTag as exc:
            raise BackupCryptoError(
                "wrong passphrase, or the backup was damaged or changed"
            ) from exc
        index += 1
        if last:
            if source.read(1):
                raise BackupCryptoError("unexpected data after the end of the backup")
            return


class DecryptingReader:
    """A read-only file object over ``decrypt_chunks`` (for tarfile's stream mode)."""

    def __init__(self, source: BinaryIO, passphrase: str) -> None:
        self._chunks = decrypt_chunks(source, passphrase)
        self._buffer = b""
        self._done = False

    def read(self, size: int = -1) -> bytes:
        while not self._done and (size < 0 or len(self._buffer) < size):
            try:
                self._buffer += next(self._chunks)
            except StopIteration:
                self._done = True
        if size < 0:
            data, self._buffer = self._buffer, b""
        else:
            data, self._buffer = self._buffer[:size], self._buffer[size:]
        return data
