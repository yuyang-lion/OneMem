"""T07 local-console tests for trusted connection management.

All data, clocks, targets and transport stand-ins are synthetic.  No test
opens a real memory database, reads an installation's .env, or uses a socket.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from email.message import Message
import importlib.util
import io
import json
from pathlib import Path
import sys
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from test_connect_bootstrap import BootstrapTestBase
from test_connect_weknora import API_KEY, BASE_URL, MAIN_KB, WeKnoraTestBase
from onemem_connect import (
    AuthenticationError,
    OwnerService,
    PairingFailure,
)

import server  # noqa: E402
import onemem_console as console  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]
TOKEN = "console-test-session-token"


def json_bytes(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class ConsoleHttpMixin:
    def http_post(self, app, action, payload, *, auth=TOKEN, csrf=None, origin=None, host=None):
        authority = "127.0.0.1:3790"
        handler = object.__new__(console.Handler)
        handler.server = SimpleNamespace(
            authority=authority,
            auth=("Bearer " + TOKEN).encode(),
            app=app,
            expires=time.monotonic() + 60,
        )
        handler.headers = Message()
        body = json_bytes(payload)
        fields = {
            "Host": host or authority,
            "Origin": origin or "http://" + authority,
            "Authorization": "Bearer " + auth if auth else "",
            "Content-Type": "application/json",
            "Content-Length": str(len(body)),
        }
        if csrf is not None:
            fields["X-OneMem-CSRF"] = csrf
        for name, value in fields.items():
            handler.headers[name] = value
        handler.rfile, handler.wfile = io.BytesIO(body), io.BytesIO()
        handler.requestline = "POST /api/" + action + " HTTP/1.1"
        handler.path, handler.request_version, handler.command = "/api/" + action, "HTTP/1.1", "POST"
        handler.do_POST()
        raw = handler.wfile.getvalue()
        head, _, data = raw.partition(b"\r\n\r\n")
        headers = {}
        lines = head.decode("latin-1").split("\r\n")
        status = int(lines[0].split()[1])
        for line in lines[1:]:
            if ":" in line:
                key, value = line.split(":", 1)
                headers[key.strip().lower()] = value.strip()
        return status, (json.loads(data) if data else None), headers


class ConsoleConnectT07Tests(ConsoleHttpMixin, BootstrapTestBase):
    def setUp(self):
        super().setUp()
        self.add_item("doc-p1", "reply.language", "优先使用简体中文。", item_id="p1", priority=40)
        self.add_item("doc-p2", "review.structure", "先给结论，再列风险。", item_id="p2", priority=30)
        self.add_item("doc-p3", "review.habit", "提交前先运行隔离测试。", item_id="p3", priority=20)
        self.add_item("doc-p4", "reply.address", "P4-PRIVATE-称呼我为小林。", item_id="p4", priority=10)

    def _console(self, *, writable=True, bound_scope=None, owner=None):
        cfg = {"MEMORY_BACKEND": "sqlite", "MEMORY_DB_PATH": str(self.root / "unused-console.db")}
        if bound_scope is not None:
            cfg["MEMORY_PROJECT_SCOPE"] = bound_scope
        return console.Console(
            server,
            cfg,
            writable=writable,
            reminder_dir=self.root / "reviews",
            env_file=self.root / "unused.env",
            connect_owner=self.owner_service if owner is None else owner,
        )

    def _issued(self, device_token, app_instance_id="inst-a", app_label="Codex", item_ids=("p1",), hours=24):
        return self.issue_for(device_token, app_instance_id, app_label, item_ids=item_ids, hours=hours)

    def _http_bootstrap_call(self, token):
        runtime = self.make_bootstrap_runtime()
        return self.mcp_call(runtime, token)

    def test_session_host_discovery_and_preload_boundaries(self):
        device, token = self.register_device("公司电脑")
        _issued = self._issued(token, item_ids=("p1", "p2"))
        request = self.create_grant_request(token, "inst-pending", "Claude Code")
        app = self._console(writable=True)
        session = app.call("session", {})
        self.assertEqual(session["connect"], {"enabled": True, "writable": True})
        self.assertTrue(session["local"])
        host = app.call("connect_host", {})
        self.assertEqual(set(host), {"installation_id", "protocol_version", "connection_methods"})
        self.assertEqual(host["installation_id"], self.host_id())
        self.assertEqual(host["connection_methods"], ["https-direct"])
        public_host = self.transport.request("GET", "/memory-connect/v1/host").json()
        self.assertEqual(set(public_host), {"installation_id", "protocol_version", "connection_methods"})
        for payload in (session, host, public_host, app.call("connect_pending_grants", {}),
                        app.call("connect_pending_pairings", {}), app.call("connect_devices", {}),
                        app.call("connect_device", {"device_id": device.device_id}),
                        app.call("connect_events", {})):
            serialized = json.dumps(payload, ensure_ascii=False)
            for secret_or_text in ("优先使用简体中文", "先给结论", "提交前先运行隔离测试", "P4-PRIVATE",
                                   token, request["claim_code"], "synthetic-not-real", "mmcp_app_"):
                self.assertNotIn(secret_or_text, serialized)
        self.assertFalse(self.root.joinpath("unused-console.db").exists())

        no_owner = console.Console(server, {"MEMORY_BACKEND": "sqlite", "MEMORY_DB_PATH": str(self.root / "none.db")},
                                   writable=True, env_file=self.root / "none.env")
        self.assertEqual(no_owner.call("session", {})["connect"], {"enabled": False, "writable": False})
        with self.assertRaises(PermissionError):
            no_owner.call("connect_host", {})

        locked = self._console(writable=True, bound_scope="global")
        self.assertEqual(locked.call("session", {})["connect"], {"enabled": False, "writable": False})
        for action, args in (
            ("connect_host", {}), ("connect_devices", {}),
            ("connect_pending_pairings", {}), ("connect_pending_grants", {}),
        ):
            with self.subTest(action=action), self.assertRaises(PermissionError):
                locked.call(action, args)

        readonly = self._console(writable=False)
        self.assertEqual(readonly.call("session", {})["connect"], {"enabled": True, "writable": False})
        self.assertNotIn("csrf", readonly.call("session", {}))
        self.assertEqual(readonly.call("connect_host", {})["installation_id"], host["installation_id"])
        self.assertEqual(len(readonly.call("connect_devices", {})["devices"]), 1)
        self.assertEqual(len(readonly.call("connect_pending_grants", {})["requests"]), 1)

        status, payload, headers = self.http_post(app, "connect_host", {}, auth=None)
        self.assertEqual(status, 401)
        status, payload, headers = self.http_post(app, "connect_host", {})
        self.assertEqual(status, 200)
        self.assertEqual(payload["installation_id"], self.host_id())
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertNotIn("sqlite", json.dumps(payload).lower())

    def test_manual_short_code_lookup_decide_and_deny(self):
        created = self.pairing.create_pairing("公司电脑", self.host_id(), "synthetic-source-a")
        app = self._console(writable=True)
        pending = app.call("connect_pending_pairings", {})
        self.assertEqual(len(pending["requests"]), 1)
        serialized = json.dumps(pending, ensure_ascii=False)
        self.assertNotIn(created.body["user_code"], serialized)
        self.assertNotIn(created.body["user_code"].replace("-", ""), serialized)
        self.assertNotIn(created.body["device_code"], serialized)

        wrong = "ZZZZ-ZZZZ"
        if wrong == created.body["user_code"]:
            wrong = "YYYY-YYYY"
        with self.assertRaises(console.Issue) as mismatch:
            app.call("connect_lookup_pairing", {"user_code": wrong})
        self.assertEqual(str(mismatch.exception), console.CONNECT_ISSUES["pairing_not_found"])
        with self.assertRaises(ValueError):
            app.call("connect_lookup_pairing", {"user_code": "NOT-A-CODE"})
        lookup = app.call("connect_lookup_pairing", {"user_code": "  " + created.body["user_code"].lower() + " "})
        self.assertEqual(lookup["request_id"], created.body["request_id"])
        self.assertNotIn("user_code", lookup)
        self.assertNotIn(created.body["device_code"], json.dumps(lookup))

        readonly = self._console(writable=False)
        with self.assertRaises(PermissionError):
            readonly.call("connect_decide_pairing", {
                "request_id": created.body["request_id"], "user_code": created.body["user_code"],
                "decision": "approve", "expected_epoch": lookup["epoch"],
            })
        self.assertEqual(self.store.read().requests[created.body["request_id"]]["status"], "pending")
        approved = app.call("connect_decide_pairing", {
            "request_id": created.body["request_id"], "user_code": created.body["user_code"],
            "decision": "approve", "expected_epoch": lookup["epoch"],
        })
        self.assertEqual(approved["status"], "approved")
        # Approval alone does not register a device or grant any reads.
        self.assertEqual(app.call("connect_devices", {})["devices"], [])
        exchanged = self.pairing.exchange_pairing(
            created.body["request_id"], created.body["device_code"], "synthetic-source-a"
        )
        self.assertEqual(exchanged.status, 200)
        listed = app.call("connect_devices", {})["devices"]
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["active_grant_count"], 0)
        self.assertEqual(listed[0]["presence"], "offline")

        second = self.pairing.create_pairing("另一台电脑", self.host_id(), "synthetic-source-b")
        lookup2 = app.call("connect_lookup_pairing", {"user_code": second.body["user_code"]})
        denied = app.call("connect_decide_pairing", {
            "request_id": second.body["request_id"], "user_code": second.body["user_code"],
            "decision": "deny", "expected_epoch": lookup2["epoch"],
        })
        self.assertEqual(denied["status"], "denied")
        with self.assertRaises(PairingFailure) as rejected:
            self.pairing.exchange_pairing(second.body["request_id"], second.body["device_code"], "synthetic-source-b")
        self.assertEqual(rejected.exception.code, "pairing_denied")

    def test_grant_preview_selection_duration_stale_trial_and_event_separation(self):
        device, token = self.register_device("公司电脑")
        request = self.create_grant_request(token, "inst-a", "Codex")
        app = self._console(writable=True)
        pending = app.call("connect_pending_grants", {})
        self.assertEqual(pending["requests"][0]["device_label"], "公司电脑")
        self.assertNotIn("优先使用简体中文", json.dumps(pending, ensure_ascii=False))

        all_preview = app.call("connect_preview_grant", {"request_id": request["request_id"], "duration_hours": 24})
        self.assertEqual({item["item_id"] for item in all_preview["available_items"]}, {"p1", "p2", "p3", "p4"})
        self.assertEqual(all_preview["duration_hours"], 24)
        preview = app.call("connect_preview_grant", {
            "request_id": request["request_id"], "item_ids": ["p1", "p2"], "duration_hours": 1,
        })
        self.assertEqual([item["item_id"] for item in preview["items"]], ["p1", "p2"])
        self.assertEqual(parse_time(preview["expires_at"]), self.clock.value + timedelta(hours=1))
        for bad in (
            {"request_id": request["request_id"], "item_ids": []},
            {"request_id": request["request_id"], "item_ids": ["p1"], "duration_hours": 2},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                app.call("connect_preview_grant", bad)
        with self.assertRaises(ValueError):
            app.call("connect_decide_grant", {"request_id": request["request_id"], "decision": "approve", "role": "owner"})
        self.assertEqual(self.store.read().requests[request["request_id"]]["status"], "pending")

        approved = app.call("connect_decide_grant", {
            "request_id": request["request_id"], "decision": "approve", "item_ids": ["p1", "p2"],
            "manifest_version": preview["manifest_version"], "preview_version": preview["preview_version"],
            "duration_hours": 1, "expected_epoch": preview["epoch"],
        })
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(approved["allowed_item_ids"], ["p1", "p2"])
        self.assertEqual(self.store.read().grants, {})
        operation = self.grants.exchange_grant(request["request_id"], request["claim_code"], token)
        self.assertEqual(operation.status, 200)
        app_token = operation.body["app_token"]
        grant_id = operation.body["grant_id"]
        self.assertNotIn(app_token, json.dumps(app.call("connect_devices", {})))
        detail_before = app.call("connect_device", {"device_id": device.device_id})
        app_row = next(row for row in detail_before["applications"] if row["grant_id"] == grant_id)
        self.assertIsNone(app_row["last_agent_read_at"])

        readonly = self._console(writable=False)
        trial = readonly.call("connect_trial_grant", {"grant_id": grant_id})
        self.assertEqual(trial["status"], "ready")
        self.assertEqual([item["ref"] for item in trial["items"]], ["p1", "p2"])
        self.assertNotIn("P4-PRIVATE", json.dumps(trial, ensure_ascii=False))
        detail_after_trial = app.call("connect_device", {"device_id": device.device_id})
        app_row = next(row for row in detail_after_trial["applications"] if row["grant_id"] == grant_id)
        self.assertIsNone(app_row["last_agent_read_at"])
        event_names = [event["event"] for event in app.call("connect_events", {})["events"]]
        self.assertIn("bootstrap.trial", event_names)
        self.assertNotIn("bootstrap.call", event_names)

        response = self._http_bootstrap_call(app_token)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.data["result"]["structuredContent"]["status"], "ready")
        detail_after_call = app.call("connect_device", {"device_id": device.device_id})
        app_row = next(row for row in detail_after_call["applications"] if row["grant_id"] == grant_id)
        self.assertEqual(app_row["last_agent_read_at"], self.clock.value.isoformat().replace("+00:00", "Z"))
        events = app.call("connect_events", {})["events"]
        self.assertEqual(len([event for event in events if event["event"] == "bootstrap.call"]), 1)
        self.assertEqual(len([event for event in events if event["event"] == "bootstrap.trial"]), 1)

        # The trusted preview detail is a fresh verify and only returns allowed items.
        current = app.call("connect_preview_grant_state", {"grant_id": grant_id})
        self.assertEqual(current["status"], "active")
        self.assertEqual([item["item_id"] for item in current["items"]], ["p1", "p2"])

        # A preview made against one source version cannot approve a later one.
        second = self.create_grant_request(token, "inst-b", "Claude Code")
        old = app.call("connect_preview_grant", {"request_id": second["request_id"], "item_ids": ["p1"], "duration_hours": 24})
        self.add_item("doc-p1", "reply.language", "更新后的偏好。", item_id="p1", priority=40)
        with self.assertRaises(console.Issue) as stale:
            app.call("connect_decide_grant", {
                "request_id": second["request_id"], "decision": "approve", "item_ids": ["p1"],
                "manifest_version": old["manifest_version"], "preview_version": old["preview_version"],
                "duration_hours": 24, "expected_epoch": old["epoch"],
            })
        self.assertEqual(str(stale.exception), console.CONNECT_ISSUES["preview_stale"])
        self.assertEqual(self.store.read().requests[second["request_id"]]["status"], "pending")
        self.assertEqual(app.call("connect_pending_grants", {})["requests"][0]["request_id"], second["request_id"])

        revoked = app.call("connect_revoke", {
            "object_type": "grant", "object_id": grant_id, "epoch": self.store.read().epoch,
            "request_id": "op-console-trial-revoke-001",
        })
        self.assertEqual(revoked["invalidated_grant_count"], 1)
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(app_token)
        with self.assertRaises(console.Issue) as inactive:
            readonly.call("connect_trial_grant", {"grant_id": grant_id})
        self.assertEqual(str(inactive.exception), console.CONNECT_ISSUES["grant_inactive"])
        invalid = app.call("connect_preview_grant_state", {"grant_id": grant_id})
        self.assertEqual(invalid["status"], "invalid")
        self.assertIn("revoked", invalid["reasons"])
        self.assertEqual(invalid["items"], [])

    def test_offline_device_pagination_scope_and_individual_app_revocation(self):
        devices = []
        tokens = []
        for index in range(31):
            device, token = self.register_device(f"合成设备 {index:02d}")
            devices.append(device)
            tokens.append(token)
        online_id = devices[1].device_id
        owner = OwnerService(
            self.store,
            self.pairing,
            self.grants,
            authorizer=self.authorizer,
            clock=self.clock,
            bootstrap=self.bootstrap,
            presence_provider=lambda device_id: (
                {"presence": "online", "last_seen_at": self.clock.value} if device_id == online_id else "offline"
            ),
        )
        offline = devices[0]
        online = devices[1]
        offline_grant = self._issued(tokens[0], "inst-offline", "Codex", item_ids=("p1",))
        offline_pending = self.create_grant_request(tokens[0], "inst-pending", "Cursor")
        online_a = self._issued(tokens[1], "inst-online-a", "Claude Code", item_ids=("p2",))
        online_b = self._issued(tokens[1], "inst-online-b", "WorkBuddy", item_ids=("p3",))

        app = self._console(writable=True, owner=owner)
        first = app.call("connect_devices", {})
        self.assertEqual(len(first["devices"]), 30)
        self.assertIsNotNone(first["next_cursor"])
        second = app.call("connect_devices", {"cursor": first["next_cursor"]})
        self.assertEqual(len(second["devices"]), 1)
        self.assertIsNone(second["next_cursor"])
        listed = {row["device_id"]: row for row in first["devices"] + second["devices"]}
        self.assertEqual(len(listed), 31)
        self.assertEqual((listed[offline.device_id]["status"], listed[offline.device_id]["presence"]),
                         ("active", "offline"))
        self.assertEqual((listed[online.device_id]["status"], listed[online.device_id]["presence"]),
                         ("active", "online"))
        self.assertEqual(listed[offline.device_id]["active_grant_count"], 1)

        detail_offline = app.call("connect_device", {"device_id": offline.device_id})
        self.assertEqual(detail_offline["presence"], "offline")
        revoke_args = {
            "object_type": "device", "object_id": offline.device_id,
            "epoch": detail_offline["epoch"], "request_id": "op-console-offline-001",
        }
        result = app.call("connect_revoke", revoke_args)
        self.assertEqual(result["invalidated_grant_count"], 1)
        self.assertEqual(result["invalidated_request_count"], 1)
        self.assertEqual(app.call("connect_revoke", revoke_args), result)
        after_first = app.call("connect_devices", {})
        after_rows = list(after_first["devices"])
        # Fetch the second page as well; device order is independent of creation order.
        if after_first["next_cursor"]:
            after_rows.extend(app.call("connect_devices", {"cursor": after_first["next_cursor"]})["devices"])
        after = {row["device_id"]: row for row in after_rows}
        self.assertEqual(after[offline.device_id]["status"], "revoked")
        self.assertEqual(after[offline.device_id]["presence"], "offline")
        self.assertEqual(after[offline.device_id]["active_grant_count"], 0)
        self.assertEqual(after[online.device_id]["status"], "active")
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(offline_grant["app_token"])
        self.assertEqual(self.grants.authenticate_app_token(online_a["app_token"]).app_label, "Claude Code")
        self.assertEqual(self.grants.authenticate_app_token(online_b["app_token"]).app_label, "WorkBuddy")
        self.assertNotIn(offline_grant["app_token"], json.dumps(after))
        self.assertNotIn(online_a["app_token"], json.dumps(after))

        # Revoking one app on the remaining device leaves its sibling usable.
        detail_online = app.call("connect_device", {"device_id": online.device_id})
        grant_result = app.call("connect_revoke", {
            "object_type": "grant", "object_id": online_a["grant_id"],
            "epoch": detail_online["epoch"], "request_id": "op-console-grant-001",
        })
        self.assertEqual(grant_result["invalidated_grant_count"], 1)
        with self.assertRaises(AuthenticationError):
            self.grants.authenticate_app_token(online_a["app_token"])
        trial_b = app.call("connect_trial_grant", {"grant_id": online_b["grant_id"]})
        self.assertEqual(trial_b["status"], "ready")
        self.assertEqual([item["text"] for item in trial_b["items"]], ["提交前先运行隔离测试。"])
        apps = {row["grant_id"]: row for row in app.call("connect_device", {"device_id": online.device_id})["applications"]}
        self.assertEqual(apps[online_a["grant_id"]]["status"], "revoked")
        self.assertEqual(apps[online_b["grant_id"]]["status"], "active")

    def test_readonly_locked_http_csrf_and_rate_limit_are_server_enforced(self):
        device, token = self.register_device("公司电脑")
        issued = self._issued(token, "inst-a", "Codex", item_ids=("p1",))
        pending = self.create_grant_request(token, "inst-b", "Claude Code")
        readonly = self._console(writable=False)
        self.assertEqual(readonly.call("connect_trial_grant", {"grant_id": issued["grant_id"]})["status"], "ready")
        with self.assertRaises(PermissionError):
            readonly.call("connect_decide_grant", {
                "request_id": pending["request_id"], "decision": "deny", "expected_epoch": 1,
            })
        with self.assertRaises(PermissionError):
            readonly.call("connect_revoke", {
                "object_type": "device", "object_id": device.device_id,
                "epoch": self.store.read().epoch, "request_id": "op-console-ro-001",
            })
        with self.assertRaises(ValueError):
            readonly.call("connect_devices", {"role": "owner"})
        with self.assertRaises(ValueError):
            readonly.call("connect_trial_grant", {"grant_id": issued["grant_id"], "scope": "global"})
        self.assertEqual(self.store.read().requests[pending["request_id"]]["status"], "pending")

        app = self._console(writable=True)
        status, payload, headers = self.http_post(app, "connect_trial_grant", {"grant_id": issued["grant_id"]})
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ready")
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertIn("default-src 'none'", headers["content-security-policy"])

        revoke = {
            "object_type": "device", "object_id": device.device_id,
            "epoch": self.store.read().epoch, "request_id": "op-console-http-001",
        }
        self.assertEqual(self.http_post(app, "connect_revoke", revoke, csrf=None)[0], 403)
        self.assertEqual(self.http_post(app, "connect_revoke", revoke, csrf="wrong")[0], 403)
        self.assertEqual(self.http_post(app, "connect_decide_grant",
                                        {"request_id": pending["request_id"], "decision": "deny", "role": "owner"},
                                        csrf=app.csrf)[0], 400)
        self.assertEqual(self.http_post(app, "connect_revoke", revoke, csrf=app.csrf, origin="https://evil.invalid")[0], 403)
        self.assertEqual(self.http_post(app, "connect_revoke", revoke, csrf=app.csrf, host="evil.invalid")[0], 403)
        status, result, headers = self.http_post(app, "connect_revoke", revoke, csrf=app.csrf)
        self.assertEqual(status, 200)
        self.assertEqual(result["object_type"], "device")
        self.assertIsNotNone(self.store.read().devices[device.device_id].revoked_at)
        self.assertEqual(headers["cache-control"], "no-store")

        # Owner lookups are rate limited; the console returns a fixed 429 and
        # Retry-After rather than turning it into an opaque 503.
        rate_pairing = self.pairing.create_pairing("限流请求", self.host_id(), "synthetic-source-rate")
        actual_code = rate_pairing.body["user_code"].replace("-", "")
        attempts = 0
        for ch in "ABCDEFGHJKLMNPQRSTUVWXYZ23456789":
            if attempts == 10:
                break
            candidate = ch * 8
            if candidate == actual_code:
                continue
            code = candidate[:4] + "-" + candidate[4:]
            try:
                app.call("connect_lookup_pairing", {"user_code": code})
            except (PermissionError, console.Issue) as exc:
                if isinstance(exc, console.ConnectIssue) and exc.status == 429:
                    self.fail("rate limit reached before ten attempts")
            attempts += 1
        status, payload, headers = self.http_post(app, "connect_lookup_pairing", {"user_code": "CCCC-CCCC"})
        self.assertEqual(status, 429)
        self.assertEqual(payload["code"], "rate_limited")
        self.assertEqual(payload["message"], console.CONNECT_ISSUES["rate_limited"])
        self.assertEqual(headers["retry-after"], "60")
        self.assertEqual(headers["cache-control"], "no-store")

    def test_frontend_assets_use_plain_text_theme_variables_and_real_controls(self):
        html = (ROOT / "src/onemem_console/index.html").read_text(encoding="utf-8")
        script = (ROOT / "src/onemem_console/memory-connect.js").read_text(encoding="utf-8")
        css = (ROOT / "src/onemem_console/style.css").read_text(encoding="utf-8")
        capture = (ROOT / "src/onemem_console/capture.js").read_text(encoding="utf-8")
        app_js = (ROOT / "src/onemem_console/app.js").read_text(encoding="utf-8")
        self.assertIn('/memory-connect.js', console.ASSETS)
        service = self._console(writable=True)
        self.assertEqual(service.assets["/memory-connect.js"][0], script.encode("utf-8"))
        self.assertIn('id="connectDialog"', html)
        self.assertIn('id="connectConfirm"', html)
        self.assertLess(html.index('src="/memory-connect.js"'), html.index('src="/capture.js"'))
        self.assertIn("memoryConnectMount", capture)
        self.assertIn("stopMemoryConnect", capture)
        self.assertIn("stopMemoryConnect", app_js)
        for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            self.assertNotIn(unsafe, script)
        for prototype_only in ("模拟审批", "模拟故障", "切换角色", "切换方案", "重新体验", "填入示例"):
            self.assertNotIn(prototype_only, script + html)
        self.assertIn("textContent", script)
        self.assertNotIn('mcMake("article"', script)  # legacy mobile CSS hides article elements
        self.assertIn("connect_trial_grant", script)
        self.assertIn("connect_preview_grant_state", script)
        self.assertIn("重新核验", script)
        self.assertIn("可信端试读", script)
        self.assertIn(".mc-columns", css)
        self.assertIn("@media(max-width:1080px)", css)
        self.assertIn("@media(max-width:780px)", css)
        self.assertIn("@media(max-width:390px)", css)
        self.assertNotIn("data-backend", script)
        self.assertIn(":root[data-backend=\"weknora\"]", css)

    def test_desktop_and_container_packaging_include_new_console_asset(self):
        spec = importlib.util.spec_from_file_location("desktop_build_t07", ROOT / "deploy/desktop/build.py")
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        files = build.package_files("onemem_console")
        self.assertIn("memory-connect.js", files)
        self.assertIn("index.html", files)
        dockerfile = (ROOT / "deploy/Dockerfile").read_text(encoding="utf-8")
        self.assertIn("src/onemem_console/*.js", dockerfile)
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('onemem_console = ["*.html", "*.js", "*.css"]', pyproject)
        app = self.root / "staged-console"
        app.mkdir()
        with mock.patch.object(build, "copy_runtime"):
            build.stage(app, "linux-x64", self.root / "unused-runtime")
        for name in ("memory-connect.js", "index.html", "style.css"):
            self.assertEqual(
                (app / "src/onemem_console" / name).read_bytes(),
                (ROOT / "src/onemem_console" / name).read_bytes(),
            )


class WeKnoraConsoleErrorTests(ConsoleHttpMixin, WeKnoraTestBase):
    def _console(self, writable=True):
        return console.Console(
            server,
            self.cfg,
            writable=writable,
            reminder_dir=self.root / "reviews",
            env_file=self.root / "unused.env",
            connect_owner=self.owner_service,
        )

    def test_blue_console_source_failure_clears_old_preview_and_keeps_license(self):
        self.seed_doc("doc-lang", "preference", "global", "[L1-Pref] 回复语言", "优先使用简体中文。")
        self.seed_doc("doc-structure", "preference", "global", "[L1-Pref] 回答结构", "先给结论，再列风险。")
        _device, token = self.register_device("公司电脑")
        request = self.create_grant_request(token, "inst-a", "Codex")
        # Use the source-backed item IDs observed from a real preview.
        first_preview = self.grants.owner_preview(self.owner, request["request_id"], duration_hours=24)
        chosen = next(item for item in first_preview.available_items if item.text == "优先使用简体中文。")
        chosen_preview = self.grants.owner_preview(
            self.owner, request["request_id"], item_ids=[chosen.item_id], duration_hours=24
        )
        approved = self.grants.owner_decide(
            self.owner,
            request["request_id"],
            "approve",
            item_ids=[chosen.item_id],
            manifest_version=chosen_preview.manifest_version,
            preview_version=chosen_preview.preview_version,
            duration_hours=24,
            expected_epoch=chosen_preview.epoch,
        )
        issued = self.grants.exchange_grant(request["request_id"], request["claim_code"], token).body
        self.assertEqual(approved.allowed_item_ids, (chosen.item_id,))

        app = self._console()
        session = app.call("session", {})
        self.assertFalse(session["local"])
        self.assertTrue(session["connect"]["enabled"])
        self.assertNotIn(API_KEY, json.dumps(session))
        pending = self.create_grant_request(token, "inst-b", "Claude Code")

        # Normal blue-theme preview works first.
        healthy = app.call("connect_preview_grant", {"request_id": pending["request_id"], "duration_hours": 24})
        self.assertIn("优先使用简体中文。", [item["text"] for item in healthy["available_items"]])
        trial = app.call("connect_trial_grant", {"grant_id": issued["grant_id"]})
        self.assertEqual(trial["status"], "ready")
        self.assertEqual([item["text"] for item in trial["items"]], ["优先使用简体中文。"])

        self.remote.kb_timeout = True
        for action in ("connect_preview_grant", "connect_preview_grant_state", "connect_trial_grant"):
            if action == "connect_preview_grant":
                args = {"request_id": pending["request_id"], "duration_hours": 24}
            else:
                args = {"grant_id": issued["grant_id"]}
            status, payload, headers = self.http_post(app, action, args)
            self.assertEqual(status, 503, (action, payload))
            self.assertEqual(payload["message"], console.CONNECT_ISSUES["target_unavailable"])
            self.assertEqual(headers["cache-control"], "no-store")
            serialized = json.dumps(payload, ensure_ascii=False)
            for forbidden in (API_KEY, BASE_URL, MAIN_KB, "优先使用简体中文", "Structured"):
                self.assertNotIn(forbidden, serialized)
        # Failure does not revoke the issued license or consume the pending request.
        self.assertEqual(self.store.read().requests[pending["request_id"]]["status"], "pending")
        self.grants.authenticate_app_token(issued["app_token"])
        self.remote.kb_timeout = False
        recovered = app.call("connect_trial_grant", {"grant_id": issued["grant_id"]})
        self.assertEqual(recovered["status"], "ready")
        self.assertEqual([item["text"] for item in recovered["items"]], ["优先使用简体中文。"])
        public_host = self.transport.request("GET", "/memory-connect/v1/host").json()
        self.assertEqual(set(public_host), {"installation_id", "protocol_version", "connection_methods"})
        self.assertNotIn("weknora", json.dumps(public_host).lower())


if __name__ == "__main__":
    unittest.main()
