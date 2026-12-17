"""Private, versioned connection state for OneMem's opt-in B1 bootstrap flow.

This module deliberately has no HTTP surface and no backend dependency.  A
caller must opt in by calling :meth:`StateStore.initialize`; ordinary reads
never create or repair state.

Two files protect continuity of the authorization namespace:

* the state file lives in the caller's private state directory; and
* a separate rollback anchor records the high-water epoch and digest of that
  exact state file.

The anchor is intentionally outside the state directory.  Restoring only an
old state copy therefore fails closed.  A local file cannot prove continuity
after an attacker restores both locations (or an entire host snapshot), so
that case requires external monotonic storage or the explicit controlled
rebind in :meth:`StateStore.reset_for_recovery`, which issues fresh identifiers
and invalidates every old device credential.
"""
from __future__ import annotations

from contextlib import contextmanager
import copy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time
from types import MappingProxyType
from typing import Any, Callable, Dict, Iterable, Iterator, Mapping, MutableMapping, Optional, Tuple
import unicodedata
import weakref

from .deadline import effective_deadline

try:
    import fcntl  # type: ignore
except ImportError:  # pragma: no cover - Windows
    fcntl = None

try:
    import msvcrt  # type: ignore
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None


SCHEMA_VERSION = 1
RECORD_VERSION = 1
ANCHOR_VERSION = 1
DEVICE_LIFETIME = timedelta(days=30)
TARGET_BACKENDS = frozenset({"sqlite", "weknora"})

_ANCHOR_FORMAT = "onemem-connect-rollback-anchor"
_SERVICE_AUTHORITY_FORMAT = "onemem-connect-service-authority"
_SERVICE_AUTHORITY_VERSION = 2
_TARGET_LIFECYCLE_KEY = "_target_lifecycle"
_TARGET_OBSERVATION_LIMIT = 1024
_TARGET_TOMBSTONE_LIMIT = 512
_TARGET_INVALIDATION_REASONS = frozenset({"replaced", "rollback"})
_STATE_FILENAME = "connect-state.json"
_LOCK_FILENAME = "connect-state.lock"
_ANCHOR_FILENAME = "rollback-anchor.json"
_SERVICE_FILENAME = "connect-service-authority.json"
_IDENTIFIER_RE = re.compile(r"^(?:ins|tgt|dev|sta)_[A-Za-z0-9_-]{20,100}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_TOKEN_DIGEST_RE = re.compile(r"^sha256-v1:[0-9a-f]{64}$")
_BINDING_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


class ConnectStateError(Exception):
    """Base error with a stable, content-free code."""

    code = "connect_state_error"
    default_message = "connection state error"

    def __init__(self, message: Optional[str] = None):
        super().__init__(message or self.default_message)


class StateNotEnabled(ConnectStateError):
    code = "state_not_enabled"
    default_message = "connection state is not enabled"


class AlreadyInitialized(ConnectStateError):
    code = "already_initialized"
    default_message = "connection state is already initialized"


class StateCorrupt(ConnectStateError):
    code = "state_corrupt"
    default_message = "connection state is corrupt"


class UnsupportedStateVersion(ConnectStateError):
    code = "unsupported_state_version"
    default_message = "unsupported connection state version"


class InsecurePermissions(ConnectStateError):
    code = "insecure_permissions"
    default_message = "connection state permissions are not private"


class StateRecoveryRequired(ConnectStateError):
    code = "recovery_required"
    default_message = "connection state continuity cannot be proven"


class ServiceOwnershipUnavailable(StateRecoveryRequired):
    code = "service_ownership_unavailable"
    default_message = "installation service ownership is unavailable"


class StateAccessTimeout(ConnectStateError):
    code = "state_access_timeout"
    default_message = "authorization state is temporarily unavailable"


class StateRollbackDetected(ConnectStateError):
    code = "state_rollback_detected"
    default_message = "an older connection state copy was detected"


class RecoveryNotConfirmed(ConnectStateError):
    code = "recovery_not_confirmed"
    default_message = "controlled recovery requires explicit confirmation"


class StateWriteError(ConnectStateError):
    code = "state_write_failed"
    default_message = "connection state could not be written safely"


class StateConflict(ConnectStateError):
    code = "state_conflict"

    def __init__(self, expected: int, current: int):
        self.expected = expected
        self.current = current
        super().__init__(f"state version conflict: expected {expected}, current {current}")


class InvalidDeviceLabel(ConnectStateError):
    code = "invalid_device_label"
    default_message = "device label is invalid"


class InvalidCredential(ConnectStateError):
    code = "invalid_credential"
    default_message = "credential is invalid"


class InvalidOwner(ConnectStateError):
    code = "invalid_owner"
    default_message = "device owner is invalid"


class AuthenticationError(ConnectStateError):
    code = "authentication_failed"
    default_message = "authentication failed"


class DeviceNotFound(ConnectStateError):
    code = "device_not_found"
    default_message = "device was not found"


class DeviceNotYetValid(ConnectStateError):
    code = "device_not_yet_valid"
    default_message = "device is not yet valid"


class DeviceExpired(ConnectStateError):
    code = "device_expired"
    default_message = "device has expired"


class DeviceRevoked(ConnectStateError):
    code = "device_revoked"
    default_message = "device has been revoked"


class TargetBindingError(ConnectStateError):
    code = "target_binding_failed"
    default_message = "target binding could not be verified"


class TargetIdentityUnavailable(TargetBindingError):
    code = "target_identity_unavailable"
    default_message = "target identity is unavailable"


class TargetBackendMismatch(TargetBindingError):
    code = "target_backend_mismatch"
    default_message = "target backend does not match the installation binding"


class TargetScopeMismatch(TargetBindingError):
    code = "target_scope_mismatch"
    default_message = "target scope does not match the installation binding"


class TargetReplaced(TargetBindingError):
    code = "target_replaced"
    default_message = "target physical identity does not match the installation binding"


class ContinuityWitness:
    """Monotonic current-generation records for state rollback detection.

    Production embedders should provide a protected, backup-excluded local
    store (for example an OS secure store or equivalent monotonic service).
    Methods are called while the state lock is held and therefore must be
    bounded local operations, never long remote network calls.  Only the
    opaque installation key, current state identifier and its highest
    committed epoch are stored; no credentials, target identity or memory
    content may be passed.
    """

    def observe(self, installation_key: str) -> Optional[Tuple[str, int]]:
        raise NotImplementedError

    def advance(self, installation_key: str, state_id: str, epoch: int) -> None:
        raise NotImplementedError

    def replace(self, installation_key: str, state_id: str, epoch: int) -> None:
        raise NotImplementedError

    def authority_id(self) -> str:
        """Return a stable, non-secret identity for a shared witness namespace.

        Implementations reused by multiple processes must override this
        method with an identifier derived from their protected backing store.
        There is deliberately no object-id fallback: Python object addresses
        can be reused after collection and cannot establish a durable shared
        witness identity.
        """

        raise NotImplementedError("shared continuity witness requires a stable authority_id")


class ProcessContinuityWitness(ContinuityWitness):
    """Process-local witness used when no external witness is supplied.

    It detects rollback within one process.  A new process without an
    injected witness cannot prove continuity and therefore fails closed for
    existing credential-bearing state instead of reviving old grants.
    """

    def __init__(self) -> None:
        self._pid = os.getpid()
        self._lock = threading.Lock()
        self._current: Dict[str, Tuple[str, int]] = {}

    def _reset_if_forked(self) -> None:
        if self._pid == os.getpid():
            return
        # Never acquire a lock inherited while another parent thread held it.
        self._lock = threading.Lock()
        self._current = {}
        self._pid = os.getpid()

    def observe(self, installation_key: str) -> Optional[Tuple[str, int]]:
        self._reset_if_forked()
        with self._lock:
            return self._current.get(installation_key)

    @staticmethod
    def _validate(installation_key: str, state_id: str, epoch: int) -> None:
        if (
            type(installation_key) is not str
            or not installation_key
            or type(state_id) is not str
            or not state_id
            or type(epoch) is not int
            or isinstance(epoch, bool)
            or epoch < 1
        ):
            raise ValueError("invalid continuity witness entry")

    def advance(self, installation_key: str, state_id: str, epoch: int) -> None:
        self._validate(installation_key, state_id, epoch)
        self._reset_if_forked()
        with self._lock:
            current = self._current.get(installation_key)
            if current is not None and current[0] != state_id:
                raise StateRollbackDetected()
            if current is not None and epoch < current[1]:
                raise StateRollbackDetected()
            if current is None or epoch > current[1]:
                self._current[installation_key] = (state_id, epoch)

    def replace(self, installation_key: str, state_id: str, epoch: int) -> None:
        self._validate(installation_key, state_id, epoch)
        self._reset_if_forked()
        with self._lock:
            self._current[installation_key] = (state_id, epoch)

    def forget(self, installation_key: str) -> None:
        """Forget a stopped service; reopening must prove continuity again."""

        self._reset_if_forked()
        with self._lock:
            self._current.pop(installation_key, None)


_PROCESS_CONTINUITY_WITNESS = ProcessContinuityWitness()


def _try_service_lock(descriptor: int, *, exclusive: bool) -> bool:
    if fcntl is not None:
        operation = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(descriptor, operation | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False
        except OSError:
            raise StateCorrupt() from None
    if msvcrt is not None:  # pragma: no cover - Windows
        try:
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    raise StateCorrupt()


def _release_service_lock(descriptor: int) -> None:
    if fcntl is not None:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        except OSError:
            pass
    elif msvcrt is not None:  # pragma: no cover - Windows
        try:
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass


class _InstallationServiceLease:
    def __init__(
        self,
        descriptor: int,
        *,
        mode: str,
        witness_id: Optional[str],
        authority_id: str,
        installation_binding: str,
        continuity_key: str,
        record_bytes: bytes,
        identity: Tuple[int, int],
        witness: Optional[ContinuityWitness] = None,
    ) -> None:
        self.descriptor = descriptor
        self.references = 0
        self.mode = mode
        self.witness_id = witness_id
        self.authority_id = authority_id
        self.installation_binding = installation_binding
        self.continuity_key = continuity_key
        self.record_bytes = record_bytes
        self.identity = identity
        self.witness = witness
        self.invalidated = False
        self.owner_pid = os.getpid()
        self._io_lock = threading.Lock()

    def close(self) -> None:
        if self.descriptor < 0:
            return
        _release_service_lock(self.descriptor)
        try:
            os.close(self.descriptor)
        except OSError:
            pass
        self.descriptor = -1


_SERVICE_LEASES_LOCK = threading.RLock()
_SERVICE_LEASES: Dict[Tuple[str, str], _InstallationServiceLease] = {}


def _reset_service_registry_after_fork() -> None:
    global _SERVICE_LEASES_LOCK, _SERVICE_LEASES
    _SERVICE_LEASES_LOCK = threading.RLock()
    _SERVICE_LEASES = {}


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_service_registry_after_fork)


def _release_service_lease(
    key: Tuple[str, str],
    lease: _InstallationServiceLease,
) -> None:
    if os.getpid() != lease.owner_pid:
        # A fork inherits the descriptor and finalizer.  Close this process's
        # duplicate without issuing LOCK_UN, which would release the parent's
        # shared open-file-description lock.
        if lease.descriptor >= 0:
            try:
                os.close(lease.descriptor)
            except OSError:
                pass
            lease.descriptor = -1
        return
    try:
        with _SERVICE_LEASES_LOCK:
            lease.references -= 1
            if lease.references > 0:
                return
            if key[1] == "process" and lease.witness is not None:
                forget = getattr(lease.witness, "forget", None)
                if callable(forget):
                    forget(lease.continuity_key)
            if _SERVICE_LEASES.get(key) is lease:
                _SERVICE_LEASES.pop(key, None)
            lease.close()
    except Exception:
        pass


@dataclass(frozen=True)
class TargetIdentity:
    """Current identity supplied by a trusted local target resolver.

    ``physical_id`` must identify the physical store, not just its pathname.
    Replacing a database at the same path with a new one must produce a new
    value.  The raw value is never persisted; only its digest is stored.
    """

    backend: str
    physical_id: str
    scope: str

    def __post_init__(self) -> None:
        if type(self.backend) is not str or self.backend not in TARGET_BACKENDS:
            raise ValueError("invalid target backend")
        if type(self.physical_id) is not str or not self.physical_id or len(self.physical_id) > 4096:
            raise ValueError("invalid target physical identity")
        if any(ch in self.physical_id for ch in "\x00\r\n"):
            raise ValueError("invalid target physical identity")
        _validate_plain_text(self.scope, 128, ValueError)


@dataclass(frozen=True)
class InstallationRecord:
    record_version: int
    installation_id: str
    owner_id: str
    created_at: datetime


@dataclass(frozen=True)
class TargetRecord:
    record_version: int
    target_id: str
    installation_id: str
    backend: str
    physical_id_digest: str
    scope: str
    binding_version: int
    bound_at: datetime


@dataclass(frozen=True)
class DeviceRecord:
    record_version: int
    device_id: str
    installation_id: str
    owner_id: str
    label: str
    token_digest: str
    redeemed_at: datetime
    expires_at: datetime
    revoked_at: Optional[datetime]
    revocation_version: Optional[int]


@dataclass(frozen=True)
class StateSnapshot:
    schema_version: int
    state_id: str
    installation: InstallationRecord
    target: TargetRecord
    epoch: int
    devices: Mapping[str, DeviceRecord]
    grants: Mapping[str, Any]
    requests: Mapping[str, Any]
    updated_at: datetime
    target_invalidated: bool = False
    target_observation_revision: int = 0


@dataclass(frozen=True)
class MutationResult:
    snapshot: StateSnapshot
    value: Any


def normalize_utc(value: datetime) -> datetime:
    """Return a strict UTC datetime, rejecting naive timestamps."""

    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)


