"""Reciprocal rank fusion, deduplication, snippets and rerank ordering. Pure functions (R11.1, R11.5, R11.9)."""
import re
from collections.abc import Sequence
from typing import TypeVar

from enterprise_search.common.ports.types import Scored

RRF_K = 60
T = TypeVar("T")


def rrf_merge(lists: Sequence[Sequence[Scored]], k: int = RRF_K) -> list[Scored]:
    """Merge ranked lists. A chunk's score is the sum of 1/(k+rank) over the lists that contain it.

    Ties break by best (lowest) rank in any list, then chunk id, so the order is deterministic.
    """
    scores: dict[str, float] = {}
    best_rank: dict[str, int] = {}
    first: dict[str, Scored] = {}
    for lst in lists:
        for rank, item in enumerate(lst, start=1):
            scores[item.chunk_id] = scores.get(item.chunk_id, 0.0) + 1.0 / (k + rank)
            best_rank[item.chunk_id] = min(best_rank.get(item.chunk_id, rank), rank)
            first.setdefault(item.chunk_id, item)
    order = sorted(scores, key=lambda c: (-scores[c], best_rank[c], c))
    return [Scored(c, scores[c], first[c].payload) for c in order]


def apply_rerank(merged: Sequence[Scored], scores: Sequence[float] | None, top: int = 10) -> tuple[list[Scored], bool]:
    """Top `top` by non-increasing reranker score, or the merged order with reranked=False when scores are missing."""
    if scores is None or len(scores) != len(merged):
        return list(merged[:top]), False
    order = sorted(range(len(merged)), key=lambda i: (-scores[i], i))
    return [Scored(merged[i].chunk_id, float(scores[i]), merged[i].payload) for i in order[:top]], True


def snippet(text: str, terms: Sequence[str], width: int = 300) -> str:
    """At most `width` characters, centred on the first matching term when there is one."""
    flat = " ".join(re.sub(r"(?m)^\s*#{1,6}\s+", "", text).split())  # without Markdown heading marks
    if len(flat) <= width:
        return flat
    pos = -1
    low = flat.lower()
    for t in terms:
        i = low.find(t.lower()) if t else -1
        if i >= 0:
            pos = i
            break
    start = 0 if pos < 0 else max(0, min(pos - width // 3, len(flat) - width))
    out = flat[start:start + width]
    return out


def query_terms(text: str) -> list[str]:
    return [t for t in re.findall(r"\w+", text.lower()) if len(t) > 2]
