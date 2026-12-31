"""Structured JSON logs. Known secret values are removed from every line, whoever wrote it."""
import json
import logging
import sys
from datetime import UTC, datetime

from enterprise_search.common.secret import REDACTED, known_secret_values
from enterprise_search.common.tracing import current_trace_id


def scrub(text: str) -> str:
    for v in sorted(known_secret_values(), key=len, reverse=True):
        if len(v) >= 4:
            text = text.replace(v, REDACTED)
    return text


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        d = {"ts": datetime.fromtimestamp(record.created, UTC).isoformat(), "level": record.levelname,
             "logger": record.name, "message": record.getMessage(), "trace_id": current_trace_id()}
        if record.exc_info:
            d["exception"] = self.formatException(record.exc_info)
        return scrub(json.dumps({k: scrub(str(v)) for k, v in d.items()}, ensure_ascii=False))


def configure_logging(level: str = "INFO") -> None:
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [h]
    root.setLevel(level)
    logging.getLogger("httpx").setLevel(logging.WARNING)
