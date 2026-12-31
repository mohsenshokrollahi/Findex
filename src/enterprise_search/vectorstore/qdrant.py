"""Qdrant adapter: dense and sparse vectors, payload filters, phrase matching."""
import ssl
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from qdrant_client import AsyncQdrantClient
from qdrant_client import models as m

from enterprise_search.common.ports.types import (
    ChunkRecord,
    CollectionStats,
    DenseVec,
    Filter,
    KeywordHit,
    Scored,
    SparseVec,
)
from enterprise_search.vectorstore.filters import KEYWORD_FIELDS, as_list, validate_filter
from enterprise_search.vectorstore.sparse import text_to_sparse

BATCH = 128


def to_qdrant(flt: Filter) -> m.Filter:
    validate_filter(flt)
    must: list[Any] = []
    must_not: list[Any] = []

    def any_of(key: str, v: Any) -> m.FieldCondition:
        return m.FieldCondition(key=key, match=m.MatchAny(any=as_list(v)))

    for k, v in flt.items():
        if k in KEYWORD_FIELDS:
            must.append(any_of(k, v))
        elif k == "acl_groups_any":
            must.append(any_of("acl_groups", v))
        elif k == "tags_any":
            must.append(any_of("tags", v))
        elif k == "tags_all":
            must += [m.FieldCondition(key="tags", match=m.MatchValue(value=t)) for t in as_list(v)]
        elif k == "visible":  # a missing flag counts as visible
            (must_not if v else must).append(m.FieldCondition(key="visible", match=m.MatchValue(value=False)))
        elif k == "restricted":
            (must if v else must_not).append(m.FieldCondition(key="restricted", match=m.MatchValue(value=True)))
        elif k == "document_version":
            must.append(m.FieldCondition(key="document_version", match=m.MatchValue(value=v)))
        elif k == "document_version_not":
            must_not.append(m.FieldCondition(key="document_version", match=m.MatchValue(value=v)))
        elif k == "modified_from":
            must.append(m.FieldCondition(key="modified_at", range=m.DatetimeRange(gte=datetime.fromisoformat(v))))
        elif k == "modified_to":
            must.append(m.FieldCondition(key="modified_at", range=m.DatetimeRange(lt=datetime.fromisoformat(v))))
        elif k == "chunk_ids":
            must.append(m.HasIdCondition(has_id=as_list(v)))
        elif k == "phrases":
            must += [m.FieldCondition(key="text", match=m.MatchPhrase(phrase=p)) for p in as_list(v)]
    return m.Filter(must=must or None, must_not=must_not or None)


