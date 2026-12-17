"""Real temporary SQLite tests for the T05 read-only source adapter."""
from __future__ import annotations

from contextlib import closing, contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.message import Message
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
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
    BootstrapService,
    ConnectControl,
    ConnectRuntime,
    GrantFailure,
    GrantsService,
    InMemoryTransport,
    LocalOwnerAuthorizer,
    OwnerService,
    OwnerSession,
    PairingFailure,
    PairingService,
    SQLITE_SOURCE_SCOPE_LIMIT,
    SQLiteMemorySource,
    SQLiteTargetProvider,
    SourceManifestProvider,
    SourceUnavailable,
    StateStore,
    TargetBackendMismatch,
    TargetIdentity,
    TargetIdentityUnavailable,
    TargetReplaced,
    build_manifest,
    sqlite_target_identity,
)

import server  # noqa: E402
import onemem_connect.sqlite_source as sqlite_source_module  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]
BASE = "/memory-connect/v1"


def json_bytes(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def utc_text(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def backup_sqlite(source, target):
    with closing(sqlite3.connect(str(source))) as source_db, closing(
        sqlite3.connect(str(target))
    ) as target_db:
        source_db.backup(target_db)


def logical_db_digest(path):
    """Hash schema and business rows read through a separate read-only connection."""
    path = Path(path)
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        schema = conn.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
        ).fetchall()
        docs = conn.execute(
            "SELECT id,title,content,created_at,updated_at FROM docs ORDER BY id"
        ).fetchall()
        try:
            archive = conn.execute(
                "SELECT original_doc_id,title,content,archived_at FROM memory_archive ORDER BY original_doc_id"
            ).fetchall()
        except sqlite3.OperationalError:
            archive = []
        payload = json.dumps([schema, docs, archive], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class SQLiteTestBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="onemem-t05-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.clock = Clock(T0)
        self.authorizer = LocalOwnerAuthorizer()
        self.owner = OwnerSession("synthetic-owner", local=True, writable=True, project_locked=False)
        self.db_path = self.root / "memory.db"
        self.backends = {}
        self.backend_for(self.db_path)
        self.install(scope="global", db_path=self.db_path)

    def backend_for(self, path):
        path = Path(path)
        if path not in self.backends:
            self.backends[path] = server.SQLiteBackend({
                "MEMORY_BACKEND": "sqlite",
                "MEMORY_DB_PATH": str(path),
            })
        return self.backends[path]

    def install(
        self,
        *,
        scope="global",
        db_path=None,
        private_name="private",
        anchor_name="rollback-anchor",
        source_scope=None,
        deadline_seconds=1.5,
        max_scope_rows=SQLITE_SOURCE_SCOPE_LIMIT,
    ):
        db_path = Path(db_path or self.db_path)
        self.active_scope = scope
        self.active_db_path = db_path
        self.private = self.root / private_name
        self.anchor = self.root / anchor_name
        self.target_provider = SQLiteTargetProvider(db_path, scope=scope)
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
        self.source = SQLiteMemorySource(
            self.store,
            db_path,
            scope=scope if source_scope is None else source_scope,
            max_scope_rows=max_scope_rows,
            deadline_seconds=deadline_seconds,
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
        # Legacy lifecycle parsing expects Supersedes immediately before Updated.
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
        path=None,
        tags=None,
        predecessor=None,
        extras=None,
        updated="2026-01-01",
        lang="zh",
        raw_content=None,
        raw_title=None,
    ):
        path = Path(path or self.active_db_path)
        db = self.backend_for(path)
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
        with closing(db._connect()) as conn, conn:
            db._insert_doc(conn, doc_id, stored_title, content)
            conn.execute("UPDATE docs SET updated_at = ? WHERE id = ?", (updated, doc_id))
        return stored_title, content

    def update_doc(self, doc_id, title, content, *, path=None):
        path = Path(path or self.active_db_path)
        db = self.backend_for(path)
        with closing(db._connect()) as conn, conn:
            row = conn.execute("SELECT rowid FROM docs WHERE id=?", (doc_id,)).fetchone()
            if row is None:
                raise KeyError(doc_id)
            rowid = row["rowid"]
            conn.execute("UPDATE docs SET title=?, content=? WHERE id=?", (title, content, doc_id))
            if db.fts:
                conn.execute("DELETE FROM docs_fts WHERE rowid=?", (rowid,))
                conn.execute("INSERT INTO docs_fts(rowid,title,content) VALUES (?,?,?)", (rowid, title, content))

    def get_doc(self, doc_id, *, path=None):
        path = Path(path or self.active_db_path)
        with closing(sqlite3.connect(str(path))) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT id,title,content,created_at,updated_at FROM docs WHERE id=?", (doc_id,)).fetchone()
            return dict(row) if row else None

    def raw_revision(self, doc_id, *, path=None):
        row = self.get_doc(doc_id, path=path)
        return server._revision(row)

    def archive_doc(self, doc_id, *, path=None):
        path = Path(path or self.active_db_path)
        db = self.backend_for(path)
        return db.archive_active(None, None, doc_id, self.raw_revision(doc_id, path=path))

    def delete_doc(self, doc_id, *, path=None):
        path = Path(path or self.active_db_path)
        db = self.backend_for(path)
        return db.delete_doc(doc_id)

    def bulk_seed_private(self, count, *, scope="Personal", marker_prefix="PRIVATE-TITLE-MARKER"):
        rows = []
        for index in range(count):
            doc_id = "private-%04d" % index
            title = "[L3-Project] %s-%04d 私人标题" % (marker_prefix, index)
            content = (
                "# %s\n\n"
                "> Type: project | Scope: %s | Status: active | Updated: 2026-12-01\n"
                "> Tags: [] | Source-Agent: unknown\n\n%s-%04d 合成干扰正文。\n"
            ) % (title, scope, marker_prefix, index)
            rows.append((doc_id, title, content, "2026-12-01", "2026-12-01"))
        with closing(sqlite3.connect(str(self.active_db_path), timeout=10)) as conn:
            conn.executemany(
                "INSERT INTO docs(id,title,content,created_at,updated_at) VALUES (?,?,?,?,?)",
                rows,
            )
            conn.commit()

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

    def all_available(self, device_token, *, app_instance_id="inst-a", app_label="Codex", hours=24):
        request = self.create_grant_request(device_token, app_instance_id, app_label)
        preview = self.grants.owner_preview(self.owner, request["request_id"], duration_hours=hours)
        return request, preview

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
        try:
            data = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            data = None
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

    def mcp_list(self, runtime, app_token, *, req_id=1):
        payload = {"jsonrpc": "2.0", "id": req_id, "method": "tools/list"}
        headers = {"Content-Type": "application/json"}
        if app_token is not None:
            headers["Authorization"] = "Bearer " + app_token
        return self.invoke_http("POST", "/memory-connect/mcp", body=json_bytes(payload), headers=headers, runtime=runtime)

    def stored_text(self):
        return self.store.state_path.read_text(encoding="utf-8") + self.store.anchor_path.read_text(encoding="utf-8")


class TargetIdentityTests(SQLiteTestBase):
    def test_missing_or_nonregular_target_never_creates_files(self):
        missing = self.root / "absent" / "nested" / "memory.db"
        with self.assertRaises(TargetIdentityUnavailable):
            sqlite_target_identity(missing, "global")
        self.assertFalse(missing.parent.exists())
        self.assertFalse(missing.exists())

        directory = self.root / "directory-target"
        directory.mkdir()
        with self.assertRaises(TargetIdentityUnavailable):
            sqlite_target_identity(directory, "global")
        with self.assertRaises(ValueError):
            SQLiteTargetProvider(self.db_path, scope="")
        with self.assertRaises(ValueError):
            SQLiteMemorySource(self.store, self.db_path, scope="")
        with self.assertRaises(ValueError):
            SQLiteMemorySource(self.store, self.db_path, max_scope_rows=0)
        with self.assertRaises(ValueError):
            SQLiteMemorySource(self.store, self.db_path, deadline_seconds=0)

    def test_physical_identity_is_stable_for_writes_and_changes_on_replacement(self):
        first = sqlite_target_identity(self.db_path, "global")
        second = sqlite_target_identity(self.db_path, "global")
        self.assertEqual(first, second)
        self.assertEqual(first.backend, "sqlite")
        self.assertEqual(first.scope, "global")
        self.assertIn("ino=", first.physical_id)
        self.assertIn("dev=", first.physical_id)
        self.assertIn("generation-schema=v1", first.physical_id)
        self.assertIn("generation=", first.physical_id)
        self.assertNotIn("application_id=", first.physical_id)
        self.assertNotIn("user_version=", first.physical_id)

        # The legacy header words are format metadata, not a unique database
        # identifier.  Changing them must not silently rotate the trusted
        # generation stored in the private identity table.
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            conn.execute("PRAGMA application_id = 1001")
            conn.execute("PRAGMA user_version = 2")
            conn.commit()
        header_changed = sqlite_target_identity(self.db_path, "global")
        self.assertEqual(header_changed.physical_id, first.physical_id)

        self.seed_doc("d1", "preference", "global", "回复语言", "优先使用中文。")
        after_write = sqlite_target_identity(self.db_path, "global")
        self.assertEqual(first.physical_id, after_write.physical_id)

        replacement = self.root / "replacement.db"
        self.backend_for(replacement)
        os.replace(replacement, self.db_path)
        replaced = sqlite_target_identity(self.db_path, "global")
        self.assertNotEqual(first.physical_id, replaced.physical_id)

        with self.assertRaises(TargetReplaced):
            self.store.read_verified()

    def test_backend_migration_creates_unique_persistent_generations_fail_closed(self):
        left = self.root / "legacy-left.db"
        right = self.root / "legacy-right.db"
        for path in (left, right):
            with closing(sqlite3.connect(str(path))) as conn:
                conn.execute("CREATE TABLE legacy_fixture(n INTEGER)")
                conn.execute("PRAGMA application_id = 1001")
                conn.execute("PRAGMA user_version = 2")
                conn.commit()
            with self.assertRaises(TargetIdentityUnavailable):
                sqlite_target_identity(path, "global")

        self.backend_for(left)
        self.backend_for(right)
        left_identity = sqlite_target_identity(left, "global")
        right_identity = sqlite_target_identity(right, "global")
        self.assertNotEqual(left_identity.physical_id, right_identity.physical_id)

        # Reopening the normal backend preserves the existing generation.
        server.SQLiteBackend({
            "MEMORY_BACKEND": "sqlite",
            "MEMORY_DB_PATH": str(left),
        })
        self.assertEqual(sqlite_target_identity(left, "global"), left_identity)

        malformed = self.root / "malformed-identity.db"
        with closing(sqlite3.connect(str(malformed))) as conn:
            conn.execute(
                "CREATE TABLE _onemem_target_identity ("
                "singleton INTEGER PRIMARY KEY, generation TEXT NOT NULL)"
            )
            conn.execute(
                "INSERT INTO _onemem_target_identity VALUES (1, 'not-a-generation')"
            )
            conn.commit()
        with self.assertRaises(RuntimeError):
            server.SQLiteBackend({
                "MEMORY_BACKEND": "sqlite",
                "MEMORY_DB_PATH": str(malformed),
            })
        with self.assertRaises(TargetIdentityUnavailable):
            sqlite_target_identity(malformed, "global")

    def test_private_identity_table_shape_and_constraints_are_verified(self):
        view = self.root / "identity-view.db"
        with closing(sqlite3.connect(str(view))) as conn:
            conn.execute(
                "CREATE VIEW _onemem_target_identity AS SELECT 1 AS singleton,"
                " lower(hex(zeroblob(32))) AS generation"
            )
        with self.assertRaises(TargetIdentityUnavailable):
            sqlite_target_identity(view, "global")
        with self.assertRaises(RuntimeError):
            self.backend_for(view)

        unconstrained = self.root / "identity-no-check.db"
        with closing(sqlite3.connect(str(unconstrained))) as conn:
            conn.execute(
                "CREATE TABLE _onemem_target_identity ("
                "singleton INTEGER PRIMARY KEY, generation TEXT NOT NULL)"
            )
            conn.execute(
                "INSERT INTO _onemem_target_identity VALUES (1, ?)",
                ("a" * 64,),
            )
            conn.commit()
        with self.assertRaises(TargetIdentityUnavailable):
            sqlite_target_identity(unconstrained, "global")
        with self.assertRaises(RuntimeError):
            self.backend_for(unconstrained)

    def test_scan_requires_verified_sqlite_binding_and_exact_scope_before_opening(self):
        self.seed_doc("g1", "preference", "global", "回复语言", "GLOBAL-ONLY。")
        self.seed_doc("p1", "preference", "Personal", "回复语言", "PERSONAL-ONLY。")

        scan = self.source.scan("Personal")
        self.assertFalse(scan.complete)
        self.assertEqual(scan.documents, ())

        wrong_configured = SQLiteMemorySource(self.store, self.db_path, scope="Personal")
        self.assertFalse(wrong_configured.scan("global").complete)

        other_db = self.root / "other.db"
        self.backend_for(other_db)
        other_store = StateStore(
            self.root / "other-private",
            anchor_dir=self.root / "other-anchor",
            clock=self.clock,
            target_provider=SQLiteTargetProvider(other_db, scope="global"),
        )
        other_store.initialize()
        mismatched = SQLiteMemorySource(other_store, self.db_path, scope="global")
        with self.assertRaises(TargetReplaced):
            mismatched.scan("global")

        weknora_store = StateStore(
            self.root / "weknora-private",
            anchor_dir=self.root / "weknora-anchor",
            clock=self.clock,
            target_provider=lambda: TargetIdentity("weknora", "synthetic-weknora-instance", "global"),
        )
        weknora_store.initialize()
        wrong_backend = SQLiteMemorySource(weknora_store, self.db_path, scope="global")
        with self.assertRaises(TargetBackendMismatch):
            wrong_backend.scan("global")

        project_db = self.root / "project.db"
        self.backend_for(project_db)
        self.install(
            scope="Demo",
            db_path=project_db,
            private_name="project-private",
            anchor_name="project-anchor",
        )
        self.seed_doc("demo-1", "preference", "Demo", "语言", "DEMO-ONLY。")
        self.seed_doc("global-1", "preference", "global", "语言", "GLOBAL-NOT-FOR-PROJECT。")
        self.seed_doc("old-1", "preference", "Demo-old", "语言", "OLD-PROJECT。")
        self.seed_doc("unknown-1", "preference", "Demo", "语言", "UNKNOWN", raw_content="not markdown at all")
        scan = self.source.scan("Demo")
        self.assertTrue(scan.complete, scan.reason)
        self.assertEqual([doc.doc_id for doc in scan.documents], ["demo-1"])
        self.assertEqual(scan.documents[0].body, "DEMO-ONLY。")
        self.assertFalse(self.source.scan("global").complete)
        self.assertFalse(self.source.scan("Demo-old").complete)

        mismatched_scope = SQLiteMemorySource(self.store, project_db, scope="global")
        self.assertFalse(mismatched_scope.scan("Demo").complete)


class SourceMappingTests(SQLiteTestBase):
    def test_exact_scope_parsing_title_keys_and_profile_sentence_offsets(self):
        self.seed_doc("doc-lang", "preference", "global", "回复语言", "优先使用简体中文。")
        self.seed_doc("doc-habit", "habit", "global", "评审习惯", "提交前先运行隔离测试。")
        profile_body = "😀 e\u0301 否定：不要用英文。第一句“引号”。\n条件：除非用户明确要求。"
        self.seed_doc("doc-profile", "profile", "global", "个人核心画像", profile_body)
        self.seed_doc("doc-same-title", "preference", "global", "回复语言", "Always reply in English.")
        self.seed_doc("doc-private", "preference", "Personal", "回复语言", "PRIVATE-SAME-TITLE。")
        self.seed_doc("doc-project", "project", "global", "项目", "NONELIGIBLE-PROJECT。")
        self.seed_doc("doc-legacy", "preference", "global", "回复语言", "LEGACY-UNKNOWN", raw_content="plain text")

        scan = self.source.scan("global")
        self.assertTrue(scan.complete, scan.reason)
        by_id = {doc.doc_id: doc for doc in scan.documents}
        self.assertEqual(set(by_id), {"doc-lang", "doc-habit", "doc-profile", "doc-same-title"})
        self.assertTrue(all(doc.scope == "global" for doc in scan.documents))
        self.assertTrue(all(doc.status == "active" for doc in scan.documents))

        lang_span = by_id["doc-lang"].spans[0]
        same_span = by_id["doc-same-title"].spans[0]
        self.assertEqual(lang_span.key, same_span.key)
        self.assertTrue(lang_span.key.startswith("pref."))
        self.assertEqual(by_id["doc-habit"].spans[0].key[:5], "habit")
        self.assertNotEqual(lang_span.key, by_id["doc-habit"].spans[0].key)

        profile = by_id["doc-profile"]
        self.assertEqual(profile.body, profile_body)
        self.assertEqual([profile.body[s.start:s.end] for s in profile.spans],
                         ["😀 e\u0301 否定：不要用英文。", "第一句“引号”。", "条件：除非用户明确要求。"])
        offsets = [(s.start, s.end) for s in profile.spans]
        self.assertEqual(offsets, [(0, 14), (14, 22), (23, 35)])
        self.assertEqual(len({s.key for s in profile.spans}), 3)

        snap = self.store.read()
        built = build_manifest(
            scan,
            scope="global",
            target_id=snap.target.target_id,
            binding_version=snap.target.binding_version,
            now=self.clock.value,
        )
        entries = {e.text: e for e in built.snapshot.entries}
        for span in profile.spans:
            entry = entries[profile.body[span.start:span.end]]
            self.assertEqual((entry.start, entry.end), (span.start, span.end))
            self.assertEqual(entry.excerpt_hash, hashlib.sha256(entry.text.encode("utf-8")).hexdigest())
        self.assertEqual(entries["优先使用简体中文。"].key, entries["Always reply in English."].key)
        self.assertNotIn("PRIVATE-SAME-TITLE。", entries)
        self.assertNotIn("NONELIGIBLE-PROJECT。", entries)
        self.assertNotIn("LEGACY-UNKNOWN", entries)

        scan_again = self.source.scan("global")
        self.assertEqual(
            sorted((d.doc_id, d.revision) for d in scan.documents),
            sorted((d.doc_id, d.revision) for d in scan_again.documents),
        )

    def test_optional_header_metadata_and_invalid_documents_pause_independently(self):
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
        self.seed_doc(
            "doc-bad-priority", "preference", "global", "坏优先级", "BAD-PRIORITY。",
            extras={"Priority": "high"},
        )
        self.seed_doc(
            "doc-bad-expiry", "preference", "global", "坏期限", "BAD-EXPIRY。",
            extras={"Expires": "tomorrow"},
        )
        self.seed_doc(
            "doc-bad-key", "preference", "global", "坏键", "BAD-KEY。",
            extras={"Key": "Reply Language"},
        )
        self.seed_doc(
            "doc-empty-body", "preference", "global", "空正文", "unused",
            raw_title="[L1-Pref] 空正文",
            raw_content="# [L1-Pref] 空正文\n\n> Type: preference | Scope: global | Status: active | Updated: 2026-01-01\n> Tags: [] | Source-Agent: unknown\n\n   \n",
        )
        self.seed_doc("doc-old-extra", "preference", "global", "旧规则", "OLD-EXTRA。")
        self.seed_doc(
            "doc-new-extra", "preference", "global", "旧规则", "NEW-EXTRA。",
            predecessor="doc-old-extra",
            extras={"Key": "review.extra", "Priority": "50"},
        )
        self.seed_doc(
            "doc-long-profile-key", "profile", "global", "长键画像", "一句。二句。",
            extras={"Key": "a" * 128},
        )

        scan = self.source.scan("global")
        self.assertTrue(scan.complete, scan.reason)
        by_id = {doc.doc_id: doc for doc in scan.documents}
        self.assertEqual(by_id["doc-lang"].status, "active")
        self.assertEqual(by_id["doc-lang"].spans[0].key, "reply.language")
        self.assertEqual(by_id["doc-lang"].spans[0].priority, 40)
        self.assertEqual(by_id["doc-lang"].spans[0].expires_at, future)
        self.assertEqual(by_id["doc-habit"].spans[0].key[:5], "habit")
        self.assertEqual(by_id["doc-habit"].spans[0].priority, 20)
        self.assertNotIn("doc-old-extra", by_id)
        self.assertEqual(by_id["doc-new-extra"].status, "active")
        self.assertEqual(by_id["doc-new-extra"].spans[0].key, "review.extra")
        self.assertEqual(by_id["doc-new-extra"].spans[0].priority, 50)
        for bad in ("doc-bad-priority", "doc-bad-expiry", "doc-bad-key"):
            self.assertEqual(by_id[bad].status, "unverifiable")
        self.assertEqual(by_id["doc-long-profile-key"].status, "unverifiable")
        self.assertNotIn("doc-empty-body", by_id)
        snap = self.store.read()
        built = build_manifest(
            scan,
            scope="global",
            target_id=snap.target.target_id,
            binding_version=snap.target.binding_version,
            now=self.clock.value,
        )
        texts = {e.text: e for e in built.snapshot.entries}
        self.assertEqual(
            set(texts),
            {"优先使用简体中文。", "先给结论，再列风险。", "提交前先运行隔离测试。", "NEW-EXTRA。"},
        )
        self.assertEqual(texts["优先使用简体中文。"].expires_at, future)
        self.assertEqual(texts["优先使用简体中文。"].priority, 40)
        self.assertNotIn("EXPIRED-PREFERENCE。", texts)
        self.assertEqual(
            set(built.unverified_doc_ids),
            {"doc-bad-priority", "doc-bad-expiry", "doc-bad-key", "doc-long-profile-key"},
        )

    def test_supersede_chain_branch_and_cycle_lifecycle_mapping(self):
        self.seed_doc("a", "preference", "global", "规则", "旧规则。")
        self.seed_doc("b", "preference", "global", "规则", "新规则。", predecessor="a")
        self.seed_doc("d", "preference", "global", "独立", "独立规则。")
        scan = self.source.scan("global")
        self.assertTrue(scan.complete)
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

        self.delete_doc("c")
        scan = self.source.scan("global")
        by_id = {doc.doc_id: doc for doc in scan.documents}
        self.assertEqual(by_id["b"].status, "active")

        title, content = self.build_markdown(
            "preference", "global", "规则", "旧规则。", predecessor="b"
        )
        self.update_doc("a", title, content)
        scan = self.source.scan("global")
        by_id = {doc.doc_id: doc for doc in scan.documents}
        self.assertEqual(by_id["a"].status, "unverifiable")
        self.assertEqual(by_id["b"].status, "unverifiable")
        self.assertEqual(by_id["d"].status, "active")

        self.seed_doc("closed", "preference", "global", "已结项", "CLOSED-RULE。", tags=["已结项"])
        scan = self.source.scan("global")
        by_id = {doc.doc_id: doc for doc in scan.documents}
        self.assertNotIn("closed", by_id)
        self.assertEqual(by_id["d"].status, "active")

        self.seed_doc("self", "preference", "global", "自环", "SELF-CYCLE。", predecessor="self")
        scan = self.source.scan("global")
        by_id = {doc.doc_id: doc for doc in scan.documents}
        self.assertEqual(by_id["self"].status, "unverifiable")


class SQLiteLimitAndReadOnlyTests(SQLiteTestBase):
    def test_empty_database_is_complete_but_missing_or_invalid_database_is_unavailable(self):
        scan = self.source.scan("global")
        self.assertTrue(scan.complete)
        self.assertEqual(scan.documents, ())

        _device, token = self.register_device("空库设备")
        request = self.create_grant_request(token)
        with self.assertRaises(GrantFailure) as empty:
            self.grants.owner_preview(self.owner, request["request_id"])
        self.assertEqual((empty.exception.status, empty.exception.code), (409, "empty_manifest"))

        other_schema = self.root / "other-schema.db"
        with closing(sqlite3.connect(str(other_schema))) as conn:
            conn.execute("CREATE TABLE unrelated (id TEXT)")
            conn.commit()
        with self.assertRaises(TargetIdentityUnavailable):
            sqlite_target_identity(other_schema, "global")
        unbound = StateStore(
            self.root / "other-private",
            anchor_dir=self.root / "other-anchor",
            clock=self.clock,
            target_provider=SQLiteTargetProvider(other_schema, scope="global"),
        )
        with self.assertRaises(TargetIdentityUnavailable):
            unbound.initialize()
        self.assertFalse((self.root / "other-private").exists())

        text_file = self.root / "not-sqlite.db"
        text_file.write_text("this is not a sqlite database", encoding="utf-8")
        with self.assertRaises(TargetIdentityUnavailable):
            sqlite_target_identity(text_file, "global")
        text_store = StateStore(
            self.root / "text-private",
            anchor_dir=self.root / "text-anchor",
            clock=self.clock,
            target_provider=SQLiteTargetProvider(text_file, scope="global"),
        )
        with self.assertRaises(TargetIdentityUnavailable):
            text_store.initialize()
        self.assertFalse((self.root / "text-private").exists())

        # A database with a valid identity but missing business schema remains
        # a well-identified target; the source reports an incomplete scan
        # instead of treating it as an empty memory store.
        missing_schema = self.root / "missing-schema.db"
        self.backend_for(missing_schema)
        with closing(sqlite3.connect(str(missing_schema))) as conn:
            conn.execute("DROP TABLE docs")
            conn.commit()
        self.install(
            scope="global",
            db_path=missing_schema,
            private_name="missing-schema-private",
            anchor_name="missing-schema-anchor",
        )
        missing_scan = self.source.scan("global")
        self.assertFalse(missing_scan.complete)
        self.assertEqual(missing_scan.documents, ())

    def test_missing_database_refuses_binding_and_never_creates_files(self):
        missing = self.root / "absent" / "memory.db"
        provider = SQLiteTargetProvider(missing, scope="global")
        store = StateStore(
            self.root / "missing-private",
            anchor_dir=self.root / "missing-anchor",
            clock=self.clock,
            target_provider=provider,
        )
        with self.assertRaises(TargetIdentityUnavailable):
            store.initialize()
        self.assertFalse(missing.parent.exists())
        self.assertFalse(missing.exists())
        self.assertFalse((self.root / "missing-private").exists())

        moved = self.root / "moved-for-source.db"
        os.replace(self.db_path, moved)
        try:
            with self.assertRaises(TargetIdentityUnavailable):
                self.source.scan("global")
            self.assertFalse(self.db_path.exists())
        finally:
            os.replace(moved, self.db_path)

    def test_scope_limit_and_deadline_return_incomplete_without_partial_documents(self):
        for index in range(5):
            self.seed_doc("g%d" % index, "preference", "global", "偏好%d" % index, "规则%d。" % index)
        limited = SQLiteMemorySource(self.store, self.db_path, scope="global", max_scope_rows=4)
        scan = limited.scan("global")
        self.assertFalse(scan.complete)
        self.assertEqual(scan.reason, "scan_limit")
        self.assertEqual(scan.documents, ())

        provider = SourceManifestProvider(self.store, limited, clock=self.clock, deadline_seconds=1.5)
        with self.assertRaises(SourceUnavailable):
            provider.provide(self.owner, self.store.read().target.target_id)

        past = self.source.scan("global", deadline=time.monotonic() - 1)
        self.assertFalse(past.complete)
        self.assertEqual(past.reason, "deadline")
        self.assertEqual(past.documents, ())

        token = self.register_device("限流设备")[1]
        request = self.create_grant_request(token)
        with mock.patch.object(self.grants, "_manifest_provider", provider):
            with self.assertRaises(GrantFailure) as preview_unavailable:
                self.grants.owner_preview(self.owner, request["request_id"])
        self.assertEqual((preview_unavailable.exception.status, preview_unavailable.exception.code), (503, "manifest_unavailable"))

    def test_default_scope_limit_allows_10000_and_stops_at_10001(self):
        def fill(total):
            rows = []
            for index in range(total):
                title = "[L1-Pref] 规则%05d" % index
                content = (
                    "# %s\n\n"
                    "> Type: preference | Scope: global | Status: active | Updated: 2026-01-01\n"
                    "> Tags: [] | Source-Agent: unknown\n\n规则正文%05d。\n"
                ) % (title, index)
                rows.append(("bulk-%05d" % index, title, content, "2026-01-01", "2026-01-01"))
            with closing(sqlite3.connect(str(self.db_path), timeout=10)) as conn:
                conn.executemany(
                    "INSERT INTO docs(id,title,content,created_at,updated_at) VALUES (?,?,?,?,?)",
                    rows,
                )
                conn.commit()

        fill(SQLITE_SOURCE_SCOPE_LIMIT)
        at_limit = SQLiteMemorySource(self.store, self.db_path, scope="global", deadline_seconds=10.0)
        started = time.monotonic()
        scan = at_limit.scan("global", deadline=time.monotonic() + 10.0)
        elapsed_full = time.monotonic() - started
        self.assertTrue(scan.complete, scan.reason)
        self.assertEqual(len(scan.documents), SQLITE_SOURCE_SCOPE_LIMIT)
        self.assertLess(elapsed_full, 8.0)

        self.seed_doc("bulk-over-limit", "preference", "global", "超出上限", "OVER-LIMIT。")
        started = time.monotonic()
        scan = at_limit.scan("global", deadline=time.monotonic() + 10.0)
        elapsed_over = time.monotonic() - started
        self.assertFalse(scan.complete)
        self.assertEqual(scan.reason, "scan_limit")
        self.assertEqual(scan.documents, ())
        self.assertLess(elapsed_over, 8.0)


class EndToEndSQLiteTests(SQLiteTestBase):
    def _seed_p1_to_p4(self):
        long_filler = "旧画像未选内容" * 250
        selected = "回答时优先使用短句。"
        tail = "PRIVATE-L0-TAIL。"
        self.seed_doc("doc-p1", "preference", "global", "回复语言", "优先使用简体中文。")
        self.seed_doc("doc-p2", "preference", "global", "评审结构", "先给结论，再列风险。")
        self.seed_doc("doc-p3", "habit", "global", "评审习惯", "提交前先运行隔离测试。")
        self.seed_doc("doc-p4", "preference", "global", "称呼", "P4-HIDDEN-称呼我为小林。")
        self.seed_doc("doc-profile", "profile", "global", "个人核心画像", long_filler + "\n" + selected + "\n" + tail)
        self.seed_doc("doc-closed", "preference", "global", "已归档标签", "CLOSED-HIDDEN。", tags=["已结项"])
        self.seed_doc("doc-archived", "preference", "global", "已移入归档", "ARCHIVED-HIDDEN。")
        self.assertEqual(self.archive_doc("doc-archived")["status"], "archived")
        self.bulk_seed_private(1000)
        return long_filler, selected, tail

    def test_shared_install_preview_approval_read_separation_and_readonly_snapshot(self):
        long_filler, selected, tail = self._seed_p1_to_p4()
        artifacts = {
            "history.db": b"history-fixture-not-read-by-bootstrap",
            "jobs/job.json": b'{"job":"synthetic"}\n',
            "receipts/receipt.json": b'{"receipt":"synthetic"}\n',
        }
        for relative, data in artifacts.items():
            target = self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        digest_before = logical_db_digest(self.db_path)
        main_before = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
        main_stat_before = os.stat(self.db_path)

        _device, token = self.register_device("公司电脑")
        runtime = self.make_runtime()

        with mock.patch.object(server, "WeKnoraBackend", side_effect=AssertionError("weknora backend instantiated")), \
                mock.patch.object(server, "SQLiteBackend", side_effect=AssertionError("legacy SQLiteBackend instantiated")), \
                mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network access")):
            request_a = self.create_grant_request(token, "inst-a", "Codex")
            preview_all = self.grants.owner_preview(self.owner, request_a["request_id"])
            available = list(preview_all.available_items)
            available_texts = [entry.text for entry in available]
            self.assertIn("优先使用简体中文。", available_texts)
            self.assertIn("先给结论，再列风险。", available_texts)
            self.assertIn("提交前先运行隔离测试。", available_texts)
            self.assertIn("P4-HIDDEN-称呼我为小林。", available_texts)
            self.assertIn(selected, available_texts)
            self.assertIn(long_filler, available_texts)
            self.assertIn(tail, available_texts)
            preview_text = json.dumps([e.text for e in available], ensure_ascii=False)
            for forbidden in ("PRIVATE-TITLE-MARKER", "ARCHIVED-HIDDEN", "CLOSED-HIDDEN"):
                self.assertNotIn(forbidden, preview_text)

            by_text = {entry.text: entry.item_id for entry in available}
            ids_a = [by_text["优先使用简体中文。"], by_text["先给结论，再列风险。"], by_text[selected]]
            preview_a = self.grants.owner_preview(self.owner, request_a["request_id"], item_ids=ids_a)
            self.assertEqual(set(e.item_id for e in preview_a.items), set(ids_a))
            self.assertEqual(self.grants.owner_decide(
                self.owner,
                request_a["request_id"],
                "approve",
                item_ids=ids_a,
                manifest_version=preview_a.manifest_version,
                preview_version=preview_a.preview_version,
                duration_hours=24,
                expected_epoch=preview_a.epoch,
            ).status, "approved")
            issued_a = self.grants.exchange_grant(request_a["request_id"], request_a["claim_code"], token).body

            request_b = self.create_grant_request(token, "inst-b", "Claude Code")
            ids_b = [by_text["提交前先运行隔离测试。"]]
            preview_b = self.grants.owner_preview(self.owner, request_b["request_id"], item_ids=ids_b)
            self.grants.owner_decide(
                self.owner,
                request_b["request_id"],
                "approve",
                item_ids=ids_b,
                manifest_version=preview_b.manifest_version,
                preview_version=preview_b.preview_version,
                duration_hours=24,
                expected_epoch=preview_b.epoch,
            )
            issued_b = self.grants.exchange_grant(request_b["request_id"], request_b["claim_code"], token).body

            tools = self.mcp_list(runtime, issued_a["app_token"])
            self.assertEqual(tools.status, 200)
            self.assertEqual([tool["name"] for tool in tools.data["result"]["tools"]], ["memory_bootstrap"])

            response_a = self.mcp_call(runtime, issued_a["app_token"])
            self.assertEqual(response_a.status, 200)
            result_a = response_a.data["result"]["structuredContent"]
            self.assertEqual(result_a["status"], "ready")
            self.assertEqual(result_a["coverage"], {"complete": True, "reasons": []})
            self.assertEqual(set(item["text"] for item in result_a["items"]),
                             {"优先使用简体中文。", "先给结论，再列风险。", selected})
            for item in result_a["items"]:
                self.assertEqual(set(item), {"ref", "key", "text"})
            for forbidden in (
                "PRIVATE-TITLE-MARKER", "ARCHIVED-HIDDEN", "CLOSED-HIDDEN", "P4-HIDDEN",
                "旧画像未选内容", "PRIVATE-L0-TAIL", "doc-p1", "doc-p2", "doc-profile",
                str(self.db_path), "1000",
            ):
                self.assertNotIn(forbidden, response_a.raw)

            response_b = self.mcp_call(runtime, issued_b["app_token"])
            result_b = response_b.data["result"]["structuredContent"]
            self.assertEqual(result_b["status"], "ready")
            self.assertEqual([item["text"] for item in result_b["items"]], ["提交前先运行隔离测试。"])
            for forbidden in ("优先使用简体中文。", "先给结论，再列风险。", "P4-HIDDEN", "PRIVATE-TITLE-MARKER", selected):
                self.assertNotIn(forbidden, response_b.raw)

            trial = self.owner_service.trial_grant(self.owner, issued_a["grant_id"])
            self.assertEqual(trial["status"], "ready")
            self.assertEqual(trial["items"], result_a["items"])
            events = self.owner_service.events(self.owner)["events"]
            event_names = [event["event"] for event in events]
            self.assertIn("bootstrap.call", event_names)
            self.assertIn("bootstrap.trial", event_names)
            event_text = json.dumps(events, ensure_ascii=False)
            for forbidden in (
                "优先使用简体中文。", "先给结论，再列风险。", "P4-HIDDEN", "PRIVATE-TITLE-MARKER",
                token, issued_a["app_token"], issued_b["app_token"], request_a["claim_code"],
            ):
                self.assertNotIn(forbidden, event_text)

            # Every read above used a snapshot and changed no business table.
            digest_after = logical_db_digest(self.db_path)
            main_after = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
            main_stat_after = os.stat(self.db_path)
            self.assertEqual(digest_before, digest_after)
            self.assertEqual(main_before, main_after)
            self.assertEqual(main_stat_before.st_size, main_stat_after.st_size)
            self.assertEqual(main_stat_before.st_mtime_ns, main_stat_after.st_mtime_ns)
            for relative, data in artifacts.items():
                self.assertEqual((self.root / relative).read_bytes(), data)

            # Deliberately updating hidden P4 later does not alter A's visible
            # items or revision.
            old_revision = result_a["context_revision"]
            title, content = self.build_markdown(
                "preference", "global", "称呼", "P4-HIDDEN-NEW-称呼我为小林。"
            )
            self.update_doc("doc-p4", title, content)
            again_a = self.mcp_call(runtime, issued_a["app_token"]).data["result"]["structuredContent"]
            self.assertEqual(again_a["status"], "ready")
            self.assertEqual(again_a["items"], result_a["items"])
            self.assertEqual(again_a["context_revision"], old_revision)
            self.assertNotIn("P4-HIDDEN-NEW", json.dumps(again_a, ensure_ascii=False))

        state_text = self.stored_text()
        for forbidden in (
            "优先使用简体中文。", "先给结论，再列风险。", "提交前先运行隔离测试。",
            "P4-HIDDEN", "PRIVATE-TITLE-MARKER", "ARCHIVED-HIDDEN", "旧画像未选内容",
            token, issued_a["app_token"], issued_b["app_token"], request_a["claim_code"],
            str(self.db_path),
        ):
            self.assertNotIn(forbidden, state_text)

    def test_project_bound_install_reads_only_its_scope_and_never_falls_back(self):
        project_db = self.root / "demo.db"
        self.backend_for(project_db)
        self.install(
            scope="Demo",
            db_path=project_db,
            private_name="demo-private",
            anchor_name="demo-anchor",
        )
        self.seed_doc("demo-lang", "preference", "Demo", "回复语言", "DEMO-SPECIFIC-PREFERENCE。")
        self.seed_doc("old-lang", "preference", "Demo-old", "回复语言", "OLD-SCOPE-HIDDEN。")
        self.seed_doc("global-lang", "preference", "global", "回复语言", "GLOBAL-SCOPE-HIDDEN。")
        self.seed_doc("demo-unknown", "preference", "Demo", "未知", "UNUSED", raw_content="fragment only")
        self.bulk_seed_private(1000, scope="Demo", marker_prefix="DEMO-PRIVATE-MARKER")

        scan = self.source.scan("Demo")
        self.assertTrue(scan.complete, scan.reason)
        self.assertEqual([doc.doc_id for doc in scan.documents], ["demo-lang"])

        _device, token = self.register_device("项目电脑")
        request, preview = self.all_available(token)
        self.assertEqual([entry.text for entry in preview.available_items], ["DEMO-SPECIFIC-PREFERENCE。"])
        item_id = preview.available_items[0].item_id
        request2, _preview, _approved, issued = self.issue_selected(token, [item_id])
        runtime = self.make_runtime()
        response = self.mcp_call(runtime, issued["app_token"])
        result = response.data["result"]["structuredContent"]
        self.assertEqual(result["status"], "ready")
        self.assertEqual([item["text"] for item in result["items"]], ["DEMO-SPECIFIC-PREFERENCE。"])
        for forbidden in ("OLD-SCOPE-HIDDEN", "GLOBAL-SCOPE-HIDDEN", "DEMO-PRIVATE-MARKER", "fragment only"):
            self.assertNotIn(forbidden, response.raw)

        # A project installation with no rows in its bound scope is an empty
        # manifest, never a fallback to global rows in the same database.
        no_demo = self.root / "no-demo.db"
        self.backend_for(no_demo)
        self.install(
            scope="Demo",
            db_path=no_demo,
            private_name="no-demo-private",
            anchor_name="no-demo-anchor",
        )
        self.seed_doc("global-only", "preference", "global", "回复语言", "GLOBAL-ONLY。")
        self.seed_doc("old-only", "preference", "Demo-old", "回复语言", "OLD-ONLY。")
        scan = self.source.scan("Demo")
        self.assertTrue(scan.complete)
        self.assertEqual(scan.documents, ())
        _device2, token2 = self.register_device("项目电脑2")
        request_empty = self.create_grant_request(token2)
        with self.assertRaises(GrantFailure) as empty:
            self.grants.owner_preview(self.owner, request_empty["request_id"])
        self.assertEqual((empty.exception.status, empty.exception.code), (409, "empty_manifest"))

    def test_stale_preview_is_rejected_and_fresh_approval_uses_current_database(self):
        self.seed_doc("doc-lang", "preference", "global", "回复语言", "旧版偏好。")
        self.seed_doc("doc-style", "preference", "global", "评审结构", "独立不变项。")
        _device, token = self.register_device("公司电脑")
        request = self.create_grant_request(token)
        preview = self.grants.owner_preview(self.owner, request["request_id"])
        old_ids = [entry.item_id for entry in preview.available_items]
        preview_before = self.grants.owner_preview(self.owner, request["request_id"], item_ids=old_ids)

        title, content = self.build_markdown("preference", "global", "回复语言", "新版偏好。")
        self.update_doc("doc-lang", title, content)

        with self.assertRaises(GrantFailure) as stale:
            self.grants.owner_decide(
                self.owner,
                request["request_id"],
                "approve",
                item_ids=old_ids,
                manifest_version=preview_before.manifest_version,
                preview_version=preview_before.preview_version,
                duration_hours=24,
                expected_epoch=preview_before.epoch,
            )
        self.assertEqual((stale.exception.status, stale.exception.code), (409, "preview_stale"))
        self.assertEqual(self.store.read().grants, {})
        self.assertEqual(self.store.read().requests[request["request_id"]]["status"], "pending")

        fresh = self.grants.owner_preview(self.owner, request["request_id"])
        self.assertIn("新版偏好。", [entry.text for entry in fresh.available_items])
        self.assertNotEqual(fresh.manifest_version, preview_before.manifest_version)
        fresh_ids = [entry.item_id for entry in fresh.available_items]
        fresh_selected = self.grants.owner_preview(self.owner, request["request_id"], item_ids=fresh_ids)
        self.assertEqual(self.grants.owner_decide(
            self.owner,
            request["request_id"],
            "approve",
            item_ids=fresh_ids,
            manifest_version=fresh_selected.manifest_version,
            preview_version=fresh_selected.preview_version,
            duration_hours=24,
            expected_epoch=fresh_selected.epoch,
        ).status, "approved")
        issued = self.grants.exchange_grant(request["request_id"], request["claim_code"], token).body
        result = self.mcp_call(self.make_runtime(), issued["app_token"]).data["result"]["structuredContent"]
        self.assertEqual(result["status"], "ready")
        self.assertEqual(set(item["text"] for item in result["items"]), {"新版偏好。", "独立不变项。"})
        self.assertNotIn("旧版偏好。", json.dumps(result, ensure_ascii=False))


class ConcurrencyAndReadOnlyEnvelopeTests(SQLiteTestBase):
    def test_concurrent_writer_does_not_change_an_open_snapshot_and_next_scan_sees_it(self):
        self.seed_doc("d1", "preference", "global", "语言", "SNAPSHOT-OLD-VALUE。")
        self.seed_doc("d2", "preference", "global", "结构", "稳定项。")
        old_revision = self.raw_revision("d1")
        loaded = threading.Event()
        proceed = threading.Event()

        class PausingSource(SQLiteMemorySource):
            def _load_rows(self, conn, legacy, scope, deadline):
                rows = super()._load_rows(conn, legacy, scope, deadline)
                loaded.set()
                if not proceed.wait(5):
                    raise AssertionError("paused reader timed out")
                return rows

        paused = PausingSource(self.store, self.db_path, scope="global", deadline_seconds=5.0)
        holder = {}

        def read_worker():
            try:
                holder["scan"] = paused.scan("global")
            except BaseException as error:  # pragma: no cover - surfaced below
                holder["error"] = error

        thread = threading.Thread(target=read_worker)
        thread.start()
        self.assertTrue(loaded.wait(5))
        new_title, new_content = self.build_markdown(
            "preference", "global", "语言", "SNAPSHOT-NEW-VALUE。"
        )
        with closing(sqlite3.connect(str(self.db_path), timeout=2)) as writer:
            writer.execute("UPDATE docs SET content=? WHERE id='d1'", (new_content,))
            writer.commit()
        proceed.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertNotIn("error", holder, holder.get("error"))
        first_scan = holder["scan"]
        self.assertTrue(first_scan.complete)
        first_d1 = {doc.doc_id: doc for doc in first_scan.documents}["d1"]
        self.assertIn("SNAPSHOT-OLD-VALUE。", first_d1.body)
        self.assertEqual(first_d1.revision, old_revision)

        second_scan = self.source.scan("global")
        second_d1 = {doc.doc_id: doc for doc in second_scan.documents}["d1"]
        self.assertIn("SNAPSHOT-NEW-VALUE。", second_d1.body)
        self.assertNotEqual(second_d1.revision, old_revision)

        # The scan closed its connection and released its transaction.
        with closing(sqlite3.connect(str(self.db_path), timeout=2)) as writer:
            writer.execute("UPDATE docs SET title=title WHERE id='d2'")
            writer.commit()

    def test_scan_uses_one_readonly_connection_which_is_closed_before_return(self):
        self.seed_doc("d1", "preference", "global", "语言", "只读连接测试。")
        created = []
        real_connect = sqlite3.connect

        def recording_connect(*args, **kwargs):
            conn = real_connect(*args, **kwargs)
            created.append((conn, args, kwargs))
            return conn

        with mock.patch.object(sqlite3, "connect", side_effect=recording_connect):
            scan = self.source.scan("global")
        self.assertTrue(scan.complete)
        self.assertEqual(len(created), 1)
        conn, args, kwargs = created[0]
        self.assertTrue(kwargs.get("uri"))
        self.assertIn("mode=ro", args[0])
        self.assertEqual(kwargs.get("isolation_level"), None)
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")

    def test_inflight_revocation_discards_sqlite_result_before_response(self):
        self.seed_doc("d1", "preference", "global", "语言", "INFLIGHT-LIVE-CONTENT。")
        _device, token = self.register_device("公司电脑")
        request, preview = self.all_available(token)
        item_id = preview.available_items[0].item_id
        _request, _preview, _approved, issued = self.issue_selected(token, [item_id])
        runtime = self.make_runtime()

        loaded = threading.Event()
        proceed = threading.Event()

        class SlowSource(SQLiteMemorySource):
            def _load_rows(self, conn, legacy, scope, deadline):
                rows = super()._load_rows(conn, legacy, scope, deadline)
                loaded.set()
                if not proceed.wait(10):
                    raise AssertionError("slow reader timed out")
                return rows

        slow = SlowSource(self.store, self.db_path, scope="global", deadline_seconds=10.0)
        self.bootstrap.provider.source = slow
        holder = {}

        def call_worker():
            holder["response"] = self.mcp_call(runtime, issued["app_token"])

        thread = threading.Thread(target=call_worker)
        thread.start()
        self.assertTrue(loaded.wait(5))
        self.owner_service.revoke(
            self.owner,
            "grant",
            issued["grant_id"],
            epoch=self.store.read().epoch,
            request_id="op-sqlite-inflight-revoke-001",
        )
        proceed.set()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        response = holder["response"]
        self.assertEqual(response.status, 401)
        self.assertEqual(response.data, {"error": "unauthorized"})
        self.assertNotIn("INFLIGHT-LIVE-CONTENT", response.raw)
        self.assertNotIn("structuredContent", response.raw)
        self.assertNotIn("INFLIGHT-LIVE-CONTENT", self.stored_text())


class RuntimeLifecycleTests(SQLiteTestBase):
    def test_unselected_profile_change_fragment_archive_and_delete_pause_affected_items(self):
        filler = "旧画像未选内容" * 250
        selected = "回答时优先使用短句。"
        tail = "PRIVATE-L0-TAIL。"
        original_body = filler + "\n" + selected + "\n" + tail
        self.seed_doc("doc-profile", "profile", "global", "个人核心画像", original_body)
        self.seed_doc("doc-independent", "preference", "global", "独立偏好", "独立项始终有效。")
        original_profile = self.get_doc("doc-profile")
        original_ind = self.get_doc("doc-independent")

        _device, token = self.register_device("公司电脑")
        request, preview = self.all_available(token)
        by_text = {entry.text: entry.item_id for entry in preview.available_items}
        selected_id = by_text[selected]
        ind_id = preview.available_items[[e.text for e in preview.available_items].index("独立项始终有效。")].item_id
        _request, _preview, _approved, issued = self.issue_selected(token, [selected_id, ind_id])
        runtime = self.make_runtime()

        initial = self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]
        self.assertEqual(initial["status"], "ready")
        self.assertEqual(set(item["text"] for item in initial["items"]), {selected, "独立项始终有效。"})

        # Change only an unselected profile segment: its revision changes, so
        # the approved sentence pauses while the independent preference stays.
        changed_body = filler + "修改" + "\n" + selected + "\n" + tail
        title, content = self.build_markdown("profile", "global", "个人核心画像", changed_body)
        self.update_doc("doc-profile", title, content)
        response = self.mcp_call(runtime, issued["app_token"])
        partial = response.data["result"]["structuredContent"]
        self.assertEqual(partial["status"], "partial")
        self.assertEqual([item["text"] for item in partial["items"]], ["独立项始终有效。"])
        self.assertEqual(partial["coverage"], {"complete": False, "reasons": ["review_required"]})
        for forbidden in (selected, "旧画像未选内容", "PRIVATE-L0-TAIL"):
            self.assertNotIn(forbidden, response.raw)

        self.update_doc("doc-profile", original_profile["title"], original_profile["content"])
        recovered = self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]
        self.assertEqual(recovered["status"], "ready")

        # Index/fragment-only content is excluded; neither old nor fragment
        # content is returned, while the independent item remains readable.
        self.update_doc("doc-independent", original_ind["title"], "INDEX-ONLY-FRAGMENT-NO-HEADER")
        fragment = self.mcp_call(runtime, issued["app_token"])
        fragment_result = fragment.data["result"]["structuredContent"]
        self.assertEqual(fragment_result["status"], "partial")
        self.assertEqual([item["text"] for item in fragment_result["items"]], [selected])
        self.assertEqual(fragment_result["coverage"]["reasons"], ["review_required"])
        for forbidden in ("INDEX-ONLY-FRAGMENT", "独立项始终有效。"):
            self.assertNotIn(forbidden, fragment.raw)

        self.update_doc("doc-independent", original_ind["title"], original_ind["content"])
        self.assertEqual(self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]["status"], "ready")

        # Moving the independent memory to memory_archive removes it from
        # active candidates without changing the archive row.
        self.assertEqual(self.archive_doc("doc-independent")["status"], "archived")
        archived = self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]
        self.assertEqual(archived["status"], "partial")
        self.assertEqual([item["text"] for item in archived["items"]], [selected])
        self.assertEqual(archived["coverage"]["reasons"], ["review_required"])

        # Permanent deletion removes the last approved item.
        self.assertEqual(self.delete_doc("doc-profile"), 200)
        deleted = self.mcp_call(runtime, issued["app_token"])
        empty_partial = deleted.data["result"]["structuredContent"]
        self.assertEqual(empty_partial["status"], "partial")
        self.assertEqual(empty_partial["items"], [])
        self.assertEqual(empty_partial["coverage"], {"complete": False, "reasons": ["review_required"]})
        self.assertNotIn(selected, deleted.raw)

    def test_branch_and_cycle_pause_only_affected_document_and_recover_when_resolved(self):
        self.seed_doc("doc-a", "preference", "global", "规则", "旧规则。")
        self.seed_doc("doc-b", "preference", "global", "规则", "新规则。", predecessor="doc-a")
        self.seed_doc("doc-d", "preference", "global", "独立", "独立规则。")
        original_a = self.get_doc("doc-a")

        _device, token = self.register_device("公司电脑")
        request, preview = self.all_available(token)
        texts = [entry.text for entry in preview.available_items]
        self.assertEqual(set(texts), {"新规则。", "独立规则。"})
        by_text = {entry.text: entry.item_id for entry in preview.available_items}
        _request, _preview, _approved, issued = self.issue_selected(token, [by_text["新规则。"], by_text["独立规则。"]])
        runtime = self.make_runtime()
        initial = self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]
        self.assertEqual(initial["status"], "ready")
        self.assertEqual(set(item["text"] for item in initial["items"]), {"新规则。", "独立规则。"})

        # A second successor branches the chain: B and C are unverifiable;
        # untouched D remains readable from the same grant.
        self.seed_doc("doc-c", "preference", "global", "规则", "分支规则。", predecessor="doc-a")
        branch = self.mcp_call(runtime, issued["app_token"])
        branch_result = branch.data["result"]["structuredContent"]
        self.assertEqual(branch_result["status"], "partial")
        self.assertEqual([item["text"] for item in branch_result["items"]], ["独立规则。"])
        self.assertEqual(branch_result["coverage"]["reasons"], ["verification_incomplete"])
        for forbidden in ("新规则。", "分支规则。", "旧规则。"):
            self.assertNotIn(forbidden, branch.raw)

        self.delete_doc("doc-c")
        self.assertEqual(self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]["status"], "ready")

        # Add A -> B back-link so A and B form a cycle.
        title, content = self.build_markdown("preference", "global", "规则", "旧规则。", predecessor="doc-b")
        self.update_doc("doc-a", title, content)
        cycle = self.mcp_call(runtime, issued["app_token"])
        cycle_result = cycle.data["result"]["structuredContent"]
        self.assertEqual(cycle_result["status"], "partial")
        self.assertEqual([item["text"] for item in cycle_result["items"]], ["独立规则。"])
        self.assertEqual(cycle_result["coverage"]["reasons"], ["verification_incomplete"])
        self.assertNotIn("新规则。", cycle.raw)

        self.update_doc("doc-a", original_a["title"], original_a["content"])
        self.assertEqual(self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]["status"], "ready")

    def test_same_key_conflict_pauses_all_and_resolves_for_a_fresh_grant(self):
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
        by_text = {entry.text: entry.item_id for entry in preview.available_items}
        ids = [by_text["优先中文。"], by_text["Always English."], by_text["独立规则。"]]
        _request, _preview, _approved, issued = self.issue_selected(token, ids)
        runtime = self.make_runtime()
        conflict = self.mcp_call(runtime, issued["app_token"])
        result = conflict.data["result"]["structuredContent"]
        self.assertEqual(result["status"], "partial")
        self.assertEqual([item["text"] for item in result["items"]], ["独立规则。"])
        self.assertEqual(result["coverage"]["reasons"], ["review_required"])
        for forbidden in ("优先中文。", "Always English."):
            self.assertNotIn(forbidden, conflict.raw)

        # Once both current documents carry the same controlled key and the
        # exact same text, a new approval reads once with full coverage.
        title, content = self.build_markdown(
            "preference", "global", "语言B", "优先中文。", extras={"Key": "reply.language"}
        )
        self.update_doc("doc-b", title, content)
        request2, preview2 = self.all_available(token, app_instance_id="inst-b", app_label="Claude Code")
        ids2 = [entry.item_id for entry in preview2.available_items]
        selected_preview = self.grants.owner_preview(self.owner, request2["request_id"], item_ids=ids2)
        self.grants.owner_decide(
            self.owner,
            request2["request_id"],
            "approve",
            item_ids=ids2,
            manifest_version=selected_preview.manifest_version,
            preview_version=selected_preview.preview_version,
            duration_hours=24,
            expected_epoch=selected_preview.epoch,
        )
        issued2 = self.grants.exchange_grant(request2["request_id"], request2["claim_code"], token).body
        resolved = self.mcp_call(runtime, issued2["app_token"]).data["result"]["structuredContent"]
        self.assertEqual(resolved["status"], "ready")
        self.assertEqual(resolved["coverage"], {"complete": True, "reasons": []})
        self.assertEqual(set(item["text"] for item in resolved["items"]), {"优先中文。", "独立规则。"})
        self.assertEqual(len(resolved["items"]), 2)

    def test_unicode_negation_and_budget_drop_long_item_without_truncation(self):
        unicode_text = "😀e\u0301 \"引号\" \\ 反斜杠，必须完整保留。"
        negation = "不要用英文，除非用户明确要求。"
        too_long = "长" * 201
        self.seed_doc("doc-unicode", "preference", "global", "表情", unicode_text)
        self.seed_doc("doc-negation", "preference", "global", "否定", negation)
        self.seed_doc("doc-long", "preference", "global", "超长", too_long)
        _device, token = self.register_device("公司电脑")
        request, preview = self.all_available(token)
        ids = [entry.item_id for entry in preview.available_items]
        _request, _preview, _approved, issued = self.issue_selected(token, ids)
        response = self.mcp_call(self.make_runtime(), issued["app_token"])
        result = response.data["result"]["structuredContent"]
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["coverage"], {"complete": False, "reasons": ["budget"]})
        self.assertEqual(set(item["text"] for item in result["items"]), {unicode_text, negation})
        self.assertEqual(len(result["items"]), 2)
        for item in result["items"]:
            self.assertLessEqual(len(item["text"]), 200)
        self.assertNotIn("长长长", response.raw)
        self.assertNotIn("长" * 10, json.dumps(result, ensure_ascii=False))

    def test_max_chars_priority_order_skips_middle_item_and_keeps_shorter_fallback(self):
        high = "高" * 190
        middle = "中" * 190
        low = "低" * 50
        self.seed_doc("doc-high", "preference", "global", "高优先", high, extras={"Priority": "30"})
        self.seed_doc("doc-middle", "preference", "global", "中优先", middle, extras={"Priority": "20"})
        self.seed_doc("doc-low", "preference", "global", "低优先", low, extras={"Priority": "10"})
        _device, token = self.register_device("公司电脑")
        request, preview = self.all_available(token)
        by_text = {entry.text: entry.item_id for entry in preview.available_items}
        self.assertEqual(set(by_text), {high, middle, low})
        ids = [by_text[high], by_text[middle], by_text[low]]
        _request, _preview, _approved, issued = self.issue_selected(token, ids)
        runtime = self.make_runtime()
        result = self.mcp_call(runtime, issued["app_token"], {"max_chars": 256}).data["result"]["structuredContent"]
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["coverage"], {"complete": False, "reasons": ["budget"]})
        self.assertEqual([item["text"] for item in result["items"]], [high, low])
        self.assertEqual(sum(len(item["text"]) for item in result["items"]), 240)
        self.assertNotIn(middle, json.dumps(result, ensure_ascii=False))

        for invalid in (10, 255, 1201, True, "256"):
            bad = self.mcp_call(runtime, issued["app_token"], {"max_chars": invalid})
            self.assertEqual(bad.status, 200)
            self.assertEqual(bad.data["error"]["code"], -32602)


