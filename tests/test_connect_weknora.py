"""Simulated WeKnora transport tests for the T06 read-only source."""
from __future__ import annotations

from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from email.message import Message
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from types import SimpleNamespace
from unittest import mock

from connect_auth_helpers import (
    Clock,
    GRANTS_KEY,
    LEGACY_TOKEN,
    PAIRING_KEY,
    T0,
    UTC,
)
from onemem_connect import (
    AuthenticationError,
    BootstrapService,
    ConnectControl,
    ConnectRuntime,
    GrantFailure,
    GrantsService,
    InMemoryTransport,
    LocalOwnerAuthorizer,
    OwnerService,
    OwnerSession,
    PairingService,
    SourceManifestProvider,
    StateStore,
    TargetBackendMismatch,
    TargetIdentity,
    TargetIdentityUnavailable,
    TargetReplaced,
    WEKNORA_SOURCE_DETAIL_LIMIT,
    WEKNORA_SOURCE_FINAL_RESERVE_SECONDS,
    WEKNORA_SOURCE_PAGE_SIZE,
    WEKNORA_SOURCE_SCAN_LIMIT,
    WeKnoraMemorySource,
    WeKnoraTargetProvider,
    build_manifest,
    weknora_target_identity,
)

import server  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]
BASE = "/memory-connect/v1"
API_KEY = "fixture-weknora-key-not-real-0123456789"
BASE_URL = "https://weknora.fixture.invalid/api"
MAIN_KB = "kb-main"


