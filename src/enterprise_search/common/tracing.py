"""Trace ids: one per request or job, taken from OpenTelemetry when a span is active."""
import secrets
from contextvars import ContextVar

from opentelemetry import trace

_trace_id: ContextVar[str | None] = ContextVar("trace_id", default=None)


def new_trace_id() -> str:
    tid = secrets.token_hex(16)
    _trace_id.set(tid)
    return tid


def current_trace_id() -> str:
    ctx = trace.get_current_span().get_span_context()
    if ctx.is_valid:
        return format(ctx.trace_id, "032x")
    return _trace_id.get() or new_trace_id()
