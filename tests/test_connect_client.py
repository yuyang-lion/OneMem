"""T08 connector, standard-library HTTPS client and new-device setup tests."""
from __future__ import annotations

from email.message import Message
from io import BytesIO, StringIO
import importlib.util
import io
import json
import os
from pathlib import Path
import shlex
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlsplit

from test_connect_bootstrap import BootstrapTestBase
from onemem_connect import (
    AuthenticationError,
    Connector,
    ConnectorFailure,
    ConnectorStateStore,
    GrantFailure,
    HTTPResponse,
    HTTPSJSONTransport,
    MacOSKeychainCredentialStore,
    MemoryCredentialStore,
    OwnerSession,
    PairingFailure,
    stdio_bridge,
    normalize_https_origin,
)

import server  # noqa: E402
import onemem_console as console  # noqa: E402
import onemem_connector  # noqa: E402
from onemem_console import ClientConnectConsole, RemoteConfigPlanner, connector_entry  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://memory.example.test"
NEW_ORIGIN = "https://new-memory.example.test"


class DurableTestCredentialStore(MemoryCredentialStore):
    persistent = True


class RuntimeHTTPSHarness:
    """Drive the real in-memory control/MCP handlers through an HTTPS-like transport."""

    def __init__(self, test, runtime):
        self.test = test
        self.runtime = runtime
        self.calls = []
        self.host_overrides = {}
        self.redirect_grants = False

    def request(self, method, url, *, headers=None, body=None, timeout=None):
        parsed = urlsplit(url)
        if parsed.scheme != "https":
            raise AssertionError("connector attempted a non-HTTPS request")
        request_headers = dict(headers or {})
        origin = parsed.scheme + "://" + parsed.netloc
        self.calls.append({
            "method": method,
            "origin": origin,
            "path": parsed.path,
            "has_auth": "Authorization" in request_headers,
            "request_kind": request_headers.get("X-OneMem-Request-Kind"),
            "body": body or b"",
        })
        if parsed.path == "/memory-connect/v1/host" and origin in self.host_overrides:
            payload = {
                "installation_id": self.host_overrides[origin],
                "protocol_version": "v1",
                "connection_methods": ["https-direct"],
            }
            return HTTPResponse(
                200,
                {"cache-control": "no-store", "content-type": "application/json"},
                json.dumps(payload).encode("utf-8"),
            )
        if self.redirect_grants and parsed.path == "/memory-connect/v1/grants":
            return HTTPResponse(
                302,
                {"location": "https://evil.example/steal"},
                b"",
            )
        result = self.test.invoke_http(
            method,
            parsed.path,
            body=body or b"",
            headers=request_headers,
            runtime=self.runtime,
        )
        return HTTPResponse(
            result.status,
            result.headers,
            (result.raw or "").encode("utf-8"),
        )

    def calls_to(self, path):
        return [call for call in self.calls if call["path"] == path]


class RateLimitedPairingHarness(RuntimeHTTPSHarness):
    def __init__(self, test, runtime):
        super().__init__(test, runtime)
        self.rate_once = False

    def request(self, method, url, *, headers=None, body=None, timeout=None):
        path = urlsplit(url).path
        if (
            self.rate_once
            and path == "/memory-connect/v1/pairings/exchange"
        ):
            self.rate_once = False
            request_headers = dict(headers or {})
            self.calls.append({
                "method": method,
                "origin": ORIGIN,
                "path": path,
                "has_auth": "Authorization" in request_headers,
                "body": body or b"",
            })
            return HTTPResponse(
                429,
                {"retry-after": "7", "content-type": "application/json"},
                json.dumps({"code": "rate_limited", "request_id": None}).encode(),
            )
        return super().request(method, url, headers=headers, body=body, timeout=timeout)


class CancelFailureHarness(RuntimeHTTPSHarness):
    def __init__(self, test, runtime):
        super().__init__(test, runtime)
        self.fail_cancel = False
        self.cancel_response = None

    def request(self, method, url, *, headers=None, body=None, timeout=None):
        if self.fail_cancel and urlsplit(url).path == "/memory-connect/v1/requests/cancel":
            if self.cancel_response is not None:
                return self.cancel_response
            return HTTPResponse(503, {"content-type": "application/json"},
                                b'{"code":"service_unavailable","request_id":null}')
        return super().request(method, url, headers=headers, body=body, timeout=timeout)


class ClientTestBase(BootstrapTestBase):
    def setUp(self):
        super().setUp()
        self.runtime = self.make_bootstrap_runtime()
        self.http = RuntimeHTTPSHarness(self, self.runtime)
        self.creds = DurableTestCredentialStore()
        self.profile_dir = self.root / "connector-home"
        self.sleep = lambda seconds: self.clock.advance(seconds=seconds)
        self.add_item("doc-p1", "reply.language", "优先使用简体中文。", item_id="p1", priority=40)
        self.add_item("doc-p2", "review.structure", "先给结论，再列风险。", item_id="p2", priority=30)
        self.add_item("doc-p3", "review.habit", "提交前先运行隔离测试。", item_id="p3", priority=20)
        self.add_item("doc-p4", "reply.address", "P4-HIDDEN-称呼我为小林。", item_id="p4", priority=10)

    def connector(self, alias="onemem", *, transport=None, creds=None, profile_dir=None):
        return Connector(
            alias,
            transport=transport or self.http,
            profile_dir=profile_dir or self.profile_dir,
            credential_store=creds or self.creds,
            clock=self.clock,
            sleep=self.sleep,
            timeout=2.0,
        )

    def approve_pairing(self, prompt, *, decision="approve"):
        view = self.pairing.owner_lookup(self.owner, prompt.user_code, source="client-test-owner")
        return self.pairing.owner_decide(
            self.owner,
            prompt.request_id,
            prompt.user_code,
            decision,
            expected_epoch=view.epoch,
            source="client-test-owner",
        )

    def register_connector(self, connector, label="公司电脑"):
        host = connector.discover_host(ORIGIN)["host"]
        prompt = connector.start_pairing(ORIGIN, label, host["installation_id"])
        self.approve_pairing(prompt)
        result = connector.wait_for_pairing(max_wait_seconds=30, sleep=self.sleep)
        return result

    def approve_grant(self, connector, request, item_ids, *, hours=24):
        preview = self.grants.owner_preview(
            self.owner, request.request_id, item_ids=list(item_ids), duration_hours=hours
        )
        self.grants.owner_decide(
            self.owner,
            request.request_id,
            "approve",
            item_ids=list(item_ids),
            manifest_version=preview.manifest_version,
            preview_version=preview.preview_version,
            duration_hours=hours,
            expected_epoch=preview.epoch,
        )
        return connector.wait_for_grant(request.request_id, max_wait_seconds=30, sleep=self.sleep)

    def issue_connector_grant(self, connector, app_instance_id, app_label, item_ids):
        request = connector.request_grant(app_instance_id, app_label)
        return request, self.approve_grant(connector, request, item_ids)

    def state_text(self):
        path = self.profile_dir / "state.json"
        return path.read_text(encoding="utf-8") if path.exists() else ""


