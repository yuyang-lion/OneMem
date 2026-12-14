"""Local memory console. Only the selected project's settings enter this process boundary."""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
import secrets
import os
import shutil
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import explore, clients, capture, projects
from .manage import Management, Issue, READ, WRITE


WRITE = {**WRITE, **projects.WRITE}
ASSETS = {"/projects.js": ("projects.js","text/javascript"), "/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/capture.js": ("capture.js", "text/javascript"),
          "/explore.js": ("explore.js", "text/javascript"),
          "/manage.js": ("manage.js", "text/javascript"),
          "/style.css": ("style.css", "text/css")}
FIELDS = {
    "clients": {"scope"}, "sources": {"scope", "cursor"},
    **projects.READ, **READ, **WRITE, **explore.FIELDS,
    "session": set(), "memories": {"scope", "cursor", "type", "query"},
    "source": {"scope", "doc_id", "revision", "offset"}, "brief": {"scope"},
    "review": {"scope", "cursor"}, "search": {"scope", "query", "type", "top_k"},
}
PAGE = 24


def _console_link(value):
    try:
        url = urlsplit(value)
        if (url.scheme in ("https", "http") and url.hostname and url.username is None
                and not url.query and not url.fragment and "\\" not in value
                and not any(ord(c) <= 32 for c in value)):
            return value
    except ValueError:
        pass
    return None