class OutageAndReplacementTests(SQLiteTestBase):
    @contextmanager
    def _change_during_identity_resolution(self):
        replacement = self.root / "resolution-replacement.db"
        parked = self.root / "resolution-original.db"
        self.backend_for(replacement)
        self.seed_doc(
            "different",
            "preference",
            "global",
            "fixture",
            "OTHER-ONLY。",
            path=replacement,
        )
        read_generation = sqlite_source_module._sqlite_generation_from_file
        self.assertNotEqual(
            read_generation(self.db_path),
            read_generation(replacement),
        )
        os.replace(self.db_path, parked)
        os.replace(replacement, self.db_path)
        reads = []

        def restore_after_first_read(path):
            generation = read_generation(path)
            if not reads:
                os.replace(parked, self.db_path)
            reads.append(generation)
            return generation

        with mock.patch.object(
            sqlite_source_module,
            "_sqlite_generation_from_file",
            restore_after_first_read,
        ):
            yield
        self.assertTrue(reads)
        self.assertTrue(self.db_path.exists())

    def _issue_baseline_grant(self):
        self.seed_doc("doc-p1", "preference", "global", "回复语言", "OUTAGE-P1-内容。")
        self.seed_doc("doc-p2", "preference", "global", "评审结构", "OUTAGE-P2-内容。")
        _device, token = self.register_device("公司电脑")
        request, preview = self.all_available(token)
        ids = [entry.item_id for entry in preview.available_items]
        self.grants.owner_decide(
            self.owner,
            request["request_id"],
            "approve",
            item_ids=ids,
            manifest_version=preview.manifest_version,
            preview_version=preview.preview_version,
            duration_hours=24,
            expected_epoch=preview.epoch,
        )
        issued = self.grants.exchange_grant(request["request_id"], request["claim_code"], token).body
        runtime = self.make_runtime()
        initial = self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]
        self.assertEqual(initial["status"], "ready")
        self.assertEqual(set(item["text"] for item in initial["items"]), {"OUTAGE-P1-内容。", "OUTAGE-P2-内容。"})
        return token, issued, runtime, ids

    def test_moved_database_returns_unavailable_without_creating_file_and_recovers(self):
        token, issued, runtime, ids = self._issue_baseline_grant()
        pending = self.create_grant_request(token, "inst-pending", "Claude Code")
        pending_preview = self.grants.owner_preview(self.owner, pending["request_id"], item_ids=ids)
        before_grants = set(self.store.read().grants)

        moved = self.root / "moved-away.db"
        os.replace(self.db_path, moved)
        try:
            self.assertFalse(self.db_path.exists())
            unavailable = self.mcp_call(runtime, issued["app_token"])
            self.assertEqual(unavailable.status, 200)
            result = unavailable.data["result"]["structuredContent"]
            self.assertEqual(result["status"], "unavailable")
            self.assertIsNone(result["context_revision"])
            self.assertEqual(result["items"], [])
            self.assertEqual(result["coverage"], {"complete": False, "reasons": ["verification_incomplete"]})
            self.assertNotIn("OUTAGE-P1-内容", unavailable.raw)
            self.assertNotIn("OUTAGE-P2-内容", unavailable.raw)
            self.assertNotIn(str(self.db_path), unavailable.raw)
            self.assertFalse(self.db_path.exists())

            # Grant creation, preview and approval all fail closed with safe
            # target-unavailable errors while no database file exists.
            with self.assertRaises(GrantFailure) as create_failure:
                self.create_grant_request(token, "inst-new", "NewApp")
            self.assertEqual((create_failure.exception.status, create_failure.exception.code), (503, "target_unavailable"))
            with self.assertRaises(GrantFailure) as preview_failure:
                self.grants.owner_preview(self.owner, pending["request_id"])
            self.assertEqual((preview_failure.exception.status, preview_failure.exception.code), (503, "target_unavailable"))
            with self.assertRaises(GrantFailure) as approve_failure:
                self.grants.owner_decide(
                    self.owner,
                    pending["request_id"],
                    "approve",
                    item_ids=ids,
                    manifest_version=pending_preview.manifest_version,
                    preview_version=pending_preview.preview_version,
                    duration_hours=24,
                    expected_epoch=pending_preview.epoch,
                )
            self.assertEqual((approve_failure.exception.status, approve_failure.exception.code), (503, "target_unavailable"))
            self.assertEqual(set(self.store.read().grants), before_grants)
            self.assertEqual(self.store.read().requests[pending["request_id"]]["status"], "pending")
            self.assertFalse(self.db_path.exists())
        finally:
            os.replace(moved, self.db_path)

        # Once the same physical file returns, the existing grant and the same
        # pending approval both resume without re-pairing.
        recovered = self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]
        self.assertEqual(recovered["status"], "ready")
        approved = self.grants.owner_decide(
            self.owner,
            pending["request_id"],
            "approve",
            item_ids=ids,
            manifest_version=pending_preview.manifest_version,
            preview_version=pending_preview.preview_version,
            duration_hours=24,
            expected_epoch=pending_preview.epoch,
        )
        self.assertEqual(approved.status, "approved")

    def test_in_place_backup_restore_changes_generation_and_revokes_old_credentials(self):
        token, issued, runtime, ids = self._issue_baseline_grant()
        pending = self.create_grant_request(token, "inst-inplace-pending", "Claude Code")
        pending_preview = self.grants.owner_preview(
            self.owner,
            pending["request_id"],
            item_ids=ids,
        )
        before_identity = sqlite_target_identity(self.db_path, "global")
        before_inode = self.db_path.stat().st_ino

        replacement = self.root / "in-place-replacement.db"
        self.backend_for(replacement)
        self.seed_doc(
            "doc-replacement",
            "preference",
            "global",
            "替换库",
            "IN-PLACE-REPLACEMENT。",
            path=replacement,
        )
        with closing(sqlite3.connect(replacement)) as source_db, closing(
            sqlite3.connect(self.db_path)
        ) as target_db:
            source_db.backup(target_db)
            self.assertFalse(target_db.in_transaction)
            self.assertEqual(self.db_path.stat().st_ino, before_inode)

            # The committed generation is visible in WAL while the destination
            # connection remains open.  Old credentials, pending approvals and
            # trusted trial reads must all stop without waiting for close().
            after_identity = sqlite_target_identity(self.db_path, "global")
            self.assertNotEqual(after_identity.physical_id, before_identity.physical_id)
            with self.assertRaises(TargetReplaced):
                self.store.read_verified()
            rejected = self.mcp_call(runtime, issued["app_token"])
            self.assertEqual(rejected.status, 401)
            self.assertEqual(rejected.data, {"error": "unauthorized"})
            self.assertNotIn("IN-PLACE-REPLACEMENT", rejected.raw)
            self.assertNotIn("OUTAGE-P1", rejected.raw)
            with self.assertRaises(GrantFailure) as approval_failure:
                self.grants.owner_decide(
                    self.owner,
                    pending["request_id"],
                    "approve",
                    item_ids=ids,
                    manifest_version=pending_preview.manifest_version,
                    preview_version=pending_preview.preview_version,
                    duration_hours=24,
                    expected_epoch=pending_preview.epoch,
                )
            self.assertEqual(approval_failure.exception.status, 409)
            with self.assertRaises(GrantFailure) as trial_failure:
                self.owner_service.trial_grant(self.owner, issued["grant_id"])
            self.assertIn(trial_failure.exception.status, (409, 503))

        # Closing the writer does not repair or revive the old binding.
        with self.assertRaises(TargetReplaced):
            self.store.read_verified()
        self.assertEqual(self.mcp_call(runtime, issued["app_token"]).status, 401)

        # A trusted owner rebind accepts only newly authorized replacement
        # content; the revoked grant and pending approval stay invalid.
        self.store.rebind_target(self.store.read().epoch)
        self.assertEqual(self.store.read().requests, {})
        self.assertEqual(self.store.read().grants, {})
        new_request, new_preview = self.all_available(token)
        new_ids = [entry.item_id for entry in new_preview.available_items]
        self.assertEqual(
            {entry.text for entry in new_preview.available_items},
            {"IN-PLACE-REPLACEMENT。"},
        )
        selected = self.grants.owner_preview(self.owner, new_request["request_id"], item_ids=new_ids)
        self.grants.owner_decide(
            self.owner,
            new_request["request_id"],
            "approve",
            item_ids=new_ids,
            manifest_version=selected.manifest_version,
            preview_version=selected.preview_version,
            duration_hours=24,
            expected_epoch=selected.epoch,
        )
        fresh = self.grants.exchange_grant(
            new_request["request_id"], new_request["claim_code"], token
        ).body
        ready = self.mcp_call(runtime, fresh["app_token"])
        self.assertEqual(ready.status, 200)
        self.assertEqual(ready.data["result"]["structuredContent"]["status"], "ready")
        self.assertIn("IN-PLACE-REPLACEMENT", ready.raw)
        self.assertNotIn("OUTAGE-P1", ready.raw)

    def test_same_path_replacement_fails_closed_and_requires_owner_rebind(self):
        token, issued, runtime, ids = self._issue_baseline_grant()
        pending = self.create_grant_request(token, "inst-pending", "Claude Code")
        pending_preview = self.grants.owner_preview(self.owner, pending["request_id"], item_ids=ids)

        replacement = self.root / "replacement.db"
        self.backend_for(replacement)
        self.seed_doc(
            "doc-new-lang", "preference", "global", "回复语言", "REPLACED-NEW-PREFERENCE。",
            path=replacement,
        )
        self.seed_doc(
            "doc-new-style", "preference", "global", "评审结构", "REPLACED-NEW-STYLE。",
            path=replacement,
        )
        os.replace(replacement, self.db_path)
        with self.assertRaises(TargetReplaced):
            self.store.read_verified()

        # Old app token is rejected, and neither old nor replacement content leaks.
        rejected = self.mcp_call(runtime, issued["app_token"])
        self.assertEqual(rejected.status, 401)
        self.assertEqual(rejected.data, {"error": "unauthorized"})
        for forbidden in ("OUTAGE-P1-内容", "OUTAGE-P2-内容", "REPLACED-NEW-PREFERENCE"):
            self.assertNotIn(forbidden, rejected.raw)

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
                item_ids=ids,
                manifest_version=pending_preview.manifest_version,
                preview_version=pending_preview.preview_version,
                duration_hours=24,
                expected_epoch=pending_preview.epoch,
            )
        self.assertEqual((approve_failure.exception.status, approve_failure.exception.code), (409, "target_mismatch"))
        self.assertEqual(self.store.read().requests[pending["request_id"]]["status"], "pending")

        # Owner can still revoke while the target is unavailable/replaced.
        revoked = self.owner_service.revoke(
            self.owner,
            "grant",
            issued["grant_id"],
            epoch=self.store.read().epoch,
            request_id="op-replace-revoke-001",
        )
        self.assertEqual(revoked["invalidated_grant_count"], 1)

        # Explicit owner rebind rotates the target ID/binding version, clears
        # grants/requests and accepts only newly verified replacement content.
        old_binding = self.store.read().target
        new_binding = self.store.rebind_target(self.store.read().epoch)
        self.assertNotEqual(new_binding.target_id, old_binding.target_id)
        self.assertEqual(new_binding.binding_version, old_binding.binding_version + 1)
        self.assertEqual(self.store.read().grants, {})
        self.assertEqual(self.store.read().requests, {})
        after_rebind = self.mcp_call(runtime, issued["app_token"])
        self.assertEqual(after_rebind.status, 401)
        self.assertNotIn("REPLACED-NEW-PREFERENCE", after_rebind.raw)

        new_request, new_preview = self.all_available(token)
        replacement_texts = {entry.text for entry in new_preview.available_items}
        self.assertEqual(replacement_texts, {"REPLACED-NEW-PREFERENCE。", "REPLACED-NEW-STYLE。"})
        new_ids = [entry.item_id for entry in new_preview.available_items]
        selected_preview = self.grants.owner_preview(self.owner, new_request["request_id"], item_ids=new_ids)
        self.grants.owner_decide(
            self.owner,
            new_request["request_id"],
            "approve",
            item_ids=new_ids,
            manifest_version=selected_preview.manifest_version,
            preview_version=selected_preview.preview_version,
            duration_hours=24,
            expected_epoch=selected_preview.epoch,
        )
        new_issued = self.grants.exchange_grant(new_request["request_id"], new_request["claim_code"], token).body
        fresh_result = self.mcp_call(runtime, new_issued["app_token"])
        fresh = fresh_result.data["result"]["structuredContent"]
        self.assertEqual(fresh["status"], "ready")
        self.assertEqual(set(item["text"] for item in fresh["items"]), replacement_texts)
        for forbidden in ("OUTAGE-P1-内容", "OUTAGE-P2-内容"):
            self.assertNotIn(forbidden, fresh_result.raw)

    def test_observed_replacement_stays_invalid_after_reopen_and_original_restore(self):
        token, issued, runtime, ids = self._issue_baseline_grant()
        pending = self.create_grant_request(token, "inst-durable-pending", "Claude Code")
        pending_preview = self.grants.owner_preview(
            self.owner,
            pending["request_id"],
            item_ids=ids,
        )
        original_backup = self.root / "original-generation.db"
        replacement = self.root / "independent-generation.db"
        with closing(sqlite3.connect(str(self.db_path))) as source, closing(
            sqlite3.connect(str(original_backup))
        ) as target:
            source.backup(target)
        self.backend_for(replacement)
        self.seed_doc(
            "doc-replacement",
            "preference",
            "global",
            "独立替换库",
            "INDEPENDENT-REPLACEMENT。",
            path=replacement,
        )
        with closing(sqlite3.connect(str(replacement))) as source, closing(
            sqlite3.connect(str(self.db_path))
        ) as target:
            source.backup(target)

        self.assertEqual(self.mcp_call(runtime, issued["app_token"]).status, 401)
        self.assertTrue(self.store.read().target_invalidated)

        reopened = StateStore(
            self.private,
            anchor_dir=self.anchor,
            clock=self.clock,
            target_provider=self.target_provider,
        )
        self.assertTrue(reopened.read().target_invalidated)
        with closing(sqlite3.connect(str(original_backup))) as source, closing(
            sqlite3.connect(str(self.db_path))
        ) as target:
            source.backup(target)
        with self.assertRaises(TargetReplaced):
            reopened.read_verified()
        self.assertEqual(self.mcp_call(runtime, issued["app_token"]).status, 401)
        with self.assertRaises(GrantFailure) as preview:
            self.grants.owner_preview(self.owner, pending["request_id"], item_ids=ids)
        self.assertEqual((preview.exception.status, preview.exception.code), (409, "target_mismatch"))
        with self.assertRaises(GrantFailure) as approval:
            self.grants.owner_decide(
                self.owner,
                pending["request_id"],
                "approve",
                item_ids=ids,
                manifest_version=pending_preview.manifest_version,
                preview_version=pending_preview.preview_version,
                duration_hours=24,
                expected_epoch=pending_preview.epoch,
            )
        self.assertEqual((approval.exception.status, approval.exception.code), (409, "target_mismatch"))

    def test_observed_deletion_restore_requires_controlled_rebind(self):
        token, issued, runtime, _ids = self._issue_baseline_grant()
        backup = self.root / "before-deletion.db"
        with closing(sqlite3.connect(str(self.db_path))) as source, closing(
            sqlite3.connect(str(backup))
        ) as target:
            source.backup(target)

        self.assertEqual(self.delete_doc("doc-p1"), 200)
        partial = self.mcp_call(runtime, issued["app_token"]).data["result"]["structuredContent"]
        self.assertEqual(partial["status"], "partial")
        self.assertNotIn("OUTAGE-P1-内容", json.dumps(partial, ensure_ascii=False))

        with closing(sqlite3.connect(str(backup))) as source, closing(
            sqlite3.connect(str(self.db_path))
        ) as target:
            source.backup(target)
        restored = self.mcp_call(runtime, issued["app_token"])
        self.assertEqual(restored.status, 401)
        self.assertNotIn("OUTAGE-P1-内容", restored.raw)
        self.assertTrue(self.store.read().target_invalidated)

        old_binding = self.store.read().target
        rebound = self.store.rebind_target(self.store.read().epoch)
        self.assertNotEqual(rebound.target_id, old_binding.target_id)
        self.assertFalse(self.store.read().target_invalidated)
        self.assertEqual(self.mcp_call(runtime, issued["app_token"]).status, 401)
        self.assertEqual(self.store.read().grants, {})

        request, preview = self.all_available(
            token,
            app_instance_id="inst-after-rebind",
            app_label="Claude Code",
        )
        self.assertEqual(
            {entry.text for entry in preview.available_items},
            {"OUTAGE-P1-内容。", "OUTAGE-P2-内容。"},
        )
        self.assertEqual(self.store.read().requests[request["request_id"]]["status"], "pending")

    def test_first_replacement_observed_by_approval_is_persisted(self):
        token, issued, runtime, ids = self._issue_baseline_grant()
        pending = self.create_grant_request(token, "inst-approval-observes", "Claude Code")
        pending_preview = self.grants.owner_preview(
            self.owner,
            pending["request_id"],
            item_ids=ids,
        )
        original_backup = self.root / "approval-original.db"
        replacement = self.root / "approval-replacement.db"
        with closing(sqlite3.connect(str(self.db_path))) as source, closing(
            sqlite3.connect(str(original_backup))
        ) as target:
            source.backup(target)
        self.backend_for(replacement)
        self.seed_doc(
            "doc-replacement",
            "preference",
            "global",
            "替换库",
            "APPROVAL-REPLACEMENT。",
            path=replacement,
        )
        with closing(sqlite3.connect(str(replacement))) as source, closing(
            sqlite3.connect(str(self.db_path))
        ) as target:
            source.backup(target)

        with self.assertRaises(GrantFailure) as approval:
            self.grants.owner_decide(
                self.owner,
                pending["request_id"],
                "approve",
                item_ids=ids,
                manifest_version=pending_preview.manifest_version,
                preview_version=pending_preview.preview_version,
                duration_hours=24,
                expected_epoch=pending_preview.epoch,
            )
        self.assertEqual((approval.exception.status, approval.exception.code), (409, "target_mismatch"))
        self.assertTrue(self.store.read().target_invalidated)

        with closing(sqlite3.connect(str(original_backup))) as source, closing(
            sqlite3.connect(str(self.db_path))
        ) as target:
            source.backup(target)
        self.assertEqual(self.mcp_call(runtime, issued["app_token"]).status, 401)
        with self.assertRaises(GrantFailure) as retried:
            self.grants.owner_decide(
                self.owner,
                pending["request_id"],
                "approve",
                item_ids=ids,
                manifest_version=pending_preview.manifest_version,
                preview_version=pending_preview.preview_version,
                duration_hours=24,
                expected_epoch=pending_preview.epoch,
            )
        self.assertEqual((retried.exception.status, retried.exception.code), (409, "target_mismatch"))

    def test_concurrent_observation_retry_never_returns_restored_backup(self):
        _, issued, runtime, _ = self._issue_baseline_grant()
        saved = self.root / "concurrent-saved.db"
        backup_sqlite(self.db_path, saved)
        self.delete_doc("doc-p1")
        original = self.source._scan_snapshot
        observed_versions = []

        def interleave(snapshot, scope, deadline):
            if not observed_versions:
                observed_versions.append(snapshot.target_observation_revision)
                peer = SQLiteMemorySource(self.store, self.db_path)
                with ThreadPoolExecutor(max_workers=1) as worker:
                    self.assertTrue(worker.submit(peer.scan, scope).result(timeout=4).complete)
                observed_versions.append(self.store.read().target_observation_revision)
                backup_sqlite(saved, self.db_path)
            return original(snapshot, scope, deadline)

        with mock.patch.object(self.source, "_scan_snapshot", interleave):
            response = self.mcp_call(runtime, issued["app_token"])
        self.assertGreater(observed_versions[1], observed_versions[0])
        self.assertEqual(response.status, 401)
        self.assertNotIn("OUTAGE-P1", response.raw)

    def test_concurrent_deletion_is_retried_and_tombstoned(self):
        _, issued, runtime, _ = self._issue_baseline_grant()
        self.seed_doc("extra", "preference", "global", "fixture", "EXTRA。")
        saved = self.root / "concurrent-delete.db"
        backup_sqlite(self.db_path, saved)
        original = self.source._scan_snapshot
        observed_versions = []

        def interleave(snapshot, scope, deadline):
            if not observed_versions:
                observed_versions.append(snapshot.target_observation_revision)
                peer = SQLiteMemorySource(self.store, self.db_path)
                with ThreadPoolExecutor(max_workers=1) as worker:
                    self.assertTrue(worker.submit(peer.scan, scope).result(timeout=4).complete)
                observed_versions.append(self.store.read().target_observation_revision)
                self.delete_doc("doc-p1")
            return original(snapshot, scope, deadline)

        with mock.patch.object(self.source, "_scan_snapshot", interleave):
            first = self.mcp_call(runtime, issued["app_token"])
        self.assertGreater(observed_versions[1], observed_versions[0])
        self.assertEqual(first.status, 200)
        self.assertNotIn("OUTAGE-P1", first.raw)
        backup_sqlite(saved, self.db_path)
        for _ in range(2):
            after_restore = self.mcp_call(runtime, issued["app_token"])
            self.assertEqual(after_restore.status, 401)
            self.assertNotIn("OUTAGE-P1", after_restore.raw)

    def test_end_of_scan_physical_replacement_persists_invalidation(self):
        _, issued, runtime, _ = self._issue_baseline_grant()
        replacement = self.root / "end-scan-replacement.db"
        parked = self.root / "end-scan-parked.db"
        self.backend_for(replacement)
        original = self.source._load_rows

        def swap_after_rows(*args, **kwargs):
            rows = original(*args, **kwargs)
            os.replace(self.db_path, parked)
            os.replace(replacement, self.db_path)
            return rows

        with mock.patch.object(self.source, "_load_rows", swap_after_rows):
            result = self.source.scan("global")
        self.assertFalse(result.complete)
        self.assertEqual(result.reason, "target_changed")
        os.replace(parked, self.db_path)
        response = self.mcp_call(runtime, issued["app_token"])
        self.assertEqual(response.status, 401)
        self.assertNotIn("OUTAGE-P1", response.raw)

    def test_scope_only_edit_and_unrelated_deletion_do_not_invalidate(self):
        self.seed_doc("side", "project", "Personal", "fixture", "SIDE。")
        _, issued, runtime, _ = self._issue_baseline_grant()
        before = self.get_doc("doc-p1")
        self.update_doc("doc-p1", before["title"], "temporarily unscoped")
        self.delete_doc("side")
        partial = self.mcp_call(runtime, issued["app_token"])
        self.assertNotIn("OUTAGE-P1", partial.raw)
        self.assertIsNotNone(self.get_doc("doc-p1"))
        self.update_doc("doc-p1", before["title"], before["content"])
        recovered = self.mcp_call(runtime, issued["app_token"])
        self.assertFalse(self.store.read().target_invalidated)
        self.assertEqual(recovered.data["result"]["structuredContent"]["status"], "ready")
        self.assertIn("OUTAGE-P1", recovered.raw)

    def test_replacement_between_stat_and_open_invalidates_binding(self):
        _, issued, runtime, _ = self._issue_baseline_grant()
        replacement = self.root / "stat-open-replacement.db"
        parked = self.root / "stat-open-original.db"
        self.backend_for(replacement)
        original_connect = sqlite3.connect
        original_scan = self.source._scan_snapshot
        before_open_inodes = []

        def swap_before_connect(*args, **kwargs):
            before_open_inodes.append(self.db_path.stat().st_ino)
            os.replace(parked, self.db_path)
            return original_connect(*args, **kwargs)

        def interleave(*args, **kwargs):
            os.replace(self.db_path, parked)
            os.replace(replacement, self.db_path)
            with mock.patch.object(sqlite3, "connect", swap_before_connect):
                return original_scan(*args, **kwargs)

        with mock.patch.object(self.source, "_scan_snapshot", interleave):
            first = self.mcp_call(runtime, issued["app_token"])
        self.assertTrue(before_open_inodes)
        self.assertNotIn("OUTAGE-P1", first.raw)
        self.assertTrue(self.store.read().target_invalidated)
        second = self.mcp_call(runtime, issued["app_token"])
        self.assertEqual(second.status, 401)
        self.assertNotIn("OUTAGE-P1", second.raw)

    def test_tombstone_survives_intermediate_same_id_revision(self):
        _, issued, runtime, _ = self._issue_baseline_grant()
        original = self.root / "tombstone-original.db"
        changed = self.root / "tombstone-changed.db"
        backup_sqlite(self.db_path, original)
        backup_sqlite(original, changed)
        before = self.get_doc("doc-p1")
        self.update_doc(
            "doc-p1",
            before["title"],
            before["content"].replace("OUTAGE-P1", "INTERMEDIATE"),
            path=changed,
        )
        self.delete_doc("doc-p1")
        deleted = self.mcp_call(runtime, issued["app_token"])
        self.assertNotIn("OUTAGE-P1", deleted.raw)
        lifecycle = self.store.read().requests["_target_lifecycle"]
        self.assertEqual(len(lifecycle["deleted_rows"]), 1)

        backup_sqlite(changed, self.db_path)
        intermediate = self.mcp_call(runtime, issued["app_token"])
        self.assertNotIn("INTERMEDIATE", intermediate.raw)
        self.assertEqual(
            len(self.store.read().requests["_target_lifecycle"]["deleted_rows"]),
            1,
        )
        backup_sqlite(original, self.db_path)
        for _ in range(2):
            restored = self.mcp_call(runtime, issued["app_token"])
            self.assertEqual(restored.status, 401)
            self.assertNotIn("OUTAGE-P1", restored.raw)

    def test_identity_resolution_replacement_during_authentication(self):
        _, issued, runtime, _ = self._issue_baseline_grant()
        with self._change_during_identity_resolution():
            first = self.mcp_call(runtime, issued["app_token"])
        self.assertEqual(first.status, 401)
        self.assertNotIn("OUTAGE-P1", first.raw)
        self.assertNotIn("OTHER-ONLY", first.raw)
        self.assertTrue(self.store.read().target_invalidated)
        self.assertEqual(self.mcp_call(runtime, issued["app_token"]).status, 401)

    def test_identity_resolution_replacement_during_grant_creation(self):
        device, issued, runtime, _ = self._issue_baseline_grant()
        with self._change_during_identity_resolution():
            with self.assertRaises(GrantFailure) as failed:
                self.create_grant_request(device, "inst-during-resolution", "fixture")
        self.assertEqual((failed.exception.status, failed.exception.code), (409, "target_mismatch"))
        self.assertTrue(self.store.read().target_invalidated)
        self.assertEqual(self.mcp_call(runtime, issued["app_token"]).status, 401)

    def test_identity_resolution_replacement_during_pairing_creation(self):
        self._issue_baseline_grant()
        installation_id = self.store.read().installation.installation_id
        with self._change_during_identity_resolution():
            with self.assertRaises(PairingFailure) as failed:
                self.pairing.create_pairing(
                    "fixture",
                    installation_id,
                    "synthetic-source",
                )
        self.assertEqual(
            (failed.exception.status, failed.exception.code),
            (409, "target_mismatch"),
        )
        self.assertTrue(self.store.read().target_invalidated)


