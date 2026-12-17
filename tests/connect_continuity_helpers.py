"""Synthetic external continuity witness for isolated tests.

This is a test fixture only.  It deliberately lives outside the state and
anchor directories and models a protected monotonic service.  Production code
does not instantiate a file-backed witness; deployments must explicitly inject
an approved external witness or remain fail-closed.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import threading

try:
    import fcntl  # type: ignore
except ImportError:  # pragma: no cover - Windows test environment
    fcntl = None

try:
    import msvcrt  # type: ignore
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None


class FileContinuityWitness:
    """A cross-process monotonic witness backed by a test-only local file."""

    def __init__(self, path):
        self.path = Path(path)
        self.lock_path = self.path.with_name(self.path.name + ".lock")
        self._thread_lock = threading.Lock()

    def authority_id(self):
        canonical = str(self.path.resolve(strict=False)).encode("utf-8")
        return "file:" + hashlib.sha256(canonical).hexdigest()

    def _read_unlocked(self):
        if not self.path.exists():
            return {}
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or raw.get("version") != 2 or not isinstance(raw.get("current"), dict):
            raise ValueError("invalid synthetic witness")
        result = {}
        for installation_key, record in raw["current"].items():
            if (
                type(installation_key) is not str
                or not isinstance(record, dict)
                or set(record) != {"state_id", "epoch"}
                or type(record.get("state_id")) is not str
                or not record["state_id"]
                or type(record.get("epoch")) is not int
                or isinstance(record["epoch"], bool)
                or record["epoch"] < 1
            ):
                raise ValueError("invalid synthetic witness entry")
            result[installation_key] = (record["state_id"], record["epoch"])
        return result

    @contextmanager
    def _locked(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self._thread_lock:
            descriptor = os.open(str(self.lock_path), os.O_RDWR | os.O_CREAT, 0o600)
            locked = False
            try:
                if fcntl is not None:
                    fcntl.flock(descriptor, fcntl.LOCK_EX)
                    locked = True
                elif msvcrt is not None:  # pragma: no cover - Windows
                    while True:
                        try:
                            os.lseek(descriptor, 0, os.SEEK_SET)
                            msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
                            locked = True
                            break
                        except OSError:
                            continue
                yield
            finally:
                if locked:
                    if fcntl is not None:
                        fcntl.flock(descriptor, fcntl.LOCK_UN)
                    elif msvcrt is not None:  # pragma: no cover - Windows
                        try:
                            os.lseek(descriptor, 0, os.SEEK_SET)
                            msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
                        except OSError:
                            pass
                os.close(descriptor)

    def _write_unlocked(self, current):
        payload = json.dumps(
            {
                "version": 2,
                "current": {
                    key: {"state_id": value[0], "epoch": value[1]}
                    for key, value in current.items()
                },
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        temporary = self.path.with_name(
            ".%s.%s.%s.tmp" % (self.path.name, os.getpid(), secrets.token_hex(6))
        )
        descriptor = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(str(temporary), str(self.path))
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def observe(self, installation_key):
        with self._locked():
            return self._read_unlocked().get(installation_key)

    def advance(self, installation_key, state_id, epoch):
        with self._locked():
            current = self._read_unlocked()
            previous = current.get(installation_key)
            if previous is not None and previous[0] != state_id:
                raise RuntimeError("synthetic witness detected generation rollback")
            if previous is not None and epoch < previous[1]:
                raise RuntimeError("synthetic witness detected rollback")
            if previous is None or epoch > previous[1]:
                current[installation_key] = (state_id, epoch)
                self._write_unlocked(current)

    def replace(self, installation_key, state_id, epoch):
        with self._locked():
            current = self._read_unlocked()
            current[installation_key] = (state_id, epoch)
            self._write_unlocked(current)
