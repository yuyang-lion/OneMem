"""Bounded, read-only WeKnora source for ``memory_bootstrap`` (B1 T06).

The adapter uses only the installation's configured main knowledge base and
the existing WeKnora API credentials.  It enumerates the authoritative
catalog, reads original Markdown from document details, uses no semantic
recall or chunk endpoints, and re-verifies the catalog and every in-scope
eligible original inside one overall deadline.  Importing this module does
not import ``sqlite3`` or ``weknora_receipts`` and does not open a socket.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import math
import time
from typing import Any, Callable, Dict, Mapping, Optional, Tuple
import urllib.parse

from .bootstrap import (
    BOOTSTRAP_ELIGIBLE_TYPES,
    SOURCE_STATUS_UNVERIFIABLE,
    MemorySource,
    SourceDocument,
    SourceScan,
    SourceUnavailable,
)
from .deadline import effective_deadline
from .source_mapping import (
    SOURCE_BODY_LIMIT,
    SOURCE_KEY_LIMIT,
    SourceMappingIncomplete,
    parse_source_records,
    source_documents_from_current,
    valid_doc_id,
)
from .state import (
    StateStore,
    TargetBackendMismatch,
    TargetIdentity,
    TargetIdentityUnavailable,
    TargetReplaced,
    _physical_id_digest,
    normalize_utc,
)


WEKNORA_SOURCE_SCAN_LIMIT = 1000
WEKNORA_SOURCE_SCOPE_LIMIT = WEKNORA_SOURCE_SCAN_LIMIT
WEKNORA_SOURCE_DETAIL_LIMIT = 30
WEKNORA_SOURCE_DEADLINE_SECONDS = 1.5
WEKNORA_SOURCE_FINAL_RESERVE_SECONDS = 0.35
WEKNORA_SOURCE_PAGE_SIZE = 100
WEKNORA_SOURCE_MAX_PAGE_SIZE = 100
WEKNORA_SOURCE_KEY_LIMIT = SOURCE_KEY_LIMIT
WEKNORA_SOURCE_BODY_LIMIT = SOURCE_BODY_LIMIT

_DEFAULT_MAIN_KEYS = (
    "WEKNORA_BASE_URL",
    "WEKNORA_API_KEY",
    "WEKNORA_KB_ID",
    "WEKNORA_VERIFY_SSL",
)
_PLACEHOLDERS = ("replace-with-your", "your-weknora-host")
_REVISION_EVIDENCE_KEYS = (
    "updated_at",
    "updated_time",
    "updatedAt",
    "modified_at",
    "modifiedAt",
    "version",
    "revision",
    "content_hash",
    "contentHash",
    "hash",
    "checksum",
    "sha256",
    "md5",
    "etag",
    "file_hash",
)


class _IncompleteScan(Exception):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _validate_scope(value: Any) -> str:
    if type(value) is not str or not value or len(value) > 128:
        raise ValueError("invalid WeKnora target scope")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("invalid WeKnora target scope")
    return value


def _copy_main_config(cfg: Any) -> Dict[str, str]:
    if not isinstance(cfg, Mapping):
        raise ValueError("invalid WeKnora configuration")
    backend = cfg.get("MEMORY_BACKEND")
    if backend is not None and type(backend) is not str:
        raise ValueError("invalid WeKnora backend selection")
    name = (backend or "").strip().lower() or "weknora"
    if name != "weknora":
        raise ValueError("WeKnora source requires a WeKnora installation")
    copied = {"MEMORY_BACKEND": "weknora"}
    for key in _DEFAULT_MAIN_KEYS:
        value = cfg.get(key)
        if type(value) is str:
            copied[key] = value
    return copied


def _normalize_base_url(value: Any) -> str:
    if type(value) is not str:
        raise ValueError("invalid WeKnora base URL")
    raw = value.strip()
    if not raw or len(raw) > 2048 or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in raw):
        raise ValueError("invalid WeKnora base URL")
    parts = urllib.parse.urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("invalid WeKnora base URL")
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        raise ValueError("invalid WeKnora base URL")
    try:
        port = parts.port
    except ValueError:
        raise ValueError("invalid WeKnora base URL") from None
    host = parts.hostname.lower()
    if ":" in host:
        host = "[" + host + "]"
    default_port = 443 if scheme == "https" else 80
    netloc = host + ((":%d" % port) if port is not None and port != default_port else "")
    path = parts.path.rstrip("/")
    if any(segment in (".", "..") for segment in path.split("/")):
        raise ValueError("invalid WeKnora base URL")
    return urllib.parse.urlunsplit((scheme, netloc, path, "", ""))


def _validated_main_config(cfg: Any) -> Dict[str, str]:
    main = _copy_main_config(cfg)
    base_url = _normalize_base_url(main.get("WEKNORA_BASE_URL"))
    api_key = main.get("WEKNORA_API_KEY")
    if (
        type(api_key) is not str or not api_key.strip() or len(api_key) > 4096
        or any(ord(char) < 32 or ord(char) == 127 for char in api_key)
        or any(marker in api_key.lower() for marker in _PLACEHOLDERS)
    ):
        raise ValueError("invalid WeKnora credential")
    kb_id = main.get("WEKNORA_KB_ID")
    if (
        type(kb_id) is not str or not 1 <= len(kb_id) <= 256 or kb_id != kb_id.strip()
        or any(char.isspace() or char in "/?#" or ord(char) < 32 or ord(char) == 127 for char in kb_id)
        or any(marker in kb_id.lower() for marker in _PLACEHOLDERS)
    ):
        raise ValueError("invalid WeKnora knowledge base")
    normalized = {
        "MEMORY_BACKEND": "weknora",
        "WEKNORA_BASE_URL": base_url,
        "WEKNORA_API_KEY": api_key,
        "WEKNORA_KB_ID": kb_id,
    }
    verify_ssl = main.get("WEKNORA_VERIFY_SSL")
    if type(verify_ssl) is str and len(verify_ssl) <= 16 and "\n" not in verify_ssl:
        normalized["WEKNORA_VERIFY_SSL"] = verify_ssl
    return normalized


def _call_request(
    transport: Optional[Callable[..., Any]],
    cfg: Dict[str, str],
    method: str,
    path: str,
    *,
    timeout: float,
) -> Any:
    if transport is not None:
        return transport(cfg, method, path, retry=False, timeout=timeout)
    # Resolve the legacy transport only when a real request is made.  Importing
    # server does not import sqlite3 or weknora_receipts.
    import server as legacy  # type: ignore[import-not-found]

    return legacy.api_request(cfg, method, path, retry=False, timeout=timeout)


def _created_marker(value: Any) -> Any:
    if value is None:
        return None
    if type(value) is str and 1 <= len(value) <= 64:
        return ["string", value]
    if type(value) is int and -(2 ** 63) <= value < 2 ** 63:
        return ["number", str(value)]
    if type(value) is float and math.isfinite(value):
        return ["number", str(value)]
    return None


def weknora_target_identity(
    cfg: Any,
    scope: str = "global",
    *,
    transport: Optional[Callable[..., Any]] = None,
    timeout: float = WEKNORA_SOURCE_DEADLINE_SECONDS,
) -> TargetIdentity:
    """Resolve the authoritative physical target of the configured main KB."""

    scope = _validate_scope(scope)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be positive")
    try:
        main = _validated_main_config(cfg)
    except Exception:
        raise TargetIdentityUnavailable() from None
    kb_id = main["WEKNORA_KB_ID"]
    path = "/api/v1/knowledge-bases/%s" % urllib.parse.quote(kb_id, safe="")
    try:
        response = _call_request(transport, main, "GET", path, timeout=float(timeout))
    except Exception:
        raise TargetIdentityUnavailable() from None
    if not isinstance(response, tuple) or len(response) != 2:
        raise TargetIdentityUnavailable()
    status, payload = response
    if (
        status != 200 or not isinstance(payload, dict) or payload.get("success") is False
        or not isinstance(payload.get("data"), dict)
    ):
        raise TargetIdentityUnavailable()
    data = payload["data"]
    if data.get("id") != kb_id:
        raise TargetIdentityUnavailable()
    physical = json.dumps(
        ["weknora-kb-v1", main["WEKNORA_BASE_URL"], kb_id, _created_marker(data.get("created_at"))],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    try:
        return TargetIdentity(backend="weknora", physical_id=physical, scope=scope)
    except ValueError:
        raise TargetIdentityUnavailable() from None


class WeKnoraTargetProvider:
    """Trusted target provider for one configured WeKnora main knowledge base."""

    def __init__(
        self,
        cfg: Any,
        *,
        transport: Optional[Callable[..., Any]] = None,
        timeout_seconds: float = WEKNORA_SOURCE_DEADLINE_SECONDS,
        scope: str = "global",
    ) -> None:
        self._cfg = _copy_main_config(cfg)
        self.scope = _validate_scope(scope)
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0
        ):
            raise ValueError("timeout_seconds must be positive")
        self.timeout_seconds = float(timeout_seconds)
        self._transport = transport

    def __call__(self) -> TargetIdentity:
        return weknora_target_identity(
            self._cfg,
            self.scope,
            transport=self._transport,
            timeout=self.timeout_seconds,
        )

    def resolve_until(self, deadline: float) -> TargetIdentity:
        """Resolve within a caller's overall monotonic deadline."""

        remaining = float(deadline) - time.monotonic()
        if remaining <= 0:
            raise TargetIdentityUnavailable()
        return weknora_target_identity(
            self._cfg,
            self.scope,
            transport=self._transport,
            timeout=max(0.001, remaining),
        )


