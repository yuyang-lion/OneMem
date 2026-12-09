#!/usr/bin/env python3
"""Unit tests for personal-memory-mcp (stdlib unittest, zero external dependencies)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import server  # noqa: E402


class TestFormattingAndSecurity(unittest.TestCase):
    def test_format_title_prefixes(self):
        self.assertEqual(server.format_title("profile", "anything"), "[L0-Profile] 个人核心画像")
        self.assertEqual(server.format_title("profile", "anything", lang="en"), "[L0-Profile] Core Profile")
        self.assertEqual(server.format_title("profile", "anything", lang="ko"), "[L0-Profile] 핵심 프로필")
        self.assertEqual(server.format_title("profile", "anything", lang="ru"), "[L0-Profile] Основной профиль")
        self.assertEqual(server.format_title("profile", "anything", lang="ja"), "[L0-Profile] コアプロフィール")
        self.assertEqual(server.format_title("preference", "Python Style"), "[L1-Pref] Python Style")
        self.assertEqual(server.format_title("habit", "[L1-Pref] Git Workflow"), "[L1-Pref] Git Workflow")
        self.assertEqual(server.format_title("project", "my-app"), "[L3-Project] my-app")
        self.assertEqual(server.format_title("playbook", "Docker Debug"), "[L4-SOP] Docker Debug")

    def test_format_title_decision_adds_date(self):
        titled = server.format_title("decision", "Use Pure WeKnora")
        self.assertRegex(titled, r"^\[L2-ADR\] \d{4}-\d{2}-\d{2} Use Pure WeKnora$")
        existing_date = server.format_title("decision", "2026-01-15 Already Dated")
        self.assertEqual(existing_date, "[L2-ADR] 2026-01-15 Already Dated")

    def test_has_secret_detection(self):
        self.assertTrue(server.has_secret("OPENAI_KEY=sk-1234567890abcdef1234"))
        self.assertTrue(server.has_secret("token: ghp_1234567890abcdefghij"))
        self.assertTrue(server.has_secret("AIzaSyA1234567890abcdefghijklmno"))
        self.assertTrue(server.has_secret("-----BEGIN RSA PRIVATE KEY-----\nabc"))
        self.assertTrue(server.has_secret("password=supersecretvalue123"))
        self.assertTrue(server.has_secret("jwt=eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123def456"))
        self.assertTrue(server.has_secret("postgres://admin:s3cr3tpass@db.example.com:5432/prod"))
        self.assertTrue(server.has_secret("xoxb-1234567890-abcdefghijkl"))
        self.assertTrue(server.has_secret("sk_live_1234567890abcdefghij"))
        self.assertTrue(server.has_secret("api_key=my_secret_value_123"))
        self.assertTrue(server.has_secret("mmcp_1234567890abcdefghijklmno"))
        self.assertTrue(server.has_secret("cfut_abcdefghijklmnop12345"))
        self.assertTrue(server.has_secret("vcp_abcdefghijklmnop12345"))
        self.assertTrue(server.has_secret('{"VERCEL_TOKEN": "abcdefghijklmnop12345"}'))
        self.assertTrue(server.has_secret("CLOUDFLARE_API_KEY=abcdefgh1234567890"))
        self.assertFalse(server.has_secret("Token: required for authentication."))
        self.assertFalse(server.has_secret("Normal architecture note about WeKnora MCP."))


class TestConfigLoading(unittest.TestCase):
    def test_load_config_and_validate(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text(
                'WEKNORA_BASE_URL="http://127.0.0.1:8080"\n'
                "WEKNORA_API_KEY='wk-test-key'\n"
                "WEKNORA_KB_ID=kb-12345\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {}, clear=True):
                cfg = server.load_config(env_file=env_path)
            self.assertEqual(cfg["WEKNORA_BASE_URL"], "http://127.0.0.1:8080")
            self.assertEqual(cfg["WEKNORA_API_KEY"], "wk-test-key")
            self.assertEqual(cfg["WEKNORA_KB_ID"], "kb-12345")
            self.assertEqual(server.validate_config(cfg), [])

    def test_validate_config_detects_placeholders(self):
        missing = server.validate_config(
            {
                "WEKNORA_BASE_URL": "https://your-weknora-host",
                "WEKNORA_API_KEY": "sk-replace-with-your-weknora-api-key",
                "WEKNORA_KB_ID": "",
            }
        )
        self.assertEqual(missing, ["WEKNORA_BASE_URL", "WEKNORA_API_KEY", "WEKNORA_KB_ID"])


class TestRPCAndTools(unittest.TestCase):
    def test_initialize_and_tools_list(self):
        init_resp = server.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(init_resp["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(init_resp["result"]["serverInfo"]["version"], server.VERSION)

        list_resp = server.handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tool_names = [t["name"] for t in list_resp["result"]["tools"]]
        self.assertEqual(
            tool_names,
            [
                "memory_get_core_profile",
                "memory_search",
                "memory_upsert",
                "memory_supersede",
                "memory_list",
                "memory_archive_list",
                "memory_restore",
            ],
        )

    def test_upsert_blocks_secrets(self):
        res = server.tool_upsert(
            {
                "type": "playbook",
                "title": "Bad Secret",
                "content": "My key is sk-1234567890abcdefghijklmnop",
            }
        )
        self.assertIn("error", res)
        self.assertIn("Refused", res["error"])

    @mock.patch("server.get_backend")
    def test_credentials_in_metadata_are_rejected_before_backend_access(self, get_backend):
        args = {"type": "decision", "title": "Upgrade", "content": "Safe note"}
        upsert = server.tool_upsert({**args, "tags": ["vca_abcdefghijklmnop12345"]})
        supersede = server.tool_supersede({
            **args, "old_doc_id": "old", "reason": "CLOUDFLARE_TOKEN=abcdefghijklmnop12345",
        })
        self.assertIn("Refused", upsert["error"])
        self.assertIn("Refused", supersede["error"])
        get_backend.assert_not_called()

    @mock.patch("server.api_request")
    @mock.patch("server.load_config")
    def test_upsert_replaces_existing_same_title(self, mock_cfg, mock_api):
        mock_cfg.return_value = {
            "WEKNORA_BASE_URL": "http://127.0.0.1:8080",
            "WEKNORA_API_KEY": "test",
            "WEKNORA_KB_ID": "kb-1",
        }
        mock_api.side_effect = [
            (200, {"data": [{"id": "old-1", "title": "[L1-Pref] Coding Style"}], "total": 1}),
            (200, {"data": {"id": "new-2"}}),
            (200, {}),
        ]
        res = server.tool_upsert(
            {
                "type": "preference",
                "title": "Coding Style",
                "content": "Prefer concise functions.",
                "tags": ["python"],
                "source_agent": "unit-test",
            }
        )
        self.assertEqual(res["action"], "updated")
        self.assertEqual(res["replaced_doc_id"], "old-1")
        self.assertEqual(res["doc_id"], "new-2")
        methods = [c.args[1] for c in mock_api.call_args_list]
        self.assertEqual(methods, ["GET", "POST", "DELETE"])

    @mock.patch("server.api_request")
    @mock.patch("server.load_config")
    def test_upsert_keeps_old_doc_when_post_fails(self, mock_cfg, mock_api):
        mock_cfg.return_value = {
            "WEKNORA_BASE_URL": "http://127.0.0.1:8080",
            "WEKNORA_API_KEY": "test",
            "WEKNORA_KB_ID": "kb-1",
        }
        mock_api.side_effect = [
            (200, {"data": [{"id": "old-1", "title": "[L1-Pref] Coding Style"}], "total": 1}),
            (503, {"error": "down"}),
        ]
        res = server.tool_upsert({"type": "preference", "title": "Coding Style", "content": "x"})
        self.assertIn("error", res)
        self.assertNotIn("DELETE", [c.args[1] for c in mock_api.call_args_list])

    @mock.patch("server.api_request")
    @mock.patch("server.load_config", return_value={"WEKNORA_KB_ID": "kb-1"})
    def test_supersede_does_not_delete_without_a_new_id(self, _mock_cfg, mock_api):
        for data in ({}, {"id": "old-1"}):
            with self.subTest(data=data):
                mock_api.reset_mock()
                mock_api.return_value = (200, {"data": data})
                res = server.tool_supersede({"old_doc_id": "old-1", "title": "Keep it", "content": "New"})
                self.assertIn("error", res)
                self.assertEqual([c.args[1] for c in mock_api.call_args_list], ["POST"])

    @mock.patch("server.api_request")
    @mock.patch("server.load_config", return_value={"WEKNORA_KB_ID": "active", "WEKNORA_ARCHIVE_KB_ID": "history"})
    def test_supersede_verifies_full_draft_archive_before_removing_old_doc(self, _mock_cfg, mock_api):
        title = "[L1-Pref] Writing"
        body = "  Original **Markdown**\n\n## Detail\n\n你好 👋\n"
        archive_title = f"{server.ARCHIVE_PREFIX} old-1 {title}"
        archive_body = json.dumps({"title": title, "content": body}, ensure_ascii=False)
        mock_api.side_effect = [
            (200, {"data": {"id": "old-1", "title": title, "knowledge_base_id": "active", "metadata": {"content": body}}}),
            (200, {"data": [], "total": 0}),
            (200, {"data": {"id": "snapshot"}}),
            (200, {"data": {"id": "snapshot", "title": archive_title, "knowledge_base_id": "history", "metadata": {"content": archive_body}}}),
            (200, {"data": {"id": "new-1"}}),
            (200, {}),
        ]
        res = server.tool_supersede({"old_doc_id": "old-1", "title": "Writing", "content": "New"})
        self.assertEqual(res["archive_id"], "snapshot")
        self.assertEqual([c.args[1] for c in mock_api.call_args_list], ["GET", "GET", "POST", "GET", "POST", "DELETE"])
        self.assertEqual(mock_api.call_args_list[2].args[3], {"title": archive_title, "content": archive_body, "status": "draft"})

    @mock.patch("server.api_request")
    @mock.patch("server.load_config", return_value={"WEKNORA_KB_ID": "active", "WEKNORA_ARCHIVE_KB_ID": "history"})
    def test_archive_verification_failure_preserves_active_record(self, _mock_cfg, mock_api):
        mock_api.side_effect = [
            (200, {"data": {"id": "old", "title": "Original", "knowledge_base_id": "active", "metadata": {"content": "Full source"}}}),
            (200, {"data": [], "total": 0}),
            (200, {"data": {"id": "snapshot"}}),
            (404, {}),
        ]
        with self.assertRaisesRegex(RuntimeError, "Unable to verify the archived Markdown"):
            server.tool_supersede({"old_doc_id": "old", "title": "Next", "content": "New"})
        self.assertEqual([c.args[1] for c in mock_api.call_args_list], ["GET", "GET", "POST", "GET"])

    @mock.patch("server.api_request")
    @mock.patch("server.load_config", return_value={"WEKNORA_KB_ID": "kb-1"})
    def test_weknora_similarity_returns_candidates_without_mutating(self, _mock_cfg, mock_api):
        old = {"id": "old-1", "title": "[L1-Pref] Python tooling"}
        mock_api.side_effect = [
            (200, {"data": [old], "total": 1}),
            (200, {"data": [{"knowledge_id": old["id"], "score": 0.02}] * 2}),
        ]
        res = server.tool_upsert({"type": "preference", "title": "Package manager", "content": "Use uv with Python"})
        self.assertEqual(res["action"], "needs_review")
        self.assertEqual(res["candidates"], [{"doc_id": "old-1", "title": old["title"]}])
        self.assertEqual(mock_api.call_count, 2)
        self.assertTrue(mock_api.call_args.args[2].endswith("/hybrid-search"))
        self.assertEqual(mock_api.call_args.args[3]["vector_threshold"], 0.85)

    @mock.patch("server.api_request")
    def test_weknora_search_sends_json_and_supports_legacy_get(self, mock_api):
        backend = server.WeKnoraBackend({"WEKNORA_KB_ID": "kb-1"})
        response = (200, {"data": [{"knowledge_id": "one", "content": "项目背景"}]})
        mock_api.return_value = response
        self.assertEqual(backend.search("项目", 3)[0]["doc_id"], "one")
        self.assertEqual(mock_api.call_args.args[1:], (
            "POST", "/api/v1/knowledge-bases/kb-1/hybrid-search", {"query_text": "项目", "match_count": 10}
        ))

        mock_api.reset_mock()
        mock_api.side_effect = [(405, {}), response]
        self.assertEqual(backend.search("项目", 3)[0]["doc_id"], "one")
        self.assertEqual([call.args[1] for call in mock_api.call_args_list], ["POST", "GET"])
        self.assertIn("query_text=%E9%A1%B9%E7%9B%AE", mock_api.call_args.args[2])

    @mock.patch("server.api_request")
    def test_list_all_docs_beyond_10_pages(self, mock_api):
        cfg = {"WEKNORA_BASE_URL": "http://127.0.0.1:8080", "WEKNORA_API_KEY": "t", "WEKNORA_KB_ID": "kb-1"}
        pages = [
            (200, {"data": [{"id": f"d-{p}-{i}", "title": f"t-{p}-{i}"} for i in range(100)], "total": 1150})
            for p in range(1, 12)
        ] + [
            (200, {"data": [{"id": f"d-12-{i}", "title": f"t-12-{i}"} for i in range(50)], "total": 1150})
        ]
        mock_api.side_effect = pages
        docs = server.list_all_docs(cfg)
        self.assertEqual(len(docs), 1150)
        self.assertEqual(mock_api.call_count, 12)

    @mock.patch("server.api_request")
    def test_list_without_total_continues_until_empty_page(self, mock_api):
        mock_api.side_effect = [(200, {"data": [{"id": str(i)}]}) for i in range(1001)] + [(200, {"data": []})]
        docs = server.list_all_docs({"WEKNORA_KB_ID": "kb-1"})
        self.assertEqual(len(docs), 1001)
        self.assertEqual(mock_api.call_count, 1002)

    @mock.patch("server.api_request")
    def test_list_does_not_return_partial_data_on_failure_or_repeated_page(self, mock_api):
        page = (200, {"data": [{"id": "first"}], "total": 2})
        for second in ((503, {}), page, (200, {"data": []})):
            with self.subTest(second=second):
                mock_api.side_effect = [page, second]
                with self.assertRaisesRegex(RuntimeError, "page 2"):
                    server.list_all_docs({"WEKNORA_KB_ID": "kb-1"})


class TestBackendSelection(unittest.TestCase):
    def test_default_backend_is_weknora(self):
        # Existing deployments never set MEMORY_BACKEND and must keep using WeKnora.
        self.assertIsInstance(server.get_backend({}), server.WeKnoraBackend)
        self.assertIsInstance(server.get_backend({"MEMORY_BACKEND": ""}), server.WeKnoraBackend)
        self.assertIsInstance(server.get_backend({"MEMORY_BACKEND": "weknora"}), server.WeKnoraBackend)

    def test_sqlite_backend_selected(self):
        with tempfile.TemporaryDirectory() as d:
            be = server.get_backend({"MEMORY_BACKEND": "SQLite", "MEMORY_DB_PATH": os.path.join(d, "m.db")})
            self.assertIsInstance(be, server.SQLiteBackend)


class TestSQLiteTools(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cfg = {"MEMORY_BACKEND": "sqlite", "MEMORY_DB_PATH": os.path.join(self._tmp.name, "m.db")}
        p = mock.patch("server.load_config", return_value=self.cfg)
        p.start()
        self.addCleanup(p.stop)

    def test_upsert_list_search_roundtrip(self):
        r = server.tool_upsert(
            {"type": "preference", "title": "Python tooling", "content": "Prefer uv over pip.", "tags": ["py"]}
        )
        self.assertEqual(r["action"], "created")
        listing = server.tool_list({})
        self.assertEqual(listing["total"], 1)
        self.assertEqual(listing["memories"][0]["title"], "[L1-Pref] Python tooling")
        hit = server.tool_search({"query": "uv"})  # short term -> LIKE fallback
        self.assertEqual(len(hit["results"]), 1)
        hit = server.tool_search({"query": "Prefer", "type": "preference"})
        self.assertEqual(len(hit["results"]), 1)
        self.assertEqual(server.tool_search({"query": "Prefer", "type": "decision"})["results"], [])

    def test_upsert_same_title_replaces_without_duplicates(self):
        a = server.tool_upsert({"type": "preference", "title": "Editor", "content": "vim"})
        b = server.tool_upsert({"type": "preference", "title": "Editor", "content": "neovim"})
        self.assertEqual(b["action"], "updated")
        self.assertEqual(b["replaced_doc_id"], a["doc_id"])
        self.assertEqual(server.tool_list({})["total"], 1)
        self.assertIn("neovim", server.tool_search({"query": "neovim"})["results"][0]["content"])
        self.assertEqual(server.tool_search({"query": "vim"})["results"][0]["doc_id"], b["doc_id"])

    def test_same_sqlite_body_under_a_different_title_requires_review(self):
        original = server.tool_upsert({"type": "preference", "title": "习惯", "content": "使用 uv 管理 Python。"})
        duplicate = {"type": "preference", "title": "包管理", "content": "使用 uv 管理 Python。"}
        review = server.tool_upsert(duplicate)
        self.assertEqual(review["action"], "needs_review")
        self.assertEqual(review["candidates"][0]["doc_id"], original["doc_id"])
        self.assertEqual(server.tool_list({})["total"], 1)
        self.assertEqual(server.tool_upsert({**duplicate, "allow_similar": True})["action"], "created")

    def test_chinese_search(self):
        server.tool_upsert({"type": "decision", "title": "数据库选型", "content": "决定使用 SQLite 做本地存储方案"})
        self.assertEqual(len(server.tool_search({"query": "本地存储"})["results"]), 1)  # trigram
        self.assertEqual(len(server.tool_search({"query": "选型"})["results"]), 1)  # short -> LIKE

    def test_supersede_and_core_profile(self):
        old = server.tool_upsert({"type": "decision", "title": "Use X", "content": "old"})
        new = server.tool_supersede(
            {"old_doc_id": old["doc_id"], "type": "decision", "title": "Use Y", "content": "newer"}
        )
        self.assertEqual(new["delete_status"], 200)
        self.assertEqual(server.tool_list({})["total"], 1)
        server.tool_upsert({"type": "profile", "title": "me", "content": "I am a developer."})
        prof = server.tool_get_core_profile({})
        self.assertIn("developer", prof["core_profile"])
        self.assertEqual(prof["total_memories"], 2)

    def test_archive_and_restore_keep_both_versions_without_indexing_history(self):
        args = {"type": "preference", "title": "Review notes", "content": "Use short meeting notes."}
        original = server.tool_upsert(args)
        updated = server.tool_upsert({**args, "content": "Use detailed meeting notes."})
        archive_id = updated["archive_id"]
        listing = server.tool_archive_list({})
        self.assertEqual(listing["total"], 1)
        self.assertEqual(listing["memories"][0]["original_doc_id"], original["doc_id"])
        archived = server.tool_archive_list({"archive_id": archive_id})["memory"]
        self.assertIn(args["content"], archived["content"])
        self.assertEqual(server.tool_search({"query": "short"})["results"], [])

        review = server.tool_restore({"archive_id": archive_id})
        self.assertEqual(review["action"], "needs_review")
        self.assertEqual(review["candidates"][0]["doc_id"], updated["doc_id"])
        restored = server.tool_restore({"archive_id": archive_id, "current_doc_id": updated["doc_id"]})
        self.assertEqual(restored["action"], "restored")
        self.assertEqual(restored["delete_status"], 200)
        self.assertEqual(server.tool_list({})["total"], 1)
        self.assertEqual(server.tool_archive_list({})["total"], 2)
        results = server.tool_search({"query": "short"})["results"]
        self.assertEqual(results[0]["doc_id"], restored["doc_id"])
        self.assertEqual(results[0]["content"], archived["content"])

    def test_supersede_missing_old_doc_still_keeps_new(self):
        res = server.tool_supersede({"old_doc_id": "nope", "type": "decision", "title": "Z", "content": "c"})
        self.assertEqual(res["delete_status"], 404)
        self.assertEqual(server.tool_list({})["total"], 1)

    def test_secret_still_blocked(self):
        res = server.tool_upsert({"type": "playbook", "title": "k", "content": "token sk-abcdefghijklmnop12345"})
        self.assertIn("Refused", res["error"])
        self.assertEqual(server.tool_list({})["total"], 0)

    def test_check_reports_sqlite(self):
        self.assertEqual(server.run_check(), 0)


class TestHTTPTransport(unittest.TestCase):
    def _invoke_handler(self, method: str, path: str, body: bytes = b"", headers: dict | None = None):
        import io
        from email.message import Message

        hdrs = Message()
        for k, v in (headers or {}).items():
            hdrs[k] = v
        if body:
            hdrs["Content-Length"] = str(len(body))

        handler = object.__new__(server.MCPHTTPHandler)
        handler.path = path
        handler.headers = hdrs
        handler.rfile = io.BytesIO(body)
        handler.wfile = io.BytesIO()
        handler.request_version = "HTTP/1.1"
        status_holder = {}

        def fake_send_response(code, _msg=None):
            status_holder["code"] = code

        handler.send_response = fake_send_response
        handler.send_header = lambda _k, _v: None
        handler.end_headers = lambda: None

        getattr(handler, f"do_{method}")()
        raw = handler.wfile.getvalue().decode("utf-8")
        return status_holder.get("code"), json.loads(raw) if raw else None

    def test_health_and_bearer_auth(self):
        code, data = self._invoke_handler("GET", "/health")
        self.assertEqual(code, 200)
        self.assertEqual(data["status"], "ok")

        ping_body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode("utf-8")
        with mock.patch("server.load_config", return_value={"MEMORY_MCP_TOKEN": "mmcp_secret123"}):
            code_unauth, _ = self._invoke_handler("POST", "/mcp", body=ping_body)
            self.assertEqual(code_unauth, 401)

            code_ok, data_ok = self._invoke_handler(
                "POST",
                "/mcp",
                body=ping_body,
                headers={"Authorization": "Bearer mmcp_secret123"},
            )
            self.assertEqual(code_ok, 200)
            self.assertEqual(data_ok["result"], {})


if __name__ == "__main__":
    unittest.main()
