"""New-device connector for explicitly trusted OneMem HTTPS services (T08).

The connector has no database access and never offers owner management.  It
discovers a pinned host identity over verified TLS, negotiates device pairing
and per-application grants, and relays only the restricted ``memory_bootstrap``
MCP tool.  Credentials live in an injected protected store (or process memory);
ordinary profile state contains only non-secret metadata.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shlex
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple
from urllib.parse import urlsplit


CONNECTOR_PROTOCOL_VERSION = "v1"
CONNECTOR_STATE_VERSION = 1
CONNECTOR_DEFAULT_POLL_SECONDS = 5
CONNECTOR_DEFAULT_TIMEOUT_SECONDS = 10.0
CONNECTOR_MAX_RESPONSE_BYTES = 256 * 1024
CONNECTOR_MAX_STDIO_LINE_BYTES = 16 * 1024
CONNECTOR_LABELS = {
    "codex": "Codex",
    "claude": "Claude Code",
    "cursor": "Cursor",
    "workbuddy": "WorkBuddy",
}
CONNECTOR_ALLOWED_METHODS = frozenset({
    "initialize", "notifications/initialized", "ping", "tools/list", "tools/call",
})
CONNECTOR_EVIDENCE_KINDS = (
    "app_requested", "config_applied", "trial_succeeded", "model_adopted",
)

_ALIAS_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_APP_INSTANCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_USER_CODE_RE = re.compile(r"^[A-Z2-9]{4}-[A-Z2-9]{4}$")
_SECRET_KEY_NAMES = frozenset({
    "token", "device_token", "app_token", "claim_code", "device_code", "user_code",
    "authorization", "password", "secret", "api_key",
})
_STATE_THREAD_LOCK_GUARD = threading.Lock()
_STATE_THREAD_LOCKS: Dict[str, threading.RLock] = {}

_SAFE_MESSAGES = {
    "invalid_target": "只支持明确的 HTTPS 服务地址，且不能包含账号、路径、查询或片段。",
    "tls_verification_failed": "HTTPS 证书校验失败，连接已停止。",
    "tls_error": "HTTPS 安全连接失败，连接已停止。",
    "redirect_blocked": "服务返回重定向；为避免凭据跨目标发送，已停止。",
    "service_timeout": "OneMem 服务响应超时，请稍后重试。",
    "service_unreachable": "无法连接 OneMem 服务，请检查网络后重试。",
    "service_unavailable": "OneMem 服务暂不可用，请稍后重试。",
    "invalid_response": "OneMem 服务返回了无法核验的响应。",
    "response_unconfirmed": "服务端响应无法确认，本地请求状态保持不变。",
    "protocol_unsupported": "服务不支持本连接器所需的 HTTPS 直连协议。",
    "identity_changed": "主机标识已变化，旧连接已停止；请在可信端重新核对。",
    "identity_mismatch": "主机标识与可信端确认的不一致，连接已停止。",
    "verification_required": "服务地址已变化，请先在可信端重新核对主机标识。",
    "pairing_denied": "设备登记请求已被拒绝。",
    "pairing_expired": "配对请求已过期，请重新获取短码。",
    "pairing_cancelled": "配对请求已取消。",
    "pairing_consumed": "配对请求已经领取，不能再次使用。",
    "pairing_not_found": "未找到对应的配对请求。",
    "no_pending_pairing": "当前没有等待中的配对请求。",
    "already_registered": "此连接别名已经登记设备；如需换机，请使用新的本地连接别名。",
    "no_registered_device": "请先完成设备登记。",
    "device_authorization_required": "设备凭据不可用，请重新完成登记。",
    "grant_denied": "应用读取申请已被拒绝；其他有效授权不受影响。",
    "grant_expired": "应用读取申请已过期，请重新申请。",
    "grant_cancelled": "应用读取申请已取消。",
    "grant_consumed": "应用读取申请已经领取，不能再次使用。",
    "grant_not_found": "未找到对应的应用读取申请。",
    "grant_unavailable": "应用授权已撤销或失效，没有返回任何记忆内容。",
    "authorization_required": "此应用尚未取得有效授权，请先申请读取权限。",
    "request_pending": "该应用已有等待中的读取申请，请先完成或取消。",
    "alias_in_use": "该连接别名已绑定到其他设备或应用，请换一个名称。",
    "connection_not_found": "未找到对应的本地连接别名。",
    "abandon_unsupported": "配置已写入客户端；请先在客户端移除该连接，再清理授权。",
    "credentials_required": "受保护凭据存储不可用，不能持久保存客户端配置。",
    "credential_store_failed": "受保护凭据存储操作失败，未保存任何明文凭据。",
    "state_corrupt": "连接器本地状态损坏或格式未知，已拒绝继续。",
    "state_insecure": "连接器本地状态权限或路径不安全，已拒绝继续。",
    "state_write_failed": "无法安全保存连接器本地状态。",
    "invalid_device_label": "设备名称无效，请填写 1 至 64 个字符。",
    "invalid_alias": "连接别名需以小写字母开头，仅含小写字母、数字、连字符或下划线。",
    "invalid_app_instance": "应用实例标识无效。",
    "invalid_app_label": "应用名称无效。",
    "invalid_capability": "仅支持申请 bootstrap.read 只读能力。",
    "invalid_request": "请求参数无效。",
    "invalid_user_code": "短码不匹配，请重新核对。",
    "rate_limited": "操作过于频繁，请稍后重试。",
    "not_found": "请求的对象不存在。",
    "method_not_allowed": "请求方法不受支持。",
    "unsupported_media_type": "请求媒体类型不受支持。",
    "tool_unavailable": "该工具不在受限应用中，已拒绝。",
}


class ConnectorFailure(RuntimeError):
    """Safe client-side failure with a stable code and no secret payload."""

    def __init__(
        self,
        code: str,
        *,
        status: Optional[int] = None,
        message: Optional[str] = None,
        retry_after: Optional[int] = None,
        request_id: Optional[str] = None,
    ) -> None:
        self.code = code
        self.status = status
        self.retry_after = retry_after
        self.request_id = request_id
        self.message = message or _SAFE_MESSAGES.get(code, "OneMem 连接操作未完成。")
        super().__init__(self.message)

    def as_dict(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {"code": self.code, "message": self.message}
        if self.retry_after is not None:
            result["retry_after"] = self.retry_after
        if self.request_id is not None:
            result["request_id"] = self.request_id
        return result


@dataclass(frozen=True)
class HTTPResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes = b""

    def json(self) -> Any:
        if not self.body:
            return None
        return json.loads(self.body.decode("utf-8"))


@dataclass(frozen=True)
class HostIdentity:
    origin: str
    installation_id: str
    protocol_version: str
    connection_methods: Tuple[str, ...]

    def as_dict(self) -> Dict[str, Any]:
        return {
            "origin": self.origin,
            "installation_id": self.installation_id,
            "protocol_version": self.protocol_version,
            "connection_methods": list(self.connection_methods),
        }


@dataclass(frozen=True)
class PairingStart:
    request_id: str
    user_code: str
    expires_at: str
    interval: int
    host: HostIdentity

    def as_dict(self) -> Dict[str, Any]:
        return {
            "request_id": self.request_id,
            "user_code": self.user_code,
            "expires_at": self.expires_at,
            "interval": self.interval,
            "host": self.host.as_dict(),
        }


@dataclass(frozen=True)
class PollWait:
    retry_after: int
    expires_at: Optional[str] = None
    status: str = "waiting"

    def as_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "retry_after": self.retry_after,
            "expires_at": self.expires_at,
        }


@dataclass(frozen=True)
class DeviceRegistration:
    device_id: str
    label: str
    host: HostIdentity
    active_grants: int = 0

    def as_dict(self) -> Dict[str, Any]:
        return {
            "status": "registered",
            "device_id": self.device_id,
            "label": self.label,
            "host": self.host.as_dict(),
            "active_grants": self.active_grants,
        }


@dataclass(frozen=True)
class GrantRequestView:
    request_id: str
    app_instance_id: str
    app_label: str
    expires_at: str
    interval: int
    status: str = "pending"

    def as_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "request_id": self.request_id,
            "app_instance_id": self.app_instance_id,
            "app_label": self.app_label,
            "expires_at": self.expires_at,
            "interval": self.interval,
        }


@dataclass(frozen=True)
class IssuedGrant:
    grant_id: str
    app_instance_id: str
    app_label: str
    expires_at: str
    capabilities: Tuple[str, ...]

    def as_dict(self) -> Dict[str, Any]:
        return {
            "status": "issued",
            "grant_id": self.grant_id,
            "app_instance_id": self.app_instance_id,
            "app_label": self.app_label,
            "expires_at": self.expires_at,
            "capabilities": list(self.capabilities),
        }


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _utc_text(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("timezone-aware timestamp required")
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_utc(value: Any) -> Optional[datetime]:
    if type(value) is not str or not value or len(value) > 64:
        return None
    try:
        raw = value[:-1] + "+00:00" if value.endswith("Z") else value
        parsed = datetime.fromisoformat(raw)
        if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
            return None
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def normalize_https_origin(value: Any) -> str:
    """Return a canonical ``https://host[:port]`` origin or raise safely."""

    if type(value) is not str:
        raise ConnectorFailure("invalid_target", status=400)
    text = value.strip()
    if not text or len(text) > 512 or any(ord(ch) <= 32 or ord(ch) == 127 for ch in text):
        raise ConnectorFailure("invalid_target", status=400)
    if "\\" in text:
        raise ConnectorFailure("invalid_target", status=400)
    try:
        parsed = urlsplit(text)
        port = parsed.port
    except ValueError:
        raise ConnectorFailure("invalid_target", status=400) from None
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
        or (port is not None and not 1 <= port <= 65535)
        or "%" in parsed.netloc
    ):
        raise ConnectorFailure("invalid_target", status=400)
    hostname = parsed.hostname.lower()
    try:
        hostname = hostname.encode("idna").decode("ascii")
    except UnicodeError:
        raise ConnectorFailure("invalid_target", status=400) from None
    if ":" in hostname:
        hostname = "[" + hostname + "]"
    netloc = hostname + (":" + str(port) if port is not None and port != 443 else "")
    return "https://" + netloc


