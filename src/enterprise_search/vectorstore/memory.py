"""In-memory store with the reference filter semantics. Used by tests and as the model for real adapters."""
import math
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from enterprise_search.common.ports.types import (
    ChunkRecord,
    CollectionStats,
    DenseVec,
    Filter,
    KeywordHit,
    Scored,
    SparseVec,
)
from enterprise_search.vectorstore.filters import matches
from enterprise_search.vectorstore.sparse import text_to_sparse


def _cos(a: Sequence[float], b: Sequence[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb) if na and nb else 0.0


class MemoryVectorStore:
    def __init__(self) -> None:
        self.collections: dict[str, tuple[int, dict[str, ChunkRecord]]] = {}
        self.aliases: dict[str, str] = {}

    def _c(self, name: str) -> dict[str, ChunkRecord]:
        return self.collections[self.aliases.get(name, name)][1]

    def _find(self, name: str, flt: Filter) -> list[ChunkRecord]:
        return [r for r in self._c(name).values() if matches(r.payload, r.text, r.chunk_id, flt)]

    async def create_collection(self, collection: str, dimension: int) -> None:
        self.collections.setdefault(collection, (dimension, {}))

    async def delete_collection(self, collection: str) -> None:
        self.collections.pop(collection, None)

    async def switch_alias(self, alias: str, collection: str) -> None:
        self.aliases[alias] = collection

    async def upsert(self, collection: str, chunks: Sequence[ChunkRecord]) -> None:
        dim, data = self.collections[self.aliases.get(collection, collection)]
        if any(len(c.dense) != dim for c in chunks):
            raise ValueError("vector dimension does not match the collection")
        data.update({c.chunk_id: c for c in chunks})

    async def delete(self, collection: str, flt: Filter) -> int:
        hits = self._find(collection, flt)
        for r in hits:
            del self._c(collection)[r.chunk_id]
        return len(hits)

    async def set_payload(self, collection: str, flt: Filter, payload: Mapping[str, Any]) -> int:
        hits = self._find(collection, flt)
        for r in hits:
            self._c(collection)[r.chunk_id] = replace(r, payload={**r.payload, **payload})
        return len(hits)

    async def query_by_vector(self, collection: str, vec: DenseVec, k: int, flt: Filter) -> list[Scored]:
        hits = [Scored(r.chunk_id, _cos(vec, r.dense), {**r.payload, "text": r.text}) for r in self._find(collection, flt)]
        return sorted(hits, key=lambda s: (-s.score, s.chunk_id))[:k]

    async def query_sparse(self, collection: str, vec: SparseVec, k: int, flt: Filter) -> list[Scored]:
        rows = list(self._c(collection).values())
        idf = {t: math.log(1 + (len(rows) + .5) / (sum(t in r.sparse for r in rows) + .5)) for t in vec}
        hits = [Scored(r.chunk_id, sum(w * r.sparse.get(t, 0.0) * idf[t] for t, w in vec.items()), {**r.payload, "text": r.text})
                for r in self._find(collection, flt)]
        return sorted((h for h in hits if h.score > 0), key=lambda s: (-s.score, s.chunk_id))[:k]

    async def query_by_filter(self, collection: str, flt: Filter, limit: int) -> list[ChunkRecord]:
        return sorted(self._find(collection, flt), key=lambda r: r.chunk_id)[:limit]

    async def stats(self, collection: str) -> CollectionStats:
        return CollectionStats(len(self._c(collection)), self.collections[self.aliases.get(collection, collection)][0])

    # KeywordIndex
    async def index(self, collection: str, chunks: Sequence[ChunkRecord]) -> None:
        await self.upsert(collection, chunks)

    async def query(self, collection: str, text: str, k: int, flt: Filter, phrases: Sequence[str] = ()) -> list[KeywordHit]:
        f = {**flt, "phrases": list(phrases)} if phrases else flt
        return [KeywordHit(s.chunk_id, s.score) for s in await self.query_sparse(collection, text_to_sparse(text), k, f)]
