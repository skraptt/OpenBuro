"""Local file storage for attachments and uploads.

Files are stored under ``<root>/<yyyy>/<mm>/<uuid>/<safe filename>``. The storage key
is the path relative to the root. Keys are generated here, never taken from user
input as-is, and every read re-checks that the resolved path stays inside the root.
"""

import re
import unicodedata
import uuid
from datetime import UTC, datetime
from pathlib import Path

_UNSAFE = re.compile(r"[^\w.\- ]+", re.UNICODE)
MAX_FILENAME = 120


class StorageError(Exception):
    pass


def safe_filename(name: str | None) -> str:
    """A filename that cannot leave its directory: no separators, no leading dots."""
    name = unicodedata.normalize("NFC", name or "")
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = _UNSAFE.sub("_", name).strip(" .")
    if not name:
        return "file"
    if len(name) > MAX_FILENAME:
        stem, dot, ext = name.rpartition(".")
        if dot and 0 < len(ext) <= 10:
            name = stem[: MAX_FILENAME - len(ext) - 1] + "." + ext
        else:
            name = name[:MAX_FILENAME]
    return name


class FileStorage:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def save(self, data: bytes, filename: str | None) -> str:
        now = datetime.now(UTC)
        key = f"{now:%Y}/{now:%m}/{uuid.uuid4().hex}/{safe_filename(filename)}"
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with path.open("xb") as fh:
            fh.write(data)
        path.chmod(0o600)
        return key

    def read(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise StorageError(f"no stored file for key {key!r}")
        return path.read_bytes()

    def delete(self, key: str) -> None:
        """Remove a stored file (used when the database row for it could not be written)."""
        self._path(key).unlink(missing_ok=True)

    def _path(self, key: str) -> Path:
        if not key or key.startswith("/") or "\\" in key or "\x00" in key:
            raise StorageError("invalid storage key")
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise StorageError("storage key escapes the storage directory")
        return path
