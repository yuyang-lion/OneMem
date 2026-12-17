"""Application grants, owner previews, revocation and minimal events (B1 T03).

The module stores only digests, references, versions and timestamps in the
private state store.  Raw claim codes and application tokens are returned
exactly once by their exchange routes and never written to state or events.

The manifest source is injected.  T03 ships the manifest contract and synthetic
test providers; T04 adds the source-backed builder in ``bootstrap.py``.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import math
import re
import secrets
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, MutableMapping, Optional, Tuple
import unicodedata

from .pairing import OwnerAuthorizationError
from .state import (
    AuthenticationError,
    ConnectStateError,
    DeviceExpired,
    DeviceNotFound,
    DeviceNotYetValid,
    DeviceRecord,
    DeviceRevoked,
    StateAccessTimeout,
    StateConflict,
    StateCorrupt,
    StateSnapshot,
    StateStore,
    TargetBackendMismatch,
    TargetBindingError,
    TargetIdentity,
    TargetIdentityUnavailable,
    TargetReplaced,
    TargetScopeMismatch,
    normalize_utc,
)


GRANT_CAPABILITY_BOOTSTRAP_READ = "bootstrap.read"
GRANT_CAPABILITIES = (GRANT_CAPABILITY_BOOTSTRAP_READ,)
GRANT_DURATIONS_HOURS = (1, 24)
GRANT_DEFAULT_DURATION_HOURS = 24
GRANT_REQUEST_PREFIX = "pgc_"
GRANT_APP_TOKEN_PREFIX = "mmcp_app_"
GRANT_RECORD_VERSION = 1
CONNECT_EVENTS_KEY = "_connect_events"
OWNER_OPERATIONS_KEY = "_owner_operations"
CONNECT_EVENT_LIMIT = 500
CONNECT_EVENT_FIELDS = ("event_id", "grant_id", "event", "time", "result", "latency_bucket")

_REQUEST_ID_RE = re.compile(r"^req_[A-Za-z0-9_-]{16,100}$")
_OP_ID_RE = re.compile(r"^[A-Za-z0-9_.:@/-]{1,128}$")
_PREVIEW_VERSION_RE = re.compile(r"^pv1_[0-9a-f]{64}$")
_ACTIVE_REQUEST_STATUSES = frozenset({"pending", "approved"})
_TERMINAL_REQUEST_STATUSES = frozenset({"denied", "consumed", "cancelled", "expired"})
_MAX_TRANSACTION_ATTEMPTS = 8
EVENT_LATENCY_UNKNOWN = "unknown"
READ_EVENT_NAMES = frozenset({"bootstrap.trial", "bootstrap.call"})
READ_EVENT_RESULTS = frozenset({"ready", "partial", "empty", "unavailable"})
READ_LATENCY_BUCKETS = frozenset({"unknown", "lt_10ms", "lt_50ms", "lt_250ms", "lt_1s", "gte_1s"})


class GrantFailure(ConnectStateError):
    """Safe grant-plane failure with a fixed code and HTTP-like status."""

    def __init__(
        self,
        code: str,
        status: int,
        request_id: Optional[str] = None,
        retry_after: Optional[int] = None,
    ) -> None:
        self.code = code
        self.status = status
        self.request_id = request_id
        self.retry_after = retry_after
        super().__init__(code)


class GrantVerificationUnavailable(ConnectStateError):
    """Local authorization cannot be verified without changing its validity."""

    code = "verification_unavailable"
    default_message = "authorization could not be verified"


class GrantTargetUnavailable(GrantVerificationUnavailable):
    """The grant is locally active, but its global target cannot be verified."""

    code = "target_unavailable"
    default_message = "memory target could not be verified"


class GrantDeadlineExceeded(GrantVerificationUnavailable):
    """The request deadline expired while reading local authorization state."""

    code = "verification_deadline_exceeded"
    default_message = "authorization verification exceeded its deadline"


@dataclass(frozen=True)
class ManifestEntry:
    """One owner-previewable statement supplied by the trusted manifest provider."""

    item_id: str
    key: str
    text: str
    revision: str = ""
    doc_id: str = ""
    memory_type: str = ""
    scope: str = ""
    start: Optional[int] = None
    end: Optional[int] = None
    excerpt_hash: str = ""
    priority: int = 0
    expires_at: Optional[str] = None


@dataclass(frozen=True)
class ApprovedItem:
    """Frozen, text-free verification metadata captured at approval time."""

    item_id: str
    key: str
    revision: str
    doc_id: str
    memory_type: str
    scope: str
    start: Optional[int]
    end: Optional[int]
    excerpt_hash: str
    priority: int
    expires_at: Optional[str]


@dataclass(frozen=True)
class ManifestSnapshot:
    """Immutable manifest snapshot returned by an injected provider.

    ``bootstrap.SourceManifestProvider`` builds these from one exact-scope
    read-only source and records per-item source revisions.
    """

    manifest_id: str
    version: str
    target_id: str
    binding_version: int
    entries: Tuple[ManifestEntry, ...]


@dataclass(frozen=True)
class GrantOperation:
    status: int
    body: Dict[str, Any]
    retry_after: Optional[int] = None


@dataclass(frozen=True)
class OwnerGrantView:
    request_id: str
    device_id: str
    app_instance_id: str
    app_label: str
    requested_capability: str
    status: str
    created_at: datetime
    expires_at: datetime
    epoch: int
    manifest_id: Optional[str]
    manifest_version: Optional[str]
    preview_version: Optional[str]
    allowed_item_ids: Tuple[str, ...]
    duration_hours: Optional[int]
    grant_expires_at: Optional[datetime]


@dataclass(frozen=True)
class OwnerGrantPreview:
    request_id: str
    epoch: int
    device_id: str
    app_instance_id: str
    app_label: str
    requested_capability: str
    target_id: str
    binding_version: int
    manifest_id: str
    manifest_version: str
    preview_version: str
    items: Tuple[ManifestEntry, ...]
    available_items: Tuple[ManifestEntry, ...]
    duration_hours: int
    expires_at: datetime
    device_expires_at: datetime


@dataclass(frozen=True)
class GrantAccessContext:
    """Immutable request-scoped identity for the restricted MCP path."""

    grant_id: str
    request_id: str
    device_id: str
    app_instance_id: str
    app_label: str
    installation_id: str
    target_id: str
    binding_version: int
    capabilities: Tuple[str, ...]
    allowed_item_ids: Tuple[str, ...]
    manifest_id: str
    manifest_version: str
    expires_at: datetime
    grant_epoch: int
    approved_items: Tuple[ApprovedItem, ...] = ()


@dataclass(frozen=True)
class _CommittedFailure:
    error: GrantFailure


class _ReturnWithoutWrite(Exception):
    def __init__(self, value: Any) -> None:
        super().__init__()
        self.value = value


def _format_time(value: datetime) -> str:
    return normalize_utc(value).isoformat().replace("+00:00", "Z")


def _parse_time(value: Any) -> datetime:
    if type(value) is not str or not value or len(value) > 64:
        raise StateCorrupt()
    try:
        text = value[:-1] + "+00:00" if value.endswith("Z") else value
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
            raise ValueError("stored timestamp is not UTC")
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        raise StateCorrupt() from None


def _validate_request_id(value: Any) -> str:
    if type(value) is not str or not _REQUEST_ID_RE.fullmatch(value):
        raise GrantFailure("invalid_request", 400)
    return value


def _validate_op_id(value: Any) -> str:
    if type(value) is not str or not _OP_ID_RE.fullmatch(value):
        raise GrantFailure("invalid_request", 400)
    return value


def _validate_text(value: Any, maximum: int, code: str = "invalid_request") -> str:
    if type(value) is not str or not value or len(value) > maximum:
        raise GrantFailure(code, 400)
    for char in value:
        if char in "\u2028\u2029" or unicodedata.category(char) in ("Cc", "Cs"):
            raise GrantFailure(code, 400)
    return value


def _validate_identifier_text(value: Any, maximum: int, code: str = "invalid_request") -> str:
    if type(value) is not str or not value or len(value) > maximum:
        raise GrantFailure(code, 400)
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value):
        raise GrantFailure(code, 400)
    return value


def _validate_duration(value: Any) -> int:
    if type(value) is not int or isinstance(value, bool) or value not in GRANT_DURATIONS_HOURS:
        raise GrantFailure("invalid_duration", 400)
    return value


def _validate_request_status(value: Any) -> str:
    if type(value) is not str or (
        value not in _ACTIVE_REQUEST_STATUSES and value not in _TERMINAL_REQUEST_STATUSES
    ):
        raise StateCorrupt()
    return value


def _require_exact_int(value: Any, minimum: int = 1) -> int:
    if type(value) is not int or isinstance(value, bool) or value < minimum:
        raise StateCorrupt()
    return value


def _require_str(value: Any, maximum: int = 4096) -> str:
    if type(value) is not str or not value or len(value) > maximum:
        raise StateCorrupt()
    return value


def _require_time(value: Any) -> datetime:
    try:
        return _parse_time(value)
    except StateCorrupt:
        raise


def _digest_hex(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()


def _entry_fingerprint(entry: ManifestEntry) -> str:
    return _digest_hex({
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


def _text_excerpt_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _approved_item_from_entry(entry: ManifestEntry) -> ApprovedItem:
    return ApprovedItem(
        item_id=entry.item_id,
        key=entry.key,
        revision=entry.revision,
        doc_id=entry.doc_id,
        memory_type=entry.memory_type,
        scope=entry.scope,
        start=entry.start,
        end=entry.end,
        excerpt_hash=entry.excerpt_hash or _text_excerpt_hash(entry.text),
        priority=entry.priority,
        expires_at=entry.expires_at,
    )


def _approved_item_dict(item: ApprovedItem) -> Dict[str, Any]:
    return {
        "item_id": item.item_id,
        "key": item.key,
        "revision": item.revision,
        "doc_id": item.doc_id,
        "memory_type": item.memory_type,
        "scope": item.scope,
        "start": item.start,
        "end": item.end,
        "excerpt_hash": item.excerpt_hash,
        "priority": item.priority,
        "expires_at": item.expires_at,
    }


def _approved_item_from_mapping(raw: Any) -> ApprovedItem:
    if not isinstance(raw, Mapping):
        raise StateCorrupt()
    expected = {
        "item_id", "key", "revision", "doc_id", "memory_type", "scope",
        "start", "end", "excerpt_hash", "priority", "expires_at",
    }
    if set(raw) != expected:
        raise StateCorrupt()
    try:
        item_id = _require_str(raw.get("item_id"), 128)
        key = _require_str(raw.get("key"), 128)
        revision = raw.get("revision")
        doc_id = raw.get("doc_id")
        memory_type = raw.get("memory_type")
        scope = raw.get("scope")
        if any(type(value) is not str or len(value) > 256 for value in (revision, doc_id, memory_type, scope)):
            raise StateCorrupt()
        excerpt_hash = raw.get("excerpt_hash")
        if type(excerpt_hash) is not str or len(excerpt_hash) != 64 or any(ch not in "0123456789abcdef" for ch in excerpt_hash):
            raise StateCorrupt()
        start = raw.get("start")
        end = raw.get("end")
        if start is None and end is None:
            pass
        elif (
            type(start) is not int or isinstance(start, bool) or type(end) is not int or isinstance(end, bool)
            or start < 0 or end <= start
        ):
            raise StateCorrupt()
        priority = raw.get("priority")
        if type(priority) is not int or isinstance(priority, bool) or not -1000 <= priority <= 1000:
            raise StateCorrupt()
        expires_raw = raw.get("expires_at")
        expires = None if expires_raw is None else _format_time(_parse_time(expires_raw))
        return ApprovedItem(
            item_id=item_id,
            key=key,
            revision=revision,
            doc_id=doc_id,
            memory_type=memory_type,
            scope=scope,
            start=start,
            end=end,
            excerpt_hash=excerpt_hash,
            priority=priority,
            expires_at=expires,
        )
    except StateCorrupt:
        raise
    except Exception:
        raise StateCorrupt() from None


class GrantsService:
    """Device grant applications, one-time exchange, owner decisions and revocation."""

    def __init__(
        self,
        store: StateStore,
        *,
        grants_key: bytes,
        owner_authorizer: Optional[Callable[[Any, str], bool]] = None,
        clock: Optional[Callable[[], datetime]] = None,
        manifest_provider: Optional[Any] = None,
    ) -> None:
        if not isinstance(grants_key, (bytes, bytearray)) or len(grants_key) < 32:
            raise ValueError("grants key must contain at least 32 bytes")
        master = bytes(grants_key)
        self._store = store
        self._owner_authorizer = owner_authorizer
        self._clock = clock or store.now
        self._manifest_provider = manifest_provider
        self._claim_key = hmac.new(master, b"onemem-grant-claim-code-key-v1", hashlib.sha256).digest()
        self._app_token_key = hmac.new(master, b"onemem-grant-app-token-key-v1", hashlib.sha256).digest()

    def _now(self) -> datetime:
        return normalize_utc(self._clock())

    def _claim_digest(self, raw: str) -> str:
        value = hmac.new(
            self._claim_key,
            b"claim-code-v1\x00" + raw.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return "hmac-sha256-v1:" + value

    def _app_token_digest(self, raw: str) -> str:
        value = hmac.new(
            self._app_token_key,
            b"app-token-v1\x00" + raw.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return "hmac-sha256-v1:" + value

    def _require_owner(self, owner_context: Any, action: str) -> None:
        if self._owner_authorizer is None:
            raise OwnerAuthorizationError()
        try:
            allowed = self._owner_authorizer(owner_context, action)
        except Exception:
            raise OwnerAuthorizationError() from None
        if allowed is not True:
            raise OwnerAuthorizationError()

    @staticmethod
    def _grant_records(requests: Mapping[str, Any]) -> Iterator[Tuple[str, Mapping[str, Any]]]:
        for request_id, record in requests.items():
            if (
                type(request_id) is str
                and not request_id.startswith("_")
                and isinstance(record, Mapping)
                and record.get("kind") == "grant"
            ):
                yield request_id, record

    @staticmethod
    def _all_grant_records(grants: Mapping[str, Any]) -> Iterator[Tuple[str, Mapping[str, Any]]]:
        for grant_id, record in grants.items():
            if type(grant_id) is not str or grant_id.startswith("_") or not isinstance(record, Mapping):
                raise StateCorrupt()
            if record.get("grant_id") != grant_id:
                raise StateCorrupt()
            yield grant_id, record

    @staticmethod
    def _new_request_id(requests: Mapping[str, Any]) -> str:
        for _attempt in range(16):
            candidate = "req_" + secrets.token_urlsafe(18)
            if candidate not in requests:
                return candidate
        raise GrantFailure("code_generation_failed", 503)

    @staticmethod
    def _new_grant_id(grants: Mapping[str, Any]) -> str:
        for _attempt in range(16):
            candidate = "grt_" + secrets.token_urlsafe(18)
            if candidate not in grants:
                return candidate
        raise GrantFailure("code_generation_failed", 503)

    @staticmethod
    def _append_event(
        state: MutableMapping[str, Any],
        event_name: str,
        grant_id: Optional[str],
        now_text: str,
        result: str,
        latency_bucket: str = EVENT_LATENCY_UNKNOWN,
    ) -> None:
        requests = state["requests"]
        raw = requests.get(CONNECT_EVENTS_KEY)
        if raw is None:
            events: List[Dict[str, Any]] = []
        elif type(raw) is list:
            events = list(raw)
        else:
            raise StateCorrupt()
        events.append({
            "event_id": "evt_" + secrets.token_urlsafe(9),
            "grant_id": grant_id,
            "event": event_name,
            "time": now_text,
            "result": result,
            "latency_bucket": latency_bucket,
        })
        if len(events) > CONNECT_EVENT_LIMIT:
            events = events[-CONNECT_EVENT_LIMIT:]
        requests[CONNECT_EVENTS_KEY] = events

    @staticmethod
    def _active_device_raw(state: Mapping[str, Any], device_id: str, now: datetime, request_id: Optional[str]) -> Mapping[str, Any]:
        raw = state["devices"].get(device_id)
        if not isinstance(raw, Mapping):
            raise GrantFailure("invalid_device_token", 401, request_id)
        if raw.get("revoked_at") is not None:
            raise GrantFailure("device_revoked", 401, request_id)
        redeemed = _require_time(raw.get("redeemed_at"))
        expires = _require_time(raw.get("expires_at"))
        if now < redeemed:
            raise GrantFailure("invalid_device_token", 401, request_id)
        if now >= expires:
            raise GrantFailure("device_expired", 401, request_id)
        return raw

    def _authenticate_device(self, token: str) -> DeviceRecord:
        try:
            return self._store.authenticate_device(token, at=self._now())
        except (DeviceRevoked,):
            raise GrantFailure("device_revoked", 401) from None
        except (DeviceExpired,):
            raise GrantFailure("device_expired", 401) from None
        except (AuthenticationError, DeviceNotYetValid, ConnectStateError):
            raise GrantFailure("invalid_device_token", 401) from None
        except Exception:
            raise GrantFailure("invalid_device_token", 401) from None

    def _capture_target_identity(
        self,
        request_id: Optional[str],
        snapshot: StateSnapshot,
    ) -> TargetIdentity:
        try:
            return self._store.capture_target_identity(snapshot=snapshot)
        except TargetIdentityUnavailable:
            raise GrantFailure("target_unavailable", 503, request_id) from None
        except TargetBindingError:
            raise GrantFailure("target_mismatch", 409, request_id) from None

    def _verify_resolved_target(
        self,
        state: Mapping[str, Any],
        identity: Optional[TargetIdentity],
        request_id: Optional[str],
    ) -> None:
        if identity is None:
            raise GrantFailure("target_unavailable", 503, request_id)
        try:
            self._store.verify_resolved_target_state(state, identity)
        except TargetReplaced:
            # Preserve the concrete mismatch signal so StateStore.mutate can
            # atomically persist target invalidation before this service maps
            # the failure to its stable 409 response.
            raise
        except TargetIdentityUnavailable:
            raise GrantFailure("target_unavailable", 503, request_id) from None
        except TargetBindingError:
            raise GrantFailure("target_mismatch", 409, request_id) from None

    @staticmethod
    def _verify_record_binding(record: Mapping[str, Any], state: Mapping[str, Any], request_id: str) -> None:
        target = state["target"]
        if (
            record.get("installation_id") != state["installation"]["installation_id"]
            or record.get("target_id") != target["target_id"]
            or record.get("binding_version") != target["binding_version"]
        ):
            raise GrantFailure("target_mismatch", 409, request_id)

    def _mutate(
        self,
        change: Callable[[Dict[str, Any], int, datetime], Any],
        *,
        target_requirement: Optional[Callable[[Any], bool]] = None,
        target_request_id: Optional[str] = None,
    ) -> Any:
        for _attempt in range(_MAX_TRANSACTION_ATTEMPTS):
            snapshot = self._store.read()
            epoch = snapshot.epoch
            identity: Optional[TargetIdentity] = None
            if target_requirement is not None and target_requirement(snapshot):
                # Never call the target provider while holding the state write
                # lock.  An immutable identity is captured first and compared
                # with the candidate after the epoch check under the lock.
                identity = self._capture_target_identity(target_request_id, snapshot)

            def apply(candidate: Dict[str, Any]) -> Any:
                if identity is not None:
                    self._verify_resolved_target(candidate, identity, target_request_id)
                return change(candidate, epoch, self._now())

            try:
                result = self._store.mutate(epoch, apply)
            except _ReturnWithoutWrite as stopped:
                return stopped.value
            except TargetReplaced:
                raise GrantFailure("target_mismatch", 409, target_request_id) from None
            except StateConflict:
                continue
            value = result.value
            if isinstance(value, _CommittedFailure):
                raise value.error
            return value
        raise GrantFailure("state_conflict", 409)

    def _expire_requests(self, state: MutableMapping[str, Any], now: datetime, new_epoch: int) -> None:
        now_text = _format_time(now)
        requests = state["requests"]
        for _request_id, record in list(self._grant_records(requests)):
            if _validate_request_status(record.get("status")) in _ACTIVE_REQUEST_STATUSES:
                if now >= _require_time(record.get("expires_at")):
                    record["status"] = "expired"
                    record["expired_at"] = now_text
                    record["updated_epoch"] = new_epoch
                    self._append_event(state, "grant.expired", None, now_text, "expired")

    @staticmethod
    def _view(request_id: str, record: Mapping[str, Any]) -> OwnerGrantView:
        if record.get("request_id") != request_id:
            raise StateCorrupt()
        try:
            status = _validate_request_status(record.get("status"))
            epoch = _require_exact_int(record.get("updated_epoch"))
            duration = record.get("duration_hours")
            if duration is not None:
                duration = _require_exact_int(duration)
            grant_expires_raw = record.get("grant_expires_at")
            allowed_raw = record.get("allowed_item_ids") or ()
            if not isinstance(allowed_raw, (list, tuple)):
                raise StateCorrupt()
            return OwnerGrantView(
                request_id=request_id,
                device_id=_require_str(record.get("device_id"), 128),
                app_instance_id=_require_str(record.get("app_instance_id"), 128),
                app_label=_require_str(record.get("app_label"), 64),
                requested_capability=_require_str(record.get("requested_capability"), 64),
                status=status,
                created_at=_require_time(record.get("created_at")),
                expires_at=_require_time(record.get("expires_at")),
                epoch=epoch,
                manifest_id=record.get("manifest_id"),
                manifest_version=record.get("manifest_version"),
                preview_version=record.get("preview_version"),
                allowed_item_ids=tuple(str(item) for item in allowed_raw),
                duration_hours=duration,
                grant_expires_at=_require_time(grant_expires_raw) if grant_expires_raw is not None else None,
            )
        except (KeyError, TypeError, ValueError, StateCorrupt):
            raise StateCorrupt() from None

    def _normalize_manifest(
        self,
        manifest: Any,
        *,
        expected_target_id: str,
        expected_binding_version: int,
        request_id: Optional[str],
    ) -> ManifestSnapshot:
        if not isinstance(manifest, ManifestSnapshot):
            raise GrantFailure("manifest_unavailable", 503, request_id)
        try:
            manifest_id = _validate_text(manifest.manifest_id, 128, "manifest_unavailable")
            version = _validate_text(manifest.version, 256, "manifest_unavailable")
            target_id = _validate_text(manifest.target_id, 256, "manifest_unavailable")
            if type(manifest.binding_version) is not int or isinstance(manifest.binding_version, bool) or manifest.binding_version < 1:
                raise ValueError
            if target_id != expected_target_id or manifest.binding_version != expected_binding_version:
                raise GrantFailure("target_mismatch", 409, request_id)
            entries_raw = manifest.entries
            if not isinstance(entries_raw, (list, tuple)):
                raise ValueError
            entries: List[ManifestEntry] = []
            seen = set()
            for raw in entries_raw:
                if not isinstance(raw, ManifestEntry):
                    raise ValueError
                item_id = _validate_identifier_text(raw.item_id, 128, "manifest_unavailable")
                key = _validate_text(raw.key, 128, "manifest_unavailable")
                text = raw.text
                if type(text) is not str or not text or len(text) > 4000 or "\x00" in text:
                    raise ValueError
                revision = raw.revision
                if type(revision) is not str or len(revision) > 256 or any(ord(ch) < 32 or ord(ch) == 127 for ch in revision):
                    raise ValueError
                doc_id = raw.doc_id
                memory_type = raw.memory_type
                scope = raw.scope
                if (
                    type(doc_id) is not str or len(doc_id) > 256
                    or type(memory_type) is not str or len(memory_type) > 32
                    or type(scope) is not str or len(scope) > 128
                ):
                    raise ValueError
                if any(
                    ord(ch) < 32 or ord(ch) == 127
                    for value in (doc_id, memory_type, scope)
                    for ch in value
                ):
                    raise ValueError
                start = raw.start
                end = raw.end
                if start is None and end is None:
                    pass
                elif (
                    type(start) is not int or isinstance(start, bool)
                    or type(end) is not int or isinstance(end, bool)
                    or start < 0 or end <= start or end > 10_000_000
                ):
                    raise ValueError
                excerpt_hash = raw.excerpt_hash
                if excerpt_hash == "":
                    excerpt_hash = _text_excerpt_hash(text)
                elif type(excerpt_hash) is not str or len(excerpt_hash) != 64 or any(
                    ch not in "0123456789abcdef" for ch in excerpt_hash
                ):
                    raise ValueError
                priority = raw.priority
                if type(priority) is not int or isinstance(priority, bool) or not -1000 <= priority <= 1000:
                    raise ValueError
                expires_raw = raw.expires_at
                if expires_raw is None:
                    expires_at = None
                else:
                    expires_at = _format_time(_parse_time(expires_raw))
                if item_id in seen:
                    raise ValueError
                seen.add(item_id)
                entries.append(ManifestEntry(
                    item_id=item_id,
                    key=key,
                    text=text,
                    revision=revision,
                    doc_id=doc_id,
                    memory_type=memory_type,
                    scope=scope,
                    start=start,
                    end=end,
                    excerpt_hash=excerpt_hash,
                    priority=priority,
                    expires_at=expires_at,
                ))
            return ManifestSnapshot(
                manifest_id=manifest_id,
                version=version,
                target_id=target_id,
                binding_version=manifest.binding_version,
                entries=tuple(entries),
            )
        except GrantFailure:
            raise
        except Exception:
            raise GrantFailure("manifest_unavailable", 503, request_id) from None

    def _load_manifest(
        self,
        owner_context: Any,
        *,
        target_id: str,
        binding_version: int,
        request_id: Optional[str],
    ) -> ManifestSnapshot:
        provider = self._manifest_provider
        if provider is None:
            raise GrantFailure("manifest_unavailable", 503, request_id)
        try:
            if callable(provider):
                raw = provider(owner_context, target_id)
            else:
                call = getattr(provider, "provide", None)
                if not callable(call):
                    raise GrantFailure("manifest_unavailable", 503, request_id)
                raw = call(owner_context, target_id)
        except GrantFailure:
            raise
        except TargetIdentityUnavailable:
            raise GrantFailure("target_unavailable", 503, request_id) from None
        except TargetBindingError:
            raise GrantFailure("target_mismatch", 409, request_id) from None
        except Exception:
            raise GrantFailure("manifest_unavailable", 503, request_id) from None
        return self._normalize_manifest(
            raw,
            expected_target_id=target_id,
            expected_binding_version=binding_version,
            request_id=request_id,
        )

    @staticmethod
    def _select_items(
        manifest: ManifestSnapshot,
        item_ids: Optional[Iterable[str]],
        *,
        for_approval: bool,
        request_id: Optional[str],
    ) -> Tuple[ManifestEntry, ...]:
        mapping = {entry.item_id: entry for entry in manifest.entries}
        failure_code = "preview_stale" if for_approval else "invalid_selection"
        failure_status = 409 if for_approval else 400
        if item_ids is None:
            selected_ids = tuple(sorted(mapping))
        else:
            if not isinstance(item_ids, (list, tuple)) or not item_ids:
                raise GrantFailure("invalid_selection", 400, request_id)
            selected_ids = tuple(item_ids)
            if any(type(item) is not str or not item or len(item) > 128 for item in selected_ids):
                raise GrantFailure("invalid_selection", 400, request_id)
            if len(set(selected_ids)) != len(selected_ids):
                raise GrantFailure("invalid_selection", 400, request_id)
            if any(item not in mapping for item in selected_ids):
                raise GrantFailure(failure_code, failure_status, request_id)
        if not selected_ids:
            raise GrantFailure("invalid_selection", 400, request_id)
        return tuple(mapping[item_id] for item_id in sorted(set(selected_ids)))

    @staticmethod
    def _preview_version(
        *,
        request_id: str,
        device_id: str,
        app_instance_id: str,
        target_id: str,
        binding_version: int,
        manifest: ManifestSnapshot,
        selected: Iterable[ManifestEntry],
        duration_hours: int,
    ) -> str:
        payload = {
            "v": 1,
            "request_id": request_id,
            "device_id": device_id,
            "app_instance_id": app_instance_id,
            "target_id": target_id,
            "binding_version": binding_version,
            "manifest_id": manifest.manifest_id,
            "manifest_version": manifest.version,
            "duration_hours": duration_hours,
            "items": [
                {"fingerprint": _entry_fingerprint(entry)}
                for entry in sorted(selected, key=lambda item: item.item_id)
            ],
        }
        return "pv1_" + _digest_hex(payload)

    def _find_request(self, state: Mapping[str, Any], request_id: str) -> Dict[str, Any]:
        raw = state["requests"].get(request_id)
        if type(raw) is not dict or raw.get("kind") != "grant":
            raise GrantFailure("grant_request_not_found", 404, request_id)
        if raw.get("record_version") != GRANT_RECORD_VERSION:
            raise StateCorrupt()
        return raw

    def create_grant(
        self,
        device_token: str,
        app_instance_id: str,
        app_label: str,
        requested_capability: str,
    ) -> GrantOperation:
        app_instance_id = _validate_identifier_text(app_instance_id, 128, "invalid_app_instance_id")
        app_label = _validate_text(app_label, 64, "invalid_app_label")
        if requested_capability != GRANT_CAPABILITY_BOOTSTRAP_READ:
            raise GrantFailure("invalid_capability", 400)
        device = self._authenticate_device(device_token)

        def change(state: Dict[str, Any], epoch: int, now: datetime) -> GrantOperation:
            raw_device = self._active_device_raw(state, device.device_id, now, None)
            requests = state["requests"]
            new_epoch = epoch + 1
            now_text = _format_time(now)
            self._expire_requests(state, now, new_epoch)
            for _old_id, record in list(self._grant_records(requests)):
                if (
                    _validate_request_status(record.get("status")) in _ACTIVE_REQUEST_STATUSES
                    and record.get("device_id") == device.device_id
                    and record.get("app_instance_id") == app_instance_id
                ):
                    record["status"] = "cancelled"
                    record["cancelled_at"] = now_text
                    record["cancel_reason"] = "superseded"
                    record["updated_epoch"] = new_epoch
                    self._append_event(state, "grant.cancelled", None, now_text, "superseded")
            claim_code = GRANT_REQUEST_PREFIX + secrets.token_urlsafe(32)
            request_id = self._new_request_id(requests)
            expires_at = _require_time(raw_device.get("expires_at"))
            target = state["target"]
            record = {
                "record_version": GRANT_RECORD_VERSION,
                "kind": "grant",
                "request_id": request_id,
                "installation_id": state["installation"]["installation_id"],
                "target_id": target["target_id"],
                "binding_version": target["binding_version"],
                "device_id": device.device_id,
                "app_instance_id": app_instance_id,
                "app_label": app_label,
                "requested_capability": requested_capability,
                "capabilities": [requested_capability],
                "claim_code_digest": self._claim_digest(claim_code),
                "status": "pending",
                "created_at": now_text,
                "expires_at": _format_time(expires_at),
                "approved_at": None,
                "approval_epoch": None,
                "approved_binding_version": None,
                "decision_epoch": None,
                "denied_at": None,
                "cancelled_at": None,
                "cancel_reason": None,
                "consumed_at": None,
                "expired_at": None,
                "grant_id": None,
                "manifest_id": None,
                "manifest_version": None,
                "preview_version": None,
                "allowed_item_ids": [],
                "approved_items": [],
                "duration_hours": None,
                "grant_expires_at": None,
                "created_epoch": new_epoch,
                "updated_epoch": new_epoch,
            }
            requests[request_id] = record
            self._append_event(state, "grant.requested", None, now_text, "ok")
            return GrantOperation(201, {
                "request_id": request_id,
                "claim_code": claim_code,
                "expires_at": _format_time(expires_at),
            })

        return self._mutate(change, target_requirement=lambda _snapshot: True)

    def exchange_grant(self, request_id: str, claim_code: str, device_token: str) -> GrantOperation:
        request_id = _validate_request_id(request_id)
        candidate_code = claim_code if type(claim_code) is str and len(claim_code) <= 4096 else ""
        supplied_digest = self._claim_digest(candidate_code)
        device = self._authenticate_device(device_token)

        def change(state: Dict[str, Any], epoch: int, now: datetime) -> GrantOperation:
            raw = state["requests"].get(request_id)
            record = raw if type(raw) is dict and raw.get("kind") == "grant" else None
            if record is None:
                raise GrantFailure("invalid_claim_code", 401, request_id)
            stored_digest = record.get("claim_code_digest")
            if type(stored_digest) is not str or not hmac.compare_digest(stored_digest, supplied_digest):
                raise GrantFailure("invalid_claim_code", 401, request_id)
            if record.get("device_id") != device.device_id:
                raise GrantFailure("grant_device_mismatch", 403, request_id)
            status = _validate_request_status(record.get("status"))
            new_epoch = epoch + 1
            now_text = _format_time(now)
            if status in _ACTIVE_REQUEST_STATUSES and now >= _require_time(record.get("expires_at")):
                record["status"] = "expired"
                record["expired_at"] = now_text
                record["updated_epoch"] = new_epoch
                self._append_event(state, "grant.expired", None, now_text, "expired")
                return _CommittedFailure(GrantFailure("grant_expired", 410, request_id))
            if status == "denied":
                raise GrantFailure("grant_denied", 403, request_id)
            if status == "cancelled":
                raise GrantFailure("grant_cancelled", 410, request_id)
            if status == "expired":
                raise GrantFailure("grant_expired", 410, request_id)
            if status == "consumed":
                raise GrantFailure("grant_consumed", 410, request_id)
            self._active_device_raw(state, device.device_id, now, request_id)
            self._verify_record_binding(record, state, request_id)
            if status == "pending":
                raise _ReturnWithoutWrite(GrantOperation(202, {"request_id": request_id, "status": "pending"}))
            if status != "approved":
                raise StateCorrupt()
            grant_expires_at = _require_time(record.get("grant_expires_at"))
            if now >= grant_expires_at:
                record["status"] = "expired"
                record["expired_at"] = now_text
                record["updated_epoch"] = new_epoch
                self._append_event(state, "grant.expired", None, now_text, "expired")
                return _CommittedFailure(GrantFailure("grant_expired", 410, request_id))
            app_token = GRANT_APP_TOKEN_PREFIX + secrets.token_urlsafe(32)
            grant_id = self._new_grant_id(state["grants"])
            target = state["target"]
            allowed_raw = record.get("allowed_item_ids")
            capabilities_raw = record.get("capabilities")
            if not isinstance(allowed_raw, list) or not allowed_raw or not isinstance(capabilities_raw, list):
                raise StateCorrupt()
            allowed_item_ids = sorted(str(item) for item in allowed_raw)
            approved_raw = record.get("approved_items")
            if not isinstance(approved_raw, list):
                raise StateCorrupt()
            approved_items = [_approved_item_dict(_approved_item_from_mapping(item)) for item in approved_raw]
            grant = {
                "record_version": GRANT_RECORD_VERSION,
                "grant_id": grant_id,
                "request_id": request_id,
                "installation_id": state["installation"]["installation_id"],
                "target_id": target["target_id"],
                "binding_version": target["binding_version"],
                "device_id": device.device_id,
                "app_instance_id": record["app_instance_id"],
                "app_label": record["app_label"],
                "capabilities": [GRANT_CAPABILITY_BOOTSTRAP_READ],
                "manifest_id": record["manifest_id"],
                "manifest_version": record["manifest_version"],
                "preview_version": record["preview_version"],
                "allowed_item_ids": allowed_item_ids,
                "approved_items": approved_items,
                "expires_at": _format_time(grant_expires_at),
                "approved_at": record["approved_at"],
                "issued_at": now_text,
                "revoked_at": None,
                "revoked_reason": None,
                "revocation_version": None,
                "epoch": new_epoch,
                "token_digest": self._app_token_digest(app_token),
            }
            state["grants"][grant_id] = grant
            record["status"] = "consumed"
            record["consumed_at"] = now_text
            record["grant_id"] = grant_id
            record["updated_epoch"] = new_epoch
            self._append_event(state, "grant.issued", grant_id, now_text, "ok")
            return GrantOperation(200, {
                "grant_id": grant_id,
                "app_token": app_token,
                "expires_at": _format_time(grant_expires_at),
            })

        def needs_target(snapshot: Any) -> bool:
            record = snapshot.requests.get(request_id)
            if not isinstance(record, Mapping) or record.get("kind") != "grant":
                return False
            stored = record.get("claim_code_digest")
            if type(stored) is not str or not hmac.compare_digest(stored, supplied_digest):
                return False
            if record.get("device_id") != device.device_id:
                return False
            status = record.get("status")
            return (
                status in _ACTIVE_REQUEST_STATUSES
                and self._now() < _require_time(record.get("expires_at"))
            )

        operation = self._mutate(
            change,
            target_requirement=needs_target,
            target_request_id=request_id,
        )
        if operation.status == 200:
            self._before_delivery()
            self._revalidate_issued_grant(operation.body["grant_id"], operation.body["app_token"])
        return operation

    def _before_delivery(self) -> None:
        """Test/transport seam immediately before a one-time secret is returned."""

    def _revalidate_issued_grant(self, grant_id: str, app_token: str) -> None:
        try:
            context = self.authenticate_app_token(app_token)
        except Exception:
            raise GrantFailure("delivery_rejected", 401) from None
        if context.grant_id != grant_id:
            raise GrantFailure("delivery_rejected", 401)

    def cancel_grant(self, request_id: str, claim_code: str, device_token: str) -> GrantOperation:
        request_id = _validate_request_id(request_id)
        candidate_code = claim_code if type(claim_code) is str and len(claim_code) <= 4096 else ""
        supplied_digest = self._claim_digest(candidate_code)
        device = self._authenticate_device(device_token)

        def change(state: Dict[str, Any], epoch: int, now: datetime) -> GrantOperation:
            raw = state["requests"].get(request_id)
            record = raw if type(raw) is dict and raw.get("kind") == "grant" else None
            if record is None:
                raise GrantFailure("invalid_claim_code", 401, request_id)
            stored_digest = record.get("claim_code_digest")
            if type(stored_digest) is not str or not hmac.compare_digest(stored_digest, supplied_digest):
                raise GrantFailure("invalid_claim_code", 401, request_id)
            if record.get("device_id") != device.device_id:
                raise GrantFailure("grant_device_mismatch", 403, request_id)
            status = _validate_request_status(record.get("status"))
            new_epoch = epoch + 1
            now_text = _format_time(now)
            if status in _ACTIVE_REQUEST_STATUSES and now >= _require_time(record.get("expires_at")):
                record["status"] = "expired"
                record["expired_at"] = now_text
                record["updated_epoch"] = new_epoch
                self._append_event(state, "grant.expired", None, now_text, "expired")
                return _CommittedFailure(GrantFailure("grant_expired", 410, request_id))
            if status == "cancelled":
                raise _ReturnWithoutWrite(GrantOperation(204, {}))
            if status in ("pending", "approved"):
                record["status"] = "cancelled"
                record["cancelled_at"] = now_text
                record["cancel_reason"] = "client"
                record["updated_epoch"] = new_epoch
                self._append_event(state, "grant.cancelled", None, now_text, "client")
                return GrantOperation(204, {})
            if status == "consumed":
                raise GrantFailure("grant_consumed", 410, request_id)
            if status == "denied":
                raise GrantFailure("grant_denied", 403, request_id)
            raise GrantFailure("grant_expired", 410, request_id)

        return self._mutate(change)

    def owner_pending(self, owner_context: Any) -> Tuple[OwnerGrantView, ...]:
        self._require_owner(owner_context, "grant.pending")
        snapshot = self._store.read()
        now = self._now()
        views = []
        for request_id, record in self._grant_records(snapshot.requests):
            status = _validate_request_status(record.get("status"))
            device_id = record.get("device_id")
            device = snapshot.devices.get(device_id) if type(device_id) is str else None
            if (
                status in _ACTIVE_REQUEST_STATUSES
                and now < _require_time(record.get("expires_at"))
                and device is not None
                and device.revoked_at is None
                and now < device.expires_at
            ):
                views.append(self._view(request_id, record))
        views.sort(key=lambda item: (item.created_at, item.request_id))
        return tuple(views)

    def _preview_manifest_for_request(
        self,
        owner_context: Any,
        request_id: str,
        item_ids: Optional[Iterable[str]],
        duration_hours: int,
        *,
        for_approval: bool,
    ) -> Tuple[Dict[str, Any], datetime, DeviceRecord, ManifestSnapshot, Tuple[ManifestEntry, ...], str]:
        snapshot = self._store.read()
        now = self._now()
        raw = snapshot.requests.get(request_id)
        if not isinstance(raw, Mapping) or raw.get("kind") != "grant":
            raise GrantFailure("grant_request_not_found", 404, request_id)
        status = _validate_request_status(raw.get("status"))
        if status in _TERMINAL_REQUEST_STATUSES:
            if status == "expired":
                raise GrantFailure("grant_expired", 410, request_id)
            if status == "denied":
                raise GrantFailure("grant_denied", 403, request_id)
            if status == "cancelled":
                raise GrantFailure("grant_cancelled", 410, request_id)
            raise GrantFailure("grant_consumed", 410, request_id)
        if status != "pending":
            raise GrantFailure("state_conflict", 409, request_id)
        if now >= _require_time(raw.get("expires_at")):
            raise GrantFailure("grant_expired", 410, request_id)
        device_id = _require_str(raw.get("device_id"), 128)
        device = snapshot.devices.get(device_id)
        if device is None:
            raise GrantFailure("grant_expired", 410, request_id)
        if device.revoked_at is not None:
            raise GrantFailure("device_revoked", 410, request_id)
        if now >= device.expires_at:
            raise GrantFailure("device_expired", 410, request_id)
        try:
            self._store.verify_target(snapshot)
        except TargetIdentityUnavailable:
            raise GrantFailure("target_unavailable", 503, request_id) from None
        except TargetBindingError:
            raise GrantFailure("target_mismatch", 409, request_id) from None
        if (
            raw.get("installation_id") != snapshot.installation.installation_id
            or raw.get("target_id") != snapshot.target.target_id
            or raw.get("binding_version") != snapshot.target.binding_version
        ):
            raise GrantFailure("target_mismatch", 409, request_id)
        manifest = self._load_manifest(
            owner_context,
            target_id=snapshot.target.target_id,
            binding_version=snapshot.target.binding_version,
            request_id=request_id,
        )
        if not manifest.entries:
            raise GrantFailure("empty_manifest", 409, request_id)
        selected = self._select_items(manifest, item_ids, for_approval=for_approval, request_id=request_id)
        preview_version = self._preview_version(
            request_id=request_id,
            device_id=device.device_id,
            app_instance_id=_require_str(raw.get("app_instance_id"), 128),
            target_id=snapshot.target.target_id,
            binding_version=snapshot.target.binding_version,
            manifest=manifest,
            selected=selected,
            duration_hours=duration_hours,
        )
        return dict(raw), now, device, manifest, selected, preview_version

    def owner_preview(
        self,
        owner_context: Any,
        request_id: str,
        *,
        item_ids: Optional[Iterable[str]] = None,
        duration_hours: int = GRANT_DEFAULT_DURATION_HOURS,
    ) -> OwnerGrantPreview:
        self._require_owner(owner_context, "grant.preview")
        request_id = _validate_request_id(request_id)
        duration_hours = _validate_duration(duration_hours)
        raw, now, device, manifest, selected, preview_version = self._preview_manifest_for_request(
            owner_context,
            request_id,
            item_ids,
            duration_hours,
            for_approval=False,
        )
        anticipated = min(now + timedelta(hours=duration_hours), device.expires_at)
        return OwnerGrantPreview(
            request_id=request_id,
            epoch=_require_exact_int(raw.get("updated_epoch")),
            device_id=device.device_id,
            app_instance_id=_require_str(raw.get("app_instance_id"), 128),
            app_label=_require_str(raw.get("app_label"), 64),
            requested_capability=_require_str(raw.get("requested_capability"), 64),
            target_id=manifest.target_id,
            binding_version=manifest.binding_version,
            manifest_id=manifest.manifest_id,
            manifest_version=manifest.version,
            preview_version=preview_version,
            items=selected,
            available_items=manifest.entries,
            duration_hours=duration_hours,
            expires_at=anticipated,
            device_expires_at=device.expires_at,
        )

    def owner_decide(
        self,
        owner_context: Any,
        request_id: str,
        decision: str,
        *,
        item_ids: Optional[Iterable[str]] = None,
        manifest_version: Optional[str] = None,
        preview_version: Optional[str] = None,
        duration_hours: Optional[int] = None,
        expected_epoch: Optional[int] = None,
    ) -> OwnerGrantView:
        self._require_owner(owner_context, "grant.deny" if decision == "deny" else "grant.approve")
        if decision not in ("approve", "deny"):
            raise GrantFailure("invalid_request", 400)
        request_id = _validate_request_id(request_id)
        if expected_epoch is not None and (
            type(expected_epoch) is not int or isinstance(expected_epoch, bool) or expected_epoch < 1
        ):
            raise GrantFailure("invalid_request", 400, request_id)
        if decision == "deny":
            return self._deny_grant(request_id, expected_epoch)
        duration_hours = _validate_duration(GRANT_DEFAULT_DURATION_HOURS if duration_hours is None else duration_hours)
        if item_ids is None or not isinstance(item_ids, (list, tuple)) or not item_ids:
            raise GrantFailure("invalid_selection", 400, request_id)
        if len(set(item_ids)) != len(item_ids):
            raise GrantFailure("invalid_selection", 400, request_id)
        if type(manifest_version) is not str or not manifest_version or len(manifest_version) > 256:
            raise GrantFailure("invalid_request", 400, request_id)
        if type(preview_version) is not str or not _PREVIEW_VERSION_RE.fullmatch(preview_version):
            raise GrantFailure("invalid_request", 400, request_id)

        # Validate the request against the current snapshot before consulting
        # the injected manifest provider outside the state-store lock.
        snapshot = self._store.read()
        raw = snapshot.requests.get(request_id)
        if not isinstance(raw, Mapping) or raw.get("kind") != "grant":
            raise GrantFailure("grant_request_not_found", 404, request_id)
        if expected_epoch is not None and raw.get("updated_epoch") != expected_epoch:
            raise GrantFailure("state_conflict", 409, request_id)
        early_status = _validate_request_status(raw.get("status"))
        if early_status != "pending":
            if early_status == "approved":
                raise GrantFailure("state_conflict", 409, request_id)
            if early_status == "denied":
                raise GrantFailure("grant_denied", 403, request_id)
            if early_status == "cancelled":
                raise GrantFailure("grant_cancelled", 410, request_id)
            if early_status == "expired":
                raise GrantFailure("grant_expired", 410, request_id)
            raise GrantFailure("grant_consumed", 410, request_id)
        manifest = self._load_manifest(
            owner_context,
            target_id=snapshot.target.target_id,
            binding_version=snapshot.target.binding_version,
            request_id=request_id,
        )
        if not manifest.entries:
            raise GrantFailure("empty_manifest", 409, request_id)
        if not hmac.compare_digest(manifest.version, manifest_version):
            raise GrantFailure("preview_stale", 409, request_id)
        selected = self._select_items(manifest, item_ids, for_approval=True, request_id=request_id)
        computed = self._preview_version(
            request_id=request_id,
            device_id=_require_str(raw.get("device_id"), 128),
            app_instance_id=_require_str(raw.get("app_instance_id"), 128),
            target_id=snapshot.target.target_id,
            binding_version=snapshot.target.binding_version,
            manifest=manifest,
            selected=selected,
            duration_hours=duration_hours,
        )
        if not hmac.compare_digest(computed, preview_version):
            raise GrantFailure("preview_stale", 409, request_id)

        def change(state: Dict[str, Any], epoch: int, now: datetime) -> OwnerGrantView:
            record = self._find_request(state, request_id)
            if expected_epoch is not None and record.get("updated_epoch") != expected_epoch:
                raise GrantFailure("state_conflict", 409, request_id)
            status = _validate_request_status(record.get("status"))
            new_epoch = epoch + 1
            now_text = _format_time(now)
            if status in _ACTIVE_REQUEST_STATUSES and now >= _require_time(record.get("expires_at")):
                record["status"] = "expired"
                record["expired_at"] = now_text
                record["updated_epoch"] = new_epoch
                self._append_event(state, "grant.expired", None, now_text, "expired")
                return _CommittedFailure(GrantFailure("grant_expired", 410, request_id))
            if status != "pending":
                if status == "approved":
                    raise GrantFailure("state_conflict", 409, request_id)
                if status == "denied":
                    raise GrantFailure("grant_denied", 403, request_id)
                if status == "cancelled":
                    raise GrantFailure("grant_cancelled", 410, request_id)
                if status == "expired":
                    raise GrantFailure("grant_expired", 410, request_id)
                raise GrantFailure("grant_consumed", 410, request_id)
            device_id = _require_str(record.get("device_id"), 128)
            raw_device = self._active_device_raw(state, device_id, now, request_id)
            self._verify_record_binding(record, state, request_id)
            if (
                manifest.target_id != state["target"]["target_id"]
                or manifest.binding_version != state["target"]["binding_version"]
            ):
                raise GrantFailure("preview_stale", 409, request_id)
            device_expires = _require_time(raw_device.get("expires_at"))
            grant_expires = min(now + timedelta(hours=duration_hours), device_expires)
            if grant_expires <= now:
                raise GrantFailure("device_expired", 410, request_id)
            app_instance_id = _require_str(record.get("app_instance_id"), 128)
            for _old_grant_id, grant in list(self._all_grant_records(state["grants"])):
                if (
                    grant.get("revoked_at") is None
                    and grant.get("device_id") == device_id
                    and grant.get("app_instance_id") == app_instance_id
                ):
                    grant["revoked_at"] = now_text
                    grant["revoked_reason"] = "replaced"
                    grant["revocation_version"] = new_epoch
                    grant["epoch"] = new_epoch
                    self._append_event(state, "grant.replaced", _old_grant_id, now_text, "replaced")
            allowed_item_ids = sorted(entry.item_id for entry in selected)
            approved_items = [
                _approved_item_dict(_approved_item_from_entry(entry))
                for entry in sorted(selected, key=lambda item: item.item_id)
            ]
            record["status"] = "approved"
            record["approved_at"] = now_text
            record["approval_epoch"] = new_epoch
            record["approved_binding_version"] = state["target"]["binding_version"]
            record["decision_epoch"] = new_epoch
            record["updated_epoch"] = new_epoch
            record["manifest_id"] = manifest.manifest_id
            record["manifest_version"] = manifest.version
            record["preview_version"] = preview_version
            record["allowed_item_ids"] = allowed_item_ids
            record["approved_items"] = approved_items
            record["duration_hours"] = duration_hours
            record["grant_expires_at"] = _format_time(grant_expires)
            record["capabilities"] = [GRANT_CAPABILITY_BOOTSTRAP_READ]
            self._append_event(state, "grant.approved", None, now_text, "approved")
            return self._view(request_id, record)

        def needs_target(snapshot: Any) -> bool:
            record = snapshot.requests.get(request_id)
            if not isinstance(record, Mapping) or record.get("kind") != "grant":
                return False
            if expected_epoch is not None and record.get("updated_epoch") != expected_epoch:
                return False
            return (
                record.get("status") == "pending"
                and self._now() < _require_time(record.get("expires_at"))
            )

        return self._mutate(
            change,
            target_requirement=needs_target,
            target_request_id=request_id,
        )

    def _deny_grant(self, request_id: str, expected_epoch: Optional[int]) -> OwnerGrantView:
        def change(state: Dict[str, Any], epoch: int, now: datetime) -> OwnerGrantView:
            record = self._find_request(state, request_id)
            if expected_epoch is not None and record.get("updated_epoch") != expected_epoch:
                raise GrantFailure("state_conflict", 409, request_id)
            status = _validate_request_status(record.get("status"))
            new_epoch = epoch + 1
            now_text = _format_time(now)
            if status in _ACTIVE_REQUEST_STATUSES and now >= _require_time(record.get("expires_at")):
                record["status"] = "expired"
                record["expired_at"] = now_text
                record["updated_epoch"] = new_epoch
                self._append_event(state, "grant.expired", None, now_text, "expired")
                return _CommittedFailure(GrantFailure("grant_expired", 410, request_id))
            if status == "denied":
                raise _ReturnWithoutWrite(self._view(request_id, record))
            if status == "approved":
                raise GrantFailure("state_conflict", 409, request_id)
            if status == "cancelled":
                raise GrantFailure("grant_cancelled", 410, request_id)
            if status == "expired":
                raise GrantFailure("grant_expired", 410, request_id)
            if status == "consumed":
                raise GrantFailure("grant_consumed", 410, request_id)
            record["status"] = "denied"
            record["denied_at"] = now_text
            record["decision_epoch"] = new_epoch
            record["updated_epoch"] = new_epoch
            self._append_event(state, "grant.denied", None, now_text, "denied")
            return self._view(request_id, record)

        return self._mutate(change)

    @staticmethod
    def _grant_record_valid(grant: Mapping[str, Any], grant_id: str) -> None:
        if grant.get("record_version") != GRANT_RECORD_VERSION or grant.get("grant_id") != grant_id:
            raise StateCorrupt()
        for name, maximum in (
            ("device_id", 128), ("app_instance_id", 128), ("app_label", 64),
            ("manifest_id", 128), ("manifest_version", 256), ("target_id", 256),
            ("installation_id", 256), ("expires_at", 64),
        ):
            _require_str(grant.get(name), maximum)
        _require_time(grant.get("expires_at"))
        if grant.get("revoked_at") is not None:
            _require_time(grant.get("revoked_at"))
        allowed = grant.get("allowed_item_ids")
        capabilities = grant.get("capabilities")
        if not isinstance(allowed, (list, tuple)) or not allowed or any(type(item) is not str for item in allowed):
            raise StateCorrupt()
        if not isinstance(capabilities, (list, tuple)) or any(type(item) is not str for item in capabilities):
            raise StateCorrupt()
        approved_raw = grant.get("approved_items")
        if not isinstance(approved_raw, (list, tuple)) or not approved_raw:
            raise StateCorrupt()
        approved_ids = []
        for raw_item in approved_raw:
            approved_ids.append(_approved_item_from_mapping(raw_item).item_id)
        if sorted(approved_ids) != sorted(str(item) for item in allowed):
            raise StateCorrupt()
        _require_exact_int(grant.get("binding_version"))
        _require_exact_int(grant.get("epoch"))
        if grant.get("revocation_version") is not None:
            _require_exact_int(grant.get("revocation_version"))

    def _grant_is_active(
        self,
        grant: Mapping[str, Any],
        snapshot: StateSnapshot,
        now: datetime,
    ) -> bool:
        if grant.get("revoked_at") is not None:
            return False
        if now >= _require_time(grant.get("expires_at")):
            return False
        if (
            grant.get("installation_id") != snapshot.installation.installation_id
            or grant.get("target_id") != snapshot.target.target_id
            or grant.get("binding_version") != snapshot.target.binding_version
            or snapshot.target_invalidated
        ):
            return False
        device_id = grant.get("device_id")
        device = snapshot.devices.get(device_id) if type(device_id) is str else None
        if device is None or device.revoked_at is not None:
            return False
        if now < device.redeemed_at or now >= device.expires_at:
            return False
        return True

    @staticmethod
    def _context_from_grant(grant: Mapping[str, Any]) -> GrantAccessContext:
        capabilities = tuple(grant.get("capabilities") or ())
        allowed_raw = grant.get("allowed_item_ids") or ()
        approved_raw = grant.get("approved_items") or ()
        return GrantAccessContext(
            grant_id=grant["grant_id"],
            request_id=_require_str(grant.get("request_id"), 128),
            device_id=grant["device_id"],
            app_instance_id=grant["app_instance_id"],
            app_label=grant["app_label"],
            installation_id=grant["installation_id"],
            target_id=grant["target_id"],
            binding_version=grant["binding_version"],
            capabilities=capabilities,
            allowed_item_ids=tuple(allowed_raw),
            manifest_id=grant["manifest_id"],
            manifest_version=grant["manifest_version"],
            expires_at=_require_time(grant["expires_at"]),
            grant_epoch=grant["epoch"],
            approved_items=tuple(_approved_item_from_mapping(item) for item in approved_raw),
        )

    def _context_for_current_grant(
        self,
        snapshot: StateSnapshot,
        context: GrantAccessContext,
        now: datetime,
    ) -> GrantAccessContext:
        grant = snapshot.grants.get(context.grant_id)
        if not isinstance(grant, Mapping):
            raise AuthenticationError()
        self._grant_record_valid(grant, context.grant_id)
        if not self._grant_is_active(grant, snapshot, now):
            raise AuthenticationError()
        if (
            grant.get("epoch") != context.grant_epoch
            or grant.get("request_id") != context.request_id
            or grant.get("device_id") != context.device_id
            or grant.get("app_instance_id") != context.app_instance_id
            or grant.get("installation_id") != context.installation_id
            or grant.get("target_id") != context.target_id
            or grant.get("binding_version") != context.binding_version
            or grant.get("manifest_id") != context.manifest_id
            or grant.get("manifest_version") != context.manifest_version
            or tuple(grant.get("allowed_item_ids") or ()) != context.allowed_item_ids
            or tuple(grant.get("capabilities") or ()) != context.capabilities
            or sorted(
                (_approved_item_dict(item) for item in context.approved_items),
                key=lambda item: item["item_id"],
            ) != sorted(grant.get("approved_items") or (), key=lambda item: item.get("item_id", ""))
        ):
            raise AuthenticationError()
        return context

    def _authenticated_app_context(
        self,
        snapshot: StateSnapshot,
        digest: str,
        now: datetime,
        required_capability: Optional[str],
    ) -> GrantAccessContext:
        matched: Optional[Tuple[str, Mapping[str, Any]]] = None
        for grant_id, grant in self._all_grant_records(snapshot.grants):
            stored = grant.get("token_digest")
            if type(stored) is str and hmac.compare_digest(stored, digest):
                matched = (grant_id, grant)
                break
        if matched is None:
            raise AuthenticationError()
        grant_id, grant = matched
        self._grant_record_valid(grant, grant_id)
        if not self._grant_is_active(grant, snapshot, now):
            raise AuthenticationError()
        capabilities = tuple(grant.get("capabilities") or ())
        if required_capability is not None and required_capability not in capabilities:
            raise AuthenticationError()
        return self._context_from_grant(grant)

    def authenticate_app_token(
        self,
        app_token: str,
        *,
        required_capability: Optional[str] = None,
    ) -> GrantAccessContext:
        """Resolve an application token to one request-scoped grant context."""

        if type(app_token) is not str or not app_token or len(app_token) > 4096:
            raise AuthenticationError()
        try:
            raw_token = app_token.encode("utf-8")
        except UnicodeEncodeError:
            raise AuthenticationError() from None
        if len(raw_token) > 4096 or any(char.isspace() or ord(char) < 32 for char in app_token):
            raise AuthenticationError()
        digest = self._app_token_digest(app_token)
        try:
            snapshot = self._store.read()
            now = self._now()
            self._authenticated_app_context(
                snapshot, digest, now, required_capability
            )
            try:
                self._store.verify_target(snapshot)
            except TargetIdentityUnavailable:
                # A temporarily missing/unreadable store is reported by the
                # source read as ``unavailable`` rather than revoking access.
                # Replacement, backend or scope mismatches still fail closed.
                pass
            # Target verification may be remote and slow.  Re-read the local
            # snapshot after it completes so a revocation, expiry or rebind
            # that raced with that check cannot authenticate this request.
            fresh = self._store.read()
            return self._authenticated_app_context(
                fresh, digest, self._now(), required_capability
            )
        except StateAccessTimeout:
            raise GrantDeadlineExceeded() from None
        except AuthenticationError:
            raise
        except GrantVerificationUnavailable:
            raise
        except Exception:
            raise AuthenticationError() from None

    def revalidate_grant(self, context: GrantAccessContext) -> GrantAccessContext:
        """Recheck a request identity right before returning or sending data."""

        try:
            snapshot = self._store.read()
            self._context_for_current_grant(snapshot, context, self._now())
            try:
                self._store.verify_target(snapshot)
            except TargetIdentityUnavailable:
                # Authorization may still be valid while the global target is
                # temporarily unavailable.  Recheck local revocation/expiry
                # first, then report a distinct unavailable state so callers
                # discard already-assembled content instead of sending it.
                fresh = self._store.read()
                self._context_for_current_grant(fresh, context, self._now())
                raise GrantTargetUnavailable()
            except TargetBindingError:
                raise AuthenticationError() from None
            # The target check can block on a remote backend.  Always compare
            # against a new local snapshot after it returns.  This is the
            # earliest failure signal; StateStore.commit_delivery is the
            # ordered boundary shared with revocation.
            fresh = self._store.read()
            self._context_for_current_grant(fresh, context, self._now())
            return context
        except StateAccessTimeout:
            raise GrantDeadlineExceeded() from None
        except GrantVerificationUnavailable:
            raise
        except AuthenticationError:
            raise
        except ConnectStateError:
            raise AuthenticationError() from None
        except Exception:
            raise AuthenticationError() from None

    def commit_delivery(self, context: GrantAccessContext) -> GrantAccessContext:
        """Atomically order local authorization with the response handoff."""

        def validate(snapshot: StateSnapshot) -> GrantAccessContext:
            return self._context_for_current_grant(snapshot, context, self._now())

        try:
            return self._store.commit_delivery(validate)
        except StateAccessTimeout:
            raise GrantDeadlineExceeded() from None
        except GrantVerificationUnavailable:
            raise
        except AuthenticationError:
            raise
        except Exception:
            raise AuthenticationError() from None

    def owner_trial_context(self, owner_context: Any, grant_id: str) -> GrantAccessContext:
        """Resolve one active grant for a trusted, read-only owner trial."""

        self._require_owner(owner_context, "bootstrap.trial")
        if type(grant_id) is not str or not grant_id or len(grant_id) > 128:
            raise GrantFailure("grant_not_found", 404)
        try:
            snapshot = self._store.read()
            now = self._now()
            grant = snapshot.grants.get(grant_id)
            if not isinstance(grant, Mapping):
                raise GrantFailure("grant_not_found", 404)
            self._grant_record_valid(grant, grant_id)
            if not self._grant_is_active(grant, snapshot, now):
                raise GrantFailure("grant_inactive", 409)
            self._store.verify_target(snapshot)
            fresh = self._store.read()
            fresh_grant = fresh.grants.get(grant_id)
            if not isinstance(fresh_grant, Mapping):
                raise GrantFailure("grant_inactive", 409)
            self._grant_record_valid(fresh_grant, grant_id)
            if not self._grant_is_active(fresh_grant, fresh, self._now()):
                raise GrantFailure("grant_inactive", 409)
            return self._context_from_grant(fresh_grant)
        except GrantFailure:
            raise
        except TargetIdentityUnavailable:
            raise GrantFailure("target_unavailable", 503) from None
        except TargetBindingError:
            raise GrantFailure("grant_inactive", 409) from None
        except Exception:
            raise GrantFailure("grant_inactive", 409) from None

    def record_read_event(
        self,
        grant_id: Optional[str],
        event_name: str,
        result: str,
        latency_bucket: str = EVENT_LATENCY_UNKNOWN,
    ) -> None:
        """Append one minimal read event without bodies, queries or paths."""

        if event_name not in READ_EVENT_NAMES or result not in READ_EVENT_RESULTS:
            raise GrantFailure("invalid_request", 400)
        if latency_bucket not in READ_LATENCY_BUCKETS:
            raise GrantFailure("invalid_request", 400)
        if grant_id is not None and (type(grant_id) is not str or not grant_id or len(grant_id) > 128):
            raise GrantFailure("invalid_request", 400)

        def change(state: Dict[str, Any], _epoch: int, now: datetime) -> None:
            self._append_event(state, event_name, grant_id, _format_time(now), result, latency_bucket)

        self._mutate(change)

    def owner_preview_active(
        self,
        owner_context: Any,
        grant_id: str,
        *,
        expected_epoch: Optional[int] = None,
    ) -> Dict[str, Any]:
        self._require_owner(owner_context, "grant.preview")
        if type(grant_id) is not str or not grant_id or len(grant_id) > 128:
            raise GrantFailure("grant_not_found", 404)
        if expected_epoch is not None and (
            type(expected_epoch) is not int or isinstance(expected_epoch, bool) or expected_epoch < 1
        ):
            raise GrantFailure("invalid_request", 400)
        snapshot = self._store.read()
        now = self._now()
        grant = snapshot.grants.get(grant_id)
        if not isinstance(grant, Mapping):
            raise GrantFailure("grant_not_found", 404)
        self._grant_record_valid(grant, grant_id)
        epoch = _require_exact_int(grant.get("epoch"))
        if expected_epoch is not None and expected_epoch != epoch:
            raise GrantFailure("state_conflict", 409)
        expires_at = _require_time(grant.get("expires_at"))
        reasons: List[str] = []
        if grant.get("revoked_at") is not None:
            reasons.append("revoked")
        elif now >= expires_at:
            reasons.append("expired")
        else:
            device_id = _require_str(grant.get("device_id"), 128)
            device = snapshot.devices.get(device_id)
            if device is None or device.revoked_at is not None:
                reasons.append("revoked")
            elif now >= device.expires_at:
                reasons.append("expired")
            if (
                grant.get("installation_id") != snapshot.installation.installation_id
                or grant.get("target_id") != snapshot.target.target_id
                or grant.get("binding_version") != snapshot.target.binding_version
                or snapshot.target_invalidated
            ):
                reasons.append("target_changed")
        base = {
            "grant_id": grant_id,
            "epoch": epoch,
            "expires_at": _format_time(expires_at),
            "allowed_item_ids": list(grant.get("allowed_item_ids") or ()),
            "items": [],
            "reasons": reasons,
            "status": "invalid" if reasons else "active",
        }
        if reasons:
            return base
        try:
            self._store.verify_target(snapshot)
        except TargetIdentityUnavailable:
            raise GrantFailure("target_unavailable", 503) from None
        except TargetBindingError:
            base["status"] = "invalid"
            base["reasons"] = ["target_changed"]
            return base
        manifest = self._load_manifest(
            owner_context,
            target_id=snapshot.target.target_id,
            binding_version=snapshot.target.binding_version,
            request_id=None,
        )
        if (
            manifest.manifest_id != grant.get("manifest_id")
            or manifest.version != grant.get("manifest_version")
        ):
            base["status"] = "review_required"
            base["reasons"] = ["manifest_changed"]
            return base
        mapping = {entry.item_id: entry for entry in manifest.entries}
        items = []
        for item_id in grant.get("allowed_item_ids") or ():
            entry = mapping.get(item_id)
            if entry is None:
                reasons.append("item_removed")
                continue
            items.append({"item_id": entry.item_id, "key": entry.key, "text": entry.text, "revision": entry.revision})
        base["items"] = items
        if reasons:
            base["status"] = "invalid"
            base["reasons"] = reasons
        return base

    def _invalidate_device_children(
        self,
        state: MutableMapping[str, Any],
        device_id: str,
        revoked_at_text: str,
        new_version: int,
        now: datetime,
    ) -> Tuple[int, int]:
        revoked_grants = 0
        invalidated_requests = 0
        for grant_id, grant in list(self._all_grant_records(state["grants"])):
            if grant.get("device_id") == device_id and grant.get("revoked_at") is None:
                grant["revoked_at"] = revoked_at_text
                grant["revoked_reason"] = "device_revoked"
                grant["revocation_version"] = new_version
                grant["epoch"] = new_version
                revoked_grants += 1
                self._append_event(state, "grant.revoked", grant_id, revoked_at_text, "device_revoked")
        for _request_id, record in list(self._grant_records(state["requests"])):
            if (
                record.get("device_id") == device_id
                and _validate_request_status(record.get("status")) in _ACTIVE_REQUEST_STATUSES
            ):
                record["status"] = "expired"
                record["expired_at"] = revoked_at_text
                record["cancel_reason"] = "device_revoked"
                record["updated_epoch"] = new_version
                invalidated_requests += 1
                self._append_event(state, "grant.request_invalidated", None, revoked_at_text, "device_revoked")
        return revoked_grants, invalidated_requests

    def _invalidate_app_children(
        self,
        state: MutableMapping[str, Any],
        device_id: str,
        app_instance_id: str,
        revoked_at_text: str,
        new_version: int,
        now: datetime,
    ) -> Tuple[int, int]:
        revoked_grants = 0
        invalidated_requests = 0
        for grant_id, grant in list(self._all_grant_records(state["grants"])):
            if (
                grant.get("device_id") == device_id
                and grant.get("app_instance_id") == app_instance_id
                and grant.get("revoked_at") is None
            ):
                grant["revoked_at"] = revoked_at_text
                grant["revoked_reason"] = "app_revoked"
                grant["revocation_version"] = new_version
                grant["epoch"] = new_version
                revoked_grants += 1
                self._append_event(state, "grant.revoked", grant_id, revoked_at_text, "app_revoked")
        for _request_id, record in list(self._grant_records(state["requests"])):
            if (
                record.get("device_id") == device_id
                and record.get("app_instance_id") == app_instance_id
                and _validate_request_status(record.get("status")) in _ACTIVE_REQUEST_STATUSES
            ):
                record["status"] = "cancelled"
                record["cancelled_at"] = revoked_at_text
                record["cancel_reason"] = "app_revoked"
                record["updated_epoch"] = new_version
                invalidated_requests += 1
                self._append_event(state, "grant.request_invalidated", None, revoked_at_text, "app_revoked")
        return revoked_grants, invalidated_requests

    @staticmethod
    def _owner_operations(requests: Mapping[str, Any]) -> Dict[str, Any]:
        raw = requests.get(OWNER_OPERATIONS_KEY)
        if raw is None:
            return {}
        if not isinstance(raw, Mapping):
            raise StateCorrupt()
        return raw  # type: ignore[return-value]

    @staticmethod
    def _store_owner_operation(
        state: MutableMapping[str, Any],
        request_id: str,
        object_type: str,
        object_id: str,
        result: Dict[str, Any],
    ) -> None:
        operations = state["requests"].get(OWNER_OPERATIONS_KEY)
        if operations is None:
            operations = {}
            state["requests"][OWNER_OPERATIONS_KEY] = operations
        if type(operations) is not dict:
            raise StateCorrupt()
        operations[request_id] = {
            "object_type": object_type,
            "object_id": object_id,
            "result": dict(result),
        }

    def owner_revoke(
        self,
        owner_context: Any,
        object_type: str,
        object_id: str,
        *,
        epoch: int,
        request_id: str,
    ) -> Dict[str, Any]:
        self._require_owner(owner_context, "access.revoke")
        if object_type not in ("grant", "device"):
            raise GrantFailure("invalid_request", 400)
        object_id = _validate_identifier_text(object_id, 256)
        request_id = _validate_op_id(request_id)
        if type(epoch) is not int or isinstance(epoch, bool) or epoch < 1:
            raise GrantFailure("invalid_request", 400)
        snapshot = self._store.read()
        existing_ops = self._owner_operations(snapshot.requests)
        existing = existing_ops.get(request_id)
        if existing is not None:
            if (
                not isinstance(existing, Mapping)
                or existing.get("object_type") != object_type
                or existing.get("object_id") != object_id
                or not isinstance(existing.get("result"), Mapping)
            ):
                raise GrantFailure("state_conflict", 409)
            return dict(existing["result"])
        if object_type == "grant" and not isinstance(snapshot.grants.get(object_id), Mapping):
            raise GrantFailure("grant_not_found", 404)
        if object_type == "device" and object_id not in snapshot.devices:
            raise GrantFailure("device_not_found", 404)
        if snapshot.epoch != epoch:
            raise GrantFailure("state_conflict", 409)

        if object_type == "device":
            device_was_revoked = snapshot.devices[object_id].revoked_at is not None
            captured: Dict[str, Any] = {}

            def capture(state: MutableMapping[str, Any], device_id: str, revoked_at: str, new_version: int) -> None:
                now = _parse_time(revoked_at)
                grants_count, requests_count = self._invalidate_device_children(
                    state, device_id, revoked_at, new_version, now
                )
                result = {
                    "object_type": "device",
                    "object_id": device_id,
                    "epoch": new_version,
                    "revoked_at": revoked_at,
                    "invalidated_grant_count": grants_count,
                    "invalidated_request_count": requests_count,
                }
                self._store_owner_operation(state, request_id, "device", device_id, result)
                self._append_event(state, "device.revoked", None, revoked_at, "revoked")
                captured["result"] = result

            try:
                self._store.revoke_device(epoch, object_id, invalidator=capture, now=self._now())
            except StateConflict:
                raise GrantFailure("state_conflict", 409) from None
            except DeviceNotFound:
                raise GrantFailure("device_not_found", 404) from None
            if "result" in captured:
                return captured["result"]
            if not device_was_revoked:
                # Another writer revoked the device between our snapshot and
                # the store lock.  Only the same idempotent command may return
                # a result; otherwise this is a concurrent modification.
                latest = self._store.read()
                existing = self._owner_operations(latest.requests).get(request_id)
                if (
                    isinstance(existing, Mapping)
                    and existing.get("object_type") == "device"
                    and existing.get("object_id") == object_id
                    and isinstance(existing.get("result"), Mapping)
                ):
                    return dict(existing["result"])
                raise GrantFailure("state_conflict", 409)
            # Already revoked: persist the idempotent operation record in a
            # fresh transaction without recounting or re-stamping the device.
            def record_already_revoked(state: Dict[str, Any], _epoch: int, now: datetime) -> Dict[str, Any]:
                raw = state["devices"].get(object_id)
                if raw is None:
                    raise GrantFailure("device_not_found", 404)
                now_text = _format_time(now)
                grants_count, requests_count = self._invalidate_device_children(
                    state, object_id, now_text, _epoch + 1, now
                )
                result = {
                    "object_type": "device",
                    "object_id": object_id,
                    "epoch": _epoch + 1,
                    "revoked_at": raw["revoked_at"],
                    "invalidated_grant_count": grants_count,
                    "invalidated_request_count": requests_count,
                }
                self._store_owner_operation(state, request_id, "device", object_id, result)
                return result

            return self._mutate(record_already_revoked)

        def change(state: Dict[str, Any], current_epoch: int, now: datetime) -> Dict[str, Any]:
            operations = self._owner_operations(state["requests"])
            cached = operations.get(request_id)
            if cached is not None:
                if (
                    not isinstance(cached, Mapping)
                    or cached.get("object_type") != "grant"
                    or cached.get("object_id") != object_id
                    or not isinstance(cached.get("result"), Mapping)
                ):
                    raise GrantFailure("state_conflict", 409)
                return dict(cached["result"])
            if current_epoch != epoch:
                raise GrantFailure("state_conflict", 409)
            grant = state["grants"].get(object_id)
            if not isinstance(grant, Mapping):
                raise GrantFailure("grant_not_found", 404)
            self._grant_record_valid(grant, object_id)
            device_id = _require_str(grant.get("device_id"), 128)
            app_instance_id = _require_str(grant.get("app_instance_id"), 128)
            new_epoch = current_epoch + 1
            now_text = _format_time(now)
            grants_count, requests_count = self._invalidate_app_children(
                state, device_id, app_instance_id, now_text, new_epoch, now
            )
            result = {
                "object_type": "grant",
                "object_id": object_id,
                "epoch": new_epoch,
                "revoked_at": now_text,
                "invalidated_grant_count": grants_count,
                "invalidated_request_count": requests_count,
            }
            self._store_owner_operation(state, request_id, "grant", object_id, result)
            return result

        try:
            return self._mutate(change)
        except StateConflict:
            raise GrantFailure("state_conflict", 409) from None

    def owner_events(
        self,
        owner_context: Any,
        *,
        cursor: Optional[str] = None,
        limit: int = 50,
    ) -> Dict[str, Any]:
        self._require_owner(owner_context, "events.read")
        if type(limit) is not int or isinstance(limit, bool) or not 1 <= limit <= 200:
            raise GrantFailure("invalid_request", 400)
        if cursor is not None and (type(cursor) is not str or not cursor or len(cursor) > 128):
            raise GrantFailure("invalid_request", 400)
        snapshot = self._store.read()
        raw = snapshot.requests.get(CONNECT_EVENTS_KEY, [])
        if type(raw) not in (list, tuple):
            raise StateCorrupt()
        events: List[Dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, Mapping) or set(item) != set(CONNECT_EVENT_FIELDS):
                raise StateCorrupt()
            if any(type(item.get(key)) is not str for key in ("event_id", "event", "time", "result", "latency_bucket")):
                raise StateCorrupt()
            if item.get("grant_id") is not None and type(item.get("grant_id")) is not str:
                raise StateCorrupt()
            events.append({key: item.get(key) for key in CONNECT_EVENT_FIELDS})
        start = 0
        if cursor is not None:
            indexes = [index for index, item in enumerate(events) if item["event_id"] == cursor]
            if not indexes:
                raise GrantFailure("invalid_request", 400)
            start = indexes[-1] + 1
        page = events[start:start + limit]
        more = start + limit < len(events)
        return {"events": page, "next_cursor": page[-1]["event_id"] if more and page else None}

    def summarize_device_applications(
        self,
        snapshot: StateSnapshot,
        device_id: str,
        now: datetime,
    ) -> List[Dict[str, Any]]:
        """Return owner-safe application summaries for one device."""

        safe_grants: Dict[str, Dict[str, Any]] = {}
        for grant_id, grant in self._all_grant_records(snapshot.grants):
            self._grant_record_valid(grant, grant_id)
            if grant.get("device_id") != device_id:
                continue
            active = self._grant_is_active(grant, snapshot, now)
            if grant.get("revoked_at") is not None:
                status = "revoked"
            elif now >= _require_time(grant.get("expires_at")):
                status = "expired"
            elif active:
                status = "active"
            elif (
                grant.get("target_id") != snapshot.target.target_id
                or grant.get("binding_version") != snapshot.target.binding_version
                or snapshot.target_invalidated
            ):
                status = "target_changed"
            else:
                status = "inactive"
            record = {
                "grant_id": grant_id,
                "app_instance_id": grant["app_instance_id"],
                "app_label": grant["app_label"],
                "status": status,
                "expires_at": grant["expires_at"],
                "revoked_at": grant.get("revoked_at"),
                "revocation_reason": grant.get("revoked_reason"),
                "capabilities": list(grant.get("capabilities") or ()),
                "manifest_id": grant.get("manifest_id"),
                "manifest_version": grant.get("manifest_version"),
                "allowed_item_count": len(grant.get("allowed_item_ids") or ()),
                "verified_count": 0,
                "last_agent_read_at": None,
            }
            previous = safe_grants.get(record["app_instance_id"])
            if previous is None or (record["status"] == "active" and previous["status"] != "active"):
                safe_grants[record["app_instance_id"]] = record
            elif previous["status"] == record["status"] and record["expires_at"] > previous["expires_at"]:
                safe_grants[record["app_instance_id"]] = record

        requested_device = snapshot.devices.get(device_id)
        device_active = (
            requested_device is not None
            and requested_device.revoked_at is None
            and now < requested_device.expires_at
        )
        for _request_id, raw in self._grant_records(snapshot.requests):
            if raw.get("device_id") != device_id:
                continue
            status = _validate_request_status(raw.get("status"))
            if status not in _ACTIVE_REQUEST_STATUSES:
                continue
            if not device_active:
                continue
            if now >= _require_time(raw.get("expires_at")):
                continue
            if status == "approved":
                grant_expires_raw = raw.get("grant_expires_at")
                if grant_expires_raw is None or now >= _require_time(grant_expires_raw):
                    continue
            app_instance_id = _require_str(raw.get("app_instance_id"), 128)
            existing = safe_grants.get(app_instance_id)
            if existing is not None and existing["status"] == "active":
                continue
            expires_raw = raw.get("grant_expires_at") if status == "approved" else raw.get("expires_at")
            if type(expires_raw) is not str:
                raise StateCorrupt()
            safe_grants[app_instance_id] = {
                "grant_id": raw.get("grant_id"),
                "app_instance_id": app_instance_id,
                "app_label": _require_str(raw.get("app_label"), 64),
                "status": status,
                "expires_at": expires_raw,
                "revoked_at": None,
                "revocation_reason": None,
                "capabilities": list(raw.get("capabilities") or ()),
                "manifest_id": raw.get("manifest_id"),
                "manifest_version": raw.get("manifest_version"),
                "allowed_item_count": len(raw.get("allowed_item_ids") or ()),
                "verified_count": 0,
                "last_agent_read_at": None,
            }
        return sorted(safe_grants.values(), key=lambda row: (row["app_label"].casefold(), row["app_instance_id"]))

    def count_active_grants(self, snapshot: StateSnapshot, device_id: str, now: datetime) -> int:
        count = 0
        for grant_id, grant in self._all_grant_records(snapshot.grants):
            self._grant_record_valid(grant, grant_id)
            if grant.get("device_id") == device_id and self._grant_is_active(grant, snapshot, now):
                count += 1
        return count
