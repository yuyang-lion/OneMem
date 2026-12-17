"""In-memory JSON adapter for the opt-in ``/memory-connect/v1`` routes.

Pairing routes are T02; grant request/exchange routes are T03.  The adapter
does not open sockets; ``server.MCPHTTPHandler`` wires it behind an explicitly
injected runtime and it is disabled unless constructed with ``enabled=True``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
from types import MappingProxyType
from typing import Any, Dict, Mapping, Optional

from .grants import GrantFailure, GrantsService
from .pairing import PairingFailure, PairingService
from .state import ConnectStateError


BASE_PATH = "/memory-connect/v1"
_REQUEST_ID_RE = re.compile(r"^req_[A-Za-z0-9_-]{16,100}$")
_MAX_JSON_BYTES = 8192
_PAIRING_ROUTES = {
    BASE_PATH + "/host": "GET",
    BASE_PATH + "/pairings": "POST",
    BASE_PATH + "/pairings/exchange": "POST",
    BASE_PATH + "/requests/cancel": "POST",
}
_GRANT_ROUTES = {
    BASE_PATH + "/grants": "POST",
    BASE_PATH + "/grants/exchange": "POST",
}


@dataclass(frozen=True)
class ControlRequest:
    method: str
    path: str
    body: bytes = b""
    headers: Mapping[str, str] = field(default_factory=dict)
    source: str = "unknown"
    rate_source: Optional[str] = None


@dataclass(frozen=True)
class ControlResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes = b""
    on_send: Optional[Any] = field(default=None, repr=False, compare=False)

    def json(self) -> Any:
        if not self.body:
            return None
        return json.loads(self.body.decode("utf-8"))


def _reject_duplicate_keys(pairs: Any) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(_value: str) -> Any:
    raise ValueError("non-finite JSON number")


def _json_bytes(payload: Any) -> bytes:
    return (
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode("utf-8")


class ConnectControl:
    """Route public device-control operations in memory."""

    def __init__(
        self,
        service: PairingService,
        *,
        grants: Optional[GrantsService] = None,
        enabled: bool = False,
    ) -> None:
        self._service = service
        self._grants = grants
        self._enabled = enabled is True

    def _route_method(self, path: str) -> Optional[str]:
        method = _PAIRING_ROUTES.get(path)
        if method is not None:
            return method
        if self._grants is not None:
            return _GRANT_ROUTES.get(path)
        return None

    def finalize(self, response: ControlResponse) -> ControlResponse:
        """Run the delivery-time version check immediately before sending."""

        guard = response.on_send
        if guard is None:
            return response
        replacement = guard()
        return replacement if replacement is not None else ControlResponse(
            status=response.status, headers=response.headers, body=response.body
        )

    @staticmethod
    def _headers(extra: Optional[Mapping[str, str]] = None) -> Mapping[str, str]:
        values = {
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
        }
        if extra:
            values.update(extra)
        return MappingProxyType(values)

    def _json_response(
        self,
        status: int,
        payload: Any,
        *,
        extra_headers: Optional[Mapping[str, str]] = None,
    ) -> ControlResponse:
        headers = self._headers(extra_headers)
        values = dict(headers)
        values["Content-Type"] = "application/json; charset=utf-8"
        return ControlResponse(status=status, headers=MappingProxyType(values), body=_json_bytes(payload))

    def _empty_response(self, status: int, *, extra_headers: Optional[Mapping[str, str]] = None) -> ControlResponse:
        return ControlResponse(status=status, headers=self._headers(extra_headers), body=b"")

    def _error(
        self,
        status: int,
        code: str,
        request_id: Optional[str] = None,
        *,
        retry_after: Optional[int] = None,
        extra_headers: Optional[Mapping[str, str]] = None,
    ) -> ControlResponse:
        headers = dict(extra_headers or {})
        if retry_after is not None:
            headers["Retry-After"] = str(retry_after)
        return self._json_response(
            status,
            {"code": code, "request_id": request_id},
            extra_headers=headers,
        )

    @staticmethod
    def _safe_request_id(value: Any) -> Optional[str]:
        if type(value) is str and _REQUEST_ID_RE.fullmatch(value):
            return value
        return None

    @staticmethod
    def _normalize_headers(raw: Any) -> Dict[str, str]:
        if raw is None:
            return {}
        if not isinstance(raw, Mapping):
            raise PairingFailure("invalid_request", 400)
        normalized: Dict[str, str] = {}
        for key, value in raw.items():
            if type(key) is not str or type(value) is not str:
                raise PairingFailure("invalid_request", 400)
            lower = key.lower()
            if lower in normalized:
                raise PairingFailure("invalid_request", 400)
            normalized[lower] = value.strip()
        return normalized

    @staticmethod
    def _json_content_type(headers: Mapping[str, str]) -> bool:
        value = headers.get("content-type", "")
        return value.split(";", 1)[0].strip().lower() == "application/json"

    @staticmethod
    def _parse_body(body: Any) -> Dict[str, Any]:
        if type(body) is not bytes or not body or len(body) > _MAX_JSON_BYTES:
            raise PairingFailure("invalid_request", 400)
        try:
            parsed = json.loads(
                body.decode("utf-8"),
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_constant,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError, RecursionError):
            raise PairingFailure("invalid_request", 400) from None
        if type(parsed) is not dict:
            raise PairingFailure("invalid_request", 400)
        return parsed

    @staticmethod
    def _bearer_token(headers: Mapping[str, str]) -> str:
        authorization = headers.get("authorization", "")
        parts = authorization.split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return ""
        return parts[1]

    def _pairing_create(
        self,
        body: Dict[str, Any],
        source: str,
        rate_source: Optional[str],
    ) -> ControlResponse:
        allowed = {"device_label", "installation_id", "target_installation_id"}
        if set(body) - allowed:
            raise PairingFailure("invalid_request", 400)
        if "device_label" not in body:
            raise PairingFailure("invalid_request", 400)
        has_plain = "installation_id" in body
        has_target = "target_installation_id" in body
        if not has_plain and not has_target:
            raise PairingFailure("invalid_request", 400)
        if has_plain and has_target and body["installation_id"] != body["target_installation_id"]:
            raise PairingFailure("invalid_request", 400)
        installation_id = body["installation_id"] if has_plain else body["target_installation_id"]
        operation = self._service.create_pairing(
            body["device_label"],
            installation_id,
            source,
            rate_source=rate_source,
        )
        return self._json_response(operation.status, operation.body)

    def _pairing_exchange(
        self,
        body: Dict[str, Any],
        headers: Mapping[str, str],
        source: str,
        rate_source: Optional[str],
    ) -> ControlResponse:
        if set(body) != {"request_id"}:
            raise PairingFailure("invalid_request", 400, self._safe_request_id(body.get("request_id")))
        request_id = self._safe_request_id(body.get("request_id"))
        if request_id is None:
            raise PairingFailure("invalid_request", 400)
        operation = self._service.exchange_pairing(
            request_id,
            self._bearer_token(headers),
            source,
            rate_source=rate_source,
        )
        return self._json_response(operation.status, operation.body)

    def _grant_create(self, body: Dict[str, Any], headers: Mapping[str, str]) -> ControlResponse:
        if self._grants is None:
            return self._error(404, "not_found")
        if set(body) != {"app_instance_id", "app_label", "requested_capability"}:
            raise GrantFailure("invalid_request", 400)
        operation = self._grants.create_grant(
            self._bearer_token(headers),
            body["app_instance_id"],
            body["app_label"],
            body["requested_capability"],
        )
        return self._json_response(operation.status, operation.body)

    def _grant_exchange(self, body: Dict[str, Any], headers: Mapping[str, str]) -> ControlResponse:
        if self._grants is None:
            return self._error(404, "not_found")
        if set(body) != {"request_id", "claim_code"}:
            raise GrantFailure("invalid_request", 400, self._safe_request_id(body.get("request_id")))
        request_id = self._safe_request_id(body.get("request_id"))
        if request_id is None:
            raise GrantFailure("invalid_request", 400)
        operation = self._grants.exchange_grant(request_id, body["claim_code"], self._bearer_token(headers))
        response = self._json_response(operation.status, operation.body)
        if operation.status != 200:
            return response
        app_token = operation.body["app_token"]

        def delivery_guard() -> Optional[ControlResponse]:
            try:
                self._grants.authenticate_app_token(app_token)
            except Exception:
                return self._error(401, "delivery_rejected", request_id)
            return None

        return ControlResponse(
            status=response.status,
            headers=response.headers,
            body=response.body,
            on_send=delivery_guard,
        )

    def _request_cancel(
        self,
        body: Dict[str, Any],
        headers: Mapping[str, str],
        source: str,
        rate_source: Optional[str],
    ) -> ControlResponse:
        if self._grants is not None and "claim_code" in body:
            if set(body) != {"request_id", "claim_code"}:
                raise GrantFailure("invalid_request", 400, self._safe_request_id(body.get("request_id")))
            request_id = self._safe_request_id(body.get("request_id"))
            if request_id is None:
                raise GrantFailure("invalid_request", 400)
            self._grants.cancel_grant(request_id, body["claim_code"], self._bearer_token(headers))
            return self._empty_response(204)
        if set(body) != {"request_id"}:
            raise PairingFailure("invalid_request", 400, self._safe_request_id(body.get("request_id")))
        request_id = self._safe_request_id(body.get("request_id"))
        if request_id is None:
            raise PairingFailure("invalid_request", 400)
        self._service.cancel_pairing(
            request_id,
            self._bearer_token(headers),
            source,
            rate_source=rate_source,
        )
        return self._empty_response(204)

    def handle(self, request: ControlRequest, *, defer_finalize: bool = False) -> ControlResponse:
        """Handle one request and finalize its delivery guard by default.

        The HTTP adapter passes ``defer_finalize=True`` so the guard runs
        immediately before bytes are sent.
        """

        response = self._handle(request)
        return response if defer_finalize else self.finalize(response)

    def _handle(self, request: ControlRequest) -> ControlResponse:
        if not self._enabled:
            return self._error(404, "not_found")
        if not isinstance(request, ControlRequest) or type(request.method) is not str or type(request.path) is not str:
            return self._error(400, "invalid_request")
        method = request.method.upper()
        path = request.path
        if not path.startswith("/") or "?" in path or "#" in path:
            return self._error(400, "invalid_request")
        allowed_method = self._route_method(path)
        if allowed_method is None:
            return self._error(404, "not_found")
        if method != allowed_method:
            return self._error(405, "method_not_allowed", extra_headers={"Allow": allowed_method})

        safe_request_id: Optional[str] = None
        try:
            headers = self._normalize_headers(request.headers)
            if path == BASE_PATH + "/host":
                if request.body:
                    raise PairingFailure("invalid_request", 400)
                return self._json_response(200, self._service.host_info())
            if not self._json_content_type(headers):
                return self._error(415, "unsupported_media_type")
            body = self._parse_body(request.body)
            safe_request_id = self._safe_request_id(body.get("request_id"))
            if path == BASE_PATH + "/pairings":
                return self._pairing_create(body, request.source, request.rate_source)
            if path == BASE_PATH + "/pairings/exchange":
                return self._pairing_exchange(
                    body,
                    headers,
                    request.source,
                    request.rate_source,
                )
            if path == BASE_PATH + "/grants":
                return self._grant_create(body, headers)
            if path == BASE_PATH + "/grants/exchange":
                return self._grant_exchange(body, headers)
            return self._request_cancel(
                body,
                headers,
                request.source,
                request.rate_source,
            )
        except (PairingFailure, GrantFailure) as failure:
            return self._error(
                failure.status,
                failure.code,
                failure.request_id if failure.request_id is not None else safe_request_id,
                retry_after=failure.retry_after,
            )
        except ConnectStateError:
            return self._error(503, "service_unavailable", safe_request_id)
        except Exception:
            return self._error(500, "internal_error", safe_request_id)


class InMemoryTransport:
    """Local adapter that encodes requests like a minimal JSON HTTP client."""

    def __init__(self, control: ConnectControl, *, default_source: str = "memory-client") -> None:
        self._control = control
        self._default_source = default_source

    def request(
        self,
        method: str,
        path: str,
        *,
        payload: Any = None,
        bearer: Optional[str] = None,
        headers: Optional[Mapping[str, str]] = None,
        source: Optional[str] = None,
    ) -> ControlResponse:
        prepared = dict(headers or {})
        if bearer is not None:
            if any(isinstance(key, str) and key.lower() == "authorization" for key in prepared):
                raise ValueError("authorization header already supplied")
            prepared["Authorization"] = "Bearer " + bearer
        if payload is None:
            body = b""
        elif type(payload) is bytes:
            body = payload
        elif type(payload) is str:
            body = payload.encode("utf-8")
        else:
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if payload is not None and not any(
            isinstance(key, str) and key.lower() == "content-type" for key in prepared
        ):
            prepared["Content-Type"] = "application/json"
        response = self._control.handle(
            ControlRequest(
                method=method,
                path=path,
                body=body,
                headers=prepared,
                source=self._default_source if source is None else source,
            )
        )
        return response
