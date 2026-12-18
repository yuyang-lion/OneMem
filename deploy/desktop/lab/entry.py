"""Entry point for the two local macOS development bundles only.

The normal console retains its configured backend. The test installation is
created lazily and is never given the real config, secrets or memory paths.
"""
from __future__ import annotations

import hmac
import http.client
from contextlib import ExitStack, closing
from datetime import datetime, timezone
from pathlib import Path
import secrets
import signal
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE.parent / "src"))

import server
import onemem_console as console
from onemem_connect import (
    BootstrapService, ConnectRuntime, GrantsService, LocalOwnerAuthorizer,
    OwnerService, PairingService, SourceManifestProvider, SQLiteMemorySource,
    SQLiteTargetProvider, StateStore, WeKnoraMemorySource, WeKnoraTargetProvider,
)
from onemem_connect.connector import Connector, HTTPResponse, MemoryCredentialStore


def examples():
    for number, (title, text) in enumerate((
        ("回复结构", "先给结论，再列风险。"),
        ("回复语言", "优先使用简体中文。"),
        ("称呼", "称呼我为小林。"),
    )):
        draft = server._draft(dict(type="preference", scope="global", title=title,
                                   content=text, tags=[]), "zh")
        yield f"example-{number}", draft["title"], server._draft_body(
            draft, datetime.now(timezone.utc).date().isoformat())


def knowledge_fixture():
    """Only the read-only WeKnora storage adapter is simulated."""
    uid = "desktop-sample"
    cfg = dict(MEMORY_BACKEND="weknora", WEKNORA_BASE_URL="https://kb.invalid",
               WEKNORA_API_KEY=secrets.token_urlsafe(32), WEKNORA_KB_ID=uid)
    when = datetime.now(timezone.utc).isoformat()
    docs = {key: dict(id=key, title=title, knowledge_base_id=uid, metadata={"content": body},
                      created_at=when, updated_at=when) for key, title, body in examples()}

    def get(_cfg, method, path, **kwargs):
        base = "/api/v1/knowledge-bases/" + uid
        if method == "GET":
            if path == base:
                return 200, dict(success=True, data=dict(id=uid, created_at=when))
            if urlsplit(path).path == base + "/knowledge":
                return 200, dict(success=True, data=list(docs.values()), total=len(docs))
            for key, record in docs.items():
                if path == "/api/v1/knowledge/" + key:
                    return 200, dict(success=True, data=record)
        return 404, {"success": False}

    return cfg, get


def services(stack, root, local):
    if local:
        db = root / "sample.db"
        cfg = dict(MEMORY_BACKEND="sqlite", MEMORY_DB_PATH=str(db))
        backend = server.SQLiteBackend(cfg)
        with closing(backend._connect()) as conn, conn:
            for key, title, body in examples():
                backend._insert_doc(conn, key, title, body)
        provider = SQLiteTargetProvider(db)
    else:
        cfg, get = knowledge_fixture()
        provider = WeKnoraTargetProvider(cfg, transport=get)
    cfg["MEMORY_DATA_DIR"] = str(root)
    store = StateStore(root / "state", target_provider=provider)
    stack.callback(store.close)
    store.initialize()
    source = (SQLiteMemorySource(store, db) if local
              else WeKnoraMemorySource(store, cfg, transport=get))
    manifest = SourceManifestProvider(store, source)
    auth = LocalOwnerAuthorizer()
    pairing = PairingService(store, pairing_key=secrets.token_bytes(32), owner_authorizer=auth)
    grants = GrantsService(store, grants_key=secrets.token_bytes(32), owner_authorizer=auth,
                           manifest_provider=manifest)
    bootstrap = BootstrapService(grants, manifest)
    owner = OwnerService(store, pairing, grants, authorizer=auth, bootstrap=bootstrap)
    runtime = ConnectRuntime.from_services(
        pairing, grants, enabled=True, mcp_handlers={"memory_bootstrap": bootstrap.handle_tool},
        legacy_token=secrets.token_urlsafe(32), server_version=server.VERSION)
    return cfg, owner, runtime


