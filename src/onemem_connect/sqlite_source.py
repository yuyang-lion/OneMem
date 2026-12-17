"""Read-only SQLite memory source for ``memory_bootstrap`` (B1 T05).

The source opens one short-lived ``mode=ro`` SQLite snapshot per scan after
verifying both the persisted installation binding and the physical database
file.  It never uses ``SQLiteBackend`` (which creates or migrates a schema),
never creates a missing database and never selects another backend.

Legacy Markdown parsing and lifecycle rules are reused lazily from
``server.py`` so that importing :mod:`onemem_connect` in a WeKnora installation
does not import ``sqlite3`` or ``server``.  Only pure parser/lifecycle helpers
are referenced; no legacy write path or backend constructor is called.
"""
from __future__ import annotations

import hmac
import os
from pathlib import Path
import stat
import time
from typing import Any, Dict, List, Optional

from .bootstrap import (
    MemorySource,
    SourceDocument,
    SourceScan,
    SourceUnavailable,
)
from .source_mapping import (
    SOURCE_BODY_LIMIT,
    SOURCE_KEY_LIMIT,
    SourceMappingIncomplete,
    source_documents_from_rows,
)
from .state import (
    StateStore,
    TargetBackendMismatch,
    TargetIdentity,
    TargetIdentityUnavailable,
    TargetReplaced,
    _physical_id_digest,
)


SQLITE_SOURCE_SCOPE_LIMIT = 10000
SQLITE_SOURCE_DEADLINE_SECONDS = 1.5
SQLITE_SOURCE_KEY_LIMIT = SOURCE_KEY_LIMIT
SQLITE_SOURCE_BODY_LIMIT = SOURCE_BODY_LIMIT


