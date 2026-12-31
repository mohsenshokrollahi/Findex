"""Runs one job from the ledger: lease, heartbeat, work, then success, retry or failure (R8.8, R23.9)."""
import logging
import threading
from collections.abc import Callable

from sqlalchemy import text

from enterprise_search.common.errors import AppError, DependencyUnavailable, Timeout
from enterprise_search.common.metrics import INGEST_DOCUMENTS
from enterprise_search.ingestion.ledger import Job, JobLedger
from enterprise_search.ingestion.pipeline import IngestPipeline, PermanentError

log = logging.getLogger(__name__)
HEARTBEAT_S = 15.0


class JobRunner:
    def __init__(self, ledger: JobLedger, pipeline: IngestPipeline) -> None:
        self.ledger, self.pipeline = ledger, pipeline
        self._work: dict[str, Callable[[Job], None]] = {"ingest": pipeline.ingest, "delete": pipeline.delete,
                                                        "reindex": pipeline.reindex, "acl_update": pipeline.acl_update}

    def run(self, job_id: str, worker_id: str) -> tuple[str, float | None]:
        """Returns the job's new state and, for a retry, the delay in seconds."""
        job = self.ledger.lease(worker_id, job_id)
        if job is None:
            return ("not_due", None)
        stop = threading.Event()

        def beat() -> None:
            while not stop.wait(HEARTBEAT_S):
                try:
                    self.ledger.heartbeat(job.id, worker_id)
                except Exception:
                    log.warning("heartbeat failed", exc_info=True)

        t = threading.Thread(target=beat, daemon=True)
        t.start()
        try:
            with self.ledger.db.transaction() as c:  # one job per document at a time, also across workers
                c.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:d, 0))"), {"d": job.document_id or job.id})
                self._work[job.kind](job)
        except Exception as e:
            permanent = isinstance(e, PermanentError) or (
                isinstance(e, AppError) and not isinstance(e, DependencyUnavailable | Timeout))
            reason = f"{e}" if isinstance(e, PermanentError | AppError) else f"{type(e).__name__}: {e}"
            log.warning("job %s (%s) failed: %s", job.id, job.kind, reason, exc_info=not permanent)
            state, delay = self.ledger.fail(job.id, worker_id, reason, transient=not permanent)
            if state == "failed" and job.kind == "ingest":
                INGEST_DOCUMENTS.labels("failed").inc()
                with self.ledger.db.transaction() as c:  # an older indexed version stays searchable
                    c.execute(text("UPDATE document SET status = 'failed', status_reason = :r WHERE id = CAST(:d AS uuid)"),
                              {"r": reason[:2000], "d": job.document_id})
            return (state, delay)
        finally:
            stop.set()
            t.join(1)
        self.ledger.complete(job.id, worker_id)
        return ("succeeded", None)