def validate_alias(value: Any) -> str:
    if type(value) is not str or not _ALIAS_RE.fullmatch(value):
        raise ConnectorFailure("invalid_alias", status=400)
    return value


def _validate_device_label(value: Any) -> str:
    if type(value) is not str:
        raise ConnectorFailure("invalid_device_label", status=400)
    label = value.strip()
    if not label or len(label) > 64 or any(ord(ch) < 32 or ord(ch) == 127 or ch in "\u2028\u2029" for ch in label):
        raise ConnectorFailure("invalid_device_label", status=400)
    return label


def _validate_app_instance(value: Any) -> str:
    if type(value) is not str or not _APP_INSTANCE_RE.fullmatch(value):
        raise ConnectorFailure("invalid_app_instance", status=400)
    return value


def _validate_app_label(value: Any) -> str:
    if type(value) is not str:
        raise ConnectorFailure("invalid_app_label", status=400)
    label = value.strip()
    if not label or len(label) > 64 or any(ord(ch) < 32 or ord(ch) == 127 for ch in label):
        raise ConnectorFailure("invalid_app_label", status=400)
    return label


def _validate_capability(value: Any) -> str:
    if value != "bootstrap.read":
        raise ConnectorFailure("invalid_capability", status=400)
    return value


def _unique_object(pairs: Any) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _safe_json_loads(raw: bytes, *, limit: int = CONNECTOR_MAX_RESPONSE_BYTES) -> Any:
    if type(raw) is not bytes or len(raw) > limit:
        raise ConnectorFailure("invalid_response", status=503)
    try:
        return json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError()),
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError, RecursionError):
        raise ConnectorFailure("invalid_response", status=503) from None


def _json_bytes(payload: Any) -> bytes:
    try:
        return (
            json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError):
        raise ConnectorFailure("invalid_request", status=400) from None


class HTTPSJSONTransport:
    """Standard-library HTTPS client with strict hostname/certificate checks.

    Redirects are never followed: ``http.client`` returns a 3xx response and
    the connector rejects it before any second request can be made.
    """

    def __init__(
        self,
        *,
        timeout: float = CONNECTOR_DEFAULT_TIMEOUT_SECONDS,
        max_response_bytes: int = CONNECTOR_MAX_RESPONSE_BYTES,
    ) -> None:
        if not 0.1 <= float(timeout) <= 120:
            raise ValueError("invalid timeout")
        self.timeout = float(timeout)
        self.max_response_bytes = int(max_response_bytes)
        if not 1024 <= self.max_response_bytes <= 16 * 1024 * 1024:
            raise ValueError("invalid response limit")

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Optional[Mapping[str, str]] = None,
        body: Optional[bytes] = None,
        timeout: Optional[float] = None,
    ) -> HTTPResponse:
        if type(method) is not str or method.upper() not in ("GET", "POST"):
            raise ConnectorFailure("invalid_request", status=400)
        parsed = urlsplit(url)
        if (
            parsed.scheme.lower() != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or parsed.query
        ):
            raise ConnectorFailure("invalid_target", status=400)
        target = parsed.path or "/"
        request_headers = {str(key): str(value) for key, value in (headers or {}).items()}
        request_headers.setdefault("Accept", "application/json")
        if body is not None:
            request_headers.setdefault("Content-Type", "application/json")
        request_timeout = self.timeout if timeout is None else max(0.1, min(float(timeout), 120.0))
        context = ssl.create_default_context()
        if context.verify_mode != ssl.CERT_REQUIRED or context.check_hostname is not True:
            raise ConnectorFailure("tls_verification_failed", status=503)
        connection = None
        try:
            connection = http.client.HTTPSConnection(
                parsed.hostname,
                parsed.port or 443,
                timeout=request_timeout,
                context=context,
            )
            connection.request(method.upper(), target, body=body, headers=request_headers)
            response = connection.getresponse()
            raw = response.read(self.max_response_bytes + 1)
            if len(raw) > self.max_response_bytes:
                raise ConnectorFailure("invalid_response", status=503)
            normalized_headers = {
                str(key).lower(): str(value) for key, value in response.getheaders()
            }
            return HTTPResponse(status=response.status, headers=normalized_headers, body=raw)
        except ConnectorFailure:
            raise
        except ssl.SSLCertVerificationError:
            raise ConnectorFailure("tls_verification_failed", status=503) from None
        except ssl.SSLError:
            raise ConnectorFailure("tls_error", status=503) from None
        except (socket.timeout, TimeoutError):
            raise ConnectorFailure("service_timeout", status=503) from None
        except OSError:
            raise ConnectorFailure("service_unreachable", status=503) from None
        except Exception:
            raise ConnectorFailure("service_unavailable", status=503) from None
        finally:
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    pass


class MemoryCredentialStore:
    """Process-lifetime credential store.  It never writes credentials to disk."""

    persistent = False

    def __init__(self) -> None:
        self._values: Dict[Tuple[str, str], str] = {}

    @staticmethod
    def _check(namespace: Any, key: Any, value: Any = None) -> Tuple[str, str]:
        if type(namespace) is not str or not namespace or len(namespace) > 64:
            raise ConnectorFailure("credential_store_failed", status=503)
        if type(key) is not str or not key or len(key) > 256 or any(ord(ch) < 32 for ch in key):
            raise ConnectorFailure("credential_store_failed", status=503)
        if value is not None and (
            type(value) is not str or len(value) > 4096 or any(ch.isspace() for ch in value)
        ):
            raise ConnectorFailure("credential_store_failed", status=503)
        return namespace, key

    def get(self, namespace: str, key: str) -> Optional[str]:
        namespace, key = self._check(namespace, key)
        return self._values.get((namespace, key))

    def set(self, namespace: str, key: str, value: str) -> None:
        namespace, key = self._check(namespace, key, value)
        self._values[(namespace, key)] = value

    def delete(self, namespace: str, key: str) -> None:
        namespace, key = self._check(namespace, key)
        self._values.pop((namespace, key), None)

    def close(self) -> None:
        self._values.clear()


class MacOSKeychainCredentialStore:
    """macOS Keychain adapter using the built-in ``security`` command.

    Secrets are passed to ``security -i`` over stdin, never as process
    arguments or config file content.  The adapter itself is unit-tested with
    a mocked runner; a real user Keychain is not modified by the test suite.
    """

    persistent = True
    service = "io.github.yuyang-lion.onemem.connector"

    def __init__(
        self,
        *,
        security: Optional[str] = None,
        runner: Optional[Callable[..., Any]] = None,
    ) -> None:
        # Always prefer the system binary over a PATH lookup.  A substituted
        # ``security`` executable would otherwise receive credentials on stdin.
        self._security = security or "/usr/bin/security"
        self._runner = runner or subprocess.run

    def _account(self, namespace: str, key: str) -> str:
        MemoryCredentialStore._check(namespace, key)
        raw = namespace.encode("utf-8") + b"\x00" + key.encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def _run(self, command: List[str], *, input_text: Optional[str] = None) -> Any:
        try:
            return self._runner(
                command,
                input=input_text,
                text=True,
                capture_output=True,
                check=False,
                timeout=15,
            )
        except Exception:
            raise ConnectorFailure("credential_store_failed", status=503) from None

    def get(self, namespace: str, key: str) -> Optional[str]:
        account = self._account(namespace, key)
        completed = self._run([
            self._security, "find-generic-password", "-a", account, "-s", self.service, "-w",
        ])
        if completed.returncode in (44, 45):
            return None
        if completed.returncode != 0:
            raise ConnectorFailure("credential_store_failed", status=503)
        value = (completed.stdout or "").strip()
        if not value:
            return None
        MemoryCredentialStore._check(namespace, key, value)
        return value

    def set(self, namespace: str, key: str, value: str) -> None:
        account = self._account(namespace, key)
        MemoryCredentialStore._check(namespace, key, value)
        quote = shlex.quote
        line = (
            "add-generic-password "
            + "-a " + quote(account) + " "
            + "-s " + quote(self.service) + " "
            + "-w " + quote(value) + " -U\n"
        )
        completed = self._run([self._security, "-i"], input_text=line)
        if completed.returncode != 0:
            raise ConnectorFailure("credential_store_failed", status=503)

    def delete(self, namespace: str, key: str) -> None:
        account = self._account(namespace, key)
        completed = self._run([
            self._security, "delete-generic-password", "-a", account, "-s", self.service,
        ])
        if completed.returncode not in (0, 44, 45):
            raise ConnectorFailure("credential_store_failed", status=503)

    def close(self) -> None:
        return None


def default_credential_store() -> Any:
    if sys.platform == "darwin" and Path("/usr/bin/security").is_file():
        return MacOSKeychainCredentialStore()
    return MemoryCredentialStore()


def default_profile_dir() -> Path:
    configured = os.environ.get("ONEMEM_CONNECTOR_HOME")
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".config" / "onemem-connector"


def _empty_state() -> Dict[str, Any]:
    return {
        "version": CONNECTOR_STATE_VERSION,
        "devices": {},
        "connections": {},
        "evidence": [],
    }


def _contains_secret_key(value: Any) -> bool:
    if isinstance(value, Mapping):
        for key, item in value.items():
            if type(key) is str and key.lower() in _SECRET_KEY_NAMES:
                return True
            if _contains_secret_key(item):
                return True
    elif isinstance(value, (list, tuple)):
        return any(_contains_secret_key(item) for item in value)
    return False


