"""A running installation must never depend on its unselected backend."""
import io
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import server  # noqa: E402


class InstallationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = self.root / ".env"
        self.env.write_text("MEMORY_BACKEND=sqlite\nMEMORY_DB_PATH=local.db\n")
        patch = mock.patch.dict(os.environ, {}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def test_only_selected_file_and_backend_settings_are_loaded(self):
        other = self.root / "other.env"
        other.write_text("MEMORY_BACKEND=weknora\nWEKNORA_API_KEY=other\nMEMORY_DB_PATH=ignored\n")
        with mock.patch.object(server, "DEFAULT_ENV_PATHS", [other]):
            os.environ.update(WEKNORA_KB_ID="ignored", MEMORY_ARCHIVE_STATE_PATH="ignored")
            cfg = server.load_config(self.env)
            self.assertEqual(cfg, {"MEMORY_BACKEND": "sqlite", "MEMORY_DB_PATH": "local.db"})
            self.assertEqual(server.validate_config(cfg), [])
            self.assertNotIn("MEMORY_DB_PATH", server.load_config())
            with self.assertRaises(FileNotFoundError):
                server.load_config(self.root / "missing.env")
            os.environ["MEMORY_BACKEND"] = "weknora"
            with self.assertRaisesRegex(ValueError, "conflicts"):
                server.load_config(self.env)

    def test_unrelated_dotenv_and_manifest_transport_cannot_select_storage(self):
        unrelated = self.root / "unrelated.env"
        unrelated.write_text("UNRELATED=value\n")
        with mock.patch.object(server, "DEFAULT_ENV_PATHS", [unrelated, self.env]):
            self.assertTrue(server.uses_sqlite(server.load_config()))
            os.environ.update(MEMORY_BACKEND="weknora", MEMORY_MCP_PORT="4567", WEKNORA_API_KEY="ignored")
            self.assertEqual(server.load_config(transport_only=True), {"MEMORY_MCP_PORT": "4567"})
            with self.assertRaisesRegex(ValueError, "conflicts"):
                server.load_config()

    def test_data_directory_defaults_and_report_identity(self):
        os.environ["MEMORY_DATA_DIR"] = str(self.root)
        local = {"MEMORY_BACKEND": "sqlite"}
        remote = {"MEMORY_BACKEND": "weknora", "WEKNORA_KB_ID": "fixture"}
        self.assertEqual(server._sqlite_database_path(local), self.root / "memory.db")
        self.assertEqual(server._receipt_prefix(remote), self.root / "archive-operations.db")
        self.assertNotEqual(server._generation_directory(local), server._generation_directory(remote))
        report = dict(complete=True, archive_candidates=[], merge_candidates=[], stale_for_review=[], other_for_review=[])
        for cfg in [local, remote, local]:
            with mock.patch.object(server, "load_config", return_value=cfg), mock.patch.object(
                server, "_collect_review_reminder", return_value=report
            ):
                self.assertEqual(server.run_review_reminder("same-project", self.root, 1), 0)
        self.assertEqual(len(list(self.root.glob("review-*.json"))), 2)
        self.assertFalse((self.root / "memory.db").exists())

    def test_service_does_not_switch_on_config_edit(self):
        def serve():
            self.env.write_text("MEMORY_BACKEND=weknora\n")
            with ThreadPoolExecutor(1) as pool:
                self.assertTrue(server.uses_sqlite(pool.submit(server.load_config).result()))
        with mock.patch.object(server, "run_stdio", side_effect=serve):
            self.assertEqual(server.main(["--env-file", str(self.env)]), 0)
        self.assertFalse(server.uses_sqlite(server.load_config(self.env)))

    def test_typo_and_mixed_worker_fail_before_access(self):
        self.env.write_text("MEMORY_BACKEND=sqllite\n")
        with mock.patch.object(server, "api_request") as remote, mock.patch.object(server, "SQLiteBackend") as local:
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                server.main(["--env-file", str(self.env), "--check"])
            with self.assertRaises(ValueError):
                server.run_generation_worker([{"MEMORY_BACKEND": "sqlite"}, {"MEMORY_BACKEND": "weknora"}],
                                             once=True, interval=1)
            remote.assert_not_called()
            local.assert_not_called()

    def test_backend_constructors_cannot_open_opposite_configuration(self):
        with self.assertRaises(ValueError):
            server.WeKnoraBackend({"MEMORY_BACKEND": "sqlite"})
        with self.assertRaises(ValueError):
            server.SQLiteBackend({"MEMORY_BACKEND": "weknora", "MEMORY_DB_PATH": str(self.root / "wrong")})
        self.assertFalse((self.root / "wrong").exists())

    def test_independent_processes(self):
        # The audit hook runs before server import. Fail even if a tool catches the violation.
        runner = """
import sys, unittest
blocked = []
def audit(event, args):
    if event == 'import' and args[0] in forbidden or event == 'socket.connect':
        blocked.append(event)
        raise AssertionError(event)
forbidden = sys.argv[1].split(',')
sys.addaudithook(audit)
suite = unittest.defaultTestLoader.loadTestsFromNames(sys.argv[2:])
result = unittest.TextTestRunner().run(suite)
assert result.wasSuccessful() and not blocked and not set(forbidden).intersection(sys.modules)
"""
        for forbidden, cases in [
            ("weknora_receipts", [
                "test_server.TestSQLiteTools",
                "test_server.TestActiveArchive.test_sqlite_preview_stays_bound_and_restore_replays_across_process_connections",
                "test_project_features.ProjectFeatures.test_sqlite_history_keeps_all_branches_blocks_credentials_and_reuses_records",
                "test_project_features.ProjectFeatures.test_sqlite_graph_traverses_cycles_and_filters_foreign_and_archived_sources",
            ]),
            ("sqlite3,_sqlite3", [
                "test_server.TestRPCAndTools.test_upsert_same_title_previews_original_markup_without_remote_writes",
                "test_server.TestActiveArchive.test_remote_pending_create_is_reconciled_after_reopening_journal",
                "test_server.TestProjectBrief.test_weknora_model_rerank_reorders_verified_candidates_before_source_recheck",
                "test_project_features.ProjectFeatures.test_weknora_history_import_uses_only_history_kb_and_reconciles_ambiguous_write",
            ]),
        ]:
            with self.subTest(forbidden=forbidden):
                result = subprocess.run([sys.executable, "-S", "-c", runner, forbidden, *cases], cwd=ROOT / "tests",
                                        env={"HOME": str(self.root)}, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)


class WeKnoraReceiptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "ops.db"
        self.backend = server.WeKnoraBackend({"MEMORY_BACKEND": "weknora", "WEKNORA_KB_ID": "active",
                                             "MEMORY_ARCHIVE_STATE_PATH": str(self.path)})

    def test_concurrent_claims_and_atomic_group_reservation(self):
        def claim(index):
            return server.archive_log(self.backend).remember("attempt", "one", {"owner": index})

        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(claim, range(24)))
        self.assertEqual(sum(acquired for _, acquired in results), 1)
        self.assertEqual(len({value["owner"] for value, _ in results}), 1)
        self.assertFalse(self.path.exists())
        log = server.archive_log(self.backend)
        self.assertTrue(log.reserve("merge_lock", ["a", "b"], {"id": 1}))
        self.assertFalse(log.reserve("merge_lock", ["c", "b"], {"id": 2}))
        self.assertIsNone(log.get("merge_lock", "c"))
        log.forget("merge_lock", "b", {"id": 2})
        self.assertEqual(log.get("merge_lock", "b"), {"id": 1})
        log.forget("merge_lock", "b", {"id": 1})
        self.assertTrue(log.reserve("merge_lock", ["b", "c"], {"id": 2}))
        other = server.WeKnoraBackend({**self.backend.cfg, "WEKNORA_KB_ID": "history"})
        self.assertIsNone(server.archive_log(other).get("attempt", "one"))

    def test_offline_conversion_preserves_claims_and_source(self):
        from migrate_weknora_receipts import convert_legacy

        scope = server.archive_log(self.backend).scope
        old = server.SQLiteArchiveLog(self.path, scope)
        old.remember("history_import_attempt", "message", {"channel": "old"})
        old.remember("merge_lock", "a", {"id": 1})
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "Legacy WeKnora"):
            server.archive_log(self.backend)
        self.assertEqual(convert_legacy(self.path), 2)
        self.assertEqual(self.path.read_bytes(), before)
        log = server.archive_log(self.backend)
        self.assertEqual(log.remember("history_import_attempt", "message", {"channel": "new"}),
                         ({"channel": "old"}, False))
        self.assertFalse(log.reserve("merge_lock", ["a", "b"], {"id": 2}))
        with self.assertRaises(FileExistsError):
            convert_legacy(self.path)

    def test_failed_conversion_never_publishes_partial_receipts(self):
        from migrate_weknora_receipts import convert_legacy

        server.SQLiteArchiveLog(self.path, "sqlite").remember("merge_done", "one", {"id": 1})
        with self.assertRaises(ValueError):
            convert_legacy(self.path)
        self.assertFalse(Path(str(self.path) + ".d").exists())
