"""Shared Markdown mapping for read-only bootstrap sources.

The SQLite and WeKnora adapters must assign identical controlled keys,
sentence offsets and lifecycle states from the original OneMem Markdown.  This
module contains only that pure mapping and lazily receives the legacy parser
helpers from the caller, so importing it never loads a backend or opens I/O.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from .bootstrap import (
    BOOTSTRAP_ELIGIBLE_TYPES,
    SOURCE_STATUS_ACTIVE,
    SOURCE_STATUS_UNVERIFIABLE,
    SourceDocument,
    SourceSpan,
    parse_utc_timestamp,
    split_profile_sentences,
)


SOURCE_KEY_LIMIT = 128
SOURCE_BODY_LIMIT = 1_000_000

_KEY_RE = re.compile(r"^[a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)*$")
_INT_RE = re.compile(r"^[+-]?[0-9]+$")


class SourceMappingIncomplete(Exception):
    """The mapped source cannot prove an exact, valid lifecycle result."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class HeaderMetadata:
    key: Optional[str] = None
    priority: int = 0
    expires_at: Optional[str] = None


def valid_doc_id(value: Any) -> bool:
    if type(value) is not str or not value or len(value) > 256:
        return False
    return not any(ord(char) < 32 or ord(char) == 127 for char in value)


def trim_bounds(body: str) -> Optional[Tuple[int, int]]:
    left = 0
    right = len(body)
    while left < right and body[left].isspace():
        left += 1
    while right > left and body[right - 1].isspace():
        right -= 1
    if left >= right:
        return None
    return left, right


def parse_header_metadata(content: str) -> Optional[HeaderMetadata]:
    """Parse optional adapter metadata without rewriting stored Markdown."""

    blocks = content.split("\n\n", 2)
    if len(blocks) != 3:
        return None
    header = blocks[1].partition("\n")[0]
    found: Dict[str, str] = {}
    for raw_segment in header.split("|"):
        segment = raw_segment.strip()
        for name in ("Key", "Priority", "Expires"):
            prefix = name + ":"
            if segment.startswith(prefix):
                if name in found:
                    return None
                value = segment[len(prefix):].strip()
                if not value:
                    return None
                found[name] = value
    key: Optional[str] = None
    if "Key" in found:
        key = found["Key"]
        if len(key) > SOURCE_KEY_LIMIT or not _KEY_RE.fullmatch(key):
            return None
    priority = 0
    if "Priority" in found:
        raw_priority = found["Priority"]
        if not _INT_RE.fullmatch(raw_priority):
            return None
        priority = int(raw_priority)
        if not -1000 <= priority <= 1000:
            return None
    expires_at: Optional[str] = None
    if "Expires" in found:
        candidate = found["Expires"]
        try:
            parse_utc_timestamp(candidate)
        except Exception:
            return None
        expires_at = candidate
    return HeaderMetadata(key=key, priority=priority, expires_at=expires_at)


def _deadline_check(deadline: Optional[float], monotonic: Callable[[], float]) -> None:
    if deadline is not None and monotonic() >= deadline:
        raise SourceMappingIncomplete("deadline")