class ConnectorStateStore:
    """Atomic non-secret local profile store with private POSIX permissions."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory).expanduser().absolute()
        self.path = self.directory / "state.json"
        with _STATE_THREAD_LOCK_GUARD:
            self._thread_lock = _STATE_THREAD_LOCKS.setdefault(
                str(self.directory),
                threading.RLock(),
            )

    def _check_path(self) -> None:
        if self.directory.is_symlink():
            raise ConnectorFailure("state_insecure", status=409)
        if self.directory.exists() and not self.directory.is_dir():
            raise ConnectorFailure("state_insecure", status=409)
        if self.path.is_symlink():
            raise ConnectorFailure("state_insecure", status=409)
        if self.path.exists() and not self.path.is_file():
            raise ConnectorFailure("state_insecure", status=409)
        if os.name != "nt":
            if self.directory.exists():
                if self.directory.stat().st_mode & 0o077:
                    raise ConnectorFailure("state_insecure", status=409)
            if self.path.exists() and self.path.stat().st_mode & 0o077:
                raise ConnectorFailure("state_insecure", status=409)

    @staticmethod
    def _validate(state: Any) -> None:
        if (
            not isinstance(state, dict)
            or set(state) != {"version", "devices", "connections", "evidence"}
            or state.get("version") != CONNECTOR_STATE_VERSION
            or not isinstance(state.get("devices"), dict)
            or not isinstance(state.get("connections"), dict)
            or not isinstance(state.get("evidence"), list)
            or len(state["evidence"]) > 500
            or _contains_secret_key(state)
        ):
            raise ConnectorFailure("state_corrupt", status=409)
        for alias, device in state["devices"].items():
            if type(alias) is not str or not _ALIAS_RE.fullmatch(alias) or not isinstance(device, dict):
                raise ConnectorFailure("state_corrupt", status=409)
            required = {"origin", "installation_id", "device_id", "device_label",
                        "registered_at", "apps", "orphans"}
            if set(device) != required:
                raise ConnectorFailure("state_corrupt", status=409)
            try:
                origin = normalize_https_origin(device["origin"])
            except ConnectorFailure:
                raise ConnectorFailure("state_corrupt", status=409) from None
            if origin != device["origin"]:
                raise ConnectorFailure("state_corrupt", status=409)
            if type(device["installation_id"]) is not str or not device["installation_id"] or len(device["installation_id"]) > 256:
                raise ConnectorFailure("state_corrupt", status=409)
            if device["installation_id"] != device["installation_id"].strip() or any(
                ord(ch) < 33 or ord(ch) == 127 for ch in device["installation_id"]
            ):
                raise ConnectorFailure("state_corrupt", status=409)
            if device["device_id"] is not None and (
                type(device["device_id"]) is not str
                or not device["device_id"]
                or len(device["device_id"]) > 128
                or any(ord(ch) < 33 or ord(ch) == 127 for ch in device["device_id"])
            ):
                raise ConnectorFailure("state_corrupt", status=409)
            try:
                _validate_device_label(device["device_label"])
            except ConnectorFailure:
                raise ConnectorFailure("state_corrupt", status=409) from None
            if device["registered_at"] is not None and _parse_utc(device["registered_at"]) is None:
                raise ConnectorFailure("state_corrupt", status=409)
            if type(device["apps"]) is not dict or type(device["orphans"]) is not list:
                raise ConnectorFailure("state_corrupt", status=409)
            if len(device["apps"]) > 100 or len(device["orphans"]) > 50:
                raise ConnectorFailure("state_corrupt", status=409)
            for app_id, app in device["apps"].items():
                if (
                    type(app_id) is not str
                    or not _APP_INSTANCE_RE.fullmatch(app_id)
                    or not isinstance(app, dict)
                    or set(app) != {"app_label", "grant_id", "expires_at", "capabilities", "issued_at"}
                    or type(app.get("app_label")) is not str
                    or not app.get("app_label")
                    or len(app["app_label"]) > 64
                    or type(app.get("grant_id")) is not str
                    or not app.get("grant_id")
                    or len(app["grant_id"]) > 128
                    or _parse_utc(app.get("issued_at")) is None
                    or _parse_utc(app.get("expires_at")) is None
                    or app.get("capabilities") != ["bootstrap.read"]
                ):
                    raise ConnectorFailure("state_corrupt", status=409)
            for orphan in device["orphans"]:
                if (
                    not isinstance(orphan, dict)
                    or set(orphan) != {
                        "app_instance_id", "app_label", "grant_id", "expires_at",
                        "recorded_at", "origin", "installation_id",
                    }
                    or type(orphan.get("app_instance_id")) is not str
                    or not _APP_INSTANCE_RE.fullmatch(orphan["app_instance_id"])
                    or type(orphan.get("app_label")) is not str
                    or not orphan.get("app_label")
                    or len(orphan["app_label"]) > 64
                    or type(orphan.get("grant_id")) is not str
                    or not orphan.get("grant_id")
                    or len(orphan["grant_id"]) > 128
                    or _parse_utc(orphan.get("expires_at")) is None
                    or _parse_utc(orphan.get("recorded_at")) is None
                ):
                    raise ConnectorFailure("state_corrupt", status=409)
                try:
                    orphan_origin = normalize_https_origin(orphan.get("origin"))
                except ConnectorFailure:
                    raise ConnectorFailure("state_corrupt", status=409) from None
                if (
                    orphan_origin != orphan["origin"]
                    or orphan.get("installation_id") != device["installation_id"]
                ):
                    raise ConnectorFailure("state_corrupt", status=409)
        for alias, connection in state["connections"].items():
            if (
                type(alias) is not str or not _ALIAS_RE.fullmatch(alias)
                or not isinstance(connection, dict)
                or set(connection) != {"device", "app_instance_id", "config_applied", "bound_at"}
                or type(connection.get("device")) is not str
                or type(connection.get("app_instance_id")) is not str
                or not _ALIAS_RE.fullmatch(connection["device"])
                or not _APP_INSTANCE_RE.fullmatch(connection["app_instance_id"])
                or type(connection.get("config_applied")) is not bool
                or type(connection.get("bound_at")) is not str
                or _parse_utc(connection["bound_at"]) is None
            ):
                raise ConnectorFailure("state_corrupt", status=409)
        for event in state["evidence"]:
            if (
                not isinstance(event, dict)
                or set(event) != {"kind", "time", "device", "connection_alias",
                                  "app_instance_id", "session_id", "result"}
                or event.get("kind") not in CONNECTOR_EVIDENCE_KINDS
                or type(event.get("device")) is not str
                or not _ALIAS_RE.fullmatch(event["device"])
                or _parse_utc(event.get("time")) is None
                or (
                    event.get("connection_alias") is not None
                    and (
                        type(event["connection_alias"]) is not str
                        or not _ALIAS_RE.fullmatch(event["connection_alias"])
                    )
                )
                or (
                    event.get("app_instance_id") is not None
                    and (
                        type(event["app_instance_id"]) is not str
                        or not _APP_INSTANCE_RE.fullmatch(event["app_instance_id"])
                    )
                )
                or (
                    event.get("session_id") is not None
                    and (
                        type(event["session_id"]) is not str
                        or not event["session_id"]
                        or len(event["session_id"]) > 128
                    )
                )
                or (event.get("result") is not None and type(event.get("result")) is not str)
            ):
                raise ConnectorFailure("state_corrupt", status=409)

    def _read_unlocked(self) -> Dict[str, Any]:
        self._check_path()
        if not self.path.exists():
            return _empty_state()
        try:
            raw = self.path.read_bytes()
            if len(raw) > 2 * 1024 * 1024:
                raise ValueError("oversized")
            state = _safe_json_loads(raw, limit=2 * 1024 * 1024)
        except ConnectorFailure:
            raise ConnectorFailure("state_corrupt", status=409) from None
        except Exception:
            raise ConnectorFailure("state_corrupt", status=409) from None
        self._validate(state)
        return state

    def read(self) -> Dict[str, Any]:
        return self._read_unlocked()

    @contextmanager
    def _lock(self) -> Iterable[None]:
        # flock protects other processes; this lock also serializes threads on
        # platforms where flock is process-scoped or shared-descriptor scoped.
        with self._thread_lock:
            with self._file_lock():
                yield

    @contextmanager
    def _file_lock(self) -> Iterable[None]:
        fd: Optional[int] = None
        try:
            self._check_path()
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._check_path()
            if os.name != "nt":
                os.chmod(self.directory, 0o700)
            lock_path = self.directory / ".lock"
            if lock_path.is_symlink() or (lock_path.exists() and not lock_path.is_file()):
                raise ConnectorFailure("state_insecure", status=409)
            flags = os.O_RDWR | os.O_CREAT
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            fd = os.open(lock_path, flags, 0o600)
            if os.name != "nt":
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise ConnectorFailure("state_insecure", status=409)
                os.fchmod(fd, 0o600)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX)
            self._check_path()
        except ConnectorFailure:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            raise
        except OSError:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            raise ConnectorFailure("state_write_failed", status=503) from None
        try:
            yield
        finally:
            try:
                if os.name != "nt":
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            if fd is not None:
                os.close(fd)

    def _write_unlocked(self, state: Mapping[str, Any]) -> None:
        self._validate(state)
        tmp_path: Optional[Path] = None
        try:
            if os.name != "nt":
                os.chmod(self.directory, 0o700)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.directory,
                prefix=".state-", suffix=".tmp", delete=False,
            ) as handle:
                tmp_path = Path(handle.name)
                json.dump(state, handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            if os.name != "nt":
                os.chmod(tmp_path, 0o600)
            self._check_path()
            os.replace(tmp_path, self.path)
            tmp_path = None
        except OSError:
            raise ConnectorFailure("state_write_failed", status=503) from None
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def update(self, change: Callable[[Dict[str, Any]], Any]) -> Any:
        with self._lock():
            state = self._read_unlocked()
            result = change(state)
            self._write_unlocked(state)
            return result


class Connector:
    """Stateful new-device connector for one local device alias."""

    def __init__(
        self,
        alias: str = "onemem",
        *,
        transport: Optional[Any] = None,
        profile_dir: Optional[os.PathLike] = None,
        credential_store: Optional[Any] = None,
        clock: Optional[Callable[[], datetime]] = None,
        sleep: Optional[Callable[[float], None]] = None,
        timeout: float = CONNECTOR_DEFAULT_TIMEOUT_SECONDS,
        poll_interval: int = CONNECTOR_DEFAULT_POLL_SECONDS,
    ) -> None:
        self.alias = validate_alias(alias)
        self.transport = transport or HTTPSJSONTransport(timeout=timeout)
        self.profile_store = ConnectorStateStore(Path(profile_dir) if profile_dir is not None else default_profile_dir())
        self.credential_store = credential_store if credential_store is not None else default_credential_store()
        self._clock = clock or _utc_now
        self._sleep = sleep or time.sleep
        self._timeout = float(timeout)
        self._poll_interval = int(poll_interval)
        self._pairing: Optional[Dict[str, Any]] = None
        self._pending_grants: Dict[str, Dict[str, Any]] = {}
        self._relay_connection_alias: Optional[str] = None
        self._relay_app_instance: Optional[str] = None
        self._rpc_id = 0

    @property
    def persistent_config_supported(self) -> bool:
        return bool(getattr(self.credential_store, "persistent", False))

    def _now(self) -> datetime:
        value = self._clock()
        if not isinstance(value, datetime) or value.tzinfo is None:
            raise ConnectorFailure("state_corrupt", status=409)
        return value.astimezone(timezone.utc)

    def _now_text(self) -> str:
        return _utc_text(self._now())

    @staticmethod
    def _device_token_key(alias: str) -> str:
        return alias

    @staticmethod
    def _app_token_key(device_alias: str, app_instance_id: str) -> str:
        return device_alias + ":" + app_instance_id

    def _device_token(self) -> Optional[str]:
        return self.credential_store.get("device", self._device_token_key(self.alias))

    def _app_token(self, app_instance_id: str) -> Optional[str]:
        return self.credential_store.get("app", self._app_token_key(self.alias, app_instance_id))

    def _set_device_token(self, token: str) -> None:
        self.credential_store.set("device", self._device_token_key(self.alias), token)

    def _delete_device_token(self) -> None:
        self.credential_store.delete("device", self._device_token_key(self.alias))

    def _set_app_token(self, app_instance_id: str, token: str) -> None:
        self.credential_store.set("app", self._app_token_key(self.alias, app_instance_id), token)

    def _delete_app_token(self, app_instance_id: str) -> None:
        self.credential_store.delete("app", self._app_token_key(self.alias, app_instance_id))

    def _load_device(self, state: Mapping[str, Any], alias: Optional[str] = None) -> Optional[Dict[str, Any]]:
        device = state["devices"].get(alias or self.alias)
        return device if isinstance(device, dict) else None

    def _require_registered(self) -> Tuple[Dict[str, Any], str]:
        state = self.profile_store.read()
        device = self._load_device(state)
        if not device or not device.get("device_id"):
            raise ConnectorFailure("no_registered_device", status=409)
        token = self._device_token()
        if not token:
            raise ConnectorFailure("device_authorization_required", status=409)
        return device, token

    @staticmethod
    def _headers(bearer: Optional[str] = None) -> Dict[str, str]:
        headers = {"Accept": "application/json"}
        if bearer:
            headers["Authorization"] = "Bearer " + bearer
        return headers

    def _http(
        self,
        method: str,
        origin: str,
        path: str,
        *,
        payload: Any = None,
        bearer: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> Tuple[int, Mapping[str, str], Any]:
        url = origin.rstrip("/") + path
        body = None if payload is None else _json_bytes(payload)
        headers = self._headers(bearer)
        if body is not None:
            headers.setdefault("Content-Type", "application/json")
        try:
            response = self.transport.request(
                method,
                url,
                headers=headers,
                body=body,
                timeout=self._timeout if timeout is None else timeout,
            )
        except ConnectorFailure:
            raise
        except Exception:
            raise ConnectorFailure("service_unavailable", status=503) from None
        status = int(getattr(response, "status", 0))
        headers = {str(key).lower(): str(value) for key, value in dict(getattr(response, "headers", {}) or {}).items()}
        raw = bytes(getattr(response, "body", b"") or b"")
        if 300 <= status <= 399:
            raise ConnectorFailure("redirect_blocked", status=409)
        if status >= 400:
            code = ""
            request_id = None
            try:
                detail = _safe_json_loads(raw)
                if isinstance(detail, dict):
                    raw_code = detail.get("code")
                    if type(raw_code) is str and len(raw_code) <= 80:
                        code = raw_code
                    raw_request_id = detail.get("request_id")
                    if type(raw_request_id) is str and re.fullmatch(r"req_[A-Za-z0-9_-]{16,100}", raw_request_id):
                        request_id = raw_request_id
            except ConnectorFailure:
                pass
            retry_after = _parse_retry_after(headers.get("retry-after"))
            raise _failure_for_http(status, code, retry_after=retry_after, request_id=request_id)
        if status == 204:
            if raw:
                # An empty body is part of the 204 contract.  Check the raw
                # bytes before decoding so JSON null cannot masquerade as an
                # absent body.
                raise ConnectorFailure("invalid_response", status=503)
            return status, headers, None
        if status not in (200, 201, 202):
            raise ConnectorFailure("invalid_response", status=503)
        data = None if not raw else _safe_json_loads(raw)
        return status, headers, data

    def _fetch_host(self, origin: str) -> HostIdentity:
        status, _headers, data = self._http("GET", origin, "/memory-connect/v1/host")
        if status != 200 or not isinstance(data, dict):
            raise ConnectorFailure("invalid_response", status=503)
        installation_id = data.get("installation_id")
        protocol_version = data.get("protocol_version")
        methods = data.get("connection_methods")
        if (
            type(installation_id) is not str or not installation_id or len(installation_id) > 256
            or protocol_version != CONNECTOR_PROTOCOL_VERSION
            or not isinstance(methods, list)
            or any(type(item) is not str for item in methods)
            or "https-direct" not in methods
        ):
            raise ConnectorFailure("protocol_unsupported", status=409)
        return HostIdentity(
            origin=origin,
            installation_id=installation_id,
            protocol_version=protocol_version,
            connection_methods=tuple(item for item in methods if item in ("https-direct",)),
        )

    def _verify_pinned(self, device: Mapping[str, Any]) -> HostIdentity:
        expected_origin = normalize_https_origin(device.get("origin"))
        host = self._fetch_host(expected_origin)
        if host.installation_id != device.get("installation_id"):
            raise ConnectorFailure("identity_changed", status=409)
        return host

    def discover_host(
        self,
        url: str,
        *,
        expected_installation_id: Optional[str] = None,
        recheck_address: bool = False,
    ) -> Dict[str, Any]:
        origin = normalize_https_origin(url)
        state = self.profile_store.read()
        device = self._load_device(state)
        address_changed = bool(device and origin != device.get("origin"))
        if address_changed and not recheck_address:
            raise ConnectorFailure("verification_required", status=409)
        host = self._fetch_host(origin)
        if expected_installation_id is not None and host.installation_id != expected_installation_id:
            raise ConnectorFailure("identity_mismatch", status=409)
        if device and host.installation_id != device.get("installation_id"):
            raise ConnectorFailure("identity_changed", status=409)
        return {
            "host": host.as_dict(),
            "pinned": bool(device),
            "address_changed": address_changed,
        }

    def confirm_address(
        self,
        url: str,
        *,
        expected_installation_id: str,
        recheck_address: bool = False,
    ) -> Dict[str, Any]:
        origin = normalize_https_origin(url)
        state = self.profile_store.read()
        device = self._load_device(state)
        if not device:
            raise ConnectorFailure("connection_not_found", status=409)
        if origin == device.get("origin"):
            return self._verify_pinned(device).as_dict()
        if not recheck_address:
            raise ConnectorFailure("verification_required", status=409)
        if expected_installation_id != device.get("installation_id"):
            raise ConnectorFailure("identity_mismatch", status=409)
        host = self._fetch_host(origin)
        if host.installation_id != device.get("installation_id"):
            raise ConnectorFailure("identity_changed", status=409)

        def change(current: Dict[str, Any]) -> None:
            target = self._load_device(current)
            if not target or target.get("installation_id") != host.installation_id:
                raise ConnectorFailure("identity_changed", status=409)
            target["origin"] = origin

        self.profile_store.update(change)
        return host.as_dict()

    def start_pairing(
        self,
        url: str,
        device_label: str,
        expected_installation_id: str,
        *,
        recheck_address: bool = False,
    ) -> PairingStart:
        origin = normalize_https_origin(url)
        label = _validate_device_label(device_label)
        state = self.profile_store.read()
        device = self._load_device(state)
        if device and device.get("device_id") and self._device_token():
            raise ConnectorFailure("already_registered", status=409)
        address_changed = bool(device and origin != device.get("origin"))
        if address_changed and not recheck_address:
            raise ConnectorFailure("verification_required", status=409)
        host = self._fetch_host(origin)
        if expected_installation_id != host.installation_id:
            raise ConnectorFailure("identity_mismatch", status=409)
        if device and host.installation_id != device.get("installation_id"):
            raise ConnectorFailure("identity_changed", status=409)
        # Only a confirmed 204 or a verified same-request terminal outcome
        # permits replacement.  Identity changes and unknown outcomes raise
        # and keep the original request and host binding intact.
        if self._pairing is not None:
            self._cancel_pairing_request()
        status, _headers, data = self._http(
            "POST",
            origin,
            "/memory-connect/v1/pairings",
            payload={"device_label": label, "installation_id": host.installation_id},
        )
        if status != 201 or not isinstance(data, dict):
            raise ConnectorFailure("invalid_response", status=503)
        request_id = data.get("request_id")
        user_code = data.get("user_code")
        device_code = data.get("device_code")
        expires_at = data.get("expires_at")
        interval = data.get("interval")
        if (
            type(request_id) is not str or not re.fullmatch(r"req_[A-Za-z0-9_-]{16,100}", request_id)
            or type(user_code) is not str or not _USER_CODE_RE.fullmatch(user_code)
            or type(device_code) is not str or len(device_code) < 32 or len(device_code) > 4096
            or _parse_utc(expires_at) is None
            or type(interval) is not int or isinstance(interval, bool) or not 1 <= interval <= 300
        ):
            raise ConnectorFailure("invalid_response", status=503)

        def change(current: Dict[str, Any]) -> None:
            target = self._load_device(current)
            if target:
                if target.get("installation_id") != host.installation_id:
                    raise ConnectorFailure("identity_changed", status=409)
                if address_changed:
                    target["origin"] = origin
                target["device_label"] = label
            else:
                current["devices"][self.alias] = {
                    "origin": origin,
                    "installation_id": host.installation_id,
                    "device_id": None,
                    "device_label": label,
                    "registered_at": None,
                    "apps": {},
                    "orphans": [],
                }

        self.profile_store.update(change)
        self._pairing = {
            "request_id": request_id,
            "user_code": user_code,
            "device_code": device_code,
            "expires_at": expires_at,
            "interval": interval,
            "host": host,
            "next_poll_at": self._now(),
            "device_label": label,
        }
        return PairingStart(request_id, user_code, expires_at, interval, host)

    def _clear_unregistered_profile(self) -> None:
        def change(state: Dict[str, Any]) -> None:
            device = state["devices"].get(self.alias)
            if device and not device.get("device_id"):
                del state["devices"][self.alias]
                for alias, connection in list(state["connections"].items()):
                    if connection.get("device") == self.alias:
                        del state["connections"][alias]

        try:
            self.profile_store.update(change)
        except ConnectorFailure:
            pass

    def poll_pairing(self) -> Any:
        pending = self._pairing
        if not pending:
            raise ConnectorFailure("no_pending_pairing", status=409)
        now = self._now()
        remaining = (pending["next_poll_at"] - now).total_seconds()
        if remaining > 0:
            return PollWait(retry_after=max(1, int(remaining) + (remaining % 1 > 0)),
                            expires_at=pending["expires_at"])
        state = self.profile_store.read()
        device = self._load_device(state)
        if (
            not device
            or device.get("origin") != pending["host"].origin
            or device.get("installation_id") != pending["host"].installation_id
        ):
            self._pairing = None
            self._clear_unregistered_profile()
            raise ConnectorFailure("identity_changed", status=409)
        try:
            self._verify_pinned(device)
        except ConnectorFailure as failure:
            if failure.code in ("identity_changed", "identity_mismatch"):
                self._pairing = None
                self._clear_unregistered_profile()
            raise
        pending["next_poll_at"] = now + timedelta(seconds=pending["interval"])
        try:
            status, _headers, data = self._http(
                "POST",
                pending["host"].origin,
                "/memory-connect/v1/pairings/exchange",
                payload={"request_id": pending["request_id"]},
                bearer=pending["device_code"],
            )
        except ConnectorFailure as failure:
            if failure.code == "rate_limited":
                retry = max(1, failure.retry_after or pending["interval"])
                pending["next_poll_at"] = now + timedelta(seconds=retry)
                return PollWait(retry_after=retry, expires_at=pending["expires_at"])
            if failure.code in ("pairing_denied", "pairing_expired", "pairing_cancelled", "pairing_consumed"):
                self._pairing = None
                self._clear_unregistered_profile()
            raise
        if status == 202 and isinstance(data, dict):
            return PollWait(retry_after=pending["interval"], expires_at=pending["expires_at"])
        if status != 200 or not isinstance(data, dict):
            raise ConnectorFailure("invalid_response", status=503)
        device_id = data.get("device_id")
        device_token = data.get("device_token")
        if (
            type(device_id) is not str or not device_id or len(device_id) > 128
            or type(device_token) is not str or len(device_token) < 32 or any(ch.isspace() for ch in device_token)
        ):
            raise ConnectorFailure("invalid_response", status=503)
        try:
            self._verify_pinned(device)
        except ConnectorFailure:
            self._pairing = None
            self._clear_unregistered_profile()
            raise
        try:
            self._set_device_token(device_token)
        except ConnectorFailure:
            self._pairing = None
            raise
        now_text = self._now_text()

        def change(current: Dict[str, Any]) -> None:
            target = self._load_device(current)
            if not target or target.get("installation_id") != pending["host"].installation_id:
                raise ConnectorFailure("identity_changed", status=409)
            target["device_id"] = device_id
            target["device_label"] = pending["device_label"]
            target["registered_at"] = now_text
            target["origin"] = pending["host"].origin

        try:
            self.profile_store.update(change)
        except ConnectorFailure:
            self._delete_device_token()
            raise
        self._pairing = None
        return DeviceRegistration(device_id, pending["device_label"], pending["host"], active_grants=0)

    def wait_for_pairing(
        self,
        *,
        max_wait_seconds: int = 660,
        sleep: Optional[Callable[[float], None]] = None,
    ) -> DeviceRegistration:
        sleeper = sleep or self._sleep
        deadline = self._now() + timedelta(seconds=max_wait_seconds)
        while self._now() < deadline:
            result = self.poll_pairing()
            if isinstance(result, DeviceRegistration):
                return result
            delay = max(1, int(result.retry_after))
            if self._now() + timedelta(seconds=delay) > deadline:
                break
            sleeper(delay)
        raise ConnectorFailure("service_timeout", status=503)

    def _cancel_pairing_request(self) -> Optional[ConnectorFailure]:
        """Return None for confirmed 204, return a verified terminal failure,
        or raise for identity changes and every unconfirmed outcome.

        The original pending request and host binding are cleared only for the
        first two outcomes; callers may create a replacement only then.
        """

        pending = self._pairing
        if not pending:
            raise ConnectorFailure("no_pending_pairing", status=409)
        pending_host = pending["host"]
        state = self.profile_store.read()
        device = self._load_device(state)
        if (
            not device
            or device.get("origin") != pending_host.origin
            or device.get("installation_id") != pending_host.installation_id
        ):
            raise ConnectorFailure("identity_changed", status=409)
        host = self._verify_pinned(device)
        if (
            host.origin != pending_host.origin
            or host.installation_id != pending_host.installation_id
        ):
            raise ConnectorFailure("identity_changed", status=409)
        try:
            status, _headers, data = self._http(
                "POST",
                pending_host.origin,
                "/memory-connect/v1/requests/cancel",
                payload={"request_id": pending["request_id"]},
                bearer=pending["device_code"],
            )
        except ConnectorFailure as failure:
            if _is_confirmed_cancel_terminal(
                failure,
                pending["request_id"],
                {
                    (403, "pairing_denied"),
                    (404, "pairing_not_found"),
                    (410, "pairing_expired"),
                    (410, "pairing_cancelled"),
                    (410, "pairing_consumed"),
                },
            ):
                self._pairing = None
                self._clear_unregistered_profile()
                return failure
            raise
        if status != 204 or data is not None:
            raise ConnectorFailure("invalid_response", status=503)
        self._pairing = None
        self._clear_unregistered_profile()
        return None

    def cancel_pairing(self) -> Dict[str, Any]:
        terminal = self._cancel_pairing_request()
        if terminal is not None:
            raise terminal
        return {"status": "cancelled"}

    def request_grant(
        self,
        app_instance_id: str,
        app_label: str,
        requested_capability: str = "bootstrap.read",
    ) -> GrantRequestView:
        app_instance_id = _validate_app_instance(app_instance_id)
        app_label = _validate_app_label(app_label)
        requested_capability = _validate_capability(requested_capability)
        device, device_token = self._require_registered()
        for pending in self._pending_grants.values():
            if pending["device"] == self.alias and pending["app_instance_id"] == app_instance_id:
                raise ConnectorFailure("request_pending", status=409)
        self._verify_pinned(device)
        status, _headers, data = self._http(
            "POST",
            device["origin"],
            "/memory-connect/v1/grants",
            payload={
                "app_instance_id": app_instance_id,
                "app_label": app_label,
                "requested_capability": requested_capability,
            },
            bearer=device_token,
        )
        if status != 201 or not isinstance(data, dict):
            raise ConnectorFailure("invalid_response", status=503)
        request_id = data.get("request_id")
        claim_code = data.get("claim_code")
        expires_at = data.get("expires_at")
        if (
            type(request_id) is not str or not re.fullmatch(r"req_[A-Za-z0-9_-]{16,100}", request_id)
            or type(claim_code) is not str or len(claim_code) < 32 or len(claim_code) > 4096
            or _parse_utc(expires_at) is None
        ):
            raise ConnectorFailure("invalid_response", status=503)
        self._pending_grants[request_id] = {
            "request_id": request_id,
            "claim_code": claim_code,
            "expires_at": expires_at,
            "app_instance_id": app_instance_id,
            "app_label": app_label,
            "capability": requested_capability,
            "device": self.alias,
            "next_poll_at": self._now(),
        }
        self._record_evidence(
            "app_requested",
            result="pending",
            app_instance_id=app_instance_id,
        )
        return GrantRequestView(
            request_id, app_instance_id, app_label, expires_at,
            interval=self._poll_interval,
        )

    def _pending_grant_for_app(self, app_instance_id: str) -> Optional[Dict[str, Any]]:
        matches = [
            pending for pending in self._pending_grants.values()
            if pending["device"] == self.alias and pending["app_instance_id"] == app_instance_id
        ]
        return matches[-1] if matches else None

    def poll_grant(self, request_id: str) -> Any:
        pending = self._pending_grants.get(request_id) if type(request_id) is str else None
        if pending is None or pending.get("device") != self.alias:
            raise ConnectorFailure("grant_not_found", status=409)
        now = self._now()
        remaining = (pending["next_poll_at"] - now).total_seconds()
        if remaining > 0:
            return PollWait(
                retry_after=max(1, int(remaining) + (remaining % 1 > 0)),
                expires_at=pending["expires_at"],
            )
        device, device_token = self._require_registered()
        try:
            self._verify_pinned(device)
        except ConnectorFailure as failure:
            if failure.code in ("identity_changed", "identity_mismatch"):
                self._pending_grants.pop(request_id, None)
            raise
        pending["next_poll_at"] = now + timedelta(seconds=self._poll_interval)
        try:
            status, _headers, data = self._http(
                "POST",
                device["origin"],
                "/memory-connect/v1/grants/exchange",
                payload={"request_id": request_id, "claim_code": pending["claim_code"]},
                bearer=device_token,
            )
        except ConnectorFailure as failure:
            if failure.code == "rate_limited":
                retry = max(1, failure.retry_after or self._poll_interval)
                pending["next_poll_at"] = now + timedelta(seconds=retry)
                return PollWait(retry_after=retry, expires_at=pending["expires_at"])
            if failure.code in ("grant_denied", "grant_expired", "grant_cancelled", "grant_consumed"):
                self._pending_grants.pop(request_id, None)
            raise
        if status == 202:
            return PollWait(retry_after=self._poll_interval, expires_at=pending["expires_at"])
        if status != 200 or not isinstance(data, dict):
            raise ConnectorFailure("invalid_response", status=503)
        grant_id = data.get("grant_id")
        app_token = data.get("app_token")
        expires_at = data.get("expires_at")
        if (
            type(grant_id) is not str or not grant_id or len(grant_id) > 128
            or type(app_token) is not str or len(app_token) < 32 or any(ch.isspace() for ch in app_token)
            or _parse_utc(expires_at) is None
        ):
            self._pending_grants.pop(request_id, None)
            raise ConnectorFailure("invalid_response", status=503)
        try:
            self._verify_pinned(device)
        except ConnectorFailure:
            self._pending_grants.pop(request_id, None)
            raise
        try:
            self._set_app_token(pending["app_instance_id"], app_token)
        except ConnectorFailure:
            self._pending_grants.pop(request_id, None)
            raise
        now_text = self._now_text()

        def change(current: Dict[str, Any]) -> None:
            target = self._load_device(current)
            if not target or target.get("installation_id") != device["installation_id"]:
                raise ConnectorFailure("identity_changed", status=409)
            target["apps"][pending["app_instance_id"]] = {
                "app_label": pending["app_label"],
                "grant_id": grant_id,
                "expires_at": expires_at,
                "capabilities": [pending["capability"]],
                "issued_at": now_text,
            }

        try:
            self.profile_store.update(change)
        except ConnectorFailure:
            self._delete_app_token(pending["app_instance_id"])
            raise
        self._pending_grants.pop(request_id, None)
        return IssuedGrant(
            grant_id,
            pending["app_instance_id"],
            pending["app_label"],
            expires_at,
            ("bootstrap.read",),
        )

    def wait_for_grant(
        self,
        request_id: str,
        *,
        max_wait_seconds: int = 660,
        sleep: Optional[Callable[[float], None]] = None,
    ) -> IssuedGrant:
        sleeper = sleep or self._sleep
        deadline = self._now() + timedelta(seconds=max_wait_seconds)
        while self._now() < deadline:
            result = self.poll_grant(request_id)
            if isinstance(result, IssuedGrant):
                return result
            delay = max(1, int(result.retry_after))
            if self._now() + timedelta(seconds=delay) > deadline:
                break
            sleeper(delay)
        raise ConnectorFailure("service_timeout", status=503)

    def _cancel_grant_request(self, request_id: str) -> Optional[ConnectorFailure]:
        """Apply the same three-way cancellation contract as pairing."""

        pending = self._pending_grants.get(request_id) if type(request_id) is str else None
        if pending is None or pending.get("device") != self.alias:
            raise ConnectorFailure("grant_not_found", status=409)
        device, device_token = self._require_registered()
        self._verify_pinned(device)
        try:
            status, _headers, data = self._http(
                "POST",
                device["origin"],
                "/memory-connect/v1/requests/cancel",
                payload={"request_id": request_id, "claim_code": pending["claim_code"]},
                bearer=device_token,
            )
        except ConnectorFailure as failure:
            if _is_confirmed_cancel_terminal(
                failure,
                request_id,
                {
                    (403, "grant_denied"),
                    (404, "grant_request_not_found"),
                    (404, "grant_not_found"),
                    (410, "grant_expired"),
                    (410, "grant_cancelled"),
                    (410, "grant_consumed"),
                },
            ):
                self._pending_grants.pop(request_id, None)
                return failure
            raise
        if status != 204 or data is not None:
            raise ConnectorFailure("invalid_response", status=503)
        self._pending_grants.pop(request_id, None)
        return None

    def cancel_grant(self, request_id: str) -> Dict[str, Any]:
        terminal = self._cancel_grant_request(request_id)
        if terminal is not None:
            raise terminal
        return {"status": "cancelled"}

    def _record_evidence(
        self,
        kind: str,
        *,
        result: Optional[str] = None,
        app_instance_id: Optional[str] = None,
        connection_alias: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> None:
        if kind not in CONNECTOR_EVIDENCE_KINDS:
            raise ConnectorFailure("invalid_request", status=400)
        event = {
            "kind": kind,
            "time": self._now_text(),
            "device": self.alias,
            "connection_alias": connection_alias,
            "app_instance_id": app_instance_id,
            "session_id": session_id,
            "result": result,
        }

        def change(state: Dict[str, Any]) -> None:
            state["evidence"].append(event)
            if len(state["evidence"]) > 200:
                del state["evidence"][:-200]

        self.profile_store.update(change)

    def evidence(self, connection_alias: Optional[str] = None) -> List[Dict[str, Any]]:
        state = self.profile_store.read()
        return [
            dict(event) for event in state["evidence"]
            if event.get("device") == self.alias
            and (connection_alias is None or event.get("connection_alias") == connection_alias)
        ]

    def record_model_adoption(
        self,
        connection_alias: str,
        *,
        session_id: str,
        adopted: bool,
    ) -> bool:
        connection_alias = validate_alias(connection_alias)
        if type(session_id) is not str or not session_id or len(session_id) > 128 or any(ord(ch) < 32 for ch in session_id):
            raise ConnectorFailure("invalid_request", status=400)
        if type(adopted) is not bool:
            raise ConnectorFailure("invalid_request", status=400)
        state = self.profile_store.read()
        connection = state["connections"].get(connection_alias)
        if not connection or connection.get("device") != self.alias:
            raise ConnectorFailure("connection_not_found", status=409)
        if not adopted:
            return False
        self._record_evidence(
            "model_adopted",
            result="adopted",
            app_instance_id=connection["app_instance_id"],
            connection_alias=connection_alias,
            session_id=session_id,
        )
        return True

    def check_connection_alias(self, connection_alias: str, app_instance_id: str) -> None:
        connection_alias = validate_alias(connection_alias)
        app_instance_id = _validate_app_instance(app_instance_id)
        state = self.profile_store.read()
        device = self._load_device(state)
        if not device or not device.get("apps", {}).get(app_instance_id):
            raise ConnectorFailure("grant_not_found", status=409)
        if not self._app_token(app_instance_id):
            raise ConnectorFailure("authorization_required", status=409)
        existing = state["connections"].get(connection_alias)
        if existing and (
            existing.get("device") != self.alias
            or existing.get("app_instance_id") != app_instance_id
        ):
            raise ConnectorFailure("alias_in_use", status=409)

    def require_connection(self, connection_alias: str, app_instance_id: str) -> Dict[str, Any]:
        connection_alias = validate_alias(connection_alias)
        app_instance_id = _validate_app_instance(app_instance_id)
        state = self.profile_store.read()
        connection = state["connections"].get(connection_alias)
        if (
            not connection
            or connection.get("device") != self.alias
            or connection.get("app_instance_id") != app_instance_id
        ):
            raise ConnectorFailure("connection_not_found", status=409)
        device = self._load_device(state)
        if not device or app_instance_id not in device.get("apps", {}) or not self._app_token(app_instance_id):
            raise ConnectorFailure("authorization_required", status=409)
        return dict(connection)

    def bind_connection(self, connection_alias: str, app_instance_id: str) -> None:
        connection_alias = validate_alias(connection_alias)
        self.check_connection_alias(connection_alias, app_instance_id)
        now_text = self._now_text()

        def change(state: Dict[str, Any]) -> None:
            existing = state["connections"].get(connection_alias)
            if existing:
                if existing.get("device") != self.alias or existing.get("app_instance_id") != app_instance_id:
                    raise ConnectorFailure("alias_in_use", status=409)
                return
            state["connections"][connection_alias] = {
                "device": self.alias,
                "app_instance_id": app_instance_id,
                "config_applied": False,
                "bound_at": now_text,
            }

        self.profile_store.update(change)

    def mark_config_applied(
        self,
        connection_alias: str,
        *,
        record: bool = True,
    ) -> Dict[str, Any]:
        connection_alias = validate_alias(connection_alias)
        state = self.profile_store.read()
        connection = state["connections"].get(connection_alias)
        if not connection or connection.get("device") != self.alias:
            raise ConnectorFailure("connection_not_found", status=409)
        now_text = self._now_text()

        def change(current: Dict[str, Any]) -> None:
            item = current["connections"].get(connection_alias)
            if not item or item.get("device") != self.alias:
                raise ConnectorFailure("connection_not_found", status=409)
            if item.get("config_applied") is True:
                return
            item["config_applied"] = True
            if not record:
                return
            current["evidence"].append({
                "kind": "config_applied",
                "time": now_text,
                "device": self.alias,
                "connection_alias": connection_alias,
                "app_instance_id": item["app_instance_id"],
                "session_id": None,
                "result": "ok",
            })
            if len(current["evidence"]) > 200:
                del current["evidence"][:-200]

        self.profile_store.update(change)
        return {"connection_alias": connection_alias, "config_applied": True}

    def clear_orphan(self, grant_id: str) -> Dict[str, Any]:
        if type(grant_id) is not str or not grant_id or len(grant_id) > 128:
            raise ConnectorFailure("invalid_request", status=400)
        removed = False

        def change(state: Dict[str, Any]) -> None:
            nonlocal removed
            device = self._load_device(state)
            if not device:
                return
            before = len(device["orphans"])
            device["orphans"] = [
                item for item in device["orphans"]
                if not isinstance(item, dict) or item.get("grant_id") != grant_id
            ]
            removed = len(device["orphans"]) != before

        self.profile_store.update(change)
        return {"removed": removed}

    def abandon_setup(
        self,
        app_instance_id: str,
        *,
        connection_alias: Optional[str] = None,
    ) -> Dict[str, Any]:
        app_instance_id = _validate_app_instance(app_instance_id)
        pending = self._pending_grant_for_app(app_instance_id)
        if pending is not None:
            self.cancel_grant(pending["request_id"])
            if connection_alias:
                self._remove_unapplied_connection(connection_alias, app_instance_id)
            return {"cancelled_pending": True, "orphan": None, "message": "等待中的读取申请已取消。"}
        state = self.profile_store.read()
        device = self._load_device(state)
        if connection_alias:
            connection = state["connections"].get(connection_alias)
            if connection and connection.get("config_applied") is True:
                raise ConnectorFailure("abandon_unsupported", status=409)
            if connection and (
                connection.get("device") != self.alias
                or connection.get("app_instance_id") != app_instance_id
            ):
                raise ConnectorFailure("alias_in_use", status=409)
        self._delete_app_token(app_instance_id)
        orphan: Optional[Dict[str, Any]] = None

        def change(current: Dict[str, Any]) -> None:
            nonlocal orphan
            target = self._load_device(current)
            if connection_alias:
                current["connections"].pop(connection_alias, None)
            for alias, item in list(current["connections"].items()):
                if item.get("device") == self.alias and item.get("app_instance_id") == app_instance_id:
                    current["connections"].pop(alias, None)
            if not target:
                return
            app_record = target["apps"].pop(app_instance_id, None)
            if app_record:
                orphan = {
                    "app_instance_id": app_instance_id,
                    "app_label": app_record.get("app_label"),
                    "grant_id": app_record.get("grant_id"),
                    "expires_at": app_record.get("expires_at"),
                    "recorded_at": self._now_text(),
                    "origin": target.get("origin"),
                    "installation_id": target.get("installation_id"),
                }
                target["orphans"].append(orphan)
                if len(target["orphans"]) > 50:
                    del target["orphans"][:-50]

        self.profile_store.update(change)
        if orphan:
            return {
                "cancelled_pending": False,
                "orphan": orphan,
                "message": "已清除本机凭据；服务器上的授权可能仍有效，请在可信端「设备与访问」撤销此孤立授权。",
            }
        return {"cancelled_pending": False, "orphan": None, "message": "本机未发现需要保留的授权。"}

    def _remove_unapplied_connection(self, connection_alias: str, app_instance_id: str) -> None:
        connection_alias = validate_alias(connection_alias)

        def change(state: Dict[str, Any]) -> None:
            item = state["connections"].get(connection_alias)
            if (
                item
                and item.get("device") == self.alias
                and item.get("app_instance_id") == app_instance_id
                and not item.get("config_applied")
            ):
                del state["connections"][connection_alias]

        self.profile_store.update(change)

    @classmethod
    def for_connection(
        cls,
        connection_alias: str,
        *,
        transport: Optional[Any] = None,
        profile_dir: Optional[os.PathLike] = None,
        credential_store: Optional[Any] = None,
        clock: Optional[Callable[[], datetime]] = None,
        sleep: Optional[Callable[[float], None]] = None,
        timeout: float = CONNECTOR_DEFAULT_TIMEOUT_SECONDS,
    ) -> "Connector":
        connection_alias = validate_alias(connection_alias)
        state = ConnectorStateStore(Path(profile_dir) if profile_dir is not None else default_profile_dir()).read()
        connection = state["connections"].get(connection_alias)
        if not connection:
            raise ConnectorFailure("connection_not_found", status=409)
        instance = cls(
            connection["device"],
            transport=transport,
            profile_dir=profile_dir,
            credential_store=credential_store,
            clock=clock,
            sleep=sleep,
            timeout=timeout,
        )
        instance._relay_connection_alias = connection_alias
        instance._relay_app_instance = connection["app_instance_id"]
        return instance

    def _mcp_post(
        self,
        app_instance_id: str,
        message: Mapping[str, Any],
        *,
        request_kind: Optional[str] = None,
    ) -> Any:
        device, _device_token = self._require_registered()
        app_token = self._app_token(app_instance_id)
        if not app_token:
            raise ConnectorFailure("authorization_required", status=409)
        self._verify_pinned(device)
        url = device["origin"].rstrip("/") + "/memory-connect/mcp"
        request_headers = self._headers(app_token)
        if request_kind == "trial":
            request_headers["X-OneMem-Request-Kind"] = "trial"
        try:
            response = self.transport.request(
                "POST",
                url,
                headers=request_headers,
                body=_json_bytes(dict(message)),
                timeout=self._timeout,
            )
        except ConnectorFailure:
            raise
        except Exception:
            raise ConnectorFailure("service_unavailable", status=503) from None
        status = int(getattr(response, "status", 0))
        if 300 <= status <= 399:
            raise ConnectorFailure("redirect_blocked", status=409)
        raw = bytes(getattr(response, "body", b"") or b"")
        if status in (401, 403):
            self._delete_app_token(app_instance_id)
            raise ConnectorFailure("grant_unavailable", status=401)
        if status == 202:
            return None
        if status != 200:
            raise _failure_for_http(status, "", retry_after=None, request_id=None)
        data = _safe_json_loads(raw)
        if not isinstance(data, dict):
            raise ConnectorFailure("invalid_response", status=503)
        expected_id = message.get("id")
        if expected_id is not None and data.get("id") != expected_id:
            raise ConnectorFailure("invalid_response", status=503)
        return data

    @staticmethod
    def _rpc_error(req_id: Any, code: int, message: str) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    @staticmethod
    def _validate_relay_message(message: Any) -> None:
        if not isinstance(message, dict):
            raise ConnectorFailure("invalid_request", status=400)
        method = message.get("method")
        if type(method) is not str or method not in CONNECTOR_ALLOWED_METHODS:
            raise ConnectorFailure("method_not_allowed", status=400)
        if method == "tools/call":
            params = message.get("params")
            if not isinstance(params, dict):
                raise ConnectorFailure("invalid_request", status=400)
            if params.get("name") != "memory_bootstrap":
                raise ConnectorFailure("tool_unavailable", status=403)
            arguments = params.get("arguments", {})
            if not isinstance(arguments, dict):
                raise ConnectorFailure("invalid_request", status=400)
            if set(arguments) - {"max_chars"}:
                raise ConnectorFailure("invalid_request", status=400)
            if "max_chars" in arguments:
                value = arguments["max_chars"]
                if type(value) is not int or isinstance(value, bool) or not 256 <= value <= 1200:
                    raise ConnectorFailure("invalid_request", status=400)

    def relay_message(self, message: Any, *, app_instance_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Relay one restricted MCP JSON-RPC message without content caching."""

        selected_app = self._relay_app_instance if self._relay_app_instance is not None else app_instance_id
        if not selected_app:
            raise ConnectorFailure("connection_not_found", status=409)
        self._validate_relay_message(message)
        return self._mcp_post(selected_app, message)

    def trial(self, app_instance_id: str, *, max_chars: Optional[int] = None) -> Dict[str, Any]:
        app_instance_id = _validate_app_instance(app_instance_id)
        if max_chars is not None and (
            type(max_chars) is not int or isinstance(max_chars, bool) or not 256 <= max_chars <= 1200
        ):
            raise ConnectorFailure("invalid_request", status=400)
        state = self.profile_store.read()
        device = self._load_device(state)
        if not device or app_instance_id not in device.get("apps", {}):
            raise ConnectorFailure("authorization_required", status=409)
        self._rpc_id += 1
        self._mcp_post(app_instance_id, {
            "jsonrpc": "2.0",
            "id": self._rpc_id,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "onemem-connector", "version": "1.1.0"},
            },
        })
        self._rpc_id += 1
        listed = self._mcp_post(app_instance_id, {
            "jsonrpc": "2.0", "id": self._rpc_id, "method": "tools/list", "params": {},
        })
        result_obj = listed.get("result") if isinstance(listed, dict) and isinstance(listed.get("result"), dict) else {}
        tools = result_obj.get("tools")
        names = [tool.get("name") for tool in tools if isinstance(tool, dict)] if isinstance(tools, list) else []
        if names != ["memory_bootstrap"]:
            self._delete_app_token(app_instance_id)
            raise ConnectorFailure("protocol_unsupported", status=409)
        self._rpc_id += 1
        arguments = {} if max_chars is None else {"max_chars": max_chars}
        called = self._mcp_post(app_instance_id, {
            "jsonrpc": "2.0",
            "id": self._rpc_id,
            "method": "tools/call",
            "params": {"name": "memory_bootstrap", "arguments": arguments},
        }, request_kind="trial")
        if not isinstance(called, dict) or not isinstance(called.get("result"), dict):
            raise ConnectorFailure("invalid_response", status=503)
        result = called["result"]
        if result.get("isError"):
            raise ConnectorFailure("invalid_response", status=503)
        sanitized = _sanitize_bootstrap_result(result.get("structuredContent"))
        if sanitized["status"] in ("ready", "partial", "empty"):
            self._record_evidence(
                "trial_succeeded",
                result=sanitized["status"],
                app_instance_id=app_instance_id,
            )
        return sanitized

    def status(self) -> Dict[str, Any]:
        state = self.profile_store.read()
        device = self._load_device(state)
        now = self._now()
        registered = bool(device and device.get("device_id") and self._device_token())
        apps: List[Dict[str, Any]] = []
        orphans: List[Dict[str, Any]] = []
        connections: List[Dict[str, Any]] = []
        if device:
            for alias, connection in sorted(state["connections"].items()):
                if connection.get("device") == self.alias:
                    connections.append({
                        "alias": alias,
                        "app_instance_id": connection.get("app_instance_id"),
                        "config_applied": connection.get("config_applied") is True,
                    })
            for instance_id, app in sorted(device.get("apps", {}).items()):
                has_token = bool(self._app_token(instance_id))
                expires = _parse_utc(app.get("expires_at"))
                app_status = "authorization_required" if not has_token else (
                    "expired" if expires is not None and now >= expires else "active"
                )
                apps.append({
                    "app_instance_id": instance_id,
                    "app_label": app.get("app_label"),
                    "grant_id": app.get("grant_id"),
                    "expires_at": app.get("expires_at"),
                    "capabilities": list(app.get("capabilities") or ()),
                    "status": app_status,
                    "connection_aliases": [
                        alias for alias, connection in sorted(state["connections"].items())
                        if connection.get("device") == self.alias
                        and connection.get("app_instance_id") == instance_id
                    ],
                })
            orphans = [dict(item) for item in device.get("orphans", []) if isinstance(item, dict)]
        evidence_counts = {kind: 0 for kind in CONNECTOR_EVIDENCE_KINDS}
        for event in state["evidence"]:
            if event.get("device") == self.alias and event.get("kind") in evidence_counts:
                evidence_counts[event["kind"]] += 1
        pending = [
            {
                "request_id": item["request_id"],
                "app_instance_id": item["app_instance_id"],
                "app_label": item["app_label"],
                "expires_at": item["expires_at"],
            }
            for item in self._pending_grants.values()
            if item.get("device") == self.alias
        ]
        return {
            "alias": self.alias,
            "registered": registered,
            "profile": None if not device else {
                "origin": device["origin"],
                "installation_id": device["installation_id"],
                "device_id": device["device_id"],
                "device_label": device["device_label"],
                "registered_at": device["registered_at"],
            },
            "apps": apps,
            "pending_grants": pending,
            "connections": connections,
            "orphans": orphans,
            "evidence_counts": evidence_counts,
            "persistent_config_supported": self.persistent_config_supported,
        }