class RestrictedHandler(server.MCPHTTPHandler):
    """Deny unrelated requests before dispatch, including the legacy MCP routes."""
    def dispatch(self):
        key = self.headers.get("X-OneMem-Lab", "").encode()
        if (time.monotonic() >= self.server.expires or
                not hmac.compare_digest(key, self.server.lab_key.encode()) or
                not (self.path.startswith("/memory-connect/v1/") or self.path == "/memory-connect/mcp")):
            return self.send_error(404)
        if self.command == "GET":
            return super().do_GET()
        return super().do_POST()

    do_POST = do_GET = dispatch


class LocalTransport:
    """Use the same control and MCP handlers, pinned to one private loopback port."""
    def __init__(self, origin, http):
        self.origin = origin
        self.http = http

    def request(self, method, url, *, headers=None, body=None, timeout=None):
        parsed = urlsplit(url)
        if parsed.scheme + "://" + parsed.netloc != self.origin or parsed.query or parsed.fragment:
            raise OSError("Test host only")
        outgoing = dict(headers or {})
        outgoing["X-OneMem-Lab"] = self.http.lab_key
        with closing(http.client.HTTPConnection("127.0.0.1", self.http.server_port, timeout=timeout or 3)) as conn:
            conn.request(method, parsed.path, headers=outgoing, body=body)
            response = conn.getresponse()
            return HTTPResponse(response.status, {k.lower(): v for k, v in response.getheaders()},
                                response.read(256 * 1024 + 1))


class OwnerConsole(console.Console):
    def __init__(self, cfg, root, owner):
        super().__init__(server, cfg, writable=True, reminder_dir=str(root / "reviews"),
                         env_file=str(root / "unused"), connect_owner=owner)
        self.assets = {url: self.assets[url] for url in ("/style.css", "/memory-connect.js")}
        for url, name, mime in (("/", "owner.html", "text/html"), ("/owner.js", "owner.js", "text/javascript"),
                                ("/owner.css", "owner.css", "text/css")):
            self.assets[url] = ((HERE / name).read_bytes(), mime)

    def call(self, action, params):
        if action == "session" and params == {}:
            return dict(local=self.local, readonly=False, csrf=self.csrf,
                        connect=dict(enabled=True, writable=True))
        if action not in console.CONNECT_ACTIONS:
            raise PermissionError()
        return super().call(action, params)


class ClientConsole(console.ClientConnectConsole):
    def call(self, action, params):
        if action in ("client_preview_config", "client_commit_config"):
            raise PermissionError()
        result = super().call(action, params)
        if action == "client_session":
            result["lab_origin"] = self.connector.transport.origin
        return result


def start(stack, expires, handler, **settings):
    http = stack.enter_context(console.ConsoleServer(("127.0.0.1", 0), handler))
    http.authority = f"127.0.0.1:{http.server_port}"
    http.expires = expires
    for key, value in settings.items():
        setattr(http, key, value)
    thread = threading.Thread(target=http.serve_forever, args=(0.1,), daemon=True)
    thread.start()
    stack.callback(http.shutdown)
    return http


def browser(stack, expires, app):
    token = secrets.token_urlsafe(32)
    http = start(stack, expires, console.Handler, app=app, desktop=None, auth=("Bearer " + token).encode())
    return f"http://{http.authority}/#{token}"


class Lab:
    def __init__(self, lifetime):
        self.lifetime = lifetime
        self.links = None

    def __call__(self, local, expires):
        # Called under the desktop launcher's lock. Reopening either tab
        # reconnects to this process's session, never another installation.
        if self.links is None:
            with ExitStack() as stack:
                root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="onemem-lab-"))).resolve()
                cfg, owner, runtime = services(stack, root, local)
                mcp = start(stack, expires, RestrictedHandler, connect_runtime=runtime,
                            project_profiles=None, lab_key=secrets.token_urlsafe(32))
                origin = "https://sqlite.invalid" if local else "https://weknora.invalid"
                client = Connector("onemem-lab", transport=LocalTransport(origin, mcp),
                                   profile_dir=root / "client", credential_store=MemoryCredentialStore())
                self.links = dict(owner=browser(stack, expires, OwnerConsole(cfg, root, owner)),
                                  client=browser(stack, expires, ClientConsole(client)))
                self.lifetime.enter_context(stack.pop_all())
        return self.links


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with ExitStack() as lifetime:
        sys.exit(server.main(sys.argv[1:], desktop_lab=Lab(lifetime)))