def parse_source_records(
    rows: Iterable[Dict[str, Any]],
    scope: str,
    legacy: Any,
    *,
    deadline: Optional[float] = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """Parse raw original-Markdown rows into exact-scope legacy records."""

    records: List[Dict[str, Any]] = []
    raw_by_id: Dict[str, str] = {}
    for row in rows:
        _deadline_check(deadline, monotonic)
        doc_id = row.get("id")
        title = row.get("title")
        content = row.get("content")
        updated_at = row.get("updated_at")
        if not valid_doc_id(doc_id) or type(title) is not str or type(content) is not str:
            raise SourceMappingIncomplete("invalid_document")
        doc = {"id": doc_id, "title": title, "content": content, "updated_at": updated_at}
        try:
            record, _unknown_scope = legacy._project_record(doc, scope)
        except Exception:
            raise SourceMappingIncomplete("unparsable_document") from None
        if record is None:
            continue
        records.append(record)
        raw_by_id[record["doc_id"]] = content
    return records, raw_by_id


def source_documents_from_current(
    current: Iterable[Dict[str, Any]],
    raw_by_id: Dict[str, str],
    scope: str,
    legacy: Any,
    *,
    deadline: Optional[float] = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> List[SourceDocument]:
    """Map current legacy lifecycle records into shared source documents."""

    documents: List[SourceDocument] = []
    for record in current:
        _deadline_check(deadline, monotonic)
        memory_type = record.get("type")
        if memory_type not in BOOTSTRAP_ELIGIBLE_TYPES:
            continue
        doc_id = record["doc_id"]
        revision = record.get("revision")
        body = record.get("body")
        if type(revision) is not str or len(revision) > 256 or not revision:
            raise SourceMappingIncomplete("invalid_revision")
        if type(body) is not str:
            raise SourceMappingIncomplete("invalid_document")
        if record.get("needs_review"):
            documents.append(SourceDocument(
                doc_id=doc_id,
                memory_type=memory_type,
                scope=scope,
                body=body,
                revision=revision,
                status=SOURCE_STATUS_UNVERIFIABLE,
            ))
            continue
        if len(body) > SOURCE_BODY_LIMIT:
            documents.append(SourceDocument(
                doc_id=doc_id,
                memory_type=memory_type,
                scope=scope,
                body="",
                revision=revision,
                status=SOURCE_STATUS_UNVERIFIABLE,
            ))
            continue
        raw_content = raw_by_id.get(doc_id)
        if type(raw_content) is not str:
            raise SourceMappingIncomplete("invalid_document")
        metadata = parse_header_metadata(raw_content)
        if metadata is None:
            documents.append(SourceDocument(
                doc_id=doc_id,
                memory_type=memory_type,
                scope=scope,
                body=body,
                revision=revision,
                status=SOURCE_STATUS_UNVERIFIABLE,
            ))
            continue

        spans: List[SourceSpan] = []
        valid_keys = True
        if memory_type == "profile":
            sentences = split_profile_sentences(body)
            if not sentences:
                continue
            if metadata.key is not None:
                base_key = metadata.key
            else:
                digest = hashlib.sha256(doc_id.encode("utf-8")).hexdigest()[:10]
                base_key = "profile." + digest
            for index, (start, end) in enumerate(sentences):
                key = base_key if index == 0 else "%s.%d" % (base_key, index + 1)
                if len(key) > SOURCE_KEY_LIMIT or not _KEY_RE.fullmatch(key):
                    valid_keys = False
                    break
                spans.append(SourceSpan(
                    start=start,
                    end=end,
                    key=key,
                    priority=metadata.priority,
                    expires_at=metadata.expires_at,
                ))
        else:
            bounds = trim_bounds(body)
            if bounds is None:
                continue
            if metadata.key is not None:
                key = metadata.key
            else:
                title = record.get("title") or ""
                prefix = legacy.TYPE_TO_PREFIX[memory_type] + " "
                normalized = title[len(prefix):].strip() if title.startswith(prefix) else title.strip()
                digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
                stem = "habit" if memory_type == "habit" else "pref"
                key = "%s.%s" % (stem, digest)
            if len(key) > SOURCE_KEY_LIMIT or not _KEY_RE.fullmatch(key):
                valid_keys = False
            else:
                spans.append(SourceSpan(
                    start=bounds[0],
                    end=bounds[1],
                    key=key,
                    priority=metadata.priority,
                    expires_at=metadata.expires_at,
                ))
        if not valid_keys:
            documents.append(SourceDocument(
                doc_id=doc_id,
                memory_type=memory_type,
                scope=scope,
                body=body,
                revision=revision,
                status=SOURCE_STATUS_UNVERIFIABLE,
            ))
            continue
        documents.append(SourceDocument(
            doc_id=doc_id,
            memory_type=memory_type,
            scope=scope,
            body=body,
            revision=revision,
            status=SOURCE_STATUS_ACTIVE,
            spans=tuple(spans),
        ))
    return documents


def source_documents_from_rows(
    rows: Iterable[Dict[str, Any]],
    scope: str,
    legacy: Any,
    *,
    deadline: Optional[float] = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> List[SourceDocument]:
    """Parse rows and map their current active/verifiable lifecycle to candidates."""

    records, raw_by_id = parse_source_records(rows, scope, legacy, deadline=deadline, monotonic=monotonic)
    _deadline_check(deadline, monotonic)
    try:
        current = legacy._current_project_records(records)
    except Exception:
        raise SourceMappingIncomplete("lifecycle_unavailable") from None
    return source_documents_from_current(
        current, raw_by_id, scope, legacy, deadline=deadline, monotonic=monotonic
    )


__all__ = [
    "HeaderMetadata",
    "SOURCE_BODY_LIMIT",
    "SOURCE_KEY_LIMIT",
    "SourceMappingIncomplete",
    "parse_header_metadata",
    "parse_source_records",
    "source_documents_from_current",
    "source_documents_from_rows",
    "trim_bounds",
    "valid_doc_id",
]
