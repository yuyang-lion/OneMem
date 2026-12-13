"""Durable file-based operation receipts for WeKnora."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def _exclusive(path: Path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _save(path: Path, data: dict):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(path)
        if os.name == "posix":
            fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def receipt_directory(prefix: Path) -> Path:
    # Keep the configured prefix so upgrades never silently discard old claims.
    target = prefix.with_name(prefix.name + ".d")
    if prefix.exists() and not (target / "converted.json").is_file():
        raise ValueError("Legacy WeKnora receipts found. Stop writers and run "
                         "python3 -m migrate_weknora_receipts <MEMORY_ARCHIVE_STATE_PATH> before retrying.")
    return target


class WeKnoraReceipts:
    """Separate immutable receipts by key. All merge reservations share one atomic file."""

    def __init__(self, root: Path, scope: str):
        self.scope = scope
        self.directory = root / hashlib.sha256(scope.encode()).hexdigest()
        self.lock = self.directory / "operations.lock"

    def _path(self, stage: str, key: str) -> Path:
        if stage == "merge_lock":
            return self.directory / "reservations.json"
        digest = hashlib.sha256(json.dumps([stage, key]).encode()).hexdigest()
        return self.directory / digest[:2] / (digest + ".json")

    @staticmethod
    def _read(path: Path) -> dict:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if not isinstance(data, dict) or not all(isinstance(v, dict) for v in data.values()):
            raise ValueError("Invalid operation receipt.")
        return data

    def get(self, stage: str, key: str) -> dict | None:
        return self._read(self._path(stage, key)).get(key)

    def remember(self, stage: str, key: str, value: dict) -> tuple[dict, bool]:
        path = self._path(stage, key)
        with _exclusive(self.lock):
            items = self._read(path)
            if key in items:
                return items[key], False
            items[key] = value
            _save(path, items)
            return value, True

    def forget(self, stage: str, key: str, value: dict) -> None:
        path = self._path(stage, key)
        with _exclusive(self.lock):
            items = self._read(path)
            if items.get(key) == value:
                del items[key]
                _save(path, items)

    def reserve(self, stage: str, keys: list[str], owner: dict) -> bool:
        if stage != "merge_lock":
            raise ValueError("Only merge locks support group reservations.")
        path = self._path(stage, "")
        with _exclusive(self.lock):
            items = self._read(path)
            if any(items.get(key) not in (None, owner) for key in keys):
                return False
            items.update(dict.fromkeys(keys, owner))
            _save(path, items)
            return True