class HTTPSClientTransportTests(unittest.TestCase):
    def test_https_origin_normalization_rejects_unsafe_targets(self):
        self.assertEqual(normalize_https_origin("HTTPS://Example.COM:443/"), "https://example.com")
        self.assertEqual(normalize_https_origin("https://example.com:8443/"), "https://example.com:8443")
        self.assertEqual(normalize_https_origin("https://[::1]:443/"), "https://[::1]")
        for bad in (
            "http://example.com",
            "https://user:pass@example.com",
            "https://example.com/path",
            "https://example.com/?x=1",
            "https://example.com/#frag",
            "https://example.com\\evil",
            " https://example.com/a ",
            "https://example.com:99999",
            None,
        ):
            with self.subTest(bad=bad), self.assertRaises(ConnectorFailure) as caught:
                normalize_https_origin(bad)
            self.assertEqual(caught.exception.code, "invalid_target")

    def test_stdlib_transport_requires_verified_tls_and_never_follows_redirect(self):
        instances = []

        class FakeResponse:
            status = 302
            def getheaders(self):
                return [("Location", "https://evil.example/next"), ("Content-Type", "application/json")]
            def read(self, _limit):
                return b""

        class FakeConnection:
            def __init__(self, host, port, timeout=None, context=None):
                self.host, self.port, self.timeout, self.context = host, port, timeout, context
                self.request_args = None
                self.closed = False
                instances.append(self)
            def request(self, method, target, body=None, headers=None):
                self.request_args = (method, target, body, headers)
            def getresponse(self):
                return FakeResponse()
            def close(self):
                self.closed = True

        with mock.patch("onemem_connect.connector.http.client.HTTPSConnection", FakeConnection):
            result = HTTPSJSONTransport().request(
                "GET",
                "https://memory.example.test/memory-connect/v1/host",
                headers={"Accept": "application/json"},
            )
        self.assertEqual(result.status, 302)
        self.assertEqual(len(instances), 1)
        connection = instances[0]
        self.assertEqual(connection.host, "memory.example.test")
        self.assertEqual(connection.port, 443)
        self.assertEqual(connection.context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(connection.context.check_hostname)
        self.assertEqual(connection.request_args[0:2], ("GET", "/memory-connect/v1/host"))
        self.assertNotIn("Authorization", connection.request_args[3])
        self.assertTrue(connection.closed)

    def test_tls_verification_failure_is_fixed_and_hides_details(self):
        class BrokenConnection:
            def __init__(self, *args, **kwargs):
                pass
            def request(self, *args, **kwargs):
                raise ssl.SSLCertVerificationError("synthetic hostname and certificate detail")
            def close(self):
                pass
        with mock.patch("onemem_connect.connector.http.client.HTTPSConnection", BrokenConnection):
            with self.assertRaises(ConnectorFailure) as caught:
                HTTPSJSONTransport().request(
                    "GET", "https://secret.example.test/memory-connect/v1/host"
                )
        self.assertEqual(caught.exception.code, "tls_verification_failed")
        text = str(caught.exception)
        self.assertNotIn("secret.example.test", text)
        self.assertNotIn("synthetic hostname", text)

    def test_transport_and_connector_reject_oversized_or_duplicate_json(self):
        class OversizedConnection:
            def __init__(self, *args, **kwargs):
                pass
            def request(self, *args, **kwargs):
                pass
            def getresponse(self):
                return SimpleNamespace(
                    status=200,
                    read=lambda amount: b"x" * (amount + 1),
                    getheaders=lambda: [],
                )
            def close(self):
                pass

        with mock.patch("onemem_connect.connector.http.client.HTTPSConnection", OversizedConnection):
            with self.assertRaises(ConnectorFailure) as oversized:
                HTTPSJSONTransport(max_response_bytes=1024).request(
                    "GET", ORIGIN + "/memory-connect/v1/host"
                )
        self.assertEqual(oversized.exception.code, "invalid_response")

        with tempfile.TemporaryDirectory() as tmp:
            transport = SimpleNamespace(request=lambda *args, **kwargs: HTTPResponse(
                200,
                {"content-type": "application/json"},
                (
                    b'{"installation_id":"one","installation_id":"two",'
                    b'"protocol_version":"v1","connection_methods":["https-direct"]}'
                ),
            ))
            connector = Connector(
                "duplicate-json",
                transport=transport,
                profile_dir=Path(tmp) / "profile",
                credential_store=MemoryCredentialStore(),
            )
            with self.assertRaises(ConnectorFailure) as duplicate:
                connector.discover_host(ORIGIN)
        self.assertEqual(duplicate.exception.code, "invalid_response")


class CredentialStoreTests(unittest.TestCase):
    def test_keychain_adapter_never_places_secret_in_argv_or_errors(self):
        secret = "mmcp_keychain-fixture-secret-0123456789"
        calls = []

        def runner(command, **kwargs):
            calls.append((command, kwargs))
            if command[-1] == "-i":
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            if command[1] == "find-generic-password":
                return SimpleNamespace(returncode=0, stdout=secret + "\n", stderr="")
            return SimpleNamespace(returncode=44, stdout="", stderr="")

        store = MacOSKeychainCredentialStore(security="/usr/bin/security", runner=runner)
        store.set("device", "work", secret)
        self.assertEqual(calls[0][0], ["/usr/bin/security", "-i"])
        self.assertNotIn(secret, " ".join(calls[0][0]))
        self.assertIn(secret, calls[0][1]["input"])
        self.assertEqual(store.get("device", "work"), secret)
        self.assertNotIn(secret, " ".join(calls[1][0]))
        store.delete("device", "missing")
        self.assertTrue(store.persistent)

        failing = MacOSKeychainCredentialStore(
            security="/usr/bin/security",
            runner=lambda *a, **kw: SimpleNamespace(returncode=1, stdout="", stderr=secret),
        )
        with self.assertRaises(ConnectorFailure) as caught:
            failing.set("device", "work", secret)
        self.assertNotIn(secret, str(caught.exception))


class ConnectorStateStoreTests(unittest.TestCase):
    def test_private_state_corruption_and_insecure_paths_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = ConnectorStateStore(root / "profile")
            self.assertEqual(store.read()["version"], 1)
            store.update(lambda state: None)
            self.assertEqual(store.directory.stat().st_mode & 0o777, 0o700)
            self.assertEqual(store.path.stat().st_mode & 0o777, 0o600)

            store.path.write_bytes(b"{not-json")
            with self.assertRaises(ConnectorFailure) as corrupt:
                store.read()
            self.assertEqual(corrupt.exception.code, "state_corrupt")

            state = {
                "version": 1, "devices": {}, "connections": {}, "evidence": [],
            }
            state["token"] = "synthetic-secret-never-valid"
            store.path.write_text(json.dumps(state), encoding="utf-8")
            with self.assertRaises(ConnectorFailure) as secret_state:
                store.read()
            self.assertEqual(secret_state.exception.code, "state_corrupt")

            store.path.write_text(json.dumps({
                "version": 1, "devices": {}, "connections": {}, "evidence": [],
            }), encoding="utf-8")
            os.chmod(store.path, 0o644)
            with self.assertRaises(ConnectorFailure) as loose:
                store.read()
            self.assertEqual(loose.exception.code, "state_insecure")

            outside = root / "outside"
            outside.mkdir(mode=0o755)
            os.chmod(outside, 0o755)
            linked = root / "linked-profile"
            os.symlink(outside, linked)
            with self.assertRaises(ConnectorFailure) as directory_link:
                ConnectorStateStore(linked).update(lambda value: None)
            self.assertEqual(directory_link.exception.code, "state_insecure")
            self.assertEqual(outside.stat().st_mode & 0o777, 0o755)
            self.assertFalse((outside / "state.json").exists())

            target = root / "target.json"
            target.write_bytes(b"{}")
            store.path.unlink()
            os.symlink(target, store.path)
            with self.assertRaises(ConnectorFailure) as file_link:
                store.read()
            self.assertEqual(file_link.exception.code, "state_insecure")

    def test_failed_atomic_write_preserves_previous_state_and_cleans_temp(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConnectorStateStore(Path(tmp) / "profile")
            store.update(lambda state: state["evidence"].append({
                "kind": "app_requested", "time": "2026-12-17T00:00:00Z",
                "device": "onemem", "connection_alias": None,
                "app_instance_id": "codex", "session_id": None, "result": "pending",
            }))
            previous = store.path.read_bytes()
            with mock.patch("onemem_connect.connector.os.replace", side_effect=OSError("synthetic")):
                with self.assertRaises(ConnectorFailure) as failed:
                    store.update(lambda state: state["evidence"].clear())
            self.assertEqual(failed.exception.code, "state_write_failed")
            self.assertEqual(store.path.read_bytes(), previous)
            self.assertEqual(list(store.directory.glob(".state-*.tmp")), [])

    def test_same_process_updates_are_serialized(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "profile"
            store = ConnectorStateStore(path)
            store.update(lambda state: None)
            errors = []

            def writer(name):
                try:
                    for index in range(15):
                        store.update(lambda state: state["evidence"].append({
                            "kind": "app_requested",
                            "time": "2026-12-17T00:00:00Z",
                            "device": "onemem",
                            "connection_alias": None,
                            "app_instance_id": "codex",
                            "session_id": None,
                            "result": name + "-" + str(index),
                        }))
                except Exception as error:
                    errors.append(error)

            threads = [threading.Thread(target=writer, args=(name,)) for name in ("a", "b")]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(errors, [])
            self.assertEqual(len(ConnectorStateStore(path).read()["evidence"]), 30)


class ConnectorPairingTests(ClientTestBase):
    def test_discovery_pairing_interval_approval_and_zero_grants(self):
        connector = self.connector()
        discovered = connector.discover_host(ORIGIN)
        host_id = self.host_id()
        self.assertEqual(discovered["host"]["installation_id"], host_id)
        self.assertEqual(set(discovered["host"]), {
            "origin", "installation_id", "protocol_version", "connection_methods",
        })
        self.assertFalse(self.http.calls[0]["has_auth"])
        with self.assertRaises(ConnectorFailure) as mismatch:
            connector.start_pairing(ORIGIN, "公司电脑", "ins_not_this_host")
        self.assertEqual(mismatch.exception.code, "identity_mismatch")
        self.assertFalse((self.profile_dir / "state.json").exists())

        prompt = connector.start_pairing(ORIGIN, "公司电脑", host_id)
        self.assertRegex(prompt.user_code, r"^[A-Z2-9]{4}-[A-Z2-9]{4}$")
        safe = json.dumps(prompt.as_dict(), ensure_ascii=False)
        self.assertNotIn("device_code", safe)
        self.assertNotIn("pdc_", safe)
        self.assertNotIn(prompt.user_code.replace("-", ""), self.state_text())
        self.assertNotIn("pdc_", self.state_text())

        before = len(self.http.calls)
        waiting = connector.poll_pairing()
        self.assertEqual(waiting.retry_after, 5)
        calls_after_first = len(self.http.calls)
        self.assertGreater(calls_after_first, before)
        too_soon = connector.poll_pairing()
        self.assertEqual(too_soon.retry_after, 5)
        self.assertEqual(len(self.http.calls), calls_after_first)

        self.approve_pairing(prompt)
        registration = connector.wait_for_pairing(max_wait_seconds=30, sleep=self.sleep)
        self.assertEqual(registration.active_grants, 0)
        self.assertEqual(registration.label, "公司电脑")
        devices = self.owner_service.list_devices(self.owner)["devices"]
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0]["device_id"], registration.device_id)
        self.assertEqual(devices[0]["active_grant_count"], 0)
        self.assertEqual(devices[0]["presence"], "offline")

        token = self.creds.get("device", "onemem")
        self.assertTrue(token)
        state = self.state_text()
        self.assertNotIn(token, state)
        self.assertNotIn("pdc_", state)
        self.assertNotIn(prompt.user_code.replace("-", ""), state)
        if os.name != "nt":
            self.assertEqual((self.profile_dir / "state.json").stat().st_mode & 0o077, 0)
            self.assertEqual(self.profile_dir.stat().st_mode & 0o077, 0)
        exchanges = self.http.calls_to("/memory-connect/v1/pairings/exchange")
        self.assertTrue(exchanges)
        self.assertTrue(all(call["has_auth"] for call in exchanges))
        self.assertTrue(all(
            not call["has_auth"] for call in self.http.calls_to("/memory-connect/v1/host")
        ))

        with self.assertRaises(ConnectorFailure) as repeated:
            connector.start_pairing(ORIGIN, "另一名称", host_id)
        self.assertEqual(repeated.exception.code, "already_registered")

    def test_cancel_denial_expiry_and_retry_after_do_not_repeat_requests(self):
        connector = self.connector()

        def start():
            return connector.start_pairing(ORIGIN, "公司电脑", self.host_id())

        prompt = start()
        self.assertEqual(connector.cancel_pairing()["status"], "cancelled")
        count = len(self.http.calls)
        with self.assertRaises(ConnectorFailure) as gone:
            connector.poll_pairing()
        self.assertEqual(gone.exception.code, "no_pending_pairing")
        self.assertEqual(len(self.http.calls), count)

        prompt = start()
        self.approve_pairing(prompt, decision="deny")
        with self.assertRaises(ConnectorFailure) as denied:
            connector.poll_pairing()
        self.assertEqual(denied.exception.code, "pairing_denied")
        count = len(self.http.calls)
        with self.assertRaises(ConnectorFailure) as terminal:
            connector.poll_pairing()
        self.assertEqual(terminal.exception.code, "no_pending_pairing")
        self.assertEqual(len(self.http.calls), count)

        prompt = start()
        self.clock.advance(seconds=601)
        with self.assertRaises(ConnectorFailure) as expired:
            connector.poll_pairing()
        self.assertEqual(expired.exception.code, "pairing_expired")
        count = len(self.http.calls)
        with self.assertRaises(ConnectorFailure) as terminal:
            connector.poll_pairing()
        self.assertEqual(terminal.exception.code, "no_pending_pairing")
        self.assertEqual(len(self.http.calls), count)

        # A 429 from a race honours Retry-After and makes no further request early.
        rate_http = RateLimitedPairingHarness(self, self.runtime)
        rate_connector = self.connector("rate", transport=rate_http)
        prompt = rate_connector.start_pairing(ORIGIN, "限流设备", self.host_id())
        self.approve_pairing(prompt)
        rate_http.rate_once = True
        waiting = rate_connector.poll_pairing()
        self.assertEqual(waiting.retry_after, 7)
        after = len(rate_http.calls)
        self.assertEqual(rate_connector.poll_pairing().retry_after, 7)
        self.assertEqual(len(rate_http.calls), after)
        earlier = rate_connector.poll_pairing() if self.clock.value else None
        self.clock.advance(seconds=6)
        self.assertEqual(rate_connector.poll_pairing().retry_after, 1)
        self.assertEqual(len(rate_http.calls), after)
        self.clock.advance(seconds=1)
        registered = rate_connector.poll_pairing()
        self.assertEqual(registered.active_grants, 0)

    def test_connector_resend_cancels_old_request_before_creating_after_port_change(self):
        connector = self.connector()
        host_id = self.host_id()
        first_peer = property(
            lambda _self: ("192.0.2.10", 44100),
            lambda _self, _value: None,
        )
        second_peer = property(
            lambda _self: ("192.0.2.10", 44101),
            lambda _self, _value: None,
        )
        with mock.patch.object(server.MCPHTTPHandler, "client_address", first_peer, create=True):
            first = connector.start_pairing(ORIGIN, "合成设备", host_id)
        with mock.patch.object(server.MCPHTTPHandler, "client_address", second_peer, create=True):
            second = connector.start_pairing(ORIGIN, "合成设备", host_id)

        self.assertNotEqual(first.request_id, second.request_id)
        records = self.store.read().requests
        self.assertEqual(records[first.request_id]["status"], "cancelled")
        self.assertEqual(records[second.request_id]["status"], "pending")
        cancels = self.http.calls_to("/memory-connect/v1/requests/cancel")
        self.assertEqual(len(cancels), 1)
        self.assertTrue(cancels[0]["has_auth"])

    def test_distinct_connectors_sharing_endpoint_do_not_cancel_each_other(self):
        first_connector = self.connector(
            "first",
            creds=DurableTestCredentialStore(),
            profile_dir=self.root / "first-profile",
        )
        second_connector = self.connector(
            "second",
            creds=DurableTestCredentialStore(),
            profile_dir=self.root / "second-profile",
        )
        first = first_connector.start_pairing(
            ORIGIN,
            "设备 A",
            self.store.read().installation.installation_id,
        )
        self.approve_pairing(first)
        second = second_connector.start_pairing(
            ORIGIN,
            "设备 B",
            self.store.read().installation.installation_id,
        )
        records = self.store.read().requests
        self.assertEqual(records[first.request_id]["status"], "approved")
        self.assertEqual(records[second.request_id]["status"], "pending")
        self.assertEqual(records[first.request_id]["source_digest"], records[second.request_id]["source_digest"])

    def test_unconfirmed_resend_cancel_preserves_the_original_request(self):
        transport = CancelFailureHarness(self, self.runtime)
        connector = self.connector(
            "resend-failure",
            transport=transport,
            creds=DurableTestCredentialStore(),
            profile_dir=self.root / "resend-failure-profile",
        )
        host_id = self.host_id()
        first = connector.start_pairing(ORIGIN, "合成设备", host_id)
        transport.fail_cancel = True
        with self.assertRaises(ConnectorFailure) as unconfirmed:
            connector.start_pairing(ORIGIN, "合成设备", host_id)
        self.assertEqual(unconfirmed.exception.code, "service_unavailable")
        records = self.store.read().requests
        self.assertEqual(
            [key for key in records if key.startswith("req_")],
            [first.request_id],
        )
        self.assertEqual(records[first.request_id]["status"], "pending")
        self.assertEqual(len(transport.calls_to("/memory-connect/v1/pairings")), 1)

        # Once cancellation is confirmed, the replacement can be created.
        transport.fail_cancel = False
        second = connector.start_pairing(ORIGIN, "合成设备", host_id)
        records = self.store.read().requests
        self.assertEqual(records[first.request_id]["status"], "cancelled")
        self.assertEqual(records[second.request_id]["status"], "pending")
        self.assertEqual(len(transport.calls_to("/memory-connect/v1/pairings")), 2)

    def test_resend_accepts_only_confirmed_cancel_terminal_for_exact_request(self):
        host_id = self.host_id()
        cases = (
            ("accepted", 202, {"status": "pending"}),
            ("forbidden", 403, None),
            ("mismatched", 410, {"code": "pairing_expired", "request_id": "req_" + "x" * 32}),
            ("unauthorized", 401, {"code": "invalid_device_code"}),
            ("unavailable", 503, {"code": "service_unavailable"}),
        )
        for name, status, payload in cases:
            with self.subTest(name=name):
                transport = CancelFailureHarness(self, self.runtime)
                connector = self.connector(
                    name,
                    transport=transport,
                    creds=DurableTestCredentialStore(),
                    profile_dir=self.root / ("cancel-" + name),
                )
                first = connector.start_pairing(ORIGIN, "合成设备", host_id)
                self.approve_pairing(first)
                before_request_ids = set(self.store.read().requests)
                body = b"" if payload is None else json.dumps(payload).encode("utf-8")
                transport.fail_cancel = True
                transport.cancel_response = HTTPResponse(
                    status,
                    {"content-type": "application/json"},
                    body,
                )
                with self.assertRaises(ConnectorFailure):
                    connector.start_pairing(ORIGIN, "合成设备", host_id)
                records = self.store.read().requests
                self.assertEqual(records[first.request_id]["status"], "approved")
                self.assertEqual(set(records), before_request_ids)
                self.assertEqual(connector._pairing["request_id"], first.request_id)
                self.assertEqual(
                    len(transport.calls_to("/memory-connect/v1/pairings")),
                    1,
                )

    def test_confirmed_denial_allows_new_pairing_request(self):
        host_id = self.host_id()
        denied_transport = CancelFailureHarness(self, self.runtime)
        denied_connector = self.connector(
            "denied-terminal",
            transport=denied_transport,
            creds=DurableTestCredentialStore(),
            profile_dir=self.root / "cancel-denied-terminal",
        )
        first = denied_connector.start_pairing(ORIGIN, "合成设备", host_id)
        self.approve_pairing(first, decision="deny")
        second = denied_connector.start_pairing(ORIGIN, "合成设备", host_id)
        records = self.store.read().requests
        self.assertEqual(records[first.request_id]["status"], "denied")
        self.assertEqual(records[second.request_id]["status"], "pending")

    def test_resend_rejects_nonempty_204_and_error_field_only_terminal(self):
        host_id = self.host_id()
        cases = (
            ("null-204", 204, b"null"),
            ("object-204", 204, b"{}"),
            (
                "error-alias-410",
                410,
                json.dumps({"error": "pairing_expired", "request_id": "REQ_PLACEHOLDER"}).encode(),
            ),
        )
        for name, status, raw_body in cases:
            with self.subTest(name=name):
                transport = CancelFailureHarness(self, self.runtime)
                connector = self.connector(
                    name,
                    transport=transport,
                    creds=DurableTestCredentialStore(),
                    profile_dir=self.root / ("cancel-raw-" + name),
                )
                first = connector.start_pairing(ORIGIN, "合成设备", host_id)
                self.approve_pairing(first)
                body = raw_body.replace(b"REQ_PLACEHOLDER", first.request_id.encode())
                transport.fail_cancel = True
                transport.cancel_response = HTTPResponse(
                    status,
                    {"content-type": "application/json"},
                    body,
                )
                with self.assertRaises(ConnectorFailure):
                    connector.start_pairing(ORIGIN, "合成设备", host_id)
                records = self.store.read().requests
                self.assertEqual(records[first.request_id]["status"], "approved")
                self.assertEqual(connector._pairing["request_id"], first.request_id)
                self.assertEqual(
                    len(transport.calls_to("/memory-connect/v1/pairings")),
                    1,
                )

    def test_identity_change_before_cancel_preserves_request_and_host(self):
        connector = self.connector()
        host_id = self.host_id()
        first = connector.start_pairing(ORIGIN, "合成设备", host_id)
        self.approve_pairing(first)
        real_request = self.http.request
        host_calls = []
        cancel_calls = []

        def transport(method, url, **kwargs):
            if url.endswith("/host"):
                host_calls.append(url)
                if len(host_calls) == 2:
                    self.http.host_overrides[ORIGIN] = "ins_other_installation"
                    try:
                        return real_request(method, url, **kwargs)
                    finally:
                        self.http.host_overrides.clear()
            if url.endswith("/requests/cancel"):
                cancel_calls.append(url)
            return real_request(method, url, **kwargs)

        with mock.patch.object(self.http, "request", transport):
            with self.assertRaises(ConnectorFailure) as changed:
                connector.start_pairing(ORIGIN, "合成设备", host_id)
        self.assertIn(changed.exception.code, ("identity_changed", "identity_mismatch"))
        records = self.store.read().requests
        self.assertEqual(records[first.request_id]["status"], "approved")
        self.assertEqual(connector._pairing["request_id"], first.request_id)
        self.assertEqual(cancel_calls, [])
        self.assertEqual(len(self.http.calls_to("/memory-connect/v1/pairings")), 1)
        self.assertIn(connector.poll_pairing().device_id, self.store.read().devices)

    def test_cross_installation_profile_rebind_never_sends_old_pairing_credentials(self):
        connector = self.connector()
        first = connector.start_pairing(ORIGIN, "旧安装申请", self.host_id())
        self.approve_pairing(first)
        peer = self.connector()
        peer.start_pairing(ORIGIN, "临时申请", self.host_id())
        peer.cancel_pairing()

        other = ClientTestBase()
        other.setUp()
        self.addCleanup(other.doCleanups)
        rebound = self.connector(transport=other.http)
        rebound.start_pairing(ORIGIN, "另一安装", other.host_id())
        self.assertEqual(
            connector.profile_store.read()["devices"][connector.alias]["installation_id"],
            other.host_id(),
        )

        with mock.patch.object(connector, "transport", other.http):
            with self.assertRaises(ConnectorFailure) as changed:
                connector.cancel_pairing()
        self.assertEqual(changed.exception.code, "identity_changed")
        self.assertEqual(other.http.calls_to("/memory-connect/v1/requests/cancel"), [])
        self.assertEqual(self.store.read().requests[first.request_id]["status"], "approved")
        self.assertEqual(connector._pairing["request_id"], first.request_id)

    def test_grant_rejects_nonempty_null_204_and_retains_claim(self):
        connector = self.connector()
        self.register_connector(connector)
        request = connector.request_grant("codex", "Codex")
        real_request = self.http.request

        def transport(method, url, **kwargs):
            if url.endswith("/requests/cancel"):
                return HTTPResponse(204, {}, b"null")
            return real_request(method, url, **kwargs)

        with mock.patch.object(self.http, "request", transport):
            with self.assertRaises(ConnectorFailure):
                connector.cancel_grant(request.request_id)
        self.assertEqual(self.store.read().requests[request.request_id]["status"], "pending")
        self.assertIn(request.request_id, connector._pending_grants)

    def test_identity_change_address_recheck_and_redirect_block(self):
        connector = self.connector()
        registration = self.register_connector(connector)
        original_id = self.host_id()
        new_key = NEW_ORIGIN

        # Unconfirmed address change: no request at all to the new target.
        before = len(self.http.calls)
        with self.assertRaises(ConnectorFailure) as verify:
            connector.discover_host(new_key, recheck_address=False)
        self.assertEqual(verify.exception.code, "verification_required")
        self.assertEqual(len(self.http.calls), before)

        self.http.host_overrides[new_key] = "ins_replacement_device"
        before = len(self.http.calls)
        with self.assertRaises(ConnectorFailure) as changed:
            connector.confirm_address(
                new_key,
                expected_installation_id=original_id,
                recheck_address=True,
            )
        self.assertEqual(changed.exception.code, "identity_changed")
        new_calls = self.http.calls[before:]
        self.assertEqual([(c["origin"], c["path"], c["has_auth"]) for c in new_calls],
                         [(new_key, "/memory-connect/v1/host", False)])
        self.assertEqual(connector.status()["profile"]["origin"], ORIGIN)

        self.http.host_overrides[new_key] = original_id
        with self.assertRaises(ConnectorFailure) as wrong_expected:
            connector.confirm_address(
                new_key,
                expected_installation_id="ins_wrong_expected",
                recheck_address=True,
            )
        self.assertEqual(wrong_expected.exception.code, "identity_mismatch")

        before = len(self.http.calls)
        confirmed = connector.confirm_address(
            new_key,
            expected_installation_id=original_id,
            recheck_address=True,
        )
        self.assertEqual(confirmed["installation_id"], original_id)
        new_calls = self.http.calls[before:]
        self.assertEqual([(c["origin"], c["path"], c["has_auth"]) for c in new_calls],
                         [(new_key, "/memory-connect/v1/host", False)])
        self.assertEqual(connector.status()["profile"]["origin"], new_key)

        request = connector.request_grant("codex", "Codex")
        grant_calls = self.http.calls[-2:]
        self.assertEqual(
            [(c["origin"], c["path"], c["has_auth"]) for c in grant_calls],
            [(new_key, "/memory-connect/v1/host", False),
             (new_key, "/memory-connect/v1/grants", True)],
        )
        self.assertTrue(request.request_id)

        # Same-origin identity replacement blocks before any device/app credential is sent.
        self.http.host_overrides[new_key] = "ins_changed_at_same_address"
        before = len(self.http.calls)
        with self.assertRaises(ConnectorFailure) as same_origin:
            connector.request_grant("claude", "Claude Code")
        self.assertEqual(same_origin.exception.code, "identity_changed")
        after = self.http.calls[before:]
        self.assertEqual([(c["path"], c["has_auth"]) for c in after],
                         [("/memory-connect/v1/host", False)])
        self.http.host_overrides.pop(new_key)

        # A 302 is never followed, even for an authenticated control request.
        redirect_http = RuntimeHTTPSHarness(self, self.runtime)
        redirect_http.redirect_grants = True
        redirect_connector = self.connector(transport=redirect_http)
        with self.assertRaises(ConnectorFailure) as redirect:
            redirect_connector.request_grant("cursor", "Cursor")
        self.assertEqual(redirect.exception.code, "redirect_blocked")
        self.assertTrue(all(call["origin"] == NEW_ORIGIN for call in redirect_http.calls))
        self.assertTrue(any(call["path"] == "/memory-connect/v1/grants" for call in redirect_http.calls))


class ConnectorGrantTrialTests(ClientTestBase):
    def test_two_apps_share_device_independent_grants_and_trial_has_no_cache(self):
        connector = self.connector()
        registration = self.register_connector(connector)
        request_codex = connector.request_grant("codex", "Codex")
        self.assertNotIn("claim_code", request_codex.as_dict())
        self.assertNotIn("pdc_", self.state_text())

        waiting = connector.poll_grant(request_codex.request_id)
        self.assertEqual(waiting.retry_after, 5)
        calls_after_poll = len(self.http.calls)
        self.assertEqual(connector.poll_grant(request_codex.request_id).retry_after, 5)
        self.assertEqual(len(self.http.calls), calls_after_poll)
        preview = self.grants.owner_preview(
            self.owner, request_codex.request_id, item_ids=["p1", "p2"], duration_hours=24
        )
        self.grants.owner_decide(
            self.owner,
            request_codex.request_id,
            "approve",
            item_ids=["p1", "p2"],
            manifest_version=preview.manifest_version,
            preview_version=preview.preview_version,
            duration_hours=24,
            expected_epoch=preview.epoch,
        )
        codex_grant = connector.wait_for_grant(
            request_codex.request_id, max_wait_seconds=30, sleep=self.sleep
        )
        self.assertEqual(codex_grant.app_instance_id, "codex")

        _request_claude, claude_grant = self.issue_connector_grant(
            connector, "claude", "Claude Code", ("p3",)
        )
        devices = self.owner_service.list_devices(self.owner)["devices"]
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0]["device_id"], registration.device_id)
        self.assertEqual(len(self.store.read().devices), 1)
        self.assertEqual(len(self.store.read().grants), 2)
        codex_token = self.creds.get("app", "onemem:codex")
        claude_token = self.creds.get("app", "onemem:claude")
        self.assertTrue(codex_token and claude_token)
        self.assertNotEqual(codex_token, claude_token)
        state = self.state_text()
        for forbidden in (
            codex_token, claude_token, "claim_code", "优先使用简体中文。",
            "先给结论，再列风险。", "P4-HIDDEN",
        ):
            self.assertNotIn(forbidden, state)

        before_calls = len(self.http.calls)
        trial = connector.trial("codex")
        self.assertEqual(trial["status"], "ready")
        self.assertEqual([item["text"] for item in trial["items"]],
                         ["优先使用简体中文。", "先给结论，再列风险。"])
        self.assertEqual([item["ref"] for item in trial["items"]], ["p1", "p2"])
        self.assertNotIn("P4-HIDDEN", json.dumps(trial, ensure_ascii=False))
        self.assertNotIn("提交前先运行隔离测试。", json.dumps(trial, ensure_ascii=False))
        trial_calls = self.http.calls[before_calls:]
        methods = [
            json.loads(call["body"].decode("utf-8")).get("method")
            for call in trial_calls
            if call["path"] == "/memory-connect/mcp" and call["body"]
        ]
        self.assertEqual(methods, ["initialize", "tools/list", "tools/call"])
        self.assertEqual(trial_calls[-1]["request_kind"], "trial")
        detail = self.owner_service.device_detail(self.owner, registration.device_id)
        codex_application = next(
            item
            for item in detail["applications"]
            if item["grant_id"] == codex_grant.grant_id
        )
        self.assertIsNone(codex_application["last_agent_read_at"])
        events = self.owner_service.events(self.owner)["events"]
        self.assertEqual(
            [
                event["event"]
                for event in events
                if event["grant_id"] == codex_grant.grant_id
            ].count("bootstrap.trial"),
            1,
        )
        self.assertNotIn(
            "bootstrap.call",
            [
                event["event"]
                for event in events
                if event["grant_id"] == codex_grant.grant_id
            ],
        )
        evidence = connector.evidence()
        self.assertEqual(sum(e["kind"] == "trial_succeeded" for e in evidence), 1)
        self.assertEqual(sum(e["kind"] == "model_adopted" for e in evidence), 0)

        # Revoke A: no cached result or retry of old token; B remains independent.
        self.owner_service.revoke(
            self.owner,
            "grant",
            codex_grant.grant_id,
            epoch=self.store.read().epoch,
            request_id="op-client-revoke-codex-001",
        )
        before_revoked_calls = len(self.http.calls)
        with self.assertRaises(ConnectorFailure) as revoked:
            connector.trial("codex")
        self.assertEqual(revoked.exception.code, "grant_unavailable")
        self.assertNotIn("优先使用简体中文。", str(revoked.exception))
        self.assertIsNone(self.creds.get("app", "onemem:codex"))
        self.assertEqual(len([c for c in self.http.calls[before_revoked_calls:]
                              if c["path"] == "/memory-connect/mcp"]), 1)
        with self.assertRaises(ConnectorFailure) as no_token:
            connector.trial("codex")
        self.assertEqual(no_token.exception.code, "authorization_required")
        self.assertEqual(len([c for c in self.http.calls[before_revoked_calls:]
                              if c["path"] == "/memory-connect/mcp"]), 1)
        claude_trial = connector.trial("claude")
        self.assertEqual(claude_trial["status"], "ready")
        self.assertEqual([item["text"] for item in claude_trial["items"]],
                         ["提交前先运行隔离测试。"])
        status = connector.status()
        by_app = {app["app_instance_id"]: app for app in status["apps"]}
        self.assertEqual(by_app["codex"]["status"], "authorization_required")
        self.assertEqual(by_app["claude"]["status"], "active")

        # Denying a renewal preserves the existing valid app token.
        renewal = connector.request_grant("claude", "Claude Code")
        self.grants.owner_decide(self.owner, renewal.request_id, "deny")
        with self.assertRaises(ConnectorFailure) as denied:
            connector.poll_grant(renewal.request_id)
        self.assertEqual(denied.exception.code, "grant_denied")
        self.assertEqual(self.creds.get("app", "onemem:claude"), claude_token)
        self.assertEqual(connector.trial("claude")["status"], "ready")

        # Cancelling a pending request is public only and creates no credential.
        pending = connector.request_grant("codex", "Codex")
        self.assertEqual(connector.cancel_grant(pending.request_id)["status"], "cancelled")
        self.assertIsNone(self.creds.get("app", "onemem:codex"))
        self.assertEqual(connector.status()["pending_grants"], [])
        self.assertEqual(
            self.store.read().requests[pending.request_id]["status"], "cancelled"
        )
        self.assertTrue(connector.status()["persistent_config_supported"])

    def test_connection_alias_evidence_and_abandon_orphan_handoff(self):
        connector = self.connector()
        self.register_connector(connector)
        request, issued = self.issue_connector_grant(connector, "claude", "Claude Code", ("p3",))
        connector.bind_connection("onemem-claude", "claude")
        duplicate = connector.request_grant("codex", "Codex")
        self.approve_grant(connector, duplicate, ("p1",))
        with self.assertRaises(ConnectorFailure) as occupied:
            connector.bind_connection("onemem-claude", "codex")
        self.assertEqual(occupied.exception.code, "alias_in_use")

        connector.mark_config_applied("onemem-claude")
        counts = connector.status()["evidence_counts"]
        self.assertEqual(counts["app_requested"], 2)
        self.assertEqual(counts["trial_succeeded"], 0)
        self.assertEqual(counts["config_applied"], 1)
        self.assertEqual(counts["model_adopted"], 0)
        connector.trial("claude")
        self.assertEqual(connector.status()["evidence_counts"]["trial_succeeded"], 1)
        self.assertEqual(connector.status()["evidence_counts"]["model_adopted"], 0)
        self.assertTrue(connector.record_model_adoption(
            "onemem-claude", session_id="manual-new-session-1", adopted=True
        ))
        counts = connector.status()["evidence_counts"]
        self.assertEqual(counts["model_adopted"], 1)
        self.assertEqual(counts["trial_succeeded"], 1)
        with self.assertRaises(ConnectorFailure) as applied:
            connector.abandon_setup("claude", connection_alias="onemem-claude")
        self.assertEqual(applied.exception.code, "abandon_unsupported")

        # A second un-applied connection can be abandoned and yields an owner revoke handoff.
        connector.bind_connection("onemem-codex", "codex")
        self.assertTrue(self.creds.get("app", "onemem:codex"))
        codex_grant_id = next(
            app["grant_id"] for app in connector.status()["apps"]
            if app["app_instance_id"] == "codex"
        )
        abandoned = connector.abandon_setup("codex", connection_alias="onemem-codex")
        self.assertFalse(abandoned["cancelled_pending"])
        self.assertEqual(abandoned["orphan"]["grant_id"], codex_grant_id)
        self.assertIsNone(self.creds.get("app", "onemem:codex"))
        self.assertTrue(connector.status()["orphans"])
        # The connector cannot self-revoke a consumed grant; the trusted owner still can.
        orphan_id = abandoned["orphan"]["grant_id"]
        self.assertIn(orphan_id, self.store.read().grants)
        self.assertTrue(self.owner_service.revoke(
            self.owner, "grant", orphan_id, epoch=self.store.read().epoch,
            request_id="op-owner-revoke-orphan-001",
        )["invalidated_grant_count"])
        self.assertEqual(connector.clear_orphan(orphan_id)["removed"], True)
        self.assertEqual(connector.status()["orphans"], [])

        # The public cancel route cancels a pending grant and creates no orphan.
        pending = connector.request_grant("cursor", "Cursor")
        result = connector.abandon_setup("cursor", connection_alias="onemem-cursor")
        self.assertTrue(result["cancelled_pending"])
        self.assertIsNone(result["orphan"])
        self.assertEqual(self.store.read().requests[pending.request_id]["status"], "cancelled")