class IsolationAndPackagingTests(SQLiteTestBase):
    def test_isolated_subprocess_imports_no_sqlite_until_sqlite_source_and_no_network(self):
        package_only = r'''
import sys
blocked = []
def audit(event, args):
    if event == "import" and args[0] in {"sqlite3", "_sqlite3"}:
        blocked.append(event)
        raise AssertionError("sqlite import blocked during package import")
    if event == "socket.connect":
        blocked.append(event)
        raise AssertionError("network blocked")
sys.addaudithook(audit)
sys.path.insert(0, sys.argv[1])
import onemem_connect
assert not blocked and "sqlite3" not in sys.modules and "_sqlite3" not in sys.modules
'''
        result = subprocess.run(
            [sys.executable, "-S", "-B", "-c", package_only, str(ROOT / "src")],
            capture_output=True, text=True, timeout=30, env={"PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        source_only = r'''
import sys
blocked = []
def audit(event, args):
    if event == "import" and args[0] in {"weknora_receipts", "weknora_source"}:
        blocked.append(("import", args[0]))
        raise AssertionError("weknora import blocked")
    if event == "socket.connect":
        blocked.append(("socket", "connect"))
        raise AssertionError("network blocked")
import sqlite3
sys.addaudithook(audit)
sys.path.insert(0, sys.argv[2])
from pathlib import Path
from onemem_connect import SQLiteMemorySource, SQLiteTargetProvider, StateStore
root = Path(sys.argv[1])
db = root / "memory.db"
from server import SQLiteBackend
SQLiteBackend({"MEMORY_BACKEND": "sqlite", "MEMORY_DB_PATH": str(db)})
conn = sqlite3.connect(str(db))
title = "[L1-Pref] 隔离偏好"
content = ("# " + title + "\n\n"
           "> Type: preference | Scope: global | Status: active | Updated: 2026-01-01\n"
           "> Tags: [] | Source-Agent: unknown\n\nISOLATED-SQLITE-PREFERENCE。\n")
conn.execute("INSERT INTO docs VALUES (?,?,?,?,?)", ("d1", title, content, "2026-01-01", "2026-01-01"))
conn.commit()
conn.close()
store = StateStore(root / "private", anchor_dir=root / "anchor", target_provider=SQLiteTargetProvider(db, scope="global"))
store.initialize()
scan = SQLiteMemorySource(store, db, scope="global").scan("global")
assert scan.complete and len(scan.documents) == 1
assert scan.documents[0].body == "ISOLATED-SQLITE-PREFERENCE。"
assert not blocked and "weknora_receipts" not in sys.modules
'''
        temp = tempfile.TemporaryDirectory(prefix="onemem-t05-isolated-")
        try:
            result = subprocess.run(
                [sys.executable, "-S", "-B", "-c", source_only, temp.name, str(ROOT / "src")],
                capture_output=True, text=True, timeout=30, env={"PYTHONDONTWRITEBYTECODE": "1"},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        finally:
            temp.cleanup()

    def test_packaging_rules_include_sqlite_source_module(self):
        spec = importlib.util.spec_from_file_location("desktop_build_t05", ROOT / "deploy/desktop/build.py")
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        files = set(build.package_files("onemem_connect"))
        self.assertIn("sqlite_source.py", files)
        dockerfile = (ROOT / "deploy/Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY src/onemem_connect/*.py", dockerfile)
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('"onemem_connect"', pyproject)


if __name__ == "__main__":
    unittest.main()
