"""Synthetic tests for B1 short-code pairing and one-time redemption (T02)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from connect_continuity_helpers import FileContinuityWitness

from onemem_connect import (  # noqa: E402
    AuthenticationError,
    ConnectControl,
    ConnectRuntime,
    DeviceRevoked,
    InMemoryTransport,
    OwnerAuthorizationError,
    PairingFailure,
    PairingService,
    StateNotEnabled,
    StateStore,
    TargetIdentity,
)


UTC = timezone.utc
T0 = datetime(2026, 12, 15, 8, 0, 0, tzinfo=UTC)
KEY = bytes.fromhex("11" * 32)  # synthetic test key only
BASE = "/memory-connect/v1"
USER_CODE_RE = re.compile(r"^[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}$")
REQUEST_ID_RE = re.compile(r"^req_[A-Za-z0-9_-]{16,100}$")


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

    def __call__(self):
        if self.error is not None:
            raise self.error
        return self.identity


class OwnerContext:
    pass


def parse_time(value):
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    return datetime.fromisoformat(text).astimezone(UTC)


class PairingTestBase(unittest.TestCase):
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
        self.store.initialize()
        self.owner = OwnerContext()
        self.owner_actions = []
        self.service = self.make_service()
        self.transport = InMemoryTransport(
            ConnectControl(self.service, enabled=True),
            default_source="synthetic-source-default",
        )

    def make_store(self, clock=None):
        return StateStore(
            self.private,
            anchor_dir=self.anchor,
            clock=clock or self.clock,
            target_provider=self.provider,
            continuity_witness=self.witness,
        )

    def owner_authorizer(self, context, action):
        self.owner_actions.append(action)
        return context is self.owner

    def make_service(self, *, key=None, store=None, clock=None, authorizer="owner"):
        selected_authorizer = self.owner_authorizer if authorizer == "owner" else authorizer
        return PairingService(
            store or self.store,
            pairing_key=KEY if key is None else key,
            owner_authorizer=selected_authorizer,
            clock=clock or self.clock,
        )

    def make_transport(self, service=None, *, source="synthetic-source-default", enabled=True):
        return InMemoryTransport(
            ConnectControl(service or self.service, enabled=enabled),
            default_source=source,
        )

    def api(self, method, endpoint, *, source=None, payload=None, bearer=None, headers=None, transport=None):
        path = endpoint if endpoint.startswith("/memory-connect/") else BASE + endpoint
        return (transport or self.transport).request(
            method,
            path,
            payload=payload,
            bearer=bearer,
            headers=headers,
            source=source,
        )

    def host_id(self):
        response = self.api("GET", "/host")
        self.assertEqual(response.status, 200)
        return response.json()["installation_id"]

    def create_via_control(self, *, source="synthetic-source-a", label="公司电脑", transport=None):
        response = self.api(
            "POST",
            "/pairings",
            payload={"device_label": label, "installation_id": self.host_id()},
            source=source,
            transport=transport,
        )
        self.assertEqual(response.status, 201, response.json())
        return response.json()

    def create(self, *, source="synthetic-source-a", label="公司电脑", service=None):
        return (service or self.service).create_pairing(label, self.host_id(), source).body

    def approve(self, request_id, user_code, *, service=None, expected_epoch=None):
        return (service or self.service).owner_decide(
            self.owner,
            request_id,
            user_code,
            "approve",
            expected_epoch=expected_epoch,
        )

    def raw_state(self):
        return json.loads(self.store.state_path.read_text(encoding="utf-8"))

    def stored_text(self):
        return self.store.state_path.read_text(encoding="utf-8") + self.store.anchor_path.read_text(encoding="utf-8")

    def assert_error(self, response, status, code, request_id=None):
        self.assertEqual(response.status, status)
        body = response.json()
        self.assertEqual(set(body), {"code", "request_id"})
        self.assertEqual(body["code"], code)
        if request_id is not None:
            self.assertEqual(body["request_id"], request_id)
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")


class DiscoveryAndTransportTests(PairingTestBase):
    def test_default_peer_source_separates_ports_while_rate_limit_uses_host(self):
        runtime = ConnectRuntime()
        first_peer = SimpleNamespace(client_address=("192.0.2.10", 41001))
        second_peer = SimpleNamespace(client_address=("192.0.2.10", 41002))
        first_source = runtime.source_for(first_peer)
        second_source = runtime.source_for(second_peer)
        self.assertNotEqual(first_source, second_source)
        self.assertEqual(
            runtime.rate_source_for(first_peer),
            runtime.rate_source_for(second_peer),
        )
        rate_source = runtime.rate_source_for(first_peer)
        installation_id = self.store.read().installation.installation_id
        first = self.service.create_pairing(
            "设备 A",
            installation_id,
            first_source,
            rate_source=rate_source,
        )
        self.approve(first.body["request_id"], first.body["user_code"])
        second = self.service.create_pairing(
            "设备 B",
            installation_id,
            second_source,
            rate_source=rate_source,
        )
        self.assertEqual(
            self.raw_state()["requests"][first.body["request_id"]]["status"],
            "approved",
        )
        for index in range(2, 6):
            self.service.create_pairing(
                "设备 %d" % index,
                installation_id,
                "https-peer:192.0.2.10:%d" % (41000 + index),
                rate_source=rate_source,
            )
        with self.assertRaises(PairingFailure) as limited:
            self.service.create_pairing(
                "设备 7",
                installation_id,
                "https-peer:192.0.2.10:41007",
                rate_source=rate_source,
            )
        self.assertEqual(
            (limited.exception.status, limited.exception.code),
            (429, "rate_limited"),
        )
        self.assertEqual(second.status, 201)

    def test_control_is_disabled_by_default_and_host_discovery_is_minimal(self):
        disabled = InMemoryTransport(ConnectControl(self.service), default_source="synthetic-disabled")
        response = disabled.request("GET", BASE + "/host")
        self.assert_error(response, 404, "not_found")
        self.assertNotIn(self.host_id(), response.body.decode("utf-8"))

        self.provider.error = RuntimeError("synthetic backend unavailable")
        response = self.api("GET", "/host")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        self.assertEqual(response.headers.get("Pragma"), "no-cache")
        body = response.json()
        self.assertEqual(set(body), {"installation_id", "protocol_version", "connection_methods"})
        self.assertEqual(body["installation_id"], self.raw_state()["installation"]["installation_id"])
        self.assertEqual(body["protocol_version"], "v1")
        self.assertEqual(body["connection_methods"], ["https-direct"])
        public = response.body.decode("utf-8")
        for forbidden in ("sqlite", "weknora", self.provider.identity.physical_id, "owner_id", "owner@"):
            self.assertNotIn(forbidden, public)

    def test_request_validation_cache_headers_and_no_state_writes(self):
        before = (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes())
        host = self.host_id()
        cases = [
            (b"{}", {"Content-Type": "text/plain"}, 415, "unsupported_media_type"),
            (b"{", {}, 400, "invalid_request"),
            (b"[]", {}, 400, "invalid_request"),
            (b"[" * 1200 + b"]" * 1200, {}, 400, "invalid_request"),
            ({"device_label": "x", "installation_id": host, "client_role": "owner"}, {}, 400, "invalid_request"),
            ({"device_label": "x", "installation_id": host, "source": "claimed"}, {}, 400, "invalid_request"),
            ({"installation_id": host}, {}, 400, "invalid_request"),
            ({"device_label": "x"}, {}, 400, "invalid_request"),
            ({"device_label": "x" * 65, "installation_id": host}, {}, 400, "invalid_device_label"),
            ({"device_label": "bad\nlabel", "installation_id": host}, {}, 400, "invalid_device_label"),
            ({"device_label": "x", "installation_id": "ins_wrongtargetidentifier000000"}, {}, 409, "target_mismatch"),
        ]
        for payload, headers, status, code in cases:
            with self.subTest(status=status, code=code, payload=payload):
                response = self.api(
                    "POST",
                    "/pairings",
                    payload=payload,
                    headers=headers,
                    source="synthetic-validation",
                )
                self.assert_error(response, status, code)
        response = self.api("GET", "/host?device_code=must-not-be-in-url")
        self.assert_error(response, 400, "invalid_request")
        self.assertEqual((self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes()), before)
        max_label = "字" * 64
        created = self.create_via_control(source="synthetic-max-label", label=max_label)
        self.assertEqual(self.raw_state()["requests"][created["request_id"]]["device_label"], max_label)
        cancelled = self.api(
            "POST",
            "/requests/cancel",
            payload={"request_id": created["request_id"]},
            bearer=created["device_code"],
            source="synthetic-max-label",
        )
        self.assertEqual(cancelled.status, 204)
        final = self.raw_state()
        self.assertEqual(final["devices"], {})
        self.assertEqual(final["grants"], {})
        self.assertNotEqual(before[0], self.store.state_path.read_bytes())
        self.assertNotEqual(before[1], self.store.anchor_path.read_bytes())

    def test_unsupported_routes_methods_and_public_owner_plane_are_absent(self):
        response = self.api("POST", "/host", payload={})
        self.assert_error(response, 405, "method_not_allowed")
        self.assertEqual(response.headers.get("Allow"), "GET")
        response = self.api("GET", "/pairings")
        self.assert_error(response, 405, "method_not_allowed")
        self.assertEqual(response.headers.get("Allow"), "POST")
        for endpoint in (
            "/owner/pending",
            "/owner/pairings",
            "/tools",
            "/memory-connect/mcp",
            "/requests",
        ):
            with self.subTest(endpoint=endpoint):
                response = self.api("GET", endpoint)
                self.assert_error(response, 404, "not_found")


class PairingFlowTests(PairingTestBase):
    def test_blocked_target_lookup_does_not_block_owner_denial(self):
        pending = self.create(source="synthetic-target-lock-source")
        view = self.service.owner_lookup(self.owner, pending["user_code"])
        entered = threading.Event()
        release = threading.Event()
        armed = {"value": False}
        identity = self.provider.identity

        def blocking_provider():
            if armed["value"]:
                entered.set()
                if not release.wait(5):
                    raise AssertionError("paused pairing target lookup timed out")
            return identity

        self.store._target_provider = blocking_provider
        armed["value"] = True
        holder = {}

        def approve():
            try:
                self.service.owner_decide(
                    self.owner,
                    pending["request_id"],
                    pending["user_code"],
                    "approve",
                    expected_epoch=view.epoch,
                )
            except BaseException as error:  # pragma: no cover - asserted below
                holder["error"] = error

        worker = threading.Thread(target=approve)
        worker.start()
        self.assertTrue(entered.wait(5))
        started = time.monotonic()
        denied = self.service.owner_decide(
            self.owner,
            pending["request_id"],
            pending["user_code"],
            "deny",
        )
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.5)
        self.assertEqual(denied.status, "denied")
        release.set()
        worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertIn("error", holder)
        self.assertEqual(
            self.raw_state()["requests"][pending["request_id"]]["status"],
            "denied",
        )

    def test_full_pairing_is_one_time_and_creates_zero_permission_device(self):
        created = self.create_via_control(source="synthetic-source-alpha", label="公司电脑")
        self.assertEqual(set(created), {"request_id", "user_code", "device_code", "expires_at", "interval"})
        self.assertRegex(created["request_id"], REQUEST_ID_RE)
        self.assertRegex(created["user_code"], USER_CODE_RE)
        self.assertTrue(created["device_code"].startswith("pdc_"))
        self.assertGreater(len(created["device_code"]), 40)
        self.assertEqual(parse_time(created["expires_at"]), T0 + timedelta(seconds=600))
        self.assertEqual(created["interval"], 5)
        request_id = created["request_id"]
        code = created["user_code"]
        device_code = created["device_code"]
        stored = self.stored_text()
        for raw_secret in (code, code.replace("-", ""), device_code, "synthetic-source-alpha"):
            self.assertNotIn(raw_secret, stored)
        record = self.raw_state()["requests"][request_id]
        self.assertEqual(record["kind"], "pairing")
        self.assertEqual(record["status"], "pending")
        self.assertNotIn("user_code", record)
        self.assertNotIn("device_code", record)

        no_owner = self.make_service(authorizer=None)
        with self.assertRaises(OwnerAuthorizationError):
            no_owner.owner_pending(self.owner)
        with self.assertRaises(OwnerAuthorizationError):
            no_owner.owner_lookup(self.owner, code)
        wrong_owner = OwnerContext()
        with self.assertRaises(OwnerAuthorizationError):
            self.service.owner_pending(wrong_owner)

        pending = self.service.owner_pending(self.owner)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0].request_id, request_id)
        self.assertEqual(pending[0].device_label, "公司电脑")
        self.assertEqual(pending[0].status, "pending")
        looked_up = self.service.owner_lookup(self.owner, code.replace("-", "").lower())
        self.assertEqual(looked_up.request_id, request_id)
        with self.assertRaises(PairingFailure) as invalid_code:
            self.service.owner_decide(self.owner, request_id, "AAAA-AAAA", "approve")
        self.assertEqual((invalid_code.exception.status, invalid_code.exception.code), (403, "invalid_user_code"))

        approved = self.approve(request_id, code, expected_epoch=pending[0].epoch)
        self.assertEqual(approved.status, "approved")
        before_wrong = self.store.state_path.read_bytes()
        wrong_source = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": request_id},
            bearer=device_code,
            source="synthetic-source-other",
        )
        self.assert_error(wrong_source, 401, "invalid_device_code", request_id)
        short_code_attempt = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": request_id},
            bearer=code,
            source="synthetic-source-alpha",
        )
        self.assert_error(short_code_attempt, 401, "invalid_device_code", request_id)
        self.assertEqual(self.store.state_path.read_bytes(), before_wrong)

        exchanged = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": request_id},
            bearer=device_code,
            source="synthetic-source-alpha",
        )
        self.assertEqual(exchanged.status, 200)
        body = exchanged.json()
        self.assertEqual(set(body), {"device_id", "device_token"})
        self.assertTrue(body["device_token"].startswith("mmcp_"))
        device = self.store.authenticate_device(body["device_token"])
        self.assertEqual(device.device_id, body["device_id"])
        self.assertEqual(device.label, "公司电脑")
        self.assertEqual(device.expires_at, T0 + timedelta(days=30))
        snapshot = self.store.read()
        self.assertEqual(dict(snapshot.grants), {})
        self.assertEqual(snapshot.requests[request_id]["status"], "consumed")
        self.assertEqual(self.raw_state()["grants"], {})
        self.assertEqual(self.service.owner_pending(self.owner), ())
        stored_after = self.stored_text()
        for raw_secret in (body["device_token"], device_code, code.replace("-", "")):
            self.assertNotIn(raw_secret, stored_after)

        repeated = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": request_id},
            bearer=device_code,
            source="synthetic-source-alpha",
        )
        self.assert_error(repeated, 410, "pairing_consumed", request_id)
        self.assertNotIn(body["device_token"], repeated.body.decode("utf-8"))
        self.assertEqual(len(self.store.read().devices), 1)
        with self.assertRaises(PairingFailure) as replay_approve:
            self.approve(request_id, code)
        self.assertEqual((replay_approve.exception.status, replay_approve.exception.code), (410, "pairing_consumed"))
        for endpoint in ("/tools", "/memory-connect/mcp"):
            response = self.api("GET", endpoint, bearer=body["device_token"])
            self.assert_error(response, 404, "not_found")

    def test_pending_exchange_returns_202_and_enforces_poll_interval(self):
        created = self.create_via_control(source="synthetic-poll-source")
        request_id = created["request_id"]
        device_code = created["device_code"]
        first = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": request_id},
            bearer=device_code,
            source="synthetic-poll-source",
        )
        self.assertEqual(first.status, 202)
        self.assertEqual(first.json(), {"request_id": request_id, "status": "pending"})
        before = self.store.state_path.read_bytes()
        self.clock.advance(seconds=1)
        limited = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": request_id},
            bearer=device_code,
            source="synthetic-poll-source",
        )
        self.assert_error(limited, 429, "rate_limited", request_id)
        self.assertEqual(limited.headers.get("Retry-After"), "4")
        self.assertEqual(self.store.state_path.read_bytes(), before)

        self.clock.advance(seconds=4)
        second = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": request_id},
            bearer=device_code,
            source="synthetic-poll-source",
        )
        self.assertEqual(second.status, 202)
        self.approve(request_id, created["user_code"])
        immediately = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": request_id},
            bearer=device_code,
            source="synthetic-poll-source",
        )
        self.assert_error(immediately, 429, "rate_limited", request_id)
        self.assertEqual(immediately.headers.get("Retry-After"), "5")
        self.clock.advance(seconds=5)
        final = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": request_id},
            bearer=device_code,
            source="synthetic-poll-source",
        )
        self.assertEqual(final.status, 200)
        self.assertEqual(len(self.store.read().devices), 1)

    def test_deny_and_terminal_transitions_never_create_devices(self):
        created = self.create(source="synthetic-deny-source")
        denied = self.service.owner_decide(self.owner, created["request_id"], created["user_code"], "deny")
        self.assertEqual(denied.status, "denied")
        denied_again = self.service.owner_decide(self.owner, created["request_id"], created["user_code"], "deny")
        self.assertEqual(denied_again.status, "denied")
        with self.assertRaises(PairingFailure) as conflict:
            self.approve(created["request_id"], created["user_code"])
        self.assertEqual((conflict.exception.status, conflict.exception.code), (409, "state_conflict"))
        response = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": created["request_id"]},
            bearer=created["device_code"],
            source="synthetic-deny-source",
        )
        self.assert_error(response, 403, "pairing_denied", created["request_id"])
        self.assertEqual(self.store.read().devices, {})

    def test_cancel_is_idempotent_and_consumed_requires_owner_revocation(self):
        pending = self.create(source="synthetic-cancel-source")
        wrong_source = self.api(
            "POST",
            "/requests/cancel",
            payload={"request_id": pending["request_id"]},
            bearer=pending["device_code"],
            source="synthetic-other-source",
        )
        self.assert_error(wrong_source, 401, "invalid_device_code", pending["request_id"])
        cancelled = self.api(
            "POST",
            "/requests/cancel",
            payload={"request_id": pending["request_id"]},
            bearer=pending["device_code"],
            source="synthetic-cancel-source",
        )
        self.assertEqual(cancelled.status, 204)
        self.assertEqual(cancelled.body, b"")
        after_cancel = (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes())
        repeated = self.api(
            "POST",
            "/requests/cancel",
            payload={"request_id": pending["request_id"]},
            bearer=pending["device_code"],
            source="synthetic-cancel-source",
        )
        self.assertEqual(repeated.status, 204)
        self.assertEqual((self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes()), after_cancel)
        expired_exchange = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": pending["request_id"]},
            bearer=pending["device_code"],
            source="synthetic-cancel-source",
        )
        self.assert_error(expired_exchange, 410, "pairing_cancelled", pending["request_id"])

        approved = self.create(source="synthetic-cancel-approved")
        self.approve(approved["request_id"], approved["user_code"])
        response = self.api(
            "POST",
            "/requests/cancel",
            payload={"request_id": approved["request_id"]},
            bearer=approved["device_code"],
            source="synthetic-cancel-approved",
        )
        self.assertEqual(response.status, 204)
        response = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": approved["request_id"]},
            bearer=approved["device_code"],
            source="synthetic-cancel-approved",
        )
        self.assert_error(response, 410, "pairing_cancelled", approved["request_id"])

        consumed = self.create(source="synthetic-cancel-consumed")
        self.approve(consumed["request_id"], consumed["user_code"])
        exchanged = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": consumed["request_id"]},
            bearer=consumed["device_code"],
            source="synthetic-cancel-consumed",
        )
        self.assertEqual(exchanged.status, 200)
        response = self.api(
            "POST",
            "/requests/cancel",
            payload={"request_id": consumed["request_id"]},
            bearer=consumed["device_code"],
            source="synthetic-cancel-consumed",
        )
        self.assert_error(response, 410, "pairing_consumed", consumed["request_id"])
        self.assertEqual(len(self.store.read().devices), 1)

    def test_same_source_does_not_cancel_without_private_request_proof(self):
        first = self.create(source="synthetic-resend-source")
        self.approve(first["request_id"], first["user_code"])
        second = self.create(source="synthetic-resend-source")
        self.assertNotEqual(first["user_code"], second["user_code"])
        self.assertEqual(self.raw_state()["requests"][first["request_id"]]["status"], "approved")
        self.assertEqual(self.raw_state()["requests"][second["request_id"]]["status"], "pending")

        wrong_code = self.api(
            "POST",
            "/requests/cancel",
            payload={"request_id": first["request_id"]},
            bearer="pdc_" + "x" * 43,
            source="synthetic-resend-source",
        )
        self.assert_error(wrong_code, 401, "invalid_device_code", first["request_id"])
        self.assertEqual(self.raw_state()["requests"][first["request_id"]]["status"], "approved")

        cancelled = self.api(
            "POST",
            "/requests/cancel",
            payload={"request_id": first["request_id"]},
            bearer=first["device_code"],
            source="synthetic-resend-source",
        )
        self.assertEqual(cancelled.status, 204)
        self.assertEqual(self.raw_state()["requests"][first["request_id"]]["status"], "cancelled")
        old_exchange = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": first["request_id"]},
            bearer=first["device_code"],
            source="synthetic-resend-source",
        )
        self.assert_error(old_exchange, 410, "pairing_cancelled", first["request_id"])
        self.assertEqual(len(self.service.owner_pending(self.owner)), 1)
        self.assertEqual(self.service.owner_pending(self.owner)[0].request_id, second["request_id"])
        self.approve(second["request_id"], second["user_code"])
        new_exchange = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": second["request_id"]},
            bearer=second["device_code"],
            source="synthetic-resend-source",
        )
        self.assertEqual(new_exchange.status, 200)
        self.assertEqual(len(self.store.read().devices), 1)

    def test_short_codes_are_unique_and_only_usable_for_owner_lookup(self):
        first = self.create(source="synthetic-short-a")
        second = self.create(source="synthetic-short-b")
        self.assertNotEqual(first["user_code"], second["user_code"])
        for item in (first, second):
            self.assertRegex(item["user_code"], USER_CODE_RE)
        self.assertEqual(self.service.owner_lookup(self.owner, first["user_code"]).request_id, first["request_id"])
        self.assertEqual(self.service.owner_lookup(self.owner, second["user_code"].replace("-", "")).request_id, second["request_id"])
        unused = self._unused_code(first["user_code"], second["user_code"])
        with self.assertRaises(PairingFailure) as missing:
            self.service.owner_lookup(self.owner, unused)
        self.assertEqual((missing.exception.status, missing.exception.code), (404, "pairing_not_found"))
        with self.assertRaises(PairingFailure) as invalid:
            self.service.owner_lookup(self.owner, "not-a-code")
        self.assertEqual((invalid.exception.status, invalid.exception.code), (400, "invalid_user_code"))
        self.approve(first["request_id"], first["user_code"])
        before = self.store.state_path.read_bytes()
        response = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": first["request_id"]},
            bearer=first["user_code"],
            source="synthetic-short-a",
        )
        self.assert_error(response, 401, "invalid_device_code", first["request_id"])
        self.assertEqual(self.store.state_path.read_bytes(), before)
        self.assertEqual(self.store.read().devices, {})

    @staticmethod
    def _unused_code(*codes):
        for char in "ABCDEFGHJKLMNPQRSTUVWXYZ23456789":
            candidate = "AAAA-AAA" + char
            if candidate not in codes:
                return candidate
        raise AssertionError("no unused code")

    def test_exact_599_and_600_second_expiry_boundary_uses_server_utc(self):
        first = self.create(source="synthetic-expiry-599")
        second = self.create(source="synthetic-expiry-600-approved")
        third = self.create(source="synthetic-expiry-600-pending")
        self.approve(first["request_id"], first["user_code"])
        self.approve(second["request_id"], second["user_code"])
        self.clock.advance(seconds=599)
        before_expiry = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": first["request_id"]},
            bearer=first["device_code"],
            source="synthetic-expiry-599",
        )
        self.assertEqual(before_expiry.status, 200)
        self.clock.advance(seconds=1)
        deadline = self.clock.value
        self.assertEqual(parse_time(first["expires_at"]), deadline)
        for item, source in ((second, "synthetic-expiry-600-approved"), (third, "synthetic-expiry-600-pending")):
            with self.subTest(request_id=item["request_id"]):
                response = self.api(
                    "POST",
                    "/pairings/exchange",
                    payload={"request_id": item["request_id"]},
                    bearer=item["device_code"],
                    source=source,
                )
                self.assert_error(response, 410, "pairing_expired", item["request_id"])
                self.assertEqual(self.raw_state()["requests"][item["request_id"]]["status"], "expired")
        self.assertEqual(len(self.store.read().devices), 1)
        self.assertEqual(self.service.owner_pending(self.owner), ())

    def test_client_supplied_clock_and_credential_body_fields_are_rejected(self):
        created = self.create(source="synthetic-clock-source")
        self.approve(created["request_id"], created["user_code"])
        before = (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes())
        cases = [
            {"request_id": created["request_id"], "now": "2020-01-01T00:00:00Z"},
            {"request_id": created["request_id"], "client_time": 0},
            {"request_id": created["request_id"], "device_code": created["device_code"]},
            {"request_id": created["request_id"], "user_code": created["user_code"]},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                response = self.api(
                    "POST",
                    "/pairings/exchange",
                    payload=payload,
                    bearer=created["device_code"],
                    source="synthetic-clock-source",
                )
                self.assert_error(response, 400, "invalid_request", created["request_id"])
        self.assertEqual((self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes()), before)

    def test_normal_poll_does_not_invalidate_pending_preview_epoch(self):
        created = self.create(source="synthetic-preview-epoch")
        preview = self.service.owner_pending(self.owner)[0]
        self.clock.advance(seconds=5)
        pending = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": created["request_id"]},
            bearer=created["device_code"],
            source="synthetic-preview-epoch",
        )
        self.assertEqual(pending.status, 202)
        approved = self.approve(
            created["request_id"],
            created["user_code"],
            expected_epoch=preview.epoch,
        )
        self.assertEqual(approved.status, "approved")

        replacement = self.create(source="synthetic-preview-epoch")
        replacement_view = [
            view for view in self.service.owner_pending(self.owner)
            if view.request_id == replacement["request_id"]
        ][0]
        cancelled = self.api(
            "POST",
            "/requests/cancel",
            payload={"request_id": replacement["request_id"]},
            bearer=replacement["device_code"],
            source="synthetic-preview-epoch",
        )
        self.assertEqual(cancelled.status, 204)
        with self.assertRaises(PairingFailure) as conflict:
            self.approve(
                replacement["request_id"],
                replacement["user_code"],
                expected_epoch=replacement_view.epoch,
            )
        self.assertEqual(
            (conflict.exception.status, conflict.exception.code),
            (409, "state_conflict"),
        )

    def test_device_credentials_and_pairing_redemption_codes_are_not_interchangeable(self):
        first = self.create(source="synthetic-purpose-first")
        self.approve(first["request_id"], first["user_code"])
        exchanged = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": first["request_id"]},
            bearer=first["device_code"],
            source="synthetic-purpose-first",
        )
        self.assertEqual(exchanged.status, 200)
        device_token = exchanged.json()["device_token"]
        with self.assertRaises(AuthenticationError):
            self.store.authenticate_device(first["device_code"])

        second = self.create(source="synthetic-purpose-second")
        self.approve(second["request_id"], second["user_code"])
        before = self.store.state_path.read_bytes()
        wrong_purpose = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": second["request_id"]},
            bearer=device_token,
            source="synthetic-purpose-second",
        )
        self.assert_error(wrong_purpose, 401, "invalid_device_code", second["request_id"])
        self.assertEqual(self.store.state_path.read_bytes(), before)
        self.assertEqual(len(self.store.read().devices), 1)


class RateLimitPersistenceAndConcurrencyTests(PairingTestBase):
    def test_create_rate_limit_persists_without_storing_raw_source(self):
        source = "synthetic-source-rate-limit-314159"
        created = [self.create_via_control(source=source) for _ in range(6)]
        self.assertEqual(len({item["user_code"] for item in created}), 6)
        self.assertEqual(len(self.raw_state()["requests"]), 7)  # six requests + one rate metadata entry
        before = (self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes())
        limited = self.api(
            "POST",
            "/pairings",
            payload={"device_label": "第七台", "installation_id": self.host_id()},
            source=source,
        )
        self.assert_error(limited, 429, "rate_limited")
        self.assertEqual(limited.headers.get("Retry-After"), "60")
        self.assertEqual((self.store.state_path.read_bytes(), self.store.anchor_path.read_bytes()), before)
        self.assertNotIn(source, self.stored_text())
        self.assertEqual(self.raw_state()["requests"][created[-1]["request_id"]]["status"], "pending")

        restarted_store = self.make_store()
        restarted = self.make_service(store=restarted_store)
        self.clock.advance(seconds=1)
        with self.assertRaises(PairingFailure) as limited_after_restart:
            restarted.create_pairing("第七台", self.host_id(), source)
        self.assertEqual((limited_after_restart.exception.status, limited_after_restart.exception.code), (429, "rate_limited"))
        self.assertEqual(limited_after_restart.exception.retry_after, 59)

    def test_owner_lookup_rate_limit_persists_across_restart(self):
        created = self.create(source="synthetic-lookup-rate")
        wrong_codes = ["AAAA-AAA" + char for char in "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"[:10]]
        for code in wrong_codes:
            with self.assertRaises(PairingFailure) as missing:
                self.service.owner_lookup(self.owner, code)
            self.assertEqual(missing.exception.status, 404)
        restarted = self.make_service(store=self.make_store())
        with self.assertRaises(PairingFailure) as limited:
            restarted.owner_lookup(self.owner, created["user_code"])
        self.assertEqual((limited.exception.status, limited.exception.code), (429, "rate_limited"))
        self.assertEqual(limited.exception.retry_after, 60)
        self.clock.advance(seconds=59)
        with self.assertRaises(PairingFailure) as still_limited:
            restarted.owner_lookup(self.owner, created["user_code"])
        self.assertEqual(still_limited.exception.retry_after, 1)
        self.clock.advance(seconds=1)
        self.assertEqual(restarted.owner_lookup(self.owner, created["user_code"]).request_id, created["request_id"])
        self.assertNotIn(created["user_code"].replace("-", ""), self.stored_text())

    def test_response_loss_restart_and_wrong_key_never_reissue_tokens(self):
        first = self.create(source="synthetic-restart-first")
        self.approve(first["request_id"], first["user_code"])
        issued = self.service.exchange_pairing(first["request_id"], first["device_code"], "synthetic-restart-first")
        self.assertEqual(issued.status, 200)
        token = issued.body["device_token"]
        del issued

        restarted = self.make_service(store=self.make_store())
        with self.assertRaises(PairingFailure) as consumed:
            restarted.exchange_pairing(first["request_id"], first["device_code"], "synthetic-restart-first")
        self.assertEqual((consumed.exception.status, consumed.exception.code), (410, "pairing_consumed"))
        self.assertEqual(len(self.store.read().devices), 1)
        self.assertEqual(self.store.authenticate_device(token).device_id, next(iter(self.store.read().devices)))

        second = self.create(source="synthetic-restart-pending", service=restarted)
        pending = restarted.exchange_pairing(second["request_id"], second["device_code"], "synthetic-restart-pending")
        self.assertEqual(pending.status, 202)
        restarted_again = self.make_service(store=self.make_store())
        self.clock.advance(seconds=5)
        restarted_again.owner_decide(self.owner, second["request_id"], second["user_code"], "approve")
        completed = restarted_again.exchange_pairing(second["request_id"], second["device_code"], "synthetic-restart-pending")
        self.assertEqual(completed.status, 200)

        third = self.create(source="synthetic-restart-wrong-key", service=restarted_again)
        restarted_again.owner_decide(self.owner, third["request_id"], third["user_code"], "approve")
        wrong_key = self.make_service(store=self.make_store(), key=b"W" * 32)
        with self.assertRaises(PairingFailure) as unauthorized:
            wrong_key.exchange_pairing(third["request_id"], third["device_code"], "synthetic-restart-wrong-key")
        self.assertEqual((unauthorized.exception.status, unauthorized.exception.code), (401, "invalid_device_code"))
        self.assertEqual(len(self.store.read().devices), 2)
        correct = restarted_again.exchange_pairing(third["request_id"], third["device_code"], "synthetic-restart-wrong-key")
        self.assertEqual(correct.status, 200)
        self.assertEqual(len(self.store.read().devices), 3)

    def test_two_processes_concurrently_exchange_only_one_success(self):
        source = "synthetic-concurrent-source"
        created = self.create(source=source)
        self.approve(created["request_id"], created["user_code"])
        race = self.root / "race"
        ready = race / "ready"
        ready.mkdir(parents=True)
        go = race / "go"
        script = r'''
import json, os, sys, time
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[8])
from connect_continuity_helpers import FileContinuityWitness
from onemem_connect import PairingFailure, PairingService, StateStore, TargetIdentity
root = Path(sys.argv[2])
request_id = sys.argv[3]
ready_dir = Path(sys.argv[4])
label = sys.argv[5]
go = Path(sys.argv[6])
result = Path(sys.argv[7])
clock = lambda: datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc)
provider = lambda: TargetIdentity("sqlite", "/synthetic/private/memory.db#inode-101", "global")
store = StateStore(
    root / "private",
    anchor_dir=root / "rollback-anchor",
    clock=clock,
    target_provider=provider,
    continuity_witness=FileContinuityWitness(sys.argv[9]),
)
service = PairingService(store, pairing_key=bytes.fromhex("11" * 32), clock=clock)
device_code = sys.stdin.readline().strip()
(ready_dir / label).write_text("ready", encoding="utf-8")
deadline = time.monotonic() + 10
while not go.exists() and time.monotonic() < deadline:
    time.sleep(0.01)
try:
    outcome = service.exchange_pairing(request_id, device_code, "synthetic-concurrent-source")
    payload = {"status": outcome.status, "body": outcome.body}
except PairingFailure as exc:
    payload = {"status": exc.status, "code": exc.code}
result.write_text(json.dumps(payload), encoding="utf-8")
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
                        str(ROOT / "src"),
                        str(self.root),
                        created["request_id"],
                        str(ready),
                        label,
                        str(go),
                        str(race / (label + ".json")),
                        str(ROOT / "tests"),
                        str(self.witness_path),
                    ],
                    env={
                        "PYTHONDONTWRITEBYTECODE": "1",
                    },
                    stdin=subprocess.PIPE,
                )
            )
            processes[-1].stdin.write((created["device_code"] + "\n").encode("utf-8"))
            processes[-1].stdin.close()
        deadline = time.monotonic() + 10
        while len(list(ready.iterdir())) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(list(ready.iterdir())), 2)
        go.write_text("go", encoding="utf-8")
        for process in processes:
            self.assertEqual(process.wait(timeout=10), 0)
        outcomes = [json.loads((race / (label + ".json")).read_text(encoding="utf-8")) for label in ("A", "B")]
        self.assertEqual(sum(item["status"] == 200 for item in outcomes), 1)
        failed = [item for item in outcomes if item["status"] != 200]
        self.assertEqual(len(failed), 1)
        self.assertEqual((failed[0]["status"], failed[0]["code"]), (410, "pairing_consumed"))
        self.assertEqual(len(self.store.read().devices), 1)
        self.assertEqual(dict(self.store.read().grants), {})

    def test_exchange_and_cancel_race_has_one_consistent_terminal_outcome(self):
        source = "synthetic-cancel-race-source"
        created = self.create(source=source)
        self.approve(created["request_id"], created["user_code"])
        race = self.root / "cancel-race"
        ready = race / "ready"
        ready.mkdir(parents=True)
        go = race / "go"
        script = r'''
import json, os, sys, time
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[9])
from connect_continuity_helpers import FileContinuityWitness
from onemem_connect import PairingFailure, PairingService, StateStore, TargetIdentity
root = Path(sys.argv[2])
request_id = sys.argv[3]
action = sys.argv[4]
ready_dir = Path(sys.argv[5])
label = sys.argv[6]
go = Path(sys.argv[7])
result = Path(sys.argv[8])
clock = lambda: datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc)
provider = lambda: TargetIdentity("sqlite", "/synthetic/private/memory.db#inode-101", "global")
store = StateStore(
    root / "private",
    anchor_dir=root / "rollback-anchor",
    clock=clock,
    target_provider=provider,
    continuity_witness=FileContinuityWitness(sys.argv[10]),
)
service = PairingService(store, pairing_key=bytes.fromhex("11" * 32), clock=clock)
device_code = sys.stdin.readline().strip()
(ready_dir / label).write_text("ready", encoding="utf-8")
deadline = time.monotonic() + 10
while not go.exists() and time.monotonic() < deadline:
    time.sleep(0.01)
try:
    if action == "exchange":
        outcome = service.exchange_pairing(request_id, device_code, "synthetic-cancel-race-source")
    else:
        outcome = service.cancel_pairing(request_id, device_code, "synthetic-cancel-race-source")
    payload = {"status": outcome.status}
except PairingFailure as exc:
    payload = {"status": exc.status, "code": exc.code}
result.write_text(json.dumps(payload), encoding="utf-8")
'''
        processes = []
        for label, action in (("exchange", "exchange"), ("cancel", "cancel")):
            processes.append(
                subprocess.Popen(
                    [
                        sys.executable,
                        "-B",
                        "-c",
                        script,
                        str(ROOT / "src"),
                        str(self.root),
                        created["request_id"],
                        action,
                        str(ready),
                        label,
                        str(go),
                        str(race / (label + ".json")),
                        str(ROOT / "tests"),
                        str(self.witness_path),
                    ],
                    env={
                        "PYTHONDONTWRITEBYTECODE": "1",
                    },
                    stdin=subprocess.PIPE,
                )
            )
            processes[-1].stdin.write((created["device_code"] + "\n").encode("utf-8"))
            processes[-1].stdin.close()
        deadline = time.monotonic() + 10
        while len(list(ready.iterdir())) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(list(ready.iterdir())), 2)
        go.write_text("go", encoding="utf-8")
        for process in processes:
            self.assertEqual(process.wait(timeout=10), 0)
        exchange = json.loads((race / "exchange.json").read_text(encoding="utf-8"))
        cancel = json.loads((race / "cancel.json").read_text(encoding="utf-8"))
        final_status = self.raw_state()["requests"][created["request_id"]]["status"]
        if exchange["status"] == 200:
            self.assertEqual((cancel["status"], cancel["code"]), (410, "pairing_consumed"))
            self.assertEqual(final_status, "consumed")
            self.assertEqual(len(self.store.read().devices), 1)
        else:
            self.assertEqual((exchange["status"], exchange["code"]), (410, "pairing_cancelled"))
            self.assertEqual(cancel["status"], 204)
            self.assertEqual(final_status, "cancelled")
            self.assertEqual(len(self.store.read().devices), 0)

    def test_owner_can_revoke_orphaned_device_only_when_authorized(self):
        created = self.create(source="synthetic-orphan")
        self.approve(created["request_id"], created["user_code"])
        issued = self.service.exchange_pairing(created["request_id"], created["device_code"], "synthetic-orphan")
        token = issued.body["device_token"]
        device_id = issued.body["device_id"]
        no_owner = self.make_service(authorizer=None)
        with self.assertRaises(OwnerAuthorizationError):
            no_owner.owner_revoke_device(self.owner, device_id)
        self.assertEqual(self.store.authenticate_device(token).device_id, device_id)
        first = self.service.owner_revoke_device(self.owner, device_id)
        second = self.service.owner_revoke_device(self.owner, device_id)
        self.assertEqual(first.revocation_version, second.revocation_version)
        self.assertEqual(first.revoked_at, second.revoked_at)
        with self.assertRaises(DeviceRevoked):
            self.store.authenticate_device(token)
        self.assertIn("device.revoke", self.owner_actions)

    def test_unrelated_grants_and_non_pairing_requests_are_untouched(self):
        snapshot = self.store.read()

        def seed(state):
            state["grants"]["grant-existing"] = {"binding_version": 1, "active": True}
            state["requests"]["req_existing_grant"] = {"kind": "grant", "status": "pending"}

        self.store.mutate(snapshot.epoch, seed)
        created = self.create(source="synthetic-coexist")
        self.approve(created["request_id"], created["user_code"])
        response = self.api(
            "POST",
            "/pairings/exchange",
            payload={"request_id": created["request_id"]},
            bearer=created["device_code"],
            source="synthetic-coexist",
        )
        self.assertEqual(response.status, 200)
        raw = self.raw_state()
        self.assertEqual(raw["grants"]["grant-existing"], {"binding_version": 1, "active": True})
        self.assertEqual(raw["requests"]["req_existing_grant"], {"kind": "grant", "status": "pending"})
        self.assertEqual(len(self.service.owner_pending(self.owner)), 0)

    def test_control_sanitizes_unexpected_errors_and_state_failures(self):
        created = self.create(source="synthetic-error")
        self.approve(created["request_id"], created["user_code"])
        with mock.patch.object(self.service, "exchange_pairing", side_effect=RuntimeError("synthetic-secret-detail /private/path")):
            response = self.api(
                "POST",
                "/pairings/exchange",
                payload={"request_id": created["request_id"]},
                bearer=created["device_code"],
                source="synthetic-error",
            )
        self.assert_error(response, 500, "internal_error", created["request_id"])
        self.assertNotIn("secret-detail", response.body.decode("utf-8"))
        self.assertNotIn("private/path", response.body.decode("utf-8"))

        self.store.state_path.write_bytes(b"{synthetic-corrupt")
        response = self.api("GET", "/host")
        self.assert_error(response, 503, "service_unavailable")
        self.assertNotIn("state_path", response.body.decode("utf-8"))

    def test_service_construct_without_initialized_state_does_not_create_files(self):
        other_private = self.root / "uninitialized-private"
        other_anchor = self.root / "uninitialized-anchor"
        store = StateStore(other_private, anchor_dir=other_anchor, clock=self.clock, target_provider=self.provider)
        service = PairingService(store, pairing_key=KEY, clock=self.clock)
        with self.assertRaises(StateNotEnabled):
            service.host_info()
        self.assertFalse(other_private.exists())
        self.assertFalse(other_anchor.exists())

    def test_pairing_flow_needs_neither_sqlite_nor_network(self):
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
from pathlib import Path
from onemem_connect import OwnerAuthorizationError, PairingService, StateStore, TargetIdentity
root = Path(sys.argv[1])
clock = lambda: datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc)
provider = lambda: TargetIdentity("weknora", "synthetic-weknora-instance", "global")
store = StateStore(root / "private", anchor_dir=root / "anchor", clock=clock, target_provider=provider)
store.initialize()
owner = object()
service = PairingService(store, pairing_key=bytes.fromhex("22" * 32), clock=clock, owner_authorizer=lambda context, action: context is owner)
created = service.create_pairing("隔离配对", store.read().installation.installation_id, "synthetic-isolated-source")
service.owner_decide(owner, created.body["request_id"], created.body["user_code"], "approve")
exchanged = service.exchange_pairing(created.body["request_id"], created.body["device_code"], "synthetic-isolated-source")
assert exchanged.status == 200
assert not blocked and "sqlite3" not in sys.modules and "_sqlite3" not in sys.modules
'''
        result = subprocess.run(
            [sys.executable, "-S", "-B", "-c", script, str(self.root / "isolated-pairing"), str(ROOT / "src")],
            capture_output=True,
            text=True,
            timeout=30,
            env={"PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class PackagingTests(unittest.TestCase):
    def test_desktop_package_rule_includes_pairing_and_control_modules(self):
        spec = importlib.util.spec_from_file_location("desktop_build_t02", ROOT / "deploy/desktop/build.py")
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        files = set(build.package_files("onemem_connect"))
        self.assertTrue({"__init__.py", "state.py", "pairing.py", "control.py"}.issubset(files))


if __name__ == "__main__":
    unittest.main()
