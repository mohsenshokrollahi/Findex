"""Deterministic text to sparse-vector conversion shared by ingestion and query (BM25-style term weights)."""
import re
import zlib
from collections import Counter

_TOKEN = re.compile(r"\w+", re.UNICODE)
SPACE = 2**31 - 1


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def text_to_sparse(text: str) -> dict[int, float]:
    """Term frequency per hashed token. The store's IDF modifier supplies the inverse document frequency."""
    counts = Counter(zlib.crc32(t.encode()) % SPACE for t in tokenize(text))
    return {i: float(c) for i, c in counts.items()}
