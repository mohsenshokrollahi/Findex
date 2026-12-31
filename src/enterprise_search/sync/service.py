"""Scans: compare a source with the index and queue the differences (R14)."""
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, text

from enterprise_search.audit.service import AuditService
from enterprise_search.common.db.session import Database
from enterprise_search.common.errors import Conflict
from enterprise_search.common.ports.types import SourceObject
from enterprise_search.connectors.base import classify
from enterprise_search.connectors.filters import matches_any, wanted
from enterprise_search.connectors.service import ConnectorService
from enterprise_search.ingestion.ledger import JobLedger
from enterprise_search.sync.locks import LockStore
from enterprise_search.sync.planner import IndexedDoc, decide_event, plan_sync
from enterprise_search.sync.schedule import is_due

log = logging.getLogger(__name__)
SCAN_LOCK_S = 3600
SCAN_LIMIT_S = 3300.0  # stop before the lock can expire
DEFAULT_RECONCILE_S = 86400


class SyncService:
    def __init__(self, db: Database, connectors: ConnectorService, ledger: JobLedger, locks: LockStore, audit: AuditService,
                 publish: Callable[[str, str], None] = lambda job_id, kind: None,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.db, self.connectors, self.ledger, self.locks, self.audit = db, connectors, ledger, locks, audit
        self.publish, self._clock = publish, clock

    def _exclusions(self) -> list[str]:
        with self.db.transaction() as c:
            return [r[0] for r in c.execute(text("SELECT path_pattern FROM exclusion_policy"))]

    @staticmethod
    def _wanted(src: dict[str, Any], path: str) -> bool:
        return len(path) <= 1024 and "\x00" not in path and wanted(
            path, src["include_patterns"], src["exclude_patterns"], src["extension_allowlist"])

    def _indexed(self, c: Connection, source_id: str, path: str | None = None) -> dict[str, IndexedDoc]:
        rows = c.execute(text("SELECT id::text, path, source_modified_at, size FROM document WHERE data_source_id = CAST(:s AS uuid) "
                              "AND deleted_at IS NULL AND (CAST(:p AS text) IS NULL OR path = :p)"), {"s": source_id, "p": path})
        return {r.path: IndexedDoc(r.path, r.source_modified_at, r.size, None, r.id) for r in rows}

    def _queue_ingest(self, c: Connection, src: dict[str, Any], o: SourceObject, excluded: bool) -> tuple[str, str] | None:
        """Create or refresh the document row, then queue it. The recorded time and size stop repeat scans re-queueing it."""
        doc = c.execute(text("""
            INSERT INTO document (data_source_id, path, file_name, owner, source_modified_at, size, tags, status, status_reason)
            VALUES (CAST(:s AS uuid), :p, :f, :o, :m, :z, :t, :st, :sr)
            ON CONFLICT (data_source_id, path) DO UPDATE SET owner = EXCLUDED.owner, source_modified_at = EXCLUDED.source_modified_at,
              size = EXCLUDED.size, tags = EXCLUDED.tags, content_hash = NULL,
              status = CASE WHEN document.deleted_at IS NULL AND document.indexed_version IS NOT NULL AND NOT :ex
                            THEN document.status ELSE EXCLUDED.status END,
              status_reason = EXCLUDED.status_reason,
              indexed_version = CASE WHEN document.deleted_at IS NULL THEN document.indexed_version END, deleted_at = NULL
            RETURNING id::text"""),
            {"s": src["id"], "p": o.path, "f": o.path.rsplit("/", 1)[-1], "o": o.owner, "m": o.modified_at, "z": o.size,
             "t": src["tags"], "ex": excluded, "st": "excluded" if excluded else "pending",
             "sr": "matches an exclusion" if excluded else None}).scalar_one()
        return None if excluded else (self.ledger.enqueue(c, "ingest", src["id"], doc), "ingest")

    def _queue_delete(self, c: Connection, source_id: str, doc: IndexedDoc) -> tuple[str, str]:
        c.execute(text("UPDATE document SET deleted_at = now() WHERE id = CAST(:i AS uuid)"), {"i": doc.document_id})
        return self.ledger.enqueue(c, "delete", source_id, doc.document_id), "delete"

    def _publish(self, jobs: list[tuple[str, str]]) -> None:
        for job_id, kind in jobs:
            try:
                self.publish(job_id, kind)
            except Exception:  # the scheduler republishes anything the broker missed
                log.warning("could not publish jobs now; the scheduler will retry", exc_info=True)
                return

    def scan(self, source_id: str, actor: str | None = None) -> dict[str, int]:
        src = self.connectors.row(source_id)
        if src["status"] == "disabled":
            raise Conflict("This source is turned off")
        token = self.locks.acquire(f"scan:{source_id}", SCAN_LOCK_S)
        if token is None:
            raise Conflict("This source is already being checked")
        try:
            deadline = time.monotonic() + SCAN_LIMIT_S
            listing: list[SourceObject] = []
            try:
                for o in self.connectors.connector(src).list(None):
                    if time.monotonic() > deadline:
                        raise TimeoutError("the listing took too long")
                    if self._wanted(src, o.path):
                        listing.append(o)
            except Exception as e:  # an incomplete listing is never used: it would look like deletions
                reason = f"{classify(e).value}: {e}"[:500]
                with self.db.transaction() as c:
                    c.execute(text("UPDATE data_source SET status = 'failed', last_error = :e, last_scan_at = :t "
                                   "WHERE id = CAST(:i AS uuid) AND status <> 'disabled'"),
                              {"e": reason, "t": self._clock(), "i": source_id})
                    self.audit.record(actor or "scheduler", "source.scan", source_id, "failure", details={"reason": reason}, conn=c)
                raise
            exclusions = self._exclusions()
            by_path = {o.path: o for o in listing}
            jobs: list[tuple[str, str]] = []
            with self.db.transaction() as c:
                indexed = self._indexed(c, source_id)
                plan = plan_sync(listing, indexed)
                for p in (*plan.new, *plan.modified):
                    if job := self._queue_ingest(c, src, by_path[p], matches_any(p, exclusions)):
                        jobs.append(job)
                jobs += [self._queue_delete(c, source_id, indexed[p]) for p in plan.deleted]
                c.execute(text("UPDATE data_source SET status = 'enabled', last_error = NULL, last_scan_at = :t, "
                               "last_success_scan_at = :t WHERE id = CAST(:i AS uuid) AND status <> 'disabled'"),
                          {"t": self._clock(), "i": source_id})
                counts = {"new": len(plan.new), "modified": len(plan.modified), "deleted": len(plan.deleted),
                          "unchanged": len(plan.unchanged)}
                if actor or jobs:
                    self.audit.record(actor or "scheduler", "source.scan", source_id, details=counts, conn=c)
            self._publish(jobs)
            return counts
        finally:
            self.locks.release(f"scan:{source_id}", token)

    def scan_due(self) -> list[str]:
        now, done = self._clock(), []
        with self.db.transaction() as c:
            rows = c.execute(text("SELECT id::text, scan_schedule, reconcile_interval, last_scan_at FROM data_source "
                                  "WHERE status <> 'disabled'")).all()
        for r in rows:
            fallback = {"interval_seconds": r.reconcile_interval or DEFAULT_RECONCILE_S}
            if is_due(r.scan_schedule, r.last_scan_at, now) or is_due(fallback, r.last_scan_at, now):
                try:
                    self.scan(r.id)
                    done.append(r.id)
                except Exception as e:
                    log.warning("scan of %s failed: %s", r.id, e)
        return done

    def handle_event(self, source_id: str, object_id: str) -> str:
        """React to one file notification by looking at the file as it is now."""
        src = self.connectors.row(source_id)
        if src["status"] == "disabled" or not self._wanted(src, object_id):
            return "none"
        try:
            current: SourceObject | None = self.connectors.connector(src).stat(object_id)
        except (FileNotFoundError, NotADirectoryError):
            current = None
        jobs: list[tuple[str, str]] = []
        with self.db.transaction() as c:
            doc = self._indexed(c, source_id, object_id).get(object_id)
            action = decide_event(current, doc)
            if action == "ingest" and current is not None:
                if job := self._queue_ingest(c, src, current, matches_any(object_id, self._exclusions())):
                    jobs.append(job)
            elif action == "delete" and doc is not None:
                jobs.append(self._queue_delete(c, source_id, doc))
        self._publish(jobs)
        return action
