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


CONNECT_ACTIONS = {
    "connect_host": set(),
    "connect_devices": {"cursor"},
    "connect_device": {"device_id"},
    "connect_pending_pairings": set(),
    "connect_lookup_pairing": {"user_code"},
    "connect_decide_pairing": {"request_id", "user_code", "decision", "expected_epoch"},
    "connect_pending_grants": set(),
    "connect_preview_grant": {"request_id", "item_ids", "duration_hours"},
    "connect_decide_grant": {
        "request_id", "decision", "item_ids", "manifest_version", "preview_version",
        "duration_hours", "expected_epoch",
    },
    "connect_preview_grant_state": {"grant_id", "expected_epoch"},
    "connect_trial_grant": {"grant_id", "max_chars"},
    "connect_revoke": {"object_type", "object_id", "epoch", "request_id"},
    "connect_events": {"cursor", "limit"},
}
CONNECT_WRITE = {"connect_decide_pairing", "connect_decide_grant", "connect_revoke"}
CLIENT_ACTIONS = {
    "client_session": set(),
    "client_status": set(),
    "client_discover": {"url", "recheck_address"},
    "client_confirm_address": {"url", "expected_installation_id", "recheck_address"},
    "client_pair": {"url", "device_label", "expected_installation_id", "recheck_address"},
    "client_poll_pairing": set(),
    "client_cancel_pairing": set(),
    "client_request_grant": {"client"},
    "client_poll_grant": {"request_id"},
    "client_cancel_grant": {"request_id"},
    "client_trial": {"client", "max_chars"},
    "client_preview_config": {"client", "alias"},
    "client_commit_config": {"client", "alias", "ticket", "confirm"},
    "client_cancel_setup": {"client", "alias"},
    "client_clear_orphan": {"grant_id"},
}
CLIENT_WRITE = {
    "client_discover", "client_confirm_address", "client_pair", "client_poll_pairing", "client_cancel_pairing",
    "client_request_grant", "client_poll_grant", "client_cancel_grant", "client_preview_config",
    "client_commit_config", "client_cancel_setup", "client_clear_orphan",
}
WRITE = {
    **WRITE, **projects.WRITE,
    **{name: CONNECT_ACTIONS[name] for name in CONNECT_WRITE},
    **{name: CLIENT_ACTIONS[name] for name in CLIENT_WRITE},
}
ASSETS = {"/projects.js": ("projects.js","text/javascript"), "/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/capture.js": ("capture.js", "text/javascript"),
          "/memory-connect.js": ("memory-connect.js", "text/javascript"),
          "/explore.js": ("explore.js", "text/javascript"),
          "/manage.js": ("manage.js", "text/javascript"),
          "/style.css": ("style.css", "text/css")}
FIELDS = {
    "clients": {"scope"}, "sources": {"scope", "cursor"},
    **projects.READ, **READ, **WRITE, **explore.FIELDS,
    **CONNECT_ACTIONS,
    **CLIENT_ACTIONS,
    "session": set(), "memories": {"scope", "cursor", "type", "query"},
    "source": {"scope", "doc_id", "revision", "offset"}, "brief": {"scope"},
    "review": {"scope", "cursor"}, "search": {"scope", "query", "type", "top_k"},
}
PAGE = 24
CONNECT_ISSUES = {
    "state_conflict": "状态已变化，请重新预览后再试。",
    "preview_stale": "预览内容已变化，请重新核对后再审批。",
    "manifest_unavailable": "当前记忆目标暂不可用，无法核验授权清单；已有授权仍保留，请恢复后重试。",
    "target_mismatch": "目标绑定已变化，请重新核对设备与目标。",
    "target_unavailable": "当前记忆目标暂不可用，无法核验内容；已有授权仍保留，请恢复后重试。",
    "bootstrap_unavailable": "试读服务暂不可用，请稍后重试。",
    "empty_manifest": "当前没有可核验并分享的条目，无法批准。",
    "grant_expired": "授权申请已过期，请重新发起。",
    "grant_consumed": "该申请已经领取，请重新发起申请。",
    "grant_cancelled": "该申请已取消，请重新发起。",
    "grant_denied": "该申请已被拒绝。",
    "grant_inactive": "该授权已失效，无法继续查看或试读。",
    "device_revoked": "设备已移除，不能继续操作。",
    "device_expired": "设备登记已过期，请在新电脑重新配对。",
    "pairing_expired": "配对请求已过期，请重新发起。",
    "pairing_consumed": "该配对请求已经领取。",
    "pairing_cancelled": "该配对请求已取消。",
    "pairing_denied": "该配对请求已被拒绝。",
    "invalid_user_code": "短码不匹配，请重新核对。",
    "pairing_not_found": "未找到对应的待处理配对请求。",
    "grant_request_not_found": "未找到对应的待处理授权申请。",
    "grant_not_found": "未找到对应的授权。",
    "device_not_found": "未找到对应的设备。",
    "rate_limited": "操作过于频繁，请稍后再试。",
}


