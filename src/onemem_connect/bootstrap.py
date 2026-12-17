"""Source-backed manifests and the restricted ``memory_bootstrap`` read (B1 T04).

The module has three small layers that T05 and T06 can reuse unchanged:

* a read-only :class:`MemorySource` contract plus a synthetic implementation,
* :class:`SourceManifestProvider`, which turns one exact-scope scan into an
  immutable :class:`~onemem_connect.grants.ManifestSnapshot`, and
* :class:`BootstrapService`, which intersects the frozen approved entries with
  the current verified source and renders the bounded tool response.

Only standard-library modules are imported.  No SQLite module, socket, legacy
tool handler or legacy profile path is reachable from this file.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import time
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .deadline import effective_deadline
from .grants import (
    ApprovedItem,
    GrantAccessContext,
    GrantDeadlineExceeded,
    GrantFailure,
    GrantVerificationUnavailable,
    GrantsService,
    ManifestEntry,
    ManifestSnapshot,
)
from .state import (
    ConnectStateError,
    StateAccessTimeout,
    StateStore,
    TargetBindingError,
    TargetIdentityUnavailable,
    normalize_utc,
)


BOOTSTRAP_SCHEMA_VERSION = 1
BOOTSTRAP_POLICY_VERSION = "bootstrap-v1"
BOOTSTRAP_TOOL_NAME = "memory_bootstrap"
BOOTSTRAP_DEFAULT_MAX_CHARS = 1200
BOOTSTRAP_MIN_MAX_CHARS = 256
BOOTSTRAP_MAX_CHARS = 1200
BOOTSTRAP_ITEM_MAX_CHARS = 200
BOOTSTRAP_MAX_ITEMS = 8
BOOTSTRAP_MAX_SERIALIZED_BYTES = 8192
BOOTSTRAP_DEADLINE_SECONDS = 1.5
BOOTSTRAP_ELIGIBLE_TYPES = ("profile", "preference", "habit")
BOOTSTRAP_COVERAGE_REASONS = ("review_required", "budget", "verification_incomplete")
SOURCE_STATUS_ACTIVE = "active"
SOURCE_STATUS_UNVERIFIABLE = "unverifiable"

_BOOTSTRAP_EVENT_NAME: ContextVar[str] = ContextVar(
    "onemem_bootstrap_event_name",
    default="bootstrap.call",
)


@contextmanager
def bootstrap_event_context(event_name: str):
    if event_name not in ("bootstrap.call", "bootstrap.trial"):
        raise ValueError("invalid bootstrap event name")
    token = _BOOTSTRAP_EVENT_NAME.set(event_name)
    try:
        yield
    finally:
        _BOOTSTRAP_EVENT_NAME.reset(token)


def current_bootstrap_event_name() -> str:
    return _BOOTSTRAP_EVENT_NAME.get()

_KEY_RE = re.compile(r"^[a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)*$")
_ITEM_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_SENTENCE_END = frozenset("。！？!?")
_SENTENCE_CLOSERS = frozenset("”’」』】）)]}\"'")

# Kept byte-for-byte equivalent to server.SECRET_PATTERNS so the new restricted
# path can reject credential-like excerpts without importing server/sqlite3.
SECRET_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\b(?:ghp|gho)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z\-_]{25,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bmmcp_[A-Za-z0-9_\-]{20,}\b"),
    re.compile(r"\bcfut_[A-Za-z0-9_-]{16,}(?![A-Za-z0-9_-])"),
    re.compile(r"\bvc[piark]_[A-Za-z0-9_-]{16,}(?![A-Za-z0-9_-])"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"),
    re.compile(r"(?i)\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|amqp)://[^:\s/]+:[^@\s/]+@[^\s]+"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(
        r"(?i)\b(?:[a-z0-9]+[-_])*(?:password|passwd|secret_key|access_token|auth_token|api[-_]?key|client_secret)"
        r"['\"]?\s*[:=]\s*['\"]?[^\s'\"<>{},;`]{8,}"
    ),
    re.compile(r"(?i)\b(?:[a-z0-9]+[-_])*token['\"]?\s*[:=]\s*['\"]?[a-z0-9_.~+/=-]{16,}"),
]


def contains_secret(text: str) -> bool:
    """Same detection as ``server.has_secret`` without importing the legacy server."""

    return any(pattern.search(text) for pattern in SECRET_PATTERNS)


class SourceUnavailable(Exception):
    """Internal fixed failure; no source message is ever surfaced or stored."""


class BootstrapFailure(ValueError):
    """Fixed invalid-parameter failure for direct callers of the service."""

    def __init__(self, code: str = "invalid_params") -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class SourceSpan:
    """One complete candidate excerpt, with Unicode code-point offsets into body.

    ``start`` is inclusive and ``end`` is exclusive *before* trimming outer
    whitespace.  The manifest builder strips only outer whitespace and keeps
    the exact interior text without Unicode normalization.  ``item_id`` is an
    optional stable opaque identifier for deterministic fixtures; when omitted
    the builder derives one without exposing the source document ID.
    """

    start: int
    end: int
    key: str
    priority: int = 0
    expires_at: Optional[str] = None
    item_id: Optional[str] = None

    @classmethod
    def for_text(
        cls,
        body: str,
        text: str,
        key: str,
        *,
        priority: int = 0,
        expires_at: Optional[str] = None,
        item_id: Optional[str] = None,
    ) -> "SourceSpan":
        if type(body) is not str or type(text) is not str or not text:
            raise ValueError("body and text must be strings")
        start = body.find(text)
        if start < 0 or body.find(text, start + 1) >= 0:
            raise ValueError("text must occur exactly once in body")
        return cls(
            start=start,
            end=start + len(text),
            key=key,
            priority=priority,
            expires_at=expires_at,
            item_id=item_id,
        )


@dataclass(frozen=True)
class SourceDocument:
    """One source document as observed inside the exact bound scope.

    ``revision`` must identify the complete original document (title, header
    and full body) and must change if any part of it changes, including parts
    the owner did not select.  ``status="active"`` means the original Markdown
    is fully available and the document is current.  ``"unverifiable"`` means
    the document is known to exist in scope but its original/current state
    cannot be proven (fragment-only, timeout or unstable read).  Other
    statuses are treated as inactive and are never returned.

    When ``spans`` is empty, ``preference`` and ``habit`` documents use one
    candidate covering the whole trimmed body, while a ``profile`` document is
    split on sentence boundaries.  ``key``/``priority``/``expires_at`` supply
    the default for that single generated candidate; explicit spans carry
    their own metadata.
    """

    doc_id: str
    memory_type: str
    scope: str
    body: str
    revision: str
    status: str = SOURCE_STATUS_ACTIVE
    spans: Tuple[SourceSpan, ...] = ()
    key: Optional[str] = None
    priority: int = 0
    expires_at: Optional[str] = None


@dataclass(frozen=True)
class SourceScan:
    """Bounded response from a source adapter for one exact scan.

    ``complete=False`` means the adapter cannot prove it enumerated the whole
    required scope (over limit, missing database, remote failure, unstable
    catalog).  The caller must return ``unavailable`` with zero items.
    ``verified_at`` is the UTC completion time recorded by an adapter that
    performed a final source read; it is never sent to restricted clients.
    """

    scope: str
    documents: Tuple[SourceDocument, ...] = ()
    complete: bool = True
    reason: str = ""
    verified_at: Optional[str] = None


class MemorySource:
    """Structural contract implemented by synthetic, SQLite and WeKnora sources."""

    def scan(self, scope: str, *, deadline: Optional[float] = None) -> SourceScan:  # pragma: no cover - protocol
        raise NotImplementedError


def _synthetic_revision(doc_id: str, memory_type: str, scope: str, title: str, body: str, status: str) -> str:
    payload = {
        "v": 1,
        "doc_id": doc_id,
        "memory_type": memory_type,
        "scope": scope,
        "title": title,
        "body": body,
        "status": status,
    }
    return "srev_" + hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


class SyntheticMemorySource(MemorySource):
    """Mutable in-memory source for T04 and downstream contract tests.

    It is a test double and never reads files, databases or the network.
    """

    def __init__(
        self,
        documents: Iterable[SourceDocument] = (),
        *,
        complete: bool = True,
        error: Optional[BaseException] = None,
        on_scan: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._documents: List[SourceDocument] = list(documents)
        self.complete = bool(complete)
        self.error = error
        self.on_scan = on_scan
        self.scope_calls: List[Tuple[str, Optional[float]]] = []
        self._titles: Dict[str, str] = {doc.doc_id: "" for doc in self._documents}

    @property
    def documents(self) -> Tuple[SourceDocument, ...]:
        return tuple(self._documents)

    def put_document(
        self,
        doc_id: str,
        memory_type: str,
        scope: str,
        body: str,
        *,
        title: str = "",
        spans: Sequence[SourceSpan] = (),
        key: Optional[str] = None,
        priority: int = 0,
        expires_at: Optional[str] = None,
        status: str = SOURCE_STATUS_ACTIVE,
        revision: Optional[str] = None,
    ) -> SourceDocument:
        rev = _synthetic_revision(doc_id, memory_type, scope, title, body, status) if revision is None else revision
        doc = SourceDocument(
            doc_id=doc_id,
            memory_type=memory_type,
            scope=scope,
            body=body,
            revision=rev,
            status=status,
            spans=tuple(spans),
            key=key,
            priority=priority,
            expires_at=expires_at,
        )
        self._titles[doc_id] = title
        for index, existing in enumerate(self._documents):
            if existing.doc_id == doc_id:
                self._documents[index] = doc
                break
        else:
            self._documents.append(doc)
        return doc

    def remove_document(self, doc_id: str) -> None:
        self._documents = [doc for doc in self._documents if doc.doc_id != doc_id]
        self._titles.pop(doc_id, None)

    def set_status(self, doc_id: str, status: str) -> None:
        for index, existing in enumerate(self._documents):
            if existing.doc_id == doc_id:
                title = self._titles.get(doc_id, "")
                revision = _synthetic_revision(
                    existing.doc_id, existing.memory_type, existing.scope, title, existing.body, status
                )
                self._documents[index] = SourceDocument(
                    doc_id=existing.doc_id,
                    memory_type=existing.memory_type,
                    scope=existing.scope,
                    body=existing.body,
                    revision=revision,
                    status=status,
                    spans=existing.spans,
                    key=existing.key,
                    priority=existing.priority,
                    expires_at=existing.expires_at,
                )
                return
        raise KeyError(doc_id)

    def scan(self, scope: str, *, deadline: Optional[float] = None) -> SourceScan:
        self.scope_calls.append((scope, deadline))
        if self.on_scan is not None:
            self.on_scan(scope)
        if self.error is not None:
            raise self.error
        if deadline is not None and time.monotonic() > deadline:
            raise TimeoutError("synthetic source deadline exceeded")
        if not self.complete:
            return SourceScan(scope=scope, documents=(), complete=False, reason="synthetic_incomplete")
        return SourceScan(
            scope=scope,
            documents=tuple(doc for doc in self._documents if doc.scope == scope),
            complete=True,
        )


def parse_utc_timestamp(value: Any) -> datetime:
    if type(value) is not str or not value or len(value) > 64:
        raise ValueError("invalid UTC timestamp")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError("timestamp must be UTC")
    return parsed.astimezone(timezone.utc)


def _format_utc(value: datetime) -> str:
    return normalize_utc(value).isoformat().replace("+00:00", "Z")


def _canonical_digest(payload: Any) -> str:
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()


def _excerpt_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def split_profile_sentences(body: str) -> Tuple[Tuple[int, int], ...]:
    """Return whole sentence spans for a profile body without rewriting it."""

    if type(body) is not str:
        raise ValueError("body must be text")
    raw: List[Tuple[int, int]] = []
    start = 0
    index = 0
    length = len(body)
    while index < length:
        char = body[index]
        boundary = False
        if char in _SENTENCE_END:
            boundary = True
        elif char == "." and (index + 1 == length or body[index + 1].isspace()):
            previous = body[index - 1] if index > 0 else ""
            boundary = not previous.isdigit()
        elif char == "\n":
            boundary = True
        if boundary:
            end = index + 1
            while end < length and (body[end] in _SENTENCE_CLOSERS or body[end] in " \t"):
                if body[end] in " \t" and body[end - 1] not in _SENTENCE_CLOSERS:
                    break
                end += 1
            raw.append((start, end))
            start = end
            index = end
            continue
        index += 1
    if start < length:
        raw.append((start, length))
    spans: List[Tuple[int, int]] = []
    for left, right in raw:
        while left < right and body[left].isspace():
            left += 1
        while right > left and body[right - 1].isspace():
            right -= 1
        if left < right:
            spans.append((left, right))
    return tuple(spans)


@dataclass(frozen=True)
class BuiltManifest:
    snapshot: ManifestSnapshot
    unverified_doc_ids: Tuple[str, ...] = ()


def _validate_doc_text(value: Any, maximum: int) -> str:
    if type(value) is not str or not value or len(value) > maximum:
        raise SourceUnavailable()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise SourceUnavailable()
    return value


def _normalize_boundaries(body: str, start: Any, end: Any) -> Tuple[int, int]:
    if (
        type(start) is not int or isinstance(start, bool)
        or type(end) is not int or isinstance(end, bool)
        or start < 0 or end <= start or end > len(body)
    ):
        raise SourceUnavailable()
    left, right = start, end
    while left < right and body[left].isspace():
        left += 1
    while right > left and body[right - 1].isspace():
        right -= 1
    if left >= right:
        raise SourceUnavailable()
    return left, right


def _default_key(doc: SourceDocument, index: int = 0) -> str:
    if doc.key is not None:
        return doc.key if index == 0 else "%s.%d" % (doc.key, index + 1)
    stem = "habit" if doc.memory_type == "habit" else "pref" if doc.memory_type == "preference" else "profile"
    digest = hashlib.sha256(doc.doc_id.encode("utf-8")).hexdigest()[:10]
    return "%s.%s" % (stem, digest) if index == 0 else "%s.%s.%d" % (stem, digest, index + 1)


def _candidate_specs(doc: SourceDocument) -> List[Tuple[int, int, str, int, Optional[str], Optional[str]]]:
    if doc.spans:
        return [
            (span.start, span.end, span.key, span.priority, span.expires_at, span.item_id)
            for span in doc.spans
        ]
    if doc.memory_type == "profile":
        return [
            (start, end, _default_key(doc, index), doc.priority, doc.expires_at, None)
            for index, (start, end) in enumerate(split_profile_sentences(doc.body))
        ]
    left = 0
    right = len(doc.body)
    while left < right and doc.body[left].isspace():
        left += 1
    while right > left and doc.body[right - 1].isspace():
        right -= 1
    if left >= right:
        return []
    return [(left, right, _default_key(doc), doc.priority, doc.expires_at, None)]


def _entry_fingerprint(entry: ManifestEntry) -> str:
    return _canonical_digest({
        "item_id": entry.item_id,
        "key": entry.key,
        "text": entry.text,
        "revision": entry.revision,
        "doc_id": entry.doc_id,
        "memory_type": entry.memory_type,
        "scope": entry.scope,
        "start": entry.start,
        "end": entry.end,
        "excerpt_hash": entry.excerpt_hash,
        "priority": entry.priority,
        "expires_at": entry.expires_at,
    })


def build_manifest(
    scan: SourceScan,
    *,
    scope: str,
    target_id: str,
    binding_version: int,
    now: datetime,
    policy_version: str = BOOTSTRAP_POLICY_VERSION,
) -> BuiltManifest:
    """Validate one exact-scope scan and build an immutable manifest snapshot."""

    if not isinstance(scan, SourceScan) or scan.scope != scope or scan.complete is not True:
        raise SourceUnavailable()
    if type(now) is not datetime or now.tzinfo is None:
        raise SourceUnavailable()
    now_utc = now.astimezone(timezone.utc)
    entries: List[ManifestEntry] = []
    seen_ids = set()
    unverified: List[str] = []
    try:
        documents = scan.documents
    except Exception:
        raise SourceUnavailable() from None
    if not isinstance(documents, (list, tuple)):
        raise SourceUnavailable()
    for doc in documents:
        if not isinstance(doc, SourceDocument):
            raise SourceUnavailable()
        doc_id = _validate_doc_text(doc.doc_id, 256)
        if type(doc.scope) is not str or type(doc.memory_type) is not str or type(doc.status) is not str:
            raise SourceUnavailable()
        if doc.scope != scope:
            continue
        if doc.status == SOURCE_STATUS_UNVERIFIABLE:
            if doc_id not in unverified:
                unverified.append(doc_id)
            continue
        if doc.status != SOURCE_STATUS_ACTIVE:
            continue
        if doc.memory_type not in BOOTSTRAP_ELIGIBLE_TYPES:
            continue
        revision = _validate_doc_text(doc.revision, 256)
        if type(doc.body) is not str or not doc.body:
            raise SourceUnavailable()
        if len(doc.body) > 1_000_000:
            raise SourceUnavailable()
        for start_raw, end_raw, key_raw, priority_raw, expires_raw, item_id_raw in _candidate_specs(doc):
            start, end = _normalize_boundaries(doc.body, start_raw, end_raw)
            text = doc.body[start:end]
            if len(text) > 4000:
                continue
            if contains_secret(text):
                continue
            if type(key_raw) is not str or not _KEY_RE.fullmatch(key_raw):
                raise SourceUnavailable()
            if type(priority_raw) is not int or isinstance(priority_raw, bool) or not -1000 <= priority_raw <= 1000:
                raise SourceUnavailable()
            expires_at: Optional[str] = None
            if expires_raw is not None:
                expires_at = _format_utc(parse_utc_timestamp(expires_raw))
                if now_utc >= parse_utc_timestamp(expires_at):
                    continue
            excerpt_hash = _excerpt_hash(text)
            if item_id_raw is None:
                item_id = "itm_" + _canonical_digest([doc_id, key_raw, excerpt_hash])[:16]
                if item_id in seen_ids:
                    continue
            else:
                if type(item_id_raw) is not str or not _ITEM_ID_RE.fullmatch(item_id_raw):
                    raise SourceUnavailable()
                item_id = item_id_raw
                if item_id in seen_ids:
                    raise SourceUnavailable()
            seen_ids.add(item_id)
            entries.append(ManifestEntry(
                item_id=item_id,
                key=key_raw,
                text=text,
                revision=revision,
                doc_id=doc_id,
                memory_type=doc.memory_type,
                scope=scope,
                start=start,
                end=end,
                excerpt_hash=excerpt_hash,
                priority=priority_raw,
                expires_at=expires_at,
            ))
    entries.sort(key=lambda item: item.item_id)
    manifest_id = "bms_" + _canonical_digest({
        "v": 1,
        "policy": policy_version,
        "target_id": target_id,
        "binding_version": binding_version,
        "scope": scope,
    })[:24]
    version = "mv1_" + _canonical_digest({
        "v": 1,
        "manifest_id": manifest_id,
        "policy": policy_version,
        "entries": [_entry_fingerprint(entry) for entry in entries],
    })
    snapshot = ManifestSnapshot(
        manifest_id=manifest_id,
        version=version,
        target_id=target_id,
        binding_version=binding_version,
        entries=tuple(entries),
    )
    return BuiltManifest(snapshot=snapshot, unverified_doc_ids=tuple(sorted(unverified)))


class SourceManifestProvider:
    """T03 ``manifest_provider`` backed by one exact-scope read-only source."""

    def __init__(
        self,
        store: StateStore,
        source: MemorySource,
        *,
        clock: Optional[Callable[[], datetime]] = None,
        deadline_seconds: float = BOOTSTRAP_DEADLINE_SECONDS,
        policy_version: str = BOOTSTRAP_POLICY_VERSION,
    ) -> None:
        if not isinstance(deadline_seconds, (int, float)) or isinstance(deadline_seconds, bool) or deadline_seconds <= 0:
            raise ValueError("deadline_seconds must be positive")
        self.store = store
        self.source = source
        self._clock = clock or store.now
        self.deadline_seconds = float(deadline_seconds)
        self.policy_version = policy_version
        self.scan_count = 0

    def _now(self) -> datetime:
        return normalize_utc(self._clock())

    def _scan(self, scope: str) -> SourceScan:
        deadline = effective_deadline(seconds=self.deadline_seconds)
        self.scan_count += 1
        try:
            scan = self.source.scan(scope, deadline=deadline)
        except TargetBindingError:
            # Target replacement/unavailability must stay distinguishable from
            # an incomplete source scan so callers can fail closed precisely.
            raise
        except Exception:
            raise SourceUnavailable() from None
        if time.monotonic() > deadline:
            raise SourceUnavailable()
        if not isinstance(scan, SourceScan) or scan.scope != scope or scan.complete is not True:
            raise SourceUnavailable()
        return scan

    def _build(self, scope: str, target_id: str, binding_version: int) -> BuiltManifest:
        scan = self._scan(scope)
        try:
            return build_manifest(
                scan,
                scope=scope,
                target_id=target_id,
                binding_version=binding_version,
                now=self._now(),
                policy_version=self.policy_version,
            )
        except SourceUnavailable:
            raise
        except TargetBindingError:
            raise
        except Exception:
            raise SourceUnavailable() from None

    def provide(self, _owner_context: Any, target_id: str) -> ManifestSnapshot:
        snapshot = self.store.read()
        if target_id != snapshot.target.target_id:
            raise SourceUnavailable()
        return self._build(snapshot.target.scope, target_id, snapshot.target.binding_version).snapshot

    def current_for(self, context: GrantAccessContext) -> BuiltManifest:
        snapshot = self.store.read()
        if (
            snapshot.target.target_id != context.target_id
            or snapshot.target.binding_version != context.binding_version
        ):
            raise SourceUnavailable()
        return self._build(snapshot.target.scope, context.target_id, context.binding_version)


def _validate_max_chars(value: Any) -> int:
    if value is None:
        return BOOTSTRAP_DEFAULT_MAX_CHARS
    if type(value) is not int or isinstance(value, bool) or not BOOTSTRAP_MIN_MAX_CHARS <= value <= BOOTSTRAP_MAX_CHARS:
        raise BootstrapFailure("invalid_params")
    return value


def validate_tool_arguments(arguments: Any) -> int:
    if arguments is None:
        arguments = {}
    if type(arguments) is not dict:
        raise BootstrapFailure("invalid_params")
    if set(arguments) - {"max_chars"}:
        raise BootstrapFailure("invalid_params")
    if "max_chars" in arguments:
        return _validate_max_chars(arguments["max_chars"])
    return BOOTSTRAP_DEFAULT_MAX_CHARS


def _entry_matches_frozen(frozen: ApprovedItem, entry: ManifestEntry) -> bool:
    return (
        frozen.item_id == entry.item_id
        and frozen.key == entry.key
        and frozen.revision == entry.revision
        and frozen.doc_id == entry.doc_id
        and frozen.memory_type == entry.memory_type
        and frozen.scope == entry.scope
        and frozen.start == entry.start
        and frozen.end == entry.end
        and frozen.priority == entry.priority
        and frozen.expires_at == entry.expires_at
        and frozen.excerpt_hash == _excerpt_hash(entry.text)
    )


def _coverage_reasons(reasons: Iterable[str]) -> List[str]:
    present = set(reasons)
    return [reason for reason in BOOTSTRAP_COVERAGE_REASONS if reason in present]


def _context_revision(
    context: GrantAccessContext,
    *,
    max_chars: int,
    status: str,
    items: Sequence[Mapping[str, Any]],
    coverage: Mapping[str, Any],
    policy_version: str,
) -> str:
    return _canonical_digest({
        "v": 1,
        "policy": policy_version,
        "grant_id": context.grant_id,
        "grant_epoch": context.grant_epoch,
        "budget": max_chars,
        "status": status,
        "items": list(items),
        "coverage": coverage,
    })


def _response_bytes(payload: Mapping[str, Any]) -> int:
    content_text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    tool_result = {
        "content": [{"type": "text", "text": content_text}],
        "structuredContent": payload,
    }
    wire = json.dumps(tool_result, ensure_ascii=False, allow_nan=False).encode("utf-8")
    pretty = json.dumps(
        tool_result,
        ensure_ascii=False,
        indent=2,
        allow_nan=False,
    ).encode("utf-8")
    return max(len(wire), len(pretty))


def unavailable_bootstrap_result() -> Dict[str, Any]:
    return {
        "schema_version": BOOTSTRAP_SCHEMA_VERSION,
        "status": "unavailable",
        "context_revision": None,
        "items": [],
        "coverage": {"complete": False, "reasons": ["verification_incomplete"]},
    }


def render_bootstrap_result(
    context: GrantAccessContext,
    built: Optional[BuiltManifest],
    *,
    now: datetime,
    max_chars: int = BOOTSTRAP_DEFAULT_MAX_CHARS,
    policy_version: str = BOOTSTRAP_POLICY_VERSION,
) -> Dict[str, Any]:
    """Intersect frozen approval metadata with the current manifest and render."""

    max_chars = _validate_max_chars(max_chars)
    if built is None:
        return unavailable_bootstrap_result()
    now_utc = normalize_utc(now)
    allowed = tuple(context.allowed_item_ids)
    approved = tuple(context.approved_items)
    if not allowed:
        coverage = {"complete": True, "reasons": []}
        items: List[Dict[str, Any]] = []
        revision = _context_revision(
            context, max_chars=max_chars, status="empty", items=items, coverage=coverage, policy_version=policy_version
        )
        return {
            "schema_version": BOOTSTRAP_SCHEMA_VERSION,
            "status": "empty",
            "context_revision": revision,
            "items": items,
            "coverage": coverage,
        }

    entries = built.snapshot.entries
    by_id = {entry.item_id: entry for entry in entries}
    by_key: Dict[str, List[ManifestEntry]] = {}
    for entry in entries:
        by_key.setdefault(entry.key, []).append(entry)
    conflict_keys = {
        key for key, group in by_key.items()
        if len({entry.text for entry in group}) > 1
    }
    unverified_docs = set(built.unverified_doc_ids)
    reasons = set()
    approved_by_id = {item.item_id: item for item in approved}
    for item_id in allowed:
        if item_id not in approved_by_id:
            reasons.add("verification_incomplete")
    valid: List[Tuple[ApprovedItem, ManifestEntry]] = []
    for item_id in sorted(set(allowed)):
        frozen = approved_by_id.get(item_id)
        if frozen is None:
            continue
        entry = by_id.get(item_id)
        if entry is None:
            if frozen.doc_id and frozen.doc_id in unverified_docs:
                reasons.add("verification_incomplete")
            else:
                reasons.add("review_required")
            continue
        if not _entry_matches_frozen(frozen, entry):
            reasons.add("review_required")
            continue
        if entry.key in conflict_keys:
            reasons.add("review_required")
            continue
        if contains_secret(entry.text):
            reasons.add("review_required")
            continue
        if entry.expires_at is not None and now_utc >= parse_utc_timestamp(entry.expires_at):
            reasons.add("review_required")
            continue
        valid.append((frozen, entry))

    valid.sort(key=lambda pair: (-pair[1].priority, pair[1].item_id))
    selected: List[Dict[str, Any]] = []
    seen_texts = set()
    used_chars = 0
    budget_dropped = False
    for _frozen, entry in valid:
        text = entry.text
        if len(text) > BOOTSTRAP_ITEM_MAX_CHARS:
            budget_dropped = True
            continue
        if text in seen_texts:
            continue
        if len(selected) >= BOOTSTRAP_MAX_ITEMS or used_chars + len(text) > max_chars:
            budget_dropped = True
            continue
        selected.append({"ref": entry.item_id, "key": entry.key, "text": text})
        seen_texts.add(text)
        used_chars += len(text)
    if budget_dropped:
        reasons.add("budget")

    while True:
        ordered_reasons = _coverage_reasons(reasons)
        complete = not ordered_reasons
        status = "ready" if complete and selected else "partial"
        coverage = {"complete": complete, "reasons": ordered_reasons}
        revision = _context_revision(
            context,
            max_chars=max_chars,
            status=status,
            items=selected,
            coverage=coverage,
            policy_version=policy_version,
        )
        result = {
            "schema_version": BOOTSTRAP_SCHEMA_VERSION,
            "status": status,
            "context_revision": revision,
            "items": selected,
            "coverage": coverage,
        }
        if _response_bytes(result) <= BOOTSTRAP_MAX_SERIALIZED_BYTES:
            return result
        if not selected:
            return unavailable_bootstrap_result()
        selected.pop()
        reasons.add("budget")


def _latency_bucket(seconds: float) -> str:
    if seconds < 0.010:
        return "lt_10ms"
    if seconds < 0.050:
        return "lt_50ms"
    if seconds < 0.250:
        return "lt_250ms"
    if seconds < 1.0:
        return "lt_1s"
    return "gte_1s"


class BootstrapService:
    """Shared trial/tool execution for ``memory_bootstrap``."""

    def __init__(
        self,
        grants: GrantsService,
        provider: SourceManifestProvider,
        *,
        clock: Optional[Callable[[], datetime]] = None,
        policy_version: str = BOOTSTRAP_POLICY_VERSION,
    ) -> None:
        self.grants = grants
        self.provider = provider
        self._clock = clock or grants._now
        self.policy_version = policy_version

    def _now(self) -> datetime:
        return normalize_utc(self._clock())

    def _execute(
        self,
        context: GrantAccessContext,
        max_chars: int,
        event_name: str,
        *,
        target_outage_returns_unavailable: bool,
    ) -> Dict[str, Any]:
        started = time.monotonic()
        deadline = effective_deadline()
        target_unavailable = False
        try:
            self.grants.revalidate_grant(context)
        except GrantVerificationUnavailable as error:
            if not target_outage_returns_unavailable:
                if isinstance(error, GrantDeadlineExceeded):
                    raise GrantFailure("service_unavailable", 503) from None
                raise GrantFailure("target_unavailable", 503) from None
            target_unavailable = True
        if target_unavailable:
            result = unavailable_bootstrap_result()
        else:
            try:
                built = self.provider.current_for(context)
            except SourceUnavailable:
                result = unavailable_bootstrap_result()
            except TargetIdentityUnavailable:
                # The store is momentarily missing or unreadable; return no
                # content and allow a retry on the same valid grant after recovery.
                result = unavailable_bootstrap_result()
            except (GrantFailure, ConnectStateError):
                raise
            except Exception:
                result = unavailable_bootstrap_result()
            else:
                result = render_bootstrap_result(
                    context,
                    built,
                    now=self._now(),
                    max_chars=max_chars,
                    policy_version=self.policy_version,
                )
            # Never return computed text after a revocation, expiry or rebind
            # that happened while the source was being read.
            try:
                self.grants.revalidate_grant(context)
            except GrantVerificationUnavailable as error:
                if not target_outage_returns_unavailable:
                    if isinstance(error, GrantDeadlineExceeded):
                        raise GrantFailure("service_unavailable", 503) from None
                    raise GrantFailure("target_unavailable", 503) from None
                result = unavailable_bootstrap_result()
        latency = _latency_bucket(time.monotonic() - started)
        if deadline is None or time.monotonic() < deadline:
            try:
                self.grants.record_read_event(
                    context.grant_id,
                    event_name,
                    result["status"],
                    latency,
                )
            except StateAccessTimeout:
                pass
        if deadline is not None and time.monotonic() >= deadline:
            result = unavailable_bootstrap_result()
        return result

    def handle_tool(self, context: GrantAccessContext, arguments: Dict[str, Any]) -> Dict[str, Any]:
        max_chars = validate_tool_arguments(arguments)
        return self._execute(
            context,
            max_chars,
            current_bootstrap_event_name(),
            target_outage_returns_unavailable=True,
        )

    def owner_trial(
        self,
        owner_context: Any,
        grant_id: str,
        *,
        max_chars: int = BOOTSTRAP_DEFAULT_MAX_CHARS,
    ) -> Dict[str, Any]:
        validated = _validate_max_chars(max_chars)
        context = self.grants.owner_trial_context(owner_context, grant_id)
        return self._execute(
            context,
            validated,
            "bootstrap.trial",
            target_outage_returns_unavailable=False,
        )

    handle = handle_tool


__all__ = [
    "BOOTSTRAP_COVERAGE_REASONS",
    "BOOTSTRAP_DEADLINE_SECONDS",
    "BOOTSTRAP_DEFAULT_MAX_CHARS",
    "BOOTSTRAP_ELIGIBLE_TYPES",
    "BOOTSTRAP_ITEM_MAX_CHARS",
    "BOOTSTRAP_MAX_CHARS",
    "BOOTSTRAP_MAX_ITEMS",
    "BOOTSTRAP_MAX_SERIALIZED_BYTES",
    "BOOTSTRAP_MIN_MAX_CHARS",
    "BOOTSTRAP_POLICY_VERSION",
    "BOOTSTRAP_SCHEMA_VERSION",
    "BOOTSTRAP_TOOL_NAME",
    "BootstrapFailure",
    "BootstrapService",
    "BuiltManifest",
    "MemorySource",
    "SOURCE_STATUS_ACTIVE",
    "SOURCE_STATUS_UNVERIFIABLE",
    "SourceDocument",
    "SourceManifestProvider",
    "SourceScan",
    "SourceSpan",
    "SourceUnavailable",
    "SyntheticMemorySource",
    "build_manifest",
    "contains_secret",
    "parse_utc_timestamp",
    "render_bootstrap_result",
    "split_profile_sentences",
    "unavailable_bootstrap_result",
    "validate_tool_arguments",
]