def _parse_retry_after(value: Optional[str]) -> Optional[int]:
    if not value:
        return None
    text = value.strip()
    if not text.isdigit():
        return None
    parsed = int(text)
    return min(parsed, 3600) if parsed >= 0 else None


def _is_confirmed_cancel_terminal(
    failure: ConnectorFailure,
    request_id: str,
    allowed_status_codes: Any,
) -> bool:
    """Accept only a protocol terminal tied to the exact local request."""

    return (
        failure.request_id == request_id
        and (failure.status, failure.code) in allowed_status_codes
    )


def _failure_for_http(
    status: int,
    code: str,
    *,
    retry_after: Optional[int],
    request_id: Optional[str],
) -> ConnectorFailure:
    known = {
        "invalid_request", "invalid_device_label", "invalid_installation_id",
        "invalid_user_code", "invalid_device_code", "pairing_denied", "pairing_expired",
        "pairing_cancelled", "pairing_consumed", "pairing_not_found",
        "invalid_device_token", "invalid_app_instance_id", "invalid_app_label",
        "invalid_capability", "grant_denied", "grant_expired", "grant_cancelled",
        "grant_consumed", "grant_request_not_found", "grant_not_found", "grant_device_mismatch",
        "invalid_claim_code", "delivery_rejected", "state_conflict", "rate_limited",
        "not_found", "service_unavailable", "method_not_allowed", "unsupported_media_type",
    }
    resolved = code if code in known else (
        "response_unconfirmed" if status == 403 and code == ""
        else "service_unavailable" if status >= 500
        else "not_found" if status == 404
        else "invalid_request"
    )
    if status == 401:
        resolved = "device_authorization_required" if "device" in code else "grant_unavailable"
    if status == 429:
        resolved = "rate_limited"
    return ConnectorFailure(
        resolved,
        status=status,
        retry_after=retry_after if resolved == "rate_limited" else None,
        request_id=request_id,
    )