class Console:
    def __init__(self, core, cfg, initial=None, *, writable=False, reminder_dir=None, env_file=None):
        # An installer can replace the whole app directory while this process
        # still serves its original routes. Keep the matching UI for its lifetime.
        root = Path(__file__).parent
        self.assets = {url: ((root / name).read_bytes(), mime)
                       for url, (name, mime) in ASSETS.items()}
        self.core = core
        self.cfg = cfg.copy()
        self.local = core.uses_sqlite(cfg)
        self.bound = cfg.get("MEMORY_PROJECT_SCOPE")
        self.discovered_scopes = frozenset()
        self.explicit = initial is not None
        self.initial = self.bound or initial or ("" if self.local else "global")
        self.env_file = None
        if not self.local and not self.bound:
            self.env_file = (Path(env_file).resolve() if env_file else
                             next((p.resolve() for p in core.DEFAULT_ENV_PATHS if p.is_file()), None))
        self.key = secrets.token_bytes(32)
        self.csrf = secrets.token_urlsafe(32)
        self.management = Management(self, writable, reminder_dir)

    def _signature(self, action, args, cursor):
        message = json.dumps([action, args, cursor], ensure_ascii=False, sort_keys=True).encode()
        return hmac.new(self.key, message, hashlib.sha256).hexdigest()

    def call(self, action, params):
        core = self.core
        if action not in FIELDS or not isinstance(params, dict):
            raise ValueError()
        allowed = FIELDS[action]
        if action == "search" and not self.local:
            allowed = allowed | {"semantic", "rerank"}
        if params.keys() - allowed:
            raise ValueError()
        if action == "session":
            info = {"scope": self.initial, "locked": bool(self.bound), "readonly": not self.management.writable,
                    "archive": self.management.archive, "history": explore.history_settings(self) is not None,
                    "local": self.local, "version": core.VERSION}
            info.update(projects.initial(self,self.explicit))
            if self.management.writable:
                info["csrf"] = self.csrf
            if not self.local:
                info["console_url"] = _console_link(self.cfg.get("WEKNORA_CONSOLE_URL", ""))
            return info
        args = dict(params)
        scope = args.get("scope", self.bound)
        if self.bound and scope != self.bound:
            raise PermissionError()
        if not (action in ("projects","project_change","memories","clients","sources","connect_preview","connect_commit") and scope == "" and self.local):
            scope = core._project_scope(scope)
        args["scope"] = scope
        if "type" in args and (not isinstance(args["type"], str) or args["type"] not in core.TYPE_TO_PREFIX):
            raise ValueError()
        cursor = args.pop("cursor", None)
        if cursor is not None:
            if not isinstance(cursor, str) or len(cursor) > 2000:
                raise ValueError()
            cursor, _, mac = cursor.rpartition(".")
            if not cursor or not hmac.compare_digest(mac.encode(), self._signature(action, args, cursor).encode()):
                raise ValueError()
        if action in projects.READ or action in projects.WRITE:
            result = projects.call(self,action,args)
        elif action in clients.ACTIONS:
            result = clients.call(self, action, args, cursor)
        elif action in ("local_sessions", "extract"):
            result = capture.call(self, action, args)
        elif action == "graph":
            result = core.tool_graph_retrieve(args, cfg=self.cfg)
        elif action == "timeline":
            result = explore.timeline(self, scope, cursor)
        elif action in ("history", "history_source", "import_preview", "import_commit"):
            result = explore.history(self, action, args, cursor)
        elif action in WRITE or action in READ:
            result = self.management.call(action, args, cursor)
        elif action == "memories":
            result = self._catalog(args, cursor)
        elif action == "source":
            if not args.get("revision"):
                raise ValueError()
            result = core.tool_read_active(args, cfg=self.cfg)
        elif action == "brief":
            result = core.tool_get_project_brief(args, cfg=self.cfg)
        elif action == "search":
            result = core._scoped_search(args, cfg=self.cfg)
        else:
            review = {**args, "scan_limit": core.REVIEW_MAX_SCAN}
            if cursor:
                review["cursor"] = cursor
            result = core.tool_review(review, cfg=self.cfg, deadline=time.monotonic() + 12)
            # A project view must not reveal the size of the rest of the catalog.
            if "scan" in result:
                result["scan"] = {"matching_scope": result["scan"]["matching_scope"]}
                result["comparison"].pop("examined_prior", None)
        if action == "download":
            return result
        if "error" in result:
            raise ValueError()
        if self.bound and action in ("brief", "search", "job"):
            result["scan"] = {k: result["scan"][k] for k in ("complete", "reason")}
        if result.get("next_cursor"):
            token = result["next_cursor"]
            result["next_cursor"] = token + "." + self._signature(action, args, token)
        return result

    def _catalog(self, args, cursor, *, cfg=None, annotate=None):
        cfg = self.cfg if cfg is None else cfg
        core, scope = self.core, args["scope"]
        query = core._project_text(args.get("query", ""), "query").casefold()
        offset = int(cursor or 0)
        rows, remote, more = [], None, False
        if self.local:
            path = core._sqlite_database_path(cfg)
            with core._sqlite_memory_snapshot(path, core.PROJECT_READ_SECONDS) as db:
                if db is not None:
                    clauses, values = [], []
                    if scope:
                        clauses.append(core.SQLITE_PROJECT_SCOPE + "=?")
                        values.append(scope)
                    if query or args.get("type"):
                        def matches(title, content):
                            data = core._memory_data({"title": title, "content": content})
                            return bool(data["identity"] and (not args.get("type") or
                                        data["identity"][0] == args["type"]) and
                                        query in (title + "\n" + data["body"]).casefold())
                        db.create_function("matches_memory", 2, matches)
                        clauses.append("matches_memory(title,content)")
                    where = " WHERE " + " AND ".join(clauses) if clauses else ""
                    rows = [dict(row) for row in db.execute(
                        "SELECT id,title,content,updated_at FROM docs" + where +
                        " ORDER BY updated_at DESC,id DESC LIMIT ? OFFSET ?", (*values, PAGE + 1, offset))]
                    more = len(rows) > PAGE
                    rows = rows[:PAGE]
        else:
            remote = core.WeKnoraBackend(cfg, read_deadline=time.monotonic() + 10)
            rows, total = remote._knowledge_page(offset // PAGE + 1, PAGE)
            more = offset + len(rows) < total if total is not None else len(rows) == PAGE
        results = []
        partial = False
        for row in rows:
            doc = core._review_document(remote, row)
            if not doc or not isinstance(doc.get("content"), str):
                partial = True
                continue
            identity = core._identity(doc)
            if not identity:
                partial = True
                continue
            kind, project = identity
            if (scope and project != scope) or kind != args.get("type", kind):
                continue
            record, _ = core._project_record(doc, project)
            if query and query not in (record["title"] + "\n" + record["body"]).casefold():
                continue
            results.append({**core._public_project_record({**record, "needs_review": record["closed"]}),
                            "excerpt": " ".join(record["body"][:200].split())})
            if annotate:
                annotate(results[-1], doc)
        return {"results": results, "partial": partial, "next_cursor": str(offset + PAGE) if more else None}


class ConsoleServer(ThreadingHTTPServer):
    # Allow parallel requests for the HTML, scripts and stylesheet on startup.
    request_queue_size = 32


class Desktop:
    """Only the desktop launch link can issue a new, fixed-permission session."""

    def __init__(self, token):
        self.auth = ("Bearer " + token).encode()
        self.csrf = secrets.token_urlsafe(32)
        self.lock = threading.Lock()

    def select(self, server, args, csrf):
        if not hmac.compare_digest(csrf, self.csrf.encode()):
            raise PermissionError()
        if args not in ({"mode":"read"}, {"mode":"write"}, {"mode":"exit"}):
            raise ValueError()
        # Reuse the original asset snapshot and installation. Never mutate a
        # Console already being used by an in-flight request.
        app = copy.copy(server.app)
        app.key = secrets.token_bytes(32)
        app.csrf = secrets.token_urlsafe(32)
        app.discovered_scopes = frozenset()
        app.management = Management(app, args["mode"] == "write", app.management.reviews)
        token = None if args["mode"] == "exit" else secrets.token_urlsafe(32)
        server.app = app
        server.auth = ("Bearer " + token).encode() if token else None
        self.csrf = secrets.token_urlsafe(32)
        return {"token": token, "csrf": self.csrf}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, data, mime="application/json"):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(data)

    def _valid_host(self):
        return self.headers.get_all("Host") == [self.server.authority]

    def do_GET(self):
        if not self._valid_host():
            return self._send(403, {})
        asset = self.server.app.assets.get(self.path)
        if asset is None:
            return self._send(404, {})
        self._send(200, *asset)

    def do_POST(self):
        if not self._valid_host() or self.headers.get_all("Origin") != ["http://" + self.server.authority]:
            return self._send(403, {})
        desktop = getattr(self.server, "desktop", None)
        selector = desktop and self.path in ("/api/launcher", "/api/mode")
        if not selector and self.path not in {"/api/" + name for name in FIELDS}:
            return self._send(404, {})
        auth = self.headers.get("Authorization", "").encode()
        expected = desktop.auth if selector else self.server.auth
        if (time.monotonic() >= self.server.expires or not expected
                or not hmac.compare_digest(auth, expected)):
            return self._send(401, {})
        action = self.path[5:]
        csrf = self.headers.get("X-OneMem-CSRF", "").encode()
        if action in WRITE and not hmac.compare_digest(csrf, self.server.app.csrf.encode()):
            return self._send(403, {})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            limit = 262144 if action == "prepare" else 16384
            if action in ("import_preview", "import_commit", "extract"):
                limit = explore.IMPORT_LIMIT
            if size > limit:
                return self._send(413, {})
            if size <= 0 or self.headers.get_content_type() != "application/json":
                raise ValueError()
            args = json.loads(self.rfile.read(size).decode())
            if desktop:
                # Serialize mode changes with writes, rechecking the session
                # after reading the body. A slow request cannot inherit a new mode.
                with desktop.lock:
                    if time.monotonic() >= self.server.expires:
                        return self._send(401, {})
                    app = self.server.app
                    if selector:
                        if action == "mode":
                            result = desktop.select(self.server, args, csrf)
                        elif args == {}:
                            result = {"local":app.local, "locked":bool(app.bound),
                                      "archive":app.management.archive, "csrf":desktop.csrf}
                        else:
                            raise ValueError()
                    elif not self.server.auth or not hmac.compare_digest(auth, self.server.auth):
                        return self._send(401, {})
                    elif action in WRITE:
                        result = app.call(action, args)
                if not selector and action not in WRITE:
                    result = app.call(action, args)
            else:
                result = self.server.app.call(action, args)
            if action in ("session","launcher"):
                result["remaining"] = max(0, int(self.server.expires - time.monotonic()))
        except Issue as error:
            return self._send(409, {"message": str(error)})
        except PermissionError:
            return self._send(403, {})
        except (ValueError, RecursionError):
            return self._send(400, {})
        except Exception:
            return self._send(503, {})
        if action == "download":
            with result:
                self.send_response(200)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(os.fstat(result.fileno()).st_size))
                self.send_header("Content-Disposition", f'attachment; filename="{Path(result.name).name}"')
                self.end_headers()
                shutil.copyfileobj(result, self.wfile)
            return
        self._send(200, result)