class StdioRelayTests(ClientTestBase):
    def test_stdio_relay_exposes_only_memory_bootstrap_and_drops_all_content_on_revoke(self):
        connector = self.connector()
        self.register_connector(connector)
        _request, issued = self.issue_connector_grant(
            connector, "codex", "Codex", ("p1", "p2")
        )
        connector.bind_connection("onemem-codex", "codex")
        relay = Connector.for_connection(
            "onemem-codex",
            transport=self.http,
            profile_dir=self.profile_dir,
            credential_store=self.creds,
            clock=self.clock,
            sleep=self.sleep,
        )
        lines = [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2024-11-05", "capabilities": {},
                "clientInfo": {"name": "fixture-client", "version": "1"},
            }}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "memory_bootstrap", "arguments": {},
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "memory_upsert", "arguments": {},
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
                "name": "memory_bootstrap", "arguments": {"scope": "global"},
            }}),
            "{invalid",
        ]
        out = StringIO()
        before_calls = len(self.http.calls)
        self.assertEqual(stdio_bridge(relay, stdin=StringIO("\n".join(lines) + "\n"), stdout=out), 0)
        responses = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([item.get("id") for item in responses], [1, 2, 3, 4, 5, None])
        self.assertEqual(responses[0]["result"]["serverInfo"]["name"], "onemem-restricted-mcp")
        self.assertEqual([tool["name"] for tool in responses[1]["result"]["tools"]],
                         ["memory_bootstrap"])
        structured = responses[2]["result"]["structuredContent"]
        self.assertEqual(structured["status"], "ready")
        self.assertEqual([item["ref"] for item in structured["items"]], ["p1", "p2"])
        self.assertNotIn("P4-HIDDEN", json.dumps(responses, ensure_ascii=False))
        self.assertEqual(responses[3]["error"]["code"], -32601)
        self.assertEqual(responses[4]["error"]["code"], -32602)
        self.assertEqual(responses[5]["error"]["code"], -32700)

        mcp_bodies = [
            json.loads(call["body"].decode("utf-8"))
            for call in self.http.calls[before_calls:]
            if call["path"] == "/memory-connect/mcp" and call["body"]
        ]
        forwarded_tools = [
            msg.get("params", {}).get("name")
            for msg in mcp_bodies
            if msg.get("method") == "tools/call"
        ]
        self.assertEqual(forwarded_tools, ["memory_bootstrap"])

        self.owner_service.revoke(
            self.owner, "grant", issued.grant_id, epoch=self.store.read().epoch,
            request_id="op-relay-revoke-codex-001",
        )
        revoked_out = StringIO()
        stdio_bridge(
            relay,
            stdin=StringIO(
                json.dumps({"jsonrpc": "2.0", "id": 6, "method": "initialize", "params": {}}) + "\n"
            ),
            stdout=revoked_out,
        )
        revoked = json.loads(revoked_out.getvalue())
        self.assertEqual(revoked["error"]["code"], -32001)
        self.assertIn("已撤销或失效", revoked["error"]["message"])
        self.assertNotIn("优先使用简体中文。", revoked_out.getvalue())

        entry = connector_entry("onemem-codex")
        self.assertEqual(entry["args"][-3:], ["stdio", "--alias", "onemem-codex"])
        serialized = json.dumps(entry)
        for forbidden in ("MEMORY_", "WEKNORA_", "mmcp_", "https://", "device_token"):
            self.assertNotIn(forbidden, serialized)
        self.assertEqual(set(entry), {"command", "args"})

    def test_stdio_bridge_rejects_oversized_lines_and_keeps_serving(self):
        connector = mock.Mock()
        connector.relay_message.return_value = {
            "jsonrpc": "2.0", "id": 2, "result": {"tools": []},
        }
        payload = "{" + "x" * (17 * 1024) + "}\n" + json.dumps({
            "jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {},
        }) + "\n"
        output = StringIO()
        self.assertEqual(stdio_bridge(connector, stdin=StringIO(payload), stdout=output), 0)
        responses = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([item.get("id") for item in responses], [None, 2])
        self.assertEqual(responses[0]["error"]["code"], -32600)
        self.assertEqual(responses[1]["result"], {"tools": []})
        connector.relay_message.assert_called_once()

    def test_cli_validates_port_and_missing_profile_without_leaking_details(self):
        with tempfile.TemporaryDirectory() as tmp:
            error = StringIO()
            with mock.patch("sys.stderr", error):
                code = onemem_connector.main([
                    "ui", "--port", "70000", "--no-open", "--profile-dir", tmp,
                ])
            self.assertEqual(code, 1)
            self.assertIn("端口", error.getvalue())

            error = StringIO()
            with mock.patch("sys.stderr", error):
                code = onemem_connector.main([
                    "stdio", "--alias", "missing", "--profile-dir", tmp,
                ])
            self.assertEqual(code, 1)
            self.assertIn("未找到对应的本地连接别名", error.getvalue())
            self.assertNotIn("Traceback", error.getvalue())

            captured = {}

            def capture(connector, **kwargs):
                captured["connector"] = connector
                captured["kwargs"] = kwargs
                return 0

            with mock.patch("onemem_console.client_connect.serve_client_connect", side_effect=capture):
                code = onemem_connector.main([
                    "ui", "--profile-dir", tmp, "--no-open",
                ])
            self.assertEqual(code, 0)
            self.assertFalse(captured["connector"].persistent_config_supported)
            self.assertEqual(captured["kwargs"]["port"], 0)

    def test_restart_with_missing_app_credential_fails_closed(self):
        connector = self.connector()
        self.register_connector(connector)
        _request, issued = self.issue_connector_grant(
            connector, "codex", "Codex", ("p1", "p2")
        )
        connector.bind_connection("onemem-codex", "codex")
        connector.mark_config_applied("onemem-codex")

        after_restart = MemoryCredentialStore()
        after_restart.set("device", "onemem", self.creds.get("device", "onemem"))
        restarted = Connector.for_connection(
            "onemem-codex",
            transport=self.http,
            profile_dir=self.profile_dir,
            credential_store=after_restart,
            clock=self.clock,
            sleep=self.sleep,
        )
        output = StringIO()
        stdio_bridge(
            restarted,
            stdin=StringIO(json.dumps({
                "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {},
            }) + "\n"),
            stdout=output,
        )
        response = json.loads(output.getvalue())
        self.assertEqual(response["error"]["code"], -32001)
        self.assertIn("尚未取得有效授权", response["error"]["message"])
        self.assertNotIn("优先使用简体中文。", output.getvalue())
        self.assertNotIn(issued.grant_id, output.getvalue())


