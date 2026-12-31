"""Liveness, readiness and metrics. The proxy routes /health and /ready only; /metrics stays on the internal network."""
import logging
from concurrent.futures import ThreadPoolExecutor

import psutil
from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text

from enterprise_search.api.deps import C
from enterprise_search.common.metrics import CPU, FAILED_JOBS, FRESHNESS, MEMORY, QUEUE_DEPTH

log = logging.getLogger(__name__)
router = APIRouter()
_proc = psutil.Process()


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
def ready(c: C, response: Response) -> dict[str, str]:
    """Says only whether everything works; which part does not is in the server's log."""
    def ok(name: str) -> bool:
        try:
            c.readiness[name]()
            return True
        except Exception as e:
            log.warning("%s is not ready: %s", name, e)
            return False

    with ThreadPoolExecutor(4) as ex:
        good = all(list(ex.map(ok, c.readiness)))
    response.status_code = 200 if good else 503
    return {"status": "ready" if good else "not ready"}


@router.get("/metrics", include_in_schema=False)
def metrics(c: C) -> Response:
    with c.db.transaction() as conn:
        q, f, age = conn.execute(text("SELECT count(*) FILTER (WHERE state = 'queued'), count(*) FILTER (WHERE state = 'failed'), "
                                      "COALESCE(extract(epoch FROM now() - min(created_at) FILTER (WHERE state = 'queued')), 0) "
                                      "FROM ingestion_job")).one()
    QUEUE_DEPTH.set(q)
    FAILED_JOBS.set(f)
    FRESHNESS.set(float(age))
    CPU.set(_proc.cpu_percent())
    MEMORY.set(_proc.memory_info().rss)
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