def _sanitize_bootstrap_result(value: Any) -> Dict[str, Any]:
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise ConnectorFailure("invalid_response", status=503)
    status = value.get("status")
    if status not in ("ready", "partial", "empty", "unavailable"):
        raise ConnectorFailure("invalid_response", status=503)
    raw_items = value.get("items")
    if not isinstance(raw_items, list) or len(raw_items) > 8:
        raise ConnectorFailure("invalid_response", status=503)
    items = []
    for item in raw_items:
        if (
            not isinstance(item, dict)
            or set(item) != {"ref", "key", "text"}
            or any(type(item.get(key)) is not str for key in ("ref", "key", "text"))
            or len(item["text"]) > 200
        ):
            raise ConnectorFailure("invalid_response", status=503)
        items.append({"ref": item["ref"], "key": item["key"], "text": item["text"]})
    coverage = value.get("coverage")
    if not isinstance(coverage, dict) or set(coverage) != {"complete", "reasons"}:
        raise ConnectorFailure("invalid_response", status=503)
    if type(coverage.get("complete")) is not bool:
        raise ConnectorFailure("invalid_response", status=503)
    reasons = coverage.get("reasons")
    if (
        not isinstance(reasons, list)
        or any(reason not in ("review_required", "budget", "verification_incomplete") for reason in reasons)
    ):
        raise ConnectorFailure("invalid_response", status=503)
    revision = value.get("context_revision")
    if revision is not None and (type(revision) is not str or len(revision) > 128):
        raise ConnectorFailure("invalid_response", status=503)
    return {
        "schema_version": 1,
        "status": status,
        "context_revision": revision,
        "items": items,
        "coverage": {"complete": coverage["complete"], "reasons": list(reasons)},
    }