class ConnectorIsolationTests(unittest.TestCase):
    def test_connector_import_and_missing_profile_cli_never_import_sqlite(self):
        script = """
import sys

def audit(event, args):
    if event == "import" and args and args[0] in ("sqlite3", "_sqlite3"):
        raise RuntimeError("sqlite import blocked")

sys.addaudithook(audit)
sys.path.insert(0, sys.argv[1])
import onemem_connector
raise SystemExit(onemem_connector.main([
    "stdio", "--alias", "missing", "--profile-dir", sys.argv[2],
]))
"""
        with tempfile.TemporaryDirectory() as tmp:
            completed = subprocess.run(
                [
                    sys.executable, "-I", "-B", "-S", "-X", "utf8",
                    "-c", script, str(ROOT / "src"), tmp,
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=15,
            )
        self.assertEqual(completed.returncode, 1)
        self.assertIn("未找到对应的本地连接别名", completed.stderr)
        self.assertNotIn("sqlite import blocked", completed.stderr)
        self.assertNotIn("Traceback", completed.stderr)


class RemoteConfigPlannerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        patch = mock.patch.dict(os.environ, {
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "CODEX_HOME": str(self.home / ".codex"),
            "MEMORY_DATA_DIR": str(self.home / "data"),
        })
        patch.start()
        self.addCleanup(patch.stop)
        self.clock = [0.0]
        self.planner = RemoteConfigPlanner(
            connector_script=ROOT / "src/onemem_connector.py",
            clock=lambda: self.clock[0],
        )

    def path(self, client):
        return {
            "cursor": self.home / ".cursor/mcp.json",
            "claude": self.home / ".claude.json",
            "workbuddy": self.home / ".workbuddy/mcp.json",
            "codex": self.home / ".codex/config.toml",
        }[client]

    def write_json(self, client, data):
        path = self.path(client)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def test_preview_and_commit_preserve_other_entries_and_config_has_alias_only(self):
        path = self.write_json("cursor", {
            "setting": 42,
            "mcpServers": {"other": {"command": "other-server", "args": ["x"]}},
        })
        original = path.read_bytes()
        plan = self.planner.preview("cursor", "onemem-codex")
        self.assertEqual(plan["state"], "new")
        self.assertTrue(plan["can_apply"])
        self.assertTrue(plan["backup"])
        self.assertEqual(plan["file"], "~/.cursor/mcp.json")
        self.assertEqual(plan["affects"], {
            "scope": "all_projects", "remote_only": True, "new_database": False,
            "switches_local_config": False, "starts_capture": False,
        })
        self.assertEqual(plan["entry"]["args"][-3:], ["stdio", "--alias", "onemem-codex"])
        serialized = json.dumps(plan, ensure_ascii=False)
        for forbidden in ("mmcp_", "pdc_", "onemem_connector", "https://",
                          "MEMORY_DB_PATH", "WEKNORA", "Authorization"):
            if forbidden == "onemem_connector":
                self.assertIn("onemem_connector.py", serialized)
            else:
                self.assertNotIn(forbidden, serialized)
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse(list(path.parent.glob("*.bak")))

        with self.assertRaises(ValueError):
            self.planner.commit("cursor", "onemem-codex", plan["ticket"], confirm=1)
        self.assertEqual(path.read_bytes(), original)
        result = self.planner.commit("cursor", "onemem-codex", plan["ticket"], confirm=True)
        self.assertTrue(result["applied"])
        backup = path.parent / result["backup"]
        self.assertEqual(backup.read_bytes(), original)
        updated = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(updated["setting"], 42)
        self.assertIn("other", updated["mcpServers"])
        entry = updated["mcpServers"]["onemem-codex"]
        self.assertEqual(entry["args"][-3:], ["stdio", "--alias", "onemem-codex"])
        self.assertNotIn("env", entry)
        self.assertNotIn("https://", path.read_text(encoding="utf-8"))
        self.assertNotIn("mmcp_", path.read_text(encoding="utf-8"))

        already = self.planner.preview("cursor", "onemem-codex")
        self.assertEqual(already["state"], "configured")
        self.assertIsNone(already["ticket"])
        self.assertFalse(already["can_apply"])
        with self.assertRaises(ValueError):
            self.planner.commit("cursor", "onemem-codex", already["ticket"], confirm=True)

    def test_same_name_conflicts_duplicate_alias_and_local_coexistence(self):
        path = self.write_json("cursor", {
            "mcpServers": {
                "onemem-codex": {"command": "/tmp/not-onemem.py", "args": []},
            }
        })
        original = path.read_bytes()
        with self.assertRaises(console.Issue) as conflict:
            self.planner.preview("cursor", "onemem-codex")
        self.assertIn("同名连接不属于", str(conflict.exception))
        self.assertEqual(path.read_bytes(), original)

        local_entry = {
            "command": sys.executable,
            "args": ["-B", str(ROOT / "src/server.py"), "--env-file", str(self.home / ".env")],
            "env": {"MEMORY_DB_PATH": str(self.home / "local.db")},
        }
        local = self.write_json("cursor", {
            "mcpServers": {"onemem": local_entry},
        })
        plan = self.planner.preview("cursor", "onemem-work")
        self.assertTrue(plan["local_onemem_present"])
        self.assertEqual(plan["existing_count"], 2)
        self.planner.commit("cursor", "onemem-work", plan["ticket"], confirm=True)
        data = json.loads(local.read_text(encoding="utf-8"))
        self.assertEqual(data["mcpServers"]["onemem"], local_entry)
        self.assertIn("onemem-work", data["mcpServers"])

        duplicate = self.write_json("claude", {
            "mcpServers": {
                "first": connector_entry("shared-alias", connector_script=ROOT / "src/onemem_connector.py"),
                "second": connector_entry("shared-alias", connector_script=ROOT / "src/onemem_connector.py"),
            }
        })
        duplicate_original = duplicate.read_bytes()
        with self.assertRaises(console.Issue) as used:
            self.planner.preview("claude", "shared-alias")
        self.assertIn("已被其他条目使用", str(used.exception))
        self.assertEqual(duplicate.read_bytes(), duplicate_original)

    def test_existing_remote_alias_can_only_be_replaced_with_backup(self):
        old_entry = connector_entry("onemem-codex", connector_script=ROOT / "src/onemem_connector.py")
        old_entry["command"] = "/old/python"
        path = self.write_json("cursor", {"mcpServers": {"onemem-codex": old_entry}})
        original = path.read_bytes()
        plan = self.planner.preview("cursor", "onemem-codex")
        self.assertEqual(plan["state"], "replace")
        self.assertTrue(plan["backup"])
        result = self.planner.commit("cursor", "onemem-codex", plan["ticket"], confirm=True)
        self.assertEqual((path.parent / result["backup"]).read_bytes(), original)
        updated = json.loads(path.read_text(encoding="utf-8"))
        self.assertNotEqual(updated["mcpServers"]["onemem-codex"]["command"], "/old/python")

    def test_external_edit_after_preview_is_never_overwritten(self):
        path = self.write_json("cursor", {"mcpServers": {}})
        plan = self.planner.preview("cursor", "onemem-codex")
        edited = {"mcpServers": {"external": {"command": "edited-by-user"}}}
        path.write_text(json.dumps(edited), encoding="utf-8")
        edited_bytes = path.read_bytes()
        with self.assertRaises(console.Issue) as changed:
            self.planner.commit("cursor", "onemem-codex", plan["ticket"], confirm=True)
        self.assertIn("配置发生变化", str(changed.exception))
        self.assertEqual(path.read_bytes(), edited_bytes)
        self.assertFalse(list(path.parent.glob("*.bak")))

    def test_sensitive_original_config_aborts_before_backup_or_write(self):
        for payload in (
            {"mcpServers": {"other": {"env": {"WEKNORA_API_KEY": "synthetic-secret-1234567890"}}}},
            {"mcpServers": {"other": {"env": {"client_secret": "short"}}}},
            {"mcpServers": {"other": {"http_headers": {
                "Authorization": "Bearer synthetic-value-1234567890"
            }}}},
        ):
            path = self.write_json("cursor", payload)
            original = path.read_bytes()
            with self.subTest(payload=payload), self.assertRaises(console.Issue) as blocked:
                self.planner.preview("cursor", "onemem-codex")
            self.assertIn("可能包含密钥", str(blocked.exception))
            self.assertEqual(path.read_bytes(), original)
            self.assertFalse(list(path.parent.glob("*.bak")))

    def test_save_failure_keeps_original_and_ticket_expiry_requires_new_preview(self):
        path = self.write_json("cursor", {"mcpServers": {}})
        original = path.read_bytes()
        plan = self.planner.preview("cursor", "onemem-codex")
        with mock.patch("onemem_console.remote_config.clients._save", side_effect=OSError):
            with self.assertRaises(console.Issue) as failed:
                self.planner.commit("cursor", "onemem-codex", plan["ticket"], confirm=True)
        self.assertIn("原文件已保留", str(failed.exception))
        self.assertEqual(path.read_bytes(), original)

        plan = self.planner.preview("cursor", "onemem-codex")
        self.clock[0] += 301
        with self.assertRaises(console.Issue) as expired:
            self.planner.commit("cursor", "onemem-codex", plan["ticket"], confirm=True)
        self.assertIn("过期", str(expired.exception))
        self.assertEqual(path.read_bytes(), original)

    @unittest.skipUnless(sys.version_info >= (3, 11), "tomllib in current runtime")
    @unittest.skipUnless(importlib.util.find_spec("tomllib"), "Codex TOML requires Python 3.11+")
    def test_codex_toml_preserves_comments_and_rejects_secret_backup(self):
        import tomllib
        path = self.path("codex")
        path.parent.mkdir(parents=True, exist_ok=True)
        original_text = (
            "# keep this comment\n"
            "[features]\nfixture = true\n"
            "[mcp_servers.existing]\ncommand = \"existing\"\n"
            "args = [\"--safe\"]\n"
        )
        path.write_text(original_text, encoding="utf-8")
        original = path.read_bytes()
        plan = self.planner.preview("codex", "onemem-codex")
        self.assertEqual(plan["state"], "new")
        result = self.planner.commit("codex", "onemem-codex", plan["ticket"], confirm=True)
        self.assertEqual((path.parent / result["backup"]).read_bytes(), original)
        text = path.read_text(encoding="utf-8")
        self.assertIn("# keep this comment", text)
        parsed = tomllib.loads(text)
        self.assertEqual(parsed["features"], {"fixture": True})
        self.assertEqual(parsed["mcp_servers"]["existing"], {"command": "existing", "args": ["--safe"]})
        entry = parsed["mcp_servers"]["onemem-codex"]
        self.assertEqual(entry["args"][-3:], ["stdio", "--alias", "onemem-codex"])
        self.assertNotIn("env", entry)
        for forbidden in ("MEMORY_", "WEKNORA_", "mmcp_", "https://"):
            self.assertNotIn(forbidden, text)

        path.write_text(
            original_text + '\n[other]\napi_key = "synthetic-secret-1234567890"\n',
            encoding="utf-8",
        )
        secret_original = path.read_bytes()
        with self.assertRaises(console.Issue) as blocked:
            self.planner.preview("codex", "onemem-claude")
        self.assertIn("可能包含密钥", str(blocked.exception))
        self.assertEqual(path.read_bytes(), secret_original)


class ClientConnectConsoleTests(ClientTestBase):
    def setUp(self):
        super().setUp()
        self.client_paths = {
            "codex": self.root / "client-configs/config.toml",
            "claude": self.root / "client-configs/claude.json",
            "cursor": self.root / "client-configs/cursor.json",
            "workbuddy": self.root / "client-configs/workbuddy.json",
        }
        self.connector_instance = self.connector("work")
        self.planner = RemoteConfigPlanner(
            path_resolver=lambda client: self.client_paths[client],
            connector_script=ROOT / "src/onemem_connector.py",
        )
        self.console = ClientConnectConsole(self.connector_instance, planner=self.planner)

    def register_console(self):
        discovered = self.console.call("client_discover", {"url": ORIGIN, "recheck_address": False})
        prompt = self.console.call("client_pair", {
            "url": ORIGIN,
            "device_label": "公司电脑",
            "expected_installation_id": discovered["host"]["installation_id"],
            "recheck_address": False,
        })
        view = self.pairing.owner_lookup(self.owner, prompt["user_code"], source="client-console-owner")
        self.pairing.owner_decide(
            self.owner, prompt["request_id"], prompt["user_code"], "approve",
            expected_epoch=view.epoch, source="client-console-owner",
        )
        return self.console.call("client_poll_pairing", {})

    def issue_console(self, client, label, item_ids):
        request = self.console.call("client_request_grant", {"client": client})
        preview = self.grants.owner_preview(
            self.owner, request["request_id"], item_ids=list(item_ids), duration_hours=24
        )
        self.grants.owner_decide(
            self.owner,
            request["request_id"],
            "approve",
            item_ids=list(item_ids),
            manifest_version=preview.manifest_version,
            preview_version=preview.preview_version,
            duration_hours=24,
            expected_epoch=preview.epoch,
        )
        return self.console.call("client_poll_grant", {"request_id": request["request_id"]})

    def test_session_status_assets_and_host_console_isolation(self):
        session = self.console.call("client_session", {})
        self.assertEqual(session["mode"], "connector")
        self.assertEqual(session["alias"], "work")
        self.assertTrue(session["persistent_config_supported"])
        self.assertTrue(session["csrf"])
        self.assertEqual([item["client"] for item in session["supported_clients"]],
                         ["codex", "claude", "cursor", "workbuddy"])
        status = self.console.call("client_status", {})
        self.assertFalse(status["registered"])
        serialized = json.dumps([session, status], ensure_ascii=False)
        for forbidden in ("优先使用简体中文。", "先给结论", "P4-HIDDEN", "mmcp_", "pdc_"):
            self.assertNotIn(forbidden, serialized)
        self.assertIn("/", self.console.assets)
        self.assertNotIn("/app.js", self.console.assets)
        html = self.console.assets["/"][0].decode("utf-8")
        js = self.console.assets["/client-connect.js"][0].decode("utf-8")
        self.assertNotIn("innerHTML", js)
        self.assertNotIn("SQLite", html)
        self.assertNotIn("WeKnora", html)
        self.assertNotIn("模拟审批", html + js)
        self.assertIn("不会新建数据库", html)
        self.assertIn("textContent", js)

        host = console.Console(
            server,
            {"MEMORY_BACKEND": "sqlite", "MEMORY_DB_PATH": str(self.root / "unused.db")},
            writable=True,
            env_file=self.root / "unused.env",
            connect_owner=self.owner_service,
        )
        with self.assertRaises(PermissionError):
            host.call("client_session", {})

    def test_full_flow_config_preview_external_edit_commit_and_evidence(self):
        registered = self.register_console()
        self.assertEqual(registered["status"], "registered")
        self.assertEqual(registered["active_grants"], 0)
        issued = self.issue_console("cursor", "Cursor", ("p1", "p2"))
        self.assertEqual(issued["status"], "issued")
        self.assertNotIn("优先使用简体中文。", json.dumps(self.console.call("client_status", {}), ensure_ascii=False))
        trial = self.console.call("client_trial", {"client": "cursor"})
        self.assertEqual(trial["status"], "ready")
        self.assertEqual([item["text"] for item in trial["items"]],
                         ["优先使用简体中文。", "先给结论，再列风险。"])
        self.assertNotIn("P4-HIDDEN", json.dumps(trial, ensure_ascii=False))
        self.assertNotIn("提交前先运行隔离测试。", json.dumps(trial, ensure_ascii=False))

        plan = self.console.call("client_preview_config", {
            "client": "cursor", "alias": "onemem-cursor",
        })
        self.assertEqual(plan["state"], "new")
        self.assertTrue(plan["ticket"])
        self.assertFalse(self.client_paths["cursor"].exists())
        self.assertEqual(plan["entry"]["args"][-3:], ["stdio", "--alias", "onemem-cursor"])
        for forbidden in ("优先使用简体中文。", "mmcp_", "pdc_", "https://", "MEMORY_DB_PATH"):
            self.assertNotIn(forbidden, json.dumps(plan, ensure_ascii=False))

        self.client_paths["cursor"].parent.mkdir(parents=True, exist_ok=True)
        self.client_paths["cursor"].write_text(
            json.dumps({"mcpServers": {"external": {"command": "edited"}}}, indent=2),
            encoding="utf-8",
        )
        edited = self.client_paths["cursor"].read_bytes()
        with self.assertRaises(console.Issue) as stale:
            self.console.call("client_commit_config", {
                "client": "cursor", "alias": "onemem-cursor",
                "ticket": plan["ticket"], "confirm": True,
            })
        self.assertIn("配置发生变化", str(stale.exception))
        self.assertEqual(self.client_paths["cursor"].read_bytes(), edited)

        plan = self.console.call("client_preview_config", {
            "client": "cursor", "alias": "onemem-cursor",
        })
        result = self.console.call("client_commit_config", {
            "client": "cursor", "alias": "onemem-cursor",
            "ticket": plan["ticket"], "confirm": True,
        })
        self.assertTrue(result["applied"])
        self.assertTrue((self.client_paths["cursor"].parent / result["backup"]).is_file())
        data = json.loads(self.client_paths["cursor"].read_text(encoding="utf-8"))
        self.assertIn("external", data["mcpServers"])
        self.assertEqual(data["mcpServers"]["onemem-cursor"]["args"][-3:],
                         ["stdio", "--alias", "onemem-cursor"])
        self.assertNotIn("https://", self.client_paths["cursor"].read_text(encoding="utf-8"))
        state_text = self.state_text()
        self.assertNotIn(self.creds.get("app", "work:cursor"), state_text)
        self.assertNotIn("优先使用简体中文。", state_text)
        counts = self.console.call("client_status", {})["evidence_counts"]
        self.assertEqual(counts, {
            "app_requested": 1, "config_applied": 1,
            "trial_succeeded": 1, "model_adopted": 0,
        })
        configured = self.console.call("client_preview_config", {
            "client": "cursor", "alias": "onemem-cursor",
        })
        self.assertEqual(configured["state"], "configured")
        self.assertIsNone(configured["ticket"])
        self.assertEqual(
            self.console.call("client_status", {})["evidence_counts"]["config_applied"],
            1,
        )

        # A configured file can recover the alias binding if local metadata was lost.
        self.connector_instance.profile_store.update(
            lambda state: state["connections"].pop("onemem-cursor")
        )
        self.console.call("client_preview_config", {
            "client": "cursor", "alias": "onemem-cursor",
        })
        self.assertIn(
            "onemem-cursor",
            [item["alias"] for item in self.console.call("client_status", {})["connections"]],
        )
        self.assertTrue(self.connector_instance.record_model_adoption(
            "onemem-cursor", session_id="manual-console-session", adopted=True
        ))
        counts = self.console.call("client_status", {})["evidence_counts"]
        self.assertEqual(counts["model_adopted"], 1)
        self.assertEqual(counts["config_applied"], 1)

        relay = Connector.for_connection(
            "onemem-cursor",
            transport=self.http,
            profile_dir=self.profile_dir,
            credential_store=self.creds,
            clock=self.clock,
            sleep=self.sleep,
        )
        result = relay.relay_message({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "memory_bootstrap", "arguments": {}},
        })
        self.assertEqual(result["result"]["structuredContent"]["status"], "ready")

    def test_cancel_setup_clears_local_credential_and_hands_orphan_to_owner(self):
        self.register_console()
        pending = self.console.call("client_request_grant", {"client": "cursor"})
        cancelled = self.console.call("client_cancel_setup", {
            "client": "cursor", "alias": "onemem-cursor",
        })
        self.assertTrue(cancelled["cancelled_pending"])
        self.assertIsNone(cancelled["orphan"])
        self.assertEqual(self.store.read().requests[pending["request_id"]]["status"], "cancelled")
        self.assertIsNone(self.creds.get("app", "work:cursor"))

        issued = self.issue_console("cursor", "Cursor", ("p1",))
        issued_token = self.creds.get("app", "work:cursor")
        plan = self.console.call("client_preview_config", {
            "client": "cursor", "alias": "onemem-cursor",
        })
        self.assertTrue(plan["ticket"])
        self.assertFalse(self.client_paths["cursor"].exists())
        abandoned = self.console.call("client_cancel_setup", {
            "client": "cursor", "alias": "onemem-cursor",
        })
        self.assertFalse(abandoned["cancelled_pending"])
        self.assertEqual(abandoned["orphan"]["grant_id"], issued["grant_id"])
        self.assertIn("可信端", abandoned["message"])
        self.assertIsNone(self.creds.get("app", "work:cursor"))
        self.assertFalse(self.client_paths["cursor"].exists())
        self.assertIn(issued["grant_id"], self.store.read().grants)
        self.console.call("client_clear_orphan", {"grant_id": issued["grant_id"]})
        self.assertEqual(self.console.call("client_status", {})["orphans"], [])
        # The trusted host retains the actual owner revoke action.
        self.owner_service.revoke(
            self.owner, "grant", issued["grant_id"], epoch=self.store.read().epoch,
            request_id="op-owner-revoke-client-orphan-001",
        )
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(issued_token)

    def test_session_only_credentials_disable_persistent_config_but_trial_stays_available(self):
        session_store = MemoryCredentialStore()
        connector = self.connector("session-only", creds=session_store)
        client_console = ClientConnectConsole(connector, planner=self.planner)
        discovered = client_console.call("client_discover", {"url": ORIGIN, "recheck_address": False})
        prompt = client_console.call("client_pair", {
            "url": ORIGIN, "device_label": "临时设备",
            "expected_installation_id": discovered["host"]["installation_id"],
            "recheck_address": False,
        })
        view = self.pairing.owner_lookup(self.owner, prompt["user_code"], source="session-owner")
        self.pairing.owner_decide(
            self.owner, prompt["request_id"], prompt["user_code"], "approve",
            expected_epoch=view.epoch, source="session-owner",
        )
        client_console.call("client_poll_pairing", {})
        request = client_console.call("client_request_grant", {"client": "codex"})
        preview = self.grants.owner_preview(
            self.owner, request["request_id"], item_ids=["p1"], duration_hours=24
        )
        self.grants.owner_decide(
            self.owner, request["request_id"], "approve", item_ids=["p1"],
            manifest_version=preview.manifest_version,
            preview_version=preview.preview_version,
            duration_hours=24, expected_epoch=preview.epoch,
        )
        client_console.call("client_poll_grant", {"request_id": request["request_id"]})
        status = client_console.call("client_status", {})
        self.assertFalse(status["persistent_config_supported"])
        self.assertEqual(client_console.call("client_trial", {"client": "codex"})["status"], "ready")
        with self.assertRaises(console.ConnectIssue) as blocked:
            client_console.call("client_preview_config", {
                "client": "cursor", "alias": "onemem-codex",
            })
        self.assertEqual((blocked.exception.status, blocked.exception.code),
                         (409, "credentials_required"))
        self.assertIn("受保护凭据存储不可用", str(blocked.exception))

    def test_client_http_session_csrf_and_no_store(self):
        token = "client-console-token"
        app = self.console
        server_obj = SimpleNamespace(
            authority="127.0.0.1:3799",
            auth=("Bearer " + token).encode(),
            app=app,
            expires=time.monotonic() + 60,
        )

        def post(action, payload, *, auth=token, csrf=None, method="POST"):
            handler = object.__new__(console.Handler)
            handler.server = server_obj
            handler.headers = Message()
            fields = {
                "Host": "127.0.0.1:3799",
                "Origin": "http://127.0.0.1:3799",
                "Authorization": "Bearer " + auth if auth else "",
                "Content-Type": "application/json",
                "Content-Length": str(len(payload)),
            }
            if csrf is not None:
                fields["X-OneMem-CSRF"] = csrf
            for key, value in fields.items():
                handler.headers[key] = value
            handler.rfile, handler.wfile = BytesIO(payload), BytesIO()
            handler.path = "/api/" + action
            handler.command = method
            handler.requestline = method + " " + handler.path
            handler.request_version = "HTTP/1.1"
            getattr(handler, "do_" + method)()
            raw = handler.wfile.getvalue()
            head, _, body = raw.partition(b"\r\n\r\n")
            return int(head.split()[1]), (json.loads(body) if body else None), head.decode("latin-1")

        self.assertEqual(post("client_session", b"{}", auth=None)[0], 401)
        status, body, head = post("client_session", b"{}")
        self.assertEqual(status, 200)
        self.assertEqual(body["mode"], "connector")
        self.assertIn("Cache-Control: no-store", head)
        self.assertEqual(post("client_discover", b'{"url":"http://x"}', csrf=None)[0], 403)
        self.assertEqual(post("client_discover", b'{"url":"http://x"}', csrf="wrong")[0], 403)
        self.assertEqual(post("client_discover", b'{"url":"http://x"}', csrf=app.csrf)[0], 400)

        get_handler = object.__new__(console.Handler)
        get_handler.server = server_obj
        get_handler.headers = Message()
        get_handler.headers["Host"] = "127.0.0.1:3799"
        get_handler.wfile = BytesIO()
        get_handler.path = "/"
        get_handler.command = "GET"
        get_handler.requestline = "GET / HTTP/1.1"
        get_handler.request_version = "HTTP/1.1"
        get_handler.do_GET()
        raw = get_handler.wfile.getvalue()
        self.assertIn(b"200", raw.split(b"\r\n", 1)[0])
        self.assertIn("OneMem".encode(), raw)

    def test_overlapping_console_actions_are_serialized(self):
        class SlowConnector:
            alias = "serial"
            persistent_config_supported = True

            def __init__(self):
                self.active = 0
                self.maximum = 0
                self.guard = threading.Lock()

            def discover_host(self, url, *, recheck_address=False):
                with self.guard:
                    self.active += 1
                    self.maximum = max(self.maximum, self.active)
                time.sleep(0.05)
                with self.guard:
                    self.active -= 1
                return {
                    "host": {
                        "origin": ORIGIN,
                        "installation_id": "ins_serial",
                        "protocol_version": "v1",
                        "connection_methods": ["https-direct"],
                    },
                    "pinned": False,
                    "address_changed": False,
                }

        connector = SlowConnector()
        app = ClientConnectConsole(connector)
        barrier = threading.Barrier(2)
        errors = []

        def call():
            try:
                barrier.wait()
                app.call("client_discover", {"url": ORIGIN, "recheck_address": False})
            except Exception as error:
                errors.append(error)

        threads = [threading.Thread(target=call) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(connector.maximum, 1)


class ClientPackagingTests(unittest.TestCase):
    def test_connector_module_and_client_assets_are_in_all_package_lists(self):
        spec = importlib.util.spec_from_file_location("desktop_build_t08", ROOT / "deploy/desktop/build.py")
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        self.assertIn("onemem_connector.py", build.MODULES)
        files = build.package_files("onemem_console")
        for name in (
            "connect-client.html", "client-connect.css", "client-connect.js",
            "remote_config.py", "client_connect.py",
        ):
            self.assertIn(name, files)
        connector_files = build.package_files("onemem_connect")
        self.assertIn("connector.py", connector_files)
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('"onemem_connector"', pyproject)
        dockerfile = (ROOT / "deploy/Dockerfile").read_text(encoding="utf-8")
        self.assertIn("src/onemem_connector.py", dockerfile)
        self.assertIn("src/onemem_console/*.js", dockerfile)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "app"
            app.mkdir()
            with mock.patch.object(build, "copy_runtime"):
                build.stage(app, "linux-x64", root / "unused-runtime")
            self.assertEqual(
                (app / "src/onemem_connector.py").read_bytes(),
                (ROOT / "src/onemem_connector.py").read_bytes(),
            )
            for name in ("connect-client.html", "client-connect.js", "client-connect.css"):
                self.assertEqual(
                    (app / "src/onemem_console" / name).read_bytes(),
                    (ROOT / "src/onemem_console" / name).read_bytes(),
                )


if __name__ == "__main__":
    unittest.main()
