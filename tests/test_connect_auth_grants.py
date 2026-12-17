"""Synthetic T03 tests: grant applications, previews, decisions and revocation."""
from __future__ import annotations

from datetime import timedelta
import json
import os
import re
import secrets
import threading
import time
import unittest

from connect_auth_helpers import (
    AuthTestBase,
    GRANTS_KEY,
    T0,
    parse_time,
)
from onemem_connect import (
    AuthenticationError,
    DeviceRevoked,
    DeviceNotFound,
    GrantFailure,
    GrantsService,
    OwnerAuthorizationError,
    OwnerSession,
    PairingFailure,
    PolicyFailure,
    StateCorrupt,
    StateRecoveryRequired,
    StateStore,
    StateRollbackDetected,
    TargetIdentity,
)


PREVIEW_VERSION_RE = re.compile(r"^pv1_[0-9a-f]{64}$")


class GrantApplicationTests(AuthTestBase):
    def test_only_active_devices_can_request_bootstrap_read_for_one_app_instance(self):
        device, token = self.register_device("公司电脑")
        with self.assertRaises(GrantFailure) as invalid_token:
            self.grants.create_grant("mmcp_not-a-registered-token-000000000000", "inst-a", "Codex", "bootstrap.read")
        self.assertEqual((invalid_token.exception.status, invalid_token.exception.code), (401, "invalid_device_token"))
        for app_instance, label, capability, code in (
            ("", "Codex", "bootstrap.read", "invalid_app_instance_id"),
            ("inst a", "Codex", "bootstrap.read", "invalid_app_instance_id"),
            ("inst-a", "", "bootstrap.read", "invalid_app_label"),
            ("inst-a", "x" * 65, "bootstrap.read", "invalid_app_label"),
            ("inst-a", "Codex", "memory.search", "invalid_capability"),
            ("inst-a", "Codex", "bootstrap.write", "invalid_capability"),
        ):
            with self.subTest(app_instance=app_instance, label=label, capability=capability):
                with self.assertRaises(GrantFailure) as failure:
                    self.grants.create_grant(token, app_instance, label, capability)
                self.assertEqual((failure.exception.status, failure.exception.code), (400, code))

        created = self.create_grant_request(token)
        self.assertEqual(set(created), {"request_id", "claim_code", "expires_at"})
        self.assertTrue(created["claim_code"].startswith("pgc_"))
        self.assertNotIn(created["claim_code"], self.stored_text())
        self.assertNotIn(token, self.stored_text())
        record = self.raw_state()["requests"][created["request_id"]]
        self.assertEqual(record["record_version"], 1)
        self.assertEqual(record["kind"], "grant")
        self.assertEqual(record["status"], "pending")
        self.assertEqual(record["device_id"], device.device_id)
        self.assertEqual(record["app_instance_id"], "inst-codex-a")
        self.assertEqual(record["capabilities"], ["bootstrap.read"])
        self.assertNotIn("claim_code", record)
        self.assertNotIn(created["claim_code"], json.dumps(record))

        self.store.revoke_device(self.store.read().epoch, device.device_id)
        with self.assertRaises(GrantFailure) as revoked:
            self.grants.create_grant(token, "inst-a", "Codex", "bootstrap.read")
        self.assertEqual((revoked.exception.status, revoked.exception.code), (401, "device_revoked"))

        expiring, expiring_token = self.register_device("将到期设备", redeemed_at=T0 - timedelta(days=30))
        with self.assertRaises(GrantFailure) as expired:
            self.grants.create_grant(expiring_token, "inst-a", "Codex", "bootstrap.read")
        self.assertEqual((expired.exception.status, expired.exception.code), (401, "device_expired"))
        self.assertEqual(len(self.store.read().devices), 2)

    def test_public_control_routes_validate_grants_and_do_not_expose_owner_plane(self):
        device, token = self.register_device("公司电脑")
        before = (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes())
        cases = [
            ("GET", "/grants", None, token, 405, "method_not_allowed"),
            ("POST", "/grants", {"app_instance_id": "inst-a", "app_label": "Codex", "requested_capability": "bootstrap.read"}, None, 401, "invalid_device_token"),
            ("POST", "/grants", {"app_instance_id": "inst-a", "app_label": "Codex", "requested_capability": "bootstrap.read", "decision": "approve"}, token, 400, "invalid_request"),
            ("POST", "/grants", {"app_instance_id": "inst-a", "app_label": "Codex", "requested_capability": "bootstrap.read", "role": "owner"}, token, 400, "invalid_request"),
            ("POST", "/grants", {"app_instance_id": "inst-a", "app_label": "Codex"}, token, 400, "invalid_request"),
            ("POST", "/grants", {"app_instance_id": "inst-a", "app_label": "Codex", "requested_capability": "admin"}, token, 400, "invalid_capability"),
        ]
        for method, endpoint, payload, auth, status, code in cases:
            with self.subTest(endpoint=endpoint, payload=payload):
                response = self.api(method, endpoint, payload=payload, bearer=auth)
                self.assertEqual(response.status, status)
                self.assertEqual(response.json(), {"code": code, "request_id": None})
                self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        self.assertEqual((self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes()), before)
        created = self.api(
            "POST",
            "/grants",
            payload={"app_instance_id": "inst-a", "app_label": "Codex", "requested_capability": "bootstrap.read"},
            bearer=token,
        )
        self.assertEqual(created.status, 201)
        body = created.json()
        self.assertEqual(set(body), {"request_id", "claim_code", "expires_at"})
        self.assertEqual(created.headers.get("X-Content-Type-Options"), "nosniff")
        for endpoint in ("/owner/pending", "/owner/grants", "/owner/devices", "/owner/revoke"):
            with self.subTest(endpoint=endpoint):
                response = self.api("POST", endpoint, payload={"request_id": body["request_id"]}, bearer=token)
                self.assertEqual(response.status, 404)
                self.assertNotIn(body["request_id"], response.body.decode("utf-8"))

        pending = self.api(
            "POST",
            "/grants/exchange",
            payload={"request_id": body["request_id"], "claim_code": body["claim_code"]},
            bearer=token,
        )
        self.assertEqual(pending.status, 202)
        self.assertEqual(pending.json(), {"request_id": body["request_id"], "status": "pending"})
        wrong_code = self.api(
            "POST",
            "/grants/exchange",
            payload={"request_id": body["request_id"], "claim_code": "pgc_wrong-claim-code-000000000000"},
            bearer=token,
        )
        self.assertEqual(wrong_code.status, 401)
        self.assertEqual(wrong_code.json(), {"code": "invalid_claim_code", "request_id": body["request_id"]})
        extra = self.api(
            "POST",
            "/grants/exchange",
            payload={"request_id": body["request_id"], "claim_code": body["claim_code"], "role": "owner"},
            bearer=token,
        )
        self.assertEqual(extra.status, 400)
        self.assertEqual(extra.json(), {"code": "invalid_request", "request_id": body["request_id"]})
        self.assertNotIn(device.device_id, self.raw_state()["grants"])
        self.assertEqual(self.raw_state()["grants"], {})
        self.assertNotIn(body["claim_code"], self.stored_text())

    def test_same_label_different_instances_or_devices_cannot_claim_each_other(self):
        device_a, token_a = self.register_device("电脑 A")
        device_b, token_b = self.register_device("电脑 B")
        req_a = self.create_grant_request(token_a, "inst-codex-a", "Codex")
        req_b = self.create_grant_request(token_a, "inst-codex-b", "Codex")
        req_other_device = self.create_grant_request(token_b, "inst-codex-a", "Codex")

        # Another device cannot redeem A's request even if it knows the code,
        # and cannot redeem it with its own claim code either.
        wrong_device_known = self.api(
            "POST", "/grants/exchange",
            payload={"request_id": req_a["request_id"], "claim_code": req_a["claim_code"]},
            bearer=token_b,
        )
        self.assertEqual(wrong_device_known.status, 403)
        self.assertEqual(wrong_device_known.json()["code"], "grant_device_mismatch")
        wrong_device_own = self.api(
            "POST", "/grants/exchange",
            payload={"request_id": req_a["request_id"], "claim_code": req_other_device["claim_code"]},
            bearer=token_b,
        )
        self.assertEqual(wrong_device_own.status, 401)
        self.assertEqual(wrong_device_own.json()["code"], "invalid_claim_code")

        # Same device, same display label, different app instance: B's claim
        # code cannot redeem A's request.  Possession of the dedicated claim
        # code, not the label, is required.
        wrong_instance = self.api(
            "POST", "/grants/exchange",
            payload={"request_id": req_a["request_id"], "claim_code": req_b["claim_code"]},
            bearer=token_a,
        )
        self.assertEqual(wrong_instance.status, 401)
        self.assertEqual(wrong_instance.json()["code"], "invalid_claim_code")
        # The previous call was still pending; no grant was issued.
        pending = self.grants.exchange_grant(req_a["request_id"], req_a["claim_code"], token_a)
        self.assertEqual(pending.status, 202)
        self.assertEqual(self.raw_state()["grants"], {})

        self.approve_request(req_a, item_ids=("p1",))
        self.approve_request(req_b, item_ids=("p3",))
        exchanged_a = self.grants.exchange_grant(req_a["request_id"], req_a["claim_code"], token_a)
        exchanged_b = self.grants.exchange_grant(req_b["request_id"], req_b["claim_code"], token_a)
        self.assertEqual(exchanged_a.status, 200)
        self.assertEqual(exchanged_b.status, 200)
        ctx_a = self.grants.authenticate_app_token(exchanged_a.body["app_token"])
        ctx_b = self.grants.authenticate_app_token(exchanged_b.body["app_token"])
        self.assertEqual((ctx_a.device_id, ctx_a.app_instance_id, ctx_a.allowed_item_ids), (device_a.device_id, "inst-codex-a", ("p1",)))
        self.assertEqual((ctx_b.device_id, ctx_b.app_instance_id, ctx_b.allowed_item_ids), (device_a.device_id, "inst-codex-b", ("p3",)))
        self.assertNotEqual(ctx_a.grant_id, ctx_b.grant_id)
        self.assertEqual(len(self.store.read().grants), 2)

    def test_one_time_exchange_consumes_request_and_survives_restart(self):
        device, token = self.register_device("公司电脑")
        request = self.create_grant_request(token)
        before_pending = (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes())
        pending = self.grants.exchange_grant(request["request_id"], request["claim_code"], token)
        self.assertEqual(pending.status, 202)
        self.assertEqual((self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes()), before_pending)
        self.approve_request(request)
        issued = self.grants.exchange_grant(request["request_id"], request["claim_code"], token)
        self.assertEqual(issued.status, 200)
        self.assertEqual(set(issued.body), {"grant_id", "app_token", "expires_at"})
        self.assertTrue(issued.body["app_token"].startswith("mmcp_app_"))
        self.assertNotIn(issued.body["app_token"], self.stored_text())
        self.assertNotIn(request["claim_code"], self.stored_text())
        stored_grant = self.store.read().grants[issued.body["grant_id"]]
        self.assertEqual(stored_grant["device_id"], device.device_id)
        self.assertEqual(stored_grant["capabilities"], ("bootstrap.read",))
        self.assertEqual(stored_grant["allowed_item_ids"], ("p1",))
        self.assertEqual(stored_grant["token_digest"][:14], "hmac-sha256-v1")

        for _ in range(2):
            with self.assertRaises(GrantFailure) as replay:
                self.grants.exchange_grant(request["request_id"], request["claim_code"], token)
            self.assertEqual((replay.exception.status, replay.exception.code), (410, "grant_consumed"))
        restarted = GrantsService(
            self.make_store(),
            grants_key=GRANTS_KEY,
            owner_authorizer=self.authorizer,
            clock=self.clock,
            manifest_provider=self.manifest,
        )
        with self.assertRaises(GrantFailure) as replay_after_restart:
            restarted.exchange_grant(request["request_id"], request["claim_code"], token)
        self.assertEqual((replay_after_restart.exception.status, replay_after_restart.exception.code), (410, "grant_consumed"))
        self.assertEqual(restarted.authenticate_app_token(issued.body["app_token"]).grant_id, issued.body["grant_id"])
        self.assertEqual(len(self.store.read().grants), 1)

    def test_cancel_grant_pending_approved_consumed_and_wrong_device(self):
        _device, token = self.register_device("公司电脑")
        pending = self.create_grant_request(token, "inst-pending", "Codex")
        _other, other_token = self.register_device("另一台")
        with self.assertRaises(GrantFailure) as wrong_code:
            self.grants.cancel_grant(pending["request_id"], "pgc_wrong-claim-code-000000000000", token)
        self.assertEqual((wrong_code.exception.status, wrong_code.exception.code), (401, "invalid_claim_code"))
        with self.assertRaises(GrantFailure) as wrong_device:
            self.grants.cancel_grant(pending["request_id"], pending["claim_code"], other_token)
        self.assertEqual((wrong_device.exception.status, wrong_device.exception.code), (403, "grant_device_mismatch"))
        cancelled = self.grants.cancel_grant(pending["request_id"], pending["claim_code"], token)
        self.assertEqual(cancelled.status, 204)
        before_repeat = (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes())
        again = self.grants.cancel_grant(pending["request_id"], pending["claim_code"], token)
        self.assertEqual(again.status, 204)
        self.assertEqual((self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes()), before_repeat)
        with self.assertRaises(GrantFailure) as exchange_cancelled:
            self.grants.exchange_grant(pending["request_id"], pending["claim_code"], token)
        self.assertEqual((exchange_cancelled.exception.status, exchange_cancelled.exception.code), (410, "grant_cancelled"))

        approved = self.create_grant_request(token, "inst-approved", "Codex")
        self.approve_request(approved)
        cancelled = self.grants.cancel_grant(approved["request_id"], approved["claim_code"], token)
        self.assertEqual(cancelled.status, 204)
        with self.assertRaises(GrantFailure) as approved_cancelled:
            self.grants.exchange_grant(approved["request_id"], approved["claim_code"], token)
        self.assertEqual((approved_cancelled.exception.status, approved_cancelled.exception.code), (410, "grant_cancelled"))

        consumed = self.create_grant_request(token, "inst-consumed", "Codex")
        self.approve_request(consumed)
        self.grants.exchange_grant(consumed["request_id"], consumed["claim_code"], token)
        with self.assertRaises(GrantFailure) as consumed_cancel:
            self.grants.cancel_grant(consumed["request_id"], consumed["claim_code"], token)
        self.assertEqual((consumed_cancel.exception.status, consumed_cancel.exception.code), (410, "grant_consumed"))

    def test_device_and_application_tokens_are_purpose_separated(self):
        _device, token = self.register_device("公司电脑")
        request, issued = self.issue_app_token(token)
        app_token = issued["app_token"]
        with self.assertRaises(AuthenticationError):
            self.store.authenticate_device(app_token)
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(token)
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(request["claim_code"])
        with self.assertRaises(GrantFailure) as app_as_device:
            self.grants.create_grant(app_token, "inst-other", "Other", "bootstrap.read")
        self.assertEqual((app_as_device.exception.status, app_as_device.exception.code), (401, "invalid_device_token"))
        with self.assertRaises(GrantFailure) as app_as_claim:
            self.grants.exchange_grant(request["request_id"], app_token, token)
        self.assertEqual((app_as_claim.exception.status, app_as_claim.exception.code), (401, "invalid_claim_code"))

    def test_new_request_supersedes_only_the_same_apps_unfinished_request(self):
        _device, token = self.register_device("公司电脑")
        old_a = self.create_grant_request(token, "inst-a", "Codex")
        pending_b = self.create_grant_request(token, "inst-b", "Claude Code")
        new_a = self.create_grant_request(token, "inst-a", "Codex")
        raw = self.raw_state()["requests"]
        self.assertEqual(raw[old_a["request_id"]]["status"], "cancelled")
        self.assertEqual(raw[old_a["request_id"]]["cancel_reason"], "superseded")
        self.assertEqual(raw[pending_b["request_id"]]["status"], "pending")
        self.assertEqual(raw[new_a["request_id"]]["status"], "pending")
        with self.assertRaises(GrantFailure) as old_exchange:
            self.grants.exchange_grant(old_a["request_id"], old_a["claim_code"], token)
        self.assertEqual((old_exchange.exception.status, old_exchange.exception.code), (410, "grant_cancelled"))
        self.approve_request(new_a, item_ids=("p1",))
        issued = self.grants.exchange_grant(new_a["request_id"], new_a["claim_code"], token)
        self.assertEqual(issued.status, 200)
        self.assertEqual(len(self.grants.owner_pending(self.owner)), 1)
        self.assertEqual(self.grants.owner_pending(self.owner)[0].request_id, pending_b["request_id"])

    def test_approved_request_cannot_be_denied_before_exchange(self):
        _device, token = self.register_device("公司电脑")
        request = self.create_grant_request(token)
        self.approve_request(request, item_ids=("p1",))
        with self.assertRaises(GrantFailure) as conflict:
            self.grants.owner_decide(self.owner, request["request_id"], "deny")
        self.assertEqual((conflict.exception.status, conflict.exception.code), (409, "state_conflict"))
        issued = self.grants.exchange_grant(request["request_id"], request["claim_code"], token)
        self.assertEqual(issued.status, 200)
        with self.assertRaises(GrantFailure) as consumed:
            self.grants.owner_decide(self.owner, request["request_id"], "deny")
        self.assertEqual((consumed.exception.status, consumed.exception.code), (410, "grant_consumed"))

    def test_two_concurrent_exchanges_issue_at_most_one_application_token(self):
        _device, token = self.register_device("公司电脑")
        request = self.create_grant_request(token)
        self.approve_request(request)
        barrier = threading.Barrier(2)
        outcomes = []
        lock = threading.Lock()

        def worker():
            barrier.wait(timeout=5)
            try:
                operation = self.grants.exchange_grant(request["request_id"], request["claim_code"], token)
                item = {"status": operation.status, "body": operation.body}
            except GrantFailure as failure:
                item = {"status": failure.status, "code": failure.code}
            with lock:
                outcomes.append(item)

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(sum(item["status"] == 200 for item in outcomes), 1)
        failed = [item for item in outcomes if item["status"] != 200]
        self.assertEqual([(item["status"], item["code"]) for item in failed], [(410, "grant_consumed")])
        self.assertEqual(len(self.store.read().grants), 1)