def _is_timeout_error(error: BaseException) -> bool:
    return isinstance(error, TimeoutError) or isinstance(getattr(error, "reason", None), TimeoutError)


class WeKnoraMemorySource(MemorySource):
    """Exact-scope, read-only source backed by original WeKnora Markdown."""

    def __init__(
        self,
        store: StateStore,
        cfg: Any,
        *,
        scope: Optional[str] = None,
        transport: Optional[Callable[..., Any]] = None,
        max_scan_rows: int = WEKNORA_SOURCE_SCAN_LIMIT,
        max_detail_reads: int = WEKNORA_SOURCE_DETAIL_LIMIT,
        page_size: int = WEKNORA_SOURCE_PAGE_SIZE,
        deadline_seconds: float = WEKNORA_SOURCE_DEADLINE_SECONDS,
        final_reserve_seconds: float = WEKNORA_SOURCE_FINAL_RESERVE_SECONDS,
        clock: Optional[Callable[[], datetime]] = None,
    ) -> None:
        if not isinstance(store, StateStore):
            raise ValueError("WeKnoraMemorySource requires a StateStore")
        self._cfg = _copy_main_config(cfg)
        if scope is not None:
            scope = _validate_scope(scope)
        if type(max_scan_rows) is not int or not 1 <= max_scan_rows <= WEKNORA_SOURCE_SCAN_LIMIT:
            raise ValueError("max_scan_rows is outside the supported limit")
        if type(max_detail_reads) is not int or not 0 <= max_detail_reads <= WEKNORA_SOURCE_DETAIL_LIMIT:
            raise ValueError("max_detail_reads is outside the supported limit")
        if type(page_size) is not int or not 1 <= page_size <= WEKNORA_SOURCE_MAX_PAGE_SIZE:
            raise ValueError("page_size is outside the supported limit")
        if (
            isinstance(deadline_seconds, bool)
            or not isinstance(deadline_seconds, (int, float))
            or not math.isfinite(deadline_seconds)
            or deadline_seconds <= 0
        ):
            raise ValueError("deadline_seconds must be positive")
        if (
            isinstance(final_reserve_seconds, bool)
            or not isinstance(final_reserve_seconds, (int, float))
            or not math.isfinite(final_reserve_seconds)
            or final_reserve_seconds < 0
            or final_reserve_seconds >= deadline_seconds
        ):
            raise ValueError("final_reserve_seconds must be between zero and deadline_seconds")
        self.store = store
        self.scope = scope
        self._transport = transport
        self.max_scan_rows = max_scan_rows
        self.max_detail_reads = max_detail_reads
        self.page_size = page_size
        self.deadline_seconds = float(deadline_seconds)
        self.final_reserve_seconds = float(final_reserve_seconds)
        self._clock = clock or store.now

    @staticmethod
    def _incomplete(scope: str, reason: str) -> SourceScan:
        return SourceScan(scope=scope, documents=(), complete=False, reason=reason)

    @staticmethod
    def _catalog_row_fingerprint(row: Dict[str, Any]) -> str:
        """Hash every catalog field that can describe revision or lifecycle."""

        try:
            encoded = json.dumps(
                row,
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        except (TypeError, ValueError, UnicodeEncodeError):
            raise _IncompleteScan("catalog_unavailable") from None
        return hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def _version_evidence(source: Dict[str, Any]) -> Dict[str, Any]:
        evidence: Dict[str, Any] = {}
        metadata = source.get("metadata")
        containers = [("", source)]
        if isinstance(metadata, dict):
            containers.append(("metadata.", metadata))
        for prefix, container in containers:
            for key in _REVISION_EVIDENCE_KEYS:
                value = container.get(key)
                if (
                    value is not None
                    and type(value) is not bool
                    and type(value) in (str, int, float)
                    and value != ""
                ):
                    evidence[prefix + key] = value
        content = None
        if isinstance(metadata, dict) and type(metadata.get("content")) is str:
            content = metadata["content"]
        elif type(source.get("content")) is str:
            content = source["content"]
        if content is not None:
            evidence["content_sha256"] = hashlib.sha256(content.encode("utf-8")).hexdigest()
        if type(source.get("title")) is str:
            evidence["title"] = source["title"]
        if type(source.get("knowledge_base_id")) is str:
            evidence["knowledge_base_id"] = source["knowledge_base_id"]
        return evidence

    @classmethod
    def _catalog_row_version_evidence(cls, row: Dict[str, Any], kb_id: str) -> bool:
        """Return true only when a list row can prove its original is stable.

        Inline original Markdown is direct evidence.  When the catalog omits
        content, a server-provided revision field is required; a matching ID
        or count alone is deliberately insufficient.
        """

        metadata = row.get("metadata")
        if (
            row.get("knowledge_base_id") == kb_id
            and type(row.get("title")) is str
            and isinstance(metadata, dict)
            and type(metadata.get("content")) is str
        ):
            return True
        evidence = cls._version_evidence(row)
        return any(
            key == "content_sha256"
            or key in _REVISION_EVIDENCE_KEYS
            or (
                key.startswith("metadata.")
                and key[len("metadata."):] in _REVISION_EVIDENCE_KEYS
            )
            for key in evidence
        )

    @classmethod
    def _versions_compatible(
        cls,
        catalog_row: Dict[str, Any],
        original: Dict[str, Any],
    ) -> bool:
        catalog_evidence = cls._version_evidence(catalog_row)
        original_evidence = original.get("_version_evidence")
        if not isinstance(original_evidence, dict):
            original_evidence = cls._version_evidence(original)
        shared = set(catalog_evidence).intersection(original_evidence)
        revision_shared = {
            key for key in shared
            if key == "content_sha256"
            or key in _REVISION_EVIDENCE_KEYS
            or (
                key.startswith("metadata.")
                and key[len("metadata."):] in _REVISION_EVIDENCE_KEYS
            )
        }
        if not revision_shared:
            # A title or knowledge-base match alone says nothing about the
            # document revision.  Without a shared comparable revision field,
            # the pair cannot prove that directory and original describe the
            # same version.
            return False
        return all(catalog_evidence[key] == original_evidence[key] for key in shared)

    def _now(self) -> datetime:
        return normalize_utc(self._clock())

    def _request(
        self,
        main: Dict[str, str],
        path: str,
        *,
        deadline: float,
        timeout_limit: float,
    ) -> Tuple[int, Any]:
        limit = min(deadline, timeout_limit)
        remaining = limit - time.monotonic()
        if remaining <= 0:
            raise _IncompleteScan("deadline")
        try:
            response = _call_request(self._transport, main, "GET", path, timeout=max(0.001, remaining))
        except Exception as error:
            if _is_timeout_error(error) or time.monotonic() >= deadline:
                raise _IncompleteScan("deadline") from None
            raise _IncompleteScan("catalog_unavailable") from None
        if time.monotonic() >= deadline:
            raise _IncompleteScan("deadline")
        if not isinstance(response, tuple) or len(response) != 2 or type(response[0]) is not int:
            raise _IncompleteScan("catalog_unavailable")
        return response

    def _catalog_page(
        self,
        main: Dict[str, str],
        page: int,
        *,
        deadline: float,
        timeout_limit: float,
    ) -> Tuple[list, Optional[int]]:
        params = urllib.parse.urlencode({
            "page": str(page),
            "page_size": str(self.page_size),
            "sort_by": "created_at",
            "sort_order": "desc",
        })
        kb_id = main["WEKNORA_KB_ID"]
        path = "/api/v1/knowledge-bases/%s/knowledge?%s" % (
            urllib.parse.quote(kb_id, safe=""), params
        )
        status, payload = self._request(main, path, deadline=deadline, timeout_limit=timeout_limit)
        if status != 200 or not isinstance(payload, dict) or payload.get("success") is False:
            raise _IncompleteScan("catalog_unavailable")
        rows = payload.get("data")
        if rows is None and "data" in payload:
            rows = []
        if not isinstance(rows, list) or len(rows) > self.page_size:
            raise _IncompleteScan("catalog_unavailable")
        total = payload.get("total")
        if total is not None and (type(total) is not int or total < 0):
            raise _IncompleteScan("catalog_unavailable")
        seen_page = set()
        for row in rows:
            if not isinstance(row, dict) or not valid_doc_id(row.get("id")):
                raise _IncompleteScan("catalog_unavailable")
            if row["id"] in seen_page:
                raise _IncompleteScan("catalog_unstable")
            seen_page.add(row["id"])
        offset = (page - 1) * self.page_size
        if total is not None:
            if offset + len(rows) > total:
                raise _IncompleteScan("catalog_unavailable")
            if len(rows) < self.page_size and offset + len(rows) < total:
                raise _IncompleteScan("catalog_unavailable")
        return rows, total

    def _enumerate_catalog(
        self,
        main: Dict[str, str],
        *,
        deadline: float,
        timeout_limit: float,
        recheck: bool = False,
    ) -> Tuple[list, Optional[int]]:
        page = 1
        offset = 0
        records = []
        seen = set()
        expected_total = None
        total_observed = False
        while True:
            try:
                rows, total = self._catalog_page(
                    main, page, deadline=deadline, timeout_limit=timeout_limit
                )
            except _IncompleteScan as incomplete:
                if recheck and incomplete.reason == "catalog_unstable":
                    raise _IncompleteScan("catalog_changed") from None
                raise
            if total is not None:
                if not total_observed:
                    expected_total = total
                    total_observed = True
                elif total != expected_total:
                    raise _IncompleteScan("catalog_changed" if recheck else "catalog_unstable")
            elif total_observed:
                raise _IncompleteScan("catalog_changed" if recheck else "catalog_unstable")
            if expected_total is not None:
                if expected_total > self.max_scan_rows:
                    raise _IncompleteScan("catalog_changed" if recheck else "scan_limit")
                if offset + len(rows) > expected_total:
                    raise _IncompleteScan("catalog_unavailable")
            for row in rows:
                if row["id"] in seen:
                    raise _IncompleteScan("catalog_changed" if recheck else "catalog_unstable")
                if len(records) >= self.max_scan_rows:
                    raise _IncompleteScan("catalog_changed" if recheck else "scan_limit")
                seen.add(row["id"])
                records.append(row)
            offset += len(rows)
            if len(rows) < self.page_size:
                if expected_total is not None and offset != expected_total:
                    raise _IncompleteScan("catalog_unavailable")
                break
            if expected_total is not None and offset == expected_total:
                break
            page += 1
        return records, expected_total

    @staticmethod
    def _inline_original(row: Dict[str, Any], kb_id: str) -> Optional[Dict[str, Any]]:
        if row.get("knowledge_base_id") != kb_id:
            return None
        title = row.get("title")
        metadata = row.get("metadata")
        if type(title) is not str or not isinstance(metadata, dict):
            return None
        content = metadata.get("content")
        if type(content) is not str:
            return None
        return {
            "id": row["id"],
            "title": title,
            "content": content,
            "updated_at": row.get("updated_at"),
            "knowledge_base_id": kb_id,
            "_version_evidence": WeKnoraMemorySource._version_evidence(row),
        }

    def _detail_original(
        self,
        main: Dict[str, str],
        doc_id: str,
        *,
        deadline: float,
        timeout_limit: float,
        detail_reads: int,
    ) -> Tuple[str, Optional[Dict[str, Any]], int]:
        if detail_reads >= self.max_detail_reads:
            raise _IncompleteScan("detail_limit")
        detail_reads += 1
        kb_id = main["WEKNORA_KB_ID"]
        path = "/api/v1/knowledge/%s" % urllib.parse.quote(doc_id, safe="")
        status, payload = self._request(main, path, deadline=deadline, timeout_limit=timeout_limit)
        if status == 404:
            raise _IncompleteScan("catalog_changed")
        if status != 200 or not isinstance(payload, dict) or payload.get("success") is False:
            raise _IncompleteScan("catalog_unavailable")
        detail = payload.get("data")
        if not isinstance(detail, dict) or detail.get("id") != doc_id:
            raise _IncompleteScan("catalog_unavailable")
        owner = detail.get("knowledge_base_id")
        if type(owner) is not str or not owner:
            raise _IncompleteScan("catalog_unavailable")
        if owner != kb_id:
            return "foreign", None, detail_reads
        title = detail.get("title")
        metadata = detail.get("metadata")
        content = metadata.get("content") if isinstance(metadata, dict) else None
        if type(title) is not str or type(content) is not str:
            return "no_original", None, detail_reads
        return "document", {
            "id": doc_id,
            "title": title,
            "content": content,
            "updated_at": detail.get("updated_at"),
            "knowledge_base_id": kb_id,
            "_version_evidence": WeKnoraMemorySource._version_evidence(detail),
        }, detail_reads

    def _scan_bound(
        self,
        bound_scope: str,
        target_physical_digest: str,
        *,
        started: float,
        expires_at: float,
    ) -> SourceScan:
        if time.monotonic() >= expires_at:
            return self._incomplete(bound_scope, "deadline")
        try:
            main = _validated_main_config(self._cfg)
        except Exception:
            raise TargetIdentityUnavailable() from None
        try:
            identity = weknora_target_identity(
                main,
                bound_scope,
                transport=self._transport,
                timeout=max(0.001, expires_at - time.monotonic()),
            )
        except ValueError:
            raise TargetIdentityUnavailable() from None
        digest = _physical_id_digest("weknora", identity.physical_id)
        if digest != target_physical_digest:
            raise TargetReplaced()

        window = max(0.0, expires_at - started)
        final_reserve = min(self.final_reserve_seconds, window * 0.5)
        discovery_limit = max(started, expires_at - final_reserve)
        check_reserve = min(0.1, final_reserve * 0.5)
        final_detail_limit = max(discovery_limit, expires_at - check_reserve)
        detail_reads = 0
        try:
            catalog_rows, initial_total = self._enumerate_catalog(
                main, deadline=expires_at, timeout_limit=discovery_limit
            )
            kb_id = main["WEKNORA_KB_ID"]
            initial_catalog_ids = [row["id"] for row in catalog_rows]
            initial_fingerprints = {}
            for row in catalog_rows:
                if not self._catalog_row_version_evidence(row, kb_id):
                    raise _IncompleteScan("catalog_unavailable")
                initial_fingerprints[row["id"]] = self._catalog_row_fingerprint(row)
            documents_with_original = []
            originals_by_id = {}
            unverified_ids = set()
            for row in catalog_rows:
                if time.monotonic() >= discovery_limit:
                    raise _IncompleteScan("deadline")
                original = self._inline_original(row, kb_id)
                if original is not None:
                    documents_with_original.append(original)
                    originals_by_id[row["id"]] = original
                    continue
                kind, original, detail_reads = self._detail_original(
                    main,
                    row["id"],
                    deadline=expires_at,
                    timeout_limit=discovery_limit,
                    detail_reads=detail_reads,
                )
                if kind == "foreign":
                    continue
                if kind == "no_original":
                    unverified_ids.add(row["id"])
                    continue
                if original is not None:
                    documents_with_original.append(original)
                    originals_by_id[row["id"]] = original

            legacy = self._legacy_server()
            try:
                initial_records, raw_by_id = parse_source_records(
                    documents_with_original, bound_scope, legacy, deadline=discovery_limit
                )
                initial_current = legacy._current_project_records(initial_records)
            except SourceMappingIncomplete as incomplete:
                raise _IncompleteScan(incomplete.reason) from None
            except Exception:
                raise _IncompleteScan("lifecycle_unavailable") from None
            eligible_records = [
                record for record in initial_records
                if record.get("type") in BOOTSTRAP_ELIGIBLE_TYPES
            ]
            eligible_ids = {record["doc_id"] for record in eligible_records}
            initial_records_by_id = {
                record["doc_id"]: record for record in initial_records
            }
            final_records_by_id = {
                record["doc_id"]: record for record in initial_records
            }
            final_originals_by_id = {}
            changed_ids = set()
            for initial_record in eligible_records:
                if time.monotonic() >= final_detail_limit:
                    raise _IncompleteScan("deadline")
                kind, original, detail_reads = self._detail_original(
                    main,
                    initial_record["doc_id"],
                    deadline=expires_at,
                    timeout_limit=final_detail_limit,
                    detail_reads=detail_reads,
                )
                if kind != "document" or original is None:
                    raise _IncompleteScan("catalog_changed")
                final_originals_by_id[initial_record["doc_id"]] = original
                if time.monotonic() >= final_detail_limit:
                    raise _IncompleteScan("deadline")
                try:
                    parsed, _raw = parse_source_records(
                        [original], bound_scope, legacy, deadline=final_detail_limit
                    )
                except SourceMappingIncomplete as incomplete:
                    if incomplete.reason == "deadline":
                        raise _IncompleteScan("deadline") from None
                    raise _IncompleteScan("catalog_changed") from None
                if len(parsed) != 1:
                    final_records_by_id.pop(initial_record["doc_id"], None)
                    changed_ids.add(initial_record["doc_id"])
                    continue
                final_record = parsed[0]
                final_records_by_id[initial_record["doc_id"]] = final_record
                if (
                    final_record.get("type") != initial_record.get("type")
                    or final_record.get("revision") != initial_record.get("revision")
                    or final_record.get("type") not in BOOTSTRAP_ELIGIBLE_TYPES
                ):
                    changed_ids.add(initial_record["doc_id"])

            try:
                catalog_again, final_total = self._enumerate_catalog(
                    main, deadline=expires_at, timeout_limit=expires_at, recheck=True
                )
            except _IncompleteScan as incomplete:
                if incomplete.reason in ("catalog_unstable", "scan_limit"):
                    raise _IncompleteScan("catalog_changed") from None
                raise
            if (
                [row["id"] for row in catalog_again] != initial_catalog_ids
                or final_total != initial_total
            ):
                raise _IncompleteScan("catalog_changed")

            final_rows_by_id = {row["id"]: row for row in catalog_again}
            catalog_changed_ids = set()
            for row in catalog_again:
                if not self._catalog_row_version_evidence(row, kb_id):
                    raise _IncompleteScan("catalog_unavailable")
                if self._catalog_row_fingerprint(row) != initial_fingerprints[row["id"]]:
                    catalog_changed_ids.add(row["id"])

            # A same-ID revision cannot be trusted as the version previously
            # read.  Re-read changed originals so lifecycle conflicts can be
            # recomputed; if that proof is unavailable, fail closed.
            for doc_id in sorted(catalog_changed_ids):
                row = final_rows_by_id[doc_id]
                original = self._inline_original(row, kb_id)
                if original is None:
                    if time.monotonic() >= expires_at:
                        raise _IncompleteScan("deadline")
                    kind, original, detail_reads = self._detail_original(
                        main,
                        doc_id,
                        deadline=expires_at,
                        timeout_limit=expires_at,
                        detail_reads=detail_reads,
                    )
                    if kind == "foreign":
                        final_records_by_id.pop(doc_id, None)
                        final_originals_by_id.pop(doc_id, None)
                        changed_ids.add(doc_id)
                        continue
                    if kind != "document" or original is None:
                        raise _IncompleteScan("catalog_changed")
                final_originals_by_id[doc_id] = original
                try:
                    parsed, _raw = parse_source_records(
                        [original], bound_scope, legacy, deadline=expires_at
                    )
                except SourceMappingIncomplete as incomplete:
                    if incomplete.reason == "deadline":
                        raise _IncompleteScan("deadline") from None
                    raise _IncompleteScan("catalog_changed") from None
                if len(parsed) > 1:
                    raise _IncompleteScan("catalog_changed")
                if not parsed:
                    final_records_by_id.pop(doc_id, None)
                else:
                    final_records_by_id[doc_id] = parsed[0]
                changed_ids.add(doc_id)

            # Directory, detail and final catalog evidence must describe the
            # same version.  If they disagree or expose no shared comparable
            # revision field, that item is not proven and cannot be returned.
            # A lifecycle-affecting non-eligible document with this conflict
            # invalidates overall coverage.
            for doc_id in sorted(set(initial_records_by_id).intersection(final_rows_by_id)):
                original = final_originals_by_id.get(doc_id)
                if original is None:
                    original = originals_by_id.get(doc_id)
                if original is None:
                    continue
                if not self._versions_compatible(final_rows_by_id[doc_id], original):
                    if doc_id in eligible_ids:
                        changed_ids.add(doc_id)
                    else:
                        raise _IncompleteScan("catalog_changed")

            try:
                final_current = legacy._current_project_records(
                    list(final_records_by_id.values())
                )
            except Exception:
                raise _IncompleteScan("lifecycle_unavailable") from None
            final_current_by_id = {
                record["doc_id"]: record for record in final_current
                if record.get("type") in BOOTSTRAP_ELIGIBLE_TYPES
            }
            output_current = []
            extra_unverified = set(unverified_ids)
            for record in initial_current:
                if record.get("type") not in BOOTSTRAP_ELIGIBLE_TYPES:
                    continue
                doc_id = record["doc_id"]
                if doc_id in changed_ids:
                    extra_unverified.add(doc_id)
                    continue
                final_record = final_current_by_id.get(doc_id)
                if (
                    final_record is None
                    or final_record.get("type") != record.get("type")
                    or final_record.get("revision") != record.get("revision")
                ):
                    extra_unverified.add(doc_id)
                    continue
                output_current.append(final_record)

            try:
                documents = source_documents_from_current(
                    output_current, raw_by_id, bound_scope, legacy, deadline=expires_at
                )
            except SourceMappingIncomplete as incomplete:
                raise _IncompleteScan(incomplete.reason) from None
            present = {doc.doc_id for doc in documents}
            for doc_id in sorted(extra_unverified):
                if doc_id not in present and valid_doc_id(doc_id):
                    documents.append(SourceDocument(
                        doc_id=doc_id,
                        memory_type="unknown",
                        scope=bound_scope,
                        body="",
                        revision="",
                        status=SOURCE_STATUS_UNVERIFIABLE,
                    ))

            if time.monotonic() >= expires_at:
                raise _IncompleteScan("deadline")
            return SourceScan(
                scope=bound_scope,
                documents=tuple(documents),
                complete=True,
                verified_at=self._now().isoformat().replace("+00:00", "Z"),
            )
        except _IncompleteScan as incomplete:
            return self._incomplete(bound_scope, incomplete.reason)

    @staticmethod
    def _legacy_server() -> Any:
        import server as legacy  # type: ignore[import-not-found]

        return legacy

    def scan(self, scope: str, *, deadline: Optional[float] = None) -> SourceScan:
        if type(scope) is not str or not scope:
            raise SourceUnavailable()
        started = time.monotonic()
        if deadline is not None and (
            isinstance(deadline, bool)
            or not isinstance(deadline, (int, float))
            or not math.isfinite(deadline)
        ):
            raise SourceUnavailable()
        try:
            expires_at = effective_deadline(
                started=started,
                seconds=self.deadline_seconds,
                deadline=deadline,
            )
        except ValueError:
            raise SourceUnavailable() from None
        if expires_at is None:  # pragma: no cover - seconds always supplies one
            expires_at = started + self.deadline_seconds

        if time.monotonic() >= expires_at:
            return self._incomplete(self.store.read().target.scope, "deadline")
        try:
            snapshot = self.store.read_verified(deadline=expires_at)
        except TargetIdentityUnavailable:
            if time.monotonic() >= expires_at:
                return self._incomplete(self.store.read().target.scope, "deadline")
            raise
        target = snapshot.target
        if target.backend != "weknora":
            raise TargetBackendMismatch()
        bound_scope = target.scope
        if scope != bound_scope or (self.scope is not None and self.scope != bound_scope):
            return self._incomplete(bound_scope, "scope_mismatch")
        if time.monotonic() >= expires_at:
            return self._incomplete(bound_scope, "deadline")
        return self._scan_bound(
            bound_scope,
            target.physical_id_digest,
            started=started,
            expires_at=expires_at,
        )


__all__ = [
    "WEKNORA_SOURCE_BODY_LIMIT",
    "WEKNORA_SOURCE_DEADLINE_SECONDS",
    "WEKNORA_SOURCE_DETAIL_LIMIT",
    "WEKNORA_SOURCE_FINAL_RESERVE_SECONDS",
    "WEKNORA_SOURCE_KEY_LIMIT",
    "WEKNORA_SOURCE_MAX_PAGE_SIZE",
    "WEKNORA_SOURCE_PAGE_SIZE",
    "WEKNORA_SOURCE_SCAN_LIMIT",
    "WEKNORA_SOURCE_SCOPE_LIMIT",
    "WeKnoraMemorySource",
    "WeKnoraTargetProvider",
    "weknora_target_identity",
]
