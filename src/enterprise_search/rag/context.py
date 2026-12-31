"""Context assembly (R12.2, R12.7, R12.10, R17.3). Pure functions."""
import math
import re
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass

from enterprise_search.ingestion.chunking import count_tokens

OUTPUT_RESERVE = 2000
NEAR_DUPLICATE = 0.95
MAX_DOCUMENTS = 10


@dataclass(frozen=True)
class ContextChunk:
    chunk_id: str
    document_id: str
    text: str
    score: float
    title: str = ""
    location: str = ""


def _vec(text: str) -> Counter[str]:
    return Counter(re.findall(r"\w+", text.lower()))


def text_similarity(a: str, b: str) -> float:
    """Cosine similarity of word counts: 1.0 for identical text, 0.0 for no shared words."""
    va, vb = _vec(a), _vec(b)
    if not va or not vb:
        return 1.0 if not va and not vb else 0.0
    dot = sum(c * vb[w] for w, c in va.items())
    return min(1.0, dot / (math.sqrt(sum(c * c for c in va.values())) * math.sqrt(sum(c * c for c in vb.values()))))


def token_budget(context_window: int, system_tokens: int, history_tokens: int) -> int:
    return max(0, context_window - system_tokens - history_tokens - OUTPUT_RESERVE)


def dedupe(chunks: Sequence[ContextChunk], threshold: float = NEAR_DUPLICATE) -> list[ContextChunk]:
    """Drop any chunk identical or 0.95+ similar to a higher-ranked kept chunk."""
    kept: list[ContextChunk] = []
    for c in chunks:
        if all(text_similarity(c.text, k.text) < threshold for k in kept):
            kept.append(c)
    return kept


def assemble_context(ranked: Sequence[ContextChunk], budget: int, *, relevance_threshold: float = 0.0,
                     allowed_documents: Collection[str] | None = None,
                     tokens: Callable[[str], int] = count_tokens) -> list[ContextChunk]:
    """Chunks in non-increasing score order that fit `budget` tokens.

    1. Only chunks of authorized documents are considered.
    2. Near-duplicates of higher-ranked chunks are removed.
    3. The best chunk of each of up to 10 documents above the relevance threshold is included first, so a
       multi-document question sees every relevant document.
    4. Remaining chunks are added in score order until the next one would not fit.
    """
    cand = [c for c in sorted(ranked, key=lambda c: -c.score)
            if allowed_documents is None or c.document_id in allowed_documents]
    cand = dedupe(cand)
    chosen: dict[str, ContextChunk] = {}
    used = 0
    seen_docs: list[str] = []
    for c in cand:
        if c.score >= relevance_threshold and c.document_id not in seen_docs and len(seen_docs) < MAX_DOCUMENTS:
            seen_docs.append(c.document_id)
            t = tokens(c.text)
            if used + t <= budget:
                chosen[c.chunk_id] = c
                used += t
    for c in cand:
        if c.chunk_id in chosen:
            continue
        t = tokens(c.text)
        if used + t > budget:
            break  # the prefix ends at the first chunk that does not fit
        chosen[c.chunk_id] = c
        used += t
    order = {c.chunk_id: i for i, c in enumerate(cand)}
    return sorted(chosen.values(), key=lambda c: order[c.chunk_id])


def meets_threshold(chunks: Sequence[ContextChunk], threshold: float) -> bool:
    return any(c.score >= threshold for c in chunks)