class ConnectIssue(Issue):
    """Fixed console-side error with an explicit status and safe message."""

    def __init__(self, message, *, status=409, code="conflict", retry_after=None):
        self.status = status
        self.code = code
        self.retry_after = retry_after
        super().__init__(message)


class ConnectPermissionError(PermissionError):
    """Permission failure with a fixed public explanation for connect actions."""

    def __init__(self, message, *, code="forbidden"):
        self.code = code
        self.message = message
        super().__init__(message)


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
    def __init__(self, core, cfg, initial=None, *, writable=False, reminder_dir=None, env_file=None, connect_owner=None):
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
        self.connect_owner = connect_owner

    def _signature(self, action, args, cursor):
        message = json.dumps([action, args, cursor], ensure_ascii=False, sort_keys=True).encode()
        return hmac.new(self.key, message, hashlib.sha256).hexdigest()

    def _connect_call(self, action, params):
        # Connection management is machine-wide, so a project-locked or
        # read-only session cannot perform it.  The owner context is created
        # here from the authenticated local session, never from request data.
        if self.connect_owner is None or self.bound:
            raise PermissionError()
        if action in CONNECT_WRITE and not self.management.writable:
            raise PermissionError()
        from onemem_connect.grants import GrantFailure
        from onemem_connect.owner import OwnerFailure, OwnerSession
        from onemem_connect.pairing import OwnerAuthorizationError, PairingFailure
        from onemem_connect.state import ConnectStateError

        session = OwnerSession(
            subject="local-console",
            local=True,
            writable=bool(self.management.writable),
            project_locked=False,
        )
        owner = self.connect_owner

        def required(name):
            if name not in params:
                raise ValueError()
            return params[name]

        try:
            if action == "connect_host":
                return owner.host_info(session)
            if action == "connect_devices":
                return owner.list_devices(session, cursor=params.get("cursor"))
            if action == "connect_device":
                return owner.device_detail(session, required("device_id"))
            if action == "connect_pending_pairings":
                return owner.pending_pairings(session)
            if action == "connect_lookup_pairing":
                return owner.lookup_pairing(session, required("user_code"), source="local-console")
            if action == "connect_decide_pairing":
                return owner.decide_pairing(
                    session,
                    required("request_id"),
                    required("user_code"),
                    required("decision"),
                    expected_epoch=params.get("expected_epoch"),
                    source="local-console",
                )
            if action == "connect_pending_grants":
                return owner.pending_grants(session)
            if action == "connect_preview_grant":
                return owner.preview_grant(
                    session,
                    required("request_id"),
                    item_ids=params.get("item_ids"),
                    duration_hours=params.get("duration_hours", 24),
                )
            if action == "connect_decide_grant":
                return owner.decide_grant(
                    session,
                    required("request_id"),
                    required("decision"),
                    item_ids=params.get("item_ids"),
                    manifest_version=params.get("manifest_version"),
                    preview_version=params.get("preview_version"),
                    duration_hours=params.get("duration_hours"),
                    expected_epoch=params.get("expected_epoch"),
                )
            if action == "connect_preview_grant_state":
                return owner.preview_grant_state(
                    session,
                    required("grant_id"),
                    expected_epoch=params.get("expected_epoch"),
                )
            if action == "connect_trial_grant":
                return owner.trial_grant(
                    session,
                    required("grant_id"),
                    max_chars=params.get("max_chars", 1200),
                )
            if action == "connect_revoke":
                return owner.revoke(
                    session,
                    required("object_type"),
                    required("object_id"),
                    epoch=required("epoch"),
                    request_id=required("request_id"),
                )
            if action == "connect_events":
                return owner.events(
                    session,
                    cursor=params.get("cursor"),
                    limit=params.get("limit", 50),
                )
            raise ValueError()
        except (OwnerAuthorizationError, PermissionError):
            raise PermissionError() from None
        except (PairingFailure, GrantFailure, OwnerFailure) as failure:
            if failure.status == 400:
                raise ValueError() from None
            if failure.status in (401, 403):
                if failure.code in ("invalid_user_code", "pairing_denied", "grant_denied"):
                    raise ConnectPermissionError(
                        CONNECT_ISSUES.get(failure.code, "当前会话无权执行此操作。"),
                        code=failure.code,
                    ) from None
                raise PermissionError() from None
            if failure.status == 429:
                raise ConnectIssue(
                    CONNECT_ISSUES.get(failure.code, "操作过于频繁，请稍后再试。"),
                    status=429,
                    code=failure.code,
                    retry_after=failure.retry_after,
                ) from None
            if failure.status == 503:
                raise ConnectIssue(
                    CONNECT_ISSUES.get(failure.code, "当前记忆目标或服务暂不可用，请稍后重试。"),
                    status=503,
                    code=failure.code,
                ) from None
            if failure.status in (404, 409, 410):
                raise Issue(CONNECT_ISSUES.get(failure.code, "状态已变化，请重新核对。")) from None
            raise RuntimeError() from None
        except ConnectStateError:
            raise RuntimeError() from None

    def call(self, action, params):
        core = self.core
        if action not in FIELDS or not isinstance(params, dict):
            raise ValueError()
        allowed = FIELDS[action]
        if action == "search" and not self.local:
            allowed = allowed | {"semantic", "rerank"}
        if action in CLIENT_ACTIONS and "scope" in params:
            raise PermissionError()
        if action in CONNECT_ACTIONS and "scope" in params:
            if self.bound:
                raise PermissionError()
            raise ValueError()
        if params.keys() - allowed:
            raise ValueError()
        if action in CONNECT_ACTIONS:
            return self._connect_call(action, params)
        if action in CLIENT_ACTIONS:
            # The host console never exposes the separate new-device wizard,
            # even when a caller presents its valid local session and CSRF.
            raise PermissionError()
        if action == "session":
            info = {"scope": self.initial, "locked": bool(self.bound), "readonly": not self.management.writable,
                    "archive": self.management.archive, "history": explore.history_settings(self) is not None,
                    "local": self.local, "version": core.VERSION}
            info["connect"] = {
                "enabled": self.connect_owner is not None and not self.bound,
                "writable": bool(self.connect_owner is not None and not self.bound and self.management.writable),
            }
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

    def __init__(self, token, lab=None):
        self.lab = lab
        self.auth = ("Bearer " + token).encode()
        self.csrf = secrets.token_urlsafe(32)
        self.lock = threading.Lock()

    def select(self, server, args, csrf):
        if not hmac.compare_digest(csrf, self.csrf.encode()):
            raise PermissionError()
        if args == {"mode": "lab"} and self.lab and not server.app.bound:
            # An entirely separate, synthetic installation. The callback never
            # receives the configured storage, console or real session token.
            return self.lab(server.app.local, server.expires)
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

    def _send(self, code, data, mime="application/json", extra_headers=None):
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
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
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
                            if desktop.lab and not app.bound:
                                result["lab"] = True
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
        except ConnectPermissionError as error:
            return self._send(403, {"code": error.code, "message": str(error)})
        except ConnectIssue as error:
            headers = {"Retry-After": str(error.retry_after)} if error.retry_after is not None else None
            return self._send(error.status, {"code": error.code, "message": str(error)}, extra_headers=headers)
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
          desktop=False, open_browser=False, connect_owner=None, desktop_lab=None):
    app = Console(core, cfg, initial, writable=writable, reminder_dir=reminder_dir, env_file=env_file,
                  connect_owner=connect_owner)
    mode = "选择管理模式" if desktop else ("可写管理页" if writable else "只读管理页")
    with ConsoleServer(("127.0.0.1", port), Handler) as http:
        http.app = app
        http.authority = f"127.0.0.1:{http.server_port}"
        token = ("desktop." if desktop else "") + secrets.token_urlsafe(32)
        http.desktop = Desktop(token, desktop_lab) if desktop else None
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


# Imported after the shared session/HTTP types above exist; these modules
# depend on this package while keeping the host console's default startup path
# unchanged.
from .remote_config import RemoteConfigPlanner, connector_entry  # noqa: E402
from .client_connect import ClientConnectConsole, serve_client_connect  # noqa: E402
