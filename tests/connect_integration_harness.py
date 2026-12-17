"""Subprocess fixtures for T09 end-to-end integration tests.

This module is test-only.  It starts the real OneMem HTTP handlers and
trusted local console on loopback ports using temporary state, a temporary
SQLite database, or a local simulated WeKnora endpoint.  It never loads the
default installation configuration.
"""
from __future__ import annotations

import argparse
from datetime import timezone
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import time
from urllib.parse import urlsplit

from connect_continuity_helpers import FileContinuityWitness


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))


def _utc(value):
    return value.astimezone(timezone.utc)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_clock(path):
    from datetime import datetime

    text = Path(path).read_text(encoding="utf-8").strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    value = datetime.fromisoformat(text)
    if value.tzinfo is None:
        raise ValueError("test clock must include a timezone")
    return _utc(value)


class LoopbackWeKnoraTransport:
    """Minimal simulated WeKnora client restricted to 127.0.0.1 over HTTP."""

    def __init__(self, base_url):
        self._base = self._validated_base(base_url)

    @staticmethod
    def _validated_base(value):
        parsed = urlsplit(value)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in ("127.0.0.1", "localhost")
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("simulated WeKnora must be loopback HTTP")
        return parsed

    def __call__(self, cfg, method, path, payload=None, *, retry=True, timeout=20):
        import http.client

        if method not in ("GET", "POST"):
            raise ValueError("unsupported simulated method")
        base = self._base
        port = base.port or 80
        target = (base.path.rstrip("/") + path) if base.path else path
        body = None
        headers = {"Accept": "application/json", "X-API-Key": cfg["WEKNORA_API_KEY"]}
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        connection = http.client.HTTPConnection(base.hostname, port, timeout=timeout)
        try:
            connection.request(method, target, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            data = json.loads(raw.decode("utf-8")) if raw.strip() else {}
            return response.status, data
        finally:
            connection.close()


def _build_host_services(config):
    from onemem_connect import (
        BootstrapService,
        ConnectRuntime,
        GrantsService,
        LocalOwnerAuthorizer,
        OwnerService,
        PairingService,
        SourceManifestProvider,
        SQLiteMemorySource,
        SQLiteTargetProvider,
        StateStore,
        WeKnoraMemorySource,
        WeKnoraTargetProvider,
    )

    clock_path = config["clock_path"]
    clock = lambda: read_clock(clock_path)
    scope = config["scope"]
    backend = config["backend"]
    if backend == "sqlite":
        target_provider = SQLiteTargetProvider(config["sqlite_path"], scope=scope)
    elif backend == "weknora":
        weknora_cfg = config["weknora_cfg"]
        transport = LoopbackWeKnoraTransport(weknora_cfg["WEKNORA_BASE_URL"])
        target_provider = WeKnoraTargetProvider(
            weknora_cfg,
            transport=transport,
            scope=scope,
            timeout_seconds=float(config.get("source_timeout_seconds", 1.5)),
        )
    else:
        raise ValueError("unknown test backend")

    store = StateStore(
        config["private_dir"],
        anchor_dir=config["anchor_dir"],
        clock=clock,
        target_provider=target_provider,
        continuity_witness=FileContinuityWitness(config["continuity_witness_path"]),
    )
    authorizer = LocalOwnerAuthorizer()
    pairing = PairingService(
        store,
        pairing_key=bytes.fromhex(config["pairing_key_hex"]),
        owner_authorizer=authorizer,
        clock=clock,
    )
    if backend == "sqlite":
        source = SQLiteMemorySource(
            store,
            config["sqlite_path"],
            scope=scope,
            deadline_seconds=float(config.get("source_deadline_seconds", 1.5)),
        )
    else:
        weknora_cfg = config["weknora_cfg"]
        transport = LoopbackWeKnoraTransport(weknora_cfg["WEKNORA_BASE_URL"])
        source = WeKnoraMemorySource(
            store,
            weknora_cfg,
            scope=scope,
            transport=transport,
            deadline_seconds=float(config.get("source_deadline_seconds", 1.5)),
            final_reserve_seconds=min(
                0.2, max(0.01, float(config.get("source_deadline_seconds", 1.5)) / 5)
            ),
            clock=clock,
        )
    manifest = SourceManifestProvider(
        store,
        source,
        clock=clock,
        deadline_seconds=float(config.get("source_deadline_seconds", 1.5)),
    )
    grants = GrantsService(
        store,
        grants_key=bytes.fromhex(config["grants_key_hex"]),
        owner_authorizer=authorizer,
        clock=clock,
        manifest_provider=manifest,
    )
    bootstrap = BootstrapService(grants, manifest, clock=clock)
    owner = OwnerService(
        store,
        pairing,
        grants,
        authorizer=authorizer,
        clock=clock,
        bootstrap=bootstrap,
    )
    runtime = ConnectRuntime.from_services(
        pairing,
        grants,
        enabled=True,
        mcp_handlers={"memory_bootstrap": bootstrap.handle_tool},
        legacy_token=config["legacy_token"],
        server_version="1.1.0",
    )
    if config.get("test_distinct_sources") is True:
        def source_resolver(handler):
            header = handler.headers.get("X-OneMem-Test-Source", "")
            if type(header) is str and 1 <= len(header) <= 128:
                return "test-source:" + header
            client = getattr(handler, "client_address", None)
            return "test-peer:" + (str(client[0]) if client else "unknown")

        runtime.source_resolver = source_resolver
    return owner, runtime


def _start_mcp_server(runtime):
    from http.server import ThreadingHTTPServer

    import server

    class TestServer(ThreadingHTTPServer):
        daemon_threads = True

    http = TestServer(("127.0.0.1", 0), server.MCPHTTPHandler)
    http.project_profiles = None
    http.connect_runtime = runtime
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    return http, thread


def _start_console_server(owner_service, config, *, writable):
    import onemem_console as console
    import server

    app = console.Console(
        server,
        config["console_cfg"],
        writable=writable,
        reminder_dir=str(Path(config["work_dir"]) / "reviews"),
        env_file=config["runtime_env_file"],
        connect_owner=owner_service if config.get("connect_enabled", True) else None,
    )
    http = console.ConsoleServer(("127.0.0.1", 0), console.Handler)
    http.app = app
    http.authority = f"127.0.0.1:{http.server_port}"
    token = secrets.token_urlsafe(32)
    http.auth = ("Bearer " + token).encode()
    http.expires = time.monotonic() + 3600
    http.desktop = None
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    return http, thread, token


def serve_host(config_path):
    config = read_json(config_path)
    full_config = (
        read_json(config["service_config"])
        if isinstance(config.get("service_config"), str)
        else config
    )
    owner = None
    runtime = None
    if config["connect_enabled"]:
        owner, runtime = _build_host_services(full_config)
    mcp_http, mcp_thread = _start_mcp_server(runtime)
    writable_http, writable_thread, writable_token = _start_console_server(
        owner, full_config, writable=True
    )
    readonly_http, readonly_thread, readonly_token = _start_console_server(
        owner, full_config, writable=False
    )
    ready = {
        "service_port": mcp_http.server_port,
        "console_port": writable_http.server_port,
        "readonly_console_port": readonly_http.server_port,
        "sqlite_loaded_at_ready": "sqlite3" in sys.modules,
    }
    token_path = Path(full_config["work_dir"]) / "ephemeral-console-tokens.json"
    token_path.write_text(
        json.dumps(
            {
                "writable": writable_token,
                "readonly": readonly_token,
            },
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    os.chmod(token_path, 0o600)
    ready["console_tokens_file"] = str(token_path)
    print(json.dumps(ready, ensure_ascii=False, separators=(",", ":")), flush=True)
    try:
        while True:
            line = sys.stdin.readline()
            if not line or line.strip() == "stop":
                break
    finally:
        for http in (mcp_http, writable_http, readonly_http):
            http.shutdown()
            http.server_close()
        for thread in (mcp_thread, writable_thread, readonly_thread):
            thread.join(timeout=5)
    return 0


class _FileCredentialStore:
    """Test-only protected-store stand-in for cross-process connector tests.

    Production code uses the macOS Keychain where supported.  This fixture
    stores only synthetic test credentials in a private temporary file so the
    same filesystem behaviour can be exercised on every test platform.
    """

    persistent = True

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._values = self._read()

    def _read(self):
        if not self.path.exists():
            return {}
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        values = {}
        for item in raw.get("values", []):
            values[(item["namespace"], item["key"])] = item["value"]
        return values

    def _write(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        payload = {
            "synthetic_test_only": True,
            "values": [
                {"namespace": namespace, "key": key, "value": value}
                for (namespace, key), value in sorted(self._values.items())
            ],
        }
        temporary = self.path.with_name(self.path.name + ".tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        descriptor = os.open(str(temporary), flags, 0o600)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(str(temporary), self.path)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def get(self, namespace, key):
        with self._lock:
            return self._values.get((namespace, key))

    def set(self, namespace, key, value):
        with self._lock:
            self._values[(namespace, key)] = value
            self._write()

    def delete(self, namespace, key):
        with self._lock:
            self._values.pop((namespace, key), None)
            self._write()

    def close(self):
        return None


class _LoopbackConnectorTransport:
    def __init__(self, origin, port):
        self.origin = origin
        self.port = int(port)

    def request(self, method, url, *, headers=None, body=None, timeout=None):
        import http.client

        from onemem_connect.connector import HTTPResponse

        parsed = urlsplit(url)
        actual = f"{parsed.scheme}://{parsed.netloc}"
        if actual != self.origin:
            raise AssertionError("connector target changed unexpectedly")
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout or 2)
        try:
            connection.request(method, parsed.path, body=body, headers=dict(headers or {}))
            response = connection.getresponse()
            raw = response.read(256 * 1024 + 1)
            response_headers = {
                str(key).lower(): str(value) for key, value in response.getheaders()
            }
            return HTTPResponse(response.status, response_headers, raw)
        finally:
            connection.close()


def serve_stdio(config_path):
    config = read_json(config_path)
    from onemem_connect.connector import Connector, stdio_bridge

    transport = _LoopbackConnectorTransport(config["origin"], config["service_port"])
    credentials = _FileCredentialStore(config["credential_file"])
    connector = Connector.for_connection(
        config["connection_alias"],
        transport=transport,
        profile_dir=config["profile_dir"],
        credential_store=credentials,
        clock=lambda: read_clock(config["clock_path"]),
        timeout=2.0,
    )
    return stdio_bridge(connector, stdin=sys.stdin, stdout=sys.stdout)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("serve-host", "stdio"))
    parser.add_argument("config", type=Path)
    args = parser.parse_args(argv)
    if args.mode == "serve-host":
        return serve_host(args.config)
    return serve_stdio(args.config)


if __name__ == "__main__":
    raise SystemExit(main())
