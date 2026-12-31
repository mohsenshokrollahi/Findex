"""Structure-aware recursive chunking (R8.4, R8.5).

Tokens are approximated as word and punctuation pieces. Chunks never cross a location segment, so each chunk
carries exactly one page, heading path or sheet. Chunk character ranges overlap by at most the configured
fraction and, with overlaps removed, tile the whole text.
"""
import bisect
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from enterprise_search.common.errors import ValidationFailed
from enterprise_search.common.ports.types import ExtractedText

DEFAULT_TARGET, DEFAULT_OVERLAP_PCT = 512, 15
_TOKEN = re.compile(r"\w+|[^\w\s]", re.UNICODE)
_CHUNK_NS = uuid.UUID("6f1c2b0e-8a5e-4a53-9f55-0f6a3b1d7c11")


@dataclass(frozen=True)
class ChunkConfig:
    target_tokens: int = DEFAULT_TARGET
    overlap_pct: int = DEFAULT_OVERLAP_PCT

    @property
    def overlap_tokens(self) -> int:
        return self.target_tokens * self.overlap_pct // 100


def validate_chunk_config(target: object, overlap_pct: object) -> ChunkConfig:
    errs = []
    if isinstance(target, bool) or not isinstance(target, int) or not 100 <= target <= 8000:
        errs.append({"field": "chunk_target_tokens", "reason": "out_of_range"})
    if isinstance(overlap_pct, bool) or not isinstance(overlap_pct, int) or not 0 <= overlap_pct <= 50:
        errs.append({"field": "chunk_overlap_pct", "reason": "out_of_range"})
    if errs:
        raise ValidationFailed("Chunking configuration is invalid", details=errs)
    return ChunkConfig(int(target), int(overlap_pct))  # type: ignore[call-overload]


@dataclass(frozen=True)
class Chunk:
    ordinal: int
    char_start: int
    char_end: int
    text: str
    tokens: int
    page: int | None = None
    sheet: str | None = None
    heading_path: str | None = None
    kind: str = "text"


def count_tokens(text: str) -> int:
    return len(_TOKEN.findall(text))


def chunk_id(document_id: str, document_version: int, ordinal: int, index_version: str) -> str:
    """Deterministic, so replaying a job writes the same points (design principle 3)."""
    return str(uuid.uuid5(_CHUNK_NS, f"{document_id}:{document_version}:{ordinal}:{index_version}"))


def _segments(doc: ExtractedText) -> list[dict[str, Any]]:
    """Normalize segments so they tile [0, len(text)) without gaps."""
    n = len(doc.text)
    segs = sorted((dict(s) for s in doc.locations), key=lambda s: s["char_start"]) or [
        {"char_start": 0, "char_end": n, "kind": "text"}]
    segs = [s for s in segs if s["char_end"] > s["char_start"]]
    if not segs:
        return []
    segs[0]["char_start"] = 0
    for a, b in zip(segs, segs[1:], strict=False):
        a["char_end"] = b["char_start"]
    segs[-1]["char_end"] = n
    return segs


def _sentence_break(tokens: Sequence[re.Match[str]], text: str, lo: int, hi: int) -> int:
    """Largest b in [lo, hi] where a sentence or paragraph ends after token b-1, else hi."""
    for b in range(hi, lo - 1, -1):
        tok = tokens[b - 1]
        if tok.group() in (".", "!", "?"):
            return b
        if b < len(tokens) and "\n\n" in text[tok.end():tokens[b].start()]:
            return b
    return hi


def chunk_document(doc: ExtractedText, cfg: ChunkConfig | None = None) -> list[Chunk]:
    cfg = cfg or ChunkConfig()
    text, target, overlap = doc.text, cfg.target_tokens, cfg.overlap_tokens
    out: list[Chunk] = []

    def emit(start: int, end: int, seg: Mapping[str, Any], ntok: int) -> None:
        if end <= start or not text[start:end].strip():
            return
        out.append(Chunk(len(out), start, end, text[start:end], ntok, seg.get("page"), seg.get("sheet"),
                         seg.get("heading_path"), seg.get("kind", "text")))

    for seg in _segments(doc):
        s0, s1 = seg["char_start"], seg["char_end"]
        tokens = list(_TOKEN.finditer(text, s0, s1))
        if not tokens:
            continue
        if len(tokens) <= target:  # whole segment fits: a table stays intact
            emit(s0, s1, seg, len(tokens))
            continue
        if seg.get("kind") == "table":  # too big: split on row boundaries, no overlap
            _split_table(text, s0, s1, tokens, target, seg, emit)
            continue
        a, cur_start = 0, s0
        while True:
            hi = min(len(tokens), a + target)
            last = hi >= len(tokens)
            b = hi if last else _sentence_break(tokens, text, a + int(target * 0.8), hi)
            end = s1 if last else tokens[b - 1].end()
            emit(cur_start, end, seg, b - a)
            if last:
                break
            na = max(a + 1, b - overlap)
            cur_start = tokens[na].start() if na < b else end  # zero overlap: cover the whitespace gap
            a = na
    return out


def _split_table(text: str, s0: int, s1: int, tokens: Sequence[re.Match[str]], target: int,
                 seg: Mapping[str, Any], emit: Any) -> None:
    """Split an oversized table at row boundaries; a single row longer than the target is cut by tokens."""
    bounds = [s0] + [s0 + m.end() for m in re.finditer(r"\n", text[s0:s1])]
    if bounds[-1] != s1:
        bounds.append(s1)
    starts = [t.start() for t in tokens]
    start, count = s0, 0
    for r0, r1 in zip(bounds, bounds[1:], strict=False):
        row_tokens = bisect.bisect_left(starts, r1) - bisect.bisect_left(starts, r0)
        if count and count + row_tokens > target:
            emit(start, r0, seg, count)
            start, count = r0, 0
        count += row_tokens
        while count > target:
            cut = starts[bisect.bisect_left(starts, start) + target]
            emit(start, cut, seg, target)
            start, count = cut, count - target
    emit(start, s1, seg, count)