def json_bytes(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def utc_text(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


class FakeWeKnoraTransport:
    """In-memory stand-in for ``server.api_request``; no sockets are used."""

    def __init__(self, kb_id=MAIN_KB, base_url=BASE_URL, *, inline=True):
        self.kb_id = kb_id
        self.base_url = base_url
        self.kb_created = "2026-01-01T00:00:00Z"
        self.docs = {}
        self._sequence = 0
        self.inline = inline
        self.inline_ids = None
        self.calls = []
        self.kb_calls = 0
        self.list_calls = 0
        self.detail_calls = 0
        self.kb_status = 200
        self.kb_timeout = False
        self.list_status = 200
        self.list_timeout = False
        self.detail_status = {}
        self.detail_timeout_ids = set()
        self.fake_total = None
        self.list_transform = None
        self.on_kb = None
        self.on_list = None
        self.on_detail = None
        self.forbidden_paths = []
        self._lock = threading.RLock()

    def add_doc(self, doc):
        with self._lock:
            if "created_at" not in doc:
                self._sequence += 1
                doc = {**doc, "created_at": "2026-01-01T00:00:%06dZ" % self._sequence}
            self.docs[doc["id"]] = deepcopy(doc)
            return deepcopy(doc)

    def update_doc(self, doc_id, **changes):
        with self._lock:
            self.docs[doc_id].update(deepcopy(changes))

    def remove_doc(self, doc_id):
        with self._lock:
            self.docs.pop(doc_id, None)

    def _main_docs(self):
        with self._lock:
            rows = [deepcopy(doc) for doc in self.docs.values() if doc.get("knowledge_base_id") == self.kb_id]
        rows.sort(key=lambda row: (row.get("created_at") or "", row.get("id") or ""), reverse=True)
        return rows

    def _list_row(self, doc):
        row = deepcopy(doc)
        include = doc["id"] in self.inline_ids if self.inline_ids is not None else self.inline
        if not include:
            row["metadata"] = {}
        return row

    def _record(self, cfg, method, path, *, retry, timeout):
        self.calls.append({
            "method": method,
            "path": path,
            "retry": retry,
            "timeout": timeout,
            "cfg_keys": tuple(sorted(cfg)),
            "kb_id": cfg.get("WEKNORA_KB_ID"),
            "api_key_present": bool(cfg.get("WEKNORA_API_KEY")),
        })

    def request(self, cfg, method, path, payload=None, *, retry=True, timeout=20):
        self._record(cfg, method, path, retry=retry, timeout=timeout)
        if method != "GET":
            raise AssertionError("unexpected WeKnora method: %s" % method)
        split = urllib.parse.urlsplit(path)
        clean_path = urllib.parse.unquote(split.path)
        if clean_path.startswith("/api/v1/chunks/") or clean_path.endswith(("/hybrid-search", "/knowledge-search")):
            self.forbidden_paths.append(clean_path)
            raise AssertionError("index or chunk endpoint must not be used: %s" % clean_path)

        kb_prefix = "/api/v1/knowledge-bases/" + self.kb_id
        if clean_path == kb_prefix:
            self.kb_calls += 1
            if self.on_kb is not None:
                self.on_kb(self.kb_calls)
            if self.kb_timeout:
                raise TimeoutError("synthetic KB timeout")
            if self.kb_status != 200:
                return self.kb_status, {}
            return 200, {"success": True, "data": {
                "id": self.kb_id,
                "name": "Synthetic main knowledge base",
                "created_at": self.kb_created,
            }}

        if clean_path == kb_prefix + "/knowledge":
            self.list_calls += 1
            if self.on_list is not None:
                self.on_list(self.list_calls)
            if self.list_timeout:
                raise TimeoutError("synthetic catalog timeout")
            if self.list_status != 200:
                return self.list_status, {}
            query = urllib.parse.parse_qs(split.query)
            page = int(query.get("page", ["1"])[0])
            size = int(query.get("page_size", ["50"])[0])
            rows = self._main_docs()
            if self.list_transform is not None:
                rows = self.list_transform(rows)
            total = len(rows) if self.fake_total is None else self.fake_total
            start = (page - 1) * size
            payload_rows = [self._list_row(row) for row in rows[start:start + size]]
            data = {"success": True, "data": payload_rows}
            if total is not None:
                data["total"] = total
            return 200, data

        if clean_path.startswith("/api/v1/knowledge/"):
            doc_id = clean_path.rsplit("/", 1)[-1]
            self.detail_calls += 1
            if self.on_detail is not None:
                self.on_detail(doc_id, self.detail_calls)
            if doc_id in self.detail_timeout_ids:
                raise TimeoutError("synthetic detail timeout")
            if doc_id in self.detail_status:
                status = self.detail_status[doc_id]
                return status, {} if status != 200 else {"success": True, "data": deepcopy(self.docs[doc_id])}
            with self._lock:
                if doc_id not in self.docs:
                    return 404, {}
                return 200, {"success": True, "data": deepcopy(self.docs[doc_id])}

        raise AssertionError("unexpected WeKnora path: %s" % clean_path)

    def __call__(self, cfg, method, path, payload=None, *, retry=True, timeout=20):
        return self.request(cfg, method, path, payload, retry=retry, timeout=timeout)


class WeKnoraTestBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="onemem-t06-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.clock = Clock(T0)
        self.authorizer = LocalOwnerAuthorizer()
        self.owner = OwnerSession("synthetic-owner", local=True, writable=True, project_locked=False)
        self.remote = FakeWeKnoraTransport()
        self.cfg = {
            "MEMORY_BACKEND": "weknora",
            "WEKNORA_BASE_URL": BASE_URL,
            "WEKNORA_API_KEY": API_KEY,
            "WEKNORA_KB_ID": MAIN_KB,
            "WEKNORA_ARCHIVE_KB_ID": "kb-archive",
            "WEKNORA_HISTORY_KB_ID": "kb-history",
            "WEKNORA_VERIFY_SSL": "true",
            "MEMORY_DB_PATH": "/synthetic/never-used.db",
        }
        self.install(scope="global", remote=self.remote, cfg=self.cfg)

    def install(
        self,
        *,
        scope="global",
        remote=None,
        cfg=None,
        private_name="private",
        anchor_name="rollback-anchor",
        source_scope=None,
        deadline_seconds=1.5,
        final_reserve_seconds=WEKNORA_SOURCE_FINAL_RESERVE_SECONDS,
        max_scan_rows=WEKNORA_SOURCE_SCAN_LIMIT,
        max_detail_reads=WEKNORA_SOURCE_DETAIL_LIMIT,
        page_size=WEKNORA_SOURCE_PAGE_SIZE,
    ):
        remote = remote or self.remote
        cfg = cfg or self.cfg
        self.active_scope = scope
        self.active_remote = remote
        self.private = self.root / private_name
        self.anchor = self.root / anchor_name
        self.target_provider = WeKnoraTargetProvider(cfg, transport=remote, scope=scope)
        self.store = StateStore(
            self.private,
            anchor_dir=self.anchor,
            clock=self.clock,
            target_provider=self.target_provider,
        )
        self.store.initialize()
        self.pairing = PairingService(
            self.store,
            pairing_key=PAIRING_KEY,
            owner_authorizer=self.authorizer,
            clock=self.clock,
        )
        self.source = WeKnoraMemorySource(
            self.store,
            cfg,
            scope=scope if source_scope is None else source_scope,
            transport=remote,
            max_scan_rows=max_scan_rows,
            max_detail_reads=max_detail_reads,
            page_size=page_size,
            deadline_seconds=deadline_seconds,
            final_reserve_seconds=final_reserve_seconds,
        )
        self.manifest_provider = SourceManifestProvider(
            self.store,
            self.source,
            clock=self.clock,
            deadline_seconds=deadline_seconds,
        )
        self.grants = GrantsService(
            self.store,
            grants_key=GRANTS_KEY,
            owner_authorizer=self.authorizer,
            clock=self.clock,
            manifest_provider=self.manifest_provider,
        )
        self.bootstrap = BootstrapService(self.grants, self.manifest_provider, clock=self.clock)
        self.owner_service = OwnerService(
            self.store,
            self.pairing,
            self.grants,
            authorizer=self.authorizer,
            clock=self.clock,
            bootstrap=self.bootstrap,
        )
        self.control = ConnectControl(self.pairing, grants=self.grants, enabled=True)
        self.transport = InMemoryTransport(self.control, default_source="synthetic-source-a")

    def build_markdown(
        self,
        memory_type,
        scope,
        title,
        body,
        *,
        tags=None,
        predecessor=None,
        extras=None,
        updated="2026-01-01",
        lang="zh",
    ):
        draft = server._draft({
            "type": memory_type,
            "scope": scope,
            "title": title,
            "content": body,
            "tags": tags or [],
        }, lang)
        content = server._draft_body(draft, updated)
        segments = []
        for name, value in (extras or {}).items():
            segments.append((name, value))
        if predecessor:
            segments.append(("Supersedes", predecessor))
        if segments:
            inserted = "".join(" | %s: %s" % (name, value) for name, value in segments)
            content = content.replace(" | Updated:", inserted + " | Updated:", 1)
        return draft["title"], content

    def seed_doc(
        self,
        doc_id,
        memory_type,
        scope,
        title,
        body,
        *,
        remote=None,
        kb_id=None,
        tags=None,
        predecessor=None,
        extras=None,
        updated="2026-01-01",
        lang="zh",
        raw_content=None,
        raw_title=None,
        created_at=None,
        updated_at=None,
    ):
        remote = remote or self.remote
        if raw_content is None:
            stored_title, content = self.build_markdown(
                memory_type,
                scope,
                title,
                body,
                tags=tags,
                predecessor=predecessor,
                extras=extras,
                updated=updated,
                lang=lang,
            )
        else:
            stored_title = raw_title if raw_title is not None else title
            content = raw_content
        doc = {
            "id": doc_id,
            "title": stored_title,
            "knowledge_base_id": kb_id or remote.kb_id,
            "metadata": {"content": content},
            "parse_status": "completed",
            "updated_at": updated_at or (updated[:10] + "T08:00:00Z"),
        }
        if created_at is not None:
            doc["created_at"] = created_at
        return remote.add_doc(doc)

    def seed_fragment(self, doc_id, title="[L1-Pref] 仅索引片段", *, remote=None, kb_id=None, created_at=None):
        remote = remote or self.remote
        doc = {
            "id": doc_id,
            "title": title,
            "knowledge_base_id": kb_id or remote.kb_id,
            "metadata": {},
            "parse_status": "completed",
            "updated_at": "2026-01-01T08:00:00Z",
        }
        if created_at is not None:
            doc["created_at"] = created_at
        return remote.add_doc(doc)

    def register_device(self, label="公司电脑", token=None, redeemed_at=None):
        token = token or ("mmcp_" + secrets.token_urlsafe(32))
        device = self.store.register_device(
            self.store.read().epoch,
            label=label,
            token=token,
            now=self.clock.value if redeemed_at is None else redeemed_at,
        )
        return device, token

    def create_grant_request(self, device_token, app_instance_id="inst-a", app_label="Codex"):
        return self.grants.create_grant(device_token, app_instance_id, app_label, "bootstrap.read").body

    def all_available(self, device_token, *, app_instance_id="inst-a", app_label="Codex", hours=24):
        request = self.create_grant_request(device_token, app_instance_id, app_label)
        preview = self.grants.owner_preview(self.owner, request["request_id"], duration_hours=hours)
        return request, preview

    def issue_selected(self, device_token, item_ids, *, app_instance_id="inst-a", app_label="Codex", hours=24):
        request = self.create_grant_request(device_token, app_instance_id, app_label)
        preview = self.grants.owner_preview(
            self.owner,
            request["request_id"],
            item_ids=list(item_ids),
            duration_hours=hours,
        )
        approved = self.grants.owner_decide(
            self.owner,
            request["request_id"],
            "approve",
            item_ids=list(item_ids),
            manifest_version=preview.manifest_version,
            preview_version=preview.preview_version,
            duration_hours=hours,
            expected_epoch=preview.epoch,
        )
        operation = self.grants.exchange_grant(request["request_id"], request["claim_code"], device_token)
        self.assertEqual(operation.status, 200)
        return request, preview, approved, operation.body

    def make_runtime(self, *, enabled=True, extra_handlers=None):
        handlers = {"memory_bootstrap": self.bootstrap.handle_tool}
        if extra_handlers:
            handlers.update(extra_handlers)
        return ConnectRuntime.from_services(
            self.pairing,
            self.grants,
            enabled=enabled,
            mcp_handlers=handlers,
            legacy_token=LEGACY_TOKEN,
            server_version="test-1.0",
        )

    def invoke_http(self, method, path, *, body=b"", headers=None, runtime=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        message = Message()
        for key, value in (headers or {}).items():
            message[key] = value
        if body or method == "POST":
            if message.get("Content-Length") is None:
                message["Content-Length"] = str(len(body))
        handler = object.__new__(server.MCPHTTPHandler)
        handler.server = SimpleNamespace(project_profiles=None, connect_runtime=runtime)
        handler.path = path
        handler.headers = message
        handler.rfile = io.BytesIO(body)
        handler.wfile = io.BytesIO()
        handler.request_version = "HTTP/1.1"
        handler.client_address = ("192.0.2.10", 44000)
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
        data = json.loads(raw) if raw else None
        return SimpleNamespace(status=result["status"], data=data, raw=raw, headers=response_headers)

    def mcp_call(self, runtime, app_token, arguments=None, *, req_id=1):
        payload = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": "memory_bootstrap", "arguments": {} if arguments is None else arguments},
        }
        headers = {"Content-Type": "application/json"}
        if app_token is not None:
            headers["Authorization"] = "Bearer " + app_token
        return self.invoke_http(
            "POST",
            "/memory-connect/mcp",
            body=json_bytes(payload),
            headers=headers,
            runtime=runtime,
        )

    def stored_text(self):
        return self.store.state_path.read_text(encoding="utf-8") + self.store.anchor_path.read_text(encoding="utf-8")


class TargetIdentityTests(WeKnoraTestBase):
    def test_identity_uses_only_configured_main_kb_and_never_persists_secret(self):
        for bad in (
            None,
            {},
            {"WEKNORA_BASE_URL": BASE_URL, "WEKNORA_API_KEY": API_KEY},
            {"WEKNORA_BASE_URL": "https://weknora.fixture.invalid", "WEKNORA_API_KEY": "", "WEKNORA_KB_ID": MAIN_KB},
            {"WEKNORA_BASE_URL": "file:///tmp/x", "WEKNORA_API_KEY": API_KEY, "WEKNORA_KB_ID": MAIN_KB},
            {"WEKNORA_BASE_URL": BASE_URL, "WEKNORA_API_KEY": API_KEY, "WEKNORA_KB_ID": "../other"},
        ):
            with self.subTest(bad=bad), self.assertRaises(TargetIdentityUnavailable):
                weknora_target_identity(bad, transport=self.remote)
        with self.assertRaises(ValueError):
            WeKnoraTargetProvider({**self.cfg, "MEMORY_BACKEND": "sqlite"}, transport=self.remote)
        with self.assertRaises(ValueError):
            WeKnoraMemorySource(self.store, {**self.cfg, "MEMORY_BACKEND": "sqlite"}, transport=self.remote)

        first = weknora_target_identity(self.cfg, transport=self.remote)
        second = weknora_target_identity(self.cfg, transport=self.remote)
        self.assertEqual(first, second)
        self.assertEqual((first.backend, first.scope), ("weknora", "global"))
        self.assertIn(MAIN_KB, first.physical_id)
        self.assertIn("weknora.fixture.invalid", first.physical_id)
        self.assertIn("2026-01-01T00:00:00Z", first.physical_id)

        rotated_key = weknora_target_identity({**self.cfg, "WEKNORA_API_KEY": "another-synthetic-key"}, transport=self.remote)
        self.assertEqual(first.physical_id, rotated_key.physical_id)
        moved_host = weknora_target_identity(
            {**self.cfg, "WEKNORA_BASE_URL": "https://other-weknora.fixture.invalid/api"}, transport=self.remote
        )
        self.assertNotEqual(first.physical_id, moved_host.physical_id)
        self.remote.kb_created = "2026-02-01T00:00:00Z"
        self.assertNotEqual(first.physical_id, weknora_target_identity(self.cfg, transport=self.remote).physical_id)

        self.assertNotIn(API_KEY, self.stored_text())
        self.assertNotIn(first.physical_id, self.stored_text())
        for call in self.remote.calls:
            self.assertEqual(call["method"], "GET")
            self.assertFalse(call["retry"])
            self.assertGreater(call["timeout"], 0)
            self.assertNotIn("WEKNORA_ARCHIVE_KB_ID", call["cfg_keys"])
            self.assertNotIn("WEKNORA_HISTORY_KB_ID", call["cfg_keys"])
            self.assertNotIn("MEMORY_DB_PATH", call["cfg_keys"])
            self.assertEqual(call["kb_id"], MAIN_KB)

    def test_missing_or_unreachable_main_kb_never_initializes_state(self):
        for status, timeout in ((404, False), (503, False), (200, True)):
            with self.subTest(status=status, timeout=timeout):
                remote = FakeWeKnoraTransport()
                remote.kb_status = status
                remote.kb_timeout = timeout
                provider = WeKnoraTargetProvider(self.cfg, transport=remote)
                private = self.root / ("missing-%s-%s" % (status, timeout))
                store = StateStore(
                    private,
                    anchor_dir=self.root / ("missing-anchor-%s-%s" % (status, timeout)),
                    clock=self.clock,
                    target_provider=provider,
                )
                with self.assertRaises(TargetIdentityUnavailable):
                    store.initialize()
                self.assertFalse(private.exists())
                self.assertFalse(store.state_path.exists())

    def test_constructor_rejects_invalid_limits_and_budgets(self):
        for kwargs in (
            {"max_scan_rows": 0},
            {"max_scan_rows": WEKNORA_SOURCE_SCAN_LIMIT + 1},
            {"max_detail_reads": -1},
            {"max_detail_reads": WEKNORA_SOURCE_DETAIL_LIMIT + 1},
            {"page_size": 0},
            {"page_size": 101},
            {"deadline_seconds": 0},
            {"final_reserve_seconds": -0.01},
            {"final_reserve_seconds": 1.5},
            {"scope": ""},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                WeKnoraMemorySource(self.store, self.cfg, transport=self.remote, **kwargs)
        with self.assertRaises(ValueError):
            WeKnoraTargetProvider(self.cfg, transport=self.remote, timeout_seconds=0)

    def test_scan_requires_weknora_binding_exact_scope_and_current_target(self):
        self.seed_doc("private-pref", "preference", "Personal", "私人规则", "PRIVATE-ONLY。")
        sqlite_store = StateStore(
            self.root / "sqlite-binding",
            anchor_dir=self.root / "sqlite-anchor",
            clock=self.clock,
            target_provider=lambda: TargetIdentity("sqlite", "db-inode-1", "global"),
        )
        sqlite_store.initialize()
        with self.assertRaises(TargetBackendMismatch):
            WeKnoraMemorySource(sqlite_store, self.cfg, transport=self.remote).scan("global")

        list_before = self.remote.list_calls
        wrong_scope = self.source.scan("Personal")
        self.assertFalse(wrong_scope.complete)
        self.assertEqual(wrong_scope.reason, "scope_mismatch")
        self.assertEqual(wrong_scope.documents, ())
        wrong_configured = WeKnoraMemorySource(
            self.store, self.cfg, scope="Personal", transport=self.remote
        ).scan("global")
        self.assertFalse(wrong_configured.complete)
        self.assertEqual(wrong_configured.reason, "scope_mismatch")
        self.assertEqual(self.remote.list_calls, list_before)

        other_remote = FakeWeKnoraTransport(kb_id="kb-other", base_url=BASE_URL)
        other_cfg = {**self.cfg, "WEKNORA_KB_ID": "kb-other"}
        with self.assertRaises(TargetReplaced):
            WeKnoraMemorySource(self.store, other_cfg, transport=other_remote).scan("global")
        self.assertEqual(other_remote.list_calls, 0)

        self.remote.kb_created = "2026-03-01T00:00:00Z"
        with self.assertRaises(TargetReplaced):
            self.source.scan("global")
        self.assertEqual(self.remote.list_calls, list_before)

    def test_default_transport_wires_only_validated_main_config_and_retry_disabled(self):
        self.seed_doc("p1", "preference", "global", "语言", "DEFAULT-TRANSPORT。")
        with mock.patch.object(server, "api_request", side_effect=self.remote.request) as api:
            provider = WeKnoraTargetProvider(self.cfg)
            store = StateStore(
                self.root / "default-private",
                anchor_dir=self.root / "default-anchor",
                clock=self.clock,
                target_provider=provider,
            )
            store.initialize()
            scan = WeKnoraMemorySource(store, self.cfg).scan("global")
        self.assertTrue(scan.complete, scan.reason)
        self.assertEqual([doc.body for doc in scan.documents], ["DEFAULT-TRANSPORT。"])
        self.assertGreaterEqual(api.call_count, 5)
        for call in api.call_args_list:
            passed_cfg = call.args[0]
            self.assertNotIn("WEKNORA_ARCHIVE_KB_ID", passed_cfg)
            self.assertNotIn("WEKNORA_HISTORY_KB_ID", passed_cfg)
            self.assertNotIn("MEMORY_DB_PATH", passed_cfg)
            self.assertEqual(passed_cfg["WEKNORA_KB_ID"], MAIN_KB)
            self.assertFalse(call.kwargs["retry"])
            self.assertGreater(call.kwargs["timeout"], 0)


class SourceMappingTests(WeKnoraTestBase):
    def test_exact_scope_keys_profile_offsets_and_foreign_material_are_excluded(self):
        self.seed_doc("doc-lang", "preference", "global", "回复语言", "优先使用简体中文。")
        self.seed_doc("doc-habit", "habit", "global", "评审习惯", "提交前先运行隔离测试。")
        profile_body = "😀 e\u0301 否定：不要用英文。第一句“引号”。\n条件：除非用户明确要求。"
        self.seed_doc("doc-profile", "profile", "global", "个人核心画像", profile_body)
        self.seed_doc("doc-same-title", "preference", "global", "回复语言", "Always reply in English.")
        self.seed_doc("doc-private", "preference", "Personal", "回复语言", "PRIVATE-SAME-TITLE。")
        self.seed_doc("doc-project", "project", "global", "项目", "NONELIGIBLE-PROJECT。")
        self.seed_doc("doc-legacy", "preference", "global", "回复语言", "LEGACY-UNKNOWN", raw_content="plain text")
        self.seed_doc("doc-archive", "preference", "global", "归档", "ARCHIVE-COPY。", kb_id="kb-archive")
        self.seed_doc("doc-history", "preference", "global", "历史", "HISTORY-COPY。", kb_id="kb-history")

        scan = self.source.scan("global")
        self.assertTrue(scan.complete, scan.reason)
        self.assertEqual(scan.verified_at, utc_text(T0))
        by_id = {doc.doc_id: doc for doc in scan.documents}
        self.assertEqual(set(by_id), {"doc-lang", "doc-habit", "doc-profile", "doc-same-title"})
        self.assertTrue(all(doc.scope == "global" for doc in scan.documents))
        self.assertTrue(all(doc.status == "active" for doc in scan.documents))

        lang_span = by_id["doc-lang"].spans[0]
        same_span = by_id["doc-same-title"].spans[0]
        self.assertEqual(lang_span.key, same_span.key)
        self.assertTrue(lang_span.key.startswith("pref."))
        self.assertEqual(by_id["doc-habit"].spans[0].key[:5], "habit")

        profile = by_id["doc-profile"]
        self.assertEqual(profile.body, profile_body)
        self.assertEqual(
            [profile.body[span.start:span.end] for span in profile.spans],
            ["😀 e\u0301 否定：不要用英文。", "第一句“引号”。", "条件：除非用户明确要求。"],
        )
        self.assertEqual([(span.start, span.end) for span in profile.spans], [(0, 14), (14, 22), (23, 35)])
        self.assertEqual(len({span.key for span in profile.spans}), 3)

        snap = self.store.read()
        built = build_manifest(
            scan,
            scope="global",
            target_id=snap.target.target_id,
            binding_version=snap.target.binding_version,
            now=self.clock.value,
        )
        texts = {entry.text for entry in built.snapshot.entries}
        self.assertIn("优先使用简体中文。", texts)
        self.assertIn("提交前先运行隔离测试。", texts)
        self.assertIn("Always reply in English.", texts)
        for hidden in (
            "PRIVATE-SAME-TITLE。", "NONELIGIBLE-PROJECT。", "LEGACY-UNKNOWN", "ARCHIVE-COPY。", "HISTORY-COPY。"
        ):
            self.assertNotIn(hidden, texts)
            self.assertNotIn(hidden, repr(scan))
            self.assertNotIn(hidden, repr(built))

        # Inline list rows avoid discovery reads; only in-scope eligible
        # originals are fetched again for final verification.
        self.assertEqual(self.remote.detail_calls, 4)
        self.assertEqual(self.remote.list_calls, 2)
        self.assertEqual(self.remote.forbidden_paths, [])
        list_timeouts = [
            call["timeout"] for call in self.remote.calls if "/knowledge?" in call["path"]
        ]
        detail_timeouts = [
            call["timeout"] for call in self.remote.calls
            if "/api/v1/knowledge/" in call["path"] and not call["path"].endswith("/knowledge")
        ]
        self.assertLessEqual(list_timeouts[0], 1.15)
        self.assertLessEqual(max(list_timeouts[1:]), 1.5)
        self.assertLessEqual(max(detail_timeouts), 1.46)
        for call in self.remote.calls:
            path = urllib.parse.urlsplit(call["path"]).path
            self.assertNotIn("kb-archive", path)
            self.assertNotIn("kb-history", path)
            self.assertNotIn("/chunks/", path)
            self.assertNotIn("hybrid-search", path)
            self.assertNotIn("knowledge-search", path)

    def test_optional_header_metadata_and_unverifiable_documents_pause_independently(self):
        future = utc_text(T0 + timedelta(hours=1))
        past = utc_text(T0 - timedelta(hours=1))
        self.seed_doc(
            "doc-lang", "preference", "global", "回复语言", "优先使用简体中文。",
            extras={"Key": "reply.language", "Priority": "40", "Expires": future},
        )
        self.seed_doc(
            "doc-style", "preference", "global", "评审结构", "先给结论，再列风险。",
            extras={"Key": "review.structure", "Priority": "30"},
        )
        self.seed_doc(
            "doc-habit", "habit", "global", "评审习惯", "提交前先运行隔离测试。",
            extras={"Priority": "20"},
        )
        self.seed_doc(
            "doc-expired", "preference", "global", "过期规则", "EXPIRED-PREFERENCE。",
            extras={"Expires": past},
        )
        for doc_id, title, body, extra in (
            ("doc-bad-priority", "坏优先级", "BAD-PRIORITY。", {"Priority": "high"}),
            ("doc-bad-expiry", "坏期限", "BAD-EXPIRY。", {"Expires": "tomorrow"}),
            ("doc-bad-key", "坏键", "BAD-KEY。", {"Key": "Reply Language"}),
        ):
            self.seed_doc(doc_id, "preference", "global", title, body, extras=extra)
        self.seed_doc(
            "doc-long-profile-key", "profile", "global", "长键画像", "一句。二句。",
            extras={"Key": "a" * 128},
        )
        self.seed_doc(
            "doc-empty-body", "preference", "global", "空正文", "unused",
            raw_title="[L1-Pref] 空正文",
            raw_content=(
                "# [L1-Pref] 空正文\n\n"
                "> Type: preference | Scope: global | Status: active | Updated: 2026-01-01\n"
                "> Tags: [] | Source-Agent: unknown\n\n   \n"
            ),
        )
        self.seed_doc("doc-old-extra", "preference", "global", "旧规则", "OLD-EXTRA。")
        self.seed_doc(
            "doc-new-extra", "preference", "global", "旧规则", "NEW-EXTRA。",
            predecessor="doc-old-extra",
            extras={"Key": "review.extra", "Priority": "50"},
        )
        self.seed_fragment("doc-fragment", "[L1-Pref] 只有索引片段")

        scan = self.source.scan("global")
        self.assertTrue(scan.complete, scan.reason)
        by_id = {doc.doc_id: doc for doc in scan.documents}
        self.assertEqual(by_id["doc-lang"].spans[0].key, "reply.language")
        self.assertEqual(by_id["doc-lang"].spans[0].priority, 40)
        self.assertEqual(by_id["doc-lang"].spans[0].expires_at, future)
        self.assertEqual(by_id["doc-habit"].spans[0].priority, 20)
        self.assertNotIn("doc-old-extra", by_id)
        self.assertEqual(by_id["doc-new-extra"].spans[0].key, "review.extra")
        self.assertEqual(by_id["doc-new-extra"].spans[0].priority, 50)
        for bad in (
            "doc-bad-priority", "doc-bad-expiry", "doc-bad-key", "doc-long-profile-key", "doc-fragment"
        ):
            self.assertEqual(by_id[bad].status, "unverifiable")
        self.assertEqual(by_id["doc-fragment"].body, "")
        self.assertNotIn("doc-empty-body", by_id)

        snap = self.store.read()
        built = build_manifest(
            scan,
            scope="global",
            target_id=snap.target.target_id,
            binding_version=snap.target.binding_version,
            now=self.clock.value,
        )
        texts = {entry.text: entry for entry in built.snapshot.entries}
        self.assertEqual(
            set(texts),
            {"优先使用简体中文。", "先给结论，再列风险。", "提交前先运行隔离测试。", "NEW-EXTRA。"},
        )
        self.assertEqual(texts["优先使用简体中文。"].priority, 40)
        self.assertNotIn("EXPIRED-PREFERENCE。", texts)
        self.assertTrue(
            {"doc-bad-priority", "doc-bad-expiry", "doc-bad-key", "doc-long-profile-key", "doc-fragment"}
            .issubset(set(built.unverified_doc_ids))
        )

    def test_supersede_chain_branch_cycle_and_closed_tags(self):
        self.seed_doc("a", "preference", "global", "规则", "旧规则。")
        self.seed_doc("b", "preference", "global", "规则", "新规则。", predecessor="a")
        self.seed_doc("d", "preference", "global", "独立", "独立规则。")
        scan = self.source.scan("global")
        by_id = {doc.doc_id: doc for doc in scan.documents}
        self.assertEqual(set(by_id), {"b", "d"})
        self.assertTrue(all(doc.status == "active" for doc in scan.documents))

        self.seed_doc("c", "preference", "global", "规则", "分支规则。", predecessor="a")
        scan = self.source.scan("global")
        by_id = {doc.doc_id: doc for doc in scan.documents}
        self.assertEqual(by_id["b"].status, "unverifiable")
        self.assertEqual(by_id["c"].status, "unverifiable")
        self.assertEqual(by_id["d"].status, "active")
        self.assertNotIn("a", by_id)

        self.remote.remove_doc("c")
        scan = self.source.scan("global")
        by_id = {doc.doc_id: doc for doc in scan.documents}
        self.assertEqual(by_id["b"].status, "active")

        title, content = self.build_markdown("preference", "global", "规则", "旧规则。", predecessor="b")
        self.remote.update_doc("a", title=title, metadata={"content": content})
        scan = self.source.scan("global")
        by_id = {doc.doc_id: doc for doc in scan.documents}
        self.assertEqual(by_id["a"].status, "unverifiable")
        self.assertEqual(by_id["b"].status, "unverifiable")
        self.assertEqual(by_id["d"].status, "active")

        self.seed_doc("closed", "preference", "global", "已结项", "CLOSED-RULE。", tags=["已结项"])
        self.seed_doc("self", "preference", "global", "自环", "SELF-CYCLE。", predecessor="self")
        scan = self.source.scan("global")
        by_id = {doc.doc_id: doc for doc in scan.documents}
        self.assertNotIn("closed", by_id)
        self.assertEqual(by_id["self"].status, "unverifiable")
        self.assertEqual(by_id["d"].status, "active")

    def test_fragment_only_item_is_unverifiable_while_independent_original_remains(self):
        self.seed_fragment("doc-f1", "[L1-Pref] 语言")
        self.seed_doc("doc-p2", "preference", "global", "评审结构", "P2-INDEPENDENT。")
        before_detail = self.remote.detail_calls
        scan = self.source.scan("global")
        self.assertTrue(scan.complete, scan.reason)
        by_id = {doc.doc_id: doc for doc in scan.documents}
        self.assertEqual(by_id["doc-f1"].status, "unverifiable")
        self.assertEqual(by_id["doc-f1"].body, "")
        self.assertEqual(by_id["doc-p2"].status, "active")
        self.assertEqual(self.remote.detail_calls - before_detail, 2)
        self.assertEqual(self.remote.forbidden_paths, [])

        snap = self.store.read()
        built = build_manifest(
            scan,
            scope="global",
            target_id=snap.target.target_id,
            binding_version=snap.target.binding_version,
            now=self.clock.value,
        )
        self.assertEqual([entry.text for entry in built.snapshot.entries], ["P2-INDEPENDENT。"])
        self.assertIn("doc-f1", built.unverified_doc_ids)

        fragment_remote = FakeWeKnoraTransport()
        self.seed_fragment("only-fragment", "[L1-Pref] 语言", remote=fragment_remote)
        self.install(
            scope="global",
            remote=fragment_remote,
            private_name="fragment-private",
            anchor_name="fragment-anchor",
        )
        _device, token = self.register_device("片段库设备")
        request = self.create_grant_request(token)
        with self.assertRaises(GrantFailure) as empty:
            self.grants.owner_preview(self.owner, request["request_id"])
        self.assertEqual((empty.exception.status, empty.exception.code), (409, "empty_manifest"))


class PaginationAndDeadlineTests(WeKnoraTestBase):
    def make_source(self, **kwargs):
        return WeKnoraMemorySource(self.store, self.cfg, scope="global", transport=self.remote, **kwargs)

    def issue_for_texts(self, texts, *, device_label="目录复核设备"):
        _device, token = self.register_device(device_label)
        request, preview = self.all_available(token)
        by_text = {item.text: item.item_id for item in preview.available_items}
        item_ids = [by_text[text] for text in texts]
        selected = self.grants.owner_preview(
            self.owner,
            request["request_id"],
            item_ids=item_ids,
        )
        self.grants.owner_decide(
            self.owner,
            request["request_id"],
            "approve",
            item_ids=item_ids,
            manifest_version=selected.manifest_version,
            preview_version=selected.preview_version,
            duration_hours=24,
            expected_epoch=selected.epoch,
        )
        return self.grants.exchange_grant(
            request["request_id"], request["claim_code"], token
        ).body

    def test_catalog_pagination_duplicates_incomplete_pages_and_foreign_detail(self):
        for index in range(5):
            self.seed_doc("project-%d" % index, "project", "global", "项目%d" % index, "项目正文%d。" % index)
        source = self.make_source(page_size=2)
        scan = source.scan("global")
        self.assertTrue(scan.complete, scan.reason)
        self.assertEqual(scan.documents, ())
        self.assertEqual(self.remote.list_calls, 6)  # 3 initial pages + 3 stability pages.
        self.assertEqual(self.remote.detail_calls, 0)
        for call in self.remote.calls:
            if "/knowledge?" in call["path"]:
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(call["path"]).query)
                self.assertEqual(query["page_size"], ["2"])
                self.assertEqual(query["sort_by"], ["created_at"])
                self.assertEqual(query["sort_order"], ["desc"])
                self.assertNotIn("keyword", query)

        self.remote.list_calls = 0
        self.remote.list_transform = lambda rows: [rows[0], deepcopy(rows[0]), *rows[1:]]
        duplicate_page = source.scan("global")
        self.assertFalse(duplicate_page.complete)
        self.assertEqual(duplicate_page.reason, "catalog_unstable")
        self.assertEqual(duplicate_page.documents, ())

        self.remote.list_calls = 0
        self.remote.list_transform = lambda rows: [rows[0], rows[1], deepcopy(rows[0]), *rows[2:]]
        duplicate_across = source.scan("global")
        self.assertFalse(duplicate_across.complete)
        self.assertEqual(duplicate_across.reason, "catalog_unstable")
        self.assertEqual(duplicate_across.documents, ())

        self.remote.list_transform = None
        self.remote.fake_total = 10
        incomplete_page = source.scan("global")
        self.assertFalse(incomplete_page.complete)
        self.assertEqual(incomplete_page.reason, "catalog_unavailable")
        self.assertEqual(incomplete_page.documents, ())

        self.remote.fake_total = None
        foreign = {
            "id": "foreign-1",
            "title": "[L1-Pref] 外部库",
            "knowledge_base_id": "kb-other",
            "metadata": {"content": "FOREIGN-KB-CONTENT"},
            "created_at": "2027-01-01T00:00:00Z",
            "updated_at": "2026-01-01T08:00:00Z",
        }
        self.remote.add_doc(foreign)
        self.remote.list_transform = lambda rows: [deepcopy(foreign), *rows]
        self.seed_doc("main-project", "project", "global", "主库项目", "主库项目正文。")
        filtered = source.scan("global")
        self.assertTrue(filtered.complete, filtered.reason)
        self.assertNotIn("FOREIGN-KB-CONTENT", repr(filtered))
        self.assertNotIn("foreign-1", [doc.doc_id for doc in filtered.documents])
        main_detail = [
            call["path"] for call in self.remote.calls
            if "/api/v1/knowledge/" in call["path"] and not call["path"].endswith("/knowledge")
        ]
        self.assertTrue(any(path.endswith("/foreign-1") for path in main_detail))

    def test_default_scan_limit_accepts_1000_and_rejects_1001_with_zero_documents(self):
        template = (
            "# [L3-Project] 项目%04d\n\n"
            "> Type: project | Scope: global | Status: active | Updated: 2026-01-01\n"
            "> Tags: [] | Source-Agent: unknown\n\n项目正文%04d。\n"
        )
        with self.remote._lock:
            for index in range(1000):
                title = "[L3-Project] 项目%04d" % index
                self.remote.docs["bulk-%04d" % index] = {
                    "id": "bulk-%04d" % index,
                    "title": title,
                    "knowledge_base_id": MAIN_KB,
                    "metadata": {"content": template % (index, index)},
                    "parse_status": "completed",
                    "created_at": "2026-01-01T00:00:%06dZ" % index,
                    "updated_at": "2026-01-01T08:00:00Z",
                }
        scan = self.make_source(page_size=100, deadline_seconds=10.0).scan("global")
        self.assertTrue(scan.complete, scan.reason)
        self.assertEqual(scan.documents, ())

        with self.remote._lock:
            self.remote.docs["bulk-over"] = {
                "id": "bulk-over",
                "title": "[L3-Project] 超出上限",
                "knowledge_base_id": MAIN_KB,
                "metadata": {"content": template % (1001, 1001)},
                "parse_status": "completed",
                "created_at": "2026-02-01T00:00:00Z",
                "updated_at": "2026-01-01T08:00:00Z",
            }
        too_large = self.make_source(page_size=100).scan("global")
        self.assertFalse(too_large.complete)
        self.assertEqual(too_large.reason, "scan_limit")
        self.assertEqual(too_large.documents, ())
        self.assertEqual(self.remote.forbidden_paths, [])

    def test_directory_movement_between_reads_discards_whole_group(self):
        for doc_id in ("a", "b", "c", "d"):
            self.seed_doc(doc_id, "project", "global", "项目" + doc_id, "正文" + doc_id)
        inserted = {
            "id": "new",
            "title": "[L3-Project] 新进入",
            "knowledge_base_id": MAIN_KB,
            "metadata": {"content": "NEW-DIRECTORY-ENTRY"},
            "parse_status": "completed",
            "updated_at": "2026-01-01T08:00:00Z",
        }

        def move_after_enumeration(call_number):
            if call_number == 3:
                self.remote.add_doc(inserted)

        self.remote.on_list = move_after_enumeration
        scan = self.make_source(page_size=2).scan("global")
        self.assertFalse(scan.complete)
        self.assertEqual(scan.reason, "catalog_changed")
        self.assertEqual(scan.documents, ())
        self.assertNotIn("NEW-DIRECTORY-ENTRY", repr(scan))

    def test_whole_catalog_or_detail_timeout_discards_everything(self):
        self.seed_doc("g1", "preference", "global", "语言", "TIMEOUT-P1。")
        self.seed_doc("g2", "preference", "global", "结构", "TIMEOUT-P2。")
        self.remote.list_timeout = True
        scan = self.source.scan("global")
        self.assertFalse(scan.complete)
        self.assertEqual(scan.reason, "deadline")
        self.assertEqual(scan.documents, ())
        self.assertIsNone(scan.verified_at)

        self.remote.list_timeout = False
        self.remote.detail_timeout_ids.add("g1")
        detail_timeout = self.source.scan("global")
        self.assertFalse(detail_timeout.complete)
        self.assertEqual(detail_timeout.reason, "deadline")
        self.assertEqual(detail_timeout.documents, ())

        self.remote.detail_timeout_ids.clear()
        past = self.source.scan("global", deadline=time.monotonic() - 1)
        self.assertFalse(past.complete)
        self.assertEqual(past.reason, "deadline")
        self.assertEqual(past.documents, ())

    def test_target_identity_queries_share_the_scan_deadline(self):
        self.seed_doc("p1", "preference", "global", "语言", "DEADLINE-P1。")
        self.remote.calls.clear()
        deadline = time.monotonic() + 0.25
        scan = self.source.scan("global", deadline=deadline)
        self.assertTrue(scan.complete, scan.reason)
        kb_calls = [
            call for call in self.remote.calls
            if urllib.parse.urlsplit(call["path"]).path.endswith("/kb-main")
        ]
        self.assertEqual(len(kb_calls), 2)
        for call in kb_calls:
            self.assertGreater(call["timeout"], 0)
            self.assertLessEqual(call["timeout"], 0.25)

    def test_detail_limit_reserves_final_reverification_and_returns_no_partial_content(self):
        self.seed_doc("p1", "preference", "global", "语言", "LIMIT-P1。")
        self.seed_doc("p2", "preference", "global", "结构", "LIMIT-P2。")
        self.remote.inline = False

        # Discovery needs two details; final verification needs two more.
        short = self.make_source(max_detail_reads=2).scan("global")
        self.assertFalse(short.complete)
        self.assertEqual(short.reason, "detail_limit")
        self.assertEqual(short.documents, ())
        self.assertEqual(self.remote.detail_calls, 2)
        self.assertNotIn("LIMIT-P1", repr(short))

        self.remote.detail_calls = 0
        enough = self.make_source(max_detail_reads=4).scan("global")
        self.assertTrue(enough.complete, enough.reason)
        self.assertEqual({doc.doc_id for doc in enough.documents}, {"p1", "p2"})
        self.assertEqual(self.remote.detail_calls, 4)

        self.remote.inline = True
        self.remote.detail_calls = 0
        inline_short = self.make_source(max_detail_reads=1).scan("global")
        self.assertFalse(inline_short.complete)
        self.assertEqual(inline_short.reason, "detail_limit")
        self.assertEqual(inline_short.documents, ())
        self.assertEqual(self.remote.detail_calls, 1)

    def test_final_reverification_change_omits_only_changed_record(self):
        self.seed_doc("p1", "preference", "global", "语言", "OLD-P1-CONTENT。")
        self.seed_doc("p2", "preference", "global", "结构", "STABLE-P2-CONTENT。")
        changed = False

        def update_during_final(doc_id, _call):
            nonlocal changed
            if doc_id == "p1" and not changed:
                changed = True
                title, content = self.build_markdown("preference", "global", "语言", "NEW-P1-CONTENT。")
                self.remote.update_doc("p1", title=title, metadata={"content": content})

        self.remote.on_detail = update_during_final
        scan = self.source.scan("global")
        self.assertTrue(scan.complete, scan.reason)
        by_id = {doc.doc_id: doc for doc in scan.documents}
        self.assertEqual(by_id["p1"].status, "unverifiable")
        self.assertEqual(by_id["p1"].body, "")
        self.assertEqual(by_id["p2"].status, "active")
        self.assertEqual(by_id["p2"].body, "STABLE-P2-CONTENT。")

        snap = self.store.read()
        built = build_manifest(
            scan,
            scope="global",
            target_id=snap.target.target_id,
            binding_version=snap.target.binding_version,
            now=self.clock.value,
        )
        self.assertEqual([entry.text for entry in built.snapshot.entries], ["STABLE-P2-CONTENT。"])
        self.assertIn("p1", built.unverified_doc_ids)
        self.assertNotIn("NEW-P1-CONTENT", repr(built))
        self.assertNotIn("OLD-P1-CONTENT", repr(built))

    def test_final_catalog_same_id_edit_returns_partial_without_old_or_new_text(self):
        self.seed_doc("p1", "preference", "global", "语言", "CATALOG-OLD-P1。")
        self.seed_doc("p2", "preference", "global", "结构", "CATALOG-STABLE-P2。")
        issued = self.issue_for_texts(["CATALOG-OLD-P1。", "CATALOG-STABLE-P2。"])
        runtime = self.make_runtime()
        self.remote.list_calls = 0

        def edit_on_final_catalog(call):
            if call == 2:
                title, content = self.build_markdown(
                    "preference", "global", "语言", "CATALOG-NEW-P1。"
                )
                self.remote.update_doc(
                    "p1",
                    title=title,
                    metadata={"content": content},
                    updated_at="2026-08-01T00:00:00Z",
                )

        self.remote.on_list = edit_on_final_catalog
        response = self.mcp_call(runtime, issued["app_token"])
        result = response.data["result"]["structuredContent"]
        self.assertEqual(self.remote.list_calls, 2)
        self.assertEqual(result["status"], "partial")
        self.assertEqual([item["text"] for item in result["items"]], ["CATALOG-STABLE-P2。"])
        self.assertEqual(
            result["coverage"],
            {"complete": False, "reasons": ["verification_incomplete"]},
        )
        self.assertNotIn("CATALOG-OLD-P1", response.raw)
        self.assertNotIn("CATALOG-NEW-P1", response.raw)

    def test_final_catalog_archive_supersede_scope_and_version_only_changes(self):
        cases = ("archive", "supersede", "scope", "version_only")
        for case in cases:
            with self.subTest(case=case):
                remote = FakeWeKnoraTransport()
                self.remote = remote
                self.install(
                    remote=remote,
                    private_name="catalog-%s-private" % case,
                    anchor_name="catalog-%s-anchor" % case,
                )
                self.seed_doc("p1", "preference", "global", "语言", "CASE-P1。")
                self.seed_doc("p2", "preference", "global", "结构", "CASE-P2。")
                self.seed_doc("p3", "preference", "global", "习惯", "CASE-P3。")
                issued = self.issue_for_texts(["CASE-P1。", "CASE-P2。", "CASE-P3。"])
                runtime = self.make_runtime()
                remote.list_calls = 0

                def mutate(call, mode=case):
                    if call != 2:
                        return
                    if mode == "archive":
                        title, content = self.build_markdown(
                            "preference", "global", "语言", "CASE-P1。", tags=["已结项"]
                        )
                    elif mode == "supersede":
                        title, content = self.build_markdown(
                            "preference", "global", "语言", "CASE-P1。", predecessor="p2"
                        )
                    elif mode == "scope":
                        title, content = self.build_markdown(
                            "preference", "Demo", "语言", "CASE-P1。"
                        )
                    else:
                        title, content = self.build_markdown(
                            "preference", "global", "语言", "CASE-P1。"
                        )
                    remote.update_doc(
                        "p1",
                        title=title,
                        metadata={"content": content},
                        updated_at="2026-08-01T00:00:00Z",
                    )

                remote.on_list = mutate
                response = self.mcp_call(runtime, issued["app_token"])
                result = response.data["result"]["structuredContent"]
                self.assertEqual(remote.list_calls, 2)
                self.assertEqual(result["status"], "partial")
                expected = ["CASE-P3。"] if case == "supersede" else ["CASE-P2。", "CASE-P3。"]
                self.assertEqual(
                    sorted(item["text"] for item in result["items"]),
                    sorted(expected),
                )
                self.assertNotIn("CASE-P1", response.raw)

    def test_catalog_without_content_or_revision_evidence_is_unavailable(self):
        self.seed_doc("p1", "preference", "global", "语言", "NO-VERSION-P1。")
        self.seed_doc("p2", "preference", "global", "结构", "NO-VERSION-P2。")
        self.remote.inline = False
        self.remote.update_doc("p1", updated_at=None)
        scan = self.source.scan("global")
        self.assertFalse(scan.complete)
        self.assertEqual(scan.reason, "catalog_unavailable")
        self.assertEqual(scan.documents, ())

    def test_catalog_and_detail_version_conflicts_isolate_only_affected_items(self):
        cases = ("detail_lag", "catalog_lag", "same_version", "no_shared_field")
        for case in cases:
            with self.subTest(case=case):
                remote = FakeWeKnoraTransport()
                self.remote = remote
                self.install(
                    remote=remote,
                    private_name="version-%s-private" % case,
                    anchor_name="version-%s-anchor" % case,
                )
                self.seed_doc(
                    "p1", "preference", "global", "语言", "VERSION-P1。",
                    updated_at="2026-01-01T08:00:00Z",
                )
                self.seed_doc(
                    "p2", "preference", "global", "结构", "VERSION-P2。",
                    updated_at="2026-08-01T00:00:00Z",
                )
                issued = self.issue_for_texts(["VERSION-P1。", "VERSION-P2。"])
                runtime = self.make_runtime()
                remote.inline = False
                remote.list_calls = 0

                if case == "detail_lag":
                    remote.list_transform = lambda rows: [
                        dict(row, updated_at="2026-08-01T00:00:00Z") for row in rows
                    ]
                elif case == "catalog_lag":
                    remote.update_doc("p1", updated_at="2026-08-01T00:00:00Z")
                    remote.list_transform = lambda rows: [
                        dict(
                            row,
                            updated_at=(
                                "2026-01-01T08:00:00Z"
                                if row["id"] == "p1"
                                else "2026-08-01T00:00:00Z"
                            ),
                        )
                        for row in rows
                    ]
                elif case == "same_version":
                    remote.update_doc("p1", updated_at="2026-08-01T00:00:00Z")
                else:
                    remote.update_doc("p1", updated_at=None)
                    remote.list_transform = lambda rows: [
                        dict(row, updated_at="2026-08-01T00:00:00Z") for row in rows
                    ]

                response = self.mcp_call(runtime, issued["app_token"])
                result = response.data["result"]["structuredContent"]
                self.assertEqual(remote.list_calls, 2)
                if case == "same_version":
                    self.assertEqual(result["status"], "ready")
                    self.assertEqual(
                        sorted(item["text"] for item in result["items"]),
                        ["VERSION-P1。", "VERSION-P2。"],
                    )
                else:
                    self.assertEqual(result["status"], "partial")
                    self.assertEqual(
                        [item["text"] for item in result["items"]],
                        ["VERSION-P2。"],
                    )
                    self.assertNotIn("VERSION-P1", response.raw)

    def test_end_to_end_request_deadline_is_shared_by_all_remote_checks(self):
        self.seed_doc("p1", "preference", "global", "语言", "DEADLINE-END-TO-END。")
        issued = self.issue_for_texts(["DEADLINE-END-TO-END。"])
        runtime = self.make_runtime()
        self.remote.kb_calls = 0
        self.assertEqual(self.mcp_call(runtime, issued["app_token"]).status, 200)
        kb_count = self.remote.kb_calls
        self.assertGreater(kb_count, 1)
        budget = self.manifest_provider.deadline_seconds
        delay = budget * 1.20 / kb_count
        self.remote.kb_calls = 0
        self.remote.calls.clear()

        def latency(_call):
            timeout = self.remote.calls[-1]["timeout"]
            time.sleep(min(delay, timeout))
            if timeout < delay:
                raise TimeoutError("synthetic shared deadline exceeded")

        self.remote.on_kb = latency
        started = time.monotonic()
        response = self.mcp_call(runtime, issued["app_token"])
        elapsed = time.monotonic() - started
        self.remote.on_kb = None
        result = response.data["result"]["structuredContent"]
        self.assertLessEqual(elapsed, budget + 0.10)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["items"], [])
        self.assertIsNone(result["context_revision"])
        self.assertNotIn("DEADLINE-END-TO-END", response.raw)

    def test_concurrent_change_recomputes_lifecycle_and_keeps_independent_item(self):
        self.seed_doc("p1", "preference", "global", "旧规则", "OLD-LIFECYCLE。")
        self.seed_doc("p2", "preference", "global", "新规则", "NEW-LIFECYCLE。", predecessor="p1")
        self.seed_doc("p3", "preference", "global", "另一规则", "OTHER-LIFECYCLE。")
        self.seed_doc("p4", "preference", "global", "独立规则", "INDEPENDENT-LIFECYCLE。")
        changed = False

        def rewrite_relations(doc_id, _call):
            nonlocal changed
            if doc_id == "p2" and not changed:
                changed = True
                title, content = self.build_markdown(
                    "preference", "global", "新规则", "REVISED-LIFECYCLE。", predecessor="p3"
                )
                self.remote.update_doc("p2", title=title, metadata={"content": content})

        self.remote.on_detail = rewrite_relations
        scan = self.source.scan("global")
        self.assertTrue(scan.complete, scan.reason)
        by_id = {doc.doc_id: doc for doc in scan.documents}
        self.assertNotIn("p1", by_id)
        self.assertEqual(by_id["p2"].status, "unverifiable")
        self.assertEqual(by_id["p3"].status, "unverifiable")
        self.assertEqual(by_id["p4"].status, "active")
        snap = self.store.read()
        built = build_manifest(
            scan,
            scope="global",
            target_id=snap.target.target_id,
            binding_version=snap.target.binding_version,
            now=self.clock.value,
        )
        self.assertEqual([entry.text for entry in built.snapshot.entries], ["INDEPENDENT-LIFECYCLE。"])
        for changed_id in ("p2", "p3"):
            self.assertIn(changed_id, built.unverified_doc_ids)

    def test_detail_http_failure_or_missing_original_fails_closed(self):
        self.seed_doc("p1", "preference", "global", "语言", "HTTP-ERROR-P1。")
        self.seed_doc("p2", "preference", "global", "结构", "HTTP-ERROR-P2。")
        self.remote.detail_status["p1"] = 503
        failed = self.source.scan("global")
        self.assertFalse(failed.complete)
        self.assertEqual(failed.reason, "catalog_unavailable")
        self.assertEqual(failed.documents, ())

        self.remote.detail_status.clear()

        def remove_before_final(doc_id, _call):
            if doc_id == "p1":
                self.remote.remove_doc("p1")

        self.remote.on_detail = remove_before_final
        missing = self.source.scan("global")
        self.assertFalse(missing.complete)
        self.assertEqual(missing.reason, "catalog_changed")
        self.assertEqual(missing.documents, ())


class EndToEndWeKnoraTests(WeKnoraTestBase):
    def _grant_for_texts(self, texts, *, token=None):
        if token is None:
            _device, token = self.register_device("公司电脑")
        request, preview = self.all_available(token)
        by_text = {item.text: item.item_id for item in preview.available_items}
        ids = [by_text[text] for text in texts]
        selected = self.grants.owner_preview(self.owner, request["request_id"], item_ids=ids)
        self.grants.owner_decide(
            self.owner,
            request["request_id"],
            "approve",
            item_ids=ids,
            manifest_version=selected.manifest_version,
            preview_version=selected.preview_version,
            duration_hours=24,
            expected_epoch=selected.epoch,
        )
        issued = self.grants.exchange_grant(request["request_id"], request["claim_code"], token).body
        return token, issued

    def test_ready_partial_restore_review_required_and_redaction(self):
        p1 = "优先使用简体中文。"
        p2 = "先给结论，再列风险。"
        self.seed_doc("doc-p1", "preference", "global", "回复语言", p1)
        self.seed_doc("doc-p2", "preference", "global", "评审结构", p2)
        self.seed_doc("doc-p3", "habit", "global", "评审习惯", "PRIVATE-P3-HABIT。")
        self.seed_doc("doc-p4", "preference", "global", "称呼", "PRIVATE-P4-NAME。")
        self.seed_doc(
            "doc-profile", "profile", "global", "个人核心画像",
            "旧画像未选内容" * 250 + "\n回答时优先使用短句。\nPRIVATE-L0-TAIL。",
        )
        original_p1 = deepcopy(self.remote.docs["doc-p1"])
        token, issued = self._grant_for_texts([p1, p2])
        runtime = self.make_runtime()

        first = self.mcp_call(runtime, issued["app_token"])
        result = first.data["result"]["structuredContent"]
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["coverage"], {"complete": True, "reasons": []})
        self.assertEqual({item["text"] for item in result["items"]}, {p1, p2})
        for forbidden in (
            "PRIVATE-P3-HABIT", "PRIVATE-P4-NAME", "PRIVATE-L0-TAIL", "旧画像未选内容", API_KEY,
            "doc-p1", "doc-p2", "[L1-Pref]", MAIN_KB,
        ):
            self.assertNotIn(forbidden, first.raw)
        self.assertNotIn(API_KEY, self.stored_text())
        self.assertEqual(self.remote.forbidden_paths, [])

        # A hidden personal record changing does not affect approved items.
        title, content = self.build_markdown("preference", "global", "称呼", "PRIVATE-P4-CHANGED。")
        self.remote.update_doc("doc-p4", title=title, metadata={"content": content})
        still_ready = self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]
        self.assertEqual(still_ready["status"], "ready")
        self.assertNotIn("PRIVATE-P4", self.mcp_call(runtime, issued["app_token"]).raw)

        # A fragment-only original pauses P1 while P2 stays independently readable.
        self.remote.update_doc("doc-p1", metadata={})
        fragment = self.mcp_call(runtime, issued["app_token"])
        fragment_result = fragment.data["result"]["structuredContent"]
        self.assertEqual(fragment_result["status"], "partial")
        self.assertEqual([item["text"] for item in fragment_result["items"]], [p2])
        self.assertEqual(fragment_result["coverage"], {"complete": False, "reasons": ["verification_incomplete"]})
        for forbidden in (p1, "PRIVATE-P3-HABIT", "PRIVATE-P4-CHANGED", API_KEY):
            self.assertNotIn(forbidden, fragment.raw)

        self.remote.update_doc("doc-p1", title=original_p1["title"], metadata=deepcopy(original_p1["metadata"]))
        recovered = self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]
        self.assertEqual(recovered["status"], "ready")
        self.assertEqual({item["text"] for item in recovered["items"]}, {p1, p2})

        # An unselected header change after approval requires re-review and is
        # never delivered through the old grant.
        title, changed = self.build_markdown("preference", "global", "回复语言", p1, updated="2026-01-02")
        self.remote.update_doc("doc-p1", title=title, metadata={"content": changed})
        review = self.mcp_call(runtime, issued["app_token"])
        review_result = review.data["result"]["structuredContent"]
        self.assertEqual(review_result["status"], "partial")
        self.assertEqual([item["text"] for item in review_result["items"]], [p2])
        self.assertEqual(review_result["coverage"], {"complete": False, "reasons": ["review_required"]})
        self.assertNotIn(p1, review.raw)

    def test_same_key_conflict_pauses_both_and_resolves_for_fresh_grant(self):
        self.seed_doc(
            "doc-a", "preference", "global", "语言A", "优先中文。",
            extras={"Key": "reply.language"},
        )
        self.seed_doc(
            "doc-b", "preference", "global", "语言B", "Always English.",
            extras={"Key": "reply.language"},
        )
        self.seed_doc("doc-d", "preference", "global", "独立", "独立规则。")
        _device, token = self.register_device("公司电脑")
        request, preview = self.all_available(token)
        by_text = {item.text: item.item_id for item in preview.available_items}
        ids = [by_text[text] for text in ("优先中文。", "Always English.", "独立规则。")]
        selected = self.grants.owner_preview(self.owner, request["request_id"], item_ids=ids)
        self.grants.owner_decide(
            self.owner,
            request["request_id"],
            "approve",
            item_ids=ids,
            manifest_version=selected.manifest_version,
            preview_version=selected.preview_version,
            duration_hours=24,
            expected_epoch=selected.epoch,
        )
        issued = self.grants.exchange_grant(request["request_id"], request["claim_code"], token).body
        runtime = self.make_runtime()
        conflict = self.mcp_call(runtime, issued["app_token"])
        result = conflict.data["result"]["structuredContent"]
        self.assertEqual(result["status"], "partial")
        self.assertEqual([item["text"] for item in result["items"]], ["独立规则。"])
        self.assertEqual(result["coverage"], {"complete": False, "reasons": ["review_required"]})
        for forbidden in ("优先中文。", "Always English."):
            self.assertNotIn(forbidden, conflict.raw)

        title, content = self.build_markdown(
            "preference", "global", "语言B", "优先中文。", extras={"Key": "reply.language"}
        )
        self.remote.update_doc("doc-b", title=title, metadata={"content": content})
        request2, preview2 = self.all_available(token, app_instance_id="inst-b", app_label="Claude Code")
        ids2 = [item.item_id for item in preview2.available_items]
        selected2 = self.grants.owner_preview(self.owner, request2["request_id"], item_ids=ids2)
        self.grants.owner_decide(
            self.owner,
            request2["request_id"],
            "approve",
            item_ids=ids2,
            manifest_version=selected2.manifest_version,
            preview_version=selected2.preview_version,
            duration_hours=24,
            expected_epoch=selected2.epoch,
        )
        issued2 = self.grants.exchange_grant(request2["request_id"], request2["claim_code"], token).body
        resolved = self.mcp_call(runtime, issued2["app_token"]).data["result"]["structuredContent"]
        self.assertEqual(resolved["status"], "ready")
        self.assertEqual(resolved["coverage"], {"complete": True, "reasons": []})
        self.assertEqual({item["text"] for item in resolved["items"]}, {"优先中文。", "独立规则。"})
        self.assertEqual(len(resolved["items"]), 2)

    def test_two_installations_only_see_their_exact_scope_and_never_other_kbs(self):
        self.seed_doc("global-p1", "preference", "global", "语言", "GLOBAL-APPROVED。")
        self.seed_doc("global-p2", "preference", "global", "结构", "GLOBAL-UNSELECTED。")
        self.seed_doc("demo-p1", "preference", "Demo", "语言", "DEMO-APPROVED。")
        self.seed_doc("demo-old", "preference", "Demo-old", "语言", "DEMO-OLD-HIDDEN。")
        self.seed_doc("private-p1", "preference", "Personal", "称呼", "PERSONAL-HIDDEN。")
        self.seed_doc("unknown-p1", "preference", "Demo", "坏归属", "UNKNOWN-HIDDEN", raw_content="plain text")
        self.seed_doc("archive-p1", "preference", "Demo", "归档", "ARCHIVE-HIDDEN。", kb_id="kb-archive")
        self.seed_doc("history-p1", "preference", "Demo", "历史", "HISTORY-HIDDEN。", kb_id="kb-history")

        _device, global_token = self.register_device("全局电脑")
        global_runtime = self.make_runtime()
        global_request, global_preview = self.all_available(global_token)
        self.assertEqual(
            {item.text for item in global_preview.available_items},
            {"GLOBAL-APPROVED。", "GLOBAL-UNSELECTED。"},
        )
        global_item = next(item.item_id for item in global_preview.available_items if item.text == "GLOBAL-APPROVED。")
        global_selected = self.grants.owner_preview(self.owner, global_request["request_id"], item_ids=[global_item])
        self.grants.owner_decide(
            self.owner,
            global_request["request_id"],
            "approve",
            item_ids=[global_item],
            manifest_version=global_selected.manifest_version,
            preview_version=global_selected.preview_version,
            duration_hours=24,
            expected_epoch=global_selected.epoch,
        )
        global_issued = self.grants.exchange_grant(
            global_request["request_id"], global_request["claim_code"], global_token
        ).body
        global_response = self.mcp_call(global_runtime, global_issued["app_token"])
        global_result = global_response.data["result"]["structuredContent"]
        self.assertEqual([item["text"] for item in global_result["items"]], ["GLOBAL-APPROVED。"])
        for hidden in ("DEMO-APPROVED", "DEMO-OLD-HIDDEN", "PERSONAL-HIDDEN", "ARCHIVE-HIDDEN", "HISTORY-HIDDEN"):
            self.assertNotIn(hidden, global_response.raw)

        self.install(
            scope="Demo",
            remote=self.remote,
            private_name="demo-private",
            anchor_name="demo-anchor",
        )
        _device, demo_token = self.register_device("项目电脑")
        demo_runtime = self.make_runtime()
        demo_request, demo_preview = self.all_available(demo_token)
        self.assertEqual({item.text for item in demo_preview.available_items}, {"DEMO-APPROVED。"})
        demo_item = demo_preview.available_items[0].item_id
        demo_selected = self.grants.owner_preview(self.owner, demo_request["request_id"], item_ids=[demo_item])
        self.grants.owner_decide(
            self.owner,
            demo_request["request_id"],
            "approve",
            item_ids=[demo_item],
            manifest_version=demo_selected.manifest_version,
            preview_version=demo_selected.preview_version,
            duration_hours=24,
            expected_epoch=demo_selected.epoch,
        )
        demo_issued = self.grants.exchange_grant(
            demo_request["request_id"], demo_request["claim_code"], demo_token
        ).body
        demo_response = self.mcp_call(demo_runtime, demo_issued["app_token"])
        demo_result = demo_response.data["result"]["structuredContent"]
        self.assertEqual([item["text"] for item in demo_result["items"]], ["DEMO-APPROVED。"])
        for hidden in (
            "GLOBAL-APPROVED", "GLOBAL-UNSELECTED", "DEMO-OLD-HIDDEN", "PERSONAL-HIDDEN",
            "UNKNOWN-HIDDEN", "ARCHIVE-HIDDEN", "HISTORY-HIDDEN",
        ):
            self.assertNotIn(hidden, demo_response.raw)
            self.assertNotIn(hidden, self.stored_text())

        for call in self.remote.calls:
            path = urllib.parse.urlsplit(call["path"]).path
            self.assertNotIn("kb-archive", path)
            self.assertNotIn("kb-history", path)
            self.assertNotIn("/chunks/", path)
            self.assertNotIn("hybrid-search", path)

    def test_catalog_outage_is_unavailable_preview_is_safe_and_same_grant_recovers(self):
        self.seed_doc("p1", "preference", "global", "语言", "OUTAGE-P1。")
        self.seed_doc("p2", "preference", "global", "结构", "OUTAGE-P2。")
        token, issued = self._grant_for_texts(["OUTAGE-P1。", "OUTAGE-P2。"])
        runtime = self.make_runtime()
        self.assertEqual(self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]["status"], "ready")

        pending = self.create_grant_request(token, "inst-pending", "Claude Code")
        pending_preview = self.grants.owner_preview(self.owner, pending["request_id"])
        before_grants = set(self.store.read().grants)
        self.remote.list_timeout = True
        unavailable = self.mcp_call(runtime, issued["app_token"])
        self.assertEqual(unavailable.status, 200)
        result = unavailable.data["result"]["structuredContent"]
        self.assertEqual(result["status"], "unavailable")
        self.assertIsNone(result["context_revision"])
        self.assertEqual(result["items"], [])
        self.assertEqual(result["coverage"], {"complete": False, "reasons": ["verification_incomplete"]})
        self.assertNotIn("OUTAGE-P1", unavailable.raw)
        self.assertNotIn("OUTAGE-P2", unavailable.raw)

        with self.assertRaises(GrantFailure) as preview_failure:
            self.grants.owner_preview(self.owner, pending["request_id"])
        self.assertEqual((preview_failure.exception.status, preview_failure.exception.code), (503, "manifest_unavailable"))
        self.assertEqual(set(self.store.read().grants), before_grants)
        self.assertEqual(self.store.read().requests[pending["request_id"]]["status"], "pending")

        self.remote.list_timeout = False
        recovered = self.mcp_call(runtime, issued["app_token"])
        self.assertEqual(recovered.data["result"]["structuredContent"]["status"], "ready")
        recovered_preview = self.grants.owner_preview(self.owner, pending["request_id"])
        self.assertEqual(recovered_preview.manifest_version, pending_preview.manifest_version)

    def test_target_identity_outage_preview_errors_and_revoke_before_retry(self):
        self.seed_doc("p1", "preference", "global", "语言", "IDENTITY-OUTAGE-P1。")
        self.seed_doc("p2", "preference", "global", "结构", "IDENTITY-OUTAGE-P2。")
        token, issued = self._grant_for_texts(["IDENTITY-OUTAGE-P1。", "IDENTITY-OUTAGE-P2。"])
        runtime = self.make_runtime()
        self.assertEqual(self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]["status"], "ready")
        pending = self.create_grant_request(token, "inst-pending", "Claude Code")

        self.remote.kb_status = 503
        down = self.mcp_call(runtime, issued["app_token"])
        self.assertEqual(down.status, 200)
        down_result = down.data["result"]["structuredContent"]
        self.assertEqual(down_result["status"], "unavailable")
        self.assertEqual(down_result["items"], [])
        self.assertNotIn("IDENTITY-OUTAGE", down.raw)
        with self.assertRaises(GrantFailure) as preview_failure:
            self.grants.owner_preview(self.owner, pending["request_id"])
        self.assertEqual((preview_failure.exception.status, preview_failure.exception.code), (503, "target_unavailable"))
        with self.assertRaises(GrantFailure) as create_failure:
            self.create_grant_request(token, "inst-new", "NewApp")
        self.assertEqual((create_failure.exception.status, create_failure.exception.code), (503, "target_unavailable"))

        self.remote.kb_status = 200
        self.assertEqual(self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]["status"], "ready")

        # An outage followed by revocation must not restore old content when
        # the backend later becomes reachable again.
        self.remote.kb_status = 503
        self.assertEqual(self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]["status"], "unavailable")
        self.owner_service.revoke(
            self.owner,
            "grant",
            issued["grant_id"],
            epoch=self.store.read().epoch,
            request_id="op-weknora-revoke-before-retry",
        )
        self.remote.kb_status = 200
        denied = self.mcp_call(runtime, issued["app_token"])
        self.assertEqual(denied.status, 401)
        self.assertEqual(denied.data, {"error": "unauthorized"})
        self.assertNotIn("IDENTITY-OUTAGE-P1", denied.raw)
        self.assertNotIn("IDENTITY-OUTAGE-P2", denied.raw)
        self.assertNotIn("IDENTITY-OUTAGE", self.stored_text())

    def test_inflight_revocation_discards_weknora_result_before_response(self):
        self.seed_doc("p1", "preference", "global", "语言", "INFLIGHT-LIVE-CONTENT。")
        self.seed_doc("p2", "preference", "global", "结构", "INFLIGHT-P2-CONTENT。")
        _device, issued = self._grant_for_texts(["INFLIGHT-LIVE-CONTENT。", "INFLIGHT-P2-CONTENT。"])
        runtime = self.make_runtime()
        entered = threading.Event()
        release = threading.Event()

        def pause(doc_id, _call):
            if doc_id == "p1":
                entered.set()
                if not release.wait(5):
                    raise AssertionError("paused WeKnora reader timed out")

        self.remote.on_detail = pause
        holder = {}

        def worker():
            try:
                holder["response"] = self.mcp_call(runtime, issued["app_token"])
            except BaseException as error:  # pragma: no cover - surfaced below
                holder["error"] = error

        thread = threading.Thread(target=worker)
        thread.start()
        self.assertTrue(entered.wait(5))
        self.owner_service.revoke(
            self.owner,
            "grant",
            issued["grant_id"],
            epoch=self.store.read().epoch,
            request_id="op-weknora-inflight-revoke",
        )
        release.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertNotIn("error", holder, holder.get("error"))
        response = holder["response"]
        self.assertEqual(response.status, 401)
        self.assertEqual(response.data, {"error": "unauthorized"})
        self.assertNotIn("INFLIGHT-LIVE-CONTENT", response.raw)
        self.assertNotIn("INFLIGHT-P2-CONTENT", response.raw)
        self.assertNotIn("INFLIGHT-LIVE-CONTENT", self.stored_text())

    def test_last_target_check_catches_revocation_expiry_replacement_and_keeps_other_grant(self):
        self.seed_doc("p1", "preference", "global", "语言", "LAST-CHECK-P1。")
        self.seed_doc("p2", "preference", "global", "结构", "LAST-CHECK-P2。")
        self.seed_doc("p3", "preference", "global", "习惯", "LAST-CHECK-P3。")

        def issue(token, text, *, app_instance_id="inst-a", app_label="Codex"):
            request, preview = self.all_available(
                token,
                app_instance_id=app_instance_id,
                app_label=app_label,
            )
            item_id = next(item.item_id for item in preview.available_items if item.text == text)
            selected = self.grants.owner_preview(
                self.owner,
                request["request_id"],
                item_ids=[item_id],
            )
            self.grants.owner_decide(
                self.owner,
                request["request_id"],
                "approve",
                item_ids=[item_id],
                manifest_version=selected.manifest_version,
                preview_version=selected.preview_version,
                duration_hours=24,
                expected_epoch=selected.epoch,
            )
            return self.grants.exchange_grant(
                request["request_id"], request["claim_code"], token
            ).body

        device_a, token_a = self.register_device("应用撤销")
        issued_a = issue(token_a, "LAST-CHECK-P1。")
        device_b, token_b = self.register_device("另一台设备")
        issued_b = issue(token_b, "LAST-CHECK-P2。", app_instance_id="inst-b", app_label="Claude Code")
        context_a = self.grants.authenticate_app_token(issued_a["app_token"])

        next_check = self.remote.kb_calls + 1

        def revoke_on_target_check(call):
            if call == next_check:
                self.owner_service.revoke(
                    self.owner,
                    "grant",
                    issued_a["grant_id"],
                    epoch=self.store.read().epoch,
                    request_id="op-fix01-last-check-app",
                )

        self.remote.on_kb = revoke_on_target_check
        with self.assertRaises(AuthenticationError):
            self.grants.revalidate_grant(context_a)
        self.remote.on_kb = None

        # The other device's grant remains independently usable.
        other = self.mcp_call(self.make_runtime(), issued_b["app_token"])
        self.assertEqual(other.status, 200)
        self.assertEqual(
            [item["text"] for item in other.data["result"]["structuredContent"]["items"]],
            ["LAST-CHECK-P2。"],
        )

        # Revoking the parent device during the last target check rejects the
        # previously authenticated context as well.
        device_c, token_c = self.register_device("设备撤销")
        issued_c = issue(token_c, "LAST-CHECK-P3。", app_instance_id="inst-c", app_label="Cursor")
        context_c = self.grants.authenticate_app_token(issued_c["app_token"])
        next_check = self.remote.kb_calls + 1

        def revoke_device_on_target_check(call):
            if call == next_check:
                self.owner_service.revoke(
                    self.owner,
                    "device",
                    device_c.device_id,
                    epoch=self.store.read().epoch,
                    request_id="op-fix01-last-check-device",
                )

        self.remote.on_kb = revoke_device_on_target_check
        with self.assertRaises(AuthenticationError):
            self.grants.revalidate_grant(context_c)
        self.remote.on_kb = None

        # Renewal approval atomically replaces the old app grant, so an older
        # context cannot be delivered after the replacement.
        device_d, token_d = self.register_device("续期替换")
        issued_d = issue(token_d, "LAST-CHECK-P1。", app_instance_id="inst-d", app_label="WorkBuddy")
        old_context = self.grants.authenticate_app_token(issued_d["app_token"])
        issue(token_d, "LAST-CHECK-P2。", app_instance_id="inst-d", app_label="WorkBuddy")
        with self.assertRaises(AuthenticationError):
            self.grants.revalidate_grant(old_context)

        # Expiry that occurs inside the final target lookup is observed by the
        # post-lookup snapshot check.
        device_e, token_e = self.register_device("最后一次到期")
        issued_e = issue(token_e, "LAST-CHECK-P2。", app_instance_id="inst-e", app_label="Codex Expiring")
        expiring_context = self.grants.authenticate_app_token(issued_e["app_token"])
        next_check = self.remote.kb_calls + 1

        def expire_on_target_check(call):
            if call == next_check:
                self.clock.advance(hours=25)

        self.remote.on_kb = expire_on_target_check
        with self.assertRaises(AuthenticationError):
            self.grants.revalidate_grant(expiring_context)
        self.remote.on_kb = None

        # A target rebind that completes while the final target lookup is in
        # flight invalidates the old context before delivery.
        device_f, token_f = self.register_device("绑定变更")
        issued_f = issue(token_f, "LAST-CHECK-P1。", app_instance_id="inst-f", app_label="Rebind")
        rebind_context = self.grants.authenticate_app_token(issued_f["app_token"])
        entered = threading.Event()
        release = threading.Event()

        def pause_target_once(_call):
            entered.set()
            if not release.wait(5):
                raise AssertionError("paused final target check timed out")

        self.remote.on_kb = pause_target_once
        holder = {}

        def revalidate():
            try:
                self.grants.revalidate_grant(rebind_context)
            except BaseException as error:  # pragma: no cover - asserted below
                holder["error"] = error

        worker = threading.Thread(target=revalidate)
        worker.start()
        self.assertTrue(entered.wait(5))
        self.remote.on_kb = None
        self.store.rebind_target(self.store.read().epoch)
        release.set()
        worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertIsInstance(holder.get("error"), AuthenticationError)
        self.assertEqual(
            len({
                device_a.device_id, device_b.device_id, device_c.device_id,
                device_d.device_id, device_e.device_id, device_f.device_id,
            }),
            6,
        )

    def test_delivery_fence_rejects_revoke_device_and_expiry_after_final_snapshot(self):
        self.seed_doc("p1", "preference", "global", "语言", "FENCE-P1。")
        self.seed_doc("p2", "preference", "global", "结构", "FENCE-P2。")
        runtime = self.make_runtime()

        def issue(device_label, text):
            device, token = self.register_device(device_label)
            _device_token, issued = self._grant_for_texts([text], token=token)
            return device, issued["app_token"], issued

        def baseline(token):
            self.remote.kb_calls = 0
            response = self.mcp_call(runtime, token)
            self.assertEqual(response.status, 200)
            count = self.remote.kb_calls
            self.assertGreater(count, 1)
            self.remote.kb_calls = 0
            return count

        def request_with_pause(token, count, action):
            ready = threading.Event()
            resume = threading.Event()
            original_clock = self.grants._clock
            captured = {}

            def pause_clock():
                if self.remote.kb_calls == count and not ready.is_set():
                    captured["now"] = original_clock()
                    ready.set()
                    if not resume.wait(5):
                        raise RuntimeError("delivery fence synchronization timed out")
                    return captured["now"]
                return original_clock()

            holder = {}

            def worker():
                try:
                    holder["response"] = self.mcp_call(runtime, token)
                except BaseException as error:  # pragma: no cover - asserted below
                    holder["error"] = error

            with mock.patch.object(self.grants, "_clock", pause_clock):
                thread = threading.Thread(target=worker)
                thread.start()
                self.assertTrue(ready.wait(5))
                action()
                self.assertTrue(thread.is_alive())
                resume.set()
                thread.join(5)
                self.assertFalse(thread.is_alive())
            self.assertNotIn("error", holder, holder.get("error"))
            return holder["response"]

        device_a, token_a, issued_a = issue("应用撤销", "FENCE-P1。")
        _device_b, token_b, issued_b = issue("正常设备", "FENCE-P2。")
        count_a = baseline(token_a)
        baseline(token_b)
        first = request_with_pause(
            token_a,
            count_a,
            lambda: self.owner_service.revoke(
                self.owner,
                "grant",
                issued_a["grant_id"],
                epoch=self.store.read().epoch,
                request_id="op-fence-app-revoke",
            ),
        )
        self.assertEqual(first.status, 401)
        self.assertNotIn("FENCE-P1", first.raw)

        other = self.mcp_call(runtime, token_b)
        self.assertEqual(other.status, 200)
        self.assertEqual(
            [item["text"] for item in other.data["result"]["structuredContent"]["items"]],
            ["FENCE-P2。"],
        )

        device_c, token_c, _issued_c = issue("设备撤销", "FENCE-P2。")
        count_c = baseline(token_c)
        second = request_with_pause(
            token_c,
            count_c,
            lambda: self.owner_service.revoke(
                self.owner,
                "device",
                device_c.device_id,
                epoch=self.store.read().epoch,
                request_id="op-fence-device-revoke",
            ),
        )
        self.assertEqual(second.status, 401)
        self.assertNotIn("FENCE-P2", second.raw)

        _device_d, token_d, _issued_d = issue("最后到期", "FENCE-P2。")
        count_d = baseline(token_d)
        expired = request_with_pause(
            token_d,
            count_d,
            lambda: self.clock.advance(hours=25),
        )
        self.assertEqual(expired.status, 401)
        self.assertNotIn("FENCE-P2", expired.raw)
        self.assertIsNotNone(issued_b["grant_id"])

    def test_last_target_unavailable_returns_empty_and_recovers_same_grant(self):
        self.seed_doc("p1", "preference", "global", "语言", "TARGET-OUTAGE-P1。")
        _device, issued = self._grant_for_texts(["TARGET-OUTAGE-P1。"])
        runtime = self.make_runtime()
        self.remote.kb_calls = 0
        baseline = self.mcp_call(runtime, issued["app_token"])
        self.assertEqual(baseline.status, 200)
        kb_count = self.remote.kb_calls
        self.remote.kb_calls = 0

        def outage(call):
            if call == kb_count:
                self.remote.kb_status = 503

        self.remote.on_kb = outage
        response = self.mcp_call(runtime, issued["app_token"])
        self.assertEqual(self.remote.kb_status, 503)
        result = response.data["result"]["structuredContent"]
        self.assertEqual(response.status, 200)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["items"], [])
        self.assertIsNone(result["context_revision"])
        self.assertNotIn("TARGET-OUTAGE-P1", response.raw)

        self.remote.on_kb = None
        self.remote.kb_status = 200
        recovered = self.mcp_call(runtime, issued["app_token"])
        self.assertEqual(recovered.status, 200)
        self.assertEqual(
            [item["text"] for item in recovered.data["result"]["structuredContent"]["items"]],
            ["TARGET-OUTAGE-P1。"],
        )

    def test_blocked_target_verification_does_not_hold_authorization_write_lock(self):
        self.seed_doc("p1", "preference", "global", "语言", "LOCK-FREE-P1。")
        device, token = self.register_device("阻塞核验设备")
        request, available = self.all_available(token)
        item_id = next(
            item.item_id
            for item in available.available_items
            if item.text == "LOCK-FREE-P1。"
        )
        preview = self.grants.owner_preview(
            self.owner,
            request["request_id"],
            item_ids=[item_id],
        )
        entered = threading.Event()
        release = threading.Event()
        paused = {"done": False}

        def pause_target(call):
            if not paused["done"]:
                paused["done"] = True
                entered.set()
                if not release.wait(5):
                    raise AssertionError("paused target verification timed out")

        self.remote.on_kb = pause_target
        holder = {}

        def approve():
            try:
                self.grants.owner_decide(
                    self.owner,
                    request["request_id"],
                    "approve",
                    item_ids=[item_id],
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
            request_id="op-fix01-revoke-during-target-check",
        )
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.5)
        self.assertEqual(revoked["object_type"], "device")
        release.set()
        worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertIn("error", holder)
        record = self.store.read().requests[request["request_id"]]
        self.assertEqual(record["status"], "expired")
        self.assertEqual(record["cancel_reason"], "device_revoked")
        self.assertEqual(self.store.read().grants, {})
        self.remote.on_kb = None

    def test_target_replacement_rejects_old_credentials_and_requires_owner_rebind(self):
        self.seed_doc("p1", "preference", "global", "语言", "OLD-INSTANCE-P1。")
        self.seed_doc("p2", "preference", "global", "结构", "OLD-INSTANCE-P2。")
        token, issued = self._grant_for_texts(["OLD-INSTANCE-P1。", "OLD-INSTANCE-P2。"])
        runtime = self.make_runtime()
        self.assertEqual(self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]["status"], "ready")
        pending = self.create_grant_request(token, "inst-pending", "Claude Code")
        pending_preview = self.grants.owner_preview(self.owner, pending["request_id"])

        # Same URL and KB ID, but the authoritative KB identity changed.
        self.remote.kb_created = "2026-04-01T00:00:00Z"
        with self.assertRaises(TargetReplaced):
            self.store.read_verified()
        rejected = self.mcp_call(runtime, issued["app_token"])
        self.assertEqual(rejected.status, 401)
        self.assertEqual(rejected.data, {"error": "unauthorized"})
        self.assertNotIn("OLD-INSTANCE", rejected.raw)

        with self.assertRaises(GrantFailure) as create_failure:
            self.create_grant_request(token, "inst-new", "NewApp")
        self.assertEqual((create_failure.exception.status, create_failure.exception.code), (409, "target_mismatch"))
        with self.assertRaises(GrantFailure) as preview_failure:
            self.grants.owner_preview(self.owner, pending["request_id"])
        self.assertEqual((preview_failure.exception.status, preview_failure.exception.code), (409, "target_mismatch"))
        with self.assertRaises(GrantFailure) as approve_failure:
            self.grants.owner_decide(
                self.owner,
                pending["request_id"],
                "approve",
                item_ids=[item.item_id for item in pending_preview.available_items],
                manifest_version=pending_preview.manifest_version,
                preview_version=pending_preview.preview_version,
                duration_hours=24,
                expected_epoch=pending_preview.epoch,
            )
        self.assertEqual((approve_failure.exception.status, approve_failure.exception.code), (409, "target_mismatch"))
        revoked = self.owner_service.revoke(
            self.owner,
            "grant",
            issued["grant_id"],
            epoch=self.store.read().epoch,
            request_id="op-weknora-replace-revoke",
        )
        self.assertEqual(revoked["invalidated_grant_count"], 1)

        new_p1 = "REPLACED-INSTANCE-P1。"
        new_p2 = "REPLACED-INSTANCE-P2。"
        title, content = self.build_markdown("preference", "global", "语言", new_p1)
        self.remote.update_doc("p1", title=title, metadata={"content": content})
        title, content = self.build_markdown("preference", "global", "结构", new_p2)
        self.remote.update_doc("p2", title=title, metadata={"content": content})

        old_binding = self.store.read().target
        new_binding = self.store.rebind_target(self.store.read().epoch)
        self.assertNotEqual(old_binding.target_id, new_binding.target_id)
        self.assertEqual(new_binding.binding_version, old_binding.binding_version + 1)
        self.assertEqual(self.store.read().grants, {})
        self.assertEqual(self.store.read().requests, {})
        self.assertEqual(self.mcp_call(runtime, issued["app_token"]).status, 401)

        _token, fresh_issued = self._grant_for_texts([new_p1, new_p2], token=token)
        fresh_response = self.mcp_call(runtime, fresh_issued["app_token"])
        fresh = fresh_response.data["result"]["structuredContent"]
        self.assertEqual(fresh["status"], "ready")
        self.assertEqual({item["text"] for item in fresh["items"]}, {new_p1, new_p2})
        for old in ("OLD-INSTANCE-P1", "OLD-INSTANCE-P2"):
            self.assertNotIn(old, fresh_response.raw)

    def test_deadline_waiting_for_final_state_lock_returns_unavailable_without_content(self):
        self.seed_doc("p1", "preference", "global", "语言", "LOCK-WAIT-P1。")
        _, issued = self._grant_for_texts(["LOCK-WAIT-P1。"])
        runtime = self.make_runtime()
        self.remote.kb_calls = 0
        baseline = self.mcp_call(runtime, issued["app_token"])
        self.assertEqual(baseline.status, 200)
        count = self.remote.kb_calls
        self.remote.kb_calls = 0
        budget = self.manifest_provider.deadline_seconds
        acquired = threading.Event()

        def hold_state():
            with self.store._lock(exclusive=True, create=False):
                acquired.set()
                time.sleep(budget + 0.15)

        with ThreadPoolExecutor(1) as pool:
            def contend(call):
                if call == count:
                    pool.submit(hold_state)
                    if not acquired.wait(2):
                        raise RuntimeError("could not acquire synthetic state lock")

            self.remote.on_kb = contend
            response = self.mcp_call(runtime, issued["app_token"])
            self.assertTrue(acquired.is_set())
        self.assertEqual(response.status, 200)
        content = response.data["result"]["structuredContent"]
        self.assertEqual((content["status"], len(content["items"])), ("unavailable", 0))
        self.assertIsNone(content["context_revision"])
        self.assertNotIn("LOCK-WAIT-P1", response.raw)
        self.remote.on_kb = None
        self.assertEqual(
            self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]["status"],
            "ready",
        )

    def test_deadline_waiting_for_delivery_fence_returns_unavailable_without_content(self):
        self.seed_doc("p1", "preference", "global", "语言", "FENCE-WAIT-P1。")
        _, issued = self._grant_for_texts(["FENCE-WAIT-P1。"])
        runtime = self.make_runtime()
        budget = self.manifest_provider.deadline_seconds
        acquired = threading.Event()
        original_revalidate = runtime.revalidate_mcp

        def revalidate_then_contend(session):
            original_revalidate(session)
            pool.submit(hold_state)
            if not acquired.wait(2):
                raise RuntimeError("could not acquire synthetic delivery lock")

        def hold_state():
            with self.store._lock(exclusive=True, create=False):
                acquired.set()
                time.sleep(budget + 0.15)

        with ThreadPoolExecutor(1) as pool:
            runtime.revalidate_mcp = revalidate_then_contend
            response = self.mcp_call(runtime, issued["app_token"])
            self.assertTrue(acquired.is_set())
        content = response.data["result"]["structuredContent"]
        self.assertEqual((response.status, content["status"]), (200, "unavailable"))
        self.assertEqual((content["items"], content["context_revision"]), ([], None))
        self.assertNotIn("FENCE-WAIT-P1", response.raw)
        runtime.revalidate_mcp = original_revalidate
        self.assertEqual(
            self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]["status"],
            "ready",
        )

    def test_response_submission_rechecks_deadline_after_delivery_commit(self):
        from onemem_connect.deadline import current_request_deadline

        self.seed_doc("p1", "preference", "global", "语言", "AFTER-COMMIT-P1。")
        _, issued = self._grant_for_texts(["AFTER-COMMIT-P1。"])
        runtime = self.make_runtime()
        original_budget = runtime.request_budget_seconds
        original_commit = runtime.commit_mcp_delivery

        def commit_then_expire(session):
            original_commit(session)
            remaining = current_request_deadline() - time.monotonic()
            if remaining > 0:
                time.sleep(remaining + 0.02)

        runtime.request_budget_seconds = lambda: 1.0
        runtime.commit_mcp_delivery = commit_then_expire
        response = self.mcp_call(runtime, issued["app_token"])
        content = response.data["result"]["structuredContent"]
        self.assertEqual((response.status, content["status"]), (200, "unavailable"))
        self.assertEqual((content["items"], content["context_revision"]), ([], None))
        self.assertNotIn("AFTER-COMMIT-P1", response.raw)

        runtime.request_budget_seconds = original_budget
        runtime.commit_mcp_delivery = original_commit
        self.assertEqual(
            self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]["status"],
            "ready",
        )


