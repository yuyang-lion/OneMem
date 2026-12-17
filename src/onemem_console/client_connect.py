"""Fixed new-device connector console (T08).

This is a separate loopback console for a computer connecting to an existing
OneMem host.  It has no project, memory database, capture or owner-management
surface.  Its browser UI can only perform the fixed actions below through the
same authenticated session/CSRF transport used by the host console.
"""
from __future__ import annotations

import secrets
import threading
import time
from pathlib import Path

from . import CLIENT_ACTIONS, CLIENT_WRITE, ConnectIssue, ConsoleServer, Handler
from . import clients
from .remote_config import RemoteConfigPlanner
from .manage import Issue
from onemem_connect.connector import (
    CONNECTOR_LABELS,
    Connector,
    ConnectorFailure,
)


class ClientConnectConsole:
    def __init__(
        self,
        connector: Connector,
        *,
        planner=None,
        path_resolver=None,
        connector_script=None,
        version="1.1.0",
    ) -> None:
        self.connector = connector
        self.planner = planner or RemoteConfigPlanner(
            path_resolver=path_resolver,
            connector_script=connector_script,
        )
        root = Path(__file__).parent
        self.assets = {
            url: ((root / name).read_bytes(), mime)
            for url, (name, mime) in {
                "/": ("connect-client.html", "text/html"),
                "/style.css": ("style.css", "text/css"),
                "/client-connect.css": ("client-connect.css", "text/css"),
                "/client-connect.js": ("client-connect.js", "text/javascript"),
            }.items()
        }
        self.csrf = secrets.token_urlsafe(32)
        self.version = version
        self.bound = None
        self.connect_owner = None
        self._lock = threading.RLock()

    def _raise_failure(self, failure: ConnectorFailure):
        if failure.code in (
            "invalid_target", "invalid_alias", "invalid_request", "invalid_device_label",
            "invalid_app_instance", "invalid_app_label", "invalid_capability",
        ):
            status = 400
        elif failure.code == "rate_limited" or failure.status == 429:
            status = 429
        elif failure.status and failure.status >= 500 or failure.code in (
            "service_timeout", "service_unreachable", "service_unavailable",
            "tls_verification_failed", "tls_error", "credential_store_failed",
        ):
            status = 503
        else:
            # All remote authorization failures stay 409 here.  HTTP 401 in
            # this console is reserved for the local browser session token.
            status = 409
        raise ConnectIssue(
            failure.message,
            status=status,
            code=failure.code,
            retry_after=failure.retry_after,
        ) from None

    def _call(self, action, params):
        connector = self.connector
        required = lambda name: params[name] if name in params else (_ for _ in ()).throw(ValueError())
        recheck = params.get("recheck_address", False)
        if type(recheck) is not bool:
            raise ValueError()

        if action == "client_session":
            return {
                "mode": "connector",
                "version": self.version,
                "alias": connector.alias,
                "csrf": self.csrf,
                "persistent_config_supported": connector.persistent_config_supported,
                "supported_clients": [
                    {"client": code, "label": label}
                    for code, label in CONNECTOR_LABELS.items()
                    if code in clients.LABELS
                ],
            }
        if action == "client_status":
            result = connector.status()
            result["supported_clients"] = [
                {"client": code, "label": label}
                for code, label in CONNECTOR_LABELS.items()
                if code in clients.LABELS
            ]
            return result
        if action == "client_discover":
            return connector.discover_host(
                required("url"),
                recheck_address=recheck,
            )
        if action == "client_confirm_address":
            return connector.confirm_address(
                required("url"),
                expected_installation_id=required("expected_installation_id"),
                recheck_address=recheck,
            )
        if action == "client_pair":
            return connector.start_pairing(
                required("url"),
                required("device_label"),
                required("expected_installation_id"),
                recheck_address=recheck,
            ).as_dict()
        if action == "client_poll_pairing":
            result = connector.poll_pairing()
            return result.as_dict()
        if action == "client_cancel_pairing":
            return connector.cancel_pairing()
        if action == "client_request_grant":
            client = required("client")
            if type(client) is not str or client not in CONNECTOR_LABELS or client not in clients.LABELS:
                raise ValueError()
            return connector.request_grant(client, CONNECTOR_LABELS[client]).as_dict()
        if action == "client_poll_grant":
            result = connector.poll_grant(required("request_id"))
            return result.as_dict()
        if action == "client_cancel_grant":
            return connector.cancel_grant(required("request_id"))
        if action == "client_trial":
            client = required("client")
            if type(client) is not str or client not in CONNECTOR_LABELS or client not in clients.LABELS:
                raise ValueError()
            max_chars = params.get("max_chars")
            return connector.trial(client, max_chars=max_chars)
        if action == "client_preview_config":
            client = required("client")
            if type(client) is not str or client not in CONNECTOR_LABELS or client not in clients.LABELS:
                raise ValueError()
            if not connector.persistent_config_supported:
                raise ConnectIssue(
                    "受保护凭据存储不可用，不能持久保存客户端配置；仍可在本进程完成试读。",
                    status=409,
                    code="credentials_required",
                )
            alias = required("alias")
            connector.check_connection_alias(alias, client)
            plan = self.planner.preview(client, alias)
            connector.bind_connection(alias, client)
            if plan["state"] == "configured":
                # Recover a client entry left behind by a previous interrupted
                # commit without rewriting the file or duplicating evidence.
                connector.mark_config_applied(alias, record=False)
            return plan
        if action == "client_commit_config":
            if not connector.persistent_config_supported:
                raise ConnectIssue(
                    "受保护凭据存储不可用，不能持久保存客户端配置。",
                    status=409,
                    code="credentials_required",
                )
            client = required("client")
            alias = required("alias")
            if type(client) is not str or client not in CONNECTOR_LABELS or client not in clients.LABELS:
                raise ValueError()
            connector.require_connection(alias, client)
            result = self.planner.commit(
                client,
                alias,
                required("ticket"),
                required("confirm"),
            )
            connector.mark_config_applied(alias)
            return result
        if action == "client_cancel_setup":
            client = required("client")
            if type(client) is not str or client not in CONNECTOR_LABELS or client not in clients.LABELS:
                raise ValueError()
            return connector.abandon_setup(client, connection_alias=required("alias"))
        if action == "client_clear_orphan":
            return connector.clear_orphan(required("grant_id"))
        raise ValueError()

    def call(self, action, params):
        if action not in CLIENT_ACTIONS or not isinstance(params, dict):
            raise ValueError()
        if params.keys() - CLIENT_ACTIONS[action]:
            raise ValueError()
        try:
            with self._lock:
                return self._call(action, params)
        except ConnectorFailure as failure:
            self._raise_failure(failure)
        except Issue:
            raise


def serve_client_connect(
    connector: Connector,
    *,
    port=0,
    open_browser=False,
    path_resolver=None,
    connector_script=None,
):
    app = ClientConnectConsole(
        connector,
        path_resolver=path_resolver,
        connector_script=connector_script,
    )
    with ConsoleServer(("127.0.0.1", port), Handler) as http:
        http.app = app
        http.authority = f"127.0.0.1:{http.server_port}"
        http.desktop = None
        token = secrets.token_urlsafe(32)
        http.auth = ("Bearer " + token).encode()
        http.expires = time.monotonic() + 3600
        link = f"http://{http.authority}/#{token}"
        print("OneMem · 新电脑接入（链接有效期 1 小时，请勿分享，Ctrl+C 停止）", flush=True)
        if open_browser:
            def launch():
                import webbrowser
                try:
                    if webbrowser.open(link):
                        return
                except (OSError, webbrowser.Error):
                    pass
                print("请在本机浏览器打开完整链接。", link, sep="\n", flush=True)
            threading.Thread(target=launch, daemon=True).start()
        else:
            print(link, flush=True)
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


__all__ = ["ClientConnectConsole", "CLIENT_ACTIONS", "CLIENT_WRITE", "serve_client_connect"]
