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