def _format_utc(value: datetime) -> str:
    return normalize_utc(value).isoformat().replace("+00:00", "Z")


def _parse_utc(value: Any) -> datetime:
    if type(value) is not str or not value or len(value) > 64:
        raise ValueError("invalid timestamp")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError("timestamp is not UTC")
    return parsed.astimezone(timezone.utc)


def _new_identifier(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(24)}"


def _reject_duplicate_keys(pairs: Any) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_json_constant(_value: str) -> Any:
    raise ValueError("non-finite JSON number")


def _decode_json(data: bytes) -> Any:
    try:
        text = data.decode("utf-8")
        return json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_json_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
        raise StateCorrupt() from None


def _encode_json(value: Any) -> bytes:
    try:
        text = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        encoded = (text + "\n").encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError):
        raise StateWriteError() from None
    return encoded


def _physical_id_digest(backend: str, physical_id: str) -> str:
    digest = hashlib.sha256()
    for part in (b"onemem-target-physical-v1", backend.encode("utf-8"), physical_id.encode("utf-8")):
        digest.update(len(part).to_bytes(4, "big"))
        digest.update(part)
    return digest.hexdigest()


def _credential_digest(token: str) -> str:
    return "sha256-v1:" + hashlib.sha256(
        b"onemem-device-token-v1\x00" + token.encode("utf-8")
    ).hexdigest()


def _validate_plain_text(value: Any, maximum: int, error_type: type) -> str:
    if type(value) is not str or not value or len(value) > maximum:
        raise error_type()
    for char in value:
        if char in "\u2028\u2029" or unicodedata.category(char) in ("Cc", "Cs"):
            raise error_type()
    return value


def _validate_label(value: Any) -> str:
    return _validate_plain_text(value, 64, InvalidDeviceLabel)


def _validate_token(token: Any) -> str:
    if type(token) is not str:
        raise InvalidCredential()
    try:
        raw = token.encode("utf-8")
    except UnicodeEncodeError:
        raise InvalidCredential() from None
    if len(raw) < 32 or len(raw) > 4096:
        raise InvalidCredential()
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in token):
        raise InvalidCredential()
    return token


def _validate_identifier(value: Any, prefix: str) -> str:
    if type(value) is not str or not _IDENTIFIER_RE.fullmatch(value) or not value.startswith(prefix + "_"):
        raise StateCorrupt()
    return value


