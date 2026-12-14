import json
import sys
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import server
import onemem_console as console


def draft(title="Release", content="Check project and revision before publishing."):
    return dict(title=title, type="project", tags=["qa"], content=content)


class ManagementTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = dict(MEMORY_BACKEND="sqlite", MEMORY_DB_PATH=str(self.root / "live.db"),
                        MEMORY_PROJECT_SCOPE="alpha", BACKUP_DIR=temp.name, MEMORY_JOB_DIR=temp.name)
        self.restart()

    def restart(self):
        self.app = console.Console(server, self.cfg, writable=True, reminder_dir=self.root)

    def preview(self, operation, **params):
        return self.app.call("prepare", dict(operation=operation, **params))

    def confirm(self, plan, **options):
        return self.app.call("commit", dict(ticket=plan["ticket"], confirm=True, **options))

    def live(self):
        return {item["doc_id"]: item["revision"] for item in self.app.call("memories", {})["results"]}

    def restore(self, row):
        return self.preview("restore", archive_id=row["archive_id"], revision=row["revision"])

    def test_write_mode_required_and_tickets_expire(self):
        readonly = console.Console(server, self.cfg)
        self.assertNotIn("csrf", readonly.call("session", {}))
        for name in console.WRITE:
            with self.assertRaises(PermissionError):
                readonly.call(name, {})
        plan = self.preview("create", draft=draft())
        with self.assertRaises(ValueError):
            self.app.call("commit", {"ticket":plan["ticket"], "confirm":1})
        with self.assertRaises(ValueError):
            self.confirm(plan, draft=draft("replaced"))
        self.app.management.plans[plan["ticket"]]["until"] = 0
        with self.assertRaises(console.Issue):
            self.confirm(plan)
        self.restart()
        with self.assertRaises(console.Issue):
            self.confirm(plan)
        self.assertFalse(self.live())
        with self.assertRaises(console.Issue):
            self.confirm(self.preview("backup"))

    def test_new_duplicate_consent_title_collision_secret_and_replay(self):
        with mock.patch("server.api_request", side_effect=AssertionError):
            with self.assertRaises(console.Issue):
                self.preview("create", draft=draft(content="password=supersecretvalue123"))
            a = self.preview("create", draft=draft())
            b = self.preview("create", draft=draft())
            saved = self.confirm(a)
            self.assertEqual(self.confirm(a), saved)
            with self.assertRaises(console.Issue):
                self.confirm(b)
            with self.assertRaises(console.Issue):
                self.preview("create", draft=draft())
            similar = self.preview("create", draft=draft("Second"))
            self.assertTrue(similar["similar"])
            with self.assertRaises(ValueError):
                self.confirm(similar)
            self.confirm(similar, keep_separate=True)
            self.assertEqual(len(self.live()), 2)
            merged = self.preview("merge", sources=self.live(), draft=draft("Combined"))
            self.assertEqual(len(merged["diffs"]), 2)
            self.assertEqual(self.confirm(merged)["action"], "merged")
            self.assertEqual(len(self.live()), 1)
            self.assertEqual(len(self.app.call("archives", {})["results"]), 2)

    def test_edit_restore_and_archive_detect_changes(self):
        self.confirm(self.preview("create", draft=draft()))
        old = self.live()
        obsolete = self.preview("archive", sources=old)
        edited = self.preview("edit", sources=old, draft=draft(content="Newer version"))
        self.assertIn("Newer version", edited["diffs"][0]["diff"])
        self.confirm(edited)
        with self.assertRaises(console.Issue):
            self.confirm(obsolete)
        with self.assertRaises(console.Issue):
            self.preview("edit", sources=old, draft=draft())
        row = self.app.call("archives", {})["results"][0]
        restore = self.restore(row)
        self.assertIn("Newer version", restore["replacement"])
        be = server.SQLiteBackend(self.cfg)
        with closing(be._connect()) as db, db:
            db.execute("UPDATE docs SET content=content||' changed since preview'")
        with self.assertRaises(console.Issue):
            self.confirm(restore)
        self.assertEqual(self.confirm(self.restore(row))["action"], "restored")
        self.confirm(self.preview("archive", sources=self.live()))
        self.assertFalse(self.live())
        self.assertNotIn("replacement", self.restore(row))
        self.assertEqual(self.confirm(self.restore(row))["action"], "restored")

    def test_delete_one_confirmed_version_only(self):
        with mock.patch("server.WeKnoraBackend", side_effect=AssertionError):
            self.confirm(self.preview("create", draft=draft()))
            self.confirm(self.preview("edit", sources=self.live(), draft=draft(content="UniqueNeedle")))
            sources = self.live()
            archives = self.app.call("archives", {})["results"]
            plan = self.preview("delete", sources=sources)
            self.assertEqual(plan["scope"], "alpha")
            self.assertEqual(plan["type"], "project")
            self.assertIn("Release", plan["originals"][0])
            with self.assertRaises(ValueError):
                self.app.call("commit", {"ticket":plan["ticket"], "confirm":False})
            self.assertEqual(self.live(), sources)
            self.confirm(self.preview("create", draft=draft("Other", "Separate content")))
            with self.assertRaises(ValueError):
                self.preview("delete", sources=self.live())
            self.assertEqual(self.confirm(plan), {"action":"deleted"})
            self.assertEqual(self.confirm(plan), {"action":"deleted"})
            self.assertEqual(len(self.live()), 1)
            self.assertFalse(self.live().keys() & sources.keys())
            self.assertEqual(self.app.call("archives", {})["results"], archives)
            db = server.SQLiteBackend(self.cfg)
            if db.fts:
                with closing(db._connect()) as conn:
                    self.assertEqual(conn.execute("SELECT count(*) FROM docs_fts WHERE docs_fts MATCH 'UniqueNeedle'").fetchone()[0], 0)

    def test_delete_rechecks_version_inside_transaction(self):
        self.confirm(self.preview("create", draft=draft()))
        plan = self.preview("delete", sources=self.live())
        db = server.SQLiteBackend(self.cfg)
        with closing(db._connect()) as conn, conn:
            conn.execute("UPDATE docs SET content=content||' changed'")
        with self.assertRaises(console.Issue):
            self.confirm(plan)
        self.assertEqual(len(self.live()), 1)
        self.assertFalse(self.app.call("archives", {})["results"])

    def test_scope_locked_for_sources_archive_jobs_and_exports(self):
        with mock.patch("server.WeKnoraBackend", side_effect=AssertionError):
            db = server.SQLiteBackend(self.cfg)
            other = server._draft({**draft("Unrelated", "beta-only"), "scope":"beta"}, "en")
            key, _ = db.create_doc(other["title"],server._draft_body(other,"2026-12-13"))
            rev = server._revision(db.read_active(key))
            with self.assertRaises(console.Issue):
                self.preview("archive", sources={key:rev})
            with self.assertRaises(console.Issue):
                self.preview("delete", sources={key:rev})
            with self.assertRaises(console.Issue):
                self.app.call("editor", {"doc_id":key,"revision":rev})
            self.confirm(self.preview("create", draft=draft()))
            self.confirm(self.preview("edit", sources=self.live(), draft=draft(content="Latest")))
            self.confirm(self.preview("report"))
            job = self.confirm(self.preview("queue", task="check release"))
            server._run_pending_generation(self.cfg)
            result = self.app.call("job", {"job_id":job["job_id"]})
            self.assertNotIn("beta-only", json.dumps(result))
            self.assertNotIn("catalog_total", result["scan"])
            export = self.confirm(self.preview("backup"))
            status = self.app.call("operations", {})
            self.assertEqual(status["report"]["matching_scope"], 1)
            self.assertEqual(status["jobs"][0]["status"], "complete")
            with self.assertRaises(ValueError):
                self.app.call("download", {"filename":"../live.db"})
            with self.app.call("download", {"filename":export["filename"]}) as f:
                self.assertNotIn(b"beta-only", f.read())
                with server._sqlite_memory_snapshot(Path(f.name), 1) as snap:
                    for table in ("docs","memory_archive"):
                        self.assertEqual(snap.execute("SELECT count(*) FROM "+table).fetchone()[0], 1)
            other_app = console.Console(server, {**self.cfg,"MEMORY_PROJECT_SCOPE":"beta"},writable=True)
            with self.assertRaises(console.Issue):
                other_app.call("job", {"job_id":job["job_id"]})
            with self.assertRaises(ValueError):
                other_app.call("download", {"filename":export["filename"]})
            self.assertFalse(other_app.call("archives", {})["results"])
            row = self.app.call("archives", {})["results"][0]
            with self.assertRaises(console.Issue):
                other_app.call("archived", {"archive_id":row["archive_id"],"revision":row["revision"]})

    def test_remote_delete_rechecks_original_and_does_not_retry_unknown_result(self):
        api = KnowledgeFixture()
        self.cfg = dict(MEMORY_BACKEND="weknora", WEKNORA_BASE_URL="https://example.invalid",
                        WEKNORA_KB_ID="active", MEMORY_PROJECT_SCOPE="alpha",
                        MEMORY_ARCHIVE_STATE_PATH=str(self.root / "receipts"))
        with mock.patch.dict(sys.modules, {"sqlite3":None, "_sqlite3":None}), \
                mock.patch("server.api_request", side_effect=api) as request:
            self.restart()
            self.confirm(self.preview("create", draft=draft()))
            plan = self.preview("delete", sources=self.live())
            key = next(iter(self.live()))
            api.docs[key]["metadata"]["content"] += " changed"
            with self.assertRaises(console.Issue):
                self.confirm(plan)
            self.assertIn(key, api.docs)
            calls = []
            def ambiguous(cfg, method, path, **kwargs):
                if method == "DELETE":
                    calls.append(kwargs["retry"])
                    raise OSError()
                return api(cfg, method, path, **kwargs)
            plan = self.preview("delete", sources=self.live())
            request.side_effect = ambiguous
            for _ in range(2):
                with self.assertRaises(console.Issue):
                    self.confirm(plan)
            self.assertEqual(calls, [False])
            request.side_effect = api
            self.assertEqual(self.confirm(self.preview("delete", sources=self.live())), {"action":"deleted"})
            self.assertFalse(api.docs)

    def test_remote_without_sqlite_retry_after_restart_archive_restore_export(self):
        api = KnowledgeFixture()
        self.cfg = dict(MEMORY_BACKEND="weknora", WEKNORA_BASE_URL="https://example.invalid",
                        WEKNORA_KB_ID="active", MEMORY_PROJECT_SCOPE="alpha", BACKUP_DIR=str(self.root),
                        MEMORY_ARCHIVE_STATE_PATH=str(self.root / "receipts"),MEMORY_JOB_DIR=str(self.root))
        with mock.patch.dict(sys.modules,{"sqlite3":None,"_sqlite3":None}), \
                mock.patch("server.api_request",side_effect=api), \
                mock.patch("server.SQLiteBackend",side_effect=AssertionError):
            self.restart()
            self.assertFalse(self.app.call("session", {})["archive"])
            self.confirm(self.preview("create",draft=draft()))
            with self.assertRaises(console.Issue):
                self.preview("archive",sources=self.live())
            self.cfg["WEKNORA_ARCHIVE_KB_ID"]="archive"
            self.restart()
            sources = self.live()
            preview = self.preview("edit",sources=sources,draft=draft(content="Remote change"))
            api.indexed = False
            self.assertEqual(self.confirm(preview)["action"],"pending")
            self.assertEqual(len(self.live()), 2)
            other = console.Console(server, {**self.cfg,"MEMORY_PROJECT_SCOPE":"beta"}, writable=True)
            self.assertFalse(other.call("operations", {})["pending"])
            with self.assertRaises(console.Issue):
                other.call("prepare", {"operation":"resume","resume_id":preview["ticket"]})
            with self.assertRaises(console.Issue):
                other.call("editor", {"doc_id":next(iter(sources)),"revision":next(iter(sources.values()))})
            self.restart()
            pending = self.app.call("operations", {})["pending"][0]
            self.assertEqual(pending["operation"], "edit")
            api.indexed = True
            again = self.preview("resume",resume_id=pending["resume_id"])
            self.assertEqual(self.confirm(again)["action"],"updated")
            self.assertFalse(self.app.call("operations", {})["pending"])
            self.assertEqual(len(self.live()), 1)
            self.assertEqual(api.serial,3)
            self.confirm(self.preview("archive",sources=self.live()))
            self.assertFalse(self.live())
            self.confirm(self.restore(self.app.call("archives", {})["results"][0]))
            self.assertEqual(len(self.live()), 1)
            self.confirm(self.preview("report"))
            job = self.confirm(self.preview("queue", task="remote"))
            server._run_pending_generation(self.cfg)
            self.assertEqual(self.app.call("job", {"job_id":job["job_id"]})["scope"], "alpha")
            self.assertEqual(self.app.call("operations", {})["report"]["matching_scope"], 1)
            export = self.confirm(self.preview("backup"))
            with self.app.call("download", {"filename":export["filename"]}) as f, zipfile.ZipFile(f) as bundle:
                manifest = json.loads(bundle.read("manifest.json"))
                self.assertEqual(len(manifest),1)
                self.assertIn(b"Scope: alpha",bundle.read(manifest[0]["file"]))
            self.assertFalse(list(self.root.rglob("*.db")))


