"""Synthetic external continuity witness for isolated tests.

This is a test fixture only.  It deliberately lives outside the state and
anchor directories and models a protected monotonic service.  Production code
does not instantiate a file-backed witness; deployments must explicitly inject
an approved external witness or remain fail-closed.
"""
from __future__ import annotations

from contextlib import contextmanager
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

    def _read_unlocked(self):
        if not self.path.exists():
            return {}
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or raw.get("version") != 1 or not isinstance(raw.get("epochs"), dict):
            raise ValueError("invalid synthetic witness")
        result = {}
        for state_id, epoch in raw["epochs"].items():
            if type(state_id) is not str or type(epoch) is not int or isinstance(epoch, bool) or epoch < 1:
                raise ValueError("invalid synthetic witness entry")
            result[state_id] = epoch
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

    def _write_unlocked(self, epochs):
        payload = json.dumps(
            {"version": 1, "epochs": epochs},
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

    def observe(self, state_id):
        with self._locked():
            return self._read_unlocked().get(state_id)

    def advance(self, state_id, epoch):
        with self._locked():
            epochs = self._read_unlocked()
            current = epochs.get(state_id)
            if current is not None and epoch < current:
                raise RuntimeError("synthetic witness detected rollback")
            if current is None or epoch > current:
                epochs[state_id] = epoch
                self._write_unlocked(epochs)

