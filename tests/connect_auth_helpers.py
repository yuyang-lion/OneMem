"""Shared synthetic fixtures for T03 authorization tests (no real data)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import secrets
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from onemem_connect import (
    ConnectControl,
    ConnectRuntime,
    GrantsService,
    InMemoryTransport,
    LocalOwnerAuthorizer,
    ManifestEntry,
    ManifestSnapshot,
    OwnerService,
    OwnerSession,
    PairingService,
    StateStore,
    TargetIdentity,
)


UTC = timezone.utc
T0 = datetime(2026, 12, 15, 8, 0, 0, tzinfo=UTC)
PAIRING_KEY = bytes.fromhex("11" * 32)
GRANTS_KEY = bytes.fromhex("22" * 32)
LEGACY_TOKEN = "legacy-test-token-1234567890"
BASE = "/memory-connect/v1"


class Clock:
    def __init__(self, value=T0):
        self.value = value

    def __call__(self):
        return self.value

    def advance(self, seconds=0, **kwargs):
        self.value += timedelta(seconds=seconds, **kwargs)
        return self.value


class TargetProvider:
    def __init__(self):
        self.identity = TargetIdentity(
            backend="sqlite",
            physical_id="/synthetic/private/memory.db#inode-101",
            scope="global",
        )
        self.error = None
        self.calls = 0

    def __call__(self):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.identity


class SyntheticManifestProvider:
    def __init__(self):
        self.manifest_id = "man_synthetic_t03"
        self.version = "v1"
        self.binding_version = 1
        self.available = True
        self.error = None
        self.calls = 0
        self.entries = [
            ManifestEntry("p1", "reply.language", "优先使用简体中文。", "rev-p1-1"),
            ManifestEntry("p2", "review.structure", "先给结论，再列风险。", "rev-p2-1"),
            ManifestEntry("p3", "review.habit", "提交前先运行隔离测试。", "rev-p3-1"),
        ]

    def provide(self, _owner_context, target_id):
        self.calls += 1
        if self.error is not None:
            raise self.error
        if not self.available:
            return None
        return ManifestSnapshot(
            manifest_id=self.manifest_id,
            version=self.version,
            target_id=target_id,
            binding_version=self.binding_version,
            entries=tuple(self.entries),
        )


def parse_time(value):
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    return datetime.fromisoformat(text).astimezone(UTC)


class AuthTestBase(unittest.TestCase):
    clock_value = T0

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.private = self.root / "private"
        self.anchor = self.root / "rollback-anchor"
        self.clock = Clock(self.clock_value)
        self.provider = TargetProvider()
        self.store = StateStore(
            self.private,
            anchor_dir=self.anchor,
            clock=self.clock,
            target_provider=self.provider,
        )
        self.store.initialize()
        self.owner = OwnerSession("synthetic-owner", local=True, writable=True, project_locked=False)
        self.authorizer = LocalOwnerAuthorizer()
        self.pairing = PairingService(
            self.store,
            pairing_key=PAIRING_KEY,
            owner_authorizer=self.authorizer,
            clock=self.clock,
        )
        self.manifest = SyntheticManifestProvider()
        self.grants = GrantsService(
            self.store,
            grants_key=GRANTS_KEY,
            owner_authorizer=self.authorizer,
            clock=self.clock,
            manifest_provider=self.manifest,
        )
        self.owner_service = OwnerService(
            self.store,
            self.pairing,
            self.grants,
            authorizer=self.authorizer,
            clock=self.clock,
        )
        self.control = ConnectControl(self.pairing, grants=self.grants, enabled=True)
        self.transport = InMemoryTransport(self.control, default_source="synthetic-source-a")

    def make_store(self):
        return StateStore(
            self.private,
            anchor_dir=self.anchor,
            clock=self.clock,
            target_provider=self.provider,
        )

    def make_runtime(self, *, enabled=True, mcp_handlers=None, legacy_token=LEGACY_TOKEN, control=None, mcp=None,
                     source_resolver=None):
        return ConnectRuntime.from_services(
            self.pairing,
            self.grants,
            enabled=enabled,
            mcp_handlers=mcp_handlers,
            legacy_token=legacy_token,
            control=control,
            mcp=mcp,
            server_version="test-1.0",
            source_resolver=source_resolver,
        )

    def host_id(self):
        return self.store.read().installation.installation_id

    def register_device(self, label="公司电脑", token=None, redeemed_at=None):
        token = token or ("mmcp_" + secrets.token_urlsafe(32))
        device = self.store.register_device(
            self.store.read().epoch,
            label=label,
            token=token,
            now=self.clock.value if redeemed_at is None else redeemed_at,
        )
        return device, token

    def create_grant_request(self, device_token, app_instance_id="inst-codex-a", app_label="Codex",
                             capability="bootstrap.read"):
        return self.grants.create_grant(device_token, app_instance_id, app_label, capability).body

    def approve_request(self, request, *, item_ids=("p1",), hours=24, expected_epoch=None):
        request_id = request["request_id"]
        preview = self.grants.owner_preview(
            self.owner,
            request_id,
            item_ids=list(item_ids) if item_ids is not None else None,
            duration_hours=hours,
        )
        approved = self.grants.owner_decide(
            self.owner,
            request_id,
            "approve",
            item_ids=list(item_ids) if item_ids is not None else list(e.item_id for e in preview.items),
            manifest_version=preview.manifest_version,
            preview_version=preview.preview_version,
            duration_hours=hours,
            expected_epoch=preview.epoch if expected_epoch is None else expected_epoch,
        )
        return preview, approved

    def issue_app_token(self, device_token, app_instance_id="inst-codex-a", app_label="Codex",
                        item_ids=("p1",), hours=24):
        request = self.create_grant_request(device_token, app_instance_id, app_label)
        self.approve_request(request, item_ids=item_ids, hours=hours)
        operation = self.grants.exchange_grant(request["request_id"], request["claim_code"], device_token)
        return request, operation.body

    def api(self, method, endpoint, *, payload=None, bearer=None, headers=None, source=None):
        path = endpoint if endpoint.startswith("/memory-connect/") else BASE + endpoint
        return self.transport.request(
            method,
            path,
            payload=payload,
            bearer=bearer,
            headers=headers,
            source=source,
        )

    def raw_state(self):
        import json

        return json.loads(self.store.state_path.read_text(encoding="utf-8"))

    def stored_text(self):
        return self.store.state_path.read_text(encoding="utf-8") + self.store.anchor_path.read_text(encoding="utf-8")