class KnowledgeFixture:
    def __init__(self):
        self.docs = {}
        self.serial = 0
        self.indexed = True

    def __call__(self,cfg,method,path,data=None,**kwargs):
        kb = cfg["WEKNORA_KB_ID"]
        if path == "/api/v1/knowledge-bases/archive":
            return 200, {"data":{"id":"archive"}}
        if "/knowledge?" in path:
            rows = [r for r in self.docs.values() if r["knowledge_base_id"] == kb]
            return 200, {"data":rows,"total":len(rows)}
        if path.endswith("/knowledge/manual"):
            self.serial += 1
            key = str(self.serial)
            self.docs[key] = dict(id=key, title=data["title"], channel=data["channel"],
                                  metadata={"content":data["content"]}, knowledge_base_id=kb,
                                  created_at="2026-12-13",parse_status="completed")
            return 200, {"data":{"id":key}}
        if path.endswith("/hybrid-search"):
            hits = [{"knowledge_id":k} for k,v in self.docs.items() if v["knowledge_base_id"]==kb]
            return 200, {"data":hits if self.indexed else []}
        if path.startswith("/api/v1/knowledge/"):
            key = path.split("/")[-1]
            if key not in self.docs:
                return 404, {}
            if method == "DELETE":
                del self.docs[key]
                return 200, {}
            return 200, {"data":self.docs[key]}
        raise AssertionError(path)
