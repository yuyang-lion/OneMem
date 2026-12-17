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

import hashlib
import os
from pathlib import Path
import re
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
    _TARGET_OBSERVATION_LIMIT,
)


SQLITE_SOURCE_SCOPE_LIMIT = 10000
SQLITE_SOURCE_DEADLINE_SECONDS = 1.5
SQLITE_SOURCE_KEY_LIMIT = SOURCE_KEY_LIMIT
SQLITE_SOURCE_BODY_LIMIT = SOURCE_BODY_LIMIT
_SQLITE_TARGET_IDENTITY_TABLE = "_onemem_target_identity"
_SQLITE_GENERATION_RE = re.compile(r"^[0-9a-f]{64}$")
_MAX_OBSERVATION_RETRIES = 64


class _IncompleteScan(Exception):
    """Internal signal that completeness could not be proven."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class _ObservationConflict(Exception):
    """The SQLite snapshot was older than a concurrent observation."""


def sqlite_target_identity(path: Any, scope: str = "global") -> TargetIdentity:
    """Resolve the physical identity of an existing SQLite file.

    The identity combines the canonical path with the opened file's device,
    inode, creation time and the random database generation stored by
    ``SQLiteBackend`` in its private identity table.  The generation is read
    through a read-only SQLite transaction, so a committed WAL restore is
    visible even while another connection still holds the destination open.
    Missing or malformed identity metadata yields
    :class:`TargetIdentityUnavailable`; nothing is created, repaired or
    migrated here.
    """

    if not isinstance(path, (str, os.PathLike)):
        raise TargetIdentityUnavailable()
    candidate = Path(path).expanduser()
    try:
        resolved = candidate.resolve(strict=True)
        precheck = os.stat(str(resolved))
        if not stat.S_ISREG(precheck.st_mode):
            raise TargetIdentityUnavailable()
    except TargetIdentityUnavailable:
        raise
    except (OSError, RuntimeError, ValueError):
        raise TargetIdentityUnavailable() from None

    generation = _sqlite_generation_from_file(resolved)
    try:
        info = os.stat(str(resolved))
        if not stat.S_ISREG(info.st_mode):
            raise TargetIdentityUnavailable()
        if not _same_sqlite_file(precheck, info):
            raise TargetReplaced()
    except TargetIdentityUnavailable:
        raise
    except OSError:
        raise TargetIdentityUnavailable() from None
    parts = _sqlite_identity_parts(resolved, info, generation)
    try:
        return TargetIdentity(backend="sqlite", physical_id="#".join(parts), scope=scope)
    except ValueError:
        raise TargetIdentityUnavailable() from None


def _same_sqlite_file(left: os.stat_result, right: os.stat_result) -> bool:
    if left.st_dev != right.st_dev or left.st_ino != right.st_ino:
        return False
    left_birth = getattr(left, "st_birthtime_ns", None)
    right_birth = getattr(right, "st_birthtime_ns", None)
    if (
        isinstance(left_birth, int)
        and left_birth > 0
        and isinstance(right_birth, int)
        and right_birth > 0
        and left_birth != right_birth
    ):
        return False
    return True


def _sqlite_identity_parts(resolved: Path, info: os.stat_result, generation: str) -> List[str]:
    parts = [
        "sqlite-file:" + str(resolved),
        "dev=%d" % info.st_dev,
        "ino=%d" % info.st_ino,
        "generation-schema=v1",
        "generation=" + generation,
    ]
    birth = getattr(info, "st_birthtime_ns", None)
    if isinstance(birth, int) and birth > 0:
        parts.append("btime=%d" % birth)
    return parts


def _sqlite_generation_from_connection(conn: Any) -> str:
    _validate_identity_table(conn)
    rows = conn.execute(
        "SELECT singleton, generation FROM main." + _SQLITE_TARGET_IDENTITY_TABLE
    ).fetchall()
    if (
        len(rows) != 1
        or type(rows[0][0]) is not int
        or rows[0][0] != 1
        or type(rows[0][1]) is not str
        or _SQLITE_GENERATION_RE.fullmatch(rows[0][1]) is None
    ):
        raise TargetIdentityUnavailable()
    return rows[0][1]


def _validate_identity_table(conn: Any) -> None:
    rows = conn.execute(
        "SELECT type, tbl_name, sql FROM main.sqlite_schema WHERE name = ?",
        (_SQLITE_TARGET_IDENTITY_TABLE,),
    ).fetchall()
    if len(rows) != 1 or rows[0][0] != "table" or rows[0][1] != _SQLITE_TARGET_IDENTITY_TABLE:
        raise TargetIdentityUnavailable()
    raw_sql = rows[0][2]
    if type(raw_sql) is not str:
        raise TargetIdentityUnavailable()
    normalized = re.sub(r"\s+", "", raw_sql).replace('"', "").replace("`", "").replace("[", "").replace("]", "").lower()
    expected = (
        "createtable_onemem_target_identity("
        "singletonintegerprimarykeycheck(singleton=1),"
        "generationtextnotnull"
        ")"
    )
    if normalized != expected:
        raise TargetIdentityUnavailable()
    columns = conn.execute(
        "PRAGMA main.table_info(" + _SQLITE_TARGET_IDENTITY_TABLE + ")"
    ).fetchall()
    if (
        len(columns) != 2
        or tuple(columns[0])[:6] != (0, "singleton", "INTEGER", 0, None, 1)
        or tuple(columns[1])[:6] != (1, "generation", "TEXT", 1, None, 0)
    ):
        raise TargetIdentityUnavailable()
    related = conn.execute(
        "SELECT type FROM main.sqlite_schema WHERE tbl_name = ? AND type IN ('index', 'trigger')",
        (_SQLITE_TARGET_IDENTITY_TABLE,),
    ).fetchall()
    if related:
        raise TargetIdentityUnavailable()


def _sqlite_generation_from_file(resolved: Path) -> str:
    import sqlite3

    conn: Any = None
    try:
        conn = sqlite3.connect(
            resolved.as_uri() + "?mode=ro",
            uri=True,
            timeout=0.25,
            isolation_level=None,
        )
        conn.execute("PRAGMA query_only = ON")
        conn.execute("BEGIN")
        return _sqlite_generation_from_connection(conn)
    except TargetIdentityUnavailable:
        raise
    except (sqlite3.Error, OSError, RuntimeError, ValueError):
        raise TargetIdentityUnavailable() from None
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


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

    def _scan_snapshot(
        self,
        snapshot: Any,
        scope: str,
        deadline: float,
    ) -> SourceScan:
        import sqlite3

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return self._incomplete(scope, "deadline")
        timeout = max(0.01, min(0.25, remaining))
        try:
            resolved = self.path.resolve(strict=True)
        except (OSError, RuntimeError, ValueError):
            raise TargetIdentityUnavailable() from None
        try:
            before = os.stat(str(resolved))
            if not stat.S_ISREG(before.st_mode):
                raise TargetIdentityUnavailable()
        except OSError:
            raise TargetIdentityUnavailable() from None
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
            try:
                snapshot_generation = _sqlite_generation_from_connection(conn)
                after_open = os.stat(str(resolved))
            except TargetIdentityUnavailable:
                raise
            except (OSError, RuntimeError, ValueError):
                return self._incomplete(scope, "target_unavailable")
            identity = TargetIdentity(
                backend="sqlite",
                physical_id="#".join(
                    _sqlite_identity_parts(resolved, after_open, snapshot_generation)
                ),
                scope=scope,
            )
            # This verifies the same committed SQLite snapshot that supplied
            # the generation and emits only hashes for rollback observation.
            self.store.verify_resolved_target(snapshot, identity)
            if not _same_sqlite_file(before, after_open):
                # The pathname changed between the initial stat and the opened
                # transaction.  Persist the old-binding invalidation before
                # returning failure; it is safe even if a concurrent owner
                # rebind already replaced this binding.
                self.store.invalidate_target_binding(snapshot, reason="replaced")
                raise TargetReplaced()
            table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='docs'"
            ).fetchone()
            if table is None:
                return self._incomplete(scope, "missing_schema")
            prior_doc_ids = self.store.observed_target_doc_ids(snapshot)
            present_prior_hashes = _present_prior_row_hashes(
                conn,
                prior_doc_ids,
                target_digest=snapshot.target.physical_id_digest,
                scope=scope,
            )
            legacy = _legacy_server()
            rows = self._load_rows(conn, legacy, scope, deadline)
            documents = self._documents_from_rows(rows, scope, legacy, deadline)
            # The identity and rows were read in one SQLite snapshot.  Confirm
            # that the pathname still names that same physical file before
            # releasing the result; WAL-committed replacement is already
            # reflected by the snapshot generation above.
            try:
                current_path = os.stat(str(resolved))
            except OSError:
                return self._incomplete(scope, "target_unavailable")
            if not _same_sqlite_file(before, current_path):
                self.store.invalidate_target_binding(snapshot, reason="replaced")
                return self._incomplete(scope, "target_changed")
            if time.monotonic() > deadline:
                return self._incomplete(scope, "deadline")
            observation = _snapshot_row_observations(
                rows,
                target_digest=snapshot.target.physical_id_digest,
                scope=scope,
                limit=_TARGET_OBSERVATION_LIMIT,
            )
            if observation is not None:
                observed_rows, observed_doc_ids = observation
                recorded = self.store.observe_target_rows(
                    snapshot,
                    observed_rows,
                    observed_doc_ids=observed_doc_ids,
                    present_prior_row_hashes=present_prior_hashes,
                )
                if not recorded:
                    raise _ObservationConflict()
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
        # A SQLite snapshot is usable only if it is still newer than every
        # observation committed before it is recorded.  On conflict, discard
        # the snapshot and retry from fresh private state within the deadline.
        bound_scope = scope
        for _attempt in range(_MAX_OBSERVATION_RETRIES):
            if time.monotonic() >= expires_at:
                return self._incomplete(bound_scope, "deadline")
            snapshot = self.store.read()
            target = snapshot.target
            if target.backend != "sqlite":
                raise TargetBackendMismatch()
            if snapshot.target_invalidated:
                raise TargetReplaced()
            bound_scope = target.scope
            if scope != bound_scope or (self.scope is not None and self.scope != bound_scope):
                return self._incomplete(bound_scope, "scope_mismatch")
            try:
                return self._scan_snapshot(snapshot, bound_scope, expires_at)
            except _ObservationConflict:
                continue
        return self._incomplete(bound_scope, "verification_incomplete")


def _snapshot_row_observations(
    rows: List[Dict[str, Any]],
    *,
    target_digest: str,
    scope: str,
    limit: int,
) -> Optional[tuple[Dict[str, str], List[str]]]:
    if len(rows) > limit:
        return None
    observed: Dict[str, str] = {}
    doc_ids: List[str] = []
    for row in rows:
        doc_id = row.get("id")
        if (
            type(doc_id) is not str
            or not doc_id
            or len(doc_id) > 256
            or any(ord(char) < 32 or ord(char) == 127 for char in doc_id)
        ):
            return None
        identity_digest = _row_identity_digest(target_digest, scope, doc_id)

        content_digest = hashlib.sha256()
        content_digest.update(b"onemem-sqlite-observed-row-content-v1\x00")
        _hash_observation_part(content_digest, target_digest)
        _hash_observation_part(content_digest, scope)
        for key in ("id", "title", "content", "updated_at"):
            _hash_observation_part(content_digest, row.get(key))
        observed[identity_digest] = content_digest.hexdigest()
        doc_ids.append(doc_id)
    return observed, doc_ids


def _row_identity_digest(target_digest: str, scope: str, doc_id: str) -> str:
    identity_digest = hashlib.sha256()
    identity_digest.update(b"onemem-sqlite-observed-row-id-v1\x00")
    _hash_observation_part(identity_digest, target_digest)
    _hash_observation_part(identity_digest, scope)
    _hash_observation_part(identity_digest, doc_id)
    return identity_digest.hexdigest()


def _present_prior_row_hashes(
    conn: Any,
    prior_doc_ids: List[str],
    *,
    target_digest: str,
    scope: str,
) -> set[str]:
    """Check which previously observed doc IDs still exist, without reading bodies."""

    if not prior_doc_ids:
        return set()
    present_ids: set[str] = set()
    for offset in range(0, len(prior_doc_ids), 400):
        chunk = prior_doc_ids[offset:offset + 400]
        placeholders = ",".join("?" for _ in chunk)
        rows = conn.execute(
            "SELECT id FROM docs WHERE id IN (" + placeholders + ")",
            tuple(chunk),
        ).fetchall()
        present_ids.update(row[0] for row in rows)
    return {
        _row_identity_digest(target_digest, scope, doc_id)
        for doc_id in present_ids
    }


def _hash_observation_part(digest: Any, value: Any) -> None:
    if value is None:
        raw = b"n"
    elif isinstance(value, bytes):
        raw = b"b" + value
    else:
        raw = b"s" + str(value).encode("utf-8", "surrogatepass")
    digest.update(len(raw).to_bytes(8, "big"))
    digest.update(raw)


__all__ = [
    "SQLITE_SOURCE_BODY_LIMIT",
    "SQLITE_SOURCE_DEADLINE_SECONDS",
    "SQLITE_SOURCE_KEY_LIMIT",
    "SQLITE_SOURCE_SCOPE_LIMIT",
    "SQLiteMemorySource",
    "SQLiteTargetProvider",
    "sqlite_target_identity",
]