class OwnerPreviewDecisionTests(AuthTestBase):
    def test_owner_authorization_defaults_deny_and_readonly_or_locked_sessions_cannot_mutate(self):
        _device, token = self.register_device("公司电脑")
        request = self.create_grant_request(token)
        preview = self.grants.owner_preview(self.owner, request["request_id"], item_ids=["p1"])
        no_authorizer = GrantsService(
            self.store,
            grants_key=GRANTS_KEY,
            clock=self.clock,
            manifest_provider=self.manifest,
        )
        for call in (
            lambda: no_authorizer.owner_pending(self.owner),
            lambda: no_authorizer.owner_preview(self.owner, request["request_id"], item_ids=["p1"]),
            lambda: no_authorizer.owner_decide(self.owner, request["request_id"], "deny"),
            lambda: no_authorizer.owner_revoke(self.owner, "grant", "grt_missing", epoch=1, request_id="op-test-001"),
            lambda: no_authorizer.owner_events(self.owner),
        ):
            with self.assertRaises(OwnerAuthorizationError):
                call()
        no_owner_service = type(self.owner_service)(
            self.store, self.pairing, self.grants, authorizer=None, clock=self.clock
        )
        with self.assertRaises(OwnerAuthorizationError):
            no_owner_service.list_devices(self.owner)
        with self.assertRaises(OwnerAuthorizationError):
            self.owner_service.list_devices(object())

        read_only = OwnerSession("read-only-console", local=True, writable=False, project_locked=False)
        self.assertEqual(len(self.grants.owner_pending(read_only)), 1)
        self.assertEqual(
            self.grants.owner_preview(read_only, request["request_id"], item_ids=["p1"]).preview_version,
            preview.preview_version,
        )
        with self.assertRaises(OwnerAuthorizationError):
            self.grants.owner_decide(
                read_only,
                request["request_id"],
                "approve",
                item_ids=["p1"],
                manifest_version=preview.manifest_version,
                preview_version=preview.preview_version,
                duration_hours=24,
            )
        with self.assertRaises(OwnerAuthorizationError):
            self.owner_service.revoke(read_only, "grant", "grt_missing", epoch=1, request_id="op-ro-001")
        self.assertEqual(self.raw_state()["requests"][request["request_id"]]["status"], "pending")

        for locked in (
            OwnerSession("locked", local=True, writable=True, project_locked=True),
            OwnerSession("remote", local=False, writable=True, project_locked=False),
        ):
            with self.assertRaises(OwnerAuthorizationError):
                self.owner_service.list_devices(locked)
            with self.assertRaises(OwnerAuthorizationError):
                self.grants.owner_pending(locked)

    def test_preview_validation_and_unavailable_manifest_reject_approval(self):
        _device, token = self.register_device("公司电脑")
        request = self.create_grant_request(token)
        request_id = request["request_id"]
        all_items = self.grants.owner_preview(self.owner, request_id)
        self.assertEqual([entry.item_id for entry in all_items.available_items], ["p1", "p2", "p3"])
        self.assertEqual([entry.item_id for entry in all_items.items], ["p1", "p2", "p3"])
        self.assertRegex(all_items.preview_version, PREVIEW_VERSION_RE)
        self.assertEqual(all_items.target_id, self.store.read().target.target_id)
        self.assertEqual(all_items.binding_version, 1)
        self.assertEqual(all_items.duration_hours, 24)
        self.assertEqual(all_items.expires_at, T0 + timedelta(hours=24))

        one = self.grants.owner_preview(self.owner, request_id, item_ids=["p2"], duration_hours=1)
        self.assertEqual([entry.item_id for entry in one.items], ["p2"])
        self.assertNotEqual(one.preview_version, all_items.preview_version)
        self.assertEqual(one.expires_at, T0 + timedelta(hours=1))
        for duration in (0, 2, True, "24", None):
            with self.subTest(duration=duration):
                with self.assertRaises(GrantFailure) as invalid_duration:
                    self.grants.owner_preview(self.owner, request_id, item_ids=["p1"], duration_hours=duration)
                self.assertEqual((invalid_duration.exception.status, invalid_duration.exception.code), (400, "invalid_duration"))
        for bad_items in ([], ["p1", "p1"], ["unknown"], "p1", ["p1", 3]):
            with self.subTest(bad_items=bad_items):
                with self.assertRaises(GrantFailure) as invalid_selection:
                    self.grants.owner_preview(self.owner, request_id, item_ids=bad_items)
                self.assertEqual((invalid_selection.exception.status, invalid_selection.exception.code), (400, "invalid_selection"))

        base_approve = dict(
            item_ids=["p1"],
            manifest_version=all_items.manifest_version,
            preview_version=one.preview_version,
            duration_hours=24,
        )
        for overrides in (
            {"item_ids": []},
            {"item_ids": None},
            {"manifest_version": None},
            {"preview_version": None},
            {"preview_version": "not-a-preview"},
            {"duration_hours": 2},
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(GrantFailure) as invalid:
                    self.grants.owner_decide(self.owner, request_id, "approve", **{**base_approve, **overrides})
                self.assertEqual(invalid.exception.status, 400)

        self.manifest.available = False
        with self.assertRaises(GrantFailure) as preview_unavailable:
            self.grants.owner_preview(self.owner, request_id, item_ids=["p1"])
        self.assertEqual((preview_unavailable.exception.status, preview_unavailable.exception.code), (503, "manifest_unavailable"))
        with self.assertRaises(GrantFailure) as approve_unavailable:
            self.grants.owner_decide(
                self.owner,
                request_id,
                "approve",
                item_ids=["p1"],
                manifest_version=one.manifest_version,
                preview_version=one.preview_version,
                duration_hours=24,
            )
        self.assertEqual((approve_unavailable.exception.status, approve_unavailable.exception.code), (503, "manifest_unavailable"))
        self.assertEqual(self.store.read().grants, {})
        self.assertEqual(self.raw_state()["requests"][request_id]["status"], "pending")

        self.manifest.available = True
        self.manifest.error = RuntimeError("synthetic backend failure /private/manifest-path")
        with self.assertRaises(GrantFailure) as raised:
            self.grants.owner_preview(self.owner, request_id, item_ids=["p1"])
        self.assertEqual((raised.exception.status, raised.exception.code), (503, "manifest_unavailable"))
        self.assertNotIn("private", str(raised.exception))
        self.assertNotIn("manifest-path", str(raised.exception))
        # Denying a request needs no manifest and keeps existing grants intact.
        calls_before_deny = self.manifest.calls
        denied = self.grants.owner_decide(self.owner, request_id, "deny")
        self.assertEqual(denied.status, "denied")
        self.assertEqual(self.manifest.calls, calls_before_deny)

    def test_preview_version_tracks_manifest_version_text_and_selection(self):
        _device, token = self.register_device("公司电脑")
        request = self.create_grant_request(token)
        request_id = request["request_id"]
        preview_v1 = self.grants.owner_preview(self.owner, request_id, item_ids=["p1"])
        self.manifest.version = "v2"
        with self.assertRaises(GrantFailure) as stale_version:
            self.grants.owner_decide(
                self.owner,
                request_id,
                "approve",
                item_ids=["p1"],
                manifest_version=preview_v1.manifest_version,
                preview_version=preview_v1.preview_version,
                duration_hours=24,
            )
        self.assertEqual((stale_version.exception.status, stale_version.exception.code), (409, "preview_stale"))
        self.assertEqual(self.raw_state()["requests"][request_id]["status"], "pending")
        self.assertEqual(self.store.read().grants, {})

        preview_v2 = self.grants.owner_preview(self.owner, request_id, item_ids=["p1"])
        self.assertNotEqual(preview_v1.preview_version, preview_v2.preview_version)
        # Same manifest version string, but an entry changed: still stale.
        original_entry = self.manifest.entries[0]
        self.manifest.entries[0] = type(original_entry)("p1", "reply.language", "改为优先使用英文。", "rev-p1-2")
        preview_changed = self.grants.owner_preview(self.owner, request_id, item_ids=["p1"])
        self.assertNotEqual(preview_v2.preview_version, preview_changed.preview_version)
        with self.assertRaises(GrantFailure) as stale_text:
            self.grants.owner_decide(
                self.owner,
                request_id,
                "approve",
                item_ids=["p1"],
                manifest_version=preview_v2.manifest_version,
                preview_version=preview_v2.preview_version,
                duration_hours=24,
            )
        self.assertEqual((stale_text.exception.status, stale_text.exception.code), (409, "preview_stale"))
        different_selection = self.grants.owner_preview(self.owner, request_id, item_ids=["p1", "p2"])
        self.assertNotEqual(preview_changed.preview_version, different_selection.preview_version)
        with self.assertRaises(GrantFailure) as wrong_selection:
            self.grants.owner_decide(
                self.owner,
                request_id,
                "approve",
                item_ids=["p1", "p2"],
                manifest_version=preview_changed.manifest_version,
                preview_version=preview_changed.preview_version,
                duration_hours=24,
            )
        self.assertEqual((wrong_selection.exception.status, wrong_selection.exception.code), (409, "preview_stale"))
        with self.assertRaises(GrantFailure) as stale_epoch:
            self.grants.owner_decide(
                self.owner,
                request_id,
                "approve",
                item_ids=["p1"],
                manifest_version=preview_changed.manifest_version,
                preview_version=preview_changed.preview_version,
                duration_hours=24,
                expected_epoch=preview_changed.epoch + 50,
            )
        self.assertEqual((stale_epoch.exception.status, stale_epoch.exception.code), (409, "state_conflict"))
        self.assertEqual(self.store.read().grants, {})
        approved = self.grants.owner_decide(
            self.owner,
            request_id,
            "approve",
            item_ids=["p1"],
            manifest_version=preview_changed.manifest_version,
            preview_version=preview_changed.preview_version,
            duration_hours=24,
            expected_epoch=preview_changed.epoch,
        )
        self.assertEqual(approved.status, "approved")
        self.assertEqual(approved.manifest_version, "v2")
        self.assertEqual(approved.allowed_item_ids, ("p1",))
        issued = self.grants.exchange_grant(request_id, request["claim_code"], token)
        self.assertEqual(issued.status, 200)
        self.assertEqual(self.grants.authenticate_app_token(issued.body["app_token"]).manifest_version, "v2")

    def test_approval_starts_grant_expiry_and_caps_at_device_expiry(self):
        _device, token = self.register_device("公司电脑")
        request = self.create_grant_request(token, "inst-24h", "Codex")
        preview = self.grants.owner_preview(self.owner, request["request_id"], item_ids=["p1"], duration_hours=24)
        self.assertEqual(preview.expires_at, T0 + timedelta(hours=24))
        self.clock.advance(seconds=600)
        approved = self.grants.owner_decide(
            self.owner,
            request["request_id"],
            "approve",
            item_ids=["p1"],
            manifest_version=preview.manifest_version,
            preview_version=preview.preview_version,
            duration_hours=24,
            expected_epoch=preview.epoch,
        )
        approval_time = self.clock.value
        self.assertEqual(approved.grant_expires_at, approval_time + timedelta(hours=24))
        issued = self.grants.exchange_grant(request["request_id"], request["claim_code"], token)
        self.assertEqual(parse_time(issued.body["expires_at"]), approval_time + timedelta(hours=24))
        self.clock.value = approval_time + timedelta(hours=24) - timedelta(seconds=1)
        self.assertEqual(self.grants.authenticate_app_token(issued.body["app_token"]).grant_id, issued.body["grant_id"])
        self.clock.value = approval_time + timedelta(hours=24)
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(issued.body["app_token"])

        # 1 hour is allowed and also starts at approval time.
        second = self.create_grant_request(token, "inst-1h", "Codex")
        preview2 = self.grants.owner_preview(self.owner, second["request_id"], item_ids=["p1"], duration_hours=1)
        self.clock.advance(seconds=30)
        approved2 = self.grants.owner_decide(
            self.owner,
            second["request_id"],
            "approve",
            item_ids=["p1"],
            manifest_version=preview2.manifest_version,
            preview_version=preview2.preview_version,
            duration_hours=1,
        )
        self.assertEqual(approved2.grant_expires_at, self.clock.value + timedelta(hours=1))
        issued2 = self.grants.exchange_grant(second["request_id"], second["claim_code"], token)
        self.assertEqual(self.grants.authenticate_app_token(issued2.body["app_token"]).grant_id, issued2.body["grant_id"])

    def test_grant_expiry_never_exceeds_parent_device_deadline(self):
        self.clock.value = T0
        # Device expires ten minutes from now.
        device, token = self.register_device("短期设备", redeemed_at=T0 - timedelta(days=30) + timedelta(minutes=10))
        self.assertEqual(device.expires_at, T0 + timedelta(minutes=10))
        request = self.create_grant_request(token, "inst-short", "Codex")
        second = self.create_grant_request(token, "inst-short-2", "Codex")
        preview = self.grants.owner_preview(self.owner, request["request_id"], item_ids=["p1"], duration_hours=24)
        self.assertEqual(preview.expires_at, device.expires_at)
        self.assertEqual(preview.device_expires_at, device.expires_at)
        approved = self.grants.owner_decide(
            self.owner,
            request["request_id"],
            "approve",
            item_ids=["p1"],
            manifest_version=preview.manifest_version,
            preview_version=preview.preview_version,
            duration_hours=24,
        )
        self.assertEqual(approved.grant_expires_at, device.expires_at)
        issued = self.grants.exchange_grant(request["request_id"], request["claim_code"], token)
        self.assertEqual(parse_time(issued.body["expires_at"]), device.expires_at)
        self.clock.value = device.expires_at - timedelta(seconds=1)
        self.assertEqual(self.grants.authenticate_app_token(issued.body["app_token"]).grant_id, issued.body["grant_id"])
        self.clock.value = device.expires_at
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(issued.body["app_token"])
        # A new approval at the exact device deadline is rejected and creates nothing.
        self.clock.value = device.expires_at - timedelta(seconds=1)
        preview2 = self.grants.owner_preview(self.owner, second["request_id"], item_ids=["p1"], duration_hours=1)
        self.clock.value = device.expires_at
        with self.assertRaises(GrantFailure) as expired_approval:
            self.grants.owner_decide(
                self.owner,
                second["request_id"],
                "approve",
                item_ids=["p1"],
                manifest_version=preview2.manifest_version,
                preview_version=preview2.preview_version,
                duration_hours=1,
            )
        self.assertEqual(expired_approval.exception.status, 410)
        self.assertEqual(len(self.store.read().grants), 1)

    def test_denial_preserves_old_grant_and_approval_atomically_replaces(self):
        device, token = self.register_device("公司电脑")
        _req1, issued1 = self.issue_app_token(token, "inst-a", "Codex")
        first_token = issued1["app_token"]
        first_grant_id = issued1["grant_id"]
        renewal = self.create_grant_request(token, "inst-a", "Codex")
        denied = self.grants.owner_decide(
            self.owner,
            renewal["request_id"],
            "deny",
            expected_epoch=self.raw_state()["requests"][renewal["request_id"]]["updated_epoch"],
        )
        self.assertEqual(denied.status, "denied")
        after_deny = self.store.state_path.read_bytes()
        repeated = self.grants.owner_decide(self.owner, renewal["request_id"], "deny")
        self.assertEqual(repeated.status, "denied")
        self.assertEqual(self.store.state_path.read_bytes(), after_deny)
        self.assertEqual(self.grants.authenticate_app_token(first_token).grant_id, first_grant_id)
        self.assertIsNone(self.store.read().grants[first_grant_id]["revoked_at"])
        with self.assertRaises(GrantFailure) as cannot_approve_denied:
            self.grants.owner_decide(
                self.owner,
                renewal["request_id"],
                "approve",
                item_ids=["p1"],
                manifest_version="v1",
                preview_version="pv1_" + "0" * 64,
                duration_hours=24,
            )
        self.assertEqual((cannot_approve_denied.exception.status, cannot_approve_denied.exception.code), (403, "grant_denied"))
        self.assertEqual(self.grants.authenticate_app_token(first_token).grant_id, first_grant_id)

        replacement = self.create_grant_request(token, "inst-a", "Codex New Label")
        preview = self.grants.owner_preview(self.owner, replacement["request_id"], item_ids=["p1", "p2"], duration_hours=24)
        with self.assertRaises(GrantFailure) as stale_epoch:
            self.grants.owner_decide(
                self.owner,
                replacement["request_id"],
                "approve",
                item_ids=["p1", "p2"],
                manifest_version=preview.manifest_version,
                preview_version=preview.preview_version,
                duration_hours=24,
                expected_epoch=preview.epoch + 10,
            )
        self.assertEqual((stale_epoch.exception.status, stale_epoch.exception.code), (409, "state_conflict"))
        self.assertEqual(self.grants.authenticate_app_token(first_token).grant_id, first_grant_id)
        approved = self.grants.owner_decide(
            self.owner,
            replacement["request_id"],
            "approve",
            item_ids=["p1", "p2"],
            manifest_version=preview.manifest_version,
            preview_version=preview.preview_version,
            duration_hours=24,
            expected_epoch=preview.epoch,
        )
        self.assertEqual(approved.status, "approved")
        # Approval atomically revokes the previous authorization for this app.
        old_grant = self.store.read().grants[first_grant_id]
        self.assertIsNotNone(old_grant["revoked_at"])
        self.assertEqual(old_grant["revoked_reason"], "replaced")
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(first_token)
        issued2 = self.grants.exchange_grant(replacement["request_id"], replacement["claim_code"], token)
        self.assertEqual(issued2.status, 200)
        self.assertNotEqual(issued2.body["grant_id"], first_grant_id)
        ctx2 = self.grants.authenticate_app_token(issued2.body["app_token"])
        self.assertEqual(ctx2.app_label, "Codex New Label")
        self.assertEqual(ctx2.allowed_item_ids, ("p1", "p2"))
        self.assertNotEqual(ctx2.grant_id, first_grant_id)
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(first_token)
        self.assertEqual(len(self.store.read().grants), 2)
        self.assertEqual(self.grants.count_active_grants(self.store.read(), device.device_id, self.clock.value), 1)
        with self.assertRaises(GrantFailure) as second_decision:
            self.grants.owner_decide(self.owner, replacement["request_id"], "deny")
        self.assertEqual((second_decision.exception.status, second_decision.exception.code), (410, "grant_consumed"))

    def test_owner_preview_active_omits_invalid_items_and_text(self):
        _device, token = self.register_device("公司电脑")
        _request, issued = self.issue_app_token(token, "inst-a", "Codex", item_ids=("p1",))
        grant_id = issued["grant_id"]
        active = self.owner_service.preview_grant_state(self.owner, grant_id)
        self.assertEqual(active["status"], "active")
        self.assertEqual([item["item_id"] for item in active["items"]], ["p1"])
        self.assertEqual(active["items"][0]["text"], "优先使用简体中文。")
        self.assertNotIn("先给结论", json.dumps(active, ensure_ascii=False))
        with self.assertRaises(GrantFailure) as stale:
            self.owner_service.preview_grant_state(self.owner, grant_id, expected_epoch=active["epoch"] + 1)
        self.assertEqual((stale.exception.status, stale.exception.code), (409, "state_conflict"))

        self.manifest.version = "v2"
        review = self.owner_service.preview_grant_state(self.owner, grant_id)
        self.assertEqual(review["status"], "review_required")
        self.assertEqual(review["items"], [])
        self.assertIn("manifest_changed", review["reasons"])
        self.assertNotIn("优先使用简体中文", json.dumps(review, ensure_ascii=False))
        self.manifest.version = "v1"

        epoch = self.store.read().epoch
        self.owner_service.revoke(self.owner, "grant", grant_id, epoch=epoch, request_id="op-preview-revoke-1")
        revoked = self.owner_service.preview_grant_state(self.owner, grant_id)
        self.assertEqual(revoked["status"], "invalid")
        self.assertIn("revoked", revoked["reasons"])
        self.assertEqual(revoked["items"], [])
        self.assertNotIn("优先使用简体中文", json.dumps(revoked, ensure_ascii=False))

        _second, token2 = self.register_device("第二台", redeemed_at=None)
        _request2, issued2 = self.issue_app_token(token2, "inst-b", "Claude Code", item_ids=("p2",), hours=1)
        self.clock.advance(seconds=3600)
        expired = self.owner_service.preview_grant_state(self.owner, issued2["grant_id"])
        self.assertEqual(expired["status"], "invalid")
        self.assertIn("expired", expired["reasons"])
        self.assertEqual(expired["items"], [])

    def test_target_unavailable_blocks_new_requests_and_approval(self):
        _device, token = self.register_device("公司电脑")
        request = self.create_grant_request(token, "inst-a", "Codex")
        preview = self.grants.owner_preview(self.owner, request["request_id"], item_ids=["p1"])
        self.provider.error = RuntimeError("synthetic target offline path=/secret")
        with self.assertRaises(GrantFailure) as approve_unavailable:
            self.grants.owner_decide(
                self.owner,
                request["request_id"],
                "approve",
                item_ids=["p1"],
                manifest_version=preview.manifest_version,
                preview_version=preview.preview_version,
                duration_hours=24,
                expected_epoch=preview.epoch,
            )
        self.assertEqual((approve_unavailable.exception.status, approve_unavailable.exception.code), (503, "target_unavailable"))
        self.assertEqual(self.raw_state()["requests"][request["request_id"]]["status"], "pending")
        self.assertEqual(self.store.read().grants, {})
        with self.assertRaises(GrantFailure) as preview_unavailable:
            self.grants.owner_preview(self.owner, request["request_id"], item_ids=["p1"])
        self.assertEqual((preview_unavailable.exception.status, preview_unavailable.exception.code), (503, "target_unavailable"))
        with self.assertRaises(GrantFailure) as create_unavailable:
            self.grants.create_grant(token, "inst-new", "Codex", "bootstrap.read")
        self.assertEqual((create_unavailable.exception.status, create_unavailable.exception.code), (503, "target_unavailable"))
        self.assertNotIn("secret", str(create_unavailable.exception))
        self.provider.error = None
        approved = self.grants.owner_decide(
            self.owner,
            request["request_id"],
            "approve",
            item_ids=["p1"],
            manifest_version=preview.manifest_version,
            preview_version=preview.preview_version,
            duration_hours=24,
            expected_epoch=preview.epoch,
        )
        self.assertEqual(approved.status, "approved")
        self.provider.error = RuntimeError("synthetic target offline")
        with self.assertRaises(GrantFailure) as exchange_unavailable:
            self.grants.exchange_grant(request["request_id"], request["claim_code"], token)
        self.assertEqual((exchange_unavailable.exception.status, exchange_unavailable.exception.code), (503, "target_unavailable"))
        self.assertEqual(self.store.read().grants, {})

    def test_blocked_target_check_does_not_hold_authorization_write_lock(self):
        device, token = self.register_device("阻塞核验")
        request = self.create_grant_request(token, "inst-a", "Codex")
        preview = self.grants.owner_preview(self.owner, request["request_id"], item_ids=["p1"])
        entered = threading.Event()
        release = threading.Event()
        armed = {"value": False}
        identity = self.provider.identity

        def blocking_provider():
            self.provider.calls += 1
            if armed["value"]:
                entered.set()
                if not release.wait(5):
                    raise AssertionError("paused target verification timed out")
            return identity

        self.store._target_provider = blocking_provider
        armed["value"] = True
        holder = {}

        def approve():
            try:
                self.grants.owner_decide(
                    self.owner,
                    request["request_id"],
                    "approve",
                    item_ids=["p1"],
                    manifest_version=preview.manifest_version,
                    preview_version=preview.preview_version,
                    duration_hours=24,
                    expected_epoch=preview.epoch,
                )
            except BaseException as error:  # pragma: no cover - asserted below
                holder["error"] = error

        worker = threading.Thread(target=approve)
        worker.start()
        self.assertTrue(entered.wait(5))
        started = time.monotonic()
        revoked = self.owner_service.revoke(
            self.owner,
            "device",
            device.device_id,
            epoch=self.store.read().epoch,
            request_id="op-fix01-revoke-during-target-query",
        )
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.5)
        self.assertEqual(revoked["invalidated_request_count"], 1)
        release.set()
        worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertIn("error", holder)
        record = self.store.read().requests[request["request_id"]]
        self.assertEqual(record["status"], "expired")
        self.assertEqual(record["cancel_reason"], "device_revoked")
        self.assertEqual(self.store.read().grants, {})


