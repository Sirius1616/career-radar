"""Request hardening middleware for size limits and rate limiting."""

import logging

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import Settings, get_settings
from app.db import session_scope
from app.services import rate_limit
from app.services.audit import SecurityEventType, record_security_event

logger = logging.getLogger(__name__)


def _client_host(scope: Scope) -> str:
    client = scope.get("client")
    if client and client[0]:
        return str(client[0])
    return "unknown"


def _body_limit_for(path: str, settings: Settings) -> int:
    if path == "/cv/documents" or path.startswith("/cv/documents/"):
        return settings.max_cv_upload_bytes + 1_000_000
    return settings.max_request_body_bytes


def _limit_for(method: str, path: str) -> tuple[str, int] | None:
    settings = get_settings()
    if method == "POST" and path in {"/auth/login", "/auth/register"}:
        return "auth", settings.rate_limit_auth_per_minute
    if method == "POST" and path.endswith("/submission/execute"):
        return "submission", settings.rate_limit_submission_per_minute
    if method == "POST" and path.endswith("/trigger"):
        return "trigger", settings.rate_limit_trigger_per_minute
    if method in {"POST", "PATCH", "PUT", "DELETE"}:
        return "write", settings.rate_limit_write_per_minute
    return None


class SecurityMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        settings = get_settings()
        body_limit = _body_limit_for(str(scope.get("path", "/")), settings)
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        content_length = headers.get(b"content-length")
        if content_length is not None:
            try:
                declared = int(content_length)
            except ValueError:
                declared = 0
            if declared > body_limit:
                await self._error(scope, send, 413, "Request body too large")
                return

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > body_limit:
                await self._error(scope, send, 413, "Request body too large")
                return
            if not message.get("more_body", False):
                break

        rejection = self._check_rate_limits(scope)
        if rejection is not None:
            await self._error(scope, send, 429, "Rate limit exceeded", rejection[1])
            return

        delivered = False

        async def replay() -> Message:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)

    def _check_rate_limits(self, scope: Scope) -> tuple[str, dict[str, str]] | None:
        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", "/"))
        host = _client_host(scope)
        settings = get_settings()
        if not settings.rate_limit_enabled:
            return None
        checks = [("global", settings.rate_limit_global_per_minute, f"{host}:global")]
        endpoint = _limit_for(method, path)
        if endpoint is not None:
            bucket, limit = endpoint
            checks.append((bucket, limit, f"{host}:{bucket}:{method}:{path}"))

        for bucket, limit, identity in checks:
            with session_scope() as session:
                allowed, _count, retry_after = rate_limit.consume(
                    session,
                    bucket=bucket,
                    identity=identity,
                    limit=limit,
                    window_seconds=settings.rate_limit_window_seconds,
                )
            if not allowed:
                self._audit(bucket, identity, path, host)
                return bucket, {"Retry-After": str(retry_after)}
        return None

    def _audit(self, bucket: str, identity: str, path: str, ip_address: str) -> None:
        try:
            with session_scope() as session:
                record_security_event(
                    session,
                    event_type=SecurityEventType.RATE_LIMIT_EXCEEDED,
                    subject=bucket,
                    detail={"path": path, "identity": identity},
                    ip_address=ip_address,
                )
        except Exception:
            logger.exception("security.audit.failed")

    async def _error(
        self,
        scope: Scope,
        send: Send,
        status_code: int,
        detail: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        response = JSONResponse(
            {"detail": detail}, status_code=status_code, headers=headers or {}
        )
        await response(scope, self._empty_receive, send)

    async def _empty_receive(self) -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}