def _require_int(value: Any, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise StateCorrupt()
    return value


def _require_exact_keys(value: Any, keys: Tuple[str, ...]) -> Dict[str, Any]:
    if type(value) is not dict or set(value) != set(keys):
        raise StateCorrupt()
    return value


def _parse_datetime(value: Any) -> datetime:
    try:
        return _parse_utc(value)
    except (TypeError, ValueError, OverflowError):
        raise StateCorrupt() from None


def _validate_digest_mapping(value: Any, maximum: int) -> Dict[str, str]:
    if type(value) is not dict or len(value) > maximum:
        raise StateCorrupt()
    for key, digest in value.items():
        if (
            type(key) is not str
            or _HEX64_RE.fullmatch(key) is None
            or type(digest) is not str
            or _HEX64_RE.fullmatch(digest) is None
        ):
            raise StateCorrupt()
    return value


def _validate_tombstones(value: Any, maximum: int) -> None:
    if type(value) is not list or len(value) > maximum:
        raise StateCorrupt()
    seen = set()
    for item in value:
        if type(item) is not list or len(item) != 2:
            raise StateCorrupt()
        row_id, content_digest = item
        if (
            type(row_id) is not str
            or _HEX64_RE.fullmatch(row_id) is None
            or type(content_digest) is not str
            or _HEX64_RE.fullmatch(content_digest) is None
        ):
            raise StateCorrupt()
        pair = (row_id, content_digest)
        if pair in seen:
            raise StateCorrupt()
        seen.add(pair)


def _validate_target_lifecycle(state: Dict[str, Any]) -> None:
    requests = state["requests"]
    if _TARGET_LIFECYCLE_KEY not in requests:
        return
    target = state["target"]
    lifecycle = _require_exact_keys(
        requests[_TARGET_LIFECYCLE_KEY],
        (
            "target_id",
            "binding_version",
            "physical_id_digest",
            "scope",
            "observation_revision",
            "observed_doc_ids",
            "observed_rows",
            "deleted_rows",
            "invalidated_at",
            "invalidation_reason",
        ),
    )
    if (
        lifecycle["target_id"] != target["target_id"]
        or lifecycle["binding_version"] != target["binding_version"]
        or lifecycle["physical_id_digest"] != target["physical_id_digest"]
        or lifecycle["scope"] != target["scope"]
    ):
        raise StateCorrupt()
    observation_revision = lifecycle["observation_revision"]
    if type(observation_revision) is not int or observation_revision < 0:
        raise StateCorrupt()
    observed_doc_ids = lifecycle["observed_doc_ids"]
    observed_rows = _validate_digest_mapping(
        lifecycle["observed_rows"],
        _TARGET_OBSERVATION_LIMIT,
    )
    if type(observed_doc_ids) is not list or len(observed_doc_ids) != len(observed_rows):
        raise StateCorrupt()
    for doc_id in observed_doc_ids:
        if (
            type(doc_id) is not str
            or not doc_id
            or len(doc_id) > 256
            or any(ord(char) < 32 or ord(char) == 127 for char in doc_id)
        ):
            raise StateCorrupt()
    if len(set(observed_doc_ids)) != len(observed_doc_ids):
        raise StateCorrupt()
    _validate_tombstones(lifecycle["deleted_rows"], _TARGET_TOMBSTONE_LIMIT)
    invalidated_at = lifecycle["invalidated_at"]
    reason = lifecycle["invalidation_reason"]
    if invalidated_at is None:
        if reason is not None:
            raise StateCorrupt()
    else:
        _parse_datetime(invalidated_at)
        if reason not in _TARGET_INVALIDATION_REASONS:
            raise StateCorrupt()


def _validate_state(state: Any) -> Dict[str, Any]:
    if type(state) is not dict:
        raise StateCorrupt()
    version = state.get("schema_version")
    if type(version) is not int:
        raise StateCorrupt()
    if version != SCHEMA_VERSION:
        raise UnsupportedStateVersion()
    _require_exact_keys(
        state,
        (
            "schema_version",
            "state_id",
            "installation",
            "target",
            "devices",
            "grants",
            "requests",
            "epoch",
            "updated_at",
        ),
    )
    _validate_identifier(state["state_id"], "sta")
    epoch = _require_int(state["epoch"], minimum=1)
    updated_at = _parse_datetime(state["updated_at"])
    del updated_at

    installation = _require_exact_keys(
        state["installation"],
        ("record_version", "installation_id", "owner_id", "created_at"),
    )
    record_version = _require_int(installation["record_version"], minimum=1)
    if record_version != RECORD_VERSION:
        raise UnsupportedStateVersion()
    installation_id = _validate_identifier(installation["installation_id"], "ins")
    _validate_plain_text(installation["owner_id"], 128, StateCorrupt)
    _parse_datetime(installation["created_at"])

    target = _require_exact_keys(
        state["target"],
        (
            "record_version",
            "target_id",
            "installation_id",
            "backend",
            "physical_id_digest",
            "scope",
            "binding_version",
            "bound_at",
        ),
    )
    target_version = _require_int(target["record_version"], minimum=1)
    if target_version != RECORD_VERSION:
        raise UnsupportedStateVersion()
    _validate_identifier(target["target_id"], "tgt")
    if target["installation_id"] != installation_id:
        raise StateCorrupt()
    if target["backend"] not in TARGET_BACKENDS:
        raise StateCorrupt()
    if type(target["physical_id_digest"]) is not str or not _HEX64_RE.fullmatch(target["physical_id_digest"]):
        raise StateCorrupt()
    _validate_plain_text(target["scope"], 128, StateCorrupt)
    _require_int(target["binding_version"], minimum=1)
    _parse_datetime(target["bound_at"])

    devices = state["devices"]
    if type(devices) is not dict:
        raise StateCorrupt()
    for key, raw_device in devices.items():
        device = _require_exact_keys(
            raw_device,
            (
                "record_version",
                "device_id",
                "installation_id",
                "owner_id",
                "label",
                "token_digest",
                "redeemed_at",
                "expires_at",
                "revoked_at",
                "revocation_version",
            ),
        )
        device_version = _require_int(device["record_version"], minimum=1)
        if device_version != RECORD_VERSION:
            raise UnsupportedStateVersion()
        device_id = _validate_identifier(device["device_id"], "dev")
        if key != device_id or device["installation_id"] != installation_id:
            raise StateCorrupt()
        _validate_plain_text(device["owner_id"], 128, StateCorrupt)
        try:
            _validate_label(device["label"])
        except InvalidDeviceLabel:
            raise StateCorrupt() from None
        if type(device["token_digest"]) is not str or not _TOKEN_DIGEST_RE.fullmatch(device["token_digest"]):
            raise StateCorrupt()
        redeemed_at = _parse_datetime(device["redeemed_at"])
        expires_at = _parse_datetime(device["expires_at"])
        if expires_at - redeemed_at != DEVICE_LIFETIME:
            raise StateCorrupt()
        revoked_at_raw = device["revoked_at"]
        revoked_version_raw = device["revocation_version"]
        if revoked_at_raw is None:
            if revoked_version_raw is not None:
                raise StateCorrupt()
        else:
            revoked_at = _parse_datetime(revoked_at_raw)
            if revoked_at < redeemed_at:
                raise StateCorrupt()
            revoked_version = _require_int(revoked_version_raw, minimum=1)
            if revoked_version > epoch:
                raise StateCorrupt()

    if type(state["grants"]) is not dict or type(state["requests"]) is not dict:
        raise StateCorrupt()
    _validate_target_lifecycle(state)
    return state


def _validate_anchor(anchor: Any) -> Dict[str, Any]:
    if type(anchor) is not dict:
        raise StateCorrupt()
    version = anchor.get("version")
    if type(version) is not int:
        raise StateCorrupt()
    if version != ANCHOR_VERSION:
        raise UnsupportedStateVersion()
    _require_exact_keys(
        anchor,
        ("format", "version", "installation_id", "state_id", "committed_epoch", "state_digest"),
    )
    if anchor["format"] != _ANCHOR_FORMAT:
        raise StateCorrupt()
    _validate_identifier(anchor["installation_id"], "ins")
    _validate_identifier(anchor["state_id"], "sta")
    _require_int(anchor["committed_epoch"], minimum=1)
    if type(anchor["state_digest"]) is not str or not re.fullmatch(r"sha256:[0-9a-f]{64}", anchor["state_digest"]):
        raise StateCorrupt()
    return anchor


def _validate_service_authority(record: Any) -> Dict[str, Any]:
    if type(record) is not dict:
        raise StateCorrupt()
    version = record.get("version")
    if type(version) is not int:
        raise StateCorrupt()
    if version != _SERVICE_AUTHORITY_VERSION:
        raise UnsupportedStateVersion()
    _require_exact_keys(
        record,
        (
            "format",
            "version",
            "mode",
            "witness_id",
            "installation_binding",
            "authority_id",
        ),
    )
    if record["format"] != _SERVICE_AUTHORITY_FORMAT:
        raise StateCorrupt()
    mode = record["mode"]
    if mode not in ("process", "shared"):
        raise StateCorrupt()
    witness_id = record["witness_id"]
    if mode == "process":
        if witness_id is not None:
            raise StateCorrupt()
    else:
        _validate_plain_text(witness_id, 512, StateCorrupt)
    authority_id = _validate_plain_text(record["authority_id"], 128, StateCorrupt)
    if not authority_id.startswith("authority_"):
        raise StateCorrupt()
    installation_binding = record["installation_binding"]
    if type(installation_binding) is not str or not _BINDING_RE.fullmatch(installation_binding):
        raise StateCorrupt()
    return record


def _parse_state(data: bytes) -> Dict[str, Any]:
    return _validate_state(_decode_json(data))


def _parse_anchor(data: bytes) -> Dict[str, Any]:
    return _validate_anchor(_decode_json(data))


def _parse_service_authority(data: bytes) -> Dict[str, Any]:
    return _validate_service_authority(_decode_json(data))


def _snapshot(state: Dict[str, Any]) -> StateSnapshot:
    installation = state["installation"]
    target = state["target"]
    lifecycle = state["requests"].get(_TARGET_LIFECYCLE_KEY)
    devices: Dict[str, DeviceRecord] = {}
    for device_id, raw in state["devices"].items():
        devices[device_id] = DeviceRecord(
            record_version=raw["record_version"],
            device_id=raw["device_id"],
            installation_id=raw["installation_id"],
            owner_id=raw["owner_id"],
            label=raw["label"],
            token_digest=raw["token_digest"],
            redeemed_at=_parse_utc(raw["redeemed_at"]),
            expires_at=_parse_utc(raw["expires_at"]),
            revoked_at=_parse_utc(raw["revoked_at"]) if raw["revoked_at"] is not None else None,
            revocation_version=raw["revocation_version"],
        )
    return StateSnapshot(
        schema_version=state["schema_version"],
        state_id=state["state_id"],
        installation=InstallationRecord(
            record_version=installation["record_version"],
            installation_id=installation["installation_id"],
            owner_id=installation["owner_id"],
            created_at=_parse_utc(installation["created_at"]),
        ),
        target=TargetRecord(
            record_version=target["record_version"],
            target_id=target["target_id"],
            installation_id=target["installation_id"],
            backend=target["backend"],
            physical_id_digest=target["physical_id_digest"],
            scope=target["scope"],
            binding_version=target["binding_version"],
            bound_at=_parse_utc(target["bound_at"]),
        ),
        epoch=state["epoch"],
        devices=MappingProxyType(devices),
        grants=_freeze_json(state["grants"]),
        requests=_freeze_json(state["requests"]),
        updated_at=_parse_utc(state["updated_at"]),
        target_invalidated=(
            lifecycle is not None and lifecycle["invalidated_at"] is not None
        ),
        target_observation_revision=(
            lifecycle["observation_revision"] if lifecycle is not None else 0
        ),
    )


def _freeze_json(value: Any) -> Any:
    if type(value) is dict:
        return MappingProxyType({key: _freeze_json(item) for key, item in value.items()})
    if type(value) is list:
        return tuple(_freeze_json(item) for item in value)
    return value


def _device_from_raw(raw: Dict[str, Any]) -> DeviceRecord:
    return DeviceRecord(
        record_version=raw["record_version"],
        device_id=raw["device_id"],
        installation_id=raw["installation_id"],
        owner_id=raw["owner_id"],
        label=raw["label"],
        token_digest=raw["token_digest"],
        redeemed_at=_parse_utc(raw["redeemed_at"]),
        expires_at=_parse_utc(raw["expires_at"]),
        revoked_at=_parse_utc(raw["revoked_at"]) if raw["revoked_at"] is not None else None,
        revocation_version=raw["revocation_version"],
    )


def _check_epoch_argument(value: Any) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("expected_epoch must be a positive integer")
    return value


def _assert_core_unchanged(original: Dict[str, Any], candidate: Dict[str, Any]) -> None:
    for immutable in ("schema_version", "state_id", "installation", "target"):
        if candidate.get(immutable) != original[immutable]:
            raise ValueError("transaction may not change installation or target binding")


class StateStore:
    """Explicit-init state store with optimistic concurrency and rollback detection."""

    def __init__(
        self,
        private_dir: os.PathLike,
        *,
        clock: Optional[Callable[[], datetime]] = None,
        target_provider: Optional[Callable[[], TargetIdentity]] = None,
        anchor_dir: Optional[os.PathLike] = None,
        continuity_witness: Optional[ContinuityWitness] = None,
    ) -> None:
        self.private_dir = Path(private_dir).absolute()
        if anchor_dir is None:
            self.anchor_dir = self.private_dir.parent / f".{self.private_dir.name}.rollback-anchor"
        else:
            self.anchor_dir = Path(anchor_dir).absolute()
        self._validate_directory_separation()

        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._target_provider = target_provider
        if continuity_witness is not None and (
            not callable(getattr(continuity_witness, "observe", None))
            or not callable(getattr(continuity_witness, "advance", None))
            or not callable(getattr(continuity_witness, "replace", None))
        ):
            raise ValueError("continuity_witness must implement observe, advance and replace")
        self._continuity_witness = (
            _PROCESS_CONTINUITY_WITNESS
            if continuity_witness is None
            else continuity_witness
        )
        self._process_local_service = isinstance(
            self._continuity_witness,
            ProcessContinuityWitness,
        )
        self._continuity_key: Optional[str] = None
        self.state_path = self.private_dir / _STATE_FILENAME
        self.lock_path = self.private_dir / _LOCK_FILENAME
        self.anchor_path = self.anchor_dir / _ANCHOR_FILENAME
        self.service_path = self.anchor_dir / _SERVICE_FILENAME
        self._service_lease: Optional[_InstallationServiceLease] = None
        self._service_finalizer: Any = None
        self._service_state_lock = threading.Lock()
        self._service_compromised = False
        self._service_pid: Optional[int] = None

    def _now(self, value: Optional[datetime] = None) -> datetime:
        return normalize_utc(self._clock() if value is None else value)

    def now(self, value: Optional[datetime] = None) -> datetime:
        """Return the store's UTC time (or normalize an explicit test time)."""

        return self._now(value)

    @staticmethod
    def _lifecycle_for_state(
        state: Dict[str, Any],
        *,
        create: bool = False,
    ) -> Optional[Dict[str, Any]]:
        lifecycle = state["requests"].get(_TARGET_LIFECYCLE_KEY)
        if lifecycle is None and create:
            target = state["target"]
            lifecycle = {
                "target_id": target["target_id"],
                "binding_version": target["binding_version"],
                "physical_id_digest": target["physical_id_digest"],
                "scope": target["scope"],
                "observation_revision": 0,
                "observed_doc_ids": [],
                "observed_rows": {},
                "deleted_rows": [],
                "invalidated_at": None,
                "invalidation_reason": None,
            }
            state["requests"][_TARGET_LIFECYCLE_KEY] = lifecycle
        return lifecycle

    @staticmethod
    def _mark_target_invalidated(
        state: Dict[str, Any],
        *,
        reason: str,
        now: datetime,
    ) -> None:
        if reason not in _TARGET_INVALIDATION_REASONS:
            raise ValueError("invalid target invalidation reason")
        lifecycle = StateStore._lifecycle_for_state(state, create=True)
        assert lifecycle is not None
        if lifecycle["invalidated_at"] is None:
            lifecycle["invalidated_at"] = _format_utc(now)
            lifecycle["invalidation_reason"] = reason

    @staticmethod
    def _lifecycle_target_matches(
        state: Mapping[str, Any],
        snapshot: StateSnapshot,
    ) -> bool:
        target = state["target"]
        return (
            target["target_id"] == snapshot.target.target_id
            and target["binding_version"] == snapshot.target.binding_version
            and target["physical_id_digest"] == snapshot.target.physical_id_digest
            and target["scope"] == snapshot.target.scope
        )

    def _persist_target_invalidation(
        self,
        snapshot: StateSnapshot,
        *,
        reason: str = "replaced",
    ) -> None:
        """Persist a confirmed binding mismatch in the private state store."""

        if snapshot.target_invalidated:
            return
        self._guard_directory_permissions()
        state_exists = self._path_exists(self.state_path)
        anchor_exists = self._path_exists(self.anchor_path)
        if not state_exists and not anchor_exists:
            raise StateNotEnabled()
        if not self._path_exists(self.private_dir):
            raise StateRecoveryRequired()
        self._check_private_dir(self.private_dir, StateRecoveryRequired)
        if not state_exists:
            raise StateRecoveryRequired()
        if not self._path_exists(self.lock_path):
            raise StateRecoveryRequired()
        self._ensure_service_ownership()
        with self._lock(exclusive=True, create=False):
            self._verify_service_ownership(required=True)
            state, original_state, _anchor = self._read_locked()
            if not self._lifecycle_target_matches(state, snapshot):
                return
            existing = self._lifecycle_for_state(state)
            if existing is not None and existing["invalidated_at"] is not None:
                return
            candidate = copy.deepcopy(state)
            transaction_now = self._now()
            self._mark_target_invalidated(candidate, reason=reason, now=transaction_now)
            candidate["epoch"] = state["epoch"] + 1
            candidate["updated_at"] = _format_utc(transaction_now)
            _validate_state(candidate)
            self._verify_service_ownership(required=True)
            self._commit(candidate, original_state=original_state)

    def invalidate_target_binding(
        self,
        snapshot: StateSnapshot,
        *,
        reason: str = "replaced",
    ) -> None:
        """Persist invalidation only if ``snapshot`` still names the bound target."""

        self._persist_target_invalidation(snapshot, reason=reason)

    def observed_target_doc_ids(self, snapshot: StateSnapshot) -> Tuple[str, ...]:
        """Return the bounded doc-ID references currently tracked for rollback."""

        if not isinstance(snapshot, StateSnapshot):
            raise ValueError("snapshot must be a StateSnapshot")
        if snapshot.target_invalidated:
            raise TargetReplaced()
        lifecycle = snapshot.requests.get(_TARGET_LIFECYCLE_KEY)
        if lifecycle is None:
            return ()
        if (
            lifecycle.get("target_id") != snapshot.target.target_id
            or lifecycle.get("binding_version") != snapshot.target.binding_version
            or lifecycle.get("physical_id_digest") != snapshot.target.physical_id_digest
            or lifecycle.get("scope") != snapshot.target.scope
        ):
            raise StateCorrupt()
        return tuple(lifecycle.get("observed_doc_ids", ()))

    def _service_mode(self) -> str:
        return "process" if self._process_local_service else "shared"

    def _validate_directory_separation(self) -> None:
        private_resolved = self.private_dir.resolve(strict=False)
        anchor_resolved = self.anchor_dir.resolve(strict=False)
        if anchor_resolved == private_resolved:
            raise ValueError("rollback anchor must be outside the private state directory")
        try:
            anchor_resolved.relative_to(private_resolved)
        except ValueError:
            pass
        else:
            raise ValueError("rollback anchor must be outside the private state directory")

        if not os.path.exists(str(self.private_dir)):
            return
        current = self.anchor_dir
        while True:
            if os.path.exists(str(current)):
                try:
                    same = os.path.samefile(str(current), str(self.private_dir))
                except OSError:
                    raise ValueError(
                        "rollback anchor physical separation cannot be verified"
                    ) from None
                if same:
                    raise ValueError(
                        "rollback anchor must be physically outside the private state directory"
                    )
            parent = current.parent
            if parent == current:
                return
            current = parent

    def _installation_binding(self) -> str:
        private_info = self._check_private_dir(self.private_dir, StateRecoveryRequired)
        anchor_info = self._check_private_dir(self.anchor_dir, StateRecoveryRequired)
        digest = hashlib.sha256()
        digest.update(b"onemem-installation-binding-v1\x00")
        if os.name != "nt" and (private_info.st_ino or anchor_info.st_ino):
            values = (
                private_info.st_dev,
                private_info.st_ino,
                anchor_info.st_dev,
                anchor_info.st_ino,
            )
            digest.update(b"stat\x00")
            for value in values:
                digest.update(str(value).encode("ascii"))
                digest.update(b"\x00")
        else:
            private_path = os.path.normcase(os.path.realpath(str(self.private_dir)))
            anchor_path = os.path.normcase(os.path.realpath(str(self.anchor_dir)))
            digest.update(b"path\x00")
            digest.update(private_path.encode("utf-8"))
            digest.update(b"\x00")
            digest.update(anchor_path.encode("utf-8"))
            digest.update(b"\x00")
        return "sha256:" + digest.hexdigest()

    def _witness_authority_id(self) -> Optional[str]:
        if self._process_local_service:
            return None
        resolver = getattr(self._continuity_witness, "authority_id", None)
        if not callable(resolver):
            raise ServiceOwnershipUnavailable()
        try:
            value = resolver()
            _validate_plain_text(value, 512, StateCorrupt)
        except Exception:
            raise ServiceOwnershipUnavailable() from None
        return value

    @staticmethod
    def _validate_service_descriptor(descriptor: int):
        try:
            info = os.fstat(descriptor)
        except OSError:
            raise StateCorrupt() from None
        if not stat.S_ISREG(info.st_mode):
            raise StateCorrupt()
        if os.name != "nt":
            if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
                raise InsecurePermissions()
            if stat.S_IMODE(info.st_mode) & 0o077:
                raise InsecurePermissions()
        return info

    @staticmethod
    def _read_service_descriptor(
        descriptor: int,
        io_lock: Optional[threading.Lock] = None,
    ) -> bytes:
        chunks = []
        total = 0
        pread = getattr(os, "pread", None)
        try:
            if callable(pread):
                offset = 0
                while True:
                    chunk = pread(descriptor, 4096, offset)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    offset += len(chunk)
                    total += len(chunk)
                    if total > 16 * 1024:
                        raise StateCorrupt()
            else:  # pragma: no cover - Windows
                def read_seek():
                    nonlocal total
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    while True:
                        chunk = os.read(descriptor, 4096)
                        if not chunk:
                            break
                        chunks.append(chunk)
                        total += len(chunk)
                        if total > 16 * 1024:
                            raise StateCorrupt()
                if io_lock is None:
                    read_seek()
                else:
                    with io_lock:
                        read_seek()
        except StateCorrupt:
            raise
        except OSError:
            raise StateCorrupt() from None
        return b"".join(chunks)

    def _service_path_matches(self, descriptor: int, identity: Tuple[int, int]) -> bool:
        try:
            path_info = os.lstat(str(self.service_path))
            held_info = os.fstat(descriptor)
        except OSError:
            return False
        return (
            stat.S_ISREG(path_info.st_mode)
            and path_info.st_dev == identity[0]
            and path_info.st_ino == identity[1]
            and held_info.st_dev == identity[0]
            and held_info.st_ino == identity[1]
        )

    def _lease_matches_installation(self, lease: _InstallationServiceLease) -> bool:
        if lease.invalidated or lease.descriptor < 0:
            return False
        if os.getpid() != lease.owner_pid:
            return False
        try:
            self._validate_service_descriptor(lease.descriptor)
            if self._installation_binding() != lease.installation_binding:
                return False
        except Exception:
            return False
        if not self._service_path_matches(lease.descriptor, lease.identity):
            return False
        try:
            return (
                self._read_service_descriptor(lease.descriptor, lease._io_lock)
                == lease.record_bytes
            )
        except Exception:
            return False

    def _detach_inherited_service_lease(self) -> None:
        lease = self._service_lease
        finalizer = self._service_finalizer
        self._service_compromised = True
        self._service_finalizer = None
        self._service_lease = None
        self._service_pid = None
        if finalizer is not None:
            finalizer.detach()
        if (
            lease is not None
            and lease.descriptor >= 0
            and lease.owner_pid != os.getpid()
        ):
            try:
                os.close(lease.descriptor)
            except OSError:
                pass
            lease.descriptor = -1

    def _lose_service_ownership(self, lease: _InstallationServiceLease) -> None:
        if lease.owner_pid != os.getpid():
            self._detach_inherited_service_lease()
            return
        lease.invalidated = True
        if lease.mode == "process" and lease.witness is not None:
            forget = getattr(lease.witness, "forget", None)
            if callable(forget):
                forget(lease.continuity_key)
        with self._service_state_lock:
            self._service_compromised = True
            finalizer = self._service_finalizer
            self._service_finalizer = None
            self._service_lease = None
            self._service_pid = None
        if finalizer is not None:
            finalizer()

    def _guard_directory_permissions(self) -> None:
        with self._service_state_lock:
            lease = self._service_lease
        if lease is None or os.getpid() != lease.owner_pid:
            return
        try:
            self._check_private_dir(self.private_dir, StateRecoveryRequired)
            self._check_private_dir(self.anchor_dir, StateRecoveryRequired)
        except InsecurePermissions:
            self._lose_service_ownership(lease)
            raise ServiceOwnershipUnavailable() from None

    def _acquire_service_lease(
        self,
        *,
        create: bool,
        installation_binding: str,
        witness_id: Optional[str],
    ) -> _InstallationServiceLease:
        mode = self._service_mode()
        flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        created = False
        descriptor = -1
        locked = False
        try:
            try:
                if create:
                    descriptor = os.open(
                        str(self.service_path),
                        flags | os.O_CREAT | os.O_EXCL,
                        0o600,
                    )
                    created = True
                else:
                    descriptor = os.open(str(self.service_path), flags)
            except FileExistsError:
                descriptor = os.open(str(self.service_path), flags)
            except FileNotFoundError:
                raise ServiceOwnershipUnavailable() from None
            except PermissionError:
                raise InsecurePermissions() from None
            except OSError:
                raise StateCorrupt() from None

            self._validate_service_descriptor(descriptor)
            if created:
                if not _try_service_lock(descriptor, exclusive=True):
                    raise ServiceOwnershipUnavailable()
                locked = True
                record = {
                    "format": _SERVICE_AUTHORITY_FORMAT,
                    "version": _SERVICE_AUTHORITY_VERSION,
                    "mode": mode,
                    "witness_id": witness_id,
                    "installation_binding": installation_binding,
                    "authority_id": _new_identifier("authority"),
                }
                raw = _encode_json(record)
                try:
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    view = memoryview(raw)
                    while view:
                        written = os.write(descriptor, view)
                        if written <= 0:
                            raise OSError("short service authority write")
                        view = view[written:]
                    os.fsync(descriptor)
                except OSError:
                    raise StateWriteError() from None
                if mode == "shared" and fcntl is not None:
                    if not _try_service_lock(descriptor, exclusive=False):
                        raise StateWriteError()
            else:
                exclusive = mode == "process"
                if not _try_service_lock(descriptor, exclusive=exclusive):
                    raise ServiceOwnershipUnavailable()
                locked = True
                raw = self._read_service_descriptor(descriptor)
                record = _parse_service_authority(raw)
                if (
                    record["mode"] != mode
                    or record["witness_id"] != witness_id
                    or record["installation_binding"] != installation_binding
                ):
                    raise ServiceOwnershipUnavailable()

            info = self._validate_service_descriptor(descriptor)
            identity = (info.st_dev, info.st_ino)
            if not self._service_path_matches(descriptor, identity):
                raise ServiceOwnershipUnavailable()
            return _InstallationServiceLease(
                descriptor,
                mode=mode,
                witness_id=witness_id,
                authority_id=record["authority_id"],
                installation_binding=installation_binding,
                continuity_key=installation_binding,
                record_bytes=raw,
                identity=identity,
                witness=self._continuity_witness if mode == "process" else None,
            )
        except Exception:
            if descriptor >= 0:
                if locked:
                    _release_service_lock(descriptor)
                os.close(descriptor)
            raise

    def _verify_service_ownership(self, *, required: bool) -> bool:
        if self._service_compromised:
            raise ServiceOwnershipUnavailable()
        if self._service_lease is not None and self._service_pid != os.getpid():
            self._detach_inherited_service_lease()
            raise ServiceOwnershipUnavailable()
        self._guard_directory_permissions()
        with self._service_state_lock:
            lease = self._service_lease
            if lease is not None and not self._lease_matches_installation(lease):
                matches = False
            else:
                matches = True
        if lease is None:
            if required:
                raise ServiceOwnershipUnavailable()
            return False
        if not matches:
            self._lose_service_ownership(lease)
            raise ServiceOwnershipUnavailable()
        return True

    def _ensure_service_ownership(self, *, create: bool = False) -> None:
        """Bind the store to the installation's single continuity authority."""

        self._guard_directory_permissions()
        self._validate_directory_separation()
        if self._verify_service_ownership(required=False):
            return

        self._check_private_dir(self.private_dir, StateRecoveryRequired)
        self._check_private_dir(self.anchor_dir, StateRecoveryRequired)
        installation_binding = self._installation_binding()
        mode = self._service_mode()
        witness_id = self._witness_authority_id()
        key = (installation_binding, mode)
        lost_lease: Optional[_InstallationServiceLease] = None
        with self._service_state_lock:
            if self._service_compromised:
                raise ServiceOwnershipUnavailable()
            lease = self._service_lease
            if lease is not None and not self._lease_matches_installation(lease):
                lost_lease = lease
            elif lease is None:
                with _SERVICE_LEASES_LOCK:
                    lease = _SERVICE_LEASES.get(key)
                    if lease is not None:
                        if (
                            lease.invalidated
                            or not self._lease_matches_installation(lease)
                        ):
                            lease.invalidated = True
                            raise ServiceOwnershipUnavailable()
                        if mode == "process":
                            if lease.witness is not self._continuity_witness:
                                raise ServiceOwnershipUnavailable()
                        elif lease.witness_id != witness_id:
                            raise ServiceOwnershipUnavailable()
                    else:
                        lease = self._acquire_service_lease(
                            create=create,
                            installation_binding=installation_binding,
                            witness_id=witness_id,
                        )
                        _SERVICE_LEASES[key] = lease
                    lease.references += 1
                    self._service_lease = lease
                    self._service_pid = os.getpid()
                    self._continuity_key = lease.continuity_key
                    finalizer = weakref.finalize(
                        self,
                        _release_service_lease,
                        key,
                        lease,
                    )
                    finalizer.atexit = False
                    self._service_finalizer = finalizer
        if lost_lease is not None:
            self._lose_service_ownership(lost_lease)
            raise ServiceOwnershipUnavailable()

    def close(self) -> None:
        """Release this store's in-process service-role reference."""

        if self._service_lease is not None and self._service_pid != os.getpid():
            self._detach_inherited_service_lease()
            return
        with self._service_state_lock:
            finalizer = self._service_finalizer
            self._service_finalizer = None
            self._service_lease = None
            self._service_pid = None
        if finalizer is not None:
            finalizer()

    @staticmethod
    def _path_exists(path: Path) -> bool:
        return os.path.lexists(str(path))

    def _check_private_dir(self, path: Path, missing_error: type) -> os.stat_result:
        try:
            info = os.lstat(str(path))
        except FileNotFoundError:
            raise missing_error() from None
        except PermissionError:
            raise InsecurePermissions() from None
        if not stat.S_ISDIR(info.st_mode):
            raise StateCorrupt()
        if os.name != "nt":
            if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
                raise InsecurePermissions()
            if stat.S_IMODE(info.st_mode) & 0o077:
                raise InsecurePermissions()
        return info

    def _ensure_private_dir(self, path: Path) -> None:
        if not self._path_exists(path):
            try:
                path.mkdir(mode=0o700, parents=True, exist_ok=False)
                if os.name != "nt":
                    os.chmod(path, 0o700)
            except FileExistsError:
                pass
            except OSError:
                raise InsecurePermissions() from None
        self._check_private_dir(path, InsecurePermissions)

    def _check_regular_file(self, path: Path, missing_error: type) -> os.stat_result:
        try:
            info = os.lstat(str(path))
        except FileNotFoundError:
            raise missing_error() from None
        except PermissionError:
            raise InsecurePermissions() from None
        if not stat.S_ISREG(info.st_mode):
            raise StateCorrupt()
        if os.name != "nt":
            if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
                raise InsecurePermissions()
            if stat.S_IMODE(info.st_mode) & 0o077:
                raise InsecurePermissions()
        return info

    def _read_private_file(self, path: Path, missing_error: type) -> bytes:
        self._check_regular_file(path, missing_error)
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(str(path), flags)
        except FileNotFoundError:
            raise missing_error() from None
        except PermissionError:
            raise InsecurePermissions() from None
        except OSError:
            raise StateCorrupt() from None
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise StateCorrupt()
            if os.name != "nt":
                if stat.S_IMODE(info.st_mode) & 0o077:
                    raise InsecurePermissions()
            chunks = []
            total = 0
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > 4 * 1024 * 1024:
                    raise StateCorrupt()
            return b"".join(chunks)
        except PermissionError:
            raise InsecurePermissions() from None
        finally:
            os.close(fd)

    @contextmanager
    def _lock(
        self,
        *,
        exclusive: bool,
        create: bool,
        deadline: Optional[float] = None,
    ) -> Iterator[None]:
        effective = effective_deadline(deadline=deadline)
        if effective is not None and time.monotonic() >= effective:
            raise StateAccessTimeout()
        read_only = not exclusive and not create and os.name != "nt"
        flags = (os.O_RDONLY if read_only else os.O_RDWR) | getattr(os, "O_NOFOLLOW", 0)
        if create:
            flags |= os.O_CREAT
            self._ensure_private_dir(self.private_dir)
        try:
            fd = os.open(str(self.lock_path), flags, 0o600)
        except FileNotFoundError:
            raise StateRecoveryRequired() from None
        except PermissionError:
            raise InsecurePermissions() from None
        except OSError:
            raise StateCorrupt() from None
        locked = False
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise StateCorrupt()
            if os.name != "nt":
                if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
                    raise InsecurePermissions()
                if stat.S_IMODE(info.st_mode) & 0o077:
                    raise InsecurePermissions()
            if fcntl is not None:
                try:
                    operation = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
                    if effective is None:
                        fcntl.flock(fd, operation)
                    else:
                        while True:
                            try:
                                fcntl.flock(fd, operation | fcntl.LOCK_NB)
                                break
                            except BlockingIOError:
                                remaining = effective - time.monotonic()
                                if remaining <= 0:
                                    raise StateAccessTimeout() from None
                                time.sleep(min(0.01, remaining))
                except StateAccessTimeout:
                    raise
                except OSError:
                    raise (StateWriteError if exclusive or create else StateCorrupt)() from None
                locked = True
            elif msvcrt is not None:  # pragma: no cover - Windows
                while True:
                    try:
                        os.lseek(fd, 0, os.SEEK_SET)
                        if effective is None:
                            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                        else:
                            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        locked = True
                        break
                    except OSError:
                        if effective is not None:
                            remaining = effective - time.monotonic()
                            if remaining <= 0:
                                raise StateAccessTimeout() from None
                            time.sleep(min(0.01, remaining))
                            continue
                        time.sleep(0.05)
            if effective is not None and time.monotonic() >= effective:
                raise StateAccessTimeout()
            yield
        finally:
            if locked:
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                elif msvcrt is not None:  # pragma: no cover - Windows
                    try:
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
            os.close(fd)

    def _verify_anchor(
        self,
        state: Dict[str, Any],
        state_bytes: bytes,
        anchor: Dict[str, Any],
    ) -> None:
        if (
            anchor["installation_id"] != state["installation"]["installation_id"]
            or anchor["state_id"] != state["state_id"]
        ):
            raise StateRollbackDetected()
        state_epoch = state["epoch"]
        anchor_epoch = anchor["committed_epoch"]
        if state_epoch < anchor_epoch:
            raise StateRollbackDetected()
        if state_epoch > anchor_epoch:
            raise StateRecoveryRequired()
        digest = "sha256:" + hashlib.sha256(state_bytes).hexdigest()
        if not hmac.compare_digest(digest, anchor["state_digest"]):
            raise StateRollbackDetected()

    def _verify_continuity(self, state: Dict[str, Any]) -> None:
        state_id = state["state_id"]
        epoch = state["epoch"]
        try:
            observed = self._continuity_witness.observe(self._continuity_key)
        except Exception:
            raise StateRecoveryRequired() from None
        if observed is None:
            # A fresh initialized state carries no usable credential.  An
            # existing state with any device or request history cannot prove
            # that it is not an older snapshot when the witness has no entry.
            if state["devices"] or state["grants"] or state["requests"] or epoch != 1:
                raise StateRecoveryRequired()
            return
        if (
            type(observed) is not tuple
            or len(observed) != 2
            or type(observed[0]) is not str
            or not observed[0]
            or type(observed[1]) is not int
            or isinstance(observed[1], bool)
            or observed[1] < 1
        ):
            raise StateRecoveryRequired()
        if observed[0] != state_id:
            raise StateRollbackDetected()
        if observed[1] > epoch:
            raise StateRollbackDetected()
        if observed[1] < epoch:
            raise StateRecoveryRequired()

    def _verify_empty_continuity(self) -> None:
        try:
            observed = self._continuity_witness.observe(self._continuity_key)
        except Exception:
            raise StateRecoveryRequired() from None
        if observed is not None:
            raise StateRecoveryRequired()

    def _advance_continuity(self, state: Dict[str, Any], *, generation_change: bool = False) -> None:
        try:
            if generation_change:
                self._continuity_witness.replace(
                    self._continuity_key,
                    state["state_id"],
                    state["epoch"],
                )
            else:
                self._continuity_witness.advance(
                    self._continuity_key,
                    state["state_id"],
                    state["epoch"],
                )
        except StateRollbackDetected:
            raise StateRecoveryRequired() from None
        except Exception:
            raise StateWriteError() from None

    def _read_locked(self) -> Tuple[Dict[str, Any], bytes, bytes]:
        self._check_private_dir(self.private_dir, StateRecoveryRequired)
        self._check_private_dir(self.anchor_dir, StateRecoveryRequired)
        state_bytes = self._read_private_file(self.state_path, StateRecoveryRequired)
        state = _parse_state(state_bytes)
        anchor_bytes = self._read_private_file(self.anchor_path, StateRecoveryRequired)
        anchor = _parse_anchor(anchor_bytes)
        self._verify_anchor(state, state_bytes, anchor)
        self._verify_continuity(state)
        return state, state_bytes, anchor_bytes

    def read(self, *, deadline: Optional[float] = None) -> StateSnapshot:
        """Open and validate a snapshot without creating or repairing files."""

        self._guard_directory_permissions()
        effective = effective_deadline(deadline=deadline)
        state_exists = self._path_exists(self.state_path)
        anchor_exists = self._path_exists(self.anchor_path)
        if not state_exists and not anchor_exists:
            raise StateNotEnabled()
        if not self._path_exists(self.private_dir):
            raise StateRecoveryRequired()
        self._check_private_dir(self.private_dir, StateRecoveryRequired)
        if not state_exists:
            raise StateRecoveryRequired()
        if not self._path_exists(self.lock_path):
            raise StateRecoveryRequired()
        self._ensure_service_ownership()
        with self._lock(exclusive=False, create=False, deadline=effective):
            self._verify_service_ownership(required=True)
            state, _state_bytes, _anchor_bytes = self._read_locked()
            self._verify_service_ownership(required=True)
            if effective is not None and time.monotonic() >= effective:
                raise StateAccessTimeout()
            return _snapshot(state)

    def read_verified(self, *, deadline: Optional[float] = None) -> StateSnapshot:
        """Read state only after proving the physical target is still bound."""

        snapshot = self.read(deadline=deadline)
        self.verify_target(snapshot, deadline=deadline)
        return snapshot

    def commit_delivery(
        self,
        validate: Callable[[StateSnapshot], Any],
        *,
        deadline: Optional[float] = None,
    ) -> Any:
        """Order local authorization validation with the delivery commitment.

        The shared state lock is held only while ``validate`` performs local,
        bounded checks.  Revocation uses the exclusive lock, so either a
        revocation commits first and this check sees it, or this check commits
        first and the response is already ordered as in-transit.  Network
        reads and socket writes must happen outside this method.
        """

        self._guard_directory_permissions()
        effective = effective_deadline(deadline=deadline)
        state_exists = self._path_exists(self.state_path)
        anchor_exists = self._path_exists(self.anchor_path)
        if not state_exists and not anchor_exists:
            raise StateNotEnabled()
        if not self._path_exists(self.private_dir):
            raise StateRecoveryRequired()
        self._check_private_dir(self.private_dir, StateRecoveryRequired)
        if not state_exists:
            raise StateRecoveryRequired()
        if not self._path_exists(self.lock_path):
            raise StateRecoveryRequired()
        self._ensure_service_ownership()
        with self._lock(exclusive=False, create=False, deadline=effective):
            self._verify_service_ownership(required=True)
            state, _state_bytes, _anchor_bytes = self._read_locked()
            self._verify_service_ownership(required=True)
            if effective is not None and time.monotonic() >= effective:
                raise StateAccessTimeout()
            value = validate(_snapshot(state))
            self._verify_service_ownership(required=True)
            if effective is not None and time.monotonic() >= effective:
                raise StateAccessTimeout()
            return value

    def _resolve_target_identity(self, *, deadline: Optional[float] = None) -> TargetIdentity:
        if self._target_provider is None:
            raise TargetIdentityUnavailable()
        effective = effective_deadline(deadline=deadline)
        if effective is not None and time.monotonic() >= effective:
            raise TargetIdentityUnavailable()
        try:
            resolve_until = getattr(self._target_provider, "resolve_until", None)
            if effective is not None and callable(resolve_until):
                identity = resolve_until(effective)
            else:
                identity = self._target_provider()
        except TargetReplaced:
            raise
        except Exception:
            raise TargetIdentityUnavailable() from None
        if not isinstance(identity, TargetIdentity):
            raise TargetIdentityUnavailable()
        if effective is not None and time.monotonic() >= effective:
            raise TargetIdentityUnavailable()
        return identity

    def _verify_bound_target(
        self,
        backend: str,
        scope: str,
        physical_digest: str,
        *,
        deadline: Optional[float] = None,
    ) -> None:
        identity = self._resolve_target_identity(deadline=deadline)
        self._verify_identity_against_bound(backend, scope, physical_digest, identity)

    @staticmethod
    def _verify_identity_against_bound(
        backend: str,
        scope: str,
        physical_digest: str,
        identity: TargetIdentity,
    ) -> None:
        if not isinstance(identity, TargetIdentity):
            raise TargetIdentityUnavailable()
        if backend != identity.backend:
            raise TargetBackendMismatch()
        if scope != identity.scope:
            raise TargetScopeMismatch()
        expected_digest = _physical_id_digest(identity.backend, identity.physical_id)
        if not hmac.compare_digest(physical_digest, expected_digest):
            raise TargetReplaced()

    def capture_target_identity(
        self,
        *,
        snapshot: Optional[StateSnapshot] = None,
    ) -> TargetIdentity:
        """Resolve the target identity without holding the state lock.

        Callers that need a target check during a transaction must resolve the
        identity first, then compare that immutable result with the candidate
        state under the lock.  This keeps slow network or filesystem target
        lookups outside authorization write locks.
        """

        try:
            return self._resolve_target_identity()
        except TargetReplaced:
            # Only invalidate the binding observed before the provider call.
            if snapshot is not None:
                self._persist_target_invalidation(snapshot)
            raise

    def verify_resolved_target(
        self,
        snapshot: StateSnapshot,
        identity: TargetIdentity,
    ) -> TargetRecord:
        """Compare an already-resolved identity without doing I/O."""

        if snapshot.target_invalidated:
            raise TargetReplaced()
        try:
            self._verify_identity_against_bound(
                snapshot.target.backend,
                snapshot.target.scope,
                snapshot.target.physical_id_digest,
                identity,
            )
        except TargetReplaced:
            self._persist_target_invalidation(snapshot)
            raise
        return snapshot.target

    def verify_target(
        self,
        snapshot: Optional[StateSnapshot] = None,
        *,
        deadline: Optional[float] = None,
    ) -> TargetRecord:
        """Compare the current physical target with the persisted binding."""

        if self._target_provider is None:
            raise TargetIdentityUnavailable()
        current = snapshot or self.read()
        if current.target_invalidated:
            raise TargetReplaced()
        try:
            self._verify_bound_target(
                current.target.backend,
                current.target.scope,
                current.target.physical_id_digest,
                deadline=deadline,
            )
        except TargetReplaced:
            self._persist_target_invalidation(current)
            raise
        return current.target

    def verify_target_state(self, state: Mapping[str, Any]) -> None:
        """Compatibility helper that resolves and compares a raw candidate.

        This helper may perform target I/O and therefore must not be called
        from inside an authorization write transaction.  Transaction callbacks
        use :meth:`verify_resolved_target_state` with an identity resolved
        before taking the lock.
        """

        if type(state) is not dict or type(state.get("target")) is not dict:
            raise StateCorrupt()
        target = state["target"]
        lifecycle = state.get("requests", {}).get(_TARGET_LIFECYCLE_KEY)
        if lifecycle is not None and lifecycle["invalidated_at"] is not None:
            raise TargetReplaced()
        snapshot = _snapshot(state)
        try:
            self._verify_bound_target(
                target["backend"],
                target["scope"],
                target["physical_id_digest"],
            )
        except TargetReplaced:
            self._persist_target_invalidation(snapshot)
            raise
        except KeyError:
            raise StateCorrupt() from None

    def verify_resolved_target_state(
        self,
        state: Mapping[str, Any],
        identity: TargetIdentity,
    ) -> None:
        """Compare an immutable target identity with a locked transaction state."""

        if type(state) is not dict or type(state.get("target")) is not dict:
            raise StateCorrupt()
        target = state["target"]
        lifecycle = state.get("requests", {}).get(_TARGET_LIFECYCLE_KEY)
        if lifecycle is not None and lifecycle["invalidated_at"] is not None:
            raise TargetReplaced()
        try:
            self._verify_identity_against_bound(
                target["backend"],
                target["scope"],
                target["physical_id_digest"],
                identity,
            )
        except KeyError:
            raise StateCorrupt() from None

    def observe_target_rows(
        self,
        snapshot: StateSnapshot,
        observed_rows: Mapping[str, str],
        *,
        observed_doc_ids: Iterable[str],
        present_prior_row_hashes: Iterable[str],
    ) -> bool:
        """Record opaque row fingerprints and reject deleted-row resurrection.

        A normal update keeps the same hashed row identity and therefore does
        not invalidate the binding when its content is edited or reverted.  A
        row is tombstoned only when the same read transaction proves that its
        known document ID no longer exists in ``docs``.  Reappearance of that
        same identity/content is a rollback signal and permanently invalidates
        the current binding until the owner performs a controlled rebind.

        Tracking is intentionally bounded.  Above the private-state budget the
        source does not maintain a partial history; that recovery boundary is
        resolved through the same explicit owner rebind.

        Returns ``False`` instead of silently accepting a stale SQLite
        snapshot when another scan has advanced the observation revision.
        """

        if not isinstance(snapshot, StateSnapshot):
            raise ValueError("snapshot must be a StateSnapshot")
        if not isinstance(observed_rows, Mapping) or len(observed_rows) > _TARGET_OBSERVATION_LIMIT:
            return True
        current_rows = dict(observed_rows)
        _validate_digest_mapping(current_rows, _TARGET_OBSERVATION_LIMIT)
        if not isinstance(observed_doc_ids, (list, tuple)):
            raise ValueError("observed_doc_ids must be a sequence")
        current_doc_ids = list(observed_doc_ids)
        if (
            len(current_doc_ids) != len(current_rows)
            or len(current_doc_ids) > _TARGET_OBSERVATION_LIMIT
            or len(set(current_doc_ids)) != len(current_doc_ids)
        ):
            raise ValueError("observed_doc_ids does not match observed_rows")
        for doc_id in current_doc_ids:
            if (
                type(doc_id) is not str
                or not doc_id
                or len(doc_id) > 256
                or any(ord(char) < 32 or ord(char) == 127 for char in doc_id)
            ):
                raise ValueError("invalid observed document id")
        present_hashes = set(present_prior_row_hashes)
        if (
            len(present_hashes) > _TARGET_OBSERVATION_LIMIT
            or any(
                type(digest) is not str or _HEX64_RE.fullmatch(digest) is None
                for digest in present_hashes
            )
        ):
            raise ValueError("invalid present row hashes")
        if snapshot.target_invalidated:
            raise TargetReplaced()
        self._guard_directory_permissions()
        state_exists = self._path_exists(self.state_path)
        anchor_exists = self._path_exists(self.anchor_path)
        if not state_exists and not anchor_exists:
            raise StateNotEnabled()
        if not self._path_exists(self.private_dir):
            raise StateRecoveryRequired()
        self._check_private_dir(self.private_dir, StateRecoveryRequired)
        if not state_exists:
            raise StateRecoveryRequired()
        if not self._path_exists(self.lock_path):
            raise StateRecoveryRequired()
        self._ensure_service_ownership()
        with self._lock(exclusive=True, create=False):
            self._verify_service_ownership(required=True)
            state, original_state, _anchor = self._read_locked()
            if not self._lifecycle_target_matches(state, snapshot):
                raise TargetReplaced()
            lifecycle = self._lifecycle_for_state(state)
            if lifecycle is not None and lifecycle["invalidated_at"] is not None:
                raise TargetReplaced()
            if lifecycle is not None:
                if lifecycle["observation_revision"] != snapshot.target_observation_revision:
                    # A concurrent scan already recorded a newer observation.
                    # Reject this snapshot so the source can retry with fresh
                    # state and a new SQLite transaction.
                    return False
            transaction_now = self._now()
            old_rows = {} if lifecycle is None else lifecycle["observed_rows"]
            deleted_rows = [] if lifecycle is None else lifecycle["deleted_rows"]
            old_doc_ids = [] if lifecycle is None else lifecycle["observed_doc_ids"]

            deleted_pairs = {
                (item[0], item[1])
                for item in deleted_rows
            }
            resurrection = any(
                (row_id, content_digest) in deleted_pairs
                for row_id, content_digest in current_rows.items()
            )
            if resurrection:
                candidate = copy.deepcopy(state)
                self._mark_target_invalidated(
                    candidate,
                    reason="rollback",
                    now=transaction_now,
                )
                candidate["epoch"] = state["epoch"] + 1
                candidate["updated_at"] = _format_utc(transaction_now)
                _validate_state(candidate)
                self._verify_service_ownership(required=True)
                self._commit(candidate, original_state=original_state)
                raise TargetReplaced()

            next_deleted = [list(item) for item in deleted_rows]
            for row_id, content_digest in old_rows.items():
                if row_id not in current_rows and row_id not in present_hashes:
                    pair = (row_id, content_digest)
                    if pair not in deleted_pairs:
                        next_deleted.append([row_id, content_digest])
                        deleted_pairs.add(pair)
            while len(next_deleted) > _TARGET_TOMBSTONE_LIMIT:
                next_deleted.pop(0)

            if (
                old_rows == current_rows
                and deleted_rows == next_deleted
                and old_doc_ids == current_doc_ids
            ):
                return True
            candidate = copy.deepcopy(state)
            candidate_lifecycle = self._lifecycle_for_state(candidate, create=True)
            assert candidate_lifecycle is not None
            candidate_lifecycle["observation_revision"] = (
                (0 if lifecycle is None else lifecycle["observation_revision"]) + 1
            )
            candidate_lifecycle["observed_doc_ids"] = current_doc_ids
            candidate_lifecycle["observed_rows"] = current_rows
            candidate_lifecycle["deleted_rows"] = next_deleted
            candidate["epoch"] = state["epoch"] + 1
            candidate["updated_at"] = _format_utc(transaction_now)
            _validate_state(candidate)
            self._verify_service_ownership(required=True)
            self._commit(candidate, original_state=original_state)
            return True

    def _fresh_state(self, identity: TargetIdentity, now: datetime) -> Dict[str, Any]:
        state_id = _new_identifier("sta")
        installation_id = _new_identifier("ins")
        target_id = _new_identifier("tgt")
        timestamp = _format_utc(now)
        return {
            "schema_version": SCHEMA_VERSION,
            "state_id": state_id,
            "installation": {
                "record_version": RECORD_VERSION,
                "installation_id": installation_id,
                "owner_id": installation_id,
                "created_at": timestamp,
            },
            "target": {
                "record_version": RECORD_VERSION,
                "target_id": target_id,
                "installation_id": installation_id,
                "backend": identity.backend,
                "physical_id_digest": _physical_id_digest(identity.backend, identity.physical_id),
                "scope": identity.scope,
                "binding_version": 1,
                "bound_at": timestamp,
            },
            "devices": {},
            "grants": {},
            "requests": {},
            "epoch": 1,
            "updated_at": timestamp,
        }

    def _anchor_for(self, state: Dict[str, Any], state_bytes: bytes) -> Dict[str, Any]:
        return {
            "format": _ANCHOR_FORMAT,
            "version": ANCHOR_VERSION,
            "installation_id": state["installation"]["installation_id"],
            "state_id": state["state_id"],
            "committed_epoch": state["epoch"],
            "state_digest": "sha256:" + hashlib.sha256(state_bytes).hexdigest(),
        }

    def _cleanup_stale_temps(self, directory: Path, filename: str) -> None:
        pattern = f".{filename}.*.tmp"
        try:
            candidates = list(directory.glob(pattern))
        except OSError:
            return
        for candidate in candidates:
            try:
                info = os.lstat(str(candidate))
                if stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
                    candidate.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass

    def _stage_temp(self, directory: Path, filename: str, data: bytes) -> Path:
        self._ensure_private_dir(directory)
        path = directory / f".{filename}.{os.getpid()}.{secrets.token_hex(8)}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(path), flags, 0o600)
        try:
            with os.fdopen(fd, "wb", closefd=True) as handle:
                fd = -1
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            if os.name != "nt":
                os.chmod(path, 0o600)
            return path
        except Exception:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
            try:
                path.unlink()
            except OSError:
                pass
            raise

    def _fsync_directory(self, directory: Path) -> None:
        if os.name == "nt":
            return
        try:
            fd = os.open(str(directory), os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(fd)
        except OSError:
            pass
        finally:
            os.close(fd)

    def _restore_file(self, path: Path, data: bytes) -> None:
        temporary = self._stage_temp(path.parent, path.name, data)
        try:
            os.replace(str(temporary), str(path))
            temporary = None
        finally:
            if temporary is not None:
                try:
                    temporary.unlink()
                except OSError:
                    pass

    def _commit(
        self,
        state: Dict[str, Any],
        original_state: Optional[bytes],
        *,
        generation_change: bool = False,
    ) -> StateSnapshot:
        state_bytes = _encode_json(state)
        anchor = self._anchor_for(state, state_bytes)
        anchor_bytes = _encode_json(anchor)
        state_tmp: Optional[Path] = None
        anchor_tmp: Optional[Path] = None
        state_replaced = False
        anchor_replaced = False
        try:
            self._cleanup_stale_temps(self.private_dir, _STATE_FILENAME)
            self._cleanup_stale_temps(self.anchor_dir, _ANCHOR_FILENAME)
            state_tmp = self._stage_temp(self.private_dir, _STATE_FILENAME, state_bytes)
            anchor_tmp = self._stage_temp(self.anchor_dir, _ANCHOR_FILENAME, anchor_bytes)
            os.replace(str(state_tmp), str(self.state_path))
            state_tmp = None
            state_replaced = True
            os.replace(str(anchor_tmp), str(self.anchor_path))
            anchor_tmp = None
            anchor_replaced = True
            self._fsync_directory(self.private_dir)
            self._fsync_directory(self.anchor_dir)
            self._advance_continuity(state, generation_change=generation_change)
            return _snapshot(state)
        except OSError:
            if state_replaced and not anchor_replaced:
                if original_state is None:
                    try:
                        self.state_path.unlink()
                    except OSError:
                        pass
                else:
                    try:
                        self._restore_file(self.state_path, original_state)
                    except (OSError, StateWriteError):
                        pass
            if state_tmp is not None:
                try:
                    state_tmp.unlink()
                except OSError:
                    pass
            if anchor_tmp is not None:
                try:
                    anchor_tmp.unlink()
                except OSError:
                    pass
            raise StateWriteError() from None

    def initialize(self) -> StateSnapshot:
        """Explicitly enable a new installation with no application permissions."""

        self._guard_directory_permissions()
        state_exists = self._path_exists(self.state_path)
        anchor_exists = self._path_exists(self.anchor_path)
        if state_exists and anchor_exists:
            raise AlreadyInitialized()
        if state_exists or anchor_exists:
            raise StateRecoveryRequired()
        if self._path_exists(self.private_dir):
            self._check_private_dir(self.private_dir, InsecurePermissions)
        if self._path_exists(self.anchor_dir):
            self._check_private_dir(self.anchor_dir, InsecurePermissions)

        identity = self._resolve_target_identity()
        now = self._now()
        self._ensure_private_dir(self.private_dir)
        self._validate_directory_separation()
        self._ensure_private_dir(self.anchor_dir)
        self._validate_directory_separation()
        self._ensure_service_ownership(create=True)
        with self._lock(exclusive=True, create=True):
            self._verify_service_ownership(required=True)
            if self._path_exists(self.state_path) and self._path_exists(self.anchor_path):
                raise AlreadyInitialized()
            if self._path_exists(self.state_path) or self._path_exists(self.anchor_path):
                raise StateRecoveryRequired()
            self._verify_empty_continuity()
            state = self._fresh_state(identity, now)
            _validate_state(state)
            self._verify_service_ownership(required=True)
            return self._commit(state, original_state=None)

    def _mutation_now(self, now: Optional[datetime]) -> datetime:
        return self._now(now)

    def _run_transaction(
        self,
        expected_epoch: int,
        change: Callable[[Dict[str, Any], datetime], Any],
        *,
        now: Optional[datetime] = None,
    ) -> MutationResult:
        expected_epoch = _check_epoch_argument(expected_epoch)
        if not self._path_exists(self.state_path):
            if self._path_exists(self.anchor_path):
                raise StateRecoveryRequired()
            raise StateNotEnabled()
        if not self._path_exists(self.lock_path):
            raise StateRecoveryRequired()
        self._ensure_service_ownership()
        with self._lock(exclusive=True, create=False):
            self._verify_service_ownership(required=True)
            state, original_state, _anchor = self._read_locked()
            if state["epoch"] != expected_epoch:
                raise StateConflict(expected_epoch, state["epoch"])
            transaction_now = self._mutation_now(now)
            candidate = copy.deepcopy(state)
            try:
                result = change(candidate, transaction_now)
            except TargetReplaced:
                # The target was confirmed to be different from the binding.
                # Commit only the private invalidation marker before returning
                # the original failure, so a later restoration of the old
                # database cannot make the binding valid again.
                existing = self._lifecycle_for_state(state)
                if existing is not None and existing["invalidated_at"] is not None:
                    raise
                invalidated = copy.deepcopy(state)
                self._mark_target_invalidated(
                    invalidated,
                    reason="replaced",
                    now=transaction_now,
                )
                invalidated["epoch"] = expected_epoch + 1
                invalidated["updated_at"] = _format_utc(transaction_now)
                _validate_state(invalidated)
                self._verify_service_ownership(required=True)
                self._commit(invalidated, original_state=original_state)
                raise
            _assert_core_unchanged(state, candidate)
            candidate["epoch"] = expected_epoch + 1
            candidate["updated_at"] = _format_utc(transaction_now)
            _validate_state(candidate)
            self._verify_service_ownership(required=True)
            snapshot = self._commit(candidate, original_state=original_state)
            return MutationResult(snapshot=snapshot, value=result)

    def mutate(
        self,
        expected_epoch: int,
        change: Callable[[MutableMapping[str, Any]], Any],
        *,
        now: Optional[datetime] = None,
    ) -> MutationResult:
        """Apply one trusted internal change under the cross-process lock.

        ``change`` receives the mutable raw candidate while the lock is held.
        The installation and target binding cannot be changed here.  A raised
        exception discards the candidate.  The sole exception is a confirmed
        ``TargetReplaced``: a fresh copy of the original state commits only the
        persistent invalidation marker before the failure is re-raised.
        """

        return self._run_transaction(expected_epoch, lambda state, _now: change(state), now=now)

    def add_device_to_state(
        self,
        state: MutableMapping[str, Any],
        *,
        label: str,
        token: str,
        owner_id: Optional[str] = None,
        redeemed_at: Optional[datetime] = None,
        now: Optional[datetime] = None,
    ) -> DeviceRecord:
        """Add one zero-permission device inside a ``mutate`` transaction.

        T02 uses this helper when consuming a pairing and registering its
        device change together.  Calling it does not lock or persist by itself.
        """

        label = _validate_label(label)
        token = _validate_token(token)
        effective_now = _format_utc(self._now(redeemed_at if redeemed_at is not None else now))
        installation = state["installation"]
        installation_id = installation["installation_id"]
        if owner_id is None:
            owner_id = installation["owner_id"]
        _validate_plain_text(owner_id, 128, InvalidOwner)
        if owner_id != installation["owner_id"]:
            raise InvalidOwner()
        digest = _credential_digest(token)
        for existing in state["devices"].values():
            if hmac.compare_digest(existing["token_digest"], digest):
                raise InvalidCredential()
        device_id = _new_identifier("dev")
        redeemed = _parse_utc(effective_now)
        expires = _format_utc(redeemed + DEVICE_LIFETIME)
        raw = {
            "record_version": RECORD_VERSION,
            "device_id": device_id,
            "installation_id": installation_id,
            "owner_id": owner_id,
            "label": label,
            "token_digest": digest,
            "redeemed_at": effective_now,
            "expires_at": expires,
            "revoked_at": None,
            "revocation_version": None,
        }
        state["devices"][device_id] = raw
        return _device_from_raw(raw)

    def register_device(
        self,
        expected_epoch: int,
        *,
        label: str,
        token: str,
        owner_id: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> DeviceRecord:
        """Register a synthetic or newly redeemed device with no read grants."""

        def change(state: MutableMapping[str, Any], transaction_now: datetime) -> DeviceRecord:
            return self.add_device_to_state(
                state,
                label=label,
                token=token,
                owner_id=owner_id,
                redeemed_at=transaction_now,
            )

        return self._run_transaction(expected_epoch, change, now=now).value

    def rename_device(
        self,
        expected_epoch: int,
        device_id: str,
        label: str,
        *,
        now: Optional[datetime] = None,
    ) -> DeviceRecord:
        """Change a device's display label without creating any permission."""

        label = _validate_label(label)

        def change(state: MutableMapping[str, Any], _now: datetime) -> DeviceRecord:
            raw = state["devices"].get(device_id)
            if raw is None:
                raise DeviceNotFound()
            raw["label"] = label
            return _device_from_raw(raw)

        return self._run_transaction(expected_epoch, change, now=now).value

    def revoke_device(
        self,
        expected_epoch: int,
        device_id: str,
        *,
        invalidator: Optional[Callable[[Dict[str, Any], str, str, int], None]] = None,
        now: Optional[datetime] = None,
    ) -> DeviceRecord:
        """Revoke one device, invoking T03's child invalidation in the same lock.

        A repeated revocation is idempotent: it returns the already revoked
        record without advancing the epoch or rerunning ``invalidator``.  The
        invalidator, when supplied, receives the candidate state, device ID,
        UTC revocation timestamp and the new monotonic version.  It may update
        the reserved ``grants`` and ``requests`` mappings before validation and
        commit; an exception discards the whole transaction.
        """

        expected_epoch = _check_epoch_argument(expected_epoch)
        if not self._path_exists(self.state_path):
            if self._path_exists(self.anchor_path):
                raise StateRecoveryRequired()
            raise StateNotEnabled()
        if not self._path_exists(self.lock_path):
            raise StateRecoveryRequired()
        self._ensure_service_ownership()
        with self._lock(exclusive=True, create=False):
            self._verify_service_ownership(required=True)
            state, original_state, _anchor = self._read_locked()
            raw = state["devices"].get(device_id)
            if raw is None:
                raise DeviceNotFound()
            current_epoch = state["epoch"]
            if raw["revoked_at"] is not None:
                if expected_epoch > current_epoch:
                    raise StateConflict(expected_epoch, current_epoch)
                return _device_from_raw(raw)
            if expected_epoch != current_epoch:
                raise StateConflict(expected_epoch, current_epoch)
            transaction_now = self._mutation_now(now)
            revoked_at_text = _format_utc(transaction_now)
            new_version = expected_epoch + 1
            candidate = copy.deepcopy(state)
            candidate["devices"][device_id]["revoked_at"] = revoked_at_text
            candidate["devices"][device_id]["revocation_version"] = new_version
            candidate["epoch"] = new_version
            candidate["updated_at"] = revoked_at_text
            if invalidator is not None:
                invalidator(candidate, device_id, revoked_at_text, new_version)
            _assert_core_unchanged(state, candidate)
            candidate["epoch"] = new_version
            candidate["updated_at"] = revoked_at_text
            _validate_state(candidate)
            self._verify_service_ownership(required=True)
            snapshot = self._commit(candidate, original_state=original_state)
            return snapshot.devices[device_id]

    def rebind_target(
        self,
        expected_epoch: int,
        *,
        now: Optional[datetime] = None,
    ) -> TargetRecord:
        """Rotate target identity after an owner-verified storage change.

        This is a trusted local owner action, not an HTTP control.  It always
        issues a new target ID and increments ``binding_version``, clearing
        every reserved grant and request in the same atomic transaction.  A
        device registration is installation-scoped and remains valid with no
        application permission; T03 must compare grant binding versions too.
        """

        expected_epoch = _check_epoch_argument(expected_epoch)
        if not self._path_exists(self.state_path):
            if self._path_exists(self.anchor_path):
                raise StateRecoveryRequired()
            raise StateNotEnabled()
        if not self._path_exists(self.lock_path):
            raise StateRecoveryRequired()
        self._ensure_service_ownership()
        identity = self._resolve_target_identity()
        with self._lock(exclusive=True, create=False):
            self._verify_service_ownership(required=True)
            state, original_state, _anchor = self._read_locked()
            if state["epoch"] != expected_epoch:
                raise StateConflict(expected_epoch, state["epoch"])
            transaction_now = self._now(now)
            candidate = copy.deepcopy(state)
            target = candidate["target"]
            target["target_id"] = _new_identifier("tgt")
            target["backend"] = identity.backend
            target["physical_id_digest"] = _physical_id_digest(identity.backend, identity.physical_id)
            target["scope"] = identity.scope
            target["binding_version"] = target["binding_version"] + 1
            target["bound_at"] = _format_utc(transaction_now)
            candidate["grants"] = {}
            candidate["requests"] = {}
            candidate["epoch"] = expected_epoch + 1
            candidate["updated_at"] = _format_utc(transaction_now)
            _validate_state(candidate)
            self._verify_service_ownership(required=True)
            snapshot = self._commit(candidate, original_state=original_state)
            return snapshot.target

    def device_status(self, device_id: str, *, at: Optional[datetime] = None) -> str:
        snapshot = self.read()
        raw = snapshot.devices.get(device_id)
        if raw is None:
            raise DeviceNotFound()
        if raw.revoked_at is not None:
            return "revoked"
        now = self._now(at)
        if now < raw.redeemed_at:
            return "not_yet_valid"
        if now >= raw.expires_at:
            return "expired"
        return "active"

    def validate_device(
        self,
        device_id: str,
        *,
        at: Optional[datetime] = None,
        verify_target: bool = False,
    ) -> DeviceRecord:
        snapshot = self.read()
        raw = snapshot.devices.get(device_id)
        if raw is None:
            raise DeviceNotFound()
        if verify_target:
            self.verify_target(snapshot)
        if raw.revoked_at is not None:
            raise DeviceRevoked()
        now = self._now(at)
        if now < raw.redeemed_at:
            raise DeviceNotYetValid()
        if now >= raw.expires_at:
            raise DeviceExpired()
        return raw

    def authenticate_device(
        self,
        token: str,
        *,
        at: Optional[datetime] = None,
        verify_target: bool = False,
    ) -> DeviceRecord:
        """Resolve a device token without storing or echoing the raw value."""

        if type(token) is not str:
            raise AuthenticationError()
        try:
            raw_token = token.encode("utf-8")
        except UnicodeEncodeError:
            raise AuthenticationError() from None
        if len(raw_token) > 4096:
            raise AuthenticationError()
        digest = _credential_digest(token)
        snapshot = self.read()
        matched: Optional[DeviceRecord] = None
        for raw in snapshot.devices.values():
            if hmac.compare_digest(raw.token_digest, digest):
                matched = raw
                break
        if matched is None:
            raise AuthenticationError()
        if verify_target:
            self.verify_target(snapshot)
        if matched.revoked_at is not None:
            raise DeviceRevoked()
        now = self._now(at)
        if now < matched.redeemed_at:
            raise DeviceNotYetValid()
        if now >= matched.expires_at:
            raise DeviceExpired()
        return matched

    def reset_for_recovery(self, *, confirm_rebind: bool = False) -> StateSnapshot:
        """Controlled recovery: issue fresh identities and void all old devices.

        This is for an owner acting through a trusted local channel after a
        corrupt file, missing anchor or proven rollback.  It never trusts the
        old state to restore credentials: a new installation/target identity
        is generated and all legacy device tokens stop authenticating.
        """

        if confirm_rebind is not True:
            raise RecoveryNotConfirmed()
        self._guard_directory_permissions()
        if self._path_exists(self.private_dir):
            self._check_private_dir(self.private_dir, InsecurePermissions)
        if self._path_exists(self.anchor_dir):
            self._check_private_dir(self.anchor_dir, InsecurePermissions)
        self._ensure_private_dir(self.private_dir)
        self._validate_directory_separation()
        self._ensure_private_dir(self.anchor_dir)
        self._validate_directory_separation()
        create_authority = (
            not self._path_exists(self.state_path)
            and not self._path_exists(self.anchor_path)
        )
        self._ensure_service_ownership(create=create_authority)
        identity = self._resolve_target_identity()
        now = self._now()
        with self._lock(exclusive=True, create=True):
            self._verify_service_ownership(required=True)
            original_state: Optional[bytes] = None
            if self._path_exists(self.state_path):
                self._check_regular_file(self.state_path, StateRecoveryRequired)
                try:
                    original_state = self._read_private_file(self.state_path, StateRecoveryRequired)
                except StateCorrupt:
                    original_state = None
            fresh = self._fresh_state(identity, now)
            _validate_state(fresh)
            self._verify_service_ownership(required=True)
            return self._commit(
                fresh,
                original_state=original_state,
                generation_change=True,
            )
