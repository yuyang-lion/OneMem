"""Short-code device pairing over the private T01 state store.

There is no HTTP server integration here.  The trusted owner plane is an
explicit Python interface with an injected authorizer; no authorizer means
every owner action is denied.  Public clients only reach the four control
routes through :mod:`onemem_connect.control`.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import math
import re
import secrets
from typing import Any, Callable, Dict, Iterator, Mapping, Optional, Tuple
import unicodedata

from .state import (
    ConnectStateError,
    DeviceRecord,
    StateConflict,
    StateCorrupt,
    StateStore,
    TargetBindingError,
    TargetIdentity,
    TargetIdentityUnavailable,
    normalize_utc,
)


PAIRING_PROTOCOL_VERSION = "v1"
PAIRING_CONNECTION_METHODS = ("https-direct",)
PAIRING_TTL_SECONDS = 600
PAIRING_INTERVAL_SECONDS = 5
PAIRING_CREATE_LIMIT = 6
PAIRING_POLL_SOURCE_LIMIT = 20
PAIRING_LOOKUP_LIMIT = 10
PAIRING_RATE_WINDOW_SECONDS = 60

_PAIRING_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_RATE_META_KEY = "_pairing_rate_limits"
_REQUEST_ID_RE = re.compile(r"^req_[A-Za-z0-9_-]{16,100}$")
_ACTIVE_STATUSES = frozenset({"pending", "approved"})
_TERMINAL_STATUSES = frozenset({"denied", "consumed", "cancelled", "expired"})
_MAX_TRANSACTION_ATTEMPTS = 8


class PairingFailure(ConnectStateError):
    """A safe control-plane failure with status, code and optional retry hint."""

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


class OwnerAuthorizationError(ConnectStateError):
    code = "owner_forbidden"
    default_message = "trusted owner authorization is required"


@dataclass(frozen=True)
class PairingOperation:
    status: int
    body: Dict[str, Any]
    retry_after: Optional[int] = None


@dataclass(frozen=True)
class OwnerPairingView:
    """Safe owner preview; ``epoch`` is this request's revision, not the global store epoch."""

    request_id: str
    installation_id: str
    target_id: str
    binding_version: int
    device_label: str
    status: str
    created_at: datetime
    expires_at: datetime
    epoch: int


@dataclass(frozen=True)
class _CommittedFailure:
    error: PairingFailure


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


def _validate_source(source: Any) -> str:
    if type(source) is not str or not source or len(source) > 512 or not source.strip():
        raise PairingFailure("invalid_request", 400)
    for char in source:
        if ord(char) < 32 or ord(char) == 127:
            raise PairingFailure("invalid_request", 400)
    return source


def _validate_request_id(value: Any) -> str:
    if type(value) is not str or not _REQUEST_ID_RE.fullmatch(value):
        raise PairingFailure("invalid_request", 400)
    return value


def _validate_installation_id(value: Any) -> str:
    if type(value) is not str or not value or len(value) > 256:
        raise PairingFailure("invalid_installation_id", 400)
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise PairingFailure("invalid_installation_id", 400)
    return value


def _validate_label(value: Any) -> str:
    if type(value) is not str or not value or len(value) > 64:
        raise PairingFailure("invalid_device_label", 400)
    for char in value:
        if char in "\u2028\u2029" or unicodedata.category(char) in ("Cc", "Cs"):
            raise PairingFailure("invalid_device_label", 400)
    return value


def _normalize_user_code(value: Any) -> str:
    if type(value) is not str or len(value) > 32:
        raise PairingFailure("invalid_user_code", 400)
    raw = value.strip().upper()
    if len(raw) == 9 and raw[4] == "-":
        raw = raw[:4] + raw[5:]
    if len(raw) != 8 or any(char not in _PAIRING_ALPHABET for char in raw):
        raise PairingFailure("invalid_user_code", 400)
    return raw


def _format_user_code(raw: str) -> str:
    return raw[:4] + "-" + raw[4:]


