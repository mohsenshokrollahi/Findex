"""Applied to every request: trace id, request size limit, cross-site protection, browser security headers."""
import json
from typing import Any
from urllib.parse import urlsplit

from fastapi import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from enterprise_search.common.errors import ErrorCode, error_body
from enterprise_search.common.tracing import new_trace_id
from enterprise_search.llm.uploads import CHUNK_MAX

MAX_BODY = 1024 * 1024
SAFE = {"GET", "HEAD", "OPTIONS"}
HEADERS = [(b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"), (b"referrer-policy", b"no-referrer"),
           (b"cross-origin-resource-policy", b"same-origin"), (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'"),
           (b"strict-transport-security", b"max-age=31536000")]


def cross_site(method: str, headers: dict[bytes, bytes]) -> bool:
    """Browsers always say where a state-changing request comes from. Tools send neither header and carry no cookie."""
    if method in SAFE:
        return False
    if headers.get(b"sec-fetch-site", b"same-origin") not in (b"same-origin", b"none"):
        return True
    origin = headers.get(b"origin")
    return origin is not None and urlsplit(origin.decode("latin-1")).netloc.lower() != headers.get(b"host", b"").decode("latin-1").lower()


class SecurityMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        trace = new_trace_id()
        headers: dict[bytes, bytes] = dict(scope["headers"])

        async def out(m: Message) -> None:
            if m["type"] == "http.response.start":
                m["headers"] = [*m.get("headers", []), *HEADERS, (b"x-trace-id", trace.encode())]
                if not any(k.lower() == b"cache-control" for k, _ in m["headers"]):
                    m["headers"].append((b"cache-control", b"no-store"))
            await send(m)

        async def refuse(status: int, code: ErrorCode, message: str) -> None:
            body = json.dumps(error_body(code, message, trace_id=trace)).encode()
            await out({"type": "http.response.start", "status": status, "headers": [(b"content-type", b"application/json")]})
            await out({"type": "http.response.body", "body": body})

        if cross_site(scope["method"], headers):
            await refuse(403, ErrorCode.FORBIDDEN, "Requests from other sites are not accepted")
            return
        limit = CHUNK_MAX if scope["path"].startswith("/api/v1/admin/model-uploads/") and scope["path"].endswith("/chunk") else MAX_BODY
        declared = headers.get(b"content-length", b"0")
        if not declared.isdigit() or int(declared) > limit:
            await refuse(413, ErrorCode.VALIDATION_ERROR, "The request is too large")
            return
        seen = 0

        async def counted() -> Message:
            nonlocal seen
            m: dict[str, Any] = dict(await receive())
            seen += len(m.get("body", b""))
            if seen > limit:
                raise HTTPException(413, "The request is too large")
            return m

        await self.app(scope, counted, out)