def serve(core, cfg, initial, port, *, writable=False, reminder_dir=None, env_file=None,
          desktop=False, open_browser=False):
    app = Console(core, cfg, initial, writable=writable, reminder_dir=reminder_dir, env_file=env_file)
    mode = "选择管理模式" if desktop else ("可写管理页" if writable else "只读管理页")
    with ConsoleServer(("127.0.0.1", port), Handler) as http:
        http.app = app
        http.authority = f"127.0.0.1:{http.server_port}"
        token = ("desktop." if desktop else "") + secrets.token_urlsafe(32)
        http.desktop = Desktop(token) if desktop else None
        http.auth = None if desktop else ("Bearer " + token).encode()
        http.expires = time.monotonic() + 3600
        link = f"http://{http.authority}/#{token}"
        print(f"OneMem · {mode}（链接有效期 1 小时，请勿分享，Ctrl+C 停止）", flush=True)
        def launch():
            import webbrowser
            try:
                if webbrowser.open(link):
                    return
            except (OSError, webbrowser.Error):
                pass
            print("请在本机浏览器打开完整链接。", link, sep="\n", flush=True)
        if open_browser:
            threading.Thread(target=launch, daemon=True).start()
        else:
            print(link, flush=True)
        try:
            if desktop:
                http.timeout = 1
                while time.monotonic() < http.expires:
                    http.handle_request()
            else:
                http.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
