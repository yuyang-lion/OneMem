import io
import json
import sys
import tempfile
import time
import unittest
from contextlib import closing, redirect_stderr
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import server
import onemem_console as console


def draft(scope, title, body, kind="project"):
    item = server._draft(dict(type=kind, scope=scope, title=title, content=body), "en")
    return item["title"], server._draft_body(item, "2026-12-13")


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "active.db"
        self.cfg = {"MEMORY_BACKEND": "sqlite", "MEMORY_DB_PATH": str(self.path),
                    "MEMORY_MCP_TOKEN": "private-token", "MEMORY_PROJECT_SCOPE": "alpha"}
        self.app = console.Console(server, self.cfg)

    def populate(self):
        db = server.SQLiteBackend(self.cfg)
        with closing(db._connect()) as conn, conn:
            for key, scope, title, body in [
                ("a", "alpha", "Release", "Deploy safely " * 150),
                ("b", "beta", "Private beta title", "Private beta text"),
                ("c", "alpha", "Checklist", "Deploy safely " * 150),
            ]:
                db._insert_doc(conn, key, *draft(scope, title, body))
        return db

    def test_empty_read_only_console_does_not_initialize_sqlite(self):
        with mock.patch("server.WeKnoraBackend", side_effect=AssertionError):
            for method in ("memories", "review", "brief", "search"):
                self.app.call(method, {"query": "x"} if method == "search" else {})
        self.assertFalse(self.path.exists())

    def test_restricted_session_no_cross_project_or_passthrough(self):
        self.populate()
        for action in console.FIELDS:
            with self.assertRaises(ValueError):
                self.app.call(action, {"backend": "weknora"})
            if action != "session":
                with self.assertRaises(PermissionError):
                    self.app.call(action, {"scope": "beta"})
        for name in ("memory_upsert", "memory_archive_commit", "import", "tools/call"):
            with self.assertRaises(ValueError):
                self.app.call(name, {})
        with self.assertRaises(ValueError):
            self.app.call("search", {"query": "deploy", "semantic": True})
        self.assertEqual(self.app.call("source", {"doc_id": "b", "revision": "0"*64})["status"], "not_found")
        for action in ("session", "brief", "review", "memories", "search"):
            payload = self.app.call(action, {"query": "deploy"} if action == "search" else {})
            for field in ("beta", "private-token", "active.db", "catalog_total"):
                self.assertNotIn(field, json.dumps(payload))

    def test_matches_mcp_and_binds_version_during_continuation(self):
        db = self.populate()
        before = self.path.read_bytes()
        args = {"scope": "alpha", "query": "deploy"}
        actual = self.app.call("search", args)
        self.assertEqual(actual["results"], server._scoped_search(args, cfg=self.cfg)["results"])
        self.assertEqual(self.app.call("brief", {})["sections"],
                         server.tool_get_project_brief({"scope":"alpha"}, cfg=self.cfg)["sections"])
        record = actual["results"][0]
        request = {k:record[k] for k in ("doc_id", "revision")}
        first = self.app.call("source", request)
        self.assertIsNotNone(first["next_offset"])
        self.assertEqual(self.path.read_bytes(), before)
        with closing(db._connect()) as conn, conn:
            conn.execute("UPDATE docs SET content=content||'changed' WHERE id=?", (record["doc_id"],))
        self.assertEqual(self.app.call("source", {**request, "offset":first["next_offset"]})["status"], "changed")

    def test_catalog_scope_and_filter_bound_pagination(self):
        self.populate()
        with mock.patch.object(console, "PAGE", 1):
            page = self.app.call("memories", {})
            self.assertEqual(len(page["results"]), 1)
            next_args = {"cursor":page["next_cursor"]}
            last = self.app.call("memories", next_args)
            self.assertIsNone(last["next_cursor"])
            self.assertNotEqual(page["results"], last["results"])
            for args in ({**next_args, "type":"decision"}, {"cursor":"junk"}, {**next_args, "query":"test"}):
                with self.assertRaises(ValueError):
                    self.app.call("memories", args)
            self.assertEqual(len(self.app.call("memories", {"query":"RELEASE"})["results"]), 1)
            self.assertEqual(self.app.call("memories", {"type":"decision"})["results"], [])
            shared = console.Console(server, {**self.cfg, "MEMORY_PROJECT_SCOPE": None})
            self.assertEqual(shared.call("memories", {"scope":"", "query":"private"})["results"][0]["scope"], "beta")

    def test_review_across_pages_carries_original_revisions(self):
        self.populate()
        with mock.patch.object(server, "REVIEW_MAX_SCAN", 2):
            first = self.app.call("review", {})
            last = self.app.call("review", {"cursor":first["next_cursor"]})
        self.assertEqual(set(last["merge_candidates"][0]["doc_ids"]), {"a","c"})
        for row in last["comparison_records"]+last["records"]:
            self.assertEqual(self.app.call("source", {"doc_id":row["doc_id"],"revision":row["revision"]})["status"], "ready")

    def test_remote_reads_and_validates_kb_without_sqlite(self):
        cfg = {"MEMORY_BACKEND":"weknora", "WEKNORA_KB_ID":"docs", "WEKNORA_API_KEY":"private-key",
               "WEKNORA_CONSOLE_URL":"https://console.example.org/", "MEMORY_PROJECT_SCOPE":"alpha"}
        app = console.Console(server, cfg)
        title, body = draft("alpha", "Remote", "Remote body")
        row = {"id":"1","title":title,"knowledge_base_id":"docs","metadata":{"content":body}}
        with mock.patch.object(server,"_sqlite_memory_snapshot",side_effect=AssertionError), mock.patch.object(
            server, "api_request", side_effect=[(200,{"data":[row],"total":1}),(200,{"data":row})]
        ) as api:
            session = app.call("session", {})
            self.assertEqual(session["console_url"], cfg["WEKNORA_CONSOLE_URL"])
            self.assertNotIn("private-key",json.dumps(session))
            item = app.call("memories", {})["results"][0]
            source = app.call("source", {"doc_id":"1","revision":item["revision"]})
            self.assertEqual(source["content"],body)
            self.assertTrue(all(request.args[1]=="GET" for request in api.call_args_list))
        for bad in ["javascript:alert(1)", "https://foo:secret@example.org/", "https://example.org/?token=test"]:
            self.assertIsNone(console._console_link(bad))
        self.assertFalse(self.path.exists())

    def test_http_read_only_auth_expiry_host_and_origin(self):
        def simulate(path, method="POST", expired=False, **override):
            handler = object.__new__(console.Handler)
            handler.server = SimpleNamespace(authority="127.0.0.1:3790",auth=b"Bearer test",app=self.app,
                                             expires=time.monotonic()+(-1 if expired else 60))
            handler.headers = Message()
            fields = {"Host":"127.0.0.1:3790", "Origin":"http://127.0.0.1:3790", "Authorization":"Bearer test",
                      "Content-Type":"application/json", "Content-Length":"2"}
            for name, value in {**fields, **override}.items():
                handler.headers[name] = value
            handler.rfile, handler.wfile = io.BytesIO(b"{}"), io.BytesIO()
            handler.requestline = method + " " + path
            handler.path,handler.request_version,handler.command=path,"HTTP/1.1",method
            getattr(handler, "do_"+method)()
            response=handler.wfile.getvalue()
            self.assertIn(b"Cache-Control: no-store",response)
            return int(response.split()[1])
        self.assertEqual(simulate("/api/session"),200)
        self.assertEqual(simulate("/api/mode"),404)
        self.assertEqual(simulate("/api/launcher"),404)
        for endpoint in console.WRITE:
            self.assertEqual(simulate("/api/"+endpoint),403)
        self.app = console.Console(server, self.cfg, writable=True)
        self.assertEqual(simulate("/api/prepare"),403)
        self.assertEqual(simulate("/api/prepare", **{"X-OneMem-CSRF":"wrong"}),403)
        self.assertEqual(simulate("/api/prepare", **{"X-OneMem-CSRF":self.app.csrf}),400)
        self.assertEqual(simulate("/api/session", Authorization="Bearer private-token"),401)
        self.assertEqual(simulate("/api/session", expired=True),401)
        self.assertEqual(simulate("/api/session", Origin="https://other.example"),403)
        self.assertEqual(simulate("/api/session", Host="other.example"),403)
        self.assertEqual(simulate("/api/memory_upsert"),404)
        self.assertEqual(simulate("/api/session","GET"),404)
        self.assertEqual(simulate("/../server.py","GET"),404)
        # A running instance must still serve its original HTML and script set
        # even after the installed files have been replaced or moved.
        with mock.patch.object(Path, "read_bytes", side_effect=FileNotFoundError):
            for path in console.ASSETS:
                self.assertEqual(simulate(path,"GET"),200)
        self.assertIn(b'src="/projects.js"',self.app.assets["/"][0])
        self.assertIn(b"function initProjects",self.app.assets["/projects.js"][0])

    def test_command_is_local_optional_and_single_project(self):
        with mock.patch.object(console,"serve",return_value=0) as serve:
            with mock.patch.object(server,"load_config",return_value=self.cfg):
                for invalid in (["--console-write"],["--http"],["--worker"],["--host","0.0.0.0"]):
                    with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                        server.main(["--console",*invalid])
            serve.assert_not_called()
            manifest = self.path.parent/"projects.json"
            manifest.write_text(json.dumps({"backend":"sqlite","projects":{"alpha":{
                "MEMORY_DB_PATH":"a.db","MEMORY_MCP_TOKEN":"a"*32}}}))
            args = ["--console","--project-config",str(manifest)]
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                server.main(args)
            self.assertEqual(server.main(args+["--project","alpha"]),0)
            self.assertEqual(serve.call_args.args[1]["MEMORY_PROJECT_SCOPE"], "alpha")

            self.assertFalse(serve.call_args.kwargs["writable"])
            self.assertEqual(server.main(["--console-write",*args[1:],"--project","alpha"]),0)
            self.assertTrue(serve.call_args.kwargs["writable"])

    def test_desktop_scoped_sessions_and_mode_rotation(self):
        host = "127.0.0.1:3790"
        desk = console.Desktop("desktop.test")
        http = SimpleNamespace(authority=host, desktop=desk, auth=None,
                               app=self.app, expires=time.monotonic()+60)

        def post(name, token="desktop.test", body=None, csrf="", origin="http://"+host):
            handler = object.__new__(console.Handler)
            handler.server = http
            handler.headers = Message()
            raw = json.dumps(body or {}).encode()
            for field, value in {"Host":host, "Origin":origin, "Authorization":"Bearer "+token,
                                 "X-OneMem-CSRF":csrf, "Content-Type":"application/json",
                                 "Content-Length":str(len(raw))}.items():
                handler.headers[field] = value
            handler.rfile, handler.wfile = io.BytesIO(raw), io.BytesIO()
            handler.path, handler.request_version, handler.command = "/api/"+name, "HTTP/1.1", "POST"
            handler.requestline = "POST " + handler.path
            handler.do_POST()
            head, payload = handler.wfile.getvalue().split(b"\r\n\r\n", 1)
            return int(head.split()[1]), json.loads(payload)

        self.assertEqual(post("launcher", "wrong")[0], 401)
        self.assertEqual(post("launcher", origin="https://other.example")[0], 403)
        self.assertEqual(post("session")[0], 401)
        start = post("launcher")[1]
        self.assertTrue(start["locked"] and start["local"])
        self.assertNotIn("private-token", json.dumps(start))
        self.assertEqual(post("mode", body={"mode":"write"})[0], 403)
        self.assertEqual(post("mode", body={"mode":"write", "scope":"beta"}, csrf=start["csrf"])[0], 400)
        read = post("mode", body={"mode":"read"}, csrf=start["csrf"])[1]
        self.assertEqual(post("mode", body={"mode":"write"}, csrf=start["csrf"])[0], 403)
        self.assertEqual(post("mode", read["token"], {"mode":"write"}, read["csrf"])[0], 401)
        self.assertEqual(post("launcher", read["token"])[0], 401)
        info = post("session", read["token"])[1]
        self.assertTrue(info["readonly"])
        self.assertNotIn("csrf", info)
        self.assertEqual(post("prepare", read["token"])[0], 403)
        old = http.app
        with mock.patch.object(Path, "read_bytes", side_effect=FileNotFoundError):
            write = post("mode", body={"mode":"write"}, csrf=read["csrf"])[1]
        self.assertIs(http.app.assets, old.assets)
        self.assertFalse(old.management.writable)
        self.assertEqual(post("session", read["token"])[0], 401)
        info = post("session", write["token"])[1]
        self.assertFalse(info["readonly"])
        self.assertEqual(info["scope"], "alpha")
        self.assertEqual(post("memories", write["token"], {"scope":"beta"})[0], 403)
        self.assertEqual(post("prepare", write["token"], csrf=read["csrf"])[0], 403)
        self.assertEqual(post("prepare", write["token"], csrf=info["csrf"])[0], 400)
        self.assertEqual(post("mode", body={"mode":"exit"}, csrf=write["csrf"])[0], 200)
        self.assertEqual(post("session", write["token"])[0], 401)
        self.assertIsNone(http.auth)
        http.expires = time.monotonic()-1
        self.assertEqual(post("launcher")[0], 401)
        self.assertEqual(post("mode", body={"mode":"write"}, csrf=desk.csrf)[0], 401)
        self.assertFalse(self.path.exists())

    def test_desktop_is_opt_in_and_uses_an_available_local_port(self):
        with mock.patch.object(console, "serve", return_value=0) as serve, \
                mock.patch.object(server, "load_config", return_value=self.cfg):
            for flags in (["--desktop","--console"], ["--desktop","--console-write"],
                          ["--desktop","--http"], ["--desktop","--host","0.0.0.0"],
                          ["--console","--no-open"]):
                with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                    server.main(flags)
            serve.assert_not_called()
            for flags, port, desktop, auto in [(["--desktop"],0,True,True),
                                                (["--desktop","--no-open"],0,True,False),
                                                (["--console"],3790,False,False)]:
                self.assertEqual(server.main(flags),0)
                self.assertEqual(serve.call_args.args[3],port)
                self.assertEqual(serve.call_args.kwargs["desktop"],desktop)
                self.assertEqual(serve.call_args.kwargs["open_browser"],auto)
                self.assertFalse(serve.call_args.kwargs["writable"])
