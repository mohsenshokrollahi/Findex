"""Uniform error model (R26.5, R26.6) and exception-to-HTTP mapping."""
import logging
from enum import StrEnum
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from enterprise_search.common.tracing import current_trace_id

log = logging.getLogger(__name__)


class ErrorCode(StrEnum):
    VALIDATION_ERROR = "VALIDATION_ERROR"
    UNAUTHENTICATED = "UNAUTHENTICATED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    RATE_LIMITED = "RATE_LIMITED"
    BUSY = "BUSY"
    NO_MODEL_AVAILABLE = "NO_MODEL_AVAILABLE"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"
    TIMEOUT = "TIMEOUT"
    INTERNAL = "INTERNAL"


HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.VALIDATION_ERROR: 400,
    ErrorCode.UNAUTHENTICATED: 401,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.CONFLICT: 409,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.BUSY: 429,
    ErrorCode.NO_MODEL_AVAILABLE: 503,
    ErrorCode.DEPENDENCY_UNAVAILABLE: 503,
    ErrorCode.TIMEOUT: 504,
    ErrorCode.INTERNAL: 500,
}


class AppError(Exception):
    """Base class. Subclasses set `code`; `details` is a list of {field, reason} style dicts."""

    code: ErrorCode = ErrorCode.INTERNAL

    def __init__(
        self,
        message: str,
        *,
        details: list[dict[str, Any]] | None = None,
        retry_after_seconds: int | None = None,
        code: ErrorCode | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or []
        self.retry_after_seconds = retry_after_seconds
        if code is not None:
            self.code = code


class ValidationFailed(AppError):
    code = ErrorCode.VALIDATION_ERROR


class Unauthenticated(AppError):
    code = ErrorCode.UNAUTHENTICATED


class Forbidden(AppError):
    code = ErrorCode.FORBIDDEN


class NotFound(AppError):
    code = ErrorCode.NOT_FOUND


class Conflict(AppError):
    code = ErrorCode.CONFLICT


class RateLimited(AppError):
    code = ErrorCode.RATE_LIMITED


class Busy(AppError):
    code = ErrorCode.BUSY


class NoModelAvailable(AppError):
    code = ErrorCode.NO_MODEL_AVAILABLE


class DependencyUnavailable(AppError):
    code = ErrorCode.DEPENDENCY_UNAVAILABLE


class Timeout(AppError):
    code = ErrorCode.TIMEOUT


def error_body(
    code: ErrorCode,
    message: str,
    details: list[dict[str, Any]] | None = None,
    retry_after_seconds: int | None = None,
    trace_id: str | None = None,
) -> dict[str, Any]:
    err: dict[str, Any] = {
        "code": code.value,
        "message": message,
        "trace_id": trace_id or current_trace_id(),
        "details": details or [],
    }
    if code in (ErrorCode.RATE_LIMITED, ErrorCode.BUSY):
        err["retry_after_seconds"] = retry_after_seconds if retry_after_seconds is not None else 1
    return {"error": err}


def to_body(exc: Exception) -> tuple[int, dict[str, Any]]:
    """Map any exception to (status, body). Unknown exceptions never leak their message."""
    if isinstance(exc, AppError):
        return HTTP_STATUS[exc.code], error_body(exc.code, exc.message, exc.details, exc.retry_after_seconds)
    if isinstance(exc, RequestValidationError):
        details = [
            {"field": ".".join(str(p) for p in e["loc"] if p != "body"), "reason": e["type"]}
            for e in exc.errors()
        ]
        return 400, error_body(ErrorCode.VALIDATION_ERROR, "Request validation failed", details)
    if isinstance(exc, StarletteHTTPException):
        code = {401: ErrorCode.UNAUTHENTICATED, 403: ErrorCode.FORBIDDEN, 404: ErrorCode.NOT_FOUND,
                405: ErrorCode.NOT_FOUND, 409: ErrorCode.CONFLICT, 400: ErrorCode.VALIDATION_ERROR}.get(
            exc.status_code, ErrorCode.INTERNAL
        )
        if exc.status_code == 413:
            return 413, error_body(ErrorCode.VALIDATION_ERROR, str(exc.detail))
        return HTTP_STATUS[code], error_body(code, str(exc.detail))
    return 500, error_body(ErrorCode.INTERNAL, "Internal error")


def sse_error_event(exc: Exception) -> str:
    """Final SSE event for a mid-stream failure (R26.6), same body as an HTTP error."""
    import json

    _, body = to_body(exc)
    return f"event: error\ndata: {json.dumps(body)}\n\n"


def install_error_handlers(app: FastAPI) -> None:
    async def handler(_: Request, exc: Exception) -> JSONResponse:
        status, body = to_body(exc)
        if status >= 500:
            log.error("request failed", exc_info=exc)
        headers = {}
        ra = body["error"].get("retry_after_seconds")
        if ra is not None:
            headers["Retry-After"] = str(ra)
        return JSONResponse(body, status_code=status, headers=headers)

    for exc_type in (AppError, RequestValidationError, StarletteHTTPException, Exception):
        app.add_exception_handler(exc_type, handler)
