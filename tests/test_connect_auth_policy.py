"""Synthetic T03 tests: role separation, restricted MCP and HTTP wiring."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from email.message import Message
from types import SimpleNamespace
from unittest import mock

from connect_auth_helpers import (
    AuthTestBase,
    BASE,
    GRANTS_KEY,
    LEGACY_TOKEN,
    PAIRING_KEY,
    SyntheticManifestProvider,
    T0,
    UTC,
)
from onemem_connect import (
    AuthenticationError,
    ConnectControl,
    ConnectRuntime,
    ControlRequest,
    GrantFailure,
    GrantsService,
    PolicyFailure,
    RestrictedMCPPolicy,
    StateStore,
    TargetIdentity,
)

import server  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]


def json_bytes(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


class HttpTestBase(AuthTestBase):
    def invoke_http(self, method, path, *, body=b"", headers=None, runtime=None,
                    client_address=("192.0.2.10", 44444), project_profiles=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        message = Message()
        for key, value in (headers or {}).items():
            if isinstance(value, (list, tuple)):
                for item in value:
                    message.add_header(key, item)
            else:
                message[key] = value
        if body or method == "POST":
            if message.get("Content-Length") is None:
                message["Content-Length"] = str(len(body))
        handler = object.__new__(server.MCPHTTPHandler)
        handler.server = SimpleNamespace(project_profiles=project_profiles, connect_runtime=runtime)
        handler.path = path
        handler.headers = message
        handler.rfile = io.BytesIO(body)
        handler.wfile = io.BytesIO()
        handler.request_version = "HTTP/1.1"
        handler.client_address = client_address
        result = {}
        response_headers = {}

        def send_response(code, _message=None):
            result["status"] = code

        def send_header(key, value):
            response_headers[key.lower()] = value

        handler.send_response = send_response
        handler.send_header = send_header
        handler.end_headers = lambda: None
        getattr(handler, "do_" + method.upper())()
        raw = handler.wfile.getvalue().decode("utf-8")
        try:
            data = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            data = None
        return SimpleNamespace(status=result["status"], data=data, raw=raw, headers=response_headers)

    def assert_control_error(self, response, status, code, request_id=None):
        self.assertEqual(response.status, status)
        self.assertEqual(response.data, {"code": code, "request_id": request_id})
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        self.assertEqual(response.headers.get("pragma"), "no-cache")
        self.assertEqual(response.headers.get("x-content-type-options"), "nosniff")

    def mcp_post(self, runtime, payload, *, token=None, extra_headers=None):
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        headers.update(extra_headers or {})
        return self.invoke_http("POST", "/memory-connect/mcp", body=json_bytes(payload), headers=headers, runtime=runtime)


class DefaultOffAndControlWiringTests(HttpTestBase):
    def test_new_routes_and_policy_are_disabled_by_default(self):
        # No runtime is injected into the server: all new routes stay absent.
        for method, path, payload in (
            ("GET", BASE + "/host", b""),
            ("POST", BASE + "/grants", json_bytes({"app_instance_id": "a", "app_label": "A", "requested_capability": "bootstrap.read"})),
            ("POST", "/memory-connect/mcp", json_bytes({"jsonrpc": "2.0", "id": 1, "method": "ping"})),
        ):
            with self.subTest(path=path, method=method):
                response = self.invoke_http(method, path, body=payload, headers={"Content-Type": "application/json"})
                self.assertEqual(response.status, 404)
                self.assertEqual(response.data, {"error": "not_found"})

        policy = RestrictedMCPPolicy(self.grants)
        self.assertFalse(policy.enabled)
        with self.assertRaises(PolicyFailure) as disabled:
            policy.authenticate("mmcp_app_disabled")
        self.assertEqual((disabled.exception.status, disabled.exception.code), (404, "not_found"))
        runtime = self.make_runtime(enabled=False)
        self.assertFalse(runtime.control_enabled)
        self.assertFalse(runtime.mcp_enabled)
        self.assertFalse(runtime.restrict_legacy)
        response = self.invoke_http("GET", BASE + "/host", runtime=runtime)
        self.assert_control_error(response, 404, "not_found")
        response = self.invoke_http("POST", "/memory-connect/mcp", body=json_bytes({"method": "ping"}), runtime=runtime)
        self.assertEqual(response.status, 404)
        self.assertEqual(response.data, {"error": "not_found"})

    def test_http_control_routes_wire_grants_and_keep_owner_plane_absent(self):
        runtime = self.make_runtime(enabled=True)
        device, token = self.register_device("公司电脑")
        host = self.invoke_http("GET", BASE + "/host", runtime=runtime)
        self.assertEqual(host.status, 200)
        self.assertEqual(set(host.data), {"installation_id", "protocol_version", "connection_methods"})
        self.assertEqual(host.headers.get("cache-control"), "no-store")
        self.assertEqual(self.invoke_http("GET", BASE + "/host?device_code=leak", runtime=runtime).status, 400)
        self.assertEqual(self.invoke_http("POST", BASE + "/host", body=b"{}", headers={"Content-Type": "application/json"}, runtime=runtime).status, 405)
        self.assertEqual(self.invoke_http("GET", BASE + "/owner/pending", runtime=runtime).status, 404)

        payload = {"app_instance_id": "inst-a", "app_label": "Codex", "requested_capability": "bootstrap.read"}
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + token}
        created = self.invoke_http("POST", BASE + "/grants", body=json_bytes(payload), headers=headers, runtime=runtime)
        self.assertEqual(created.status, 201, created.data)
        self.assertEqual(set(created.data), {"request_id", "claim_code", "expires_at"})
        self.assertEqual(created.headers.get("cache-control"), "no-store")
        self.assertEqual(created.headers.get("x-content-type-options"), "nosniff")
        media = self.invoke_http(
            "POST", BASE + "/grants", body=json_bytes(payload), headers={**headers, "Content-Type": "text/plain"}, runtime=runtime
        )
        self.assertEqual(media.status, 415)
        query = self.invoke_http(
            "POST", BASE + "/grants?claim_code=bad", body=json_bytes(payload), headers=headers, runtime=runtime
        )
        self.assertEqual(query.status, 400)
        request_id = created.data["request_id"]
        pending = self.invoke_http(
            "POST", BASE + "/grants/exchange",
            body=json_bytes({"request_id": request_id, "claim_code": created.data["claim_code"]}),
            headers=headers,
            runtime=runtime,
        )
        self.assertEqual(pending.status, 202)
        preview = self.grants.owner_preview(self.owner, request_id, item_ids=["p1"])
        self.grants.owner_decide(
            self.owner,
            request_id,
            "approve",
            item_ids=["p1"],
            manifest_version=preview.manifest_version,
            preview_version=preview.preview_version,
            duration_hours=24,
        )
        issued = self.invoke_http(
            "POST", BASE + "/grants/exchange",
            body=json_bytes({"request_id": request_id, "claim_code": created.data["claim_code"]}),
            headers=headers,
            runtime=runtime,
        )
        self.assertEqual(issued.status, 200, issued.data)
        self.assertEqual(set(issued.data), {"grant_id", "app_token", "expires_at"})
        self.assertEqual(issued.headers.get("cache-control"), "no-store")
        self.assertNotIn(issued.data["app_token"], self.stored_text())
        # Grants can also be cancelled over the same public route with the
        # dedicated claim code while the device token authenticates the caller.
        cancel_request = self.invoke_http(
            "POST", BASE + "/grants", body=json_bytes({**payload, "app_instance_id": "inst-cancel"}), headers=headers, runtime=runtime
        )
        self.assertEqual(cancel_request.status, 201)
        cancel_body = json_bytes({"request_id": cancel_request.data["request_id"], "claim_code": cancel_request.data["claim_code"]})
        cancelled = self.invoke_http("POST", BASE + "/requests/cancel", body=cancel_body, headers=headers, runtime=runtime)
        self.assertEqual(cancelled.status, 204)
        self.assertEqual(cancelled.raw, "")
        repeated_cancel = self.invoke_http("POST", BASE + "/requests/cancel", body=cancel_body, headers=headers, runtime=runtime)
        self.assertEqual(repeated_cancel.status, 204)
        cancelled_exchange = self.invoke_http("POST", BASE + "/grants/exchange", body=cancel_body, headers=headers, runtime=runtime)
        self.assertEqual(cancelled_exchange.status, 410)
        self.assertEqual(cancelled_exchange.data["code"], "grant_cancelled")
        self.assertEqual(self.invoke_http("GET", BASE + "/grants", runtime=runtime).status, 405)
        self.assertEqual(self.invoke_http("GET", BASE + "/devices", runtime=runtime).status, 404)
        oversized = self.invoke_http(
            "POST", BASE + "/grants", body=b"{" + b" " * 9000 + b"}", headers=headers, runtime=runtime
        )
        self.assertEqual(oversized.status, 400)
        duplicate = self.invoke_http(
            "POST", BASE + "/grants", body=json_bytes(payload),
            headers={"Content-Type": "application/json", "Authorization": ["Bearer " + token, "Bearer " + token]},
            runtime=runtime,
        )
        self.assertEqual(duplicate.status, 400)

    def test_control_source_comes_from_transport_not_client_headers(self):
        runtime = self.make_runtime(enabled=True)
        payload = {"device_label": "公司电脑", "installation_id": self.host_id()}
        spoof_headers = {
            "Content-Type": "application/json",
            "X-Forwarded-For": "198.51.100.77",
            "X-Real-IP": "198.51.100.77",
            "Forwarded": "for=198.51.100.77",
        }
        created = self.invoke_http(
            "POST", BASE + "/pairings", body=json_bytes(payload), headers=spoof_headers, runtime=runtime,
            client_address=("192.0.2.10", 50001),
        )
        self.assertEqual(created.status, 201)
        for forbidden in ("198.51.100.77", "X-Forwarded-For", "Forwarded"):
            self.assertNotIn(forbidden, self.stored_text())
        # Same trusted peer can continue; another peer cannot redeem.
        same_peer = self.invoke_http(
            "POST", BASE + "/pairings/exchange",
            body=json_bytes({"request_id": created.data["request_id"]}),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + created.data["device_code"], **spoof_headers},
            runtime=runtime,
            client_address=("192.0.2.10", 50002),
        )
        self.assertEqual(same_peer.status, 202)
        other_peer = self.invoke_http(
            "POST", BASE + "/pairings/exchange",
            body=json_bytes({"request_id": created.data["request_id"]}),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + created.data["device_code"]},
            runtime=runtime,
            client_address=("192.0.2.11", 50003),
        )
        self.assertEqual(other_peer.status, 401)
        self.assertEqual(other_peer.data["code"], "invalid_device_code")


class RestrictedMcpTests(HttpTestBase):
    def test_cross_purpose_tokens_and_anonymous_legacy_access_are_rejected(self):
        _device, token = self.register_device("公司电脑")
        _request, issued = self.issue_app_token(token, item_ids=("p1",))
        app_token = issued["app_token"]
        runtime = self.make_runtime(enabled=True, legacy_token=LEGACY_TOKEN)
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        for label, bearer in (
            ("missing", None),
            ("device token", token),
            ("legacy token", LEGACY_TOKEN),
            ("unknown token", "mmcp_app_unknown_00000000000000000000000000000000000000"),
        ):
            with self.subTest(label=label):
                response = self.mcp_post(runtime, ping, token=bearer)
                self.assertEqual(response.status, 401)
                self.assertEqual(response.data, {"error": "unauthorized"})
                self.assertEqual(response.headers.get("cache-control"), "no-store")
        ok = self.mcp_post(runtime, ping, token=app_token)
        self.assertEqual(ok.status, 200)
        self.assertEqual(ok.data["result"], {})
        self.assertEqual(self.invoke_http("GET", "/memory-connect/mcp", headers={"Authorization": "Bearer " + app_token}, runtime=runtime).status, 404)
        self.assertEqual(self.mcp_post(runtime, ping, token=app_token, extra_headers={}).status, 200)
        query = self.invoke_http(
            "POST", "/memory-connect/mcp?token=leaked", body=json_bytes(ping),
            headers={"Authorization": "Bearer " + app_token}, runtime=runtime
        )
        self.assertEqual(query.status, 400)
        self.assertNotIn(app_token, query.raw)

        # With the restricted runtime active, the legacy public endpoint refuses
        # anonymous callers and app/device tokens.  Only the configured legacy
        # token still reaches the original 21-tool service.
        legacy_cfg = {
            "MEMORY_BACKEND": "sqlite",
            "MEMORY_DB_PATH": str(self.root / "legacy-only.db"),
            "MEMORY_MCP_TOKEN": LEGACY_TOKEN,
        }
        legacy_list = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        with mock.patch("server.load_config", return_value=legacy_cfg):
            for headers in (
                {"Content-Type": "application/json"},
                {"Content-Type": "application/json", "Authorization": "Bearer " + app_token},
                {"Content-Type": "application/json", "Authorization": "Bearer " + token},
            ):
                denied = self.invoke_http("POST", "/mcp", body=legacy_list, headers=headers, runtime=runtime)
                self.assertEqual(denied.status, 401)
            allowed = self.invoke_http(
                "POST", "/mcp", body=legacy_list,
                headers={"Content-Type": "application/json", "Authorization": "Bearer " + LEGACY_TOKEN},
                runtime=runtime,
            )
            self.assertEqual(allowed.status, 200)
            old_tools = allowed.data["result"]["tools"]
            self.assertEqual(len(old_tools), 21)
            self.assertIn("memory_search", {tool["name"] for tool in old_tools})
            self.assertIn("memory_get_core_profile", {tool["name"] for tool in old_tools})
            self.assertNotIn("memory_bootstrap", {tool["name"] for tool in old_tools})

            legacy_direct = server.handle_rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
            self.assertEqual(len(legacy_direct["result"]["tools"]), 21)
        runtime_without_legacy_token = self.make_runtime(enabled=True, legacy_token="")
        anonymous = self.invoke_http("POST", "/mcp", body=legacy_list, headers={"Content-Type": "application/json"}, runtime=runtime_without_legacy_token)
        self.assertEqual(anonymous.status, 401)

    def test_discovery_and_call_use_same_whitelist_without_legacy_fallback(self):
        _device, token = self.register_device("公司电脑")
        _request, issued = self.issue_app_token(token, item_ids=("p1",))
        app_token = issued["app_token"]
        runtime = self.make_runtime(enabled=True)
        listed = self.mcp_post(runtime, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token=app_token)
        self.assertEqual(listed.status, 200)
        tools = listed.data["result"]["tools"]
        self.assertEqual([tool["name"] for tool in tools], ["memory_bootstrap"])
        tool = tools[0]
        self.assertTrue(tool["annotations"]["readOnlyHint"])
        self.assertEqual(set(tool["inputSchema"]["properties"]), {"max_chars"})
        self.assertFalse(tool["inputSchema"]["additionalProperties"])
        self.assertNotIn("scope", json.dumps(tool))
        self.assertNotIn("SYNTHETIC", json.dumps(tool))
        session = runtime.authenticate_mcp(app_token)
        direct_list = server.handle_rpc({"method": "tools/list"}, restricted=session)
        private_list = server._handle_rpc({"method": "tools/list"}, restricted=session)
        self.assertEqual(direct_list["result"]["tools"], private_list["result"]["tools"])
        self.assertEqual(self.mcp_post(runtime, {"method": "tools/list"}, token=app_token).data["result"]["tools"], tools)

        legacy_marker = {"synthetic": "LEGACY-MUST-NOT-RUN"}
        old_tools = (
            "memory_search", "memory_get_core_profile", "memory_read_core_profile",
            "memory_read_active", "memory_upsert", "memory_list", "memory_stats",
            "memory_review", "memory_graph_retrieve", "memory_history_search", "unknown_tool",
        )
        with mock.patch.dict(server.TOOL_HANDLERS, {name: (lambda *_: legacy_marker) for name in old_tools}, clear=False), \
                mock.patch.object(server, "load_config", side_effect=AssertionError("legacy config read")), \
                mock.patch.object(server, "get_backend", side_effect=AssertionError("legacy backend read")):
            for index, name in enumerate(old_tools, start=10):
                with self.subTest(name=name):
                    response = self.mcp_post(
                        runtime,
                        {"jsonrpc": "2.0", "id": index, "method": "tools/call", "params": {"name": name, "arguments": {}}},
                        token=app_token,
                    )
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.data["error"]["code"], -32601)
                    self.assertEqual(response.data["error"]["message"], "Tool not available")
                    self.assertNotIn("LEGACY-MUST-NOT-RUN", response.raw)
            missing_handler = self.mcp_post(
                runtime,
                {"jsonrpc": "2.0", "id": 99, "method": "tools/call", "params": {"name": "memory_bootstrap", "arguments": {}}},
                token=app_token,
            )
            self.assertEqual(missing_handler.data["error"]["code"], -32603)
            self.assertEqual(missing_handler.data["error"]["message"], "Tool unavailable")
            self.assertNotIn("LEGACY-MUST-NOT-RUN", missing_handler.raw)

            for bad_args in (
                {"scope": "global"}, {"role": "owner"}, {"user_id": "someone"}, {"target": "other"},
                {"max_chars": True}, {"max_chars": 200}, {"max_chars": 1201}, {"max_chars": "1200"},
            ):
                with self.subTest(bad_args=bad_args):
                    response = self.mcp_post(
                        runtime,
                        {"jsonrpc": "2.0", "id": 100, "method": "tools/call", "params": {"name": "memory_bootstrap", "arguments": bad_args}},
                        token=app_token,
                    )
                    self.assertEqual(response.data["error"]["code"], -32602)
            for msg in (
                [{"method": "ping"}],
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "memory_bootstrap", "arguments": {}}, "role": "owner"},
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"role": "owner"}},
                {"jsonrpc": "2.0", "id": 1, "method": "resources/list", "params": {}},
            ):
                with self.subTest(msg=msg):
                    response = self.mcp_post(runtime, msg, token=app_token)
                    self.assertIn("error", response.data)
                    self.assertNotIn("LEGACY-MUST-NOT-RUN", response.raw)

        # Initialize succeeds with standard handshake metadata, but identity is
        # still only the request-scoped grant from the bearer token.
        handshake = self.mcp_post(
            runtime,
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "clientInfo": {"name": "Codex", "version": "1"}}},
            token=app_token,
        )
        self.assertEqual(handshake.data["result"]["protocolVersion"], "2024-11-05")

    def test_injected_tool_receives_request_context_and_only_approved_items(self):
        _device, token = self.register_device("公司电脑")
        _request, issued = self.issue_app_token(token, "inst-a", "Codex", item_ids=("p1",))
        calls = []

        def bootstrap(context, arguments):
            calls.append((context, dict(arguments)))
            return {
                "schema_version": 1,
                "status": "ready",
                "context_revision": "synthetic-revision",
                "items": [{"ref": "p1", "key": "reply.language", "text": "SYNTHETIC-APPROVED-ONLY"}],
                "coverage": {"complete": True, "reasons": []},
            }

        runtime = self.make_runtime(enabled=True, mcp_handlers={"memory_bootstrap": bootstrap})
        response = self.mcp_post(
            runtime,
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "memory_bootstrap", "arguments": {"max_chars": 512}}},
            token=issued["app_token"],
        )
        self.assertEqual(response.status, 200)
        result = response.data["result"]
        self.assertEqual(result["structuredContent"]["items"][0]["text"], "SYNTHETIC-APPROVED-ONLY")
        self.assertIn("SYNTHETIC-APPROVED-ONLY", result["content"][0]["text"])
        self.assertNotIn("先给结论", response.raw)
        self.assertEqual(len(calls), 1)
        context, arguments = calls[0]
        self.assertEqual(context.grant_id, issued["grant_id"])
        self.assertEqual(context.app_instance_id, "inst-a")
        self.assertEqual(context.allowed_item_ids, ("p1",))
        self.assertEqual(context.capabilities, ("bootstrap.read",))
        self.assertEqual(arguments, {"max_chars": 512})
        with mock.patch.object(runtime, "revalidate_mcp", side_effect=PolicyFailure("unauthorized", 401)) as revalidate:
            discarded = self.mcp_post(
                runtime,
                {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "memory_bootstrap", "arguments": {}}},
                token=issued["app_token"],
            )
        self.assertEqual(discarded.status, 401)
        self.assertNotIn("SYNTHETIC-APPROVED-ONLY", discarded.raw)
        revalidate.assert_called_once()

        def failing_bootstrap(_context, _arguments):
            raise RuntimeError("synthetic tool failure /private/secret-path")

        failing_runtime = self.make_runtime(enabled=True, mcp_handlers={"memory_bootstrap": failing_bootstrap})
        failed = self.mcp_post(
            failing_runtime,
            {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "memory_bootstrap", "arguments": {}}},
            token=issued["app_token"],
        )
        self.assertEqual(failed.status, 200)
        self.assertEqual(failed.data["error"], {"code": -32603, "message": "Tool failed"})
        self.assertNotIn("secret-path", failed.raw)
        self.assertNotIn("private", failed.raw)

        nested_claim = self.mcp_post(
            runtime,
            {"jsonrpc": "2.0", "id": 10, "method": "initialize", "params": {"clientInfo": {"name": "Codex", "role": "owner"}}},
            token=issued["app_token"],
        )
        self.assertEqual(nested_claim.data["error"]["code"], -32602)

        for bad_body in (
            b'{"jsonrpc":"2.0","id":1,"method":"ping","method":"ping"}',
            b'{"jsonrpc":"2.0","id":NaN,"method":"ping"}',
            b'[{"jsonrpc":"2.0","id":1,"method":"ping"}]',
        ):
            with self.subTest(bad_body=bad_body):
                response = self.invoke_http(
                    "POST", "/memory-connect/mcp", body=bad_body,
                    headers={"Authorization": "Bearer " + issued["app_token"], "Content-Type": "application/json"},
                    runtime=runtime,
                )
                self.assertEqual(response.status, 400)
                self.assertIn("error", response.data)
                self.assertNotIn("SYNTHETIC-APPROVED-ONLY", response.raw)
        too_large = self.invoke_http(
            "POST", "/memory-connect/mcp", body=b"{" + b" " * 9000 + b"}",
            headers={"Authorization": "Bearer " + issued["app_token"], "Content-Type": "application/json"},
            runtime=runtime,
        )
        self.assertEqual(too_large.status, 413)
        with self.assertRaises(ValueError):
            server._handle_rpc({"method": "tools/list"}, restricted=object())
        with self.assertRaises(ValueError):
            server.handle_rpc({"method": "tools/list"}, restricted=object())

    def test_two_clients_concurrently_do_not_share_identity_or_content(self):
        _d1, token1 = self.register_device("D1")
        _d2, token2 = self.register_device("D2")
        _r1, issued1 = self.issue_app_token(token1, "inst-a", "Codex", item_ids=("p1",))
        _r2, issued2 = self.issue_app_token(token2, "inst-b", "Codex", item_ids=("p3",))
        barrier = threading.Barrier(2)
        seen = []
        lock = threading.Lock()

        def bootstrap(context, _arguments):
            barrier.wait(timeout=5)
            marker = "APP-A-ONLY" if context.app_instance_id == "inst-a" else "APP-B-ONLY"
            with lock:
                seen.append((context.device_id, context.app_instance_id, context.allowed_item_ids, context.grant_id))
            time.sleep(0.01)
            return {"marker": marker, "device_id": context.device_id, "grant_id": context.grant_id}

        runtime = self.make_runtime(enabled=True, mcp_handlers={"memory_bootstrap": bootstrap})
        results = {}

        def call(label, app_token):
            results[label] = self.mcp_post(
                runtime,
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "memory_bootstrap", "arguments": {}}},
                token=app_token,
            )

        threads = [
            threading.Thread(target=call, args=("a", issued1["app_token"])),
            threading.Thread(target=call, args=("b", issued2["app_token"])),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(results["a"].status, 200)
        self.assertEqual(results["b"].status, 200)
        self.assertEqual(results["a"].data["result"]["structuredContent"]["marker"], "APP-A-ONLY")
        self.assertEqual(results["b"].data["result"]["structuredContent"]["marker"], "APP-B-ONLY")
        self.assertNotIn("APP-B-ONLY", results["a"].raw)
        self.assertNotIn("APP-A-ONLY", results["b"].raw)
        self.assertEqual(len(seen), 2)
        self.assertEqual(len({item[0] for item in seen}), 2)
        mapped = {item[1]: item for item in seen}
        self.assertEqual(mapped["inst-a"][2], ("p1",))
        self.assertEqual(mapped["inst-b"][2], ("p3",))
        self.assertNotEqual(mapped["inst-a"][0], mapped["inst-b"][0])
        self.assertNotEqual(mapped["inst-a"][3], mapped["inst-b"][3])

    def test_inflight_mcp_read_is_discarded_if_revoked_before_delivery(self):
        _device, token = self.register_device("公司电脑")
        _request, issued = self.issue_app_token(token, item_ids=("p1",))
        started = threading.Event()
        release = threading.Event()

        def slow_bootstrap(_context, _arguments):
            started.set()
            if not release.wait(timeout=5):
                raise AssertionError("test did not release bootstrap")
            return {"items": [{"text": "INFLIGHT-SECRET-MARKER"}], "status": "ready"}

        runtime = self.make_runtime(enabled=True, mcp_handlers={"memory_bootstrap": slow_bootstrap})
        result = {}

        def worker():
            result["response"] = self.mcp_post(
                runtime,
                {"jsonrpc": "2.0", "id": 42, "method": "tools/call", "params": {"name": "memory_bootstrap", "arguments": {}}},
                token=issued["app_token"],
            )

        thread = threading.Thread(target=worker)
        thread.start()
        self.assertTrue(started.wait(timeout=5))
        self.owner_service.revoke(
            self.owner,
            "grant",
            issued["grant_id"],
            epoch=self.store.read().epoch,
            request_id="op-inflight-revoke-001",
        )
        release.set()
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        response = result["response"]
        self.assertEqual(response.status, 401)
        self.assertEqual(response.data, {"error": "unauthorized"})
        self.assertNotIn("INFLIGHT-SECRET-MARKER", response.raw)
        self.assertNotIn("structuredContent", response.raw)
        # A fresh request with the revoked token is rejected before dispatch.
        after = self.mcp_post(runtime, {"jsonrpc": "2.0", "id": 43, "method": "tools/list"}, token=issued["app_token"])
        self.assertEqual(after.status, 401)
        with self.assertRaises(PolicyFailure):
            runtime.authenticate_mcp(issued["app_token"])

        # Exact expiry boundary is enforced on the same MCP route.
        _device2, token2 = self.register_device("第二台")
        _request2, issued2 = self.issue_app_token(token2, "inst-2", "Codex", item_ids=("p2",), hours=1)
        expires = issued2["expires_at"]
        self.clock.value = datetime.fromisoformat(expires.replace("Z", "+00:00")) - timedelta(seconds=1)
        before = self.mcp_post(runtime, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, token=issued2["app_token"])
        self.assertEqual(before.status, 200)
        self.clock.value = datetime.fromisoformat(expires.replace("Z", "+00:00"))
        at_deadline = self.mcp_post(runtime, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, token=issued2["app_token"])
        self.assertEqual(at_deadline.status, 401)

    def test_exchange_does_not_release_token_if_revoked_before_response(self):
        _device, token = self.register_device("公司电脑")
        request = self.create_grant_request(token, "inst-race", "Codex")
        self.approve_request(request, item_ids=("p1",))
        started = threading.Event()
        resume = threading.Event()

        def pause_before_delivery():
            started.set()
            if not resume.wait(timeout=5):
                raise AssertionError("test did not resume exchange")

        self.grants._before_delivery = pause_before_delivery
        outcome = {}

        def worker():
            try:
                outcome["operation"] = self.grants.exchange_grant(request["request_id"], request["claim_code"], token)
            except Exception as exc:
                outcome["error"] = exc

        thread = threading.Thread(target=worker)
        thread.start()
        self.assertTrue(started.wait(timeout=5))
        committed_grant = next(iter(self.store.read().grants))
        self.owner_service.revoke(
            self.owner,
            "grant",
            committed_grant,
            epoch=self.store.read().epoch,
            request_id="op-exchange-race-001",
        )
        resume.set()
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertNotIn("operation", outcome)
        self.assertIsInstance(outcome.get("error"), GrantFailure)
        self.assertEqual((outcome["error"].status, outcome["error"].code), (401, "delivery_rejected"))
        self.assertNotIn("app_token", json.dumps({k: str(v) for k, v in outcome.items()}))

    def test_http_control_delivery_guard_discards_exchanged_token_after_revocation(self):
        _device, token = self.register_device("公司电脑")
        request = self.create_grant_request(token, "inst-final-check", "Codex")
        self.approve_request(request, item_ids=("p1",))
        response = self.control.handle(
            ControlRequest(
                method="POST",
                path=BASE + "/grants/exchange",
                body=json_bytes({"request_id": request["request_id"], "claim_code": request["claim_code"]}),
                headers={"content-type": "application/json", "authorization": "Bearer " + token},
                source="synthetic-source-a",
            ),
            defer_finalize=True,
        )
        self.assertEqual(response.status, 200)
        issued = response.json()
        self.assertIn(issued["app_token"], response.body.decode("utf-8"))
        self.owner_service.revoke(
            self.owner,
            "grant",
            issued["grant_id"],
            epoch=self.store.read().epoch,
            request_id="op-final-delivery-001",
        )
        finalized = self.control.finalize(response)
        self.assertEqual(finalized.status, 401)
        self.assertEqual(finalized.json(), {"code": "delivery_rejected", "request_id": request["request_id"]})
        self.assertNotIn(issued["app_token"], finalized.body.decode("utf-8"))
        self.assertEqual(finalized.headers.get("Cache-Control"), "no-store")


class IsolationAndPackagingTests(AuthTestBase):
    def test_grant_policy_and_revocation_need_no_sqlite_or_network(self):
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
from onemem_connect import (
    ConnectRuntime, GrantsService, LocalOwnerAuthorizer, ManifestEntry, ManifestSnapshot,
    OwnerService, OwnerSession, PairingService, StateStore, TargetIdentity,
)
root = Path(sys.argv[1])
clock = lambda: datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc)
provider = lambda: TargetIdentity("weknora", "synthetic-weknora-instance", "global")
store = StateStore(root / "private", anchor_dir=root / "anchor", clock=clock, target_provider=provider)
store.initialize()
owner = OwnerSession("isolated-owner")
auth = LocalOwnerAuthorizer()
pairing = PairingService(store, pairing_key=bytes.fromhex("33" * 32), owner_authorizer=auth, clock=clock)
class Manifest:
    def provide(self, _ctx, target_id):
        return ManifestSnapshot("man_isolated", "v1", target_id, 1, (ManifestEntry("p1", "reply.language", "隔离文本", "r1"),))
grants = GrantsService(store, grants_key=bytes.fromhex("44" * 32), owner_authorizer=auth, clock=clock, manifest_provider=Manifest())
owner_service = OwnerService(store, pairing, grants, authorizer=auth, clock=clock)
runtime = ConnectRuntime.from_services(pairing, grants, enabled=True, legacy_token="legacy", server_version="test")
token = "mmcp_" + "synthetic-device-token-000000000000000000000000"
device = store.register_device(store.read().epoch, label="隔离设备", token=token, now=clock())
request = grants.create_grant(token, "inst-isolated", "Codex", "bootstrap.read").body
preview = grants.owner_preview(owner, request["request_id"], item_ids=["p1"])
grants.owner_decide(owner, request["request_id"], "approve", item_ids=["p1"], manifest_version=preview.manifest_version, preview_version=preview.preview_version, duration_hours=24)
issued = grants.exchange_grant(request["request_id"], request["claim_code"], token).body
session = runtime.authenticate_mcp(issued["app_token"])
assert session.handle_rpc({"method":"tools/list"})["result"]["tools"][0]["name"] == "memory_bootstrap"
owner_service.revoke(owner, "grant", issued["grant_id"], epoch=store.read().epoch, request_id="op-isolated-001")
assert not blocked and "sqlite3" not in sys.modules and "_sqlite3" not in sys.modules
'''
        result = subprocess.run(
            [sys.executable, "-S", "-B", "-c", script, str(self.root / "isolated-auth"), str(ROOT / "src")],
            capture_output=True, text=True, timeout=30, env={"PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_desktop_package_rule_includes_new_t03_modules(self):
        spec = importlib.util.spec_from_file_location("desktop_build_t03", ROOT / "deploy/desktop/build.py")
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        files = set(build.package_files("onemem_connect"))
        self.assertTrue({"__init__.py", "state.py", "pairing.py", "control.py", "grants.py", "owner.py", "policy.py"}.issubset(files))


if __name__ == "__main__":
    unittest.main()
