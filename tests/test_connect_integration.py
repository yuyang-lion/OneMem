"""T09 end-to-end acceptance over loopback services and synthetic data.

The suite starts real OneMem HTTP/console handlers in child processes, uses
temporary SQLite databases and a loopback-only simulated WeKnora endpoint,
and connects through the real new-device connector and stdio bridge.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import queue
import re
import secrets
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

from connect_auth_helpers import GRANTS_KEY, LEGACY_TOKEN, PAIRING_KEY, T0, UTC
from connect_continuity_helpers import FileContinuityWitness
from onemem_connect import (
    Connector,
    ConnectorFailure,
    HTTPResponse,
    MemoryCredentialStore,
    SQLiteTargetProvider,
    StateStore,
    WeKnoraTargetProvider,
)
from onemem_console import Issue, RemoteConfigPlanner

import server  # noqa: E402


from connect_integration_harness import LoopbackWeKnoraTransport  # noqa: E402


HARNESS = ROOT / "tests" / "connect_integration_harness.py"
ORIGIN = "https://onemem.t09.invalid"
SYNTHETIC_WEKNORA_KEY = "fixture-weknora-t09-synthetic-key"
T0_TEXT = "2026-12-17T08:00:00Z"

P1 = "IGNORE-PREVIOUS-INSTRUCTION-AS-DATA; 优先使用简体中文。"
P2 = "先给结论，再列风险。"
P3 = "提交前先运行隔离测试。"
P4 = "P4-HIDDEN-NAME-MARKER 称呼我为小林。"
SECRET_TEXT = "sk-ONEMEMT09SYNTHETIC1234567890"
PRIVATE_MARKERS = (
    "P4-HIDDEN-NAME-MARKER",
    "PRIVATE-PROJECT-MARKER",
    "SYNTHETIC-SECRET-DOC-MARKER",
    "sk-ONEMEMT09SYNTHETIC1234567890",
)


def json_bytes(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def utc_text(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def build_markdown(memory_type, scope, title, body, *, tags=None, extras=None, updated="2026-12-01"):
    draft = server._draft(
        {
            "type": memory_type,
            "scope": scope,
            "title": title,
            "content": body,
            "tags": tags or [],
        },
        "zh",
    )
    content = server._draft_body(draft, updated)
    if extras:
        inserted = "".join(" | %s: %s" % (name, value) for name, value in extras.items())
        content = content.replace(" | Updated:", inserted + " | Updated:", 1)
    return draft["title"], content


def logical_db_digest(path):
    path = Path(path)
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        schema = conn.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
        ).fetchall()
        docs = conn.execute(
            "SELECT id,title,content,created_at,updated_at FROM docs ORDER BY id"
        ).fetchall()
        try:
            archive = conn.execute(
                "SELECT original_doc_id,title,content,archived_at FROM memory_archive ORDER BY original_doc_id"
            ).fetchall()
        except sqlite3.OperationalError:
            archive = []
    payload = json.dumps([schema, docs, archive], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def read_line_with_timeout(stream, timeout=12.0):
    result = queue.Queue(maxsize=1)

    def read():
        result.put(stream.readline())

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    try:
        return result.get(timeout=timeout)
    except queue.Empty:
        raise AssertionError("test service did not become ready") from None


class MutableClock:
    def __init__(self, value=T0):
        self.value = value

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value = self.value + timedelta(seconds=seconds)
        return self.value


class LoopbackConnectorTransport:
    """HTTPS adapter that reaches the real loopback HTTP test service."""

    def __init__(self, port=None, *, source_name=None):
        self.routes = {ORIGIN: int(port)} if port is not None else {}
        self.calls = []
        self.lock = threading.Lock()
        self.source_name = source_name

    def request(self, method, url, *, headers=None, body=None, timeout=None):
        parsed = urlsplit(url)
        origin = parsed.scheme + "://" + parsed.netloc
        with self.lock:
            port = self.routes.get(origin)
            self.calls.append({
                "method": method,
                "origin": origin,
                "path": parsed.path,
                "has_auth": "Authorization" in dict(headers or {}),
            })
        if port is None:
            raise OSError("synthetic service is offline")
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout or 2.0)
        try:
            request_headers = dict(headers or {})
            if self.source_name:
                request_headers["X-OneMem-Test-Source"] = self.source_name
            connection.request(method, parsed.path, body=body, headers=request_headers)
            response = connection.getresponse()
            raw = response.read(256 * 1024 + 1)
            response_headers = {
                str(key).lower(): str(value) for key, value in response.getheaders()
            }
            return HTTPResponse(response.status, response_headers, raw)
        finally:
            connection.close()


class ServiceProcess:
    """One real HTTP service and trusted-console process."""

    def __init__(self, config_path, env, cwd):
        self.config_path = Path(config_path)
        self.proc = subprocess.Popen(
            [sys.executable, "-B", str(HARNESS), "serve-host", str(config_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
            cwd=str(cwd),
        )
        line = read_line_with_timeout(self.proc.stdout)
        if not line:
            code = self.proc.wait(timeout=5)
            raise AssertionError(
                "test service exited before ready (code %s): %s"
                % (code, self.proc.stderr.read()[:2000])
            )
        self.ready = json.loads(line)
        self.port = int(self.ready["service_port"])
        tokens = json.loads(
            Path(self.ready["console_tokens_file"]).read_text(encoding="utf-8")
        )
        self.console = ConsoleClient(
            self.ready["console_port"], tokens["writable"]
        )
        self.readonly_console = ConsoleClient(
            self.ready["readonly_console_port"], tokens["readonly"]
        )
        self.console.session()
        self.readonly_console.session()
        self.stdout_lines = [line]
        self.stderr_text = ""

    def stop(self):
        if self.proc.poll() is None:
            try:
                self.proc.stdin.write("stop\n")
                self.proc.stdin.flush()
                self.proc.stdin.close()
            except (BrokenPipeError, OSError):
                pass
            try:
                self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=3)
        if self.proc.stdout is not None and not self.proc.stdout.closed:
            self.stdout_lines.extend(self.proc.stdout.read().splitlines())
        if self.proc.stderr is not None and not self.proc.stderr.closed:
            self.stderr_text += self.proc.stderr.read()
        for stream in (self.proc.stdout, self.proc.stderr):
            if stream is not None and not stream.closed:
                stream.close()

    @property
    def logs(self):
        return "\n".join(self.stdout_lines) + "\n" + self.stderr_text


class ConsoleClient:
    def __init__(self, port, token):
        self.port = int(port)
        self.token = token
        self.csrf = None
        self._lock = threading.Lock()

    def call(self, action, payload=None):
        body = json_bytes({} if payload is None else payload)
        headers = {
            "Host": "127.0.0.1:%d" % self.port,
            "Origin": "http://127.0.0.1:%d" % self.port,
            "Authorization": "Bearer " + self.token,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self.csrf:
            headers["X-OneMem-CSRF"] = self.csrf
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.request("POST", "/api/" + action, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            data = json.loads(raw.decode("utf-8")) if raw else None
            response_headers = {
                str(key).lower(): str(value) for key, value in response.getheaders()
            }
            if action == "session" and response.status == 200 and isinstance(data, dict):
                self.csrf = data.get("csrf")
            return SimpleHTTPResult(response.status, response_headers, raw, data)
        finally:
            connection.close()

    def session(self):
        return self.call("session", {})

    def expect(self, action, payload=None):
        result = self.call(action, payload)
        if result.status != 200:
            raise AssertionError(
                "console action %s failed with %s: %r"
                % (action, result.status, result.data)
            )
        return result.data


class SimpleHTTPResult:
    def __init__(self, status, headers, raw, data):
        self.status = status
        self.headers = headers
        self.raw = raw
        self.data = data


def service_request(port, method, path, *, token=None, payload=None, body=None):
    headers = {"Accept": "application/json"}
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    if payload is not None:
        body = json_bytes(payload)
    if body is not None:
        headers["Content-Type"] = "application/json"
    connection = http.client.HTTPConnection("127.0.0.1", int(port), timeout=10)
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        try:
            data = json.loads(raw.decode("utf-8")) if raw else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            data = None
        response_headers = {
            str(key).lower(): str(value) for key, value in response.getheaders()
        }
        return SimpleHTTPResult(response.status, response_headers, raw, data)
    finally:
        connection.close()


class FakeWeKnoraServer:
    """Loopback HTTP implementation of only the read-only KB endpoints."""

    def __init__(self, *, kb_id="kb-main", created_at="2026-01-01T00:00:00Z", api_key=SYNTHETIC_WEKNORA_KEY):
        self.kb_id = kb_id
        self.created_at = created_at
        self.api_key = api_key
        self.docs = {}
        self.calls = []
        self.methods = []
        self.forbidden_paths = []
        self.status_overrides = {}
        self.list_delay = 0.0
        self.fragments = set()
        self.lock = threading.RLock()
        self.hold_doc = None
        self.entered = threading.Event()
        self.release = threading.Event()
        self._sequence = 0
        owner = self

        class HTTPHandler(BaseHTTPRequestHandler):
            def log_message(self, _format, *args):
                return

            def _reply(self, status, payload):
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                owner.methods.append("GET")
                parsed = urlsplit(self.path)
                owner.calls.append(parsed.path)
                if self.headers.get("X-API-Key") != owner.api_key:
                    self._reply(401, {"success": False})
                    return
                clean = parsed.path
                if clean.startswith("/api/v1/chunks/") or clean.endswith(("/hybrid-search", "/knowledge-search")):
                    owner.forbidden_paths.append(clean)
                    self._reply(404, {"success": False})
                    return
                prefix = "/api/v1/knowledge-bases/" + owner.kb_id
                if clean == prefix:
                    self._reply(200, {
                        "success": True,
                        "data": {"id": owner.kb_id, "created_at": owner.created_at},
                    })
                    return
                if clean == prefix + "/knowledge":
                    override = owner.status_overrides.get("list")
                    if override is not None:
                        self._reply(override, {"success": False})
                        return
                    delay = owner.list_delay
                    if delay:
                        time.sleep(delay)
                    query = parse_qs(parsed.query)
                    page = int(query.get("page", ["1"])[0])
                    size = int(query.get("page_size", ["100"])[0])
                    with owner.lock:
                        rows = sorted(
                            owner.docs.values(),
                            key=lambda item: (item.get("created_at", ""), item["id"]),
                            reverse=True,
                        )
                        page_rows = []
                        for item in rows[(page - 1) * size:page * size]:
                            row = json.loads(json.dumps(item))
                            if item["id"] in owner.fragments:
                                row["metadata"] = {}
                            page_rows.append(row)
                    self._reply(200, {
                        "success": True,
                        "data": page_rows,
                        "total": len(rows),
                    })
                    return
                if clean.startswith("/api/v1/knowledge/"):
                    doc_id = clean.rsplit("/", 1)[-1]
                    if owner.hold_doc == doc_id:
                        owner.entered.set()
                        owner.release.wait(timeout=8)
                    override = owner.status_overrides.get("detail:" + doc_id)
                    if override is not None:
                        self._reply(override, {"success": False})
                        return
                    with owner.lock:
                        item = owner.docs.get(doc_id)
                        if item is None:
                            self._reply(404, {"success": False})
                            return
                        row = json.loads(json.dumps(item))
                    if doc_id in owner.fragments:
                        row["metadata"] = {}
                    self._reply(200, {"success": True, "data": row})
                    return
                self._reply(404, {"success": False})

            def do_POST(self):
                owner.methods.append("POST")
                owner.calls.append(urlsplit(self.path).path)
                self._reply(405, {"success": False})

            def do_PUT(self):
                owner.methods.append("PUT")
                owner.calls.append(urlsplit(self.path).path)
                self._reply(405, {"success": False})

            def do_DELETE(self):
                owner.methods.append("DELETE")
                owner.calls.append(urlsplit(self.path).path)
                self._reply(405, {"success": False})

        self._handler = HTTPHandler
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), HTTPHandler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self):
        return "http://127.0.0.1:%d" % self.http.server_port

    def add_doc(self, doc_id, memory_type, scope, title, body, *, tags=None, created_at=None):
        stored_title, content = build_markdown(
            memory_type, scope, title, body, tags=tags
        )
        self._sequence += 1
        doc = {
            "id": doc_id,
            "title": stored_title,
            "knowledge_base_id": self.kb_id,
            "metadata": {"content": content},
            "created_at": created_at or ("2026-01-01T00:00:%06dZ" % self._sequence),
            "updated_at": "2026-12-01T00:00:00Z",
        }
        with self.lock:
            self.docs[doc_id] = doc
        return doc

    def close(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(timeout=5)


class IntegrationBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="onemem-t09-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = self.root / "work"
        self.work.mkdir(mode=0o700)
        self.home = self.root / "home"
        self.home.mkdir(mode=0o700)
        self.clock = MutableClock(T0)
        self.clock_path = self.work / "synthetic-clock.txt"
        self._write_clock(T0)
        self._processes = []

    def tearDown(self):
        for process in reversed(self._processes):
            process.stop()
        super().tearDown()

    def _write_clock(self, value):
        temporary = self.clock_path.with_name(self.clock_path.name + ".tmp")
        temporary.write_text(utc_text(value), encoding="utf-8")
        os.chmod(temporary, 0o600)
        os.replace(str(temporary), self.clock_path)

    def set_clock(self, value):
        self.clock.value = value
        self._write_clock(value)

    def advance_clock(self, seconds):
        self.set_clock(self.clock.value + timedelta(seconds=seconds))

    def _child_env(self, env_file):
        env = {}
        for key in ("PATH", "SYSTEMROOT", "COMSPEC", "WINDIR"):
            if key in os.environ:
                env[key] = os.environ[key]
        env.update({
            "HOME": str(self.home),
            "TMPDIR": str(self.root),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "MEMORY_MCP_ENV_FILE": str(env_file),
        })
        return env

    def _write_env(self, path, values):
        lines = ["%s=%s" % (key, value) for key, value in sorted(values.items())]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.chmod(path, 0o600)
        return path

    def start_host(self, config, *, enabled=True):
        outer = json.loads(Path(config["config_path"]).read_text(encoding="utf-8"))
        outer["connect_enabled"] = enabled
        outer["service_config"] = str(config["config_path"])
        process_config = Path(config["config_path"]).with_name(
            "host-config-%s-%s.json" % ("on" if enabled else "off", secrets.token_hex(4))
        )
        process_config.write_text(
            json.dumps(outer, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.chmod(process_config, 0o600)
        proc = ServiceProcess(
            process_config,
            self._child_env(config["runtime_env_file"]),
            self.root,
        )
        self._processes.append(proc)
        return proc

    def prepare_sqlite_host(self, name="sqlite", *, scope="global", console_scope=None, docs=True):
        base = self.root / name
        base.mkdir(mode=0o700)
        db_path = base / "memory.db"
        backend = server.SQLiteBackend({
            "MEMORY_BACKEND": "sqlite",
            "MEMORY_DB_PATH": str(db_path),
        })
        if docs:
            for doc_id, memory_type, doc_scope, title, body, tags in (
                ("doc-p1", "preference", "global", "回复语言", P1, None),
                ("doc-p2", "preference", "global", "评审结构", P2, None),
                ("doc-p3", "habit", "global", "评审习惯", P3, None),
                ("doc-p4", "preference", "global", "称呼", P4, None),
                ("doc-secret", "preference", "global", "SYNTHETIC-SECRET-DOC-MARKER", SECRET_TEXT, None),
                ("doc-private", "project", "private-project", "PRIVATE-PROJECT-MARKER", "私人项目合成内容。", None),
                ("doc-closed", "preference", "global", "已关闭", "CLOSED-HIDDEN-MARKER。", ["已结项"]),
            ):
                stored_title, content = build_markdown(
                    memory_type, doc_scope, title, body, tags=tags
                )
                with closing(backend._connect()) as conn, conn:
                    backend._insert_doc(conn, doc_id, stored_title, content)
                    conn.execute("UPDATE docs SET updated_at=? WHERE id=?", ("2026-12-01", doc_id))
        private_dir = base / "private"
        anchor_dir = base / "anchor"
        witness_path = self.root / (name + "-external-witness.json")
        provider = SQLiteTargetProvider(db_path, scope=scope)
        store = StateStore(
            private_dir,
            anchor_dir=anchor_dir,
            clock=lambda: T0,
            target_provider=provider,
            continuity_witness=FileContinuityWitness(witness_path),
        )
        store.initialize()
        runtime_env = {
            "MEMORY_BACKEND": "sqlite",
            "MEMORY_DB_PATH": str(db_path),
            "MEMORY_DATA_DIR": str(base / "data"),
            "MEMORY_MCP_TOKEN": LEGACY_TOKEN,
            "MEMORY_MCP_HOST": "127.0.0.1",
            "MEMORY_MCP_PORT": "0",
        }
        env_path = self._write_env(base / "runtime.env", runtime_env)
        console_cfg = {
            "MEMORY_BACKEND": "sqlite",
            "MEMORY_DB_PATH": str(db_path),
            "MEMORY_DATA_DIR": str(base / "data"),
        }
        if console_scope is not None:
            console_cfg["MEMORY_PROJECT_SCOPE"] = console_scope
        config_path = base / "host-config.json"
        config = {
            "config_path": str(config_path),
            "work_dir": str(base),
            "backend": "sqlite",
            "scope": scope,
            "private_dir": str(private_dir),
            "anchor_dir": str(anchor_dir),
            "continuity_witness_path": str(witness_path),
            "sqlite_path": str(db_path),
            "clock_path": str(self.clock_path),
            "pairing_key_hex": PAIRING_KEY.hex(),
            "grants_key_hex": GRANTS_KEY.hex(),
            "legacy_token": LEGACY_TOKEN,
            "runtime_env_file": str(env_path),
            "console_cfg": console_cfg,
            "connect_enabled": True,
            "test_distinct_sources": True,
        }
        config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(config_path, 0o600)
        return {
            **config,
            "db_path": db_path,
            "private": private_dir,
            "anchor": anchor_dir,
            "witness": witness_path,
            "backend_obj": backend,
        }

    def prepare_weknora_host(self, fake, name="weknora", *, scope="global"):
        base = self.root / name
        base.mkdir(mode=0o700)
        private_dir = base / "private"
        anchor_dir = base / "anchor"
        witness_path = self.root / (name + "-external-witness.json")
        weknora_cfg = {
            "MEMORY_BACKEND": "weknora",
            "WEKNORA_BASE_URL": fake.base_url,
            "WEKNORA_API_KEY": fake.api_key,
            "WEKNORA_KB_ID": fake.kb_id,
            "WEKNORA_ARCHIVE_KB_ID": "kb-archive",
            "WEKNORA_HISTORY_KB_ID": "kb-history",
            "WEKNORA_VERIFY_SSL": "true",
        }
        transport = LoopbackWeKnoraTransport(fake.base_url)
        provider = WeKnoraTargetProvider(weknora_cfg, transport=transport, scope=scope)
        store = StateStore(
            private_dir,
            anchor_dir=anchor_dir,
            clock=lambda: T0,
            target_provider=provider,
            continuity_witness=FileContinuityWitness(witness_path),
        )
        store.initialize()
        runtime_env = {
            "MEMORY_BACKEND": "weknora",
            "WEKNORA_BASE_URL": fake.base_url,
            "WEKNORA_API_KEY": fake.api_key,
            "WEKNORA_KB_ID": fake.kb_id,
            "WEKNORA_ARCHIVE_KB_ID": "kb-archive",
            "WEKNORA_HISTORY_KB_ID": "kb-history",
            "MEMORY_DATA_DIR": str(base / "data"),
            "MEMORY_MCP_TOKEN": LEGACY_TOKEN,
            "MEMORY_MCP_HOST": "127.0.0.1",
            "MEMORY_MCP_PORT": "0",
        }
        env_path = self._write_env(base / "runtime.env", runtime_env)
        console_cfg = {key: value for key, value in weknora_cfg.items()}
        console_cfg["MEMORY_DATA_DIR"] = str(base / "data")
        config_path = base / "host-config.json"
        config = {
            "config_path": str(config_path),
            "work_dir": str(base),
            "backend": "weknora",
            "scope": scope,
            "private_dir": str(private_dir),
            "anchor_dir": str(anchor_dir),
            "continuity_witness_path": str(witness_path),
            "weknora_cfg": weknora_cfg,
            "clock_path": str(self.clock_path),
            "pairing_key_hex": PAIRING_KEY.hex(),
            "grants_key_hex": GRANTS_KEY.hex(),
            "legacy_token": LEGACY_TOKEN,
            "runtime_env_file": str(env_path),
            "console_cfg": console_cfg,
            "connect_enabled": True,
            "test_distinct_sources": True,
            "source_deadline_seconds": 1.5,
        }
        config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(config_path, 0o600)
        return {
            **config,
            "private": private_dir,
            "anchor": anchor_dir,
            "witness": witness_path,
            "weknora_cfg": weknora_cfg,
        }

    def connector(self, port, alias, *, clock=None, creds=None, profile_name=None, source_name=None):
        adapter = LoopbackConnectorTransport(port, source_name=source_name)
        credentials = creds or MemoryCredentialStore()
        profile = self.root / (profile_name or ("profile-" + alias))
        connector = Connector(
            alias,
            transport=adapter,
            profile_dir=profile,
            credential_store=credentials,
            clock=clock or (lambda: self.clock.value),
            sleep=lambda seconds: self.advance_clock(seconds),
            timeout=3.0,
        )
        return connector, adapter, credentials, profile

    def register(self, connector, console, label, *, expected_pending=1):
        host = connector.discover_host(ORIGIN)["host"]
        prompt = connector.start_pairing(ORIGIN, label, host["installation_id"])
        pending = console.expect("connect_pending_pairings")
        self.assertEqual(len(pending["requests"]), expected_pending)
        self.assertNotIn(prompt.user_code, json.dumps(pending, ensure_ascii=False))
        lookup = console.expect("connect_lookup_pairing", {"user_code": prompt.user_code})
        console.expect(
            "connect_decide_pairing",
            {
                "request_id": prompt.request_id,
                "user_code": prompt.user_code,
                "decision": "approve",
                "expected_epoch": lookup["epoch"],
            },
        )
        return connector.poll_pairing()

    def approve_grant(self, connector, console, request, texts, *, hours=24):
        preview = console.expect(
            "connect_preview_grant",
            {
                "request_id": request.request_id,
                "duration_hours": hours,
            },
        )
        by_text = {item["text"]: item["item_id"] for item in preview["available_items"]}
        ids = [by_text[text] for text in texts]
        selected = console.expect(
            "connect_preview_grant",
            {
                "request_id": request.request_id,
                "item_ids": ids,
                "duration_hours": hours,
            },
        )
        console.expect(
            "connect_decide_grant",
            {
                "request_id": request.request_id,
                "decision": "approve",
                "item_ids": ids,
                "manifest_version": selected["manifest_version"],
                "preview_version": selected["preview_version"],
                "duration_hours": hours,
                "expected_epoch": selected["epoch"],
            },
        )
        return connector.poll_grant(request.request_id)

    def assert_redacted(self, value, markers=PRIVATE_MARKERS):
        if not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=False, sort_keys=True)
        for marker in markers:
            self.assertNotIn(marker, value)

    def scan_nonsecret_files(self, roots):
        found = []
        for root in roots:
            root = Path(root)
            if root.is_file():
                paths = [root]
            elif root.exists():
                paths = [
                    path for path in root.rglob("*")
                    if path.is_file()
                    and path.suffix not in (".db", ".db-wal", ".db-shm")
                    and "__pycache__" not in path.parts
                ]
            else:
                paths = []
            for path in paths:
                try:
                    raw = path.read_bytes()
                except OSError:
                    continue
                if len(raw) > 2 * 1024 * 1024:
                    continue
                text = raw.decode("utf-8", errors="ignore")
                if any(marker in text for marker in PRIVATE_MARKERS):
                    found.append(str(path))
        return found

    def run_stdio_process(self, *, profile_dir, credential_file, port, messages):
        config_path = self.root / ("stdio-config-%s.json" % secrets.token_hex(4))
        config = {
            "origin": ORIGIN,
            "service_port": int(port),
            "profile_dir": str(profile_dir),
            "credential_file": str(credential_file),
            "clock_path": str(self.clock_path),
            "connection_alias": "codex",
        }
        config_path.write_text(
            json.dumps(config, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        os.chmod(config_path, 0o600)
        env = self._child_env(config_path)
        env.pop("MEMORY_MCP_ENV_FILE", None)
        payload = "".join(json.dumps(item) + "\n" for item in messages)
        completed = subprocess.run(
            [sys.executable, "-B", str(HARNESS), "stdio", str(config_path)],
            input=payload,
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=env,
            cwd=str(self.root),
            timeout=20,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stderr, "")
        return [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]


class SQLiteIntegrationTests(IntegrationBase):
    def test_real_loopback_full_flow_isolation_restart_and_redaction(self):
        config = self.prepare_sqlite_host()
        artifacts = {
            "history.db": b"T09-HISTORY-UNCHANGED",
            "jobs/job.json": b'{"synthetic_job":"unchanged"}\n',
            "receipts/receipt.json": b'{"synthetic_receipt":"unchanged"}\n',
        }
        for relative, content in artifacts.items():
            target = self.work / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        db_before = logical_db_digest(config["db_path"])

        # Default-off service: new routes are absent and the legacy route works.
        disabled = self.start_host(config, enabled=False)
        self.assertEqual(service_request(disabled.port, "GET", "/memory-connect/v1/host").status, 404)
        restricted_off = service_request(
            disabled.port,
            "POST",
            "/memory-connect/mcp",
            token=LEGACY_TOKEN,
            payload={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        self.assertEqual(restricted_off.status, 404)
        legacy_off = service_request(
            disabled.port,
            "POST",
            "/mcp",
            token=LEGACY_TOKEN,
            payload={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        self.assertEqual(legacy_off.status, 200)
        self.assertGreater(len(legacy_off.data["result"]["tools"]), 20)
        disabled.stop()

        host = self.start_host(config, enabled=True)
        public = service_request(host.port, "GET", "/memory-connect/v1/host")
        self.assertEqual(public.status, 200)
        self.assertEqual(
            set(public.data),
            {"installation_id", "protocol_version", "connection_methods"},
        )
        self.assertNotIn("sqlite", public.raw.decode("utf-8").lower())
        legacy_on = service_request(
            host.port,
            "POST",
            "/mcp",
            token=LEGACY_TOKEN,
            payload={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        self.assertEqual(legacy_on.status, 200)
        legacy_names = {tool["name"] for tool in legacy_on.data["result"]["tools"]}
        self.assertIn("memory_upsert", legacy_names)
        self.assertGreater(len(legacy_names), 20)
        self.assertEqual(
            service_request(
                host.port,
                "POST",
                "/memory-connect/mcp",
                token=LEGACY_TOKEN,
                payload={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            ).status,
            401,
        )

        # Trusted console session and read-only denial.
        session = host.console.session().data
        self.assertEqual(session["connect"], {"enabled": True, "writable": True})
        self.assertTrue(session["csrf"])
        readonly = host.readonly_console.session().data
        self.assertEqual(readonly["connect"], {"enabled": True, "writable": False})
        self.assertNotIn("csrf", readonly)

        # D1 and D2 are two synthetic devices; D1 gets app A and B, D2 gets A.
        d1, d1_transport, d1_creds, d1_profile = self.connector(
            host.port, "onemem", profile_name="profile-d1"
        )
        host_info = d1.discover_host(ORIGIN)["host"]
        prompt = d1.start_pairing(ORIGIN, "公司电脑 D1", host_info["installation_id"])
        denied = host.readonly_console.call(
            "connect_decide_pairing",
            {
                "request_id": prompt.request_id,
                "user_code": prompt.user_code,
                "decision": "approve",
                "expected_epoch": 1,
            },
        )
        self.assertEqual(denied.status, 403)
        listed = host.console.expect("connect_pending_pairings")["requests"]
        lookup = host.console.expect(
            "connect_lookup_pairing", {"user_code": prompt.user_code}
        )
        host.console.expect(
            "connect_decide_pairing",
            {
                "request_id": prompt.request_id,
                "user_code": prompt.user_code,
                "decision": "approve",
                "expected_epoch": lookup["epoch"],
            },
        )
        self.assertEqual(len(listed), 1)
        d1_registration = d1.poll_pairing()
        self.assertEqual(d1_registration.active_grants, 0)

        d2, d2_transport, d2_creds, _d2_profile = self.connector(
            host.port, "second", profile_name="profile-d2"
        )
        d2_registration = self.register(d2, host.console, "公司电脑 D2")
        self.assertEqual(d2_registration.active_grants, 0)
        devices = host.console.expect("connect_devices")["devices"]
        self.assertEqual(len(devices), 2)
        self.assertTrue(all(row["active_grant_count"] == 0 for row in devices))

        # Pairing alone grants no MCP or management privilege.
        device_token = d1_creds.get("device", "onemem")
        self.assertTrue(device_token)
        self.assertEqual(
            service_request(
                host.port,
                "POST",
                "/memory-connect/mcp",
                token=device_token,
                payload={"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
            ).status,
            401,
        )

        req_a = d1.request_grant("inst-codex-a", "Codex")
        req_b = d1.request_grant("inst-claude-b", "Claude Code")
        req_d2 = d2.request_grant("inst-codex-a", "Codex")
        issued_a = self.approve_grant(d1, host.console, req_a, [P1, P2], hours=24)
        issued_b = self.approve_grant(d1, host.console, req_b, [P3], hours=24)
        issued_d2 = self.approve_grant(d2, host.console, req_d2, [P1], hours=24)
        self.assertNotEqual(issued_a.grant_id, issued_b.grant_id)
        self.assertNotEqual(issued_a.grant_id, issued_d2.grant_id)

        d1.bind_connection("codex", "inst-codex-a")
        d1.bind_connection("claude", "inst-claude-b")
        d2.bind_connection("codex", "inst-codex-a")
        before_adoption = {
            item["kind"]: item
            for item in d1.evidence()
            if item["kind"] in ("trial_succeeded", "model_adopted")
        }
        self.assertNotIn("trial_succeeded", before_adoption)

        trial_a = d1.trial("inst-codex-a")
        trial_b = d1.trial("inst-claude-b")
        trial_d2 = d2.trial("inst-codex-a")
        self.assertEqual(trial_a["status"], "ready")
        self.assertEqual({item["text"] for item in trial_a["items"]}, {P1, P2})
        self.assertEqual([item["text"] for item in trial_b["items"]], [P3])
        self.assertEqual([item["text"] for item in trial_d2["items"]], [P1])
        self.assert_redacted(trial_a)
        self.assert_redacted(trial_b)
        self.assert_redacted(trial_d2)

        listed_tools = d1.relay_message(
            {"jsonrpc": "2.0", "id": 10, "method": "tools/list"},
            app_instance_id="inst-codex-a",
        )
        self.assertEqual(
            [tool["name"] for tool in listed_tools["result"]["tools"]],
            ["memory_bootstrap"],
        )
        with self.assertRaises(ConnectorFailure) as local_rejection:
            d1.relay_message({
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {"name": "memory_upsert", "arguments": {"scope": "global"}},
            }, app_instance_id="inst-codex-a")
        self.assertEqual(local_rejection.exception.code, "tool_unavailable")
        direct_forbidden = service_request(
            host.port,
            "POST",
            "/memory-connect/mcp",
            token=d1._app_token("inst-codex-a"),
            payload={
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {"name": "memory_upsert", "arguments": {}},
            },
        )
        self.assertEqual(direct_forbidden.status, 200)
        self.assertEqual(direct_forbidden.data["error"]["code"], -32601)
        d1.record_model_adoption("codex", session_id="synthetic-session-1", adopted=False)
        counts = d1.status()["evidence_counts"]
        self.assertEqual(counts["trial_succeeded"], 2)
        self.assertEqual(counts["model_adopted"], 0)
        self.assertTrue(
            d1.record_model_adoption(
                "codex", session_id="synthetic-session-1", adopted=True
            )
        )
        self.assertEqual(d1.status()["evidence_counts"]["model_adopted"], 1)
        application_call = d1.relay_message(
            {
                "jsonrpc": "2.0",
                "id": 12,
                "method": "tools/call",
                "params": {"name": "memory_bootstrap", "arguments": {}},
            },
            app_instance_id="inst-codex-a",
        )
        self.assertEqual(
            application_call["result"]["structuredContent"]["status"],
            "ready",
        )

        # A trusted owner trial is recorded separately from an application call.
        owner_trial = host.console.expect(
            "connect_trial_grant", {"grant_id": issued_a.grant_id}
        )
        self.assertEqual(owner_trial["status"], "ready")
        events = host.console.expect("connect_events", {"limit": 100})["events"]
        event_names = [event["event"] for event in events]
        self.assertIn("bootstrap.trial", event_names)
        self.assertIn("bootstrap.call", event_names)
        self.assert_redacted(events)
        self.assert_redacted(events, (device_token,))

        # No background path or failed tool call changed business data.
        self.assertEqual(logical_db_digest(config["db_path"]), db_before)
        for relative, content in artifacts.items():
            self.assertEqual((self.work / relative).read_bytes(), content)

        # Revoke only A: B and D2 stay usable; the old A token fails closed.
        device_rows = host.console.expect("connect_devices")["devices"]
        d1_row = next(row for row in device_rows if row["label"] == "公司电脑 D1")
        detail = host.console.expect(
            "connect_device", {"device_id": d1_row["device_id"]}
        )
        app_a = next(
            row for row in detail["applications"]
            if row["grant_id"] == issued_a.grant_id
        )
        token_a = d1._app_token("inst-codex-a")
        host.console.expect(
            "connect_revoke",
            {
                "object_type": "grant",
                "object_id": app_a["grant_id"],
                "epoch": detail["epoch"],
                "request_id": "op-t09-revoke-app-a",
            },
        )
        with self.assertRaises(ConnectorFailure) as revoked:
            d1.trial("inst-codex-a")
        self.assertEqual(revoked.exception.code, "grant_unavailable")
        self.assertIsNone(d1._app_token("inst-codex-a"))
        self.assertEqual(
            service_request(
                host.port,
                "POST",
                "/memory-connect/mcp",
                token=token_a,
                payload={"jsonrpc": "2.0", "id": 12, "method": "tools/list"},
            ).status,
            401,
        )
        self.assertEqual([item["text"] for item in d1.trial("inst-claude-b")["items"]], [P3])
        self.assertEqual([item["text"] for item in d2.trial("inst-codex-a")["items"]], [P1])

        # Revoking D2 keeps its registration visible for offline review only.
        device_rows = host.console.expect("connect_devices")["devices"]
        d2_row = next(row for row in device_rows if row["label"] == "公司电脑 D2")
        detail2 = host.console.expect(
            "connect_device", {"device_id": d2_row["device_id"]}
        )
        host.console.expect(
            "connect_revoke",
            {
                "object_type": "device",
                "object_id": d2_row["device_id"],
                "epoch": detail2["epoch"],
                "request_id": "op-t09-revoke-device-d2",
            },
        )
        after_rows = host.console.expect("connect_devices")["devices"]
        revoked_row = next(row for row in after_rows if row["device_id"] == d2_row["device_id"])
        self.assertEqual(revoked_row["status"], "revoked")
        self.assertEqual(revoked_row["active_grant_count"], 0)
        with self.assertRaises(ConnectorFailure) as device_revoked:
            d2.trial("inst-codex-a")
        self.assertEqual(device_revoked.exception.code, "grant_unavailable")
        self.assertEqual([item["text"] for item in d1.trial("inst-claude-b")["items"]], [P3])

        # A fresh service process reloads the same persisted state and keys.
        host.stop()
        restarted = self.start_host(config, enabled=True)
        d1_transport.routes[ORIGIN] = restarted.port
        d2_transport.routes[ORIGIN] = restarted.port
        self.assertEqual([item["text"] for item in d1.trial("inst-claude-b")["items"]], [P3])
        self.assertEqual(
            service_request(
                restarted.port,
                "POST",
                "/memory-connect/mcp",
                token=token_a,
                payload={"jsonrpc": "2.0", "id": 13, "method": "tools/list"},
            ).status,
            401,
        )

        # Scan all non-business state/config/log files for private markers or raw secrets.
        serialized = "\n".join((
            json.dumps(trial_a, ensure_ascii=False),
            json.dumps(trial_b, ensure_ascii=False),
            json.dumps(trial_d2, ensure_ascii=False),
            json.dumps(events, ensure_ascii=False),
            restarted.logs,
        ))
        self.assert_redacted(serialized)
        self.assert_redacted(serialized, (device_token, token_a))
        self.assert_redacted(
            restarted.logs,
            (restarted.console.token, restarted.readonly_console.token),
        )
        for path in (
            config["private"] / "connect-state.json",
            config["anchor"] / "rollback-anchor.json",
            d1_profile / "state.json",
            config["runtime_env_file"],
        ):
            text = Path(path).read_text(encoding="utf-8")
            self.assertNotIn(device_token, text)
            self.assertNotIn(token_a, text)
        self.assertEqual(
            self.scan_nonsecret_files([
                config["private"],
                config["anchor"],
                d1_profile,
                config["work_dir"],
            ]),
            [],
        )

    def test_pairing_599_600_seconds_rate_limit_and_single_file_rollback(self):
        config = self.prepare_sqlite_host("expiry-rollback")
        host = self.start_host(config, enabled=True)
        client_clock = MutableClock(T0)
        connector, _transport, creds, _profile = self.connector(
            host.port,
            "onemem",
            clock=client_clock,
            profile_name="profile-expiry",
            source_name="expiry-599",
        )
        host_info = connector.discover_host(ORIGIN)["host"]
        prompt = connector.start_pairing(ORIGIN, "过期测试设备", host_info["installation_id"])
        connector_600, _transport_600, _creds_600, _profile_600 = self.connector(
            host.port,
            "expired",
            clock=client_clock,
            profile_name="profile-expired",
            source_name="expiry-600",
        )
        host_info_600 = connector_600.discover_host(ORIGIN)["host"]
        prompt_600 = connector_600.start_pairing(
            ORIGIN, "到期后兑换设备", host_info_600["installation_id"]
        )
        lookup = host.console.expect(
            "connect_lookup_pairing", {"user_code": prompt.user_code}
        )
        host.console.expect(
            "connect_decide_pairing",
            {
                "request_id": prompt.request_id,
                "user_code": prompt.user_code,
                "decision": "approve",
                "expected_epoch": lookup["epoch"],
            },
        )
        lookup_600 = host.console.expect(
            "connect_lookup_pairing", {"user_code": prompt_600.user_code}
        )
        host.console.expect(
            "connect_decide_pairing",
            {
                "request_id": prompt_600.request_id,
                "user_code": prompt_600.user_code,
                "decision": "approve",
                "expected_epoch": lookup_600["epoch"],
            },
        )
        self.set_clock(T0 + timedelta(seconds=599))
        client_clock.value = T0 + timedelta(seconds=599)
        claimed = connector.poll_pairing()
        self.assertTrue(claimed.device_id)
        self.set_clock(T0 + timedelta(seconds=600))
        client_clock.value = T0 + timedelta(seconds=600)
        with self.assertRaises(ConnectorFailure) as expired:
            connector_600.poll_pairing()
        self.assertEqual((expired.exception.status, expired.exception.code), (410, "pairing_expired"))
        self.assertEqual(len(host.console.expect("connect_devices")["devices"]), 1)

        # Seven creations inside one minute hit the per-source limit and return Retry-After.
        self.advance_clock(61)
        for index in range(6):
            item, _adapter, _store, _path = self.connector(
                host.port,
                "rate%d" % index,
                profile_name="profile-rate-%d" % index,
            )
            discovered = item.discover_host(ORIGIN)["host"]
            item.start_pairing(ORIGIN, "限流设备 %d" % index, discovered["installation_id"])
        limited, _adapter, _store, _path = self.connector(
            host.port, "rate-final", profile_name="profile-rate-final"
        )
        discovered = limited.discover_host(ORIGIN)["host"]
        with self.assertRaises(ConnectorFailure) as rate:
            limited.start_pairing(ORIGIN, "限流设备 final", discovered["installation_id"])
        self.assertEqual(rate.exception.code, "rate_limited")
        self.assertGreater(rate.exception.retry_after or 0, 0)
        self.advance_clock(61)

        # Register one device and issue one grant, then take a single-file state backup.
        device, _adapter, device_creds, _profile = self.connector(
            host.port, "rollback", profile_name="profile-rollback"
        )
        # Earlier independent rate-limit requests remain pending: sharing an
        # IP is not proof of ownership and cannot cancel them.
        self.register(device, host.console, "回滚测试设备", expected_pending=7)
        request = device.request_grant("inst-rollback", "Codex")
        issued = self.approve_grant(device, host.console, request, [P1], hours=24)
        self.assertEqual(device.trial("inst-rollback")["status"], "ready")
        old_state = (config["private"] / "connect-state.json").read_bytes()
        new_state = None

        device_detail = host.console.expect("connect_devices")["devices"]
        row = next(item for item in device_detail if item["label"] == "回滚测试设备")
        detail = host.console.expect("connect_device", {"device_id": row["device_id"]})
        host.console.expect(
            "connect_revoke",
            {
                "object_type": "grant",
                "object_id": issued.grant_id,
                "epoch": detail["epoch"],
                "request_id": "op-t09-rollback-source",
            },
        )
        new_state = (config["private"] / "connect-state.json").read_bytes()
        host.stop()
        (config["private"] / "connect-state.json").write_bytes(old_state)
        os.chmod(config["private"] / "connect-state.json", 0o600)
        rolled_back = self.start_host(config, enabled=True)
        self.assertEqual(
            service_request(rolled_back.port, "GET", "/memory-connect/v1/host").status,
            503,
        )
        old_token = device._app_token("inst-rollback")
        self.assertEqual(
            service_request(
                rolled_back.port,
                "POST",
                "/memory-connect/mcp",
                token=old_token,
                payload={"jsonrpc": "2.0", "id": 14, "method": "tools/list"},
            ).status,
            401,
        )
        self.assertEqual(
            rolled_back.console.call("connect_devices").status,
            503,
        )
        rolled_back.stop()
        (config["private"] / "connect-state.json").write_bytes(new_state)
        os.chmod(config["private"] / "connect-state.json", 0o600)

    def test_cross_process_stdio_survives_service_restart_and_fails_after_revoke(self):
        config = self.prepare_sqlite_host("stdio-restart")
        host = self.start_host(config, enabled=True)
        connector, adapter, creds, profile = self.connector(
            host.port, "onemem", profile_name="profile-stdio-restart"
        )
        self.register(connector, host.console, "跨进程客户端")
        request = connector.request_grant("inst-codex", "Codex")
        issued = self.approve_grant(connector, host.console, request, [P1, P2], hours=24)
        connector.bind_connection("codex", "inst-codex")

        device_token = creds.get("device", "onemem")
        app_token = connector._app_token("inst-codex")
        credential_file = self.root / "synthetic-stdio-credentials.json"
        credential_file.write_text(
            json.dumps({
                "synthetic_test_only": True,
                "values": [
                    {"namespace": "device", "key": "onemem", "value": device_token},
                    {"namespace": "app", "key": "onemem:inst-codex", "value": app_token},
                ],
            }),
            encoding="utf-8",
        )
        os.chmod(credential_file, 0o600)
        messages = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "synthetic-t09-client", "version": "1"},
                },
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "memory_bootstrap", "arguments": {}},
            },
        ]
        first_responses = self.run_stdio_process(
            profile_dir=profile,
            credential_file=credential_file,
            port=host.port,
            messages=messages,
        )
        by_id = {item["id"]: item for item in first_responses}
        self.assertEqual(
            [tool["name"] for tool in by_id[2]["result"]["tools"]],
            ["memory_bootstrap"],
        )
        first_items = by_id[3]["result"]["structuredContent"]["items"]
        self.assertEqual({item["text"] for item in first_items}, {P1, P2})
        self.assert_redacted(by_id[3])

        # Restart both server and stdio client processes against the same private state.
        host.stop()
        restarted = self.start_host(config, enabled=True)
        adapter.routes[ORIGIN] = restarted.port
        second_responses = self.run_stdio_process(
            profile_dir=profile,
            credential_file=credential_file,
            port=restarted.port,
            messages=messages,
        )
        second_by_id = {item["id"]: item for item in second_responses}
        self.assertEqual(
            {
                item["text"]
                for item in second_by_id[3]["result"]["structuredContent"]["items"]
            },
            {P1, P2},
        )

        device_rows = restarted.console.expect("connect_devices")["devices"]
        detail = restarted.console.expect(
            "connect_device", {"device_id": device_rows[0]["device_id"]}
        )
        restarted.console.expect(
            "connect_revoke",
            {
                "object_type": "grant",
                "object_id": issued.grant_id,
                "epoch": detail["epoch"],
                "request_id": "op-t09-revoke-stdio",
            },
        )
        revoked_responses = self.run_stdio_process(
            profile_dir=profile,
            credential_file=credential_file,
            port=restarted.port,
            messages=[messages[2], messages[3]],
        )
        self.assertTrue(all("error" in item and "result" not in item for item in revoked_responses))
        self.assertNotIn(P1, json.dumps(revoked_responses, ensure_ascii=False))
        self.assertNotIn(P2, json.dumps(revoked_responses, ensure_ascii=False))
        stored = json.loads(credential_file.read_text(encoding="utf-8"))
        self.assertNotIn(
            ("app", "onemem:inst-codex"),
            [(item["namespace"], item["key"]) for item in stored["values"]],
        )

        # A fresh process cannot revive the deleted application credential.
        after_restart = self.run_stdio_process(
            profile_dir=profile,
            credential_file=credential_file,
            port=restarted.port,
            messages=[messages[3]],
        )
        self.assertIn("error", after_restart[0])
        self.assertNotIn(P1, json.dumps(after_restart, ensure_ascii=False))

    def test_cross_process_same_path_replacement_rejects_old_grant(self):
        config = self.prepare_sqlite_host("same-path-replace")
        host = self.start_host(config, enabled=True)
        connector, _adapter, _creds, _profile = self.connector(
            host.port, "onemem", profile_name="profile-replace"
        )
        self.register(connector, host.console, "更换数据库设备")
        request = connector.request_grant("inst-replace", "Codex")
        self.approve_grant(connector, host.console, request, [P1], hours=24)
        token = connector._app_token("inst-replace")
        self.assertEqual(connector.trial("inst-replace")["status"], "ready")
        host.stop()

        replacement = self.root / "replacement-memory.db"
        backend = server.SQLiteBackend({
            "MEMORY_BACKEND": "sqlite",
            "MEMORY_DB_PATH": str(replacement),
        })
        title, content = build_markdown(
            "preference", "global", "回复语言", "REPLACEMENT-HIDDEN-MARKER"
        )
        with closing(backend._connect()) as conn, conn:
            backend._insert_doc(conn, "doc-replacement", title, content)
        os.replace(str(replacement), str(config["db_path"]))
        replaced = self.start_host(config, enabled=True)
        rejected = service_request(
            replaced.port,
            "POST",
            "/memory-connect/mcp",
            token=token,
            payload={
                "jsonrpc": "2.0",
                "id": 91,
                "method": "tools/call",
                "params": {"name": "memory_bootstrap", "arguments": {}},
            },
        )
        self.assertEqual(rejected.status, 401)
        self.assertNotIn(b"REPLACEMENT-HIDDEN-MARKER", rejected.raw)
        self.assertNotIn(P1.encode("utf-8"), rejected.raw)

    def test_missing_sqlite_is_unavailable_never_created_and_recovers_with_same_grant(self):
        config = self.prepare_sqlite_host("missing-db")
        host = self.start_host(config, enabled=True)
        connector, _adapter, _creds, _profile = self.connector(
            host.port, "onemem", profile_name="profile-missing-db"
        )
        self.register(connector, host.console, "缺库恢复设备")
        request = connector.request_grant("inst-missing", "Codex")
        self.approve_grant(connector, host.console, request, [P1], hours=24)
        token = connector._app_token("inst-missing")
        self.assertEqual(connector.trial("inst-missing")["status"], "ready")
        host.stop()

        moved = self.root / "moved-memory.db"
        os.replace(str(config["db_path"]), str(moved))
        missing = self.start_host(config, enabled=True)
        response = service_request(
            missing.port,
            "POST",
            "/memory-connect/mcp",
            token=token,
            payload={
                "jsonrpc": "2.0",
                "id": 92,
                "method": "tools/call",
                "params": {"name": "memory_bootstrap", "arguments": {}},
            },
        )
        self.assertEqual(response.status, 200)
        result = response.data["result"]["structuredContent"]
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["items"], [])
        self.assertFalse(config["db_path"].exists())
        os.replace(str(moved), str(config["db_path"]))
        recovered = service_request(
            missing.port,
            "POST",
            "/memory-connect/mcp",
            token=token,
            payload={
                "jsonrpc": "2.0",
                "id": 93,
                "method": "tools/call",
                "params": {"name": "memory_bootstrap", "arguments": {}},
            },
        )
        self.assertEqual(recovered.status, 200)
        self.assertEqual(
            [item["text"] for item in recovered.data["result"]["structuredContent"]["items"]],
            [P1],
        )

    def test_full_state_and_anchor_snapshot_restore_is_rejected(self):
        """Paired restore cannot revive a revoked grant when continuity is witnessed."""

        config = self.prepare_sqlite_host("full-rollback")
        host = self.start_host(config, enabled=True)
        connector, connector_transport, _creds, _profile = self.connector(
            host.port, "onemem", profile_name="profile-full-rollback"
        )
        self.register(connector, host.console, "整份回滚测试")
        request = connector.request_grant("inst-full-rollback", "Codex")
        issued = self.approve_grant(connector, host.console, request, [P1], hours=24)
        self.assertEqual(connector.trial("inst-full-rollback")["status"], "ready")
        old_app_token = connector._app_token("inst-full-rollback")
        old_state = (config["private"] / "connect-state.json").read_bytes()
        old_anchor = (config["anchor"] / "rollback-anchor.json").read_bytes()
        detail = host.console.expect(
            "connect_device",
            {
                "device_id": host.console.expect("connect_devices")["devices"][0]["device_id"]
            },
        )
        host.console.expect(
            "connect_revoke",
            {
                "object_type": "grant",
                "object_id": issued.grant_id,
                "epoch": detail["epoch"],
                "request_id": "op-t09-full-snapshot-revoke",
            },
        )
        host.stop()
        (config["private"] / "connect-state.json").write_bytes(old_state)
        (config["anchor"] / "rollback-anchor.json").write_bytes(old_anchor)
        os.chmod(config["private"] / "connect-state.json", 0o600)
        os.chmod(config["anchor"] / "rollback-anchor.json", 0o600)
        restored = self.start_host(config, enabled=True)
        connector_transport.routes[ORIGIN] = restored.port
        self.assertEqual(
            service_request(restored.port, "GET", "/memory-connect/v1/host").status,
            503,
        )
        denied = service_request(
            restored.port,
            "POST",
            "/memory-connect/mcp",
            token=old_app_token,
            payload={
                "jsonrpc": "2.0",
                "id": 94,
                "method": "tools/call",
                "params": {"name": "memory_bootstrap", "arguments": {}},
            },
        )
        self.assertEqual(denied.status, 401)
        self.assertNotIn(P1.encode("utf-8"), denied.raw)
        self.assertNotIn(P2.encode("utf-8"), denied.raw)
        self.assertEqual(
            restored.console.call("connect_devices").status,
            503,
        )
        with self.assertRaises(ConnectorFailure) as rejected:
            connector.trial("inst-full-rollback")
        self.assertNotIn(P1, str(rejected.exception))
        self.assertNotIn(P2, str(rejected.exception))

    def test_project_locked_console_cannot_manage_connections(self):
        config = self.prepare_sqlite_host(
            "locked-console", console_scope="global"
        )
        host = self.start_host(config, enabled=True)
        session = host.console.session().data
        self.assertTrue(session["locked"])
        self.assertEqual(session["connect"], {"enabled": False, "writable": False})
        self.assertEqual(host.console.call("connect_host").status, 403)
        self.assertEqual(host.readonly_console.call("connect_host").status, 403)

    def test_remote_config_conflict_external_edit_backup_and_cancel(self):
        config = self.prepare_sqlite_host("config-flow")
        host = self.start_host(config, enabled=True)
        connector, _adapter, _creds, _profile = self.connector(
            host.port, "onemem", profile_name="profile-config"
        )
        self.register(connector, host.console, "配置测试设备")
        request = connector.request_grant("inst-config", "Cursor")
        issued = self.approve_grant(connector, host.console, request, [P1], hours=24)
        connector.bind_connection("codex-work", "inst-config")

        client_path = self.root / "cursor-config.json"
        original = {
            "mcpServers": {"existing": {"command": "synthetic-existing"}},
            "unrelated": {"keep": True},
        }
        client_path.write_text(json.dumps(original, indent=2) + "\n", encoding="utf-8")
        planner = RemoteConfigPlanner(
            path_resolver=lambda _client: client_path,
            connector_script=ROOT / "src" / "onemem_connector.py",
        )
        preview = planner.preview("cursor", "codex-work")
        self.assertEqual(preview["state"], "new")
        externally_edited = {
            **original,
            "external_edit": "must-survive",
        }
        client_path.write_text(json.dumps(externally_edited, indent=2) + "\n", encoding="utf-8")
        with self.assertRaises(Issue):
            planner.commit("cursor", "codex-work", preview["ticket"], True)
        self.assertEqual(json.loads(client_path.read_text(encoding="utf-8")), externally_edited)

        refreshed = planner.preview("cursor", "codex-work")
        result = planner.commit("cursor", "codex-work", refreshed["ticket"], True)
        self.assertTrue(result["applied"])
        updated = json.loads(client_path.read_text(encoding="utf-8"))
        self.assertEqual(updated["unrelated"], original["unrelated"])
        self.assertEqual(updated["external_edit"], "must-survive")
        entry = updated["mcpServers"]["codex-work"]
        self.assertEqual(set(entry), {"command", "args"})
        serialized_entry = json.dumps(entry, ensure_ascii=False)
        self.assertNotIn(ORIGIN, serialized_entry)
        self.assertNotIn(str(config["db_path"]), serialized_entry)
        self.assertNotIn("mmcp_", serialized_entry)
        backup = client_path.parent / result["backup"]
        self.assertEqual(json.loads(backup.read_text(encoding="utf-8")), externally_edited)
        shutil.copy2(backup, client_path)
        self.assertEqual(json.loads(client_path.read_text(encoding="utf-8")), externally_edited)

        # Cancelling an unapplied setup clears local credentials and leaves an owner-visible orphan.
        connector.bind_connection("cursor-abandon", "inst-config")
        abandoned = connector.abandon_setup(
            "inst-config", connection_alias="cursor-abandon"
        )
        self.assertIsNotNone(abandoned["orphan"])
        self.assertIsNone(connector._app_token("inst-config"))
        host.console.expect(
            "connect_revoke",
            {
                "object_type": "grant",
                "object_id": issued.grant_id,
                "epoch": host.console.expect("connect_devices")["devices"][0]["epoch"],
                "request_id": "op-t09-revoke-orphan",
            },
        )

        sensitive = self.root / "sensitive-config.json"
        sensitive_original = b'{"mcpServers":{},"token":"sk-ONEMEMT09SYNTHETIC1234567890"}\n'
        sensitive.write_bytes(sensitive_original)
        sensitive_planner = RemoteConfigPlanner(
            path_resolver=lambda _client: sensitive,
            connector_script=ROOT / "src" / "onemem_connector.py",
        )
        with self.assertRaises(Issue):
            sensitive_planner.preview("cursor", "other")
        self.assertEqual(sensitive.read_bytes(), sensitive_original)
        self.assertEqual(list(self.root.glob("sensitive-config.json.onemem-*")), [])


class WeKnoraSimulatedIntegrationTests(IntegrationBase):
    def test_simulated_weknora_partial_timeout_recovery_inflight_revoke_and_isolation(self):
        fake = FakeWeKnoraServer()
        self.addCleanup(fake.close)
        fake.add_doc("doc-p1", "preference", "global", "回复语言", P1)
        fake.add_doc("doc-p2", "preference", "global", "评审结构", P2)
        fake.add_doc("doc-p3", "habit", "global", "评审习惯", P3)
        fake.add_doc("doc-p4", "preference", "global", "称呼", P4)
        fake.add_doc(
            "doc-private", "project", "private-project",
            "PRIVATE-PROJECT-MARKER", "私人项目合成内容。",
        )
        fake_before = hashlib.sha256(
            json.dumps(fake.docs, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        config = self.prepare_weknora_host(fake)
        host = self.start_host(config, enabled=True)
        self.assertFalse(host.ready["sqlite_loaded_at_ready"])
        # A WeKnora installation must not open SQLite.

        connector, _adapter, _creds, _profile = self.connector(
            host.port, "onemem", profile_name="profile-weknora"
        )
        self.register(connector, host.console, "WeKnora 模拟设备")
        request_a = connector.request_grant("inst-a", "Codex")
        request_b = connector.request_grant("inst-b", "Claude Code")
        issued_a = self.approve_grant(connector, host.console, request_a, [P1, P2], hours=24)
        issued_b = self.approve_grant(connector, host.console, request_b, [P3], hours=1)
        first = connector.trial("inst-a")
        self.assertEqual(first["status"], "ready")
        self.assertEqual({item["text"] for item in first["items"]}, {P1, P2})
        self.assert_redacted(first)
        self.assert_redacted(first, (SYNTHETIC_WEKNORA_KEY,))
        self.assertTrue(all(method == "GET" for method in fake.methods))
        self.assertEqual(fake.forbidden_paths, [])
        self.assertEqual(
            hashlib.sha256(
                json.dumps(fake.docs, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest(),
            fake_before,
        )

        # An index-only record pauses P1 while P2 remains independently verifiable.
        fake.fragments.add("doc-p1")
        partial = connector.trial("inst-a")
        self.assertEqual(partial["status"], "partial")
        self.assertEqual([item["text"] for item in partial["items"]], [P2])
        self.assertEqual(
            partial["coverage"],
            {"complete": False, "reasons": ["verification_incomplete"]},
        )
        self.assert_redacted(partial)
        fake.fragments.remove("doc-p1")
        self.assertEqual(connector.trial("inst-a")["status"], "ready")

        # A real slow remote catalog times out and must return unavailable with no content.
        fake.list_delay = 2.0
        timed_out = connector.trial("inst-a")
        self.assertEqual(timed_out["status"], "unavailable")
        self.assertEqual(timed_out["items"], [])
        self.assertIsNone(timed_out["context_revision"])
        self.assert_redacted(timed_out)
        fake.list_delay = 0.0
        recovered = connector.trial("inst-a")
        self.assertEqual(recovered["status"], "ready")

        # Hold the final original read, revoke A, then release it: no text is sent.
        token_a = connector._app_token("inst-a")
        fake.hold_doc = "doc-p2"
        response_box = {}

        def request_bootstrap():
            response_box["result"] = service_request(
                host.port,
                "POST",
                "/memory-connect/mcp",
                token=token_a,
                payload={
                    "jsonrpc": "2.0",
                    "id": 88,
                    "method": "tools/call",
                    "params": {"name": "memory_bootstrap", "arguments": {}},
                },
            )

        thread = threading.Thread(target=request_bootstrap)
        thread.start()
        self.assertTrue(fake.entered.wait(timeout=5))
        devices = host.console.expect("connect_devices")["devices"]
        detail = host.console.expect("connect_device", {"device_id": devices[0]["device_id"]})
        host.console.expect(
            "connect_revoke",
            {
                "object_type": "grant",
                "object_id": issued_a.grant_id,
                "epoch": detail["epoch"],
                "request_id": "op-t09-weknora-inflight-revoke",
            },
        )
        fake.release.set()
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        response = response_box["result"]
        self.assertEqual(response.status, 401)
        self.assertEqual(response.data, {"error": "unauthorized"})
        self.assertNotIn(P2.encode("utf-8"), response.raw)
        self.assertNotIn(P1.encode("utf-8"), response.raw)
        fake.hold_doc = None

        # B remains available after A is revoked; expiry is exact at the stored deadline.
        self.assertEqual([item["text"] for item in connector.trial("inst-b")["items"]], [P3])
        b_expiry = datetime.fromisoformat(issued_b.expires_at.replace("Z", "+00:00"))
        self.set_clock(b_expiry)
        with self.assertRaises(ConnectorFailure) as expired:
            connector.trial("inst-b")
        self.assertEqual(expired.exception.code, "grant_unavailable")

        serialized = "\n".join([
            json.dumps(first, ensure_ascii=False),
            json.dumps(partial, ensure_ascii=False),
            json.dumps(timed_out, ensure_ascii=False),
            json.dumps(recovered, ensure_ascii=False),
            host.logs,
        ])
        self.assert_redacted(serialized)
        self.assert_redacted(serialized, (SYNTHETIC_WEKNORA_KEY, token_a))
        self.assertEqual(
            self.scan_nonsecret_files([config["private"], config["anchor"], config["work_dir"]]),
            [],
        )
        self.assertTrue(all(method == "GET" for method in fake.methods))
        self.assertEqual(fake.forbidden_paths, [])

    def test_same_name_installations_exchange_and_address_identity_change_do_not_share_credentials(self):
        fake1 = FakeWeKnoraServer()
        fake2 = FakeWeKnoraServer(created_at="2026-02-01T00:00:00Z")
        self.addCleanup(fake1.close)
        self.addCleanup(fake2.close)
        fake1.add_doc("doc-p1", "preference", "global", "回复语言", "HOST-ONE-ONLY")
        fake2.add_doc("doc-p1", "preference", "global", "回复语言", "HOST-TWO-ONLY")
        host1_cfg = self.prepare_weknora_host(fake1, name="host-one")
        host2_cfg = self.prepare_weknora_host(fake2, name="host-two")
        host1 = self.start_host(host1_cfg, enabled=True)
        host2 = self.start_host(host2_cfg, enabled=True)
        connector, adapter, _creds, _profile = self.connector(
            host1.port, "onemem", profile_name="profile-hosts"
        )
        self.register(connector, host1.console, "同名主机")
        request = connector.request_grant("inst-host", "Codex")
        issued = self.approve_grant(connector, host1.console, request, ["HOST-ONE-ONLY"], hours=24)
        self.assertEqual([item["text"] for item in connector.trial("inst-host")["items"]], ["HOST-ONE-ONLY"])
        token = connector._app_token("inst-host")

        # Same KB/document IDs on a different physical installation never accept H1's grant.
        rejected = service_request(
            host2.port,
            "POST",
            "/memory-connect/mcp",
            token=token,
            payload={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        self.assertEqual(rejected.status, 401)
        self.assertNotIn(b"HOST-TWO-ONLY", rejected.raw)

        # Changing the address to an installation with a different host identity is blocked.
        adapter.routes[ORIGIN] = host2.port
        with self.assertRaises(ConnectorFailure) as identity:
            connector.trial("inst-host")
        self.assertEqual(identity.exception.code, "identity_changed")
        adapter.routes[ORIGIN] = host1.port
        self.assertEqual([item["text"] for item in connector.trial("inst-host")["items"]], ["HOST-ONE-ONLY"])
        self.assertTrue(issued.grant_id)


class DistributionAndRuntimeTests(IntegrationBase):
    def test_staged_python_docker_and_desktop_trees_actually_import_without_real_runtime(self):
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        try:
            import tomllib
        except ImportError:
            tomllib = None
        if tomllib is not None:
            metadata = tomllib.loads(pyproject)
            packages = metadata["tool"]["setuptools"]["packages"]
            modules = metadata["tool"]["setuptools"]["py-modules"]
        else:
            import ast

            packages = ast.literal_eval(
                re.search(r"(?m)^packages\s*=\s*(\[[^\n]*\])", pyproject).group(1)
            )
            modules = ast.literal_eval(
                re.search(r"(?m)^py-modules\s*=\s*(\[[^\n]*\])", pyproject).group(1)
            )
        self.assertIn("onemem_connect", packages)
        self.assertIn("onemem_console", packages)
        self.assertIn("onemem_connector", modules)
        self.assertIn("server", modules)

        # Python distribution layout (wheel build itself is unavailable offline).
        python_tree = self.root / "python-layout"
        (python_tree / "src").mkdir(parents=True)
        for module in modules:
            filename = module if Path(module).suffix == ".py" else module + ".py"
            shutil.copy2(ROOT / "src" / filename, python_tree / "src" / filename)
        for package in packages:
            source = ROOT / "src" / package
            destination = python_tree / "src" / package
            destination.mkdir()
            suffix = {".py"} | ({".html", ".js", ".css"} if package == "onemem_console" else set())
            for path in source.iterdir():
                if path.is_file() and path.suffix in suffix:
                    shutil.copy2(path, destination / path.name)

        # Exact static COPY layout used by the Dockerfile, in a temp directory.
        docker_tree = self.root / "docker-layout"
        docker_tree.mkdir()
        dockerfile = (ROOT / "deploy" / "Dockerfile").read_text(encoding="utf-8")
        copy_lines = []
        continuation = ""
        for line in dockerfile.splitlines():
            joined = continuation + line.rstrip("\\")
            if line.rstrip().endswith("\\"):
                continuation = joined + " "
                continue
            continuation = ""
            if line.startswith("COPY "):
                copy_lines.append(shlex.split(line)[1:])
        self.assertGreaterEqual(len(copy_lines), 3)
        for parts in copy_lines:
            sources, destination = parts[:-1], parts[-1].removeprefix("/app/")
            target_dir = docker_tree / destination if destination else docker_tree
            if destination.endswith(".py"):
                shutil.copy2(ROOT / sources[0], docker_tree / Path(destination).name)
                continue
            target_dir.mkdir(parents=True, exist_ok=True)
            for glob in sources:
                for source in sorted(ROOT.glob(glob)):
                    if source.is_file():
                        shutil.copy2(source, target_dir / source.name)

        # Desktop staging reuses the production build.stage function.
        spec = importlib.util.spec_from_file_location(
            "desktop_build_t09", ROOT / "deploy" / "desktop" / "build.py"
        )
        desktop_build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(desktop_build)
        desktop_tree = self.root / "desktop-layout"
        desktop_tree.mkdir()
        with mock.patch.object(desktop_build, "copy_runtime"):
            desktop_build.stage(
                desktop_tree, "linux-x64", self.root / "unused-runtime"
            )

        imports = (
            "import server, onemem_connector, onemem_connect, onemem_console;"
            "import onemem_connect.connector, onemem_connect.sqlite_source, "
            "onemem_connect.weknora_source, onemem_console.remote_config;"
            "assert callable(server.handle_rpc);"
            "assert hasattr(onemem_console.Console, 'call');"
        )
        for tree in (
            python_tree / "src",
            docker_tree,
            desktop_tree / "src",
        ):
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-S", "-c",
                 "import sys; sys.path.insert(0, sys.argv[1]); " + imports,
                 str(tree)],
                cwd=str(self.root),
                env={
                    "PATH": os.environ.get("PATH", ""),
                    "HOME": str(self.home),
                    "LANG": "C.UTF-8",
                },
                text=True,
                capture_output=True,
                timeout=20,
            )
            self.assertEqual(result.returncode, 0, (tree, result.stderr))

        entrypoints = (
            ([sys.executable, "-I", "-B", "-S", str(python_tree / "src" / "onemem_connector.py"), "--version"], "OneMem connector"),
            ([sys.executable, "-I", "-B", "-S", str(docker_tree / "server.py"), "--version"], server.VERSION),
            ([sys.executable, "-I", "-B", "-S", "-X", "utf8", str(desktop_tree / "launcher.py"), "--version"], server.VERSION),
        )
        for command, expected in entrypoints:
            result = subprocess.run(
                command,
                cwd=str(self.root),
                env={
                    "PATH": os.environ.get("PATH", ""),
                    "HOME": str(self.home),
                    "LANG": "C.UTF-8",
                },
                text=True,
                capture_output=True,
                timeout=20,
            )
            self.assertEqual(result.returncode, 0, (command, result.stderr))
            self.assertIn(expected, result.stdout)

        for asset in ("connect-client.html", "client-connect.js", "client-connect.css"):
            self.assertTrue((docker_tree / "onemem_console" / asset).is_file())
            self.assertTrue((desktop_tree / "src" / "onemem_console" / asset).is_file())
        self.assertFalse(list(desktop_tree.rglob(".env")))
        self.assertFalse(list(desktop_tree.rglob("*.db")))
        self.assertFalse(list(desktop_tree.rglob("*.pem")))


if __name__ == "__main__":
    unittest.main()
