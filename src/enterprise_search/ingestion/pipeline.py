"""Turns one file into searchable passages, replacing the previous version in one step (R8, R14.9).

A new version is written hidden and becomes current when the document row is committed. Search only accepts passages of
the version named in that row, so a failure at any point leaves the previous version in place.
"""
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any, Protocol

from sqlalchemy import text

from enterprise_search.authz.acl import materialize_document_acl
from enterprise_search.common.aio import run_sync
from enterprise_search.common.db.session import Database
from enterprise_search.common.metrics import INGEST_DOCUMENTS
from enterprise_search.common.ports.protocols import ObjectStore, VectorStoreAdapter
from enterprise_search.common.ports.registry import Registry
from enterprise_search.common.ports.types import ChunkRecord, ExtractedText, ExtractionError
from enterprise_search.connectors.filters import matches_any
from enterprise_search.connectors.service import ConnectorService
from enterprise_search.ingestion.admission import SIZE_LIMIT_REASON, Scanner, Verdict, admit, read_limited
from enterprise_search.ingestion.chunking import ChunkConfig, chunk_document, chunk_id
from enterprise_search.ingestion.extractors import ExtractorDispatcher, register_default_extractors
from enterprise_search.ingestion.ledger import Job
from enterprise_search.ingestion.policies import compile_all, passage_groups, redact
from enterprise_search.ingestion.sandbox import run_extractor
from enterprise_search.vectorstore.index_versions import IndexVersion, IndexVersionService
from enterprise_search.vectorstore.sparse import text_to_sparse

log = logging.getLogger(__name__)
EMBED_BATCH = 32
MAX_CHUNKS = 200_000


class PermanentError(Exception):
    """Trying again will not help."""


class Embedder(Protocol):
    async def embed(self, model_id: str, texts: Sequence[str]) -> list[Sequence[float]]: ...


@dataclass(frozen=True)
class Doc:
    id: str
    source_id: str
    path: str
    file_name: str
    owner: str | None
    modified_at: datetime | None
    content_hash: str | None
    tags: list[str]
    status: str
    text_key: str | None
    indexed_version: int | None
    deleted: bool
    chunk: ChunkConfig
    max_mb: int


