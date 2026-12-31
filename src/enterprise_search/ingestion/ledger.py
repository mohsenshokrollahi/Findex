"""Postgres job ledger with leases and heartbeats (R23.9), retries at 5, 25, 125 s (R8.8), reaper."""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, text

from enterprise_search.common.db.session import Database
from enterprise_search.common.errors import Conflict, NotFound

RETRY_DELAYS_S = (5, 25, 125)
LEASE_S = 60
REAP_WITHIN_S = 120
KINDS = ("ingest", "delete", "reindex", "acl_update")


def now_utc() -> datetime:
    return datetime.now(UTC)


def retry_delay(retries_done: int) -> int | None:
    """Delay before retry number `retries_done + 1`, or None when the 3 retries are used up."""
    return RETRY_DELAYS_S[retries_done] if 0 <= retries_done < len(RETRY_DELAYS_S) else None


@dataclass(frozen=True)
class Job:
    id: str
    kind: str
    document_id: str | None
    data_source_id: str
    index_version_id: str | None
    attempt: int
    state: str
    error_reason: str | None = None


def _job(r: Any) -> Job:
    return Job(str(r.id), r.kind, str(r.document_id) if r.document_id else None, str(r.data_source_id),
               str(r.index_version_id) if r.index_version_id else None, r.attempt, r.state, r.error_reason)


