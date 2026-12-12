"""Regression coverage for isolated projects, history, graph and generation."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import server


class ProjectFeatures(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.sqlite = {"MEMORY_BACKEND": "sqlite", "MEMORY_DB_PATH": str(self.root / "active.db"),
                       "MEMORY_JOB_DIR": str(self.root / "jobs")}
        self.weknora = {"MEMORY_BACKEND": "weknora", "WEKNORA_BASE_URL": "https://fixture.invalid",
                        "WEKNORA_API_KEY": "fixture", "WEKNORA_KB_ID": "active",
                        "WEKNORA_HISTORY_KB_ID": "history", "MEMORY_JOB_DIR": str(self.root / "jobs"),
                        "MEMORY_ARCHIVE_STATE_PATH": str(self.root / "receipts.db")}

    @staticmethod
    def document(title, scope, content):
        draft = server._draft({"title": title, "type": "project", "scope": scope, "content": content}, "en")
        return draft["title"], server._draft_body(draft, "2026-12-12")

    def rpc(self, cfg, name, args):
        message = {"id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
        return server.handle_rpc(message, project=cfg)["result"]

    def test_manifest_rejects_cross_backend_fields_and_shared_destinations(self):
        path = self.root / "projects.json"
        alpha = {"MEMORY_DB_PATH": "alpha.db", "MEMORY_MCP_TOKEN": "a" * 32}
        beta = {"MEMORY_DB_PATH": "beta.db", "MEMORY_MCP_TOKEN": "b" * 32}

        def load(backend, first, second):
            path.write_text(json.dumps({"backend": backend, "projects": {"alpha": first, "beta": second}}))
            return server.load_project_profiles(path)

        profiles = load("sqlite", alpha, beta)
        self.assertEqual(profiles["alpha"]["MEMORY_DB_PATH"], str((self.root / "alpha.db").resolve()))
        for invalid in ({**beta, "MEMORY_DB_PATH": "alpha.db"},
                        {**beta, "MEMORY_HISTORY_DB_PATH": "alpha.db"},
                        {**beta, "MEMORY_MCP_TOKEN": alpha["MEMORY_MCP_TOKEN"]},
                        {**beta, "WEKNORA_KB_ID": "active"}):
            with self.assertRaises(ValueError):
                load("sqlite", alpha, invalid)
        options = {key: self.weknora[key] for key in ("WEKNORA_BASE_URL", "WEKNORA_API_KEY")}
        alpha = {**options, "MEMORY_MCP_TOKEN": "c" * 32, "WEKNORA_KB_ID": "alpha", "WEKNORA_HISTORY_KB_ID": "archive"}
        beta = {**options, "MEMORY_MCP_TOKEN": "d" * 32, "WEKNORA_KB_ID": "beta"}
        self.assertIn("beta", load("weknora", alpha, beta))
        with self.assertRaisesRegex(ValueError, "destinations must be distinct"):
            load("weknora", alpha, {**beta, "WEKNORA_ARCHIVE_KB_ID": "archive"})

    def test_sqlite_graph_traverses_cycles_and_filters_foreign_and_archived_sources(self):
        backend = server.SQLiteBackend(self.sqlite)
        root = "cycle-root"
        target, _ = backend.create_doc(*self.document("Evidence", "alpha", "Related-Memory: follows " + root))
        with closing(backend._connect()) as conn, conn:
            backend._insert_doc(conn, root, *self.document("Start", "alpha", "Related-Memory: leads_to " + target))
        foreign, _ = backend.create_doc(*self.document("Other private project", "beta", "foreign evidence"))
        archived, _ = backend.create_doc(*self.document("Archived private note", "alpha", "archived"))
        backend.archive_doc(archived)
        backend.delete_doc(archived)
        parent, _ = backend.create_doc(*self.document("Links", "alpha", "\n".join(
            f"Related-Memory: depends_on {doc_id}" for doc_id in (target, foreign, archived))))
        with mock.patch("server.load_config", return_value=self.sqlite), mock.patch("server.api_request") as api:
            graph = server.tool_graph_retrieve({"scope": "alpha", "root_ids": [parent], "depth": 3})
        api.assert_not_called()
        self.assertEqual(graph["status"], "ready")
        self.assertEqual({node["doc_id"] for node in graph["nodes"]}, {parent, target, root})
        self.assertEqual(graph["edges"], [{"source_id": parent, "relation": "depends_on", "target_id": target},
                                          {"source_id": target, "relation": "follows", "target_id": root},
                                          {"source_id": root, "relation": "leads_to", "target_id": target}])
        self.assertNotIn(foreign, json.dumps(graph))
        self.assertNotIn(archived, json.dumps(graph))

    def test_weknora_graph_rechecks_originals_and_excludes_foreign_knowledge_bases(self):
        rows = {}
        for doc_id, kb, content in (("root", "active", "Related-Memory: supports child\nRelated-Memory: supports foreign"),
                                    ("child", "active", "Evidence"), ("foreign", "other-kb", "Foreign evidence")):
            title, body = self.document(doc_id, "alpha", content)
            rows[doc_id] = {"id": doc_id, "title": title, "metadata": {"content": body}, "knowledge_base_id": kb}

        def request(_cfg, method, path, **_options):
            self.assertEqual(method, "GET")
            return 200, {"data": rows[path.rsplit("/", 1)[-1]]}

        with mock.patch("server.load_config", return_value=self.weknora), mock.patch("server.api_request", side_effect=request):
            graph = server.tool_graph_retrieve({"scope": "alpha", "root_ids": ["root"]})
        self.assertEqual(graph["status"], "ready")
        self.assertEqual([node["doc_id"] for node in graph["nodes"]], ["root", "child"])
        self.assertEqual(graph["edges"], [{"source_id": "root", "relation": "supports", "target_id": "child"}])

    def test_sqlite_history_keeps_all_branches_blocks_credentials_and_reuses_records(self):
        export = self.root / "conversations.json"
        export.write_text(json.dumps([{"id": "chat", "title": "Fixture", "current_node": "end", "mapping": {
            "root": {"message": None},
            "start": {"parent": "root", "message": {"content": {"parts": ["Initial question"]}}},
            "end": {"parent": "start", "message": {"content": {"parts": ["Final response"]}}},
            "branch": {"parent": "start", "message": {"content": {"parts": ["Alternate branch evidence"]}}},
            "secret": {"parent": "start", "message": {"content": {"parts": ["key sk-1234567890abcdefghijklmnop"]}}},
        }}]))
        with mock.patch("server.load_config", return_value=self.sqlite), mock.patch("server.api_request") as api:
            self.assertEqual(server.import_history(export, "alpha", self.sqlite)["saved"], 3)
            summary = server.import_history(export, "alpha", self.sqlite)
            self.assertEqual((summary["messages"], summary["reused"], summary["blocked"]), (4, 3, 1))
            query = {"scope": "alpha", "query": "Alternate branch evidence"}
            hit = server.tool_history_search(query)["results"][0]
            original = server.tool_read_history({"scope": "alpha", "doc_id": hit["doc_id"], "revision": hit["revision"]})
            self.assertIn('"parent_id": "start"', original["content"])
            self.assertNotIn("sk-1234567890", original["content"])
            self.assertEqual(server.tool_history_search({**query, "scope": "beta"})["results"], [])
            self.assertEqual(server.tool_search(query)["results"], [])
        api.assert_not_called()

    def test_weknora_history_import_uses_only_history_kb_and_reconciles_ambiguous_write(self):
        export = self.root / "sample.json"
        export.write_text(json.dumps({"conversations": [{"id": "chat", "messages": [{"id": "a", "content": "Fixture"}]}]}))
        documents = {}
        calls = []

        def request(cfg, method, path, payload=None, **options):
            self.assertEqual(cfg["WEKNORA_KB_ID"], "history")
            calls.append((method, path))
            if method == "POST":
                self.assertEqual(path, "/api/v1/knowledge-bases/history/knowledge/manual")
                self.assertIs(options["retry"], False)
                documents["stored"] = {"id": "stored", "title": payload["title"], "channel": payload["channel"],
                                       "metadata": {"content": payload["content"]}, "knowledge_base_id": "history"}
                raise TimeoutError("Acknowledgement lost")
            if "/knowledge-bases/history/knowledge?" in path:
                return 200, {"data": list(documents.values()), "total": len(documents)}
            self.assertEqual(path, "/api/v1/knowledge/stored")
            return 200, {"data": documents["stored"]}

        with mock.patch("server.api_request", side_effect=request):
            self.assertEqual(server.import_history(export, "alpha", self.weknora)["saved"], 1)
            self.assertEqual(server.import_history(export, "alpha", self.weknora)["reused"], 1)
            with mock.patch("server.load_config", return_value=self.weknora):
                read = server.tool_read_history({"scope": "alpha", "doc_id": "stored"})
        self.assertIn("Fixture", read["content"])
        self.assertEqual(sum(method == "POST" for method, _ in calls), 1)

    def test_job_resume_and_scoping_in_both_schemes(self):
        args = {"scope": "alpha", "task": "prepare", "request_id": "test"}
        for cfg in (self.sqlite, self.weknora):
            with self.subTest(backend=cfg["MEMORY_BACKEND"]), mock.patch("server.load_config", return_value=cfg):
                job = server.tool_queue_generation(args)
                self.assertEqual(job["status"], "queued")
                self.assertEqual(server.tool_queue_generation(args), job)
                status = {"scope": "alpha", "job_id": job["job_id"]}
                self.assertEqual(server.tool_generation_status({**status, "scope": "beta"}), {"status": "not_found"})
                path = server._generation_directory(cfg) / f"{job['job_id']}.json"
                interrupted = server._read_generation_job(path)
                interrupted.update(status="running", attempts=1)
                server._write_json_snapshot(path, interrupted)
                result = {"status": "ready", "scope": "alpha", "sections": {}}
                with mock.patch("server.tool_get_project_brief", return_value=result) as generate:
                    server.run_generation_worker([cfg], once=True, interval=1)
                    generate.assert_called_once_with({"scope": "alpha", "task": "prepare", "semantic": False,
                                                      "rerank": False}, cfg=cfg)
                    self.assertEqual(server.tool_generation_status(status)["result"], result)
                    self.assertEqual(server.tool_generation_status(status)["attempts"], 2)
                    server.run_generation_worker([cfg], once=True, interval=1)
                    self.assertEqual(generate.call_count, 1)

    def test_project_token_cannot_read_foreign_id_history_or_job(self):
        alpha = {**self.sqlite, "MEMORY_PROJECT_SCOPE": "alpha"}
        beta = {**self.sqlite, "MEMORY_PROJECT_SCOPE": "beta", "MEMORY_DB_PATH": str(self.root / "beta.db")}
        backend = server.SQLiteBackend(beta)
        doc_id, _ = backend.create_doc(*self.document("Beta only", "beta", "Private"))
        response = self.rpc(alpha, "memory_read_active", {"doc_id": doc_id})
        self.assertEqual(response["structuredContent"]["status"], "not_found")
        for name, fields in (("memory_upsert", {}), ("memory_history_search", {"query": "Private"}),
                             ("memory_generation_status", {"job_id": "a" * 64})):
            self.assertTrue(self.rpc(alpha, name, {**fields, "scope": "beta"})["isError"])
