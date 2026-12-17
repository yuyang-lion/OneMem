"""Synthetic T03 tests: trusted owner facade, local console API and headless CLI."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.message import Message
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest import mock

from connect_auth_helpers import (
    AuthTestBase,
    BASE,
    GRANTS_KEY,
    PAIRING_KEY,
    SyntheticManifestProvider,
    T0,
    TargetProvider,
    UTC,
)
from onemem_connect import (
    GrantsService,
    LocalOwnerAuthorizer,
    OwnerAuthorizationError,
    OwnerFailure,
    OwnerService,
    OwnerSession,
    PairingService,
    StateStore,
    TargetIdentity,
)
from onemem_connect import owner as owner_cli

import server  # noqa: E402
import onemem_console as console  # noqa: E402


class OwnerDevicesTests(AuthTestBase):
    def test_devices_list_is_paginated_at_thirty_and_keeps_offline_registrations(self):
        devices = []
        for index in range(31):
            device, _token = self.register_device(f"合成设备 {index:02d}")
            devices.append(device)
        online_id = devices[7].device_id
        owner = OwnerService(
            self.store,
            self.pairing,
            self.grants,
            authorizer=self.authorizer,
            clock=self.clock,
            presence_provider=lambda device_id: (
                {"presence": "online", "last_seen_at": self.clock.value}
                if device_id == online_id else "offline"
            ),
        )
        first = owner.list_devices(self.owner)
        self.assertEqual(len(first["devices"]), 30)
        self.assertIsNotNone(first["next_cursor"])
        second = owner.list_devices(self.owner, cursor=first["next_cursor"])
        self.assertEqual(len(second["devices"]), 1)
        self.assertIsNone(second["next_cursor"])
        listed = first["devices"] + second["devices"]
        self.assertEqual({row["device_id"] for row in listed}, {d.device_id for d in devices})
        by_id = {row["device_id"]: row for row in listed}
        self.assertEqual(by_id[online_id]["presence"], "online")
        self.assertEqual(by_id[online_id]["last_seen_at"], T0.isoformat().replace("+00:00", "Z"))
        offline_rows = [row for device_id, row in by_id.items() if device_id != online_id]
        self.assertEqual(len(offline_rows), 30)
        self.assertTrue(all(row["presence"] == "offline" and row["status"] == "active" for row in offline_rows))
        expected_keys = {
            "device_id", "label", "status", "presence", "last_seen_at", "redeemed_at",
            "registration_expires_at", "revoked_at", "active_grant_count", "epoch",
        }
        for row in listed:
            self.assertEqual(set(row), expected_keys)
        public = json.dumps(listed, ensure_ascii=False)
        for forbidden in ("mmcp_", "token_digest", "owner_id", str(self.private), str(self.anchor)):
            self.assertNotIn(forbidden, public)
        with self.assertRaises(OwnerFailure) as bad_cursor:
            owner.list_devices(self.owner, cursor="dev_missing")
        self.assertEqual((bad_cursor.exception.status, bad_cursor.exception.code), (400, "invalid_request"))

    def test_device_detail_summarizes_applications_without_private_content_or_credentials(self):
        device, token = self.register_device("公司电脑")
        _a, issued_a = self.issue_app_token(token, "inst-a", "Codex", item_ids=("p1",))
        request_b = self.create_grant_request(token, "inst-b", "Claude Code")
        _c, issued_c = self.issue_app_token(token, "inst-c", "Cursor", item_ids=("p2",))
        self.owner_service.revoke(
            self.owner, "grant", issued_c["grant_id"], epoch=self.store.read().epoch, request_id="op-detail-revoke-c"
        )
        _d, issued_d = self.issue_app_token(token, "inst-d", "WorkBuddy", item_ids=("p3",), hours=1)
        self.clock.advance(seconds=3600)

        detail = self.owner_service.device_detail(self.owner, device.device_id)
        self.assertEqual(detail["device_id"], device.device_id)
        self.assertEqual(detail["label"], "公司电脑")
        self.assertEqual(detail["connection_methods"], ["https-direct"])
        self.assertEqual(detail["active_grant_count"], 1)
        apps = {row["app_instance_id"]: row for row in detail["applications"]}
        self.assertEqual(apps["inst-a"]["status"], "active")
        self.assertEqual(apps["inst-a"]["grant_id"], issued_a["grant_id"])
        self.assertEqual(apps["inst-a"]["verified_count"], 0)
        self.assertIsNone(apps["inst-a"]["last_agent_read_at"])
        self.assertEqual(apps["inst-b"]["status"], "pending")
        self.assertEqual(apps["inst-b"]["app_label"], "Claude Code")
        self.assertEqual(apps["inst-c"]["status"], "revoked")
        self.assertEqual(apps["inst-d"]["status"], "expired")
        public = json.dumps(detail, ensure_ascii=False)
        for forbidden in (
            token, issued_a["app_token"], issued_c["app_token"], issued_d["app_token"],
            request_b["claim_code"], "优先使用简体中文", "先给结论", "提交前先运行隔离测试",
            "token_digest", "claim_code_digest", "owner_id",
        ):
            self.assertNotIn(forbidden, public)
        renewal_c = self.create_grant_request(token, "inst-c", "Cursor")
        renewed_detail = self.owner_service.device_detail(self.owner, device.device_id)
        renewed_apps = {row["app_instance_id"]: row for row in renewed_detail["applications"]}
        self.assertEqual(renewed_apps["inst-c"]["status"], "pending")
        self.assertEqual(renewed_apps["inst-c"]["allowed_item_count"], 0)
        self.assertNotIn(renewal_c["claim_code"], json.dumps(renewed_detail, ensure_ascii=False))
        with self.assertRaises(OwnerFailure) as missing:
            self.owner_service.device_detail(self.owner, "dev_missing")
        self.assertEqual((missing.exception.status, missing.exception.code), (404, "device_not_found"))

    def test_device_revocation_keeps_registration_visible_while_apps_become_revoked(self):
        device, token = self.register_device("离线设备")
        _request, issued = self.issue_app_token(token)
        result = self.owner_service.revoke(
            self.owner, "device", device.device_id, epoch=self.store.read().epoch, request_id="op-visible-revoke"
        )
        self.assertEqual(result["invalidated_grant_count"], 1)
        listed = self.owner_service.list_devices(self.owner)["devices"]
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["device_id"], device.device_id)
        self.assertEqual(listed[0]["status"], "revoked")
        self.assertEqual(listed[0]["presence"], "offline")
        self.assertEqual(listed[0]["active_grant_count"], 0)
        detail = self.owner_service.device_detail(self.owner, device.device_id)
        self.assertEqual(detail["applications"][0]["status"], "revoked")
        self.assertEqual(detail["applications"][0]["grant_id"], issued["grant_id"])

    def test_owner_service_exposes_pairing_lookup_and_decision_through_the_same_local_facade(self):
        created = self.pairing.create_pairing("配对设备", self.host_id(), "synthetic-owner-facade")
        pending = self.owner_service.pending_pairings(self.owner)
        self.assertEqual(len(pending["requests"]), 1)
        self.assertEqual(pending["requests"][0]["request_id"], created.body["request_id"])
        looked_up = self.owner_service.lookup_pairing(
            self.owner, created.body["user_code"], source="local-owner-facade"
        )
        self.assertEqual(looked_up["request_id"], created.body["request_id"])
        for forbidden in (created.body["user_code"].replace("-", ""), created.body["device_code"]):
            self.assertNotIn(forbidden, json.dumps(pending, ensure_ascii=False) + json.dumps(looked_up, ensure_ascii=False))
        read_only = OwnerSession("readonly", local=True, writable=False, project_locked=False)
        self.assertEqual(len(self.owner_service.pending_pairings(read_only)["requests"]), 1)
        with self.assertRaises(OwnerAuthorizationError):
            self.owner_service.decide_pairing(
                read_only,
                created.body["request_id"],
                created.body["user_code"],
                "approve",
                source="local-owner-facade-ro",
            )
        approved = self.owner_service.decide_pairing(
            self.owner,
            created.body["request_id"],
            created.body["user_code"],
            "approve",
            expected_epoch=looked_up["epoch"],
            source="local-owner-facade",
        )
        self.assertEqual(approved["status"], "approved")
        exchanged = self.pairing.exchange_pairing(
            created.body["request_id"], created.body["device_code"], "synthetic-owner-facade"
        )
        self.assertEqual(exchanged.status, 200)
        devices = self.owner_service.list_devices(self.owner)["devices"]
        self.assertEqual(devices[0]["device_id"], exchanged.body["device_id"])
        self.assertEqual(devices[0]["label"], "配对设备")


class ConsoleConnectApiTests(AuthTestBase):
    def _console(self, *, writable=True, bound_scope=None):
        cfg = {
            "MEMORY_BACKEND": "sqlite",
            "MEMORY_DB_PATH": str(self.root / "synthetic-connect.db"),
            "MEMORY_MCP_TOKEN": "console-fixture-token",
        }
        if bound_scope is not None:
            cfg["MEMORY_PROJECT_SCOPE"] = bound_scope
        return console.Console(
            server,
            cfg,
            writable=writable,
            connect_owner=self.owner_service,
            reminder_dir=self.root / "reviews",
        )

    def test_console_connect_actions_require_writable_unlocked_local_owner(self):
        device, token = self.register_device("公司电脑")
        request = self.create_grant_request(token, "inst-a", "Codex")
        writable = self._console(writable=True)
        self.assertEqual(writable.call("connect_devices", {})["devices"][0]["device_id"], device.device_id)
        pending = writable.call("connect_pending_grants", {})
        self.assertEqual(len(pending["requests"]), 1)
        preview = writable.call("connect_preview_grant", {"request_id": request["request_id"], "item_ids": ["p1"]})
        self.assertEqual(preview["items"][0]["text"], "优先使用简体中文。")
        approved = writable.call(
            "connect_decide_grant",
            {
                "request_id": request["request_id"],
                "decision": "approve",
                "item_ids": ["p1"],
                "manifest_version": preview["manifest_version"],
                "preview_version": preview["preview_version"],
                "duration_hours": 24,
                "expected_epoch": preview["epoch"],
            },
        )
        self.assertEqual(approved["status"], "approved")
        results = writable.call("connect_events", {})
        self.assertEqual([event["event"] for event in results["events"]][:2], ["grant.requested", "grant.approved"])

        readonly = self._console(writable=False)
        self.assertEqual(readonly.call("connect_devices", {})["devices"][0]["label"], "公司电脑")
        for action, payload in (
            ("connect_decide_grant", {"request_id": request["request_id"], "decision": "deny"}),
            ("connect_revoke", {"object_type": "device", "object_id": device.device_id, "epoch": self.store.read().epoch, "request_id": "op-readonly-001"}),
        ):
            with self.subTest(action=action), self.assertRaises(PermissionError):
                readonly.call(action, payload)
        locked = self._console(writable=True, bound_scope="alpha")
        for action, payload in (
            ("connect_devices", {}),
            ("connect_pending_grants", {}),
            ("connect_decide_grant", {"request_id": request["request_id"], "decision": "deny"}),
            ("connect_revoke", {"object_type": "device", "object_id": device.device_id, "epoch": 1, "request_id": "op-locked-001"}),
        ):
            with self.subTest(action=action, bound=True), self.assertRaises(PermissionError):
                locked.call(action, payload)
        no_service = console.Console(
            server,
            {"MEMORY_BACKEND": "sqlite", "MEMORY_DB_PATH": str(self.root / "other.db")},
            writable=True,
        )
        with self.assertRaises(PermissionError):
            no_service.call("connect_devices", {})

    def test_console_rejects_client_supplied_identity_fields_and_maps_stale_preview(self):
        _device, token = self.register_device("公司电脑")
        request = self.create_grant_request(token, "inst-a", "Codex")
        writable = self._console(writable=True)
        preview = writable.call("connect_preview_grant", {"request_id": request["request_id"], "item_ids": ["p1"]})
        for bad in (
            {"request_id": request["request_id"], "decision": "approve", "role": "owner"},
            {"request_id": request["request_id"], "decision": "approve", "owner": True},
            {"request_id": request["request_id"], "decision": "approve", "scope": "global"},
            {"request_id": request["request_id"], "decision": "approve", "context": "local"},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                writable.call("connect_decide_grant", bad)
        self.manifest.version = "v2"
        with self.assertRaises(console.Issue) as stale:
            writable.call(
                "connect_decide_grant",
                {
                    "request_id": request["request_id"],
                    "decision": "approve",
                    "item_ids": ["p1"],
                    "manifest_version": preview["manifest_version"],
                    "preview_version": preview["preview_version"],
                    "duration_hours": 24,
                    "expected_epoch": preview["epoch"],
                },
            )
        self.assertEqual(str(stale.exception), console.CONNECT_ISSUES["preview_stale"])
        self.assertEqual(self.raw_state()["requests"][request["request_id"]]["status"], "pending")

    def test_console_http_writes_require_csrf_and_authenticated_local_session(self):
        device, _token = self.register_device("公司电脑")
        app = self._console(writable=True)
        token = "local-console-token"
        csrf = app.csrf

        def simulate(path, payload, *, auth=None, origin="http://127.0.0.1:3790", csrf_value=None):
            request_auth = "Bearer " + token if auth is None else auth
            handler = object.__new__(console.Handler)
            handler.server = SimpleNamespace(
                authority="127.0.0.1:3790",
                auth=("Bearer " + token).encode(),
                app=app,
                expires=time.monotonic() + 60,
            )
            handler.headers = Message()
            body = json.dumps(payload).encode("utf-8")
            fields = {
                "Host": "127.0.0.1:3790",
                "Origin": origin,
                "Authorization": request_auth,
                "Content-Type": "application/json",
                "Content-Length": str(len(body)),
            }
            if csrf_value is not None:
                fields["X-OneMem-CSRF"] = csrf_value
            for name, value in fields.items():
                handler.headers[name] = value
            handler.rfile = io.BytesIO(body)
            handler.wfile = io.BytesIO()
            handler.requestline = "POST " + path
            handler.path, handler.request_version, handler.command = path, "HTTP/1.1", "POST"
            handler.do_POST()
            raw = handler.wfile.getvalue()
            header, _, payload_raw = raw.partition(b"\r\n\r\n")
            status = int(header.split()[1])
            return status, (json.loads(payload_raw) if payload_raw else None)

        status, data = simulate("/api/connect_devices", {})
        self.assertEqual(status, 200)
        self.assertEqual(data["devices"][0]["device_id"], device.device_id)
        self.assertEqual(simulate("/api/connect_devices", {}, auth="Bearer wrong")[0], 401)
        self.assertEqual(simulate("/api/connect_devices", {}, origin="https://example.invalid")[0], 403)
        revoke_payload = {
            "object_type": "device",
            "object_id": device.device_id,
            "epoch": self.store.read().epoch,
            "request_id": "op-console-http-001",
        }
        self.assertEqual(simulate("/api/connect_revoke", revoke_payload)[0], 403)
        self.assertEqual(simulate("/api/connect_revoke", revoke_payload, csrf_value="wrong")[0], 403)
        status, result = simulate("/api/connect_revoke", revoke_payload, csrf_value=csrf)
        self.assertEqual(status, 200)
        self.assertEqual(result["object_type"], "device")
        self.assertEqual(result["invalidated_grant_count"], 0)
        self.assertEqual(self.store.read().devices[device.device_id].revoked_at is not None, True)


class HeadlessOwnerCliTests(AuthTestBase):
    def setUp(self):
        super().setUp()
        self.clock.value = datetime.now(timezone.utc).replace(microsecond=0)

    def _run_cli(self, *extra):
        pairing_key_path = self.root / "pairing.key"
        grants_key_path = self.root / "grants.key"
        if not pairing_key_path.exists():
            pairing_key_path.write_text(PAIRING_KEY.hex() + "\n", encoding="utf-8")
            grants_key_path.write_text(GRANTS_KEY.hex() + "\n", encoding="utf-8")
            os.chmod(pairing_key_path, 0o600)
            os.chmod(grants_key_path, 0o600)
        manifest_path = self.root / "manifest.json"
        if not manifest_path.exists():
            target = self.store.read().target
            manifest_path.write_text(json.dumps({
                "manifest_id": self.manifest.manifest_id,
                "version": self.manifest.version,
                "target_id": target.target_id,
                "binding_version": target.binding_version,
                "entries": [
                    {"item_id": e.item_id, "key": e.key, "text": e.text, "revision": e.revision}
                    for e in self.manifest.entries
                ],
            }, ensure_ascii=False), encoding="utf-8")
        argv = [
            "--private-dir", str(self.private),
            "--anchor-dir", str(self.anchor),
            "--backend", "sqlite",
            "--physical-id", self.provider.identity.physical_id,
            "--scope", "global",
            "--pairing-key-file", str(pairing_key_path),
            "--grants-key-file", str(grants_key_path),
            "--manifest-file", str(manifest_path),
            *extra,
        ]
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = owner_cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_headless_cli_previews_approves_lists_revokes_and_queries_events(self):
        device, token = self.register_device("无图形服务器")
        request = self.create_grant_request(token, "inst-cli", "Codex")
        code, out, err = self._run_cli("pending-grants")
        self.assertEqual(code, 0, err)
        pending = json.loads(out)
        self.assertEqual(pending["requests"][0]["request_id"], request["request_id"])

        code, out, err = self._run_cli("preview-grant", request["request_id"], "--item-id", "p1", "--hours", "24")
        self.assertEqual(code, 0, err)
        preview = json.loads(out)
        self.assertEqual(preview["items"][0]["item_id"], "p1")
        self.assertEqual(preview["preview_version"], self.grants.owner_preview(self.owner, request["request_id"], item_ids=["p1"]).preview_version)

        code, out, err = self._run_cli(
            "approve-grant",
            request["request_id"],
            "--item-id", "p1",
            "--manifest-version", preview["manifest_version"],
            "--preview-version", preview["preview_version"],
            "--hours", "24",
            "--epoch", str(preview["epoch"]),
        )
        self.assertEqual(code, 0, err)
        approved = json.loads(out)
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(approved["allowed_item_ids"], ["p1"])

        issued = self.grants.exchange_grant(request["request_id"], request["claim_code"], token)
        self.assertEqual(issued.status, 200)
        code, out, err = self._run_cli("devices")
        self.assertEqual(code, 0, err)
        devices = json.loads(out)["devices"]
        self.assertEqual(devices[0]["device_id"], device.device_id)
        self.assertEqual(devices[0]["active_grant_count"], 1)
        code, out, err = self._run_cli(
            "revoke-grant", issued.body["grant_id"], "--epoch", str(self.store.read().epoch), "--request-id", "op-cli-revoke-001"
        )
        self.assertEqual(code, 0, err)
        revoked = json.loads(out)
        self.assertEqual(revoked["invalidated_grant_count"], 1)
        code, out, err = self._run_cli("events", "--limit", "2")
        self.assertEqual(code, 0, err)
        events = json.loads(out)
        self.assertEqual(len(events["events"]), 2)
        self.assertIsNotNone(events["next_cursor"])
        code, out, err = self._run_cli("device", device.device_id)
        self.assertEqual(code, 0, err)
        detail = json.loads(out)
        self.assertEqual(detail["applications"][0]["status"], "revoked")
        self.assertNotIn(issued.body["app_token"], out + err)
        self.assertNotIn(request["claim_code"], out + err)

    def test_headless_cli_refuses_broad_key_permissions_without_echoing_secret(self):
        _device, token = self.register_device("无图形服务器")
        self.create_grant_request(token)
        # Create key files then deliberately broaden one.
        code, _out, err = self._run_cli("pending-grants")
        self.assertEqual(code, 0, err)
        key_path = self.root / "grants.key"
        os.chmod(key_path, 0o644)
        code, out, err = self._run_cli("pending-grants")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertNotIn(GRANTS_KEY.hex(), err)
        self.assertEqual(json.loads(err)["error"]["status"], 400)


if __name__ == "__main__":
    unittest.main()
