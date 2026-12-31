"""Index versions: build a new collection beside the live one, switch when it is complete, roll back if needed (R9)."""
import secrets
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text

from enterprise_search.audit.service import AuditService
from enterprise_search.common.db.session import Database
from enterprise_search.common.errors import Conflict, NotFound
from enterprise_search.common.ports.protocols import VectorStoreAdapter
from enterprise_search.ingestion.ledger import JobLedger

RETAIN_DAYS = 7


@dataclass(frozen=True)
class IndexVersion:
    id: str
    collection: str
    dimension: int
    model_id: str
    state: str


class IndexVersionService:
    def __init__(self, db: Database, store: VectorStoreAdapter, ledger: JobLedger, audit: AuditService) -> None:
        self.db, self.store, self.ledger, self.audit = db, store, ledger, audit

    def _select(self, where: str, params: dict[str, Any] | None = None) -> list[IndexVersion]:
        with self.db.transaction() as c:
            return [IndexVersion(*r) for r in c.execute(text(
                "SELECT id::text, collection_name, dimension, embedding_model_id::text, state FROM index_version "  # noqa: S608
                f"WHERE {where}"), params or {})]

    def active(self) -> IndexVersion | None:
        return next(iter(self._select("state = 'active'")), None)

    def writable(self) -> list[IndexVersion]:
        """Every version that must receive changes: the live one and any being built or ready."""
        return self._select("state IN ('active', 'pending', 'ready') ORDER BY state")

    def existing(self) -> list[IndexVersion]:
        """Every version that still has a collection. Deletions must reach retired ones too."""
        return self._select("state <> 'failed'")

    def get(self, iv_id: str) -> IndexVersion:
        found = self._select("id = CAST(:i AS uuid)", {"i": iv_id})
        if not found:
            raise NotFound("Index version not found")
        return found[0]

    def list(self) -> list[dict[str, Any]]:
        with self.db.transaction() as c:
            rows = c.execute(text("SELECT v.id::text, v.collection_name, v.dimension, v.state, v.coverage_pct, v.activated_at, "
                                  "v.retain_until, m.identifier AS model FROM index_version v JOIN model m ON "
                                  "m.id = v.embedding_model_id ORDER BY v.activated_at DESC NULLS FIRST")).mappings().all()
        return [{**r, "activated_at": r["activated_at"] and r["activated_at"].isoformat(),
                 "retain_until": r["retain_until"] and r["retain_until"].isoformat()} for r in rows]

    async def create(self, actor: str, model_id: str, dimension: int, *, model_identifier: str = "") -> str:
        if self._select("state IN ('pending', 'ready')"):
            raise Conflict("Another index version is already being built")
        name = f"chunks_v1_{secrets.token_hex(4)}"
        await self.store.create_collection(name, dimension)
        with self.db.transaction() as c:
            iv = str(c.execute(text("INSERT INTO index_version (embedding_model_id, chunk_config_hash, collection_name, dimension) "
                                    "VALUES (CAST(:m AS uuid), 'v1', :n, :d) RETURNING id::text"),
                               {"m": model_id, "n": name, "d": dimension}).scalar_one())
            for r in c.execute(text("SELECT id::text AS id, data_source_id::text AS sid FROM document WHERE deleted_at IS NULL "
                                    "AND status = 'indexed' AND indexed_version IS NOT NULL")).all():
                self.ledger.enqueue(c, "reindex", r.sid, r.id, iv)
            self.audit.record(actor, "index_version.create", iv, details={"model": model_identifier}, conn=c)
        self.refresh(iv)
        return iv

    def coverage(self, iv_id: str) -> float:
        with self.db.transaction() as c:
            total, done = c.execute(text("""
                SELECT count(*), count(*) FILTER (WHERE EXISTS (SELECT 1 FROM chunk_ref r WHERE r.document_id = d.id
                    AND r.index_version_id = CAST(:v AS uuid) AND r.document_version = d.indexed_version))
                FROM document d WHERE d.deleted_at IS NULL AND d.status = 'indexed'"""), {"v": iv_id}).one()
        return 100.0 if total == 0 else 100.0 * int(done) / int(total)

    def refresh(self, iv_id: str) -> float:
        pct = self.coverage(iv_id)
        with self.db.transaction() as c:
            c.execute(text("UPDATE index_version SET coverage_pct = :p, state = CASE WHEN state IN ('pending','ready') THEN "
                           "CASE WHEN :p >= 100 THEN 'ready' ELSE 'pending' END ELSE state END WHERE id = CAST(:i AS uuid)"),
                      {"p": pct, "i": iv_id})
        return pct

    def refresh_building(self) -> None:
        for v in self._select("state IN ('pending', 'ready')"):
            self.refresh(v.id)

    async def activate(self, actor: str, iv_id: str) -> None:
        v = self.get(iv_id)
        if v.state not in ("pending", "ready", "retired"):
            raise Conflict(f"This version cannot be activated (state: {v.state})")
        pct = self.coverage(iv_id)
        if pct < 100:
            raise Conflict(f"Only {pct:.0f}% of the documents are in this version. Wait until it is complete")
        self._switch(actor, iv_id, "index_version.activate")

    async def rollback(self, actor: str, iv_id: str) -> None:
        """Bring a retired version back. Documents that changed since are missing from it until they are indexed again."""
        if self.get(iv_id).state != "retired":
            raise Conflict("Only a retired version can be restored")
        self._switch(actor, iv_id, "index_version.rollback")
        with self.db.transaction() as c:
            for r in c.execute(text("""SELECT d.id::text AS id, d.data_source_id::text AS sid FROM document d WHERE d.deleted_at IS NULL
                                       AND d.status = 'indexed' AND NOT EXISTS (SELECT 1 FROM chunk_ref r WHERE r.document_id = d.id
                                       AND r.index_version_id = CAST(:v AS uuid) AND r.document_version = d.indexed_version)"""),
                               {"v": iv_id}).all():
                self.ledger.enqueue(c, "reindex", r.sid, r.id, iv_id)

    def _switch(self, actor: str, iv_id: str, action: str) -> None:
        with self.db.transaction() as c:
            c.execute(text("SELECT pg_advisory_xact_lock(7316204)"))
            c.execute(text("UPDATE index_version SET state = 'retired', retain_until = now() + make_interval(days => :d) "
                           "WHERE state = 'active'"), {"d": RETAIN_DAYS})
            c.execute(text("UPDATE index_version SET state = 'active', activated_at = now(), retain_until = NULL "
                           "WHERE id = CAST(:i AS uuid)"), {"i": iv_id})
            self.audit.record(actor, action, iv_id, conn=c)

    async def expire(self) -> int:
        old = self._select("state = 'retired' AND retain_until < now()")
        for v in old:
            await self.store.delete_collection(v.collection)
            with self.db.transaction() as c:
                p = {"i": v.id}
                c.execute(text("DELETE FROM chunk_ref WHERE index_version_id = CAST(:i AS uuid)"), p)
                c.execute(text("DELETE FROM ingestion_job WHERE index_version_id = CAST(:i AS uuid)"), p)
                c.execute(text("DELETE FROM eval_run WHERE index_version_id = CAST(:i AS uuid)"), p)
                c.execute(text("DELETE FROM index_version WHERE id = CAST(:i AS uuid)"), p)
        return len(old)
