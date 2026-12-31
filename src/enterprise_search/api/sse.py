"""Server-sent events for streamed answers."""
import json
import logging
from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Any

from starlette.responses import StreamingResponse

from enterprise_search.common.errors import sse_error_event, to_body

log = logging.getLogger(__name__)


def event(name: str, data: dict[str, Any]) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def frames(events: AsyncIterator[tuple[str, dict[str, Any]]]) -> AsyncIterator[str]:
    yield ": open\n\n"
    try:
        async with aclosing(events) as evs:  # type: ignore[type-var]
            async for name, data in evs:
                yield event(name, data)
    except Exception as e:
        if to_body(e)[0] >= 500:
            log.warning("answer failed", exc_info=True)
        yield sse_error_event(e)


def sse_response(events: AsyncIterator[tuple[str, dict[str, Any]]]) -> StreamingResponse:
    return StreamingResponse(frames(events), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
