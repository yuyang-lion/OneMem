"""Trusted local owner management for B1 connections.

This module is the headless management plane: it lists registered devices and
applications, looks up pairing codes, previews and decides requests, revokes
access and queries minimal events.  The console uses the same facade from an
authenticated local session.  No owner method is exposed on the public control
routes.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import stat
import sys
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .grants import (
    CONNECT_EVENTS_KEY,
    CONNECT_EVENT_FIELDS,
    GrantFailure,
    GrantsService,
    ManifestEntry,
    ManifestSnapshot,
    OwnerGrantPreview,
    OwnerGrantView,
)
from .pairing import (
    OwnerAuthorizationError,
    OwnerPairingView,
    PairingFailure,
    PairingService,
)
from .state import ConnectStateError, DeviceRecord, StateSnapshot, StateStore, TargetIdentity, normalize_utc


DEVICE_PAGE_SIZE = 30
DEFAULT_EVENT_LIMIT = 50
MUTATING_OWNER_ACTIONS = frozenset({
    "pairing.decide",
    "grant.approve",
    "grant.deny",
    "access.revoke",
    "device.revoke",
})


class OwnerFailure(ConnectStateError):
    """Fixed, safe owner-plane failure."""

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


@dataclass(frozen=True)
class OwnerSession:
    """Local trusted-session capability passed to :class:`OwnerService`.

    The console and CLI construct this from trusted local state.  Client
    parameters never populate these fields.
    """

    subject: str = "local-owner"
    local: bool = True
    writable: bool = True
    project_locked: bool = False


class LocalOwnerAuthorizer:
    """Authorizer for a trusted local owner session.

    Read-only sessions may inspect summaries and previews; decisions and
    revocations require ``writable=True``.  Project-locked and non-local
    contexts are always rejected.
    """

    def __call__(self, context: Any, action: str) -> bool:
        if not isinstance(context, OwnerSession):
            return False
        if context.local is not True or context.project_locked is not False:
            return False
        if action in MUTATING_OWNER_ACTIONS and context.writable is not True:
            return False
        return True


def _format_time(value: datetime) -> str:
    return normalize_utc(value).isoformat().replace("+00:00", "Z")


def _optional_time(value: Optional[datetime]) -> Optional[str]:
    return _format_time(value) if value is not None else None


def _pairing_view_dict(view: OwnerPairingView) -> Dict[str, Any]:
    return {
        "request_id": view.request_id,
        "installation_id": view.installation_id,
        "target_id": view.target_id,
        "binding_version": view.binding_version,
        "device_label": view.device_label,
        "status": view.status,
        "created_at": _format_time(view.created_at),
        "expires_at": _format_time(view.expires_at),
        "epoch": view.epoch,
    }


def _grant_view_dict(view: OwnerGrantView) -> Dict[str, Any]:
    return {
        "request_id": view.request_id,
        "device_id": view.device_id,
        "app_instance_id": view.app_instance_id,
        "app_label": view.app_label,
        "requested_capability": view.requested_capability,
        "status": view.status,
        "created_at": _format_time(view.created_at),
        "expires_at": _format_time(view.expires_at),
        "epoch": view.epoch,
        "manifest_id": view.manifest_id,
        "manifest_version": view.manifest_version,
        "preview_version": view.preview_version,
        "allowed_item_ids": list(view.allowed_item_ids),
        "duration_hours": view.duration_hours,
        "grant_expires_at": _optional_time(view.grant_expires_at),
    }


def _entry_dict(entry: ManifestEntry) -> Dict[str, Any]:
    return {"item_id": entry.item_id, "key": entry.key, "text": entry.text, "revision": entry.revision}


def _grant_preview_dict(preview: OwnerGrantPreview) -> Dict[str, Any]:
    return {
        "request_id": preview.request_id,
        "epoch": preview.epoch,
        "device_id": preview.device_id,
        "app_instance_id": preview.app_instance_id,
        "app_label": preview.app_label,
        "requested_capability": preview.requested_capability,
        "target_id": preview.target_id,
        "binding_version": preview.binding_version,
        "manifest_id": preview.manifest_id,
        "manifest_version": preview.manifest_version,
        "preview_version": preview.preview_version,
        "items": [_entry_dict(entry) for entry in preview.items],
        "available_items": [_entry_dict(entry) for entry in preview.available_items],
        "duration_hours": preview.duration_hours,
        "expires_at": _format_time(preview.expires_at),
        "device_expires_at": _format_time(preview.device_expires_at),
    }


class OwnerService:
    """Owner-plane facade for local console, CLI and tests."""

    def __init__(
        self,
        store: StateStore,
        pairing: PairingService,
        grants: GrantsService,
        *,
        authorizer: Optional[Callable[[Any, str], bool]] = None,
        presence_provider: Optional[Callable[[str], Any]] = None,
        clock: Optional[Callable[[], datetime]] = None,
        bootstrap: Optional[Any] = None,
    ) -> None:
        self._store = store
        self._pairing = pairing
        self._grants = grants
        self._authorizer = authorizer
        self._presence_provider = presence_provider
        self._clock = clock or store.now
        self._bootstrap = bootstrap

    def _now(self) -> datetime:
        return normalize_utc(self._clock())

    def _require(self, context: Any, action: str, *, mutating: bool = False) -> None:
        if not isinstance(context, OwnerSession):
            raise OwnerAuthorizationError()
        if context.local is not True or context.project_locked is not False:
            raise OwnerAuthorizationError()
        if mutating and context.writable is not True:
            raise OwnerAuthorizationError()
        if self._authorizer is None:
            raise OwnerAuthorizationError()
        try:
            allowed = self._authorizer(context, action)
        except Exception:
            raise OwnerAuthorizationError() from None
        if allowed is not True:
            raise OwnerAuthorizationError()

    def _presence(self, device_id: str) -> Tuple[str, Optional[str]]:
        if self._presence_provider is None:
            return "offline", None
        try:
            raw = self._presence_provider(device_id)
        except Exception:
            return "unknown", None
        if isinstance(raw, str):
            return (raw, None) if raw in ("online", "offline", "unknown") else ("unknown", None)
        if not isinstance(raw, Mapping):
            return "unknown", None
        presence = raw.get("presence")
        if presence not in ("online", "offline", "unknown"):
            presence = "unknown"
        last_raw = raw.get("last_seen_at")
        last_seen: Optional[str] = None
        if isinstance(last_raw, datetime):
            try:
                last_seen = _format_time(last_raw)
            except ValueError:
                last_seen = None
        elif isinstance(last_raw, str) and len(last_raw) <= 64:
            try:
                text = last_raw[:-1] + "+00:00" if last_raw.endswith("Z") else last_raw
                parsed = datetime.fromisoformat(text)
                if parsed.tzinfo is not None:
                    last_seen = _format_time(parsed)
            except (ValueError, OverflowError):
                last_seen = None
        return presence, last_seen

    @staticmethod
    def _device_status(device: DeviceRecord, now: datetime) -> str:
        if device.revoked_at is not None:
            return "revoked"
        if now < device.redeemed_at:
            return "not_yet_valid"
        if now >= device.expires_at:
            return "expired"
        return "active"

    def _device_summary(self, snapshot: StateSnapshot, device: DeviceRecord, now: datetime) -> Dict[str, Any]:
        presence, last_seen = self._presence(device.device_id)
        return {
            "device_id": device.device_id,
            "label": device.label,
            "status": self._device_status(device, now),
            "presence": presence,
            "last_seen_at": last_seen,
            "redeemed_at": _format_time(device.redeemed_at),
            "registration_expires_at": _format_time(device.expires_at),
            "revoked_at": _optional_time(device.revoked_at),
            "active_grant_count": self._grants.count_active_grants(snapshot, device.device_id, now),
            "epoch": snapshot.epoch,
        }

    def list_devices(self, context: Any, *, cursor: Optional[str] = None) -> Dict[str, Any]:
        self._require(context, "device.list")
        if cursor is not None and (type(cursor) is not str or not cursor or len(cursor) > 128):
            raise OwnerFailure("invalid_request", 400)
        snapshot = self._store.read()
        now = self._now()
        ids = sorted(snapshot.devices)
        if cursor is not None:
            if cursor not in snapshot.devices:
                raise OwnerFailure("invalid_request", 400)
            ids = [device_id for device_id in ids if device_id > cursor]
        page = ids[:DEVICE_PAGE_SIZE]
        more = len(ids) > DEVICE_PAGE_SIZE
        devices = [self._device_summary(snapshot, snapshot.devices[device_id], now) for device_id in page]
        return {"devices": devices, "next_cursor": page[-1] if more and page else None}

    def host_info(self, context: Any) -> Dict[str, Any]:
        """Return the authenticated host's public discovery record.

        This mirrors the public ``/memory-connect/v1/host`` discovery contract
        after the local owner session has been authorised.  It deliberately
        excludes backend, scope, target identity and credentials so a future
        unauthorised caller cannot turn a management call into backend
        fingerprinting.
        """

        self._require(context, "host.read")
        snapshot = self._store.read()
        return {
            "installation_id": snapshot.installation.installation_id,
            "protocol_version": "v1",
            "connection_methods": ["https-direct"],
        }

    def device_detail(self, context: Any, device_id: str) -> Dict[str, Any]:
        self._require(context, "device.detail")
        if type(device_id) is not str or not device_id or len(device_id) > 128:
            raise OwnerFailure("device_not_found", 404)
        snapshot = self._store.read()
        device = snapshot.devices.get(device_id)
        if device is None:
            raise OwnerFailure("device_not_found", 404)
        now = self._now()
        result = self._device_summary(snapshot, device, now)
        result["connection_methods"] = ["https-direct"]
        result["applications"] = self._grants.summarize_device_applications(snapshot, device_id, now)
        # ``bootstrap.trial`` is a trusted owner preview, not an application
        # read.  Only successful application calls contribute to the summary.
        latest_calls: Dict[str, str] = {}
        raw_events = snapshot.requests.get(CONNECT_EVENTS_KEY, [])
        if isinstance(raw_events, (list, tuple)):
            for event in raw_events:
                if not isinstance(event, Mapping):
                    continue
                grant_id = event.get("grant_id")
                if type(grant_id) is not str or event.get("event") != "bootstrap.call":
                    continue
                if event.get("result") not in ("ready", "partial", "empty"):
                    continue
                raw_time = event.get("time")
                if type(raw_time) is not str or len(raw_time) > 64:
                    continue
                try:
                    stamp = _format_time(datetime.fromisoformat(raw_time.replace("Z", "+00:00")))
                except (ValueError, OverflowError):
                    continue
                if grant_id not in latest_calls or stamp > latest_calls[grant_id]:
                    latest_calls[grant_id] = stamp
        for application in result["applications"]:
            grant_id = application.get("grant_id")
            if type(grant_id) is str and grant_id in latest_calls:
                application["last_agent_read_at"] = latest_calls[grant_id]
        result["revocation_version"] = device.revocation_version
        return result

    def pending_pairings(self, context: Any) -> Dict[str, Any]:
        self._require(context, "pairing.pending")
        views = self._pairing.owner_pending(context)
        return {"requests": [_pairing_view_dict(view) for view in views]}

    def lookup_pairing(self, context: Any, user_code: str, *, source: str = "local-owner") -> Dict[str, Any]:
        self._require(context, "pairing.lookup")
        view = self._pairing.owner_lookup(context, user_code, source=source)
        return _pairing_view_dict(view)

    def decide_pairing(
        self,
        context: Any,
        request_id: str,
        user_code: str,
        decision: str,
        *,
        expected_epoch: Optional[int] = None,
        source: str = "local-owner",
    ) -> Dict[str, Any]:
        self._require(context, "pairing.decide", mutating=True)
        view = self._pairing.owner_decide(
            context,
            request_id,
            user_code,
            decision,
            expected_epoch=expected_epoch,
            source=source,
        )
        return _pairing_view_dict(view)

    def pending_grants(self, context: Any) -> Dict[str, Any]:
        self._require(context, "grant.pending")
        views = self._grants.owner_pending(context)
        snapshot = self._store.read()
        requests = []
        for view in views:
            record = _grant_view_dict(view)
            device = snapshot.devices.get(view.device_id)
            if device is not None:
                record["device_label"] = device.label
            requests.append(record)
        return {"requests": requests}

    def preview_grant(
        self,
        context: Any,
        request_id: str,
        *,
        item_ids: Optional[Sequence[str]] = None,
        duration_hours: int = 24,
    ) -> Dict[str, Any]:
        self._require(context, "grant.preview")
        preview = self._grants.owner_preview(
            context,
            request_id,
            item_ids=list(item_ids) if item_ids is not None else None,
            duration_hours=duration_hours,
        )
        return _grant_preview_dict(preview)

    def decide_grant(
        self,
        context: Any,
        request_id: str,
        decision: str,
        *,
        item_ids: Optional[Sequence[str]] = None,
        manifest_version: Optional[str] = None,
        preview_version: Optional[str] = None,
        duration_hours: Optional[int] = None,
        expected_epoch: Optional[int] = None,
    ) -> Dict[str, Any]:
        action = "grant.approve" if decision == "approve" else "grant.deny" if decision == "deny" else "grant.preview"
        self._require(context, action, mutating=decision in ("approve", "deny"))
        view = self._grants.owner_decide(
            context,
            request_id,
            decision,
            item_ids=list(item_ids) if item_ids is not None else None,
            manifest_version=manifest_version,
            preview_version=preview_version,
            duration_hours=duration_hours,
            expected_epoch=expected_epoch,
        )
        return _grant_view_dict(view)

    def preview_grant_state(
        self,
        context: Any,
        grant_id: str,
        *,
        expected_epoch: Optional[int] = None,
    ) -> Dict[str, Any]:
        self._require(context, "grant.preview")
        return self._grants.owner_preview_active(context, grant_id, expected_epoch=expected_epoch)

    def trial_grant(
        self,
        context: Any,
        grant_id: str,
        *,
        max_chars: int = 1200,
    ) -> Dict[str, Any]:
        """Run the same bounded read used by ``memory_bootstrap`` as an owner trial."""

        self._require(context, "bootstrap.trial")
        if self._bootstrap is None:
            raise OwnerFailure("bootstrap_unavailable", 503)
        return self._bootstrap.owner_trial(context, grant_id, max_chars=max_chars)

    def revoke(
        self,
        context: Any,
        object_type: str,
        object_id: str,
        *,
        epoch: int,
        request_id: str,
    ) -> Dict[str, Any]:
        self._require(context, "access.revoke", mutating=True)
        return self._grants.owner_revoke(context, object_type, object_id, epoch=epoch, request_id=request_id)

    def events(
        self,
        context: Any,
        *,
        cursor: Optional[str] = None,
        limit: int = DEFAULT_EVENT_LIMIT,
    ) -> Dict[str, Any]:
        self._require(context, "events.read")
        return self._grants.owner_events(context, cursor=cursor, limit=limit)


class FileManifestProvider:
    """Synthetic local manifest file provider used by headless T03 commands.

    T04 replaces this with a source-backed provider; this class intentionally
    reads only an explicit JSON file and never touches a business database.
    """

    def __init__(self, path: os.PathLike) -> None:
        self.path = Path(path)

    def provide(self, _owner_context: Any, _target_id: str) -> Optional[ManifestSnapshot]:
        try:
            if not self.path.is_file() or self.path.stat().st_size > 1024 * 1024:
                return None
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return None
            entries = tuple(
                ManifestEntry(
                    item_id=entry["item_id"],
                    key=entry["key"],
                    text=entry["text"],
                    revision=entry.get("revision", ""),
                )
                for entry in raw["entries"]
            )
            return ManifestSnapshot(
                manifest_id=raw["manifest_id"],
                version=raw["version"],
                target_id=raw["target_id"],
                binding_version=raw["binding_version"],
                entries=entries,
            )
        except (OSError, ValueError, TypeError, KeyError):
            return None


def _read_key_file(path: Path) -> bytes:
    if not path.is_file() or path.is_symlink():
        raise ValueError("key file must be a regular file")
    if os.name != "nt":
        info = path.stat()
        if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
            raise ValueError("key file owner mismatch")
        if stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("key file permissions are too broad")
    raw = path.read_bytes()
    if len(raw) > 4096:
        raise ValueError("key file too large")
    try:
        text = raw.decode("ascii").strip()
    except UnicodeDecodeError:
        text = ""
    if re.fullmatch(r"[0-9a-fA-F]{64,1024}", text):
        raw = bytes.fromhex(text)
    if len(raw) < 32:
        raise ValueError("key must contain at least 32 bytes")
    return raw


def _build_cli_owner(args: argparse.Namespace) -> Tuple[OwnerService, OwnerSession]:
    private_dir = Path(args.private_dir).expanduser().absolute()
    anchor_dir = Path(args.anchor_dir).expanduser().absolute() if args.anchor_dir else None
    pairing_key = _read_key_file(Path(args.pairing_key_file).expanduser().absolute())
    grants_key = _read_key_file(Path(args.grants_key_file).expanduser().absolute())
    identity = TargetIdentity(backend=args.backend, physical_id=args.physical_id, scope=args.scope)
    store = StateStore(
        private_dir,
        anchor_dir=anchor_dir,
        target_provider=lambda: identity,
    )
    authorizer = LocalOwnerAuthorizer()
    pairing = PairingService(store, pairing_key=pairing_key, owner_authorizer=authorizer)
    provider = FileManifestProvider(Path(args.manifest_file).expanduser().absolute()) if args.manifest_file else None
    grants = GrantsService(
        store,
        grants_key=grants_key,
        owner_authorizer=authorizer,
        manifest_provider=provider,
    )
    owner = OwnerService(store, pairing, grants, authorizer=authorizer)
    session = OwnerSession(subject="local-cli", local=True, writable=True, project_locked=False)
    return owner, session


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="onemem-owner", description="OneMem trusted local connection management")
    parser.add_argument("--private-dir", required=True)
    parser.add_argument("--anchor-dir")
    parser.add_argument("--backend", choices=("sqlite", "weknora"), required=True)
    parser.add_argument("--physical-id", required=True)
    parser.add_argument("--scope", default="global")
    parser.add_argument("--pairing-key-file", required=True)
    parser.add_argument("--grants-key-file", required=True)
    parser.add_argument("--manifest-file")
    sub = parser.add_subparsers(dest="command", required=True)

    devices = sub.add_parser("devices")
    devices.add_argument("--cursor")
    device = sub.add_parser("device")
    device.add_argument("device_id")
    sub.add_parser("pending-pairings")
    lookup = sub.add_parser("lookup-pairing")
    lookup.add_argument("user_code")
    for name in ("approve-pairing", "deny-pairing"):
        cmd = sub.add_parser(name)
        cmd.add_argument("request_id")
        cmd.add_argument("user_code")
        cmd.add_argument("--epoch", type=int)
    sub.add_parser("pending-grants")
    preview = sub.add_parser("preview-grant")
    preview.add_argument("request_id")
    preview.add_argument("--item-id", action="append", dest="item_ids")
    preview.add_argument("--hours", type=int, default=24)
    approve = sub.add_parser("approve-grant")
    approve.add_argument("request_id")
    approve.add_argument("--item-id", action="append", dest="item_ids", required=True)
    approve.add_argument("--manifest-version", required=True)
    approve.add_argument("--preview-version", required=True)
    approve.add_argument("--hours", type=int, default=24)
    approve.add_argument("--epoch", type=int)
    deny = sub.add_parser("deny-grant")
    deny.add_argument("request_id")
    deny.add_argument("--epoch", type=int)
    state = sub.add_parser("preview-grant-state")
    state.add_argument("grant_id")
    state.add_argument("--epoch", type=int)
    for object_type in ("grant", "device"):
        revoke = sub.add_parser("revoke-" + object_type)
        revoke.add_argument("object_id")
        revoke.add_argument("--epoch", type=int, required=True)
        revoke.add_argument("--request-id", required=True)
    events = sub.add_parser("events")
    events.add_argument("--cursor")
    events.add_argument("--limit", type=int, default=DEFAULT_EVENT_LIMIT)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        owner, session = _build_cli_owner(args)
        if args.command == "devices":
            result = owner.list_devices(session, cursor=args.cursor)
        elif args.command == "device":
            result = owner.device_detail(session, args.device_id)
        elif args.command == "pending-pairings":
            result = owner.pending_pairings(session)
        elif args.command == "lookup-pairing":
            result = owner.lookup_pairing(session, args.user_code, source="local-owner-cli")
        elif args.command in ("approve-pairing", "deny-pairing"):
            result = owner.decide_pairing(
                session,
                args.request_id,
                args.user_code,
                "approve" if args.command == "approve-pairing" else "deny",
                expected_epoch=args.epoch,
                source="local-owner-cli",
            )
        elif args.command == "pending-grants":
            result = owner.pending_grants(session)
        elif args.command == "preview-grant":
            result = owner.preview_grant(
                session,
                args.request_id,
                item_ids=args.item_ids,
                duration_hours=args.hours,
            )
        elif args.command == "approve-grant":
            result = owner.decide_grant(
                session,
                args.request_id,
                "approve",
                item_ids=args.item_ids,
                manifest_version=args.manifest_version,
                preview_version=args.preview_version,
                duration_hours=args.hours,
                expected_epoch=args.epoch,
            )
        elif args.command == "deny-grant":
            result = owner.decide_grant(session, args.request_id, "deny", expected_epoch=args.epoch)
        elif args.command == "preview-grant-state":
            result = owner.preview_grant_state(session, args.grant_id, expected_epoch=args.epoch)
        elif args.command in ("revoke-grant", "revoke-device"):
            result = owner.revoke(
                session,
                "grant" if args.command == "revoke-grant" else "device",
                args.object_id,
                epoch=args.epoch,
                request_id=args.request_id,
            )
        else:
            result = owner.events(session, cursor=args.cursor, limit=args.limit)
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    except (OwnerAuthorizationError,):
        print(json.dumps({"error": {"code": "owner_forbidden", "status": 403}}), file=sys.stderr)
        return 1
    except (PairingFailure, GrantFailure, OwnerFailure) as failure:
        print(json.dumps({"error": {"code": failure.code, "status": failure.status}}), file=sys.stderr)
        return 1
    except ConnectStateError as failure:
        code = getattr(failure, "code", "state_error")
        print(json.dumps({"error": {"code": code, "status": 503}}), file=sys.stderr)
        return 1
    except (ValueError, OSError):
        print(json.dumps({"error": {"code": "invalid_request", "status": 400}}), file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