class IngestPipeline:
    def __init__(self, db: Database, connectors: ConnectorService, store: VectorStoreAdapter, objects: ObjectStore,
                 versions: IndexVersionService, embedder: Embedder, scanner: Scanner, extractor_socket: str | None = None) -> None:
        self.db, self.connectors, self.store, self.objects = db, connectors, store, objects
        self.versions, self.embedder, self.scanner, self.socket = versions, embedder, scanner, extractor_socket
        reg = Registry()
        register_default_extractors(reg)
        self.dispatcher = ExtractorDispatcher(reg)

    def _doc(self, document_id: str) -> Doc | None:
        with self.db.transaction() as c:
            r = c.execute(text("""SELECT d.id::text, d.data_source_id::text, d.path, d.file_name, d.owner, d.source_modified_at,
                                  d.content_hash, d.tags, d.status, d.extracted_text_key, d.indexed_version,
                                  d.deleted_at IS NOT NULL AS gone, s.chunk_target_tokens AS ct, s.chunk_overlap_pct AS co,
                                  s.max_file_mb FROM document d JOIN data_source s ON s.id = d.data_source_id
                                  WHERE d.id = CAST(:i AS uuid)"""), {"i": document_id}).one_or_none()
        if r is None:
            return None
        values: list[Any] = [*list(r)[:12], ChunkConfig(r.ct, r.co), r.max_file_mb]
        return Doc(*values)

    def _finish(self, doc: Doc, status: str, reason: str | None) -> None:
        """Record why a file is not indexed, and take any older version out of the index."""
        INGEST_DOCUMENTS.labels(status).inc()
        with self.db.transaction() as c:
            c.execute(text("UPDATE document SET status = :s, status_reason = :r, indexed_version = NULL WHERE id = CAST(:i AS uuid)"),
                      {"s": status, "r": reason, "i": doc.id})
        self._purge(doc)

    def _purge(self, doc: Doc) -> None:
        for v in self.versions.existing():
            run_sync(self.store.delete(v.collection, {"document_id": doc.id}))
        with self.db.transaction() as c:
            c.execute(text("DELETE FROM chunk_ref WHERE document_id = CAST(:i AS uuid)"), {"i": doc.id})
            c.execute(text("UPDATE document SET extracted_text_key = NULL WHERE id = CAST(:i AS uuid)"), {"i": doc.id})
        if doc.text_key:
            self.objects.delete(doc.text_key)

    # --- ingest ---------------------------------------------------------------------------------
    def ingest(self, job: Job) -> None:
        doc = self._doc(job.document_id or "00000000-0000-0000-0000-000000000000")
        if doc is None or doc.deleted or doc.status == "excluded":
            return
        with self.db.transaction() as c:
            exclusions = [r[0] for r in c.execute(text("SELECT path_pattern FROM exclusion_policy"))]
            rules = compile_all(c.execute(text("SELECT pattern, replacement FROM redaction_rule ORDER BY created_at")))
        if matches_any(doc.path, exclusions):
            return self._finish(doc, "excluded", "matches an exclusion")
        try:
            f = self.connectors.connector(self.connectors.row(doc.source_id)).read(doc.path)
        except FileNotFoundError:
            raise PermanentError("the file no longer exists") from None
        with f:
            data = read_limited(f, doc.max_mb)
        if data is None:
            return self._finish(doc, "skipped", SIZE_LIMIT_REASON)
        digest = sha256(data).hexdigest()
        if digest == doc.content_hash and doc.indexed_version is not None:
            return
        a = admit(doc.file_name, data, max_mb=doc.max_mb, scanner=self.scanner, dispatcher=self.dispatcher)
        if a.verdict is not Verdict.OK or a.content_type is None:
            return self._finish(doc, a.verdict.value, a.reason)
        res = run_extractor(self.dispatcher.name_for(a.content_type) or "", data, a.content_type, socket_path=self.socket)
        del data
        if isinstance(res, ExtractionError):
            raise PermanentError(res.reason)
        extracted = redact(res, rules)
        if not extracted.text.strip():
            return self._finish(doc, "skipped", "no text in this file")
        self._replace(doc, extracted, digest, a.size)

    def _replace(self, doc: Doc, extracted: ExtractedText, digest: str, size: int | None) -> None:
        with self.db.transaction() as c:
            new = 1 + int(c.execute(text("SELECT GREATEST(COALESCE(max(version), 0), :v) FROM document_version WHERE "
                                         "document_id = CAST(:i AS uuid)"), {"i": doc.id, "v": doc.indexed_version or 0}).scalar_one())
            groups = materialize_document_acl(c, doc.id)
            patterns = compile_all(c.execute(text("SELECT regex, group_id::text FROM sensitive_pattern")))
        key = f"extracted/{doc.id}/{new}.json"
        self.objects.put(key, json.dumps({"text": extracted.text, "locations": list(extracted.locations)}).encode())
        targets = self.versions.writable()
        if not targets:
            raise RuntimeError("there is no active index version yet")
        refs = {v.id: self._write(doc, extracted, new, groups, patterns, v, visible=False) for v in targets}
        for v in targets:
            run_sync(self.store.set_payload(v.collection, {"document_id": doc.id, "document_version": new}, {"visible": True}))
        with self.db.transaction() as c:
            still = c.execute(text("SELECT deleted_at IS NULL AND status <> 'excluded' FROM document WHERE id = CAST(:i AS uuid) "
                                   "FOR UPDATE"), {"i": doc.id}).scalar_one_or_none()
            if still:
                p = {"i": doc.id, "v": new, "h": digest, "z": size, "m": doc.modified_at, "k": key}
                c.execute(text("INSERT INTO document_version (document_id, version, content_hash, size, source_modified_at) "
                               "VALUES (CAST(:i AS uuid), :v, :h, :z, :m)"), p)
                c.execute(text("UPDATE document SET version = :v, indexed_version = :v, content_hash = :h, status = 'indexed', "
                               "status_reason = NULL, extracted_text_key = :k WHERE id = CAST(:i AS uuid)"), p)
                c.execute(text("DELETE FROM chunk_ref WHERE document_id = CAST(:i AS uuid)"), p)
                for iv, ids in refs.items():
                    self._save_refs(c, doc.id, new, iv, ids)
        if not still:  # removed while it was being read
            for v in targets:
                run_sync(self.store.delete(v.collection, {"document_id": doc.id, "document_version": new}))
            self.objects.delete(key)
            return
        INGEST_DOCUMENTS.labels("indexed").inc()
        for v in self.versions.existing():
            run_sync(self.store.delete(v.collection, {"document_id": doc.id, "document_version_not": new}))
        if doc.text_key and doc.text_key != key:
            self.objects.delete(doc.text_key)

    @staticmethod
    def _save_refs(c: Any, doc_id: str, version: int, iv: str, ids: Sequence[str]) -> None:
        if ids:
            c.execute(text("INSERT INTO chunk_ref (chunk_id, document_id, document_version, index_version_id, ordinal) VALUES "
                           "(CAST(:c AS uuid), CAST(:d AS uuid), :v, CAST(:iv AS uuid), :o) ON CONFLICT DO NOTHING"),
                      [{"c": cid, "d": doc_id, "v": version, "iv": iv, "o": o} for o, cid in enumerate(ids)])

    def _write(self, doc: Doc, extracted: ExtractedText, version: int, groups: list[str], patterns: Any, iv: IndexVersion,
               *, visible: bool) -> list[str]:
        chunks = chunk_document(extracted, doc.chunk)
        if len(chunks) > MAX_CHUNKS:
            raise PermanentError("the document is too long to index")
        same = {"document_id": doc.id, "document_version": version}
        run_sync(self.store.delete(iv.collection, same))  # leftovers of an earlier attempt
        ids: list[str] = []
        base = {**same, "data_source_id": doc.source_id, "path": doc.path, "file_name": doc.file_name, "owner": doc.owner,
                "file_type": doc.file_name.rsplit(".", 1)[-1].lower() if "." in doc.file_name else "", "tags": doc.tags,
                "modified_at": (doc.modified_at or datetime(1970, 1, 1, tzinfo=UTC)).isoformat(), "index_version": iv.id,
                "visible": visible}
        for i in range(0, len(chunks), EMBED_BATCH):
            batch = chunks[i:i + EMBED_BATCH]
            vectors = run_sync(self.embedder.embed(iv.model_id, [c.text for c in batch]))
            if any(len(v) != iv.dimension for v in vectors):
                raise PermanentError("the embedding model returned vectors of the wrong size")
            records = []
            for ch, vec in zip(batch, vectors, strict=True):
                acl, restricted = passage_groups(ch.text, groups, patterns)
                cid = chunk_id(doc.id, version, ch.ordinal, iv.id)
                ids.append(cid)
                records.append(ChunkRecord(cid, doc.id, version, vec, text_to_sparse(ch.text), ch.text, {
                    **base, "acl_groups": acl, "restricted": restricted, "char_start": ch.char_start, "char_end": ch.char_end,
                    "page": ch.page, "sheet": ch.sheet, "heading_path": ch.heading_path, "ordinal": ch.ordinal, "kind": ch.kind}))
            run_sync(self.store.upsert(iv.collection, records))
        return ids

    # --- other jobs -----------------------------------------------------------------------------
    def delete(self, job: Job) -> None:
        doc = self._doc(job.document_id) if job.document_id else None
        if doc is not None and (doc.deleted or doc.status == "excluded"):
            with self.db.transaction() as c:
                c.execute(text("UPDATE document SET indexed_version = NULL WHERE id = CAST(:i AS uuid)"), {"i": doc.id})
            self._purge(doc)

    def reindex(self, job: Job) -> None:
        """Copy one document into an index version that is being built, from its stored text."""
        doc = self._doc(job.document_id) if job.document_id else None
        if doc is None or doc.deleted or doc.indexed_version is None or doc.text_key is None or job.index_version_id is None:
            return
        iv = self.versions.get(job.index_version_id)
        d = json.loads(self.objects.get(doc.text_key))
        with self.db.transaction() as c:
            groups = materialize_document_acl(c, doc.id)
            patterns = compile_all(c.execute(text("SELECT regex, group_id::text FROM sensitive_pattern")))
        ids = self._write(doc, ExtractedText(d["text"], d["locations"]), doc.indexed_version, groups, patterns, iv, visible=True)
        with self.db.transaction() as c:
            self._save_refs(c, doc.id, doc.indexed_version, iv.id, ids)

    def acl_update(self, job: Job) -> None:
        doc = self._doc(job.document_id) if job.document_id else None
        if doc is None or doc.deleted:
            return
        with self.db.transaction() as c:
            groups = materialize_document_acl(c, doc.id)
            patterns = compile_all(c.execute(text("SELECT regex, group_id::text FROM sensitive_pattern")))
        for v in self.versions.existing():
            by_acl: dict[tuple[tuple[str, ...], bool], list[str]] = {}
            for r in run_sync(self.store.query_by_filter(v.collection, {"document_id": doc.id}, MAX_CHUNKS)):
                acl, restricted = passage_groups(r.text, groups, patterns)
                by_acl.setdefault((tuple(acl), restricted), []).append(r.chunk_id)
            for (key, restricted), ids in by_acl.items():
                for i in range(0, len(ids), 500):
                    run_sync(self.store.set_payload(v.collection, {"chunk_ids": ids[i:i + 500]},
                                                    {"acl_groups": list(key), "restricted": restricted}))