class QdrantVectorStore:
    def __init__(self, url: str, api_key: str | None = None, ca_file: str | None = None) -> None:
        kw: dict[str, Any] = {"verify": ssl.create_default_context(cafile=ca_file)} if ca_file else {}
        self.client = AsyncQdrantClient(url=url, api_key=api_key, timeout=30, check_compatibility=False, **kw)

    async def create_collection(self, collection: str, dimension: int) -> None:
        c = self.client
        if not await c.collection_exists(collection):
            await c.create_collection(
                collection, vectors_config={"dense": m.VectorParams(size=dimension, distance=m.Distance.COSINE, on_disk=True)},
                sparse_vectors_config={"sparse": m.SparseVectorParams(modifier=m.Modifier.IDF)}, on_disk_payload=True)
        for f in (*KEYWORD_FIELDS, "acl_groups", "tags"):
            await c.create_payload_index(collection, f, m.PayloadSchemaType.KEYWORD)
        await c.create_payload_index(collection, "document_version", m.PayloadSchemaType.INTEGER)
        for f in ("visible", "restricted"):
            await c.create_payload_index(collection, f, m.PayloadSchemaType.BOOL)
        await c.create_payload_index(collection, "modified_at", m.PayloadSchemaType.DATETIME)
        await c.create_payload_index(collection, "text", m.TextIndexParams(
            type=m.TextIndexType.TEXT, tokenizer=m.TokenizerType.WORD, lowercase=True, max_token_len=128, phrase_matching=True))

    async def delete_collection(self, collection: str) -> None:
        await self.client.delete_collection(collection)

    async def switch_alias(self, alias: str, collection: str) -> None:
        ops: list[Any] = [m.CreateAliasOperation(create_alias=m.CreateAlias(collection_name=collection, alias_name=alias))]
        if any(a.alias_name == alias for a in (await self.client.get_aliases()).aliases):
            ops.insert(0, m.DeleteAliasOperation(delete_alias=m.DeleteAlias(alias_name=alias)))
        await self.client.update_collection_aliases(ops)

    async def upsert(self, collection: str, chunks: Sequence[ChunkRecord]) -> None:
        for i in range(0, len(chunks), BATCH):
            await self.client.upsert(collection, wait=True, points=[m.PointStruct(
                id=c.chunk_id, payload={**c.payload, "text": c.text},
                vector={"dense": list(c.dense), "sparse": m.SparseVector(indices=list(c.sparse), values=list(c.sparse.values()))})
                for c in chunks[i:i + BATCH]])

    async def _count(self, collection: str, f: m.Filter) -> int:
        return int((await self.client.count(collection, count_filter=f, exact=True)).count)

    async def delete(self, collection: str, flt: Filter) -> int:
        f = to_qdrant(flt)
        n = await self._count(collection, f)
        if n:
            await self.client.delete(collection, points_selector=m.FilterSelector(filter=f), wait=True)
        return n

    async def set_payload(self, collection: str, flt: Filter, payload: Mapping[str, Any]) -> int:
        f = to_qdrant(flt)
        n = await self._count(collection, f)
        if n:
            await self.client.set_payload(collection, payload=dict(payload), points=f, wait=True)
        return n

    async def _query(self, collection: str, vec: Any, using: str, k: int, flt: Filter) -> list[Scored]:
        r = await self.client.query_points(collection, query=vec, using=using, limit=k, query_filter=to_qdrant(flt), with_payload=True)
        return [Scored(str(p.id), float(p.score), dict(p.payload or {})) for p in r.points]

    async def query_by_vector(self, collection: str, vec: DenseVec, k: int, flt: Filter) -> list[Scored]:
        return await self._query(collection, list(vec), "dense", k, flt)

    async def query_sparse(self, collection: str, vec: SparseVec, k: int, flt: Filter) -> list[Scored]:
        if not vec:
            return []
        return await self._query(collection, m.SparseVector(indices=list(vec), values=list(vec.values())), "sparse", k, flt)

    async def query_by_filter(self, collection: str, flt: Filter, limit: int) -> list[ChunkRecord]:
        out: list[ChunkRecord] = []
        offset: Any = None
        while len(out) < limit:
            pts, offset = await self.client.scroll(collection, scroll_filter=to_qdrant(flt), limit=min(256, limit - len(out)),
                                                   offset=offset, with_payload=True, with_vectors=False)
            for p in pts:
                pl = dict(p.payload or {})
                out.append(ChunkRecord(str(p.id), str(pl.get("document_id", "")), int(pl.get("document_version", 0)), (), {},
                                       str(pl.pop("text", "")), pl))
            if offset is None:
                break
        return out

    async def stats(self, collection: str) -> CollectionStats:
        info: Any = await self.client.get_collection(collection)
        return CollectionStats(await self._count(collection, m.Filter()), int(info.config.params.vectors["dense"].size))

    async def ping(self) -> None:
        await self.client.get_collections()

    # KeywordIndex
    async def index(self, collection: str, chunks: Sequence[ChunkRecord]) -> None:
        await self.upsert(collection, chunks)

    async def query(self, collection: str, text: str, k: int, flt: Filter, phrases: Sequence[str] = ()) -> list[KeywordHit]:
        f = {**flt, "phrases": list(phrases)} if phrases else flt
        return [KeywordHit(s.chunk_id, s.score) for s in await self.query_sparse(collection, text_to_sparse(text), k, f)]