class PairingService:
    """Short-code pairing, owner decisions, one-time exchange and rate limits."""

    def __init__(
        self,
        store: StateStore,
        *,
        pairing_key: bytes,
        owner_authorizer: Optional[Callable[[Any, str], bool]] = None,
        clock: Optional[Callable[[], datetime]] = None,
    ) -> None:
        if not isinstance(pairing_key, (bytes, bytearray)) or len(pairing_key) < 32:
            raise ValueError("pairing key must contain at least 32 bytes")
        master = bytes(pairing_key)
        self._store = store
        self._owner_authorizer = owner_authorizer
        self._clock = clock or store.now
        self._short_code_key = hmac.new(master, b"onemem-pairing-short-code-key-v1", hashlib.sha256).digest()
        self._device_code_key = hmac.new(master, b"onemem-pairing-device-code-key-v1", hashlib.sha256).digest()
        self._source_key = hmac.new(master, b"onemem-pairing-source-key-v1", hashlib.sha256).digest()

    def _now(self) -> datetime:
        return normalize_utc(self._clock())

    def _short_digest(self, raw: str) -> str:
        value = hmac.new(
            self._short_code_key,
            b"short-code-v1\x00" + raw.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return "hmac-sha256-v1:" + value

    def _device_digest(self, raw: str) -> str:
        value = hmac.new(
            self._device_code_key,
            b"device-code-v1\x00" + raw.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return "hmac-sha256-v1:" + value

    def _source_digest(self, source: str) -> str:
        return hmac.new(
            self._source_key,
            b"source-v1\x00" + source.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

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
    def _pairing_records(requests: Mapping[str, Any]) -> Iterator[Tuple[str, Mapping[str, Any]]]:
        for request_id, record in requests.items():
            if type(request_id) is str and isinstance(record, Mapping) and record.get("kind") == "pairing":
                yield request_id, record

    @staticmethod
    def _status(record: Mapping[str, Any]) -> str:
        status = record.get("status")
        if type(status) is not str or (status not in _ACTIVE_STATUSES and status not in _TERMINAL_STATUSES):
            raise StateCorrupt()
        return status

    @staticmethod
    def _view(request_id: str, record: Mapping[str, Any]) -> OwnerPairingView:
        if record.get("request_id") != request_id:
            raise StateCorrupt()
        try:
            epoch = record["updated_epoch"]
            if type(epoch) is not int or epoch < 1:
                raise ValueError
            return OwnerPairingView(
                request_id=request_id,
                installation_id=record["installation_id"],
                target_id=record["target_id"],
                binding_version=record["binding_version"],
                device_label=record["device_label"],
                status=PairingService._status(record),
                created_at=_parse_time(record["created_at"]),
                expires_at=_parse_time(record["expires_at"]),
                epoch=epoch,
            )
        except (KeyError, TypeError, ValueError):
            raise StateCorrupt() from None

    def _expire_pairings(self, state: Dict[str, Any], now: datetime, new_epoch: int) -> None:
        now_text = _format_time(now)
        for _request_id, record in self._pairing_records(state["requests"]):
            if self._status(record) in _ACTIVE_STATUSES and now >= _parse_time(record.get("expires_at")):
                record["status"] = "expired"
                record["expired_at"] = now_text
                record["updated_epoch"] = new_epoch

    @staticmethod
    def _take_rate_slot(
        requests: Dict[str, Any],
        bucket: str,
        now: datetime,
        limit: int,
        window: timedelta,
        request_id: Optional[str] = None,
    ) -> None:
        metadata = requests.setdefault(_RATE_META_KEY, {"buckets": {}})
        if type(metadata) is not dict or type(metadata.get("buckets")) is not dict:
            raise StateCorrupt()
        buckets = metadata["buckets"]
        raw_times = buckets.get(bucket, [])
        if type(raw_times) is not list:
            raise StateCorrupt()
        kept = []
        for raw in raw_times:
            moment = _parse_time(raw)
            if now - moment < window:
                kept.append(moment)
        if len(kept) >= limit:
            earliest = min(kept)
            retry = max(1, math.ceil((earliest + window - now).total_seconds()))
            raise PairingFailure("rate_limited", 429, request_id, retry_after=retry)
        kept.append(now)
        kept.sort()
        buckets[bucket] = [_format_time(moment) for moment in kept]

    def _capture_target_identity(self, request_id: Optional[str]) -> TargetIdentity:
        try:
            return self._store.capture_target_identity()
        except TargetIdentityUnavailable:
            raise PairingFailure("target_unavailable", 503, request_id) from None
        except TargetBindingError:
            raise PairingFailure("target_mismatch", 409, request_id) from None

    def _verify_resolved_target(
        self,
        state: Mapping[str, Any],
        identity: Optional[TargetIdentity],
        request_id: Optional[str],
    ) -> None:
        if identity is None:
            raise PairingFailure("target_unavailable", 503, request_id)
        try:
            self._store.verify_resolved_target_state(state, identity)
        except TargetIdentityUnavailable:
            raise PairingFailure("target_unavailable", 503, request_id) from None
        except TargetBindingError:
            raise PairingFailure("target_mismatch", 409, request_id) from None

    @staticmethod
    def _verify_record_binding(record: Mapping[str, Any], state: Mapping[str, Any], request_id: str) -> None:
        target = state["target"]
        if (
            record.get("installation_id") != state["installation"]["installation_id"]
            or record.get("target_id") != target["target_id"]
            or record.get("binding_version") != target["binding_version"]
        ):
            raise PairingFailure("target_mismatch", 409, request_id)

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
                # Target lookup may be a slow remote call.  Resolve it before
                # taking the state write lock and compare the immutable result
                # with the transaction candidate inside the lock.
                identity = self._capture_target_identity(target_request_id)

            def apply(candidate: Dict[str, Any]) -> Any:
                if identity is not None:
                    self._verify_resolved_target(candidate, identity, target_request_id)
                return change(candidate, epoch, self._now())

            try:
                result = self._store.mutate(epoch, apply)
            except _ReturnWithoutWrite as stopped:
                return stopped.value
            except StateConflict:
                continue
            value = result.value
            if isinstance(value, _CommittedFailure):
                raise value.error
            return value
        raise PairingFailure("state_conflict", 409)

    def host_info(self) -> Dict[str, Any]:
        snapshot = self._store.read()
        return {
            "installation_id": snapshot.installation.installation_id,
            "protocol_version": PAIRING_PROTOCOL_VERSION,
            "connection_methods": list(PAIRING_CONNECTION_METHODS),
        }

    def _new_user_code(self, requests: Mapping[str, Any], now: datetime) -> Tuple[str, str]:
        active_digests = []
        for _request_id, record in self._pairing_records(requests):
            # Do not reuse a recently displayed code even after a resend or
            # terminal transition; codes become reusable only after expiry.
            if now < _parse_time(record.get("expires_at")):
                digest = record.get("user_code_digest")
                if type(digest) is not str:
                    raise StateCorrupt()
                active_digests.append(digest)
        for _attempt in range(128):
            raw = "".join(secrets.choice(_PAIRING_ALPHABET) for _ in range(8))
            digest = self._short_digest(raw)
            if not any(hmac.compare_digest(digest, existing) for existing in active_digests):
                return raw, digest
        raise PairingFailure("code_generation_failed", 503)

    @staticmethod
    def _new_request_id(requests: Mapping[str, Any]) -> str:
        for _attempt in range(16):
            candidate = "req_" + secrets.token_urlsafe(18)
            if candidate not in requests:
                return candidate
        raise PairingFailure("code_generation_failed", 503)

    def create_pairing(
        self,
        device_label: str,
        installation_id: str,
        source: str,
        *,
        rate_source: Optional[str] = None,
    ) -> PairingOperation:
        label = _validate_label(device_label)
        supplied_target = _validate_installation_id(installation_id)
        source_digest = self._source_digest(_validate_source(source))
        rate_digest = self._source_digest(
            _validate_source(source if rate_source is None else rate_source)
        )

        def change(state: Dict[str, Any], epoch: int, now: datetime) -> PairingOperation:
            if not hmac.compare_digest(supplied_target, state["installation"]["installation_id"]):
                raise PairingFailure("target_mismatch", 409)
            requests = state["requests"]
            self._take_rate_slot(
                requests,
                "create:" + rate_digest,
                now,
                PAIRING_CREATE_LIMIT,
                timedelta(seconds=PAIRING_RATE_WINDOW_SECONDS),
            )
            new_epoch = epoch + 1
            now_text = _format_time(now)
            self._expire_pairings(state, now, new_epoch)
            for _old_id, record in self._pairing_records(requests):
                if self._status(record) in _ACTIVE_STATUSES and hmac.compare_digest(
                    record.get("source_digest", ""), source_digest
                ):
                    record["status"] = "cancelled"
                    record["cancelled_at"] = now_text
                    record["cancel_reason"] = "superseded"
                    record["updated_epoch"] = new_epoch
            raw_user_code, user_code_digest = self._new_user_code(requests, now)
            user_code = _format_user_code(raw_user_code)
            device_code = "pdc_" + secrets.token_urlsafe(32)
            request_id = self._new_request_id(requests)
            expires_at = now + timedelta(seconds=PAIRING_TTL_SECONDS)
            target = state["target"]
            record = {
                "request_id": request_id,
                "kind": "pairing",
                "installation_id": state["installation"]["installation_id"],
                "target_id": target["target_id"],
                "binding_version": target["binding_version"],
                "device_label": label,
                "source_digest": source_digest,
                "rate_source_digest": rate_digest,
                "user_code_digest": user_code_digest,
                "device_code_digest": self._device_digest(device_code),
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
                "device_id": None,
                "last_polled_at": None,
                "created_epoch": new_epoch,
                "updated_epoch": new_epoch,
            }
            requests[request_id] = record
            return PairingOperation(
                status=201,
                body={
                    "request_id": request_id,
                    "user_code": user_code,
                    "device_code": device_code,
                    "expires_at": _format_time(expires_at),
                    "interval": PAIRING_INTERVAL_SECONDS,
                },
            )

        return self._mutate(
            change,
            target_requirement=lambda snapshot: hmac.compare_digest(
                supplied_target, snapshot.installation.installation_id
            ),
        )

    @staticmethod
    def _authorize_device(record: Optional[Mapping[str, Any]], digest: str, source_digest: str) -> bool:
        if record is None:
            return False
        stored_digest = record.get("device_code_digest")
        stored_source = record.get("source_digest")
        stored_rate_source = record.get("rate_source_digest", stored_source)
        if type(stored_digest) is not str or type(stored_source) is not str:
            return False
        if type(stored_rate_source) is not str:
            return False
        code_ok = hmac.compare_digest(stored_digest, digest)
        source_ok = hmac.compare_digest(stored_rate_source, source_digest)
        return code_ok and source_ok

    def exchange_pairing(
        self,
        request_id: str,
        device_code: str,
        source: str,
        *,
        rate_source: Optional[str] = None,
    ) -> PairingOperation:
        request_id = _validate_request_id(request_id)
        source_digest = self._source_digest(
            _validate_source(source if rate_source is None else rate_source)
        )
        candidate_code = device_code if type(device_code) is str and len(device_code) <= 4096 else ""
        supplied_digest = self._device_digest(candidate_code)

        def change(state: Dict[str, Any], epoch: int, now: datetime) -> PairingOperation:
            requests = state["requests"]
            raw_record = requests.get(request_id)
            record = raw_record if type(raw_record) is dict and raw_record.get("kind") == "pairing" else None
            if not self._authorize_device(record, supplied_digest, source_digest):
                raise PairingFailure("invalid_device_code", 401, request_id)
            assert record is not None
            status = self._status(record)
            expires_at = _parse_time(record.get("expires_at"))
            new_epoch = epoch + 1
            if status in _ACTIVE_STATUSES and now >= expires_at:
                record["status"] = "expired"
                record["expired_at"] = _format_time(now)
                record["updated_epoch"] = new_epoch
                return _CommittedFailure(PairingFailure("pairing_expired", 410, request_id))
            if status == "denied":
                raise PairingFailure("pairing_denied", 403, request_id)
            if status == "expired":
                raise PairingFailure("pairing_expired", 410, request_id)
            if status == "cancelled":
                raise PairingFailure("pairing_cancelled", 410, request_id)
            if status == "consumed":
                raise PairingFailure("pairing_consumed", 410, request_id)
            self._verify_record_binding(record, state, request_id)
            self._take_rate_slot(
                requests,
                "poll:" + source_digest,
                now,
                PAIRING_POLL_SOURCE_LIMIT,
                timedelta(seconds=PAIRING_RATE_WINDOW_SECONDS),
                request_id=request_id,
            )
            last_polled_raw = record.get("last_polled_at")
            if last_polled_raw is not None:
                next_allowed = _parse_time(last_polled_raw) + timedelta(seconds=PAIRING_INTERVAL_SECONDS)
                if now < next_allowed:
                    retry = max(1, math.ceil((next_allowed - now).total_seconds()))
                    raise PairingFailure("rate_limited", 429, request_id, retry_after=retry)
            record["last_polled_at"] = _format_time(now)
            if status == "pending":
                return PairingOperation(202, {"request_id": request_id, "status": "pending"})
            label = _validate_label(record.get("device_label"))
            token = "mmcp_" + secrets.token_urlsafe(32)
            device = self._store.add_device_to_state(state, label=label, token=token, now=now)
            record["status"] = "consumed"
            record["consumed_at"] = _format_time(now)
            record["device_id"] = device.device_id
            record["updated_epoch"] = new_epoch
            return PairingOperation(200, {"device_id": device.device_id, "device_token": token})

        def needs_target(snapshot: Any) -> bool:
            record = snapshot.requests.get(request_id)
            if not isinstance(record, Mapping) or record.get("kind") != "pairing":
                return False
            if not self._authorize_device(record, supplied_digest, source_digest):
                return False
            status = self._status(record)
            return status in _ACTIVE_STATUSES and self._now() < _parse_time(record.get("expires_at"))

        return self._mutate(
            change,
            target_requirement=needs_target,
            target_request_id=request_id,
        )

    def cancel_pairing(
        self,
        request_id: str,
        device_code: str,
        source: str,
        *,
        rate_source: Optional[str] = None,
    ) -> PairingOperation:
        request_id = _validate_request_id(request_id)
        source_digest = self._source_digest(
            _validate_source(source if rate_source is None else rate_source)
        )
        candidate_code = device_code if type(device_code) is str and len(device_code) <= 4096 else ""
        supplied_digest = self._device_digest(candidate_code)

        def change(state: Dict[str, Any], epoch: int, now: datetime) -> PairingOperation:
            raw_record = state["requests"].get(request_id)
            record = raw_record if type(raw_record) is dict and raw_record.get("kind") == "pairing" else None
            if not self._authorize_device(record, supplied_digest, source_digest):
                raise PairingFailure("invalid_device_code", 401, request_id)
            assert record is not None
            status = self._status(record)
            new_epoch = epoch + 1
            if status in _ACTIVE_STATUSES and now >= _parse_time(record.get("expires_at")):
                record["status"] = "expired"
                record["expired_at"] = _format_time(now)
                record["updated_epoch"] = new_epoch
                return _CommittedFailure(PairingFailure("pairing_expired", 410, request_id))
            if status == "cancelled":
                raise _ReturnWithoutWrite(PairingOperation(204, {}))
            if status in ("pending", "approved"):
                record["status"] = "cancelled"
                record["cancelled_at"] = _format_time(now)
                record["cancel_reason"] = "client"
                record["updated_epoch"] = new_epoch
                return PairingOperation(204, {})
            if status == "consumed":
                raise PairingFailure("pairing_consumed", 410, request_id)
            if status == "denied":
                raise PairingFailure("pairing_denied", 403, request_id)
            raise PairingFailure("pairing_expired", 410, request_id)

        return self._mutate(change)

    def owner_pending(self, owner_context: Any) -> Tuple[OwnerPairingView, ...]:
        self._require_owner(owner_context, "pairing.pending")
        snapshot = self._store.read()
        now = self._now()
        views = []
        for request_id, record in self._pairing_records(snapshot.requests):
            status = self._status(record)
            if status in _ACTIVE_STATUSES and now < _parse_time(record.get("expires_at")):
                views.append(self._view(request_id, record))
        views.sort(key=lambda item: (item.created_at, item.request_id))
        return tuple(views)

    def owner_lookup(
        self,
        owner_context: Any,
        user_code: str,
        *,
        source: str = "local-owner",
    ) -> OwnerPairingView:
        self._require_owner(owner_context, "pairing.lookup")
        raw = _normalize_user_code(user_code)
        digest = self._short_digest(raw)
        source_digest = self._source_digest(_validate_source(source))

        def change(state: Dict[str, Any], epoch: int, now: datetime) -> Optional[OwnerPairingView]:
            requests = state["requests"]
            self._take_rate_slot(
                requests,
                "lookup:" + source_digest,
                now,
                PAIRING_LOOKUP_LIMIT,
                timedelta(seconds=PAIRING_RATE_WINDOW_SECONDS),
            )
            new_epoch = epoch + 1
            self._expire_pairings(state, now, new_epoch)
            matched: Optional[OwnerPairingView] = None
            for request_id, record in self._pairing_records(requests):
                stored = record.get("user_code_digest")
                if (
                    type(stored) is str
                    and hmac.compare_digest(stored, digest)
                    and self._status(record) in _ACTIVE_STATUSES
                    and now < _parse_time(record.get("expires_at"))
                ):
                    matched = self._view(request_id, record)
            return matched

        result = self._mutate(change)
        if result is None:
            raise PairingFailure("pairing_not_found", 404)
        return result

    def owner_decide(
        self,
        owner_context: Any,
        request_id: str,
        user_code: str,
        decision: str,
        *,
        expected_epoch: Optional[int] = None,
        source: str = "local-owner",
    ) -> OwnerPairingView:
        self._require_owner(owner_context, "pairing.decide")
        request_id = _validate_request_id(request_id)
        if decision not in ("approve", "deny"):
            raise PairingFailure("invalid_request", 400, request_id)
        if expected_epoch is not None and (type(expected_epoch) is not int or expected_epoch < 1):
            raise PairingFailure("invalid_request", 400, request_id)
        raw_code = _normalize_user_code(user_code)
        supplied_digest = self._short_digest(raw_code)
        self._source_digest(_validate_source(source))

        def change(state: Dict[str, Any], epoch: int, now: datetime) -> OwnerPairingView:
            raw_record = state["requests"].get(request_id)
            if type(raw_record) is not dict or raw_record.get("kind") != "pairing":
                raise PairingFailure("pairing_not_found", 404, request_id)
            stored_digest = raw_record.get("user_code_digest")
            if type(stored_digest) is not str or not hmac.compare_digest(stored_digest, supplied_digest):
                raise PairingFailure("invalid_user_code", 403, request_id)
            if expected_epoch is not None and raw_record.get("updated_epoch") != expected_epoch:
                raise PairingFailure("state_conflict", 409, request_id)
            status = self._status(raw_record)
            new_epoch = epoch + 1
            if status in _ACTIVE_STATUSES and now >= _parse_time(raw_record.get("expires_at")):
                raw_record["status"] = "expired"
                raw_record["expired_at"] = _format_time(now)
                raw_record["updated_epoch"] = new_epoch
                return _CommittedFailure(PairingFailure("pairing_expired", 410, request_id))
            if status == "consumed":
                raise PairingFailure("pairing_consumed", 410, request_id)
            if status == "cancelled":
                raise PairingFailure("pairing_cancelled", 410, request_id)
            if status == "expired":
                raise PairingFailure("pairing_expired", 410, request_id)
            if status == "denied":
                if decision == "deny":
                    raise _ReturnWithoutWrite(self._view(request_id, raw_record))
                raise PairingFailure("state_conflict", 409, request_id)
            if status == "approved":
                if decision == "approve":
                    raise _ReturnWithoutWrite(self._view(request_id, raw_record))
                raise PairingFailure("state_conflict", 409, request_id)
            if decision == "approve":
                self._verify_record_binding(raw_record, state, request_id)
                raw_record["status"] = "approved"
                raw_record["approved_at"] = _format_time(now)
                raw_record["approval_epoch"] = new_epoch
                raw_record["approved_binding_version"] = state["target"]["binding_version"]
            else:
                raw_record["status"] = "denied"
                raw_record["denied_at"] = _format_time(now)
            raw_record["decision_epoch"] = new_epoch
            raw_record["updated_epoch"] = new_epoch
            return self._view(request_id, raw_record)

        def needs_target(snapshot: Any) -> bool:
            if decision != "approve":
                return False
            record = snapshot.requests.get(request_id)
            if not isinstance(record, Mapping) or record.get("kind") != "pairing":
                return False
            stored = record.get("user_code_digest")
            if type(stored) is not str or not hmac.compare_digest(stored, supplied_digest):
                return False
            if expected_epoch is not None and record.get("updated_epoch") != expected_epoch:
                return False
            return (
                self._status(record) == "pending"
                and self._now() < _parse_time(record.get("expires_at"))
            )

        return self._mutate(
            change,
            target_requirement=needs_target,
            target_request_id=request_id,
        )

    def owner_revoke_device(
        self,
        owner_context: Any,
        device_id: str,
        *,
        source: str = "local-owner",
        invalidator: Optional[Callable[[Dict[str, Any], str, str, int], None]] = None,
    ) -> DeviceRecord:
        """Revoke a device through the owner plane; T03 can add child invalidation."""

        self._require_owner(owner_context, "device.revoke")
        _validate_source(source)
        for _attempt in range(_MAX_TRANSACTION_ATTEMPTS):
            snapshot = self._store.read()
            try:
                return self._store.revoke_device(snapshot.epoch, device_id, invalidator=invalidator)
            except StateConflict:
                continue
        raise PairingFailure("state_conflict", 409)