class _IncompleteScan(Exception):
    """Internal signal that completeness could not be proven."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def sqlite_target_identity(path: Any, scope: str = "global") -> TargetIdentity:
    """Resolve the physical identity of an existing SQLite file.

    The identity combines the canonical path with the opened file's device,
    inode, creation time and persistent SQLite database-generation words
    stored in the standard ``user_version`` and ``application_id`` header
    fields.  Ordinary row updates leave those words unchanged, while logging
    another database over the same inode replaces them.  A missing, unreadable
    or non-regular file yields :class:`TargetIdentityUnavailable`; nothing is
    created or repaired.
    """

    if not isinstance(path, (str, os.PathLike)):
        raise TargetIdentityUnavailable()
    candidate = Path(path).expanduser()
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        resolved = candidate.resolve(strict=True)
        precheck = os.stat(str(resolved))
        if not stat.S_ISREG(precheck.st_mode):
            raise TargetIdentityUnavailable()
        descriptor = os.open(str(resolved), flags)
    except TargetIdentityUnavailable:
        raise
    except (OSError, RuntimeError, ValueError):
        raise TargetIdentityUnavailable() from None
    try:
        info = os.fstat(descriptor)
        try:
            os.lseek(descriptor, 0, os.SEEK_SET)
            header_parts = []
            remaining = 100
            while remaining:
                chunk = os.read(descriptor, remaining)
                if not chunk:
                    break
                header_parts.append(chunk)
                remaining -= len(chunk)
            header = b"".join(header_parts)
        except OSError:
            raise TargetIdentityUnavailable() from None
    except OSError:
        raise TargetIdentityUnavailable() from None
    finally:
        try:
            os.close(descriptor)
        except OSError:
            pass
    if not stat.S_ISREG(info.st_mode):
        raise TargetIdentityUnavailable()
    parts = ["sqlite-file:" + str(resolved), "dev=%d" % info.st_dev, "ino=%d" % info.st_ino]
    if len(header) >= 100 and header[:16] == b"SQLite format 3\x00":
        parts.append("user_version=" + header[60:64].hex())
        parts.append("application_id=" + header[68:72].hex())
    else:
        parts.append("binding=unrecognized")
    birth = getattr(info, "st_birthtime_ns", None)
    if isinstance(birth, int) and birth > 0:
        parts.append("btime=%d" % birth)
    try:
        return TargetIdentity(backend="sqlite", physical_id="#".join(parts), scope=scope)
    except ValueError:
        raise TargetIdentityUnavailable() from None


class SQLiteTargetProvider:
    """Trusted local target provider for one bound SQLite installation."""

    def __init__(self, path: Any, *, scope: str = "global") -> None:
        if type(scope) is not str or not scope or len(scope) > 128:
            raise ValueError("invalid SQLite target scope")
        if not isinstance(path, (str, os.PathLike)):
            raise ValueError("invalid SQLite target path")
        self.path = Path(path).expanduser().absolute()
        self.scope = scope

    def __call__(self) -> TargetIdentity:
        return sqlite_target_identity(self.path, self.scope)


def _legacy_server() -> Any:
    # Imported only when a SQLite source actually scans.  The legacy module
    # does not import sqlite3 or weknora_receipts at module import time.
    import server as legacy  # type: ignore[import-not-found]

    return legacy


class SQLiteMemorySource(MemorySource):
    """Bounded, exact-scope, read-only source over the bound OneMem SQLite DB."""

    def __init__(
        self,
        store: StateStore,
        path: Any,
        *,
        scope: Optional[str] = None,
        max_scope_rows: int = SQLITE_SOURCE_SCOPE_LIMIT,
        deadline_seconds: float = SQLITE_SOURCE_DEADLINE_SECONDS,
    ) -> None:
        if not isinstance(store, StateStore):
            raise ValueError("SQLiteMemorySource requires a StateStore")
        if not isinstance(path, (str, os.PathLike)):
            raise ValueError("invalid SQLite source path")
        if scope is not None and (type(scope) is not str or not scope or len(scope) > 128):
            raise ValueError("invalid SQLite source scope")
        if (
            type(max_scope_rows) is not int
            or isinstance(max_scope_rows, bool)
            or not 1 <= max_scope_rows <= SQLITE_SOURCE_SCOPE_LIMIT
        ):
            raise ValueError("max_scope_rows must be between 1 and %d" % SQLITE_SOURCE_SCOPE_LIMIT)
        if (
            isinstance(deadline_seconds, bool)
            or not isinstance(deadline_seconds, (int, float))
            or deadline_seconds <= 0
        ):
            raise ValueError("deadline_seconds must be positive")
        self.store = store
        self.path = Path(path).expanduser().absolute()
        self.scope = scope
        self.max_scope_rows = max_scope_rows
        self.deadline_seconds = float(deadline_seconds)

    @staticmethod
    def _incomplete(scope: str, reason: str) -> SourceScan:
        return SourceScan(scope=scope, documents=(), complete=False, reason=reason)

    def _load_rows(
        self,
        conn: Any,
        legacy: Any,
        scope: str,
        deadline: float,
    ) -> List[Dict[str, Any]]:
        if time.monotonic() >= deadline:
            raise _IncompleteScan("deadline")
        query = (
            "SELECT id,title,content,updated_at FROM docs WHERE "
            + legacy.SQLITE_PROJECT_SCOPE
            + " = ? ORDER BY id LIMIT ?"
        )
        rows = conn.execute(query, (scope, self.max_scope_rows + 1)).fetchall()
        if len(rows) > self.max_scope_rows:
            raise _IncompleteScan("scan_limit")
        return [dict(row) for row in rows]

    def _documents_from_rows(
        self,
        rows: List[Dict[str, Any]],
        scope: str,
        legacy: Any,
        deadline: float,
    ) -> List[SourceDocument]:
        try:
            return source_documents_from_rows(rows, scope, legacy, deadline=deadline)
        except SourceMappingIncomplete as incomplete:
            raise _IncompleteScan(incomplete.reason) from None

    def _scan_snapshot(self, scope: str, verified_digest: str, deadline: float) -> SourceScan:
        import sqlite3

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return self._incomplete(scope, "deadline")
        timeout = max(0.01, min(0.25, remaining))
        try:
            resolved = self.path.resolve(strict=True)
        except (OSError, RuntimeError, ValueError):
            return self._incomplete(scope, "target_unavailable")
        uri = resolved.as_uri() + "?mode=ro"
        conn: Any = None
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=timeout, isolation_level=None)
            conn.row_factory = sqlite3.Row
            # Defense in depth: mode=ro already rejects writes at the SQLite
            # layer.  No PRAGMA that mutates the file or journal mode is run.
            conn.execute("PRAGMA query_only = ON")
            conn.set_progress_handler(lambda: 1 if time.monotonic() >= deadline else 0, 1000)
            conn.execute("BEGIN")
            table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='docs'"
            ).fetchone()
            if table is None:
                return self._incomplete(scope, "missing_schema")
            legacy = _legacy_server()
            rows = self._load_rows(conn, legacy, scope, deadline)
            documents = self._documents_from_rows(rows, scope, legacy, deadline)
            # Confirm the path still resolves to the verified physical file
            # before releasing the snapshot result.
            try:
                current = sqlite_target_identity(self.path, scope)
            except TargetIdentityUnavailable:
                return self._incomplete(scope, "target_unavailable")
            if not hmac.compare_digest(
                _physical_id_digest("sqlite", current.physical_id), verified_digest
            ):
                return self._incomplete(scope, "target_changed")
            if time.monotonic() > deadline:
                return self._incomplete(scope, "deadline")
            return SourceScan(scope=scope, documents=tuple(documents), complete=True)
        except _IncompleteScan as incomplete:
            return self._incomplete(scope, incomplete.reason)
        except sqlite3.OperationalError as error:
            if "interrupt" in str(error).lower() or time.monotonic() >= deadline:
                return self._incomplete(scope, "deadline")
            return self._incomplete(scope, "snapshot_unavailable")
        except sqlite3.Error:
            return self._incomplete(scope, "snapshot_unavailable")
        except OSError:
            return self._incomplete(scope, "snapshot_unavailable")
        finally:
            if conn is not None:
                try:
                    conn.set_progress_handler(None, 0)
                except sqlite3.Error:
                    pass
                try:
                    conn.close()
                except sqlite3.Error:
                    pass

    def scan(self, scope: str, *, deadline: Optional[float] = None) -> SourceScan:
        if type(scope) is not str or not scope:
            raise SourceUnavailable()
        started = time.monotonic()
        if deadline is None:
            expires_at = started + self.deadline_seconds
        else:
            if isinstance(deadline, bool) or not isinstance(deadline, (int, float)):
                raise SourceUnavailable()
            expires_at = float(deadline)
        # Physical binding and exact-scope are verified before any database
        # file is opened.  Unavailable/replaced targets never fall through.
        snapshot = self.store.read_verified()
        target = snapshot.target
        if target.backend != "sqlite":
            raise TargetBackendMismatch()
        bound_scope = target.scope
        if scope != bound_scope or (self.scope is not None and self.scope != bound_scope):
            return self._incomplete(bound_scope, "scope_mismatch")
        identity = sqlite_target_identity(self.path, bound_scope)
        if not hmac.compare_digest(
            _physical_id_digest("sqlite", identity.physical_id), target.physical_id_digest
        ):
            raise TargetReplaced()
        if time.monotonic() >= expires_at:
            return self._incomplete(bound_scope, "deadline")
        return self._scan_snapshot(bound_scope, target.physical_id_digest, expires_at)


__all__ = [
    "SQLITE_SOURCE_BODY_LIMIT",
    "SQLITE_SOURCE_DEADLINE_SECONDS",
    "SQLITE_SOURCE_KEY_LIMIT",
    "SQLITE_SOURCE_SCOPE_LIMIT",
    "SQLiteMemorySource",
    "SQLiteTargetProvider",
    "sqlite_target_identity",
]
