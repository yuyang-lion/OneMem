import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import server
import onemem_console as console
from test_console import draft
from test_console_manage import KnowledgeFixture


class ProjectPickerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = mock.patch.dict(os.environ, MEMORY_DATA_DIR=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.cfg = dict(MEMORY_BACKEND="sqlite",MEMORY_DB_PATH=str(self.root/"active.db"))
        self.app = console.Console(server,self.cfg,writable=True)

    def change(self, operation, scope="global", **args):
        return self.app.call("project_change",dict(operation=operation,scope=scope,**args))

    def rows(self):
        data = self.app.call("projects",dict(scope="global"))
        self.assertFalse(data["partial"])
        return {r["scope"]:r for r in data["results"]}

    def test_empty_persistent_recent_reserved_and_target_partition(self):
        with mock.patch("server.WeKnoraBackend",side_effect=AssertionError):
            for name in ("Alpha", "研发", "mobile"):
                self.change("create",name=name)
            with self.assertRaises(console.Issue):
                self.change("select","unknown")
            self.change("select","研发")
            self.app = console.Console(server,self.cfg,writable=True)
            self.assertEqual(self.app.call("session",{})["scope"],"研发")
            self.assertEqual(list(self.rows()),["研发","mobile","Alpha"])
            for name in ("alpha"," Ａlpha ", "global","全局记忆","全部范围","|","", "x\ny"):
                with self.assertRaises(ValueError):
                    self.change("create",name=name)
            explicit = console.Console(server,self.cfg,"Alpha")
            self.assertEqual(explicit.call("session",{})["scope"],"Alpha")
            self.assertFalse((self.root/"active.db").exists())
            self.app = console.Console(server,{**self.cfg,"MEMORY_DB_PATH":str(self.root/"other.db")})
            self.assertFalse(self.rows())
            self.assertEqual(self.app.call("session",{})["scope"],"")

    def test_session_and_write_boundary(self):
        self.change("create",name="invisible")
        app = console.Console(server,{**self.cfg,"MEMORY_PROJECT_SCOPE":"alpha"},writable=True)
        self.assertNotIn("invisible", json.dumps(app.call("session",{})))
        for op,args in [("projects",{}),("project_change",{"operation":"create","name":"other"})]:
            with self.assertRaises(PermissionError):
                app.call(op,args)
        self.app = console.Console(server,self.cfg)
        self.assertIn("invisible",self.rows())
        for op in ("create","rename","remove","select","restore"):
            with self.assertRaises(PermissionError):
                self.change(op)
        self.app = console.Console(server,self.cfg,writable=True)
        with self.assertRaises(ValueError):
            self.change("create",name="b",file="arbitrary")
        for op in ("rename","remove","restore"):
            with self.assertRaises(ValueError):
                self.change(op,version="x",confirm=True)

    def test_directory_includes_unloaded_archive_and_history_only(self):
        be = server.SQLiteBackend(self.cfg)
        title,body=draft("long-tags","Large","body")
        be.create_doc(title,body.replace("Tags: []",'Tags: ["'+'x'*3000+'"]'))
        for n in range(console.PAGE+1):
            be.create_doc(*draft("live-"+str(n),"Project","body"))
        key,_ = be.create_doc(*draft("old","Archive","body"))
        be.archive_doc(key)
        be.delete_doc(key)
        server.SQLiteBackend(server._history_config(self.cfg)).create_doc(*draft("chat","History","body"))
        rows = self.rows()
        self.assertEqual(len(rows),console.PAGE+4)
        self.assertEqual(rows["chat"]["history"],1)
        self.assertEqual(rows["old"]["archive"],1)
        self.assertNotIn("body",json.dumps(rows))
        self.change("select","old")
        self.assertEqual(self.app.call("session",{})["scope"],"old")

    def test_rename_remove_recover_and_stale_confirmation(self):
        self.change("create",name="alpha")
        original = self.rows()["alpha"]
        self.change("rename","alpha",name="产品",version=original["version"])
        with self.assertRaises(console.Issue):
            self.change("create",name="alpha")
        with self.assertRaises(console.Issue):
            self.change("create",name="产品")
        self.assertEqual(self.app.call("session",{})["project_names"],{"alpha":"产品"})
        updated = self.rows()["alpha"]
        be = server.SQLiteBackend(self.cfg)
        key,_ = be.create_doc(*draft("alpha","Test","Keep me"))
        with self.assertRaises(console.Issue):
            self.change("remove","alpha",version=updated["version"],confirm=True)
        version = self.rows()["alpha"]["version"]
        with self.assertRaises(ValueError):
            self.change("remove","alpha",version=version,confirm=1)
        self.change("remove","alpha",version=version,confirm=True)
        removed = self.rows()["alpha"]
        self.assertTrue(removed["removed"])
        self.assertIn("Keep me",be.read_active(key)["content"])
        with self.assertRaises(console.Issue):
            self.change("select","alpha")
        self.change("restore","alpha",version=removed["version"])
        self.assertFalse(self.rows()["alpha"]["removed"])
        self.change("create",name="empty")
        self.change("remove","empty",version=self.rows()["empty"]["version"],confirm=True)
        self.assertNotIn("empty",self.rows())

    def test_remote_has_no_sqlite_dependency_and_reads_only_configured_kbs(self):
        cfg=dict(MEMORY_BACKEND="weknora",WEKNORA_BASE_URL="https://example.invalid",WEKNORA_KB_ID="active",
                 WEKNORA_ARCHIVE_KB_ID="arc",WEKNORA_HISTORY_KB_ID="hist")
        api = KnowledgeFixture()
        for kb in ("active","arc","hist","foreign"):
            title,body=draft(kb,"Sample","private")
            if kb=="arc":
                body=json.dumps({"title":title,"content":body})
                title=server.ARCHIVE_PREFIX+" old "+title
            api.docs[kb]={"id":kb,"knowledge_base_id":kb,"title":title,"metadata":{"content":body}}
        with mock.patch.dict(sys.modules,{"sqlite3":None,"_sqlite3":None}), \
                mock.patch("server.SQLiteBackend",side_effect=AssertionError), \
                mock.patch("server.api_request",side_effect=api) as request:
            self.app=console.Console(server,cfg,writable=True)
            self.change("create",name="New")
            self.assertEqual(set(self.rows()),{"active","arc","hist","New"})
            self.assertEqual(self.rows()["arc"]["archive"],1)
            self.assertEqual(self.rows()["hist"]["history"],1)
            self.assertTrue(all(call.args[1]=="GET" for call in request.call_args_list))
            self.app=console.Console(server,cfg,writable=True)
            self.assertEqual(self.app.call("session",{})["scope"],"New")
            request.side_effect=TimeoutError()
            self.assertTrue(self.app.call("projects",{"scope":"global"})["partial"])
            with self.assertRaises(console.Issue):
                self.change("create",name="unsafe")
            self.assertFalse(list(self.root.rglob("*.db")))