class JobLedger:
    def __init__(self, db: Database, clock: Callable[[], datetime] = now_utc, lease_s: int = LEASE_S) -> None:
        self.db, self._clock, self.lease_s = db, clock, lease_s

    def enqueue(self, conn: Connection, kind: str, data_source_id: str, document_id: str | None = None,
                index_version_id: str | None = None, delay_s: float = 0) -> str:
        if kind not in KINDS:
            raise ValueError(kind)
        return str(conn.execute(text("""INSERT INTO ingestion_job (kind, data_source_id, document_id, index_version_id,
                                        available_at) VALUES (:k, CAST(:s AS uuid), CAST(:d AS uuid),
                                        CAST(:v AS uuid), :a) RETURNING id"""),
                                {"k": kind, "s": data_source_id, "d": document_id, "v": index_version_id,
                                 "a": self._clock() + timedelta(seconds=delay_s)}).scalar_one())

    def lease(self, worker_id: str, job_id: str | None = None) -> Job | None:
        """Atomically claim one due job (or the named one). Duplicate deliveries find nothing to claim."""
        now = self._clock()
        with self.db.transaction() as c:
            row = c.execute(text("""SELECT id FROM ingestion_job WHERE state='queued' AND available_at <= :now
                                    AND (CAST(:j AS uuid) IS NULL OR id = CAST(:j AS uuid))
                                    ORDER BY available_at, created_at LIMIT 1 FOR UPDATE SKIP LOCKED"""),
                            {"now": now, "j": job_id}).one_or_none()
            if row is None:
                return None
            r = c.execute(text("""UPDATE ingestion_job SET state='running', attempt=attempt+1, worker_id=:w,
                                  lease_expires_at=:l, heartbeat_at=:now, updated_at=:now WHERE id=:i RETURNING *"""),
                          {"w": worker_id, "l": now + timedelta(seconds=self.lease_s), "now": now,
                           "i": row.id}).one()
            return _job(r)

    def heartbeat(self, job_id: str, worker_id: str) -> bool:
        now = self._clock()
        with self.db.transaction() as c:
            n = c.execute(text("""UPDATE ingestion_job SET heartbeat_at=:now, lease_expires_at=:l, updated_at=:now
                                  WHERE id=CAST(:i AS uuid) AND state='running' AND worker_id=:w"""),
                          {"now": now, "l": now + timedelta(seconds=self.lease_s), "i": job_id, "w": worker_id}).rowcount
        return n == 1

    def complete(self, job_id: str, worker_id: str) -> bool:
        """Idempotent: a job already finished (or reassigned after a lease loss) is left alone."""
        with self.db.transaction() as c:
            n = c.execute(text("""UPDATE ingestion_job SET state='succeeded', lease_expires_at=NULL, error_reason=NULL,
                                  updated_at=:now WHERE id=CAST(:i AS uuid) AND state='running' AND worker_id=:w"""),
                          {"now": self._clock(), "i": job_id, "w": worker_id}).rowcount
        return n == 1

    def fail(self, job_id: str, worker_id: str, reason: str, *, transient: bool) -> tuple[str, float | None]:
        """Returns ("queued", delay) when a retry is scheduled, else ("failed", None)."""
        now = self._clock()
        with self.db.transaction() as c:
            row = c.execute(text("SELECT attempt FROM ingestion_job WHERE id=CAST(:i AS uuid) AND state='running' "
                                 "AND worker_id=:w FOR UPDATE"), {"i": job_id, "w": worker_id}).one_or_none()
            if row is None:
                return ("lost", None)
            delay = retry_delay(row.attempt - 1) if transient else None  # attempt 1 is the first run
            if delay is None:
                c.execute(text("""UPDATE ingestion_job SET state='failed', error_reason=:r, lease_expires_at=NULL,
                                  updated_at=:now WHERE id=CAST(:i AS uuid)"""),
                          {"r": reason[:2000], "now": now, "i": job_id})
                return ("failed", None)
            c.execute(text("""UPDATE ingestion_job SET state='queued', error_reason=:r, lease_expires_at=NULL,
                              available_at=:a, updated_at=:now WHERE id=CAST(:i AS uuid)"""),
                      {"r": reason[:2000], "a": now + timedelta(seconds=delay), "now": now, "i": job_id})
            return ("queued", float(delay))

    def reap(self) -> list[str]:
        """Requeue running jobs whose lease expired (a crashed worker). The lost run does not use a retry."""
        now = self._clock()
        with self.db.transaction() as c:
            rows = c.execute(text("""UPDATE ingestion_job SET state='queued', attempt=GREATEST(attempt-1, 0),
                                     available_at=:now, lease_expires_at=NULL, worker_id=NULL, updated_at=:now,
                                     error_reason='worker lease expired'
                                     WHERE state='running' AND lease_expires_at < :now RETURNING id"""),
                             {"now": now}).all()
        return [str(r.id) for r in rows]

    def manual_retry(self, job_id: str) -> Job:
        """Admin retry of a failed job: a fresh attempt is due immediately (R8.12)."""
        with self.db.transaction() as c:
            row = c.execute(text("SELECT state FROM ingestion_job WHERE id=CAST(:i AS uuid) FOR UPDATE"),
                            {"i": job_id}).one_or_none()
            if row is None:
                raise NotFound(f"Job {job_id!r} not found")
            if row.state != "failed":
                raise Conflict(f"Only failed jobs can be retried (state: {row.state})")
            r = c.execute(text("""UPDATE ingestion_job SET state='queued', attempt=0, available_at=:now,
                                  error_reason=NULL, updated_at=:now WHERE id=CAST(:i AS uuid) RETURNING *"""),
                          {"now": self._clock(), "i": job_id}).one()
            return _job(r)

    def get(self, job_id: str) -> Job:
        with self.db.transaction() as c:
            r = c.execute(text("SELECT * FROM ingestion_job WHERE id=CAST(:i AS uuid)"), {"i": job_id}).one_or_none()
        if r is None:
            raise NotFound(f"Job {job_id!r} not found")
        return _job(r)

    def due_unpublished(self, older_than_s: float = 5.0, limit: int = 500) -> list[tuple[str, str]]:
        """Queued jobs that are due and have waited a few seconds: the scheduler re-publishes them to the broker, so a job
        enqueued without a publish (an ACL change, a lost message) still runs. A duplicate delivery is harmless."""
        now = self._clock()
        with self.db.transaction() as c:
            rows = c.execute(text("""SELECT id::text, kind FROM ingestion_job WHERE state='queued' AND available_at <= :now
                                     AND created_at <= :old ORDER BY created_at LIMIT :n"""),
                             {"now": now, "old": now - timedelta(seconds=older_than_s), "n": limit}).all()
        return [(r[0], r[1]) for r in rows]

    def counts(self, data_source_id: str) -> dict[str, int]:
        with self.db.transaction() as c:
            rows = c.execute(text("SELECT state, count(*) FROM ingestion_job WHERE data_source_id=CAST(:s AS uuid) "
                                  "GROUP BY state"), {"s": data_source_id}).all()
        return {r[0]: int(r[1]) for r in rows}