class IsolationAndPackagingTests(WeKnoraTestBase):
    def test_isolated_subprocess_runs_weknora_source_without_sqlite_or_network(self):
        package_only = r'''
import sys
blocked = []
def audit(event, args):
    if event == "import" and args[0] in {"sqlite3", "_sqlite3", "weknora_receipts"}:
        blocked.append(("import", args[0]))
        raise AssertionError("forbidden import")
    if event == "socket.connect":
        blocked.append(("socket", "connect"))
        raise AssertionError("network blocked")
sys.addaudithook(audit)
sys.path.insert(0, sys.argv[1])
import onemem_connect
assert not blocked
assert "sqlite3" not in sys.modules and "_sqlite3" not in sys.modules
assert "weknora_receipts" not in sys.modules
assert "server" not in sys.modules
'''
        package_result = subprocess.run(
            [sys.executable, "-S", "-B", "-c", package_only, str(ROOT / "src")],
            capture_output=True,
            text=True,
            timeout=30,
            env={"PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.assertEqual(package_result.returncode, 0, package_result.stderr)

        source_only = r'''
import json
import sys
import urllib.parse
blocked = []
def audit(event, args):
    if event == "import" and args[0] in {"sqlite3", "_sqlite3", "weknora_receipts"}:
        blocked.append(("import", args[0]))
        raise AssertionError("forbidden import")
    if event == "socket.connect":
        blocked.append(("socket", "connect"))
        raise AssertionError("network blocked")
sys.addaudithook(audit)
sys.path.insert(0, sys.argv[2])
from pathlib import Path
from onemem_connect import StateStore, WeKnoraMemorySource, WeKnoraTargetProvider
root = Path(sys.argv[1])
title = "[L1-Pref] 隔离偏好"
content = ("# " + title + "\n\n"
           "> Type: preference | Scope: global | Status: active | Updated: 2026-01-01\n"
           "> Tags: [] | Source-Agent: unknown\n\nISOLATED-WEKNORA-PREFERENCE。\n")
doc = {"id": "d1", "title": title, "knowledge_base_id": "kb-main",
       "metadata": {"content": content}, "created_at": "2026-01-01T00:00:00Z",
       "updated_at": "2026-01-01T08:00:00Z", "parse_status": "completed"}
def transport(cfg, method, path, payload=None, *, retry=True, timeout=20):
    split = urllib.parse.urlsplit(path)
    clean = urllib.parse.unquote(split.path)
    if clean == "/api/v1/knowledge-bases/kb-main":
        return 200, {"success": True, "data": {"id": "kb-main", "created_at": "2026-01-01T00:00:00Z"}}
    if clean == "/api/v1/knowledge-bases/kb-main/knowledge":
        return 200, {"success": True, "data": [doc], "total": 1}
    if clean == "/api/v1/knowledge/d1":
        return 200, {"success": True, "data": doc}
    return 404, {}
cfg = {"MEMORY_BACKEND": "weknora", "WEKNORA_BASE_URL": "https://fixture.invalid",
       "WEKNORA_API_KEY": "isolated-fixture-key", "WEKNORA_KB_ID": "kb-main"}
store = StateStore(root / "private", anchor_dir=root / "anchor",
                   target_provider=WeKnoraTargetProvider(cfg, transport=transport))
store.initialize()
scan = WeKnoraMemorySource(store, cfg, transport=transport).scan("global")
assert scan.complete and len(scan.documents) == 1
assert scan.documents[0].body == "ISOLATED-WEKNORA-PREFERENCE。"
assert not blocked
assert "sqlite3" not in sys.modules and "_sqlite3" not in sys.modules
assert "weknora_receipts" not in sys.modules
'''
        temp = tempfile.TemporaryDirectory(prefix="onemem-t06-isolated-")
        try:
            result = subprocess.run(
                [sys.executable, "-S", "-B", "-c", source_only, temp.name, str(ROOT / "src")],
                capture_output=True,
                text=True,
                timeout=30,
                env={"PYTHONDONTWRITEBYTECODE": "1"},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        finally:
            temp.cleanup()

    def test_packaging_rules_include_weknora_modules(self):
        spec = importlib.util.spec_from_file_location("desktop_build_t06", ROOT / "deploy/desktop/build.py")
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        files = set(build.package_files("onemem_connect"))
        self.assertIn("weknora_source.py", files)
        self.assertIn("source_mapping.py", files)
        self.assertIn("sqlite_source.py", files)
        dockerfile = (ROOT / "deploy/Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY src/onemem_connect/*.py", dockerfile)
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('"onemem_connect"', pyproject)


if __name__ == "__main__":
    unittest.main()
