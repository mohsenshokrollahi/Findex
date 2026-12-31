"""Hybrid search with access control enforced twice: in the index filter and again against PostgreSQL (R11, R17)."""
import asyncio
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy import text

from enterprise_search.common.db.session import Database
from enterprise_search.common.metrics import SEARCH_DURATION, SEARCH_REQUESTS
from enterprise_search.common.ports.protocols import VectorStoreAdapter
from enterprise_search.common.ports.types import Scored
from enterprise_search.ingestion.policies import compile_all, may_see, passage_groups
from enterprise_search.search.fusion import apply_rerank, query_terms, rrf_merge, snippet
from enterprise_search.search.query import SearchFilters, parse_query
from enterprise_search.settings.service import SettingsService
from enterprise_search.vectorstore.index_versions import IndexVersionService
from enterprise_search.vectorstore.sparse import text_to_sparse

log = logging.getLogger(__name__)
CANDIDATES, MAX_RESULTS = 100, 50


class Models(Protocol):
    async def embed(self, model_id: str, texts: Sequence[str]) -> list[Sequence[float]]: ...
    async def rerank(self, query: str, documents: Sequence[str], timeout_s: float) -> list[float] | None: ...


@dataclass(frozen=True)
class Hit:
    chunk_id: str
    document_id: str
    title: str
    path: str
    location: str
    text: str
    snippet: str
    score: float  # ranking score
    relevance: float  # 0 to 1, used for the confidence estimate
    source: str
    file_type: str
    modified_at: str | None

    def public(self) -> dict[str, Any]:
        d = dict(self.__dict__)
        del d["text"]
        return d


@dataclass(frozen=True)
class SearchResult:
    hits: list[Hit]
    reranked: bool
    above_threshold: bool
    took_ms: int


def describe_location(p: dict[str, Any]) -> str:
    if p.get("page"):
        return f"page {p['page']}"
    if p.get("sheet"):
        return f"sheet {p['sheet']}"
    return str(p.get("heading_path") or "")


class SearchService:
    def __init__(self, db: Database, store: VectorStoreAdapter, versions: IndexVersionService, models: Models,
                 settings: SettingsService) -> None:
        self.db, self.store, self.versions, self.models, self.settings = db, store, versions, models, settings

    def user_groups(self, account_id: str) -> list[str]:
        """Read fresh every time, so leaving a group takes effect with the next question."""
        with self.db.transaction() as c:
            return [r[0] for r in c.execute(text("SELECT m.group_id::text FROM group_membership m JOIN account a ON a.id = m.account_id "
                                                 "WHERE a.id = CAST(:a AS uuid) AND a.status = 'active'"), {"a": account_id})]

    def _authorize(self, hits: Sequence[Scored], groups: Sequence[str]) -> list[tuple[Scored, str]]:
        """Keep passages of current, visible documents only, judged by the database and not by the index."""
        ids = sorted({str(h.payload["document_id"]) for h in hits})
        with self.db.transaction() as c:
            docs = {r.id: r for r in c.execute(text("""
                SELECT d.id::text AS id, d.indexed_version AS v, a.group_ids::text[] AS acl, s.name AS source
                FROM document d JOIN document_acl a ON a.document_id = d.id JOIN data_source s ON s.id = d.data_source_id
                WHERE d.id = ANY(CAST(:ids AS uuid[])) AND d.deleted_at IS NULL AND d.indexed_version IS NOT NULL
                  AND d.status IN ('indexed', 'failed') AND a.group_ids && CAST(:g AS uuid[])"""), {"ids": ids, "g": list(groups)})}
            patterns = compile_all(c.execute(text("SELECT regex, group_id::text FROM sensitive_pattern")))
        out = []
        for h in hits:
            d = docs.get(str(h.payload["document_id"]))
            if d is None or h.payload.get("document_version") != d.v:
                continue
            if may_see(groups, d.acl, passage_groups(str(h.payload.get("text", "")), d.acl, patterns)):
                out.append((h, d.source))
        return out

    async def search(self, account_id: str, raw_query: object, filters: SearchFilters | None = None, *, limit: int = 10,
                     mode: str = "search") -> SearchResult:
        t0 = time.perf_counter()
        outcome = "error"
        try:
            q = parse_query(raw_query, mode)
            groups = await asyncio.to_thread(self.user_groups, account_id)
            iv = await asyncio.to_thread(self.versions.active)
            if not groups or iv is None:
                outcome = "empty"
                return SearchResult([], False, False, 0)
            flt: dict[str, Any] = {**(filters or SearchFilters()).to_store_filter(), "visible": True, "acl_groups_any": groups}
            if q.phrases:
                flt["phrases"] = list(q.phrases)
            vec = (await self.models.embed(iv.model_id, [q.retrieval_text]))[0]
            dense, sparse = await asyncio.gather(self.store.query_by_vector(iv.collection, vec, CANDIDATES, flt),
                                                 self.store.query_sparse(iv.collection, text_to_sparse(q.retrieval_text), CANDIDATES, flt))
            allowed = await asyncio.to_thread(self._authorize, rrf_merge([dense, sparse]), groups)
            sources = {h.chunk_id: s for h, s in allowed}
            merged = [h for h, _ in allowed]
            top_n = max(int(self.settings.get("search.rerank_top_n")), 1)
            scores = await self.models.rerank(q.retrieval_text, [str(h.payload["text"]) for h in merged[:top_n]],
                                              float(self.settings.get("search.rerank_timeout_seconds")))
            limit = min(max(limit, 1), MAX_RESULTS)
            ranked, reranked = apply_rerank(merged[:top_n], scores, limit) if scores is not None else (merged[:limit], False)
            above = bool(ranked)
            if reranked:
                threshold = float(self.settings.get("search.relevance_threshold"))
                ranked = [h for h in ranked if h.score >= threshold]
                above = bool(ranked)
            cosine = {h.chunk_id: max(0.0, min(1.0, h.score)) for h in dense}
            floor = min(cosine.values(), default=0.5)
            terms = query_terms(q.retrieval_text)
            hits = [Hit(h.chunk_id, str(h.payload["document_id"]), str(h.payload.get("file_name", "")), str(h.payload.get("path", "")),
                        describe_location(dict(h.payload)), str(h.payload["text"]), snippet(str(h.payload["text"]), terms), h.score,
                        h.score if reranked else cosine.get(h.chunk_id, floor), sources[h.chunk_id],
                        str(h.payload.get("file_type") or ""), h.payload.get("modified_at")) for h in ranked]
            outcome = "success" if hits else "empty"
            return SearchResult(hits, reranked, above, int((time.perf_counter() - t0) * 1000))
        finally:
            SEARCH_REQUESTS.labels(outcome).inc()
            SEARCH_DURATION.observe(time.perf_counter() - t0)
