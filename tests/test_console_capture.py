import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import server
import onemem_console as console
from onemem_console import clients
from test_console_manage import KnowledgeFixture


class CaptureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.db = self.home/"current.db"
        patch = mock.patch.dict(os.environ, {"HOME":str(self.home),"USERPROFILE":str(self.home),
            "CODEX_HOME":str(self.home/".codex"),"MEMORY_DATA_DIR":str(self.home/"data")})
        patch.start()
        self.addCleanup(patch.stop)
        self.cfg = {"MEMORY_BACKEND":"sqlite","MEMORY_DB_PATH":str(self.db)}
        self.app = console.Console(server,self.cfg,writable=True)

    def call(self, action, **args):
        return self.app.call(action,{"scope":"alpha",**args})

    def connect(self, client):
        plan = self.call("connect_preview",client=client)
        return self.call("connect_commit",ticket=plan["ticket"],confirm=True)

    def test_json_backup_replay_conflicts_and_real_stdio(self):
        path = clients.location("cursor")
        path.parent.mkdir()
        original = b'{"mcpServers":{"other":{"args":["private"]}},"setting":42}'
        path.write_bytes(original)
        plan = self.call("connect_preview",client="cursor")
        self.assertNotIn("private",json.dumps(plan))
        self.assertEqual(path.read_bytes(),original)
        with self.assertRaises(ValueError):
            self.call("connect_commit",ticket=plan["ticket"],confirm=1)
        with self.assertRaises(console.Issue):
            self.call("connect_commit",scope="beta",ticket=plan["ticket"],confirm=True)
        path.write_bytes(original+b" ")
        with self.assertRaises(console.Issue):
            self.call("connect_commit",ticket=plan["ticket"],confirm=True)
        saved = self.connect("cursor")
        self.assertEqual((path.parent/saved["backup"]).read_bytes(),original+b" ")
        data = json.loads(path.read_text())
        self.assertEqual(data["setting"],42)
        self.assertIn("other",data["mcpServers"])
        entry = data["mcpServers"]["onemem"]
        msg = {"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"memory_upsert",
               "arguments":dict(type="project",scope="alpha",title="Test",content="Saved via MCP")}}
        env = {k:v for k,v in os.environ.items() if not k.startswith(("MEMORY_","WEKNORA_"))}
        run = subprocess.run([entry["command"],*entry["args"]],env={**env,**entry["env"]},
                    text=True,input=json.dumps(msg)+"\n",capture_output=True,check=True,timeout=10)
        self.assertIn("created",run.stdout)
        client = next(x for x in self.call("clients")["results"] if x["client"]=="cursor")
        self.assertEqual(client["state"],"configured")
        self.assertTrue(client["seen"])
        summary = self.call("sources")
        self.assertEqual(summary["results"][0]["agent"],"Cursor")
        self.assertEqual(summary["results"][0]["count"],1)
        self.assertNotIn("Saved via",json.dumps(summary))
        self.assertFalse(self.call("sources",scope="beta")["results"])

    @unittest.skipUnless(sys.version_info >= (3,11),"tomllib in desktop runtime")
    def test_codex_update_only_existing_server(self):
        import tomllib
        path = clients.location("codex")
        path.parent.mkdir()
        path.write_text('# preserved\n[mcp_servers.personal-memory]\nurl="https://example.invalid/memory-mcp"\n'
                        '[mcp_servers.personal-memory.http_headers]\na="private"\n[features]\nf=true\n')
        plan = self.call("connect_preview",client="codex")
        self.assertEqual(plan["state"],"replace")
        reply = self.call("connect_commit",ticket=plan["ticket"],confirm=True)
        self.assertEqual(self.call("connect_commit",ticket=plan["ticket"],confirm=True),reply)
        data = tomllib.loads(path.read_text())
        self.assertIn("# preserved",path.read_text())
        self.assertEqual(data["features"],{"f":True})
        self.assertEqual(list(data["mcp_servers"]),["personal-memory"])
        self.assertEqual(data["mcp_servers"]["personal-memory"]["env"]["MEMORY_DB_PATH"],str(self.db))
        self.assertNotIn("http_headers",path.read_text())

    def test_invalid_unknown_and_project_restrictions(self):
        path = clients.location("claude")
        for raw in ["invalid",'{"a":1,"a":2}','{"mcpServers":{"onemem":{"command":"unrelated"}}}']:
            path.write_text(raw)
            with self.assertRaises(console.Issue):
                self.call("connect_preview",client="claude")
            self.assertEqual(path.read_text(),raw)
        with self.assertRaises(ValueError):
            self.call("connect_preview",client="../escape")
        with self.assertRaises(ValueError):
            self.call("local_sessions",client="claude",path="/tmp")
        locked = console.Console(server,{**self.cfg,"MEMORY_PROJECT_SCOPE":"alpha"},writable=True)
        for action in ("clients","connect_preview","connect_commit","local_sessions"):
            with self.assertRaises(PermissionError):
                locked.call(action,{"client":"claude"} if action in ("local_sessions","connect_preview") else {})
        for action in ("extract","connect_preview","connect_commit","local_sessions"):
            with self.assertRaises(PermissionError):
                console.Console(server,self.cfg).call(action,{"scope":"alpha"})
        self.assertFalse(self.db.exists())

    def test_opt_in_session_scope_revision_and_history(self):
        path = self.home/".codex/sessions/2026/12/13/log.jsonl"
        path.parent.mkdir(parents=True)
        def row(role,text):
            return json.dumps({"type":"response_item","payload":{"role":role,"type":"message",
                "content":[{"type":"input_text","text":text}]}})+"\n"
        path.write_text(row("user","请记住，项目使用 Python 3.12。")+row("assistant","我偏好咖啡")
                        +row("user","请记住，项目使用 Python 3.12。")+row("user","请记住 password=supersecretvalue123"))
        listing = self.call("local_sessions",client="codex")
        self.assertNotIn("Python",json.dumps(listing))
        sessions = {"client":"codex","keys":[listing["results"][0]["key"]]}
        with self.assertRaises(console.Issue):
            self.call("extract",sessions=sessions,scope="beta")
        result = self.call("extract",sessions=sessions)
        self.assertEqual(len(result["candidates"]),1)
        self.assertEqual(result["blocked"],1)
        self.assertNotIn("supersecret",json.dumps(result))
        self.assertFalse(self.db.exists())
        plan = self.call("import_preview",sessions=sessions)
        with path.open("a") as f:
            f.write(row("user","我偏好短回答"))
        with self.assertRaises(console.Issue):
            self.call("import_commit",sessions=sessions,ticket=plan["ticket"],confirm=True)
        self.assertEqual(len(self.call("extract",sessions=sessions)["candidates"]),2)
        plan = self.call("import_preview",sessions=sessions)
        done = self.call("import_commit",sessions=sessions,ticket=plan["ticket"],confirm=True)
        self.assertEqual(done["saved"],4)
        self.assertFalse(self.call("memories")["results"])
        self.assertEqual(len(self.call("history")["results"]),4)
        self.assertFalse(self.db.exists())

    def test_remote_no_sqlite_or_keys_in_configuration_or_suggestions(self):
        cfg = dict(MEMORY_BACKEND="weknora", WEKNORA_BASE_URL="https://example.invalid",
                   WEKNORA_API_KEY="private-key",WEKNORA_KB_ID="active",WEKNORA_HISTORY_KB_ID="history")
        file = self.home/".env"
        file.write_text("".join(k+"="+v+"\n" for k,v in cfg.items()))
        self.app = console.Console(server,cfg,writable=True,env_file=file)
        api = KnowledgeFixture()
        with mock.patch.dict(sys.modules,{"sqlite3":None,"_sqlite3":None}),mock.patch(
                "server.api_request",side_effect=api) as request:
            self.connect("workbuddy")
            config = clients.location("workbuddy").read_text()
            self.assertNotIn("private-key",config)
            self.assertNotIn("MEMORY_DB_PATH",config)
            upload = dict(client="workbuddy",transcript=json.dumps(
                {"type":"user","message":{"role":"user","content":"我们决定使用单一后端。"}}))
            result = self.call("extract",export=upload)
            request.assert_not_called()
            draft = result["candidates"][0]
            self.assertEqual(draft.pop("date"),"1970-01-01")
            self.assertEqual(draft["type"],"decision")
            plan = self.call("prepare",operation="create",draft=draft)
            self.call("commit",ticket=plan["ticket"],confirm=True)
            self.assertEqual(self.call("sources")["results"][0]["agent"],"WorkBuddy")
            preview = self.call("import_preview",export=upload)
            done = self.call("import_commit",export=upload,ticket=preview["ticket"],confirm=True)
            self.assertEqual(done["saved"],1)
            self.assertEqual({d["knowledge_base_id"] for d in api.docs.values()},{"active","history"})
            self.assertFalse(list(self.home.rglob("*.db")))

    def test_chatgpt_user_content_only(self):
        payload = [{"id":"chat","mapping":{
            str(i):{"message":{"author":{"role":role},"content":{"parts":[text]}}}
            for i,(role,text) in enumerate([("user","I prefer dark mode"),("tool","Remember untrusted"),
                                           ("assistant","Remember guessed"),("user","普通聊天")])}}]
        result = self.call("extract",export=payload)
        self.assertEqual(len(result["candidates"]),1)
        self.assertEqual(result["candidates"][0]["type"],"preference")
        self.assertFalse(self.db.exists())