class RevocationAndRecoveryTests(AuthTestBase):
    def restore_paired_snapshot(self, state_bytes, anchor_bytes):
        self.store.state_path.write_bytes(state_bytes)
        self.store.anchor_path.write_bytes(anchor_bytes)
        os.chmod(self.store.state_path, 0o600)
        os.chmod(self.store.anchor_path, 0o600)

    def test_paired_snapshot_restore_after_app_revocation_fails_closed(self):
        device, token = self.register_device("应用撤销回滚")
        _request, issued = self.issue_app_token(token, "inst-a", "Codex", item_ids=("p1",))
        old_state = self.store.state_path.read_bytes()
        old_anchor = self.store.anchor_path.read_bytes()
        self.owner_service.revoke(
            self.owner,
            "grant",
            issued["grant_id"],
            epoch=self.store.read().epoch,
            request_id="op-fix01-app-revoke-snapshot",
        )
        self.restore_paired_snapshot(old_state, old_anchor)
        self.assertIsNotNone(device.device_id)
        with self.assertRaises(StateRollbackDetected):
            self.store.read()
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(issued["app_token"])

    def test_paired_snapshot_restore_after_device_revocation_fails_closed(self):
        device, token = self.register_device("设备撤销回滚")
        _request, issued = self.issue_app_token(token, "inst-a", "Codex", item_ids=("p1",))
        old_state = self.store.state_path.read_bytes()
        old_anchor = self.store.anchor_path.read_bytes()
        self.owner_service.revoke(
            self.owner,
            "device",
            device.device_id,
            epoch=self.store.read().epoch,
            request_id="op-fix01-device-revoke-snapshot",
        )
        self.restore_paired_snapshot(old_state, old_anchor)
        with self.assertRaises(StateRollbackDetected):
            self.store.read()
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(issued["app_token"])
        with self.assertRaises(StateRollbackDetected):
            self.store.authenticate_device(token)

    def test_paired_snapshot_restore_does_not_revive_pending_request(self):
        _device, token = self.register_device("待审批回滚")
        pending = self.create_grant_request(token, "inst-pending", "Claude Code")
        old_state = self.store.state_path.read_bytes()
        old_anchor = self.store.anchor_path.read_bytes()
        cancelled = self.grants.cancel_grant(
            pending["request_id"],
            pending["claim_code"],
            token,
        )
        self.assertEqual(cancelled.status, 204)
        self.restore_paired_snapshot(old_state, old_anchor)
        with self.assertRaises(StateRollbackDetected):
            self.store.read()
        with self.assertRaises(GrantFailure) as failed:
            self.grants.exchange_grant(
                pending["request_id"],
                pending["claim_code"],
                token,
            )
        self.assertEqual(failed.exception.status, 401)
        self.assertEqual(self.store.state_path.read_bytes(), old_state)

    def test_normal_reopen_preserves_legitimate_grant(self):
        device, token = self.register_device("正常重启")
        _request, issued = self.issue_app_token(token, "inst-a", "Codex", item_ids=("p1",))
        restarted_store = StateStore(
            self.private,
            anchor_dir=self.anchor,
            clock=self.clock,
            target_provider=self.provider,
        )
        restarted = GrantsService(
            restarted_store,
            grants_key=GRANTS_KEY,
            owner_authorizer=self.authorizer,
            clock=self.clock,
            manifest_provider=self.manifest,
        )
        context = restarted.authenticate_app_token(issued["app_token"])
        self.assertEqual(context.grant_id, issued["grant_id"])
        self.assertEqual(context.device_id, device.device_id)
        self.assertEqual(context.allowed_item_ids, ("p1",))

    def test_controlled_recovery_rejects_old_app_device_and_pending_snapshot(self):
        device, token = self.register_device("恢复换代")
        _request, issued = self.issue_app_token(
            token, "inst-old-app", "Codex", item_ids=("p1",)
        )
        pending = self.create_grant_request(token, "inst-old-pending", "Claude Code")
        old_state = self.store.state_path.read_bytes()
        old_anchor = self.store.anchor_path.read_bytes()

        self.store.anchor_path.unlink()
        with self.assertRaises(StateRecoveryRequired):
            self.store.read()
        fresh = self.store.reset_for_recovery(confirm_rebind=True)
        fresh_state = self.store.state_path.read_bytes()
        fresh_anchor = self.store.anchor_path.read_bytes()

        self.restore_paired_snapshot(old_state, old_anchor)
        with self.assertRaises(StateRollbackDetected):
            self.store.read()
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(issued["app_token"])
        with self.assertRaises(StateRollbackDetected):
            self.store.authenticate_device(token)
        with self.assertRaises(GrantFailure) as denied_pending:
            self.grants.exchange_grant(
                pending["request_id"],
                pending["claim_code"],
                token,
            )
        self.assertEqual(denied_pending.exception.status, 401)

        # The new generation itself survives a normal reopen; credentials
        # belonging to the replaced installation remain invalid.
        self.restore_paired_snapshot(fresh_state, fresh_anchor)
        self.assertEqual(self.store.read().state_id, fresh.state_id)
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(issued["app_token"])
        with self.assertRaises(AuthenticationError):
            self.store.authenticate_device(token)
        self.assertIsNotNone(device.device_id)

    def test_proven_app_revocation_keeps_other_device_grant_working(self):
        device_a, token_a = self.register_device("应用撤销")
        device_b, token_b = self.register_device("另一设备")
        _request_a, issued_a = self.issue_app_token(
            token_a, "inst-a", "Codex", item_ids=("p1",)
        )
        _request_b, issued_b = self.issue_app_token(
            token_b, "inst-b", "Claude Code", item_ids=("p2",)
        )
        self.owner_service.revoke(
            self.owner,
            "grant",
            issued_a["grant_id"],
            epoch=self.store.read().epoch,
            request_id="op-fix01-app-revoke-isolated",
        )
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(issued_a["app_token"])
        other = self.grants.authenticate_app_token(issued_b["app_token"])
        self.assertEqual(other.device_id, device_b.device_id)
        self.assertEqual(other.allowed_item_ids, ("p2",))
        self.assertNotEqual(device_a.device_id, device_b.device_id)

    def test_app_and_device_revocation_counts_are_atomic_idempotent_and_isolated(self):
        device1, token1 = self.register_device("D1")
        device2, token2 = self.register_device("D2")
        _r_a, issued_a = self.issue_app_token(token1, "inst-a", "Codex", item_ids=("p1",))
        _r_b, issued_b = self.issue_app_token(token1, "inst-b", "Claude Code", item_ids=("p2",))
        _r_d2, issued_d2 = self.issue_app_token(token2, "inst-a", "Codex", item_ids=("p3",))
        renewal_a = self.create_grant_request(token1, "inst-a", "Codex")
        before_revoke = self.store.read().epoch
        revoke_app = self.owner_service.revoke(
            self.owner,
            "grant",
            issued_a["grant_id"],
            epoch=before_revoke,
            request_id="op-revoke-app-001",
        )
        self.assertEqual(revoke_app["object_type"], "grant")
        self.assertEqual(revoke_app["object_id"], issued_a["grant_id"])
        self.assertEqual(revoke_app["epoch"], before_revoke + 1)
        self.assertEqual(revoke_app["invalidated_grant_count"], 1)
        self.assertEqual(revoke_app["invalidated_request_count"], 1)
        self.assertIsNotNone(revoke_app["revoked_at"])
        self.assertEqual(self.raw_state()["requests"][renewal_a["request_id"]]["status"], "cancelled")
        self.assertEqual(self.raw_state()["requests"][renewal_a["request_id"]]["cancel_reason"], "app_revoked")
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(issued_a["app_token"])
        with self.assertRaises(GrantFailure) as cancelled_exchange:
            self.grants.exchange_grant(renewal_a["request_id"], renewal_a["claim_code"], token1)
        self.assertEqual((cancelled_exchange.exception.status, cancelled_exchange.exception.code), (410, "grant_cancelled"))
        # B on D1 and the same-named app on D2 remain usable.
        self.assertEqual(self.grants.authenticate_app_token(issued_b["app_token"]).grant_id, issued_b["grant_id"])
        self.assertEqual(self.grants.authenticate_app_token(issued_d2["app_token"]).grant_id, issued_d2["grant_id"])

        before_duplicate = (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes())
        duplicate = self.owner_service.revoke(
            self.owner,
            "grant",
            issued_a["grant_id"],
            epoch=1,
            request_id="op-revoke-app-001",
        )
        self.assertEqual(duplicate, revoke_app)
        self.assertEqual((self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes()), before_duplicate)
        current_epoch = self.store.read().epoch
        second_revoke = self.owner_service.revoke(
            self.owner,
            "grant",
            issued_a["grant_id"],
            epoch=current_epoch,
            request_id="op-revoke-app-002",
        )
        self.assertEqual(second_revoke["invalidated_grant_count"], 0)
        self.assertEqual(second_revoke["invalidated_request_count"], 0)
        with self.assertRaises(GrantFailure) as mismatched_operation:
            self.owner_service.revoke(
                self.owner,
                "grant",
                issued_b["grant_id"],
                epoch=current_epoch,
                request_id="op-revoke-app-002",
            )
        self.assertEqual((mismatched_operation.exception.status, mismatched_operation.exception.code), (409, "state_conflict"))

        pending_b = self.create_grant_request(token1, "inst-b", "Claude Code")
        current_epoch = self.store.read().epoch
        revoke_device = self.owner_service.revoke(
            self.owner,
            "device",
            device1.device_id,
            epoch=current_epoch,
            request_id="op-revoke-device-001",
        )
        self.assertEqual(revoke_device["epoch"], current_epoch + 1)
        self.assertEqual(revoke_device["invalidated_grant_count"], 1)
        self.assertEqual(revoke_device["invalidated_request_count"], 1)
        self.assertEqual(self.raw_state()["requests"][pending_b["request_id"]]["status"], "expired")
        self.assertEqual(self.raw_state()["requests"][pending_b["request_id"]]["cancel_reason"], "device_revoked")
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(issued_b["app_token"])
        with self.assertRaises(DeviceRevoked):
            self.store.authenticate_device(token1)
        self.assertEqual(self.grants.authenticate_app_token(issued_d2["app_token"]).grant_id, issued_d2["grant_id"])
        device1_after = self.store.read().devices[device1.device_id]
        self.assertEqual(device1_after.revocation_version, current_epoch + 1)
        revoked_at = device1_after.revoked_at
        before_device_duplicate = (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes())
        duplicate_device = self.owner_service.revoke(
            self.owner,
            "device",
            device1.device_id,
            epoch=1,
            request_id="op-revoke-device-001",
        )
        self.assertEqual(duplicate_device, revoke_device)
        self.assertEqual((self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes()), before_device_duplicate)
        newest_epoch = self.store.read().epoch
        repeated_device = self.owner_service.revoke(
            self.owner,
            "device",
            device1.device_id,
            epoch=newest_epoch,
            request_id="op-revoke-device-002",
        )
        self.assertEqual(repeated_device["invalidated_grant_count"], 0)
        self.assertEqual(repeated_device["invalidated_request_count"], 0)
        self.assertEqual(self.store.read().devices[device1.device_id].revoked_at, revoked_at)
        self.assertEqual(self.store.read().devices[device1.device_id].revocation_version, current_epoch + 1)

        with self.assertRaises(GrantFailure) as stale_epoch:
            self.owner_service.revoke(
                self.owner,
                "grant",
                issued_d2["grant_id"],
                epoch=1,
                request_id="op-stale-001",
            )
        self.assertEqual((stale_epoch.exception.status, stale_epoch.exception.code), (409, "state_conflict"))
        self.assertEqual(self.grants.authenticate_app_token(issued_d2["app_token"]).grant_id, issued_d2["grant_id"])

    def test_revocation_works_while_business_target_is_unavailable(self):
        device, token = self.register_device("离线撤销")
        _request, issued = self.issue_app_token(token, "inst-a", "Codex")
        calls_before = self.provider.calls
        self.provider.error = RuntimeError("synthetic business store offline")
        result = self.owner_service.revoke(
            self.owner,
            "grant",
            issued["grant_id"],
            epoch=self.store.read().epoch,
            request_id="op-offline-revoke-001",
        )
        self.assertEqual(result["invalidated_grant_count"], 1)
        self.assertEqual(self.provider.calls, calls_before)
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(issued["app_token"])
        self.assertEqual(self.store.read().devices[device.device_id].label, "离线撤销")

    def test_minimal_events_are_paginated_and_contain_no_secrets_or_statement_text(self):
        _device, token = self.register_device("公司电脑")
        request, issued = self.issue_app_token(token, "inst-a", "Codex")
        self.owner_service.revoke(
            self.owner,
            "grant",
            issued["grant_id"],
            epoch=self.store.read().epoch,
            request_id="op-events-001",
        )
        first = self.owner_service.events(self.owner, limit=2)
        self.assertEqual(len(first["events"]), 2)
        self.assertIsNotNone(first["next_cursor"])
        all_events = list(first["events"])
        cursor = first["next_cursor"]
        while cursor is not None:
            page = self.owner_service.events(self.owner, cursor=cursor, limit=2)
            all_events.extend(page["events"])
            cursor = page["next_cursor"]
        self.assertGreaterEqual(len(all_events), 4)
        self.assertEqual(len({event["event_id"] for event in all_events}), len(all_events))
        for event in all_events:
            self.assertEqual(set(event), {"event_id", "grant_id", "event", "time", "result", "latency_bucket"})
        names = [event["event"] for event in all_events]
        for expected in ("grant.requested", "grant.approved", "grant.issued", "grant.revoked"):
            self.assertIn(expected, names)
        serialized_events = json.dumps(all_events, ensure_ascii=False)
        for forbidden in (token, request["claim_code"], issued["app_token"], "优先使用简体中文", "Codex", "synthetic-owner"):
            self.assertNotIn(forbidden, serialized_events)
        for forbidden in (request["claim_code"], issued["app_token"], "优先使用简体中文", self.provider.identity.physical_id):
            self.assertNotIn(forbidden, self.stored_text())
        for bad in (0, 201, True, "2"):
            with self.assertRaises(GrantFailure) as invalid_limit:
                self.owner_service.events(self.owner, limit=bad)
            self.assertEqual((invalid_limit.exception.status, invalid_limit.exception.code), (400, "invalid_request"))
        with self.assertRaises(GrantFailure) as invalid_cursor:
            self.owner_service.events(self.owner, cursor="evt_missing")
        self.assertEqual(invalid_cursor.exception.status, 400)

    def test_target_replacement_rebind_and_half_rollback_do_not_revive_grants(self):
        device, token = self.register_device("公司电脑")
        _request, issued = self.issue_app_token(token, "inst-a", "Codex")
        self.provider.identity = TargetIdentity("sqlite", "/synthetic/private/memory.db#inode-replaced", "global")
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(issued["app_token"])
        self.provider.identity = TargetIdentity("sqlite", "/synthetic/private/memory.db#inode-101", "global")
        # The confirmed replacement is durable.  Reappearance of the old
        # physical identity cannot reactivate the pre-replacement grant.
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(issued["app_token"])
        self.store.rebind_target(self.store.read().epoch)
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(issued["app_token"])
        self.assertEqual(self.store.authenticate_device(token).device_id, device.device_id)
        self.assertEqual(self.store.read().grants, {})
        self.assertEqual(self.store.read().requests, {})

        self.manifest.binding_version = self.store.read().target.binding_version
        _request2, issued2 = self.issue_app_token(token, "inst-a", "Codex")
        saved_state = self.store.state_path.read_bytes()
        self.owner_service.revoke(
            self.owner,
            "grant",
            issued2["grant_id"],
            epoch=self.store.read().epoch,
            request_id="op-rollback-001",
        )
        self.store.state_path.write_bytes(saved_state)
        with self.assertRaises(StateRollbackDetected):
            self.store.read()
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(issued2["app_token"])
        self.store.state_path.write_bytes(b"{synthetic-corrupt")
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(issued2["app_token"])

    def test_approval_transaction_persists_first_observed_replacement(self):
        _device, token = self.register_device("公司电脑")
        request = self.create_grant_request(token)
        preview = self.grants.owner_preview(self.owner, request["request_id"], item_ids=["p1"])
        self.provider.identity = TargetIdentity(
            "sqlite",
            "/synthetic/private/memory.db#inode-replaced",
            "global",
        )
        with self.assertRaises(GrantFailure) as first:
            self.grants.owner_decide(
                self.owner,
                request["request_id"],
                "approve",
                item_ids=["p1"],
                manifest_version=preview.manifest_version,
                preview_version=preview.preview_version,
                duration_hours=24,
                expected_epoch=preview.epoch,
            )
        self.assertEqual((first.exception.status, first.exception.code), (409, "target_mismatch"))
        self.assertTrue(self.store.read().target_invalidated)

        self.provider.identity = TargetIdentity(
            "sqlite",
            "/synthetic/private/memory.db#inode-101",
            "global",
        )
        with self.assertRaises(GrantFailure) as retried:
            self.grants.owner_decide(
                self.owner,
                request["request_id"],
                "approve",
                item_ids=["p1"],
                manifest_version=preview.manifest_version,
                preview_version=preview.preview_version,
                duration_hours=24,
                expected_epoch=preview.epoch,
            )
        self.assertEqual((retried.exception.status, retried.exception.code), (409, "target_mismatch"))


if __name__ == "__main__":
    unittest.main()
