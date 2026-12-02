"""Structured JSON logging and pure-ASGI X-Request-ID request context middleware."""

from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
import re
import sys
import time
from typing import Any, Optional
import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

request_id_ctx: ContextVar[Optional[str]] = ContextVar("request_id", default=None)

_REQUEST_ID_RE = re.compile(r"\A[A-Za-z0-9._-]{1,64}\Z")
app_logger = logging.getLogger("pcsms")


class _DynamicStdout:
    """Delegate writes to current sys.stdout so container stdout and pytest capsys both work."""

    def write(self, msg: str) -> int:
        return sys.stdout.write(msg)

    def flush(self) -> None:
        sys.stdout.flush()


def sanitize_request_id(raw: Optional[str]) -> str:
    """Validate an incoming X-Request-ID header or generate a fresh UUID4."""
    if raw and "\r" not in raw and "\n" not in raw:
        candidate = raw.strip(" \t")
        if _REQUEST_ID_RE.fullmatch(candidate):
            return candidate
    return str(uuid.uuid4())


class JsonFormatter(logging.Formatter):
    """Emit single-line JSON log records with correlation request_id and HTTP metadata."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None) or request_id_ctx.get(),
        }
        for field in ("method", "path", "status_code", "duration_ms"):
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure the dedicated ``pcsms`` logger idempotently without clearing root handlers."""
    app_logger.setLevel(level)
    app_logger.propagate = True
    if not any(getattr(h, "_pcsms_json_handler", False) for h in app_logger.handlers):
        handler = logging.StreamHandler(_DynamicStdout())
        handler.setFormatter(JsonFormatter())
        handler._pcsms_json_handler = True  # type: ignore[attr-defined]
        app_logger.addHandler(handler)
    return app_logger


class RequestContextMiddleware:
    """Pure ASGI middleware for X-Request-ID propagation and structured request logging."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        req_id = sanitize_request_id(headers.get("x-request-id"))
        scope.setdefault("state", {})["request_id"] = req_id
        token = request_id_ctx.set(req_id)

        method = scope.get("method", "")
        path = scope.get("path", "")
        start = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message.get("status", 500)
                mutable_headers = MutableHeaders(scope=message)
                mutable_headers["X-Request-ID"] = req_id
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            app_logger.info(
                "%s %s -> %s (%.2fms)",
                method,
                path,
                status_code,
                duration_ms,
                extra={
                    "request_id": req_id,
                    "method": method,
                    "path": path,
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                },
            )
            request_id_ctx.reset(token)
