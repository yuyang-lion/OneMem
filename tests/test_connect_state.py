"""Synthetic tests for the private B1 connection state package (T01)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from connect_continuity_helpers import FileContinuityWitness  # noqa: E402
from onemem_connect.deadline import request_deadline  # noqa: E402

from onemem_connect import (  # noqa: E402
    AlreadyInitialized,
    AuthenticationError,
    ContinuityWitness,
    DEVICE_LIFETIME,
    DeviceExpired,
    DeviceNotFound,
    DeviceRevoked,
    InsecurePermissions,
    InvalidCredential,
    InvalidDeviceLabel,
    ProcessContinuityWitness,
    RecoveryNotConfirmed,
    ServiceOwnershipUnavailable,
    StateAccessTimeout,
    StateConflict,
    StateCorrupt,
    StateNotEnabled,
    StateRecoveryRequired,
    StateRollbackDetected,
    StateStore,
    StateWriteError,
    TargetBackendMismatch,
    TargetIdentity,
    TargetIdentityUnavailable,
    TargetReplaced,
    TargetScopeMismatch,
    UnsupportedStateVersion,
)


UTC = timezone.utc
T0 = datetime(2026, 12, 15, 8, 0, 0, tzinfo=UTC)
TOKEN_A = "mmcp_" + "synthetic-device-credential-alpha-0001"
TOKEN_B = "mmcp_" + "synthetic-device-credential-bravo-0002"


class Clock:
    def __init__(self, value=T0):
        self.value = value

    def __call__(self):
        return self.value

    def advance(self, **kwargs):
        self.value += timedelta(**kwargs)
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


class ConnectStateTestBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.private = self.root / "private"
        self.anchor = self.root / "rollback-anchor"
        self.witness_path = self.root / "external-witness.json"
        self.witness = FileContinuityWitness(self.witness_path)
        self.clock = Clock()
        self.provider = TargetProvider()
        self.store = self.make_store()

    def make_store(self, private=None, anchor=None, provider=None, clock=None):
        return StateStore(
            private or self.private,
            anchor_dir=anchor or self.anchor,
            clock=clock or self.clock,
            target_provider=provider or self.provider,
            continuity_witness=self.witness,
        )

    def initialize(self):
        return self.store.initialize()

    def register(self, label="公司电脑", token=TOKEN_A):
        snapshot = self.store.read()
        return self.store.register_device(snapshot.epoch, label=label, token=token)

    def raw_state(self):
        return json.loads(self.store.state_path.read_text(encoding="utf-8"))

    def raw_anchor(self):
        return json.loads(self.store.anchor_path.read_text(encoding="utf-8"))

    def temp_files(self):
        paths = []
        for directory in (self.private, self.anchor):
            if directory.exists():
                paths.extend(p for p in directory.rglob("*") if p.is_file() and p.name.endswith(".tmp"))
        return paths


class InitializationTests(ConnectStateTestBase):
    def test_disabled_store_creates_nothing_on_read(self):
        with self.assertRaises(StateNotEnabled):
            self.store.read()
        self.assertFalse(self.private.exists())
        self.assertFalse(self.anchor.exists())
        self.assertFalse(list(self.root.rglob("*.db")))

    def test_explicit_initialization_is_stable_private_and_permissionless(self):
        snapshot = self.initialize()
        self.assertEqual(snapshot.schema_version, 1)
        self.assertTrue(snapshot.installation.installation_id.startswith("ins_"))
        self.assertTrue(snapshot.target.target_id.startswith("tgt_"))
        self.assertEqual(snapshot.target.backend, "sqlite")
        self.assertEqual(snapshot.target.scope, "global")
        self.assertEqual(snapshot.target.binding_version, 1)
        self.assertEqual(snapshot.epoch, 1)
        self.assertEqual(dict(snapshot.devices), {})
        self.assertEqual(dict(snapshot.grants), {})
        self.assertEqual(dict(snapshot.requests), {})

        raw = self.raw_state()
        self.assertEqual(raw["grants"], {})
        self.assertEqual(raw["requests"], {})
        self.assertNotIn("physical_id", raw["target"])
        stored = self.store.state_path.read_text(encoding="utf-8") + self.store.anchor_path.read_text(encoding="utf-8")
        self.assertNotIn(self.provider.identity.physical_id, stored)

        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.private.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(self.anchor.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(self.store.state_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.store.lock_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.store.anchor_path.stat().st_mode), 0o600)

        before = (self.store.state_path.stat().st_mtime_ns, self.store.anchor_path.stat().st_mtime_ns)
        reopened = self.make_store().read()
        after = (self.store.state_path.stat().st_mtime_ns, self.store.anchor_path.stat().st_mtime_ns)
        self.assertEqual(reopened.installation.installation_id, snapshot.installation.installation_id)
        self.assertEqual(reopened.target.target_id, snapshot.target.target_id)
        self.assertEqual(reopened.epoch, 1)
        self.assertEqual(before, after)

        with self.assertRaises(AlreadyInitialized):
            self.store.initialize()
        self.assertEqual(self.store.read().installation.installation_id, snapshot.installation.installation_id)

    def test_two_installations_have_independent_random_identities(self):
        first = self.initialize()
        second_store = self.make_store(
            private=self.root / "second-private",
            anchor=self.root / "second-anchor",
        )
        second = second_store.initialize()
        self.assertNotEqual(first.installation.installation_id, second.installation.installation_id)
        self.assertNotEqual(first.target.target_id, second.target.target_id)

    def test_target_provider_failure_leaves_no_partial_state(self):
        self.provider.error = RuntimeError("synthetic provider failure /private/path")
        with self.assertRaises(TargetIdentityUnavailable) as caught:
            self.initialize()
        self.assertNotIn("/private/path", str(caught.exception))
        self.assertFalse(self.private.exists())
        self.assertFalse(self.anchor.exists())

    def test_failed_initialization_replace_leaves_no_state_and_can_retry(self):
        with mock.patch("onemem_connect.state.os.replace", side_effect=OSError("synthetic write failure")):
            with self.assertRaises(StateWriteError):
                self.initialize()
        self.assertFalse(self.store.state_path.exists())
        self.assertFalse(self.store.anchor_path.exists())
        self.assertEqual(self.temp_files(), [])
        with self.assertRaises(StateNotEnabled):
            self.store.read()
        snapshot = self.store.initialize()
        self.assertEqual(snapshot.epoch, 1)
        self.assertEqual(snapshot.installation.installation_id, self.store.read().installation.installation_id)

    def test_anchor_must_be_outside_private_state_directory(self):
        with self.assertRaises(ValueError):
            StateStore(self.private, anchor_dir=self.private / "rollback")


class BindingAndCorruptionTests(ConnectStateTestBase):
    def setUp(self):
        super().setUp()
        self.initialize()

    def test_target_identity_checks_detect_same_path_replacement_scope_and_backend(self):
        bound = self.store.verify_target()
        self.assertEqual(bound.target_id, self.raw_state()["target"]["target_id"])

        self.provider.identity = TargetIdentity("sqlite", "/synthetic/private/memory.db#inode-101", "project:demo")
        with self.assertRaises(TargetScopeMismatch):
            self.store.verify_target()

        self.provider.identity = TargetIdentity("weknora", "/synthetic/private/memory.db#inode-101", "global")
        with self.assertRaises(TargetBackendMismatch):
            self.store.verify_target()

        self.provider.identity = TargetIdentity("sqlite", "/synthetic/private/memory.db#inode-202", "global")
        with self.assertRaises(TargetReplaced):
            self.store.read_verified()

        # Returning the original physical identity does not revive a binding
        # that was already observed as replaced.
        self.provider.identity = TargetIdentity("sqlite", "/synthetic/private/memory.db#inode-101", "global")
        with self.assertRaises(TargetReplaced):
            self.store.verify_target()

    def test_failed_target_mismatch_transaction_commits_only_invalidation_marker(self):
        before = self.store.read()
        other = TargetIdentity("sqlite", "/synthetic/private/memory.db#inode-replaced", "global")

        def change(state):
            state["requests"]["synthetic"] = {"status": "pending"}
            state["devices"]["synthetic-device"] = {"label": "must roll back"}
            self.store.verify_resolved_target_state(state, other)

        with self.assertRaises(TargetReplaced):
            self.store.mutate(before.epoch, change)
        after = self.store.read()
        self.assertTrue(after.target_invalidated)
        self.assertNotIn("synthetic", after.requests)
        self.assertEqual(after.devices, before.devices)
        self.assertEqual(after.grants, before.grants)

    def test_provider_error_is_sanitized_and_fails_closed(self):
        self.provider.error = RuntimeError("secret-provider-detail")
        with self.assertRaises(TargetIdentityUnavailable) as caught:
            self.store.verify_target()
        self.assertNotIn("secret-provider-detail", str(caught.exception))

    def test_missing_provider_cannot_prove_target_binding(self):
        store = StateStore(self.private, anchor_dir=self.anchor, clock=self.clock)
        with self.assertRaises(TargetIdentityUnavailable):
            store.verify_target()

    def test_corrupt_or_unknown_state_is_not_reset_or_recreated(self):
        state_path = self.store.state_path
        original_state_bytes = state_path.read_bytes()
        original_raw = self.raw_state()
        corrupt = b"{synthetic-corrupt"
        state_path.write_bytes(corrupt)
        with self.assertRaises(StateCorrupt):
            self.store.read()
        self.assertEqual(state_path.read_bytes(), corrupt)

        original_raw["schema_version"] = 999
        state_path.write_text(json.dumps(original_raw), encoding="utf-8")
        with self.assertRaises(UnsupportedStateVersion):
            self.store.read()
        self.assertFalse(list(self.root.rglob("*.db")))

        state_path.write_bytes(original_state_bytes)
        raw_anchor = self.raw_anchor()
        raw_anchor["version"] = 999
        self.store.anchor_path.write_text(json.dumps(raw_anchor), encoding="utf-8")
        with self.assertRaises(UnsupportedStateVersion):
            self.store.read()

    def test_corrupt_anchor_and_missing_files_fail_closed(self):
        corrupt = b"not-json"
        self.store.anchor_path.write_bytes(corrupt)
        with self.assertRaises(StateCorrupt):
            self.store.read()
        self.assertEqual(self.store.anchor_path.read_bytes(), corrupt)

        self.store.anchor_path.unlink()
        with self.assertRaises(StateRecoveryRequired):
            self.store.read()
        self.assertFalse(self.store.anchor_path.exists())

        self.store.anchor_path.write_text("{}", encoding="utf-8")
        state_bytes = self.store.state_path.read_bytes()
        self.store.state_path.unlink()
        with self.assertRaises(StateRecoveryRequired):
            self.store.read()
        self.assertFalse(self.store.state_path.exists())
        self.assertEqual(state_bytes[:1], b"{")

    def test_missing_lock_is_not_created_by_read(self):
        self.store.lock_path.unlink()
        with self.assertRaises(StateRecoveryRequired):
            self.store.read()
        self.assertFalse(self.store.lock_path.exists())

    def test_insecure_permissions_are_rejected_without_repair(self):
        if os.name == "nt":
            self.skipTest("POSIX mode bits only")
        os.chmod(self.private, 0o755)
        before = self.store.state_path.read_bytes()
        with self.assertRaises(ServiceOwnershipUnavailable):
            self.store.read()
        self.assertEqual(stat.S_IMODE(self.private.stat().st_mode), 0o755)
        self.assertEqual(self.store.state_path.read_bytes(), before)
        os.chmod(self.private, 0o700)
        with self.assertRaises(ServiceOwnershipUnavailable):
            self.store.read()
        fresh = self.make_store()
        try:
            for path in (fresh.state_path, fresh.anchor_path, fresh.lock_path):
                previous = stat.S_IMODE(path.stat().st_mode)
                try:
                    os.chmod(path, 0o644)
                    with self.subTest(path=path.name), self.assertRaises(InsecurePermissions):
                        fresh.read()
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)
                finally:
                    os.chmod(path, previous)
        finally:
            fresh.close()


class DeviceLifecycleTests(ConnectStateTestBase):
    def setUp(self):
        super().setUp()
        self.initialize()

    def test_register_reopen_same_name_and_label_change(self):
        first = self.register("公司电脑", TOKEN_A)
        second = self.register("公司电脑", TOKEN_B)
        self.assertNotEqual(first.device_id, second.device_id)
        self.assertEqual(first.installation_id, second.installation_id)
        self.assertEqual(first.owner_id, self.store.read().installation.owner_id)
        self.assertEqual(first.expires_at, T0 + DEVICE_LIFETIME)
        self.assertEqual(DEVICE_LIFETIME, timedelta(days=30))
        self.assertIsNone(first.revoked_at)
        self.assertIsNone(first.revocation_version)
        self.assertNotIn(TOKEN_A, str(first))

        combined = self.store.state_path.read_text(encoding="utf-8") + self.store.anchor_path.read_text(encoding="utf-8")
        self.assertNotIn(TOKEN_A, combined)
        self.assertNotIn(TOKEN_B, combined)

        reopened = self.make_store().read()
        self.assertEqual(set(reopened.devices), {first.device_id, second.device_id})
        renamed = self.store.rename_device(reopened.epoch, first.device_id, "总部电脑")
        self.assertEqual(renamed.label, "总部电脑")
        self.assertEqual(self.store.read().epoch, reopened.epoch + 1)
        self.assertEqual(self.store.read().devices[second.device_id].label, "公司电脑")

    def test_invalid_labels_and_duplicate_or_short_credentials_do_not_write(self):
        device = self.register()
        before_state = self.store.state_path.read_bytes()
        before_anchor = self.store.anchor_path.read_bytes()
        epoch = self.store.read().epoch
        for label in ("", "x" * 65, "bad\nlabel", "bad\x00label"):
            with self.subTest(label=label), self.assertRaises(InvalidDeviceLabel):
                self.store.register_device(epoch, label=label, token=TOKEN_B)
        for label in ("", "x" * 65, "bad\nlabel", "bad\x00label"):
            with self.subTest(rename_label=label), self.assertRaises(InvalidDeviceLabel):
                self.store.rename_device(epoch, device.device_id, label)
        with self.assertRaises(InvalidCredential) as caught:
            self.store.register_device(epoch, label="重复", token=TOKEN_A)
        self.assertNotIn(TOKEN_A, str(caught.exception))
        with self.assertRaises(InvalidCredential):
            self.store.register_device(epoch, label="过短", token="mmcp_short")
        self.assertEqual(self.store.read().epoch, epoch)
        self.assertEqual(self.store.state_path.read_bytes(), before_state)
        self.assertEqual(self.store.anchor_path.read_bytes(), before_anchor)

    def test_expiry_has_an_exact_utc_boundary_and_authentication_is_constant_space(self):
        device = self.register()
        self.assertEqual(self.store.device_status(device.device_id, at=T0 + timedelta(days=30, seconds=-1)), "active")
        self.assertEqual(self.store.validate_device(device.device_id, at=T0 + timedelta(days=30, seconds=-1)).device_id, device.device_id)
        self.clock.value = T0 + timedelta(days=30, seconds=-1)
        self.assertEqual(self.store.authenticate_device(TOKEN_A).device_id, device.device_id)

        boundary = device.expires_at
        self.assertEqual(self.store.device_status(device.device_id, at=boundary), "expired")
        with self.assertRaises(DeviceExpired):
            self.store.validate_device(device.device_id, at=boundary)
        self.clock.value = boundary
        with self.assertRaises(DeviceExpired):
            self.store.authenticate_device(TOKEN_A)
        with self.assertRaises(AuthenticationError) as caught:
            self.store.authenticate_device("mmcp_" + "wrong-credential-not-in-state-0000000000")
        self.assertNotIn("wrong-credential", str(caught.exception))

    def test_revocation_is_monotonic_and_idempotent(self):
        device = self.register()
        epoch = self.store.read().epoch
        revoked = self.store.revoke_device(epoch, device.device_id, now=T0 + timedelta(hours=1))
        self.assertEqual(revoked.revocation_version, epoch + 1)
        self.assertEqual(revoked.revoked_at, T0 + timedelta(hours=1))
        self.assertEqual(self.store.read().epoch, epoch + 1)
        before = (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes())

        repeated = self.store.revoke_device(epoch, device.device_id)
        self.assertEqual(repeated, revoked)
        self.assertEqual(self.store.read().epoch, epoch + 1)
        self.assertEqual(
            (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes()),
            before,
        )
        self.assertEqual(self.store.device_status(device.device_id), "revoked")
        with self.assertRaises(DeviceRevoked):
            self.store.validate_device(device.device_id)
        with self.assertRaises(DeviceRevoked):
            self.store.authenticate_device(TOKEN_A)
        with self.assertRaises(DeviceNotFound):
            self.store.revoke_device(self.store.read().epoch, "dev_missing_device_identifier")

    def test_revocation_reserves_same_transaction_invalidation_for_grants_and_requests(self):
        device = self.register()
        epoch = self.store.read().epoch

        def seed(state):
            state["grants"]["grant-demo"] = {"device_id": device.device_id, "active": True}
            state["requests"]["request-demo"] = {"device_id": device.device_id, "state": "approved"}
            state["grants"]["other"] = {"device_id": "dev_other", "active": True}
            return "seeded"

        result = self.store.mutate(epoch, seed)
        self.assertEqual(result.value, "seeded")
        self.assertEqual(dict(result.snapshot.grants)["grant-demo"]["active"], True)
        epoch = result.snapshot.epoch
        seen = []

        def invalidate(state, device_id, revoked_at, version):
            seen.append((device_id, revoked_at, version))
            self.assertEqual(state["epoch"], version)
            for grant in state["grants"].values():
                if grant["device_id"] == device_id:
                    grant["active"] = False
            for request in state["requests"].values():
                if request["device_id"] == device_id:
                    request["state"] = "cancelled"

        revoked = self.store.revoke_device(epoch, device.device_id, invalidator=invalidate)
        raw = self.raw_state()
        self.assertEqual(seen, [(device.device_id, revoked.revoked_at.isoformat().replace("+00:00", "Z"), epoch + 1)])
        self.assertFalse(raw["grants"]["grant-demo"]["active"])
        self.assertTrue(raw["grants"]["other"]["active"])
        self.assertEqual(raw["requests"]["request-demo"]["state"], "cancelled")

        second = self.register("第二台", TOKEN_B)
        epoch = self.store.read().epoch
        before = (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes())

        def fail_invalidation(*args):
            raise RuntimeError("synthetic transaction failure")

        with self.assertRaises(RuntimeError):
            self.store.revoke_device(epoch, second.device_id, invalidator=fail_invalidation)
        self.assertEqual(
            (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes()),
            before,
        )
        self.assertEqual(self.store.read().devices[second.device_id].revoked_at, None)
        self.assertEqual(self.temp_files(), [])

    def test_invalidator_cannot_change_installation_or_target_binding(self):
        device = self.register()
        epoch = self.store.read().epoch
        before = (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes())

        def tamper(state, *_args):
            state["target"]["scope"] = "project:unexpected"

        with self.assertRaises(ValueError):
            self.store.revoke_device(epoch, device.device_id, invalidator=tamper)
        self.assertEqual(
            (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes()),
            before,
        )
        self.assertEqual(self.store.read().epoch, epoch)
        self.assertIsNone(self.store.read().devices[device.device_id].revoked_at)

    def test_target_binding_is_independent_of_device_validity(self):
        device = self.register()
        self.assertEqual(self.store.authenticate_device(TOKEN_A, verify_target=True).device_id, device.device_id)
        self.provider.identity = TargetIdentity("sqlite", "/synthetic/private/memory.db#inode-303", "global")
        with self.assertRaises(TargetReplaced):
            self.store.authenticate_device(TOKEN_A, verify_target=True)
        self.assertEqual(self.store.validate_device(device.device_id, verify_target=False).device_id, device.device_id)

    def test_explicit_target_rebind_rotates_binding_and_clears_permissions(self):
        device = self.register()
        epoch = self.store.read().epoch

        def seed(state):
            state["grants"]["g1"] = {"device_id": device.device_id, "binding_version": 1}
            state["requests"]["r1"] = {"device_id": device.device_id}

        epoch = self.store.mutate(epoch, seed).snapshot.epoch
        old_target = self.store.read().target
        self.provider.identity = TargetIdentity("weknora", "replacement-blue-instance", "project:demo")
        with self.assertRaises(TargetBackendMismatch):
            self.store.read_verified()
        rebound = self.store.rebind_target(epoch)
        self.assertNotEqual(rebound.target_id, old_target.target_id)
        self.assertEqual(rebound.installation_id, old_target.installation_id)
        self.assertEqual(rebound.backend, "weknora")
        self.assertEqual(rebound.scope, "project:demo")
        self.assertEqual(rebound.binding_version, old_target.binding_version + 1)
        self.assertEqual(self.raw_state()["grants"], {})
        self.assertEqual(self.raw_state()["requests"], {})
        self.assertEqual(self.store.read_verified().target.target_id, rebound.target_id)
        self.assertEqual(self.store.authenticate_device(TOKEN_A, verify_target=True).device_id, device.device_id)


class ConcurrencyAndRecoveryTests(ConnectStateTestBase):
    def setUp(self):
        super().setUp()
        self.initialize()

    def test_two_processes_with_same_epoch_do_not_overwrite_each_other(self):
        device = self.register()
        expected = self.store.read().epoch
        race = self.root / "race"
        race.mkdir()
        ready = race / "ready"
        ready.mkdir()
        go = race / "go"
        script = r'''
import json, sys, time
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, sys.argv[7])
sys.path.insert(0, sys.argv[10])
from connect_continuity_helpers import FileContinuityWitness
from onemem_connect import StateConflict, StateStore, TargetIdentity
private, anchor, expected, device_id, label, ready_dir = sys.argv[1:7]
result_path = Path(sys.argv[8])
clock = lambda: datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc)
provider = lambda: TargetIdentity("sqlite", "/synthetic/private/memory.db#inode-101", "global")
store = StateStore(
    private,
    anchor_dir=anchor,
    clock=clock,
    target_provider=provider,
    continuity_witness=FileContinuityWitness(sys.argv[11]),
)
(Path(ready_dir) / label).write_text("ready", encoding="utf-8")
deadline = time.monotonic() + 10
while not Path(sys.argv[9]).exists() and time.monotonic() < deadline:
    time.sleep(0.01)
try:
    record = store.rename_device(int(expected), device_id, label)
    outcome = {"status": "ok", "label": record.label}
except StateConflict:
    outcome = {"status": "conflict"}
result_path.write_text(json.dumps(outcome), encoding="utf-8")
'''
        processes = []
        for label in ("A", "B"):
            processes.append(
                subprocess.Popen(
                    [
                        sys.executable,
                        "-B",
                        "-c",
                        script,
                        str(self.private),
                        str(self.anchor),
                        str(expected),
                        device.device_id,
                        label,
                        str(ready),
                        str(ROOT / "src"),
                        str(race / (label + ".json")),
                        str(go),
                        str(ROOT / "tests"),
                        str(self.witness_path),
                    ],
                    env={"PYTHONDONTWRITEBYTECODE": "1"},
                )
            )
        deadline = time.monotonic() + 10
        while len(list(ready.iterdir())) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(list(ready.iterdir())), 2)
        go.write_text("go", encoding="utf-8")
        for process in processes:
            self.assertEqual(process.wait(timeout=10), 0)
        outcomes = [json.loads((race / (label + ".json")).read_text(encoding="utf-8")) for label in ("A", "B")]
        self.assertEqual([item["status"] for item in outcomes].count("ok"), 1)
        self.assertEqual([item["status"] for item in outcomes].count("conflict"), 1)
        winner = next(item["label"] for item in outcomes if item["status"] == "ok")
        final = self.store.read()
        self.assertEqual(final.epoch, expected + 1)
        self.assertEqual(final.devices[device.device_id].label, winner)

    def test_failure_before_replace_preserves_original_and_cleans_temp_files(self):
        device = self.register()
        epoch = self.store.read().epoch
        before = (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes())
        with mock.patch("onemem_connect.state.os.replace", side_effect=OSError("synthetic sensitive path")):
            with self.assertRaises(StateWriteError) as caught:
                self.store.rename_device(epoch, device.device_id, "不能提交")
        self.assertNotIn("sensitive path", str(caught.exception))
        self.assertEqual(
            (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes()),
            before,
        )
        self.assertEqual(self.temp_files(), [])
        self.assertEqual(self.store.read().devices[device.device_id].label, "公司电脑")

    def test_anchor_replace_failure_restores_previous_state_file(self):
        device = self.register()
        epoch = self.store.read().epoch
        before = (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes())
        original_replace = os.replace
        calls = {"count": 0}

        def flaky_replace(source, destination):
            calls["count"] += 1
            if calls["count"] == 2:
                raise OSError("synthetic anchor replacement failure")
            return original_replace(source, destination)

        with mock.patch("onemem_connect.state.os.replace", side_effect=flaky_replace):
            with self.assertRaises(StateWriteError):
                self.store.rename_device(epoch, device.device_id, "不能只改一半")
        self.assertGreaterEqual(calls["count"], 3)
        self.assertEqual(
            (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes()),
            before,
        )
        self.assertEqual(self.temp_files(), [])
        self.assertEqual(self.store.read().devices[device.device_id].label, "公司电脑")

    def test_restoring_old_state_copy_is_blocked_by_independent_anchor(self):
        device = self.register()
        old_state = self.store.state_path.read_bytes()
        epoch = self.store.read().epoch
        self.store.rename_device(epoch, device.device_id, "已更新")
        current_epoch = self.store.read().epoch
        self.store.revoke_device(current_epoch, device.device_id)
        current_anchor = self.store.anchor_path.read_bytes()

        self.store.state_path.write_bytes(old_state)
        with self.assertRaises(StateRollbackDetected):
            self.store.read()
        with self.assertRaises(StateRollbackDetected):
            self.store.authenticate_device(TOKEN_A)
        self.assertEqual(self.store.state_path.read_bytes(), old_state)
        self.assertEqual(self.store.anchor_path.read_bytes(), current_anchor)

    def test_restoring_state_and_anchor_together_is_blocked_by_continuity_witness(self):
        device = self.register()
        old_state = self.store.state_path.read_bytes()
        old_anchor = self.store.anchor_path.read_bytes()
        self.store.revoke_device(self.store.read().epoch, device.device_id)

        self.store.state_path.write_bytes(old_state)
        self.store.anchor_path.write_bytes(old_anchor)
        os.chmod(self.store.state_path, 0o600)
        os.chmod(self.store.anchor_path, 0o600)

        with self.assertRaises(StateRollbackDetected):
            self.store.read()
        with self.assertRaises(StateRollbackDetected):
            self.store.authenticate_device(TOKEN_A)
        with self.assertRaises(StateRollbackDetected):
            self.make_store().authenticate_device(TOKEN_A)

    def test_normal_restart_with_trusted_witness_keeps_valid_authorization_record(self):
        device = self.register()
        restarted = StateStore(
            self.private,
            anchor_dir=self.anchor,
            clock=self.clock,
            target_provider=self.provider,
            continuity_witness=FileContinuityWitness(self.witness_path),
        )
        snapshot = restarted.read()
        self.assertEqual(snapshot.devices[device.device_id].label, device.label)
        self.assertEqual(restarted.authenticate_device(TOKEN_A).device_id, device.device_id)

    def test_restart_without_adaptable_continuity_fails_closed(self):
        self.register()
        fresh_process = StateStore(
            self.private,
            anchor_dir=self.anchor,
            clock=self.clock,
            target_provider=self.provider,
            continuity_witness=ProcessContinuityWitness(),
        )
        with self.assertRaises(StateRecoveryRequired):
            fresh_process.read()
        with self.assertRaises(StateRecoveryRequired):
            fresh_process.authenticate_device(TOKEN_A)

    def test_same_epoch_state_tampering_fails_anchor_digest(self):
        device = self.register()
        raw = self.raw_state()
        raw["devices"][device.device_id]["label"] = "合法但被篡改"
        self.store.state_path.write_text(
            json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            encoding="utf-8",
        )
        with self.assertRaises(StateRollbackDetected):
            self.store.read()
        with self.assertRaises(StateRollbackDetected):
            self.store.authenticate_device(TOKEN_A)

    def test_next_transaction_cleans_stale_temporary_files(self):
        device = self.register()
        epoch = self.store.read().epoch
        stale_state = self.private / ".connect-state.json.999.crashed.tmp"
        stale_anchor = self.anchor / ".rollback-anchor.json.999.crashed.tmp"
        stale_state.write_bytes(b"partial")
        stale_anchor.write_bytes(b"partial")
        self.assertEqual(set(self.temp_files()), {stale_state, stale_anchor})
        self.store.rename_device(epoch, device.device_id, "临时文件已清理")
        self.assertEqual(self.temp_files(), [])
        self.assertEqual(self.store.read().devices[device.device_id].label, "临时文件已清理")

    def test_missing_anchor_or_mismatched_fresh_copy_requires_controlled_recovery(self):
        device = self.register()
        old_token = TOKEN_A
        old_installation = self.store.read().installation.installation_id
        old_target = self.store.read().target.target_id
        self.store.anchor_path.unlink()
        with self.assertRaises(StateRecoveryRequired):
            self.store.authenticate_device(old_token)

        with self.assertRaises(RecoveryNotConfirmed):
            self.store.reset_for_recovery()
        recovered = self.store.reset_for_recovery(confirm_rebind=True)
        self.assertNotEqual(recovered.installation.installation_id, old_installation)
        self.assertNotEqual(recovered.target.target_id, old_target)
        self.assertEqual(recovered.epoch, 1)
        self.assertEqual(dict(recovered.devices), {})
        self.assertEqual(self.raw_state()["grants"], {})
        self.assertEqual(self.raw_state()["requests"], {})
        with self.assertRaises(AuthenticationError):
            self.store.authenticate_device(old_token)

        other_private = self.root / "other-private"
        other_anchor = self.root / "other-anchor"
        other = self.make_store(private=other_private, anchor=other_anchor)
        other.initialize()
        self.store.state_path.write_bytes(other.state_path.read_bytes())
        with self.assertRaises(StateRollbackDetected):
            self.store.read()

    def test_previous_generation_snapshot_is_rejected_after_controlled_recovery(self):
        device = self.register()
        old_state = self.store.state_path.read_bytes()
        old_anchor = self.store.anchor_path.read_bytes()
        old_state_id = self.store.read().state_id
        self.store.anchor_path.unlink()
        with self.assertRaises(StateRecoveryRequired):
            self.store.read()

        fresh = self.store.reset_for_recovery(confirm_rebind=True)
        self.assertNotEqual(fresh.state_id, old_state_id)
        fresh_state = self.store.state_path.read_bytes()
        fresh_anchor = self.store.anchor_path.read_bytes()

        # The new generation survives an ordinary restart with the same
        # trusted witness and storage namespace.
        restarted = StateStore(
            self.private,
            anchor_dir=self.anchor,
            clock=self.clock,
            target_provider=self.provider,
            continuity_witness=FileContinuityWitness(self.witness_path),
        )
        self.assertEqual(restarted.read().state_id, fresh.state_id)

        # Restoring the previous installation's complete last snapshot must
        # not make the replaced installation current again.
        self.store.state_path.write_bytes(old_state)
        self.store.anchor_path.write_bytes(old_anchor)
        os.chmod(self.store.state_path, 0o600)
        os.chmod(self.store.anchor_path, 0o600)
        with self.assertRaises(StateRollbackDetected):
            self.store.read()
        with self.assertRaises(StateRollbackDetected):
            restarted.authenticate_device(TOKEN_A)

        self.store.state_path.write_bytes(fresh_state)
        self.store.anchor_path.write_bytes(fresh_anchor)
        os.chmod(self.store.state_path, 0o600)
        os.chmod(self.store.anchor_path, 0o600)
        self.assertEqual(restarted.read().state_id, fresh.state_id)
        with self.assertRaises(AuthenticationError):
            restarted.authenticate_device(TOKEN_A)
        self.assertIsNotNone(device.device_id)

    def test_recovery_crash_between_file_commit_and_witness_advance_fails_closed(self):
        self.register()
        self.store.anchor_path.unlink()
        with mock.patch.object(
            self.witness,
            "replace",
            side_effect=OSError("synthetic witness outage"),
        ):
            with self.assertRaises(StateWriteError):
                self.store.reset_for_recovery(confirm_rebind=True)

        # Files already contain a new generation while the witness still names
        # the replaced one.  Reads fail closed until recovery is retried.
        with self.assertRaises(StateRollbackDetected):
            self.store.read()
        recovered = self.store.reset_for_recovery(confirm_rebind=True)
        self.assertEqual(self.store.read().state_id, recovered.state_id)

    def test_corrupt_state_recovery_does_not_accept_restored_old_snapshot(self):
        self.register()
        old_state = self.store.state_path.read_bytes()
        old_anchor = self.store.anchor_path.read_bytes()
        self.store.state_path.write_bytes(b"{synthetic-corrupt")
        with self.assertRaises(StateCorrupt):
            self.store.read()

        fresh = self.store.reset_for_recovery(confirm_rebind=True)
        fresh_state = self.store.state_path.read_bytes()
        fresh_anchor = self.store.anchor_path.read_bytes()

        self.store.state_path.write_bytes(old_state)
        self.store.anchor_path.write_bytes(old_anchor)
        os.chmod(self.store.state_path, 0o600)
        os.chmod(self.store.anchor_path, 0o600)
        with self.assertRaises(StateRollbackDetected):
            self.store.read()

        self.store.state_path.write_bytes(fresh_state)
        self.store.anchor_path.write_bytes(fresh_anchor)
        os.chmod(self.store.state_path, 0o600)
        os.chmod(self.store.anchor_path, 0o600)
        self.assertEqual(self.store.read().state_id, fresh.state_id)

    def test_removed_files_cannot_silently_reinitialize_an_existing_generation(self):
        self.store.state_path.unlink()
        self.store.anchor_path.unlink()
        with self.assertRaises(StateRecoveryRequired):
            self.store.initialize()

    def test_delivery_commit_and_revocation_share_one_ordered_lock(self):
        device = self.register()
        entered = threading.Event()
        release = threading.Event()
        committed = {}

        def validate(snapshot):
            entered.set()
            self.assertTrue(release.wait(5))
            return snapshot.epoch

        def commit():
            committed["epoch"] = self.store.commit_delivery(validate)

        committer = threading.Thread(target=commit)
        committer.start()
        self.assertTrue(entered.wait(5))
        revoked = threading.Event()

        def revoke():
            self.store.revoke_device(self.store.read().epoch, device.device_id)
            revoked.set()

        revoker = threading.Thread(target=revoke)
        revoker.start()
        time.sleep(0.1)
        self.assertFalse(revoked.is_set())
        release.set()
        committer.join(5)
        revoker.join(5)
        self.assertFalse(committer.is_alive())
        self.assertFalse(revoker.is_alive())
        self.assertTrue(revoked.is_set())
        self.assertEqual(committed["epoch"], self.store.read().epoch - 1)
        self.assertIsNotNone(self.store.read().devices[device.device_id].revoked_at)

    def test_request_deadline_bounds_authorization_lock_without_changing_state(self):
        device = self.register()
        before = (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes())
        acquired = threading.Event()
        release = threading.Event()

        def hold_lock():
            with self.store._lock(exclusive=True, create=False):
                acquired.set()
                release.wait(5)

        holder = threading.Thread(target=hold_lock)
        holder.start()
        try:
            self.assertTrue(acquired.wait(5))
            started = time.monotonic()
            with request_deadline(seconds=0.05):
                with self.assertRaises(StateAccessTimeout):
                    self.store.read()
            self.assertLess(time.monotonic() - started, 0.5)
        finally:
            release.set()
            holder.join(5)
        self.assertFalse(holder.is_alive())
        self.assertEqual(
            (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes()),
            before,
        )
        self.assertEqual(self.store.authenticate_device(TOKEN_A).device_id, device.device_id)

    def test_delivery_fence_rechecks_deadline_before_commit(self):
        self.register()
        with request_deadline(seconds=0.02):
            time.sleep(0.03)
            with self.assertRaises(StateAccessTimeout):
                self.store.commit_delivery(lambda snapshot: snapshot.epoch)
        self.assertEqual(self.store.read().epoch, 2)

    def test_mutation_with_missing_state_never_recreates_it(self):
        device = self.register()
        epoch = self.store.read().epoch
        self.store.state_path.unlink()
        with self.assertRaises(StateRecoveryRequired):
            self.store.rename_device(epoch, device.device_id, "不应重建")
        self.assertFalse(self.store.state_path.exists())
        with self.assertRaises(StateRecoveryRequired):
            self.store.register_device(epoch, label="不应重建", token=TOKEN_B)
        self.assertFalse(self.store.state_path.exists())

    def test_state_package_needs_neither_sqlite_nor_network(self):
        script = r'''
import sys
from datetime import datetime, timezone
blocked = []
def audit(event, args):
    if event == "import" and args[0] in {"sqlite3", "_sqlite3"}:
        blocked.append(event)
        raise AssertionError("sqlite import blocked")
    if event == "socket.connect":
        blocked.append(event)
        raise AssertionError("network blocked")
sys.addaudithook(audit)
sys.path.insert(0, sys.argv[2])
from onemem_connect import StateStore, TargetIdentity
root = __import__("pathlib").Path(sys.argv[1])
token = "mmcp_" + "isolated-synthetic-credential-000000003"
clock = lambda: datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc)
provider = lambda: TargetIdentity("weknora", "isolated-remote-identity", "global")
store = StateStore(root / "private", anchor_dir=root / "anchor", clock=clock, target_provider=provider)
snapshot = store.initialize()
device = store.register_device(snapshot.epoch, label="隔离测试", token=token)
store.authenticate_device(token, verify_target=True)
store.revoke_device(store.read().epoch, device.device_id)
assert not blocked and "sqlite3" not in sys.modules and "_sqlite3" not in sys.modules
'''
        result = subprocess.run(
            [sys.executable, "-S", "-B", "-c", script, str(self.root / "isolated"), str(ROOT / "src")],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class ServiceOwnershipTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.private = self.root / "private"
        self.anchor = self.root / "rollback-anchor"
        self.clock = Clock()
        self.provider = TargetProvider()
        self.stores = []
        self.addCleanup(self._close_stores)

    def _close_stores(self):
        for store in self.stores:
            store.close()
        self.stores.clear()

    def _track(self, store):
        self.stores.append(store)
        return store

    def _child(self, script, *args):
        return subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                script,
                str(ROOT / "tests"),
                str(ROOT / "src"),
                *[str(value) for value in args],
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_live_default_service_refuses_default_and_shared_child_recovery(self):
        store = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
            )
        )
        snapshot = store.initialize()
        registered = store.register_device(snapshot.epoch, label="服务主体 A", token=TOKEN_A)
        files = (store.state_path, store.anchor_path)
        before = tuple(path.read_bytes() for path in files)
        script = r'''
import json, sys
from datetime import datetime, timezone
from pathlib import Path
tests_dir, source_dir, private, anchor, witness_path, mode = sys.argv[1:7]
sys.path[:0] = [tests_dir, source_dir]
from connect_continuity_helpers import FileContinuityWitness
from onemem_connect import ServiceOwnershipUnavailable, StateStore, TargetIdentity
provider = lambda: TargetIdentity("sqlite", "/synthetic/private/memory.db#inode-101", "global")
kwargs = {"anchor_dir": Path(anchor), "target_provider": provider}
if mode == "shared":
    kwargs["continuity_witness"] = FileContinuityWitness(Path(witness_path))
store = StateStore(Path(private), **kwargs)
try:
    store.reset_for_recovery(confirm_rebind=True)
    outcome = {"status": "unexpected_success"}
except ServiceOwnershipUnavailable as error:
    outcome = {"status": "refused", "code": error.code}
finally:
    store.close()
print(json.dumps(outcome))
'''
        for mode in ("default", "shared"):
            result = self._child(
                script,
                self.private,
                self.anchor,
                self.root / "external-witness.json",
                mode,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                json.loads(result.stdout),
                {"status": "refused", "code": "service_ownership_unavailable"},
            )
            self.assertEqual(tuple(path.read_bytes() for path in files), before)
        self.assertEqual(
            store.authenticate_device(TOKEN_A, verify_target=False).device_id,
            registered.device_id,
        )

    def test_live_shared_service_refuses_independent_default_recovery(self):
        witness = FileContinuityWitness(self.root / "external-witness.json")
        store = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=witness,
            )
        )
        snapshot = store.initialize()
        registered = store.register_device(snapshot.epoch, label="共享见证 A", token=TOKEN_A)
        before = (store.state_path.read_bytes(), store.anchor_path.read_bytes())
        script = r'''
import json, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[2]]
from onemem_connect import ServiceOwnershipUnavailable, StateStore, TargetIdentity
provider = lambda: TargetIdentity("sqlite", "/synthetic/private/memory.db#inode-101", "global")
store = StateStore(
    Path(sys.argv[3]),
    anchor_dir=Path(sys.argv[4]),
    target_provider=provider,
)
try:
    store.reset_for_recovery(confirm_rebind=True)
    outcome = {"status": "unexpected_success"}
except ServiceOwnershipUnavailable as error:
    outcome = {"status": "refused", "code": error.code}
finally:
    store.close()
print(json.dumps(outcome))
'''
        result = self._child(script, self.private, self.anchor)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {"status": "refused", "code": "service_ownership_unavailable"},
        )
        self.assertEqual(
            (store.state_path.read_bytes(), store.anchor_path.read_bytes()),
            before,
        )
        self.assertEqual(store.authenticate_device(TOKEN_A).device_id, registered.device_id)

    def test_shared_witness_allows_live_peer_recovery_and_blocks_old_restore(self):
        witness = FileContinuityWitness(self.root / "external-witness.json")
        store = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=witness,
            )
        )
        snapshot = store.initialize()
        store.register_device(snapshot.epoch, label="共享见证 A", token=TOKEN_A)
        old_state_id = store.read().state_id
        before = (store.state_path.read_bytes(), store.anchor_path.read_bytes())
        script = r'''
import json, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[2]]
from connect_continuity_helpers import FileContinuityWitness
from onemem_connect import StateStore, TargetIdentity
provider = lambda: TargetIdentity("sqlite", "/synthetic/private/memory.db#inode-101", "global")
store = StateStore(
    Path(sys.argv[3]),
    anchor_dir=Path(sys.argv[4]),
    target_provider=provider,
    continuity_witness=FileContinuityWitness(Path(sys.argv[5])),
)
try:
    fresh = store.reset_for_recovery(confirm_rebind=True)
    outcome = {"status": "recovered", "state_id": fresh.state_id}
finally:
    store.close()
print(json.dumps(outcome))
'''
        result = self._child(
            script,
            self.private,
            self.anchor,
            self.root / "external-witness.json",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        outcome = json.loads(result.stdout)
        self.assertEqual(outcome["status"], "recovered")
        self.assertNotEqual(outcome["state_id"], old_state_id)
        fresh = store.read()
        self.assertEqual(fresh.state_id, outcome["state_id"])
        self.assertEqual(dict(fresh.devices), {})
        with self.assertRaises(AuthenticationError):
            store.authenticate_device(TOKEN_A)

        store.state_path.write_bytes(before[0])
        store.anchor_path.write_bytes(before[1])
        os.chmod(store.state_path, 0o600)
        os.chmod(store.anchor_path, 0o600)
        with self.assertRaises(StateRollbackDetected):
            store.read()
        with self.assertRaises(StateRollbackDetected):
            store.authenticate_device(TOKEN_A)

    def test_legal_default_recovery_after_service_exit_does_not_revive_old_credentials(self):
        setup = r'''
import json, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[2]]
from onemem_connect import StateStore, TargetIdentity
provider = lambda: TargetIdentity("sqlite", "/synthetic/private/memory.db#inode-101", "global")
token = "mmcp_" + "synthetic-device-credential-alpha-0001"
store = StateStore(
    Path(sys.argv[3]),
    anchor_dir=Path(sys.argv[4]),
    target_provider=provider,
)
try:
    snapshot = store.initialize()
    store.register_device(snapshot.epoch, label="待停止服务", token=token)
    store.authenticate_device(token)
    print(json.dumps({"status": "prepared"}))
finally:
    store.close()
'''
        result = self._child(setup, self.private, self.anchor)
        self.assertEqual(result.returncode, 0, result.stderr)
        old_state = self.private / "connect-state.json"
        old_anchor = self.anchor / "rollback-anchor.json"
        backup_state = self.root / "old-state.json"
        backup_anchor = self.root / "old-anchor.json"
        backup_state.write_bytes(old_state.read_bytes())
        backup_anchor.write_bytes(old_anchor.read_bytes())
        recover = r'''
import json, os, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[2]]
from onemem_connect import AuthenticationError, StateRecoveryRequired, StateRollbackDetected, StateStore, TargetIdentity
provider = lambda: TargetIdentity("sqlite", "/synthetic/private/memory.db#inode-101", "global")
token = "mmcp_" + "synthetic-device-credential-alpha-0001"
private, anchor, backup_state, backup_anchor = map(Path, sys.argv[3:7])
store = StateStore(private, anchor_dir=anchor, target_provider=provider)
outcome = {}
try:
    try:
        store.read()
        outcome["before"] = "unexpected"
    except StateRecoveryRequired:
        outcome["before"] = "recovery_required"
    fresh = store.reset_for_recovery(confirm_rebind=True)
    fresh_state = store.state_path.read_bytes()
    fresh_anchor = store.anchor_path.read_bytes()
    try:
        store.authenticate_device(token)
        outcome["old_token"] = "accepted"
    except AuthenticationError:
        outcome["old_token"] = "authentication_failed"
    store.state_path.write_bytes(backup_state.read_bytes())
    store.anchor_path.write_bytes(backup_anchor.read_bytes())
    os.chmod(store.state_path, 0o600)
    os.chmod(store.anchor_path, 0o600)
    try:
        store.authenticate_device(token)
        outcome["restored_old"] = "accepted"
    except StateRollbackDetected:
        outcome["restored_old"] = "state_rollback_detected"
    store.state_path.write_bytes(fresh_state)
    store.anchor_path.write_bytes(fresh_anchor)
    os.chmod(store.state_path, 0o600)
    os.chmod(store.anchor_path, 0o600)
    outcome["fresh_state_id"] = fresh.state_id
finally:
    store.close()
print(json.dumps(outcome))
'''
        result = self._child(
            recover,
            self.private,
            self.anchor,
            backup_state,
            backup_anchor,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        outcome = json.loads(result.stdout)
        self.assertEqual(outcome["before"], "recovery_required")
        self.assertEqual(outcome["old_token"], "authentication_failed")
        self.assertEqual(outcome["restored_old"], "state_rollback_detected")

        old_state.write_bytes(backup_state.read_bytes())
        old_anchor.write_bytes(backup_anchor.read_bytes())
        os.chmod(old_state, 0o600)
        os.chmod(old_anchor, 0o600)
        authenticate = r'''
import json, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[2]]
from onemem_connect import StateRecoveryRequired, StateStore, TargetIdentity
provider = lambda: TargetIdentity("sqlite", "/synthetic/private/memory.db#inode-101", "global")
token = "mmcp_" + "synthetic-device-credential-alpha-0001"
store = StateStore(
    Path(sys.argv[3]),
    anchor_dir=Path(sys.argv[4]),
    target_provider=provider,
)
try:
    try:
        store.authenticate_device(token)
        outcome = {"status": "accepted"}
    except StateRecoveryRequired:
        outcome = {"status": "recovery_required"}
finally:
    store.close()
print(json.dumps(outcome))
'''
        result = self._child(authenticate, self.private, self.anchor)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"status": "recovery_required"})

    def test_replacing_private_directory_does_not_create_second_service_authority(self):
        store = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
            )
        )
        snapshot = store.initialize()
        store.register_device(snapshot.epoch, label="原服务 A", token=TOKEN_A)
        private_backup = self.root / "private-before-restore"
        self.private.rename(private_backup)
        shutil.copytree(private_backup, self.private)
        store.anchor_path.unlink()
        before_state = store.state_path.read_bytes()
        script = r'''
import json, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[2]]
from onemem_connect import ServiceOwnershipUnavailable, StateStore, TargetIdentity
provider = lambda: TargetIdentity("sqlite", "/synthetic/private/memory.db#inode-101", "global")
store = StateStore(
    Path(sys.argv[3]),
    anchor_dir=Path(sys.argv[4]),
    target_provider=provider,
)
try:
    store.reset_for_recovery(confirm_rebind=True)
    outcome = {"status": "unexpected_success"}
except ServiceOwnershipUnavailable as error:
    outcome = {"status": "refused", "code": error.code}
finally:
    store.close()
print(json.dumps(outcome))
'''
        result = self._child(script, self.private, self.anchor)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {"status": "refused", "code": "service_ownership_unavailable"},
        )
        self.assertEqual(store.state_path.read_bytes(), before_state)
        self.assertFalse(store.anchor_path.exists())

    def test_replacing_service_authority_inode_permanently_invalidates_live_store(self):
        witness = ProcessContinuityWitness()
        store = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=witness,
            )
        )
        snapshot = store.initialize()
        store.register_device(snapshot.epoch, label="原服务", token=TOKEN_A)
        before_state = store.state_path.read_bytes()
        before_anchor = store.anchor_path.read_bytes()
        witness_before = witness.observe(store._continuity_key)
        anchor_backup = self.root / "anchor-before-restore"
        self.anchor.rename(anchor_backup)
        shutil.copytree(anchor_backup, self.anchor)

        with self.assertRaises(ServiceOwnershipUnavailable):
            store.read()
        with self.assertRaises(ServiceOwnershipUnavailable):
            store.authenticate_device(TOKEN_A)
        self.assertIsNone(witness.observe(store._continuity_key))
        self.assertNotEqual(witness_before, None)
        self.assertEqual(store.state_path.read_bytes(), before_state)
        self.assertEqual(store.anchor_path.read_bytes(), before_anchor)

    def test_missing_service_authority_refuses_recovery_without_recreating_it(self):
        store = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
            )
        )
        snapshot = store.initialize()
        store.register_device(snapshot.epoch, label="原服务", token=TOKEN_A)
        original = (store.state_path.read_bytes(), store.anchor_path.read_bytes())
        store.close()
        store.service_path.unlink()

        replacement = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
            )
        )
        with self.assertRaises(ServiceOwnershipUnavailable):
            replacement.reset_for_recovery(confirm_rebind=True)
        self.assertFalse(store.service_path.exists())
        self.assertEqual(
            (store.state_path.read_bytes(), store.anchor_path.read_bytes()),
            original,
        )

    def test_process_local_instances_share_only_one_witness_authority(self):
        witness = ProcessContinuityWitness()
        first = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=witness,
            )
        )
        snapshot = first.initialize()
        registered = first.register_device(snapshot.epoch, label="权威实例", token=TOKEN_A)
        original = (
            first.state_path.read_bytes(),
            first.anchor_path.read_bytes(),
            first.service_path.read_bytes(),
        )
        peer = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=witness,
            )
        )
        self.assertEqual(peer.read().state_id, first.read().state_id)
        peer.close()
        self.assertEqual(first.authenticate_device(TOKEN_A).device_id, registered.device_id)

        conflicting = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=ProcessContinuityWitness(),
            )
        )
        with self.assertRaises(ServiceOwnershipUnavailable):
            conflicting.reset_for_recovery(confirm_rebind=True)
        self.assertEqual(
            (
                first.state_path.read_bytes(),
                first.anchor_path.read_bytes(),
                first.service_path.read_bytes(),
            ),
            original,
        )
        self.assertEqual(first.authenticate_device(TOKEN_A).device_id, registered.device_id)

    def test_shared_authority_mode_cannot_switch_through_stopped_service(self):
        witness = FileContinuityWitness(self.root / "external-witness.json")
        store = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=witness,
            )
        )
        snapshot = store.initialize()
        registered = store.register_device(snapshot.epoch, label="共享服务", token=TOKEN_A)
        original = (
            store.state_path.read_bytes(),
            store.anchor_path.read_bytes(),
            store.service_path.read_bytes(),
        )
        store.close()

        default_store = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
            )
        )
        with self.assertRaises(ServiceOwnershipUnavailable):
            default_store.reset_for_recovery(confirm_rebind=True)
        self.assertEqual(
            (
                store.state_path.read_bytes(),
                store.anchor_path.read_bytes(),
                store.service_path.read_bytes(),
            ),
            original,
        )

        reopened = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=FileContinuityWitness(self.root / "external-witness.json"),
            )
        )
        self.assertEqual(reopened.authenticate_device(TOKEN_A).device_id, registered.device_id)
        fresh = reopened.reset_for_recovery(confirm_rebind=True)
        with self.assertRaises(AuthenticationError):
            reopened.authenticate_device(TOKEN_A)
        self.assertNotEqual(fresh.state_id, snapshot.state_id)

    def test_different_external_witness_cannot_reclaim_same_installation(self):
        first_witness = FileContinuityWitness(self.root / "witness-a.json")
        store = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=first_witness,
            )
        )
        snapshot = store.initialize()
        registered = store.register_device(snapshot.epoch, label="外部见证 A", token=TOKEN_A)
        original = (
            store.state_path.read_bytes(),
            store.anchor_path.read_bytes(),
            store.service_path.read_bytes(),
        )
        store.close()
        other = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=FileContinuityWitness(self.root / "witness-b.json"),
            )
        )
        with self.assertRaises(ServiceOwnershipUnavailable):
            other.reset_for_recovery(confirm_rebind=True)
        self.assertEqual(
            (
                store.state_path.read_bytes(),
                store.anchor_path.read_bytes(),
                store.service_path.read_bytes(),
            ),
            original,
        )
        reopened = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=FileContinuityWitness(self.root / "witness-a.json"),
            )
        )
        self.assertEqual(reopened.authenticate_device(TOKEN_A).device_id, registered.device_id)

    def test_physical_installation_aliases_share_one_witness_namespace(self):
        witness = FileContinuityWitness(self.root / "alias-witness.json")
        store = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=witness,
            )
        )
        original = store.initialize()
        alias = self.root / "PRIVATE"
        if not alias.exists() or not alias.samefile(store.private_dir):
            self.skipTest("requires a case-insensitive filesystem")
        peer = self._track(
            StateStore(
                alias,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=FileContinuityWitness(self.root / "alias-witness.json"),
            )
        )
        fresh = peer.reset_for_recovery(confirm_rebind=True)
        self.assertNotEqual(fresh.state_id, original.state_id)
        self.assertEqual(
            witness.observe(store._continuity_key),
            (fresh.state_id, fresh.epoch),
        )

    def test_copied_authority_record_does_not_bind_to_another_installation(self):
        witness = FileContinuityWitness(self.root / "binding-witness.json")
        first = self._track(
            StateStore(
                self.root / "private-a",
                anchor_dir=self.root / "anchor-a",
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=witness,
            )
        )
        first.initialize()
        first_key = first._continuity_key
        copied_authority = first.service_path.read_bytes()
        first.close()

        second_private = self.root / "private-b"
        second_anchor = self.root / "anchor-b"
        second = self._track(
            StateStore(
                second_private,
                anchor_dir=second_anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=FileContinuityWitness(self.root / "binding-witness.json"),
            )
        )
        second.initialize()
        self.assertNotEqual(second._continuity_key, first_key)
        second.close()
        second.service_path.write_bytes(copied_authority)
        os.chmod(second.service_path, 0o600)
        before = (second.state_path.read_bytes(), second.anchor_path.read_bytes())

        copied = self._track(
            StateStore(
                second_private,
                anchor_dir=second_anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=FileContinuityWitness(self.root / "binding-witness.json"),
            )
        )
        with self.assertRaises(ServiceOwnershipUnavailable):
            copied.read()
        self.assertEqual(
            (second.state_path.read_bytes(), second.anchor_path.read_bytes()),
            before,
        )

    @unittest.skipUnless(hasattr(os, "fork"), "requires POSIX fork")
    def test_forked_process_cannot_use_or_release_inherited_service_lease(self):
        store = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
            )
        )
        original = store.initialize()
        before = (
            store.service_path.read_bytes(),
            store.state_path.read_bytes(),
            store.anchor_path.read_bytes(),
        )

        pid = os.fork()
        if pid == 0:
            try:
                store.reset_for_recovery(confirm_rebind=True)
            except ServiceOwnershipUnavailable:
                os._exit(0)
            except BaseException:
                os._exit(2)
            os._exit(1)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 0)
        self.assertEqual(
            (
                store.service_path.read_bytes(),
                store.state_path.read_bytes(),
                store.anchor_path.read_bytes(),
            ),
            before,
        )
        self.assertEqual(store.read().state_id, original.state_id)

        pid = os.fork()
        if pid == 0:
            child_store = StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
            )
            try:
                child_store.reset_for_recovery(confirm_rebind=True)
                exit_code = 1
            except ServiceOwnershipUnavailable:
                exit_code = 0
            except BaseException:
                exit_code = 2
            finally:
                child_store.close()
            os._exit(exit_code)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 0)
        self.assertEqual(store.read().state_id, original.state_id)

        pid = os.fork()
        if pid == 0:
            try:
                store.close()
                os._exit(0)
            except BaseException:
                os._exit(2)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 0)
        self.assertEqual(store.read().state_id, original.state_id)

        store.close()
        recovered = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=ProcessContinuityWitness(),
            )
        )
        fresh = recovered.reset_for_recovery(confirm_rebind=True)
        self.assertNotEqual(fresh.state_id, original.state_id)

    def test_concurrent_readers_share_service_lease_without_spurious_loss(self):
        first = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
            )
        )
        initial = first.initialize()
        second = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
            )
        )
        self.assertEqual(second.read().state_id, initial.state_id)
        before = first.service_path.read_bytes()
        start = threading.Barrier(2)

        def read_many(store):
            start.wait(5)
            for _ in range(500):
                self.assertEqual(store.read().state_id, initial.state_id)
            return True

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(list(pool.map(read_many, (first, second))), [True, True])
        self.assertEqual(first.service_path.read_bytes(), before)
        self.assertEqual(first.read().state_id, initial.state_id)
        self.assertEqual(second.read().state_id, initial.state_id)

    def test_shared_witness_without_stable_identity_is_rejected_before_write(self):
        class MissingAuthority(ContinuityWitness):
            def observe(self, installation_key):
                return None

            def advance(self, installation_key, state_id, epoch):
                return None

            def replace(self, installation_key, state_id, epoch):
                return None

        store = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=MissingAuthority(),
            )
        )
        with self.assertRaises(ServiceOwnershipUnavailable):
            store.initialize()
        self.assertFalse(store.service_path.exists())
        self.assertFalse(store.state_path.exists())
        self.assertFalse(store.anchor_path.exists())

    def test_live_authority_permissions_are_checked_on_every_operation(self):
        store = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
            )
        )
        snapshot = store.initialize()
        store.register_device(snapshot.epoch, label="权限测试", token=TOKEN_A)
        before = (store.state_path.read_bytes(), store.anchor_path.read_bytes())
        os.chmod(store.service_path, 0o640)
        with self.assertRaises(ServiceOwnershipUnavailable):
            store.read()
        with self.assertRaises(ServiceOwnershipUnavailable):
            store.commit_delivery(lambda current: current.epoch)
        self.assertEqual(
            (store.state_path.read_bytes(), store.anchor_path.read_bytes()),
            before,
        )

    def test_empty_explicit_shared_witness_is_not_replaced_by_default(self):
        class EmptyWitness(FileContinuityWitness):
            def __len__(self):
                return len(self._read_unlocked())

        witness = EmptyWitness(self.root / "empty-shared-witness.json")
        store = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=witness,
            )
        )
        snapshot = store.initialize()
        authority = json.loads(store.service_path.read_text(encoding="utf-8"))
        self.assertEqual(authority["mode"], "shared")
        self.assertEqual(authority["witness_id"], witness.authority_id())
        self.assertEqual(
            witness.observe(store._continuity_key),
            (snapshot.state_id, snapshot.epoch),
        )

    def test_empty_witness_without_stable_identity_is_rejected_before_write(self):
        class EmptyWitness(FileContinuityWitness):
            authority_id = None

            def __len__(self):
                return len(self._read_unlocked())

        store = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=EmptyWitness(self.root / "empty-no-identity.json"),
            )
        )
        with self.assertRaises(ServiceOwnershipUnavailable):
            store.initialize()
        self.assertFalse(any(path.is_file() for path in self.root.rglob("*")))

    def test_anchor_alias_of_private_directory_is_rejected(self):
        self.private.mkdir(mode=0o700)
        alias = self.root / "PRIVATE"
        if not alias.exists() or not alias.samefile(self.private):
            self.skipTest("requires a case-insensitive filesystem")
        with self.assertRaises(ValueError):
            StateStore(
                self.private,
                anchor_dir=alias,
                clock=self.clock,
                target_provider=self.provider,
            )
        self.assertFalse(any(path.is_file() for path in self.private.rglob("*")))

    def test_anchor_nested_through_private_alias_is_rejected(self):
        self.private.mkdir(mode=0o700)
        alias = self.root / "PRIVATE"
        if not alias.exists() or not alias.samefile(self.private):
            self.skipTest("requires a case-insensitive filesystem")
        with self.assertRaises(ValueError):
            StateStore(
                self.private,
                anchor_dir=alias / "child",
                clock=self.clock,
                target_provider=self.provider,
            )
        self.assertFalse(any(path.is_file() for path in self.private.rglob("*")))

    def test_private_permission_loss_clears_witness_and_requires_new_instance(self):
        if os.name == "nt":
            self.skipTest("POSIX mode bits only")
        witness = ProcessContinuityWitness()
        store = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=witness,
            )
        )
        snapshot = store.initialize()
        registered = store.register_device(snapshot.epoch, label="权限失权", token=TOKEN_A)
        key = store._continuity_key
        before = (
            store.state_path.read_bytes(),
            store.anchor_path.read_bytes(),
            store.service_path.read_bytes(),
        )
        os.chmod(self.private, 0o750)
        try:
            with self.assertRaises(ServiceOwnershipUnavailable):
                store.read()
        finally:
            os.chmod(self.private, 0o700)
        self.assertIsNone(witness.observe(key))
        self.assertEqual(
            (
                store.state_path.read_bytes(),
                store.anchor_path.read_bytes(),
                store.service_path.read_bytes(),
            ),
            before,
        )
        with self.assertRaises(ServiceOwnershipUnavailable):
            store.read()

        restored = self._track(
            StateStore(
                self.private,
                anchor_dir=self.anchor,
                clock=self.clock,
                target_provider=self.provider,
                continuity_witness=ProcessContinuityWitness(),
            )
        )
        fresh = restored.reset_for_recovery(confirm_rebind=True)
        self.assertNotEqual(fresh.state_id, snapshot.state_id)
        with self.assertRaises(AuthenticationError):
            restored.authenticate_device(TOKEN_A)
        self.assertIsNotNone(registered.device_id)


class PackagingManifestTests(unittest.TestCase):
    def test_python_docker_and_desktop_manifests_include_connect_package(self):
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('packages = ["onemem_console", "onemem_connect"]', pyproject)
        dockerfile = (ROOT / "deploy/Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY src/onemem_connect/*.py /app/onemem_connect/", dockerfile)
        self.assertIn("src/onemem_console/*.css /app/onemem_console/", dockerfile)
        ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
        for pattern in ("**/__pycache__", "**/*.pyc", "**/*.db", "**/.env", "**/*.pem"):
            self.assertIn(pattern, ignore)
        desktop = (ROOT / "deploy/desktop/build.py").read_text(encoding="utf-8")
        self.assertIn('"onemem_connect"', desktop)


if __name__ == "__main__":
    unittest.main()
