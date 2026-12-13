import json
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import server
import onemem_console as console
from test_console_manage import KnowledgeFixture


def document(name, text, kind="decision", scope="alpha", previous=""):
    draft = server._draft(dict(title=name, content=text, scope=scope, type=kind), "en")
    body = server._draft_body(draft, "2026-12-13")
    if previous:
        body = body.replace(" | Updated:", f" | Supersedes: {previous} | Updated:")
    return draft["title"], body


def export():
    return [{"id":"chat","title":"Plan","mapping":{
        "root":{"message":None},
        "n":{"parent":"root","message":{"author":{"role":"user"},"create_time":"2025-01-02",
                                        "content":{"parts":["History evidence"]}}},
        "branch":{"parent":"n","message":{"content":"Alternative answer"}},
        "blocked":{"message":{"content":"password=supersecretvalue123"}}
    }}]


class ExploreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.cfg = dict(MEMORY_BACKEND="sqlite", MEMORY_DB_PATH=str(self.path/"active.db"),
                        MEMORY_JOB_DIR=temp.name, MEMORY_PROJECT_SCOPE="alpha")
        self.app = console.Console(server, self.cfg, writable=True)

    def insert(self, rows):
        db = server.SQLiteBackend(self.cfg)
        with closing(db._connect()) as conn, conn:
            for key, (title, body) in rows.items():
                db._insert_doc(conn, key, title, body)
        return db

    def test_graph_enforces_scope_depth_and_pinned_backend(self):
        self.insert({"a":document("A","Related-Memory: follows b\nRelated-Memory: follows foreign"),
                     "b":document("B","Related-Memory: depends_on c"),"c":document("C","Detail"),
                     "foreign":document("Other","Private",scope="beta")})
        with mock.patch("server.load_config",side_effect=AssertionError),mock.patch("server.api_request",side_effect=AssertionError):
            graph = self.app.call("graph", {"root_ids":["a"],"depth":1})
            self.assertEqual([r["doc_id"] for r in graph["nodes"]], ["a","b"])
            self.assertNotIn("foreign",json.dumps(graph))
            self.assertEqual(len(self.app.call("graph", {"root_ids":["a"],"depth":2})["edges"]),2)
            with self.assertRaises(ValueError):
                self.app.call("graph", {"root_ids":["a"],"depth":4})

    def test_timeline_paged_archive_and_explicit_lineage(self):
        rows = {"old":document("Before","old content"),"new":document("After","current",previous="old"),
                "other":document("Other","private",scope="beta"),"info":document("Ignore","info","project")}
        rows.update({str(i):document("Same","independent") for i in range(27)})
        db = self.insert(rows)
        db.archive_active(None,server.archive_log(db),"old",server._revision(db.read_active("old")))
        first = self.app.call("timeline",{})
        self.assertTrue(first["next_cursor"])
        with self.assertRaises(ValueError):
            self.app.call("memories",{"cursor":first["next_cursor"]})
        second = self.app.call("timeline",{"cursor":first["next_cursor"]})
        items = first["results"]+second["results"]
        self.assertEqual(len(items),29)
        self.assertNotIn("private",json.dumps(items))
        previous = next(r for r in items if r.get("archive_id")=="old")
        latest = next(r for r in items if r.get("doc_id")=="new")
        self.assertEqual(latest["previous"],previous["event"])
        self.assertEqual(sum("previous" in r for r in items),1)

    def test_readonly_or_wrong_target_never_imports(self):
        readonly = console.Console(server,self.cfg)
        with self.assertRaises(PermissionError):
            readonly.call("import_preview",{"export":export()})
        self.assertFalse(readonly.call("history",{})["results"])
        self.assertFalse(list(self.path.iterdir()))
        invalid = console.Console(server,{**self.cfg,"MEMORY_HISTORY_DB_PATH":self.cfg["MEMORY_DB_PATH"]},writable=True)
        self.assertFalse(invalid.call("session",{})["history"])
        with self.assertRaises(console.Issue):
            invalid.call("import_preview",{"export":export()})
        with self.assertRaises(console.Issue):
            self.app.call("import_preview",{"export":[{"id":"broken"}]})
        self.assertFalse(list(self.path.iterdir()))

    def import_and_check(self):
        payload = export()
        plan = self.app.call("import_preview",{"export":payload})
        self.assertEqual((plan["messages"],plan["chunks"],plan["blocked"]),(3,2,1))
        self.assertNotIn("supersecret",str(plan))
        self.assertNotIn("History evidence",str(self.app.management.plans))
        args = {"export":payload,"ticket":plan["ticket"],"confirm":True}
        with self.assertRaises(ValueError):
            self.app.call("commit",{"ticket":plan["ticket"],"confirm":True})
        changed = export()
        changed[0]["title"]="Changed"
        with self.assertRaises(console.Issue):
            self.app.call("import_commit",{**args,"export":changed})
        with self.assertRaises(ValueError):
            self.app.call("import_commit",{**args,"confirm":False})
        outcome = self.app.call("import_commit",args)
        self.assertEqual(outcome["saved"],2)
        self.assertEqual(self.app.call("import_commit",args),outcome)
        new = self.app.call("import_preview",{"export":payload})
        self.assertEqual(self.app.call("import_commit",{**args,"ticket":new["ticket"]})["reused"],2)
        result = self.app.call("history",{"query":"History evidence"})
        self.assertEqual(result["last_import"]["blocked"],1)
        row, = result["results"]
        self.assertEqual(row["role"],"user")
        self.assertEqual(row["updated_at"],"2025-01-02")
        original = {"doc_id":row["doc_id"],"revision":row["revision"]}
        self.assertIn("History evidence",self.app.call("history_source",original)["content"])
        self.assertEqual(self.app.call("history_source",{**original,"revision":"0"*64})["status"],"changed")
        other = console.Console(server,{**self.app.cfg,"MEMORY_PROJECT_SCOPE":"beta"})
        self.assertNotIn("last_import",other.call("history",{}))
        self.assertFalse(other.call("history",{})["results"])
        self.assertEqual(other.call("history_source",original)["status"],"not_found")

    def test_sqlite_import_preview_and_replay_no_active_store(self):
        with mock.patch("server.api_request",side_effect=AssertionError):
            self.import_and_check()
            self.assertFalse(Path(self.cfg["MEMORY_DB_PATH"]).exists())
            self.assertFalse(self.app.call("memories",{})["results"])

    def test_remote_history_only_and_graph_without_sqlite(self):
        cfg = dict(MEMORY_BACKEND="weknora",WEKNORA_BASE_URL="https://example.invalid",WEKNORA_KB_ID="active",
                   WEKNORA_HISTORY_KB_ID="history",WEKNORA_ARCHIVE_KB_ID="archive",MEMORY_JOB_DIR=str(self.path),
                   MEMORY_ARCHIVE_STATE_PATH=str(self.path/"log"),MEMORY_PROJECT_SCOPE="alpha")
        api = KnowledgeFixture()
        with mock.patch.dict(sys.modules,{"sqlite3":None,"_sqlite3":None}),mock.patch("server.api_request",side_effect=api) as calls:
            self.app = console.Console(server,cfg,writable=True)
            self.import_and_check()
            self.assertEqual({call.args[0]["WEKNORA_KB_ID"] for call in calls.call_args_list},{"history"})
            self.assertEqual(api.serial,2)
            for key,content in (("a","Related-Memory: depends_on b"),("b","Proof")):
                title,body = document(key,content)
                api.docs[key] = dict(id=key,title=title,metadata={"content":body},knowledge_base_id="active")
            self.assertEqual(len(self.app.call("graph",{"root_ids":["a"]})["edges"]),1)
            self.assertEqual(len(self.app.call("timeline",{})["results"]),2)
            self.assertFalse(list(self.path.rglob("*.db")))

    def test_history_scope_and_cursor_bound_to_query(self):
        app = console.Console(server,{k:v for k,v in self.cfg.items() if k!="MEMORY_PROJECT_SCOPE"},writable=True)
        payload = [{"id":"one","messages":[{"id":str(i),"content":"Evidence "+str(i)} for i in range(25)]}]
        plan = app.call("import_preview",{"scope":"alpha","export":payload})
        args = {"scope":"alpha","ticket":plan["ticket"],"export":payload,"confirm":True}
        with self.assertRaises(console.Issue):
            app.call("import_commit",{**args,"scope":"beta"})
        app.call("import_commit",args)
        query = {"scope":"alpha","query":"Evidence"}
        first = app.call("history",query)
        self.assertEqual(len(first["results"]),24)
        page = {**query,"cursor":first["next_cursor"]}
        self.assertEqual(len(app.call("history",page)["results"]),1)
        for override in ({"scope":"beta"},{"query":"other"}):
            with self.assertRaises(ValueError):
                app.call("history",{**page,**override})