def _bounded_stdio_lines(source: Any) -> Iterable[Optional[str]]:
    """Yield lines without buffering more than the configured stdio limit."""

    limit = CONNECTOR_MAX_STDIO_LINE_BYTES
    while True:
        raw_line = source.readline(limit + 1)
        if raw_line == "" or raw_line == b"":
            return
        try:
            encoded = raw_line.encode("utf-8") if isinstance(raw_line, str) else bytes(raw_line)
        except (AttributeError, TypeError, UnicodeEncodeError):
            yield None
            continue
        too_long = len(encoded) > limit
        if too_long:
            newline = b"\n" if isinstance(raw_line, bytes) else "\n"
            while raw_line and not raw_line.endswith(newline):
                raw_line = source.readline(limit + 1)
            yield None
        else:
            if isinstance(raw_line, str):
                yield raw_line
            else:
                try:
                    yield raw_line.decode("utf-8")
                except UnicodeDecodeError:
                    yield None


def stdio_bridge(
    connector: Connector,
    *,
    stdin: Any = None,
    stdout: Any = None,
) -> int:
    """Serve one connection alias as a line-delimited restricted MCP bridge."""

    source = stdin if stdin is not None else sys.stdin
    target = stdout if stdout is not None else sys.stdout
    for raw_line in _bounded_stdio_lines(source):
        if raw_line is None:
            response = Connector._rpc_error(None, -32600, _SAFE_MESSAGES["invalid_request"])
            target.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
            target.flush()
            continue
        line = raw_line.strip()
        if not line:
            continue
        try:
            if len(line.encode("utf-8")) > CONNECTOR_MAX_STDIO_LINE_BYTES:
                raise ConnectorFailure("invalid_request", status=400)
            try:
                message = json.loads(line)
            except (json.JSONDecodeError, ValueError, TypeError, RecursionError):
                response = Connector._rpc_error(None, -32700, "Parse error")
            else:
                req_id = message.get("id") if isinstance(message, dict) else None
                try:
                    response = connector.relay_message(message)
                except ConnectorFailure as failure:
                    code = -32601 if failure.code == "tool_unavailable" else (
                        -32602 if failure.code in ("invalid_request", "method_not_allowed") else -32001
                    )
                    response = Connector._rpc_error(req_id, code, failure.message)
        except ConnectorFailure as failure:
            response = Connector._rpc_error(None, -32600, failure.message)
        if response is not None:
            target.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
            target.flush()
    return 0


__all__ = [
    "CONNECTOR_ALLOWED_METHODS",
    "CONNECTOR_DEFAULT_POLL_SECONDS",
    "CONNECTOR_DEFAULT_TIMEOUT_SECONDS",
    "CONNECTOR_EVIDENCE_KINDS",
    "CONNECTOR_LABELS",
    "CONNECTOR_MAX_RESPONSE_BYTES",
    "CONNECTOR_MAX_STDIO_LINE_BYTES",
    "CONNECTOR_PROTOCOL_VERSION",
    "CONNECTOR_STATE_VERSION",
    "Connector",
    "ConnectorFailure",
    "ConnectorStateStore",
    "DeviceRegistration",
    "GrantRequestView",
    "HTTPResponse",
    "HTTPSJSONTransport",
    "HostIdentity",
    "IssuedGrant",
    "MacOSKeychainCredentialStore",
    "MemoryCredentialStore",
    "PairingStart",
    "PollWait",
    "default_credential_store",
    "default_profile_dir",
    "normalize_https_origin",
    "stdio_bridge",
    "validate_alias",
]
